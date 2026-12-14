"""Promoción de cumpleaños: a quién escribir, cuándo, el envío diario y el enlace de baja.

El envío lo lanza cron una vez al día con `flask enviar-cumpleanos` (ver
deployment/crontab-cumpleanos). El correo sale entre DIAS_ANTES días antes del cumpleaños
y el propio día: si un día falla el SMTP, al siguiente se vuelve a intentar. El descuento
vale solo el día del cumpleaños.
"""
import calendar
import sys
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import click
from flask import current_app
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError

from app import db, mail

DIAS_ANTES = 7
# Regalo que acompaña al descuento, a petición del cliente
REGALO_CUMPLEANOS = 'Exfoliación facial gratis'
ZONA_POR_DEFECTO = 'America/Bogota'
_SALT_BAJA = 'baja-promociones'
# Solo se escribe a correos verificados: el cliente confirmó alguna cita desde ese correo.
_ESTADOS_VERIFICADOS = ('confirmada', 'completada')


# ---------------------------------------------------------------- fechas

def zona_del_negocio(negocio):
    try:
        return ZoneInfo(getattr(negocio, 'zona_horaria', None) or ZONA_POR_DEFECTO)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(ZONA_POR_DEFECTO)


def hoy_del_negocio(negocio):
    return datetime.now(zona_del_negocio(negocio)).date()


def cumpleanos_en(fecha_nacimiento, anio):
    """El cumpleaños en `anio`. Los nacidos el 29 de febrero lo celebran el 28 en años no bisiestos."""
    if fecha_nacimiento.month == 2 and fecha_nacimiento.day == 29 and not calendar.isleap(anio):
        return date(anio, 2, 28)
    return fecha_nacimiento.replace(year=anio)


def cumpleanos_a_felicitar(fecha_nacimiento, hoy):
    """Fecha del próximo cumpleaños si hoy cae entre DIAS_ANTES días antes y el propio día; si no, None."""
    cumple = cumpleanos_en(fecha_nacimiento, hoy.year)
    if cumple < hoy:
        cumple = cumpleanos_en(fecha_nacimiento, hoy.year + 1)
    return cumple if (cumple - hoy).days <= DIAS_ANTES else None


def descuento_vigente(cita):
    """Porcentaje de descuento de cumpleaños que aplica a la cita, o None.

    Vale solo el día del cumpleaños. Sale de lo que se prometió en el correo (fecha y porcentaje
    guardados al enviarlo), no de la configuración actual ni de la fecha de nacimiento, que pueden
    cambiar después. Cita.fecha está en hora local del negocio.
    """
    cliente = cita.cliente
    descuento = cliente.cumpleanos_descuento if cliente else None
    if not (descuento and cliente.cumpleanos_pct and cita.fecha):
        return None
    return cliente.cumpleanos_pct if cita.fecha.date() == descuento else None


# ------------------------------------------------------------ baja

def _serializador_baja():
    return URLSafeSerializer(current_app.config['SECRET_KEY'], salt=_SALT_BAJA)


def generar_token_baja(cliente):
    return _serializador_baja().dumps(cliente.id)


def cliente_id_desde_token_baja(token):
    """Id del cliente del token, o None si el token está manipulado."""
    try:
        cliente_id = _serializador_baja().loads(token)
    except BadSignature:
        return None
    return cliente_id if isinstance(cliente_id, int) else None


# ------------------------------------------------------------ envío

def clientes_a_felicitar(hoy):
    """[(fecha del cumpleaños, [clientes])] agrupados por correo, para no escribir dos veces a la misma dirección."""
    from app.models.cliente import Cita, Cliente

    verificados = db.session.query(Cita.cliente_id).filter(Cita.estado.in_(_ESTADOS_VERIFICADOS))
    candidatos = (Cliente.query
                  .filter(Cliente.acepta_promociones.is_(True),
                          Cliente.fecha_nacimiento.isnot(None),
                          Cliente.id.in_(verificados))
                  .order_by(Cliente.id)
                  .all())

    grupos = {}
    for cliente in candidatos:
        cumple = cumpleanos_a_felicitar(cliente.fecha_nacimiento, hoy)
        if cumple is None or (cliente.cumpleanos_descuento and cliente.cumpleanos_descuento.year == cumple.year):
            continue
        grupos.setdefault((cliente.email.strip().lower(), cumple), []).append(cliente)
    return [(cumple, clientes) for (_, cumple), clientes in grupos.items()]


def url_base_del_negocio(negocio):
    """Siempre https: el enlace de baja no caduca y no debe viajar sin cifrar."""
    dominio = (getattr(negocio, 'dominio', None) or '').strip().rstrip('/')
    for prefijo in ('https://', 'http://'):
        if dominio.startswith(prefijo):
            dominio = dominio[len(prefijo):]
    return f'https://{dominio}' if dominio else None


def _enviar_tanda(conexion, grupos, negocio, resumen):
    from app.models.email import crear_mensaje_cumpleanos

    pct = negocio.descuento_cumpleanos_pct
    for cumple, clientes in grupos:
        cliente_id = None
        try:
            cliente_id = clientes[0].id
            conexion.send(crear_mensaje_cumpleanos(clientes[0], cumple, negocio))
        except SQLAlchemyError:
            db.session.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            current_app.logger.warning(f'Cumpleaños: falló el correo del cliente {cliente_id} '
                                       f'({type(e).__name__}); se reintenta mañana')
            resumen['fallidos'] += 1
            continue
        for cliente in clientes:
            cliente.cumpleanos_descuento = cumple
            cliente.cumpleanos_pct = pct
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        resumen['enviados'] += 1


def enviar_correos_cumpleanos(hoy=None, sin_enviar=False):
    """Una pasada del envío diario. Devuelve un resumen; nunca registra correos ni nombres.

    Marca a cada cliente justo después de enviarle el correo, así un fallo a mitad de la
    tanda no repite los ya enviados. Un error de la base de datos se propaga tras el rollback.
    """
    from app.utils.negocio_actual import obtener_negocio

    negocio = obtener_negocio()
    resumen = {'motivo': None, 'pendientes': 0, 'enviados': 0, 'fallidos': 0}
    if not getattr(negocio, 'cumpleanos_activo', False) or not getattr(negocio, 'descuento_cumpleanos_pct', None):
        resumen['motivo'] = 'La promoción de cumpleaños está desactivada.'
        return resumen
    url_base = url_base_del_negocio(negocio)
    if not url_base:
        resumen['motivo'] = 'El negocio no tiene dominio configurado: no se pueden armar los enlaces del correo.'
        return resumen

    hoy = hoy or hoy_del_negocio(negocio)
    grupos = clientes_a_felicitar(hoy)
    resumen['pendientes'] = len(grupos)
    if sin_enviar or not grupos:
        return resumen

    with current_app.test_request_context(base_url=url_base):
        try:
            with mail.connect() as conexion:
                _enviar_tanda(conexion, grupos, negocio, resumen)
        except SQLAlchemyError:
            raise
        except Exception as e:  # noqa: BLE001  (el error de SMTP puede incluir el usuario: solo el tipo)
            current_app.logger.error(f'Cumpleaños: fallo de conexión con el SMTP ({type(e).__name__})')
            resumen['fallidos'] = len(grupos) - resumen['enviados']
    return resumen


@click.command('enviar-cumpleanos')
@click.option('--sin-enviar', is_flag=True, help='Solo cuenta a quién se enviaría; no envía ni marca nada.')
def enviar_cumpleanos_comando(sin_enviar):
    """Envía los correos de descuento de cumpleaños del día (lo lanza cron una vez al día)."""
    try:
        resumen = enviar_correos_cumpleanos(sin_enviar=sin_enviar)
    except (OperationalError, InterfaceError) as e:
        db.session.rollback()
        origen = getattr(e, 'orig', None) or e
        click.echo(f'ERROR: la base de datos no está disponible ({type(origen).__name__}). '
                   f'Los correos pendientes salen en la próxima ejecución.', err=True)
        sys.exit(3)

    ahora = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    if resumen['motivo']:
        click.echo(f'{ahora} {resumen["motivo"]}')
        return
    click.echo(f'{ahora} pendientes={resumen["pendientes"]} enviados={resumen["enviados"]} '
               f'fallidos={resumen["fallidos"]}{" (sin enviar)" if sin_enviar else ""}')
    if resumen['fallidos']:
        sys.exit(2)
