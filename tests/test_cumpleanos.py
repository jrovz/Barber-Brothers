"""Promoción de cumpleaños: fechas, envío diario, baja, consentimiento y etiqueta en las citas."""
from datetime import date, datetime

import flask_mail
import pytest

from app import db, mail
from app.models.cliente import Cita, Cliente
from app.utils import cumpleanos
from app.utils.cumpleanos import cumpleanos_a_felicitar, enviar_correos_cumpleanos, generar_token_baja
from tests.conftest import fecha_futura, login_as

HOY = date(2026, 3, 3)          # 7 días antes del cumpleaños de los clientes de prueba
NACIMIENTO = date(1990, 3, 10)


@pytest.fixture
def promo(negocio):
    negocio.cumpleanos_activo = True
    negocio.descuento_cumpleanos_pct = 20
    negocio.dominio = 'barberia.test'
    db.session.commit()
    return negocio


def _cliente(barbero, email='cumple@test.com', nacimiento=NACIMIENTO, acepta=True,
             estado_cita='confirmada', fecha_cita=datetime(2026, 2, 1, 10, 0)):
    cliente = Cliente(nombre='Ana <b>', email=email, telefono='3000000000',
                      fecha_nacimiento=nacimiento, acepta_promociones=acepta)
    db.session.add(cliente)
    db.session.flush()
    if estado_cita:
        db.session.add(Cita(cliente_id=cliente.id, barbero_id=barbero.id, fecha=fecha_cita, estado=estado_cita))
    db.session.commit()
    return cliente


# ------------------------------------------------------------------ fechas

@pytest.mark.parametrize('nacimiento, hoy, esperado', [
    (NACIMIENTO, date(2026, 3, 2), None),                  # 8 días antes: todavía no
    (NACIMIENTO, date(2026, 3, 3), date(2026, 3, 10)),     # 7 días antes
    (NACIMIENTO, date(2026, 3, 7), date(2026, 3, 10)),     # días intermedios: reintento
    (NACIMIENTO, date(2026, 3, 10), date(2026, 3, 10)),    # el propio día
    (NACIMIENTO, date(2026, 3, 11), None),                 # ya pasó
    (date(1990, 1, 3), date(2026, 12, 27), date(2027, 1, 3)),   # cambio de año
    (date(2000, 2, 29), date(2027, 2, 21), date(2027, 2, 28)),  # 29 de febrero en año no bisiesto
    (date(2000, 2, 29), date(2028, 2, 29), date(2028, 2, 29)),  # 29 de febrero en año bisiesto
])
def test_cumpleanos_a_felicitar(nacimiento, hoy, esperado):
    assert cumpleanos_a_felicitar(nacimiento, hoy) == esperado


def test_zona_horaria_invalida_usa_la_de_colombia():
    class Negocio:
        zona_horaria = 'No/Existe'
    assert str(cumpleanos.zona_del_negocio(Negocio())) == 'America/Bogota'


# ------------------------------------------------------------------- envío

def test_envia_el_correo_y_marca_al_cliente(app, promo, barbero):
    cliente = _cliente(barbero)
    with mail.record_messages() as enviados:
        resumen = enviar_correos_cumpleanos(hoy=HOY)

    assert resumen['enviados'] == 1 and resumen['fallidos'] == 0
    assert len(enviados) == 1
    msg = enviados[0]
    assert msg.recipients == ['cumple@test.com']
    assert 'Feliz cumpleaños' in msg.subject
    assert '20 % de descuento' in msg.body
    assert 'el martes 10 de marzo' in msg.body
    assert 'Exfoliación facial gratis' in msg.body and 'Exfoliación facial gratis' in msg.html
    assert 'Barbería de Prueba' in msg.html and 'Ana' not in msg.subject
    assert 'https://barberia.test/promociones/baja/' in msg.body
    assert msg.extra_headers['List-Unsubscribe'].startswith('<https://barberia.test/promociones/baja/')
    assert msg.extra_headers['List-Unsubscribe-Post'] == 'List-Unsubscribe=One-Click'
    assert msg.msgId.endswith('@barberia.test>')
    assert 'Ana &lt;b&gt;' in msg.html          # el nombre del cliente se escapa
    marcado = db.session.get(Cliente, cliente.id)
    assert (marcado.cumpleanos_descuento, marcado.cumpleanos_pct) == (date(2026, 3, 10), 20)


def test_no_repite_el_correo_el_mismo_anio(app, promo, barbero):
    _cliente(barbero)
    enviar_correos_cumpleanos(hoy=HOY)
    with mail.record_messages() as enviados:
        resumen = enviar_correos_cumpleanos(hoy=date(2026, 3, 4))
    assert enviados == [] and resumen['pendientes'] == 0


def test_cambio_de_anio_marca_el_anio_del_cumpleanos(app, promo, barbero):
    cliente = _cliente(barbero, nacimiento=date(1990, 1, 3))
    enviar_correos_cumpleanos(hoy=date(2026, 12, 27))
    assert db.session.get(Cliente, cliente.id).cumpleanos_descuento == date(2027, 1, 3)


@pytest.mark.parametrize('kwargs', [
    {'acepta': False},                          # sin consentimiento
    {'estado_cita': 'pendiente_confirmacion'},  # correo sin verificar
    {'estado_cita': None},                      # sin citas
    {'nacimiento': date(1990, 6, 10)},          # fuera de la ventana
    {'nacimiento': None},
])
def test_no_envia_a_quien_no_corresponde(app, promo, barbero, kwargs):
    _cliente(barbero, **kwargs)
    with mail.record_messages() as enviados:
        resumen = enviar_correos_cumpleanos(hoy=HOY)
    assert enviados == [] and resumen['pendientes'] == 0


def test_promocion_apagada_no_envia(app, promo, barbero):
    promo.cumpleanos_activo = False
    db.session.commit()
    _cliente(barbero)
    with mail.record_messages() as enviados:
        resumen = enviar_correos_cumpleanos(hoy=HOY)
    assert enviados == [] and resumen['motivo']


@pytest.mark.parametrize('color, esperado', [('#000000', '#ffffff'), ('#f5e6b8', '#1a1a1a')])
def test_el_texto_de_la_tarjeta_contrasta_con_el_color_del_negocio(color, esperado):
    from app.models.email import _texto_sobre
    assert _texto_sobre(color) == esperado


def test_color_del_negocio_invalido_no_entra_en_el_estilo():
    from app.models.email import _color_valido
    assert _color_valido('red;background:url(x)', '#1a1a1a') == '#1a1a1a'


@pytest.mark.parametrize('dominio', ['barberia.test', 'http://barberia.test', 'https://barberia.test/'])
def test_los_enlaces_siempre_van_por_https(dominio):
    class Negocio:
        pass
    Negocio.dominio = dominio
    assert cumpleanos.url_base_del_negocio(Negocio()) == 'https://barberia.test'


def test_caida_de_la_bd_a_mitad_de_tanda_se_propaga(app, promo, barbero, monkeypatch):
    from sqlalchemy.exc import OperationalError
    _cliente(barbero)

    def commit_roto():
        raise OperationalError('COMMIT', {}, Exception('server closed the connection'))

    monkeypatch.setattr(db.session, 'commit', commit_roto)
    with pytest.raises(OperationalError):
        enviar_correos_cumpleanos(hoy=HOY)


def test_sin_dominio_no_envia(app, promo, barbero):
    promo.dominio = None
    db.session.commit()
    _cliente(barbero)
    with mail.record_messages() as enviados:
        resumen = enviar_correos_cumpleanos(hoy=HOY)
    assert enviados == [] and 'dominio' in resumen['motivo']


def test_mismo_correo_en_dos_clientes_recibe_un_solo_mensaje(app, promo, barbero):
    a = _cliente(barbero, email='dup@test.com')
    b = _cliente(barbero, email='DUP@test.com ')
    with mail.record_messages() as enviados:
        enviar_correos_cumpleanos(hoy=HOY)
    assert len(enviados) == 1
    assert {db.session.get(Cliente, a.id).cumpleanos_descuento,
            db.session.get(Cliente, b.id).cumpleanos_descuento} == {date(2026, 3, 10)}


def test_si_falla_un_correo_sigue_con_los_demas_y_no_lo_marca(app, promo, barbero, monkeypatch):
    falla = _cliente(barbero, email='falla@test.com')
    bien = _cliente(barbero, email='bien@test.com')
    enviar_original = flask_mail.Connection.send

    def enviar(self, message, envelope_from=None):
        if message.recipients == ['falla@test.com']:
            raise ConnectionError('smtp caído')
        return enviar_original(self, message, envelope_from)

    monkeypatch.setattr(flask_mail.Connection, 'send', enviar)
    resumen = enviar_correos_cumpleanos(hoy=HOY)

    assert resumen['enviados'] == 1 and resumen['fallidos'] == 1
    assert db.session.get(Cliente, falla.id).cumpleanos_descuento is None   # se reintenta mañana
    assert db.session.get(Cliente, bien.id).cumpleanos_descuento == date(2026, 3, 10)


def test_si_no_conecta_al_smtp_no_marca_a_nadie(app, promo, barbero, monkeypatch):
    cliente = _cliente(barbero)

    def no_conecta(self):
        raise ConnectionRefusedError('sin smtp')

    monkeypatch.setattr(flask_mail.Connection, '__enter__', no_conecta)
    resumen = enviar_correos_cumpleanos(hoy=HOY)
    assert resumen['fallidos'] == 1 and resumen['enviados'] == 0
    assert db.session.get(Cliente, cliente.id).cumpleanos_descuento is None


def test_sin_enviar_no_envia_ni_marca(app, promo, barbero):
    cliente = _cliente(barbero)
    with mail.record_messages() as enviados:
        resumen = enviar_correos_cumpleanos(hoy=HOY, sin_enviar=True)
    assert resumen['pendientes'] == 1 and enviados == []
    assert db.session.get(Cliente, cliente.id).cumpleanos_descuento is None


def test_comando_de_cron(app, promo, barbero, monkeypatch):
    _cliente(barbero)
    monkeypatch.setattr(cumpleanos, 'hoy_del_negocio', lambda negocio: HOY)
    resultado = app.test_cli_runner().invoke(args=['enviar-cumpleanos', '--sin-enviar'])
    assert resultado.exit_code == 0
    assert 'pendientes=1 enviados=0 fallidos=0 (sin enviar)' in resultado.output


# -------------------------------------------------------------------- baja

def test_baja_get_solo_pide_confirmacion(app, client, barbero):
    cliente = _cliente(barbero)
    resp = client.get(f'/promociones/baja/{generar_token_baja(cliente)}')
    assert resp.status_code == 200
    assert 'Darme de baja' in resp.get_data(as_text=True)
    assert db.session.get(Cliente, cliente.id).acepta_promociones is True


def test_baja_post_da_de_baja(app, client, barbero):
    cliente = _cliente(barbero)
    resp = client.post(f'/promociones/baja/{generar_token_baja(cliente)}')
    assert resp.status_code == 200
    db.session.expire_all()
    assert db.session.get(Cliente, cliente.id).acepta_promociones is False


def test_baja_vale_para_todos_los_registros_con_ese_correo(app, client, barbero):
    a = _cliente(barbero, email='Dup@test.com')
    b = _cliente(barbero, email=' dup@test.com')
    client.post(f'/promociones/baja/{generar_token_baja(a)}')
    db.session.expire_all()
    assert db.session.get(Cliente, a.id).acepta_promociones is False
    assert db.session.get(Cliente, b.id).acepta_promociones is False


def test_baja_en_un_clic_funciona_sin_token_csrf(app, barbero):
    """Gmail y Yahoo hacen el POST de RFC 8058 sin token CSRF."""
    app.config['WTF_CSRF_ENABLED'] = True
    cliente = _cliente(barbero)
    resp = app.test_client().post(f'/promociones/baja/{generar_token_baja(cliente)}',
                                  data={'List-Unsubscribe': 'One-Click'})
    assert resp.status_code == 200
    db.session.expire_all()
    assert db.session.get(Cliente, cliente.id).acepta_promociones is False


@pytest.mark.parametrize('token', ['manipulado', 'MQ.firma-falsa'])
def test_baja_con_token_manipulado_devuelve_400(client, token):
    assert client.get(f'/promociones/baja/{token}').status_code == 400
    assert client.post(f'/promociones/baja/{token}').status_code == 400


def test_baja_de_cliente_inexistente_devuelve_400(app, client):
    class Fantasma:
        id = 999
    assert client.post(f'/promociones/baja/{generar_token_baja(Fantasma())}').status_code == 400


# ---------------------------------------------------------- consentimiento

def _reserva(barbero, servicio, **extra):
    datos = {'barbero_id': barbero.id, 'servicio_id': servicio.id, 'fecha': fecha_futura(), 'hora': '10:00',
             'nombre': 'Cliente', 'email': 'promo@test.com', 'telefono': '3000000000'}
    datos.update(extra)
    return datos


def _confirmar(client, resp):
    cita = db.session.get(Cita, resp.get_json()['cita_id'])
    return client.get(f'/confirmar-cita/{cita.generate_confirmation_token()}')


def test_el_consentimiento_se_aplica_al_confirmar_la_cita(client, barbero, servicio):
    resp = client.post('/api/agendar-cita', json=_reserva(barbero, servicio, acepta_promociones=True))
    assert resp.status_code == 200
    cliente = Cliente.query.filter_by(email='promo@test.com').one()
    assert cliente.acepta_promociones is False          # aún no se verificó el correo

    assert _confirmar(client, resp).status_code == 200
    db.session.expire_all()
    cliente = Cliente.query.filter_by(email='promo@test.com').one()
    assert cliente.acepta_promociones is True
    assert cliente.fecha_consentimiento is not None


def test_reserva_sin_confirmar_no_da_consentimiento_por_otro(app, client, barbero, servicio):
    """Un tercero reserva con el correo de un cliente ya verificado y marca la casilla."""
    victima = _cliente(barbero, email='promo@test.com', acepta=False)
    client.post('/api/agendar-cita', json=_reserva(barbero, servicio, acepta_promociones=True))
    db.session.expire_all()
    assert db.session.get(Cliente, victima.id).acepta_promociones is False
    with mail.record_messages() as enviados:
        enviar_correos_cumpleanos(hoy=HOY)
    assert enviados == []


@pytest.mark.parametrize('valor', ['true', 1, {'a': 1}, [True], None, False])
def test_solo_true_cuenta_como_consentimiento(client, barbero, servicio, valor):
    resp = client.post('/api/agendar-cita', json=_reserva(barbero, servicio, acepta_promociones=valor))
    assert resp.status_code == 200
    _confirmar(client, resp)
    db.session.expire_all()
    cliente = Cliente.query.filter_by(email='promo@test.com').one()
    assert cliente.acepta_promociones is False and cliente.fecha_consentimiento is None


def test_reserva_sin_casilla_no_revoca_un_consentimiento_anterior(client, barbero, servicio):
    _confirmar(client, client.post('/api/agendar-cita', json=_reserva(barbero, servicio, acepta_promociones=True)))
    resp = client.post('/api/agendar-cita', json=_reserva(barbero, servicio, hora='11:00'))
    assert _confirmar(client, resp).status_code == 200
    db.session.expire_all()
    assert Cliente.query.filter_by(email='promo@test.com').one().acepta_promociones is True


def test_reserva_no_cambia_la_fecha_de_nacimiento_de_un_cliente_existente(app, client, barbero, servicio):
    cliente = _cliente(barbero, email='promo@test.com')
    resp = client.post('/api/agendar-cita', json=_reserva(barbero, servicio, fecha_nacimiento='1980-07-01'))
    assert resp.status_code == 200
    db.session.expire_all()
    assert db.session.get(Cliente, cliente.id).fecha_nacimiento == NACIMIENTO


def test_reserva_completa_la_fecha_de_nacimiento_si_faltaba(app, client, barbero, servicio):
    cliente = _cliente(barbero, email='promo@test.com', nacimiento=None)
    client.post('/api/agendar-cita', json=_reserva(barbero, servicio, fecha_nacimiento='1980-07-01'))
    db.session.expire_all()
    assert db.session.get(Cliente, cliente.id).fecha_nacimiento == date(1980, 7, 1)


def test_fecha_nacimiento_futura_usa_el_dia_del_negocio(client, barbero, servicio, monkeypatch):
    import app.public.routes as rutas
    monkeypatch.setattr(rutas, 'hoy_del_negocio', lambda negocio: date(2026, 1, 1))
    manana = client.post('/api/agendar-cita', json=_reserva(barbero, servicio, fecha_nacimiento='2026-01-02'))
    assert manana.status_code == 400
    hoy = client.post('/api/agendar-cita', json=_reserva(barbero, servicio, fecha_nacimiento='2026-01-01'))
    assert hoy.status_code == 200


# ----------------------------------------------------------------- etiqueta

def _cita_en(cliente, barbero, fecha):
    cita = Cita(cliente_id=cliente.id, barbero_id=barbero.id, fecha=fecha, estado='confirmada')
    db.session.add(cita)
    db.session.commit()
    return cita


def test_etiqueta_solo_en_la_cita_del_dia_del_cumpleanos(app, promo, barbero):
    cliente = _cliente(barbero, estado_cita=None)
    cliente.cumpleanos_descuento, cliente.cumpleanos_pct = date(2026, 3, 10), 20
    db.session.commit()
    assert _cita_en(cliente, barbero, datetime(2026, 3, 10, 18)).descuento_cumpleanos() == 20
    assert _cita_en(cliente, barbero, datetime(2026, 3, 9, 10)).descuento_cumpleanos() is None    # el día antes
    assert _cita_en(cliente, barbero, datetime(2026, 3, 11, 10)).descuento_cumpleanos() is None   # el día después
    assert _cita_en(cliente, barbero, datetime(2026, 3, 20, 10)).descuento_cumpleanos() is None   # mismo mes
    assert _cita_en(cliente, barbero, datetime(2027, 3, 10, 10)).descuento_cumpleanos() is None   # otro año


def test_sin_correo_enviado_no_hay_etiqueta(app, promo, barbero):
    cliente = _cliente(barbero, estado_cita=None)
    assert _cita_en(cliente, barbero, datetime(2026, 3, 10, 10)).descuento_cumpleanos() is None


def test_la_etiqueta_respeta_lo_prometido_aunque_cambie_la_configuracion(app, promo, barbero):
    cliente = _cliente(barbero, estado_cita=None)
    cliente.cumpleanos_descuento, cliente.cumpleanos_pct = date(2026, 3, 10), 20
    promo.cumpleanos_activo = False
    promo.descuento_cumpleanos_pct = 10
    db.session.commit()
    assert _cita_en(cliente, barbero, datetime(2026, 3, 10, 10)).descuento_cumpleanos() == 20


def test_cambiar_la_fecha_de_nacimiento_no_mueve_la_etiqueta(app, promo, barbero):
    cliente = _cliente(barbero, estado_cita=None)
    cliente.cumpleanos_descuento, cliente.cumpleanos_pct = date(2026, 3, 10), 20
    cliente.fecha_nacimiento = date(1990, 7, 1)
    db.session.commit()
    assert _cita_en(cliente, barbero, datetime(2026, 7, 1, 10)).descuento_cumpleanos() is None


def test_admin_ve_la_etiqueta_en_el_listado_de_citas(app, client, admin_user, promo, barbero):
    cliente = _cliente(barbero, estado_cita=None)
    cliente.cumpleanos_descuento, cliente.cumpleanos_pct = date(2026, 3, 10), 20
    db.session.commit()
    _cita_en(cliente, barbero, datetime(2026, 3, 10, 10))
    login_as(client, admin_user)
    assert 'Cumpleaños: 20 % + exfoliación facial gratis' in client.get('/admin/citas').get_data(as_text=True)


# ------------------------------------------------------------ panel admin

def test_el_descuento_por_defecto_es_20(negocio):
    from app.models.negocio import Negocio
    nuevo = Negocio(slug='otro', nombre='Otro')
    db.session.add(nuevo)
    db.session.commit()
    assert nuevo.descuento_cumpleanos_pct == 20


def test_admin_activa_la_promocion(client, admin_user, negocio):
    login_as(client, admin_user)
    resp = client.post('/admin/negocio', data={'cumpleanos_activo': 'y', 'descuento_cumpleanos_pct': '15'})
    assert resp.status_code == 302
    db.session.expire_all()
    assert negocio.cumpleanos_activo is True and negocio.descuento_cumpleanos_pct == 15


@pytest.mark.parametrize('pct', ['', '0', '101', 'abc'])
def test_admin_no_activa_la_promocion_sin_porcentaje_valido(client, admin_user, negocio, pct):
    login_as(client, admin_user)
    resp = client.post('/admin/negocio', data={'cumpleanos_activo': 'y', 'descuento_cumpleanos_pct': pct})
    assert resp.status_code == 200
    db.session.expire_all()
    assert negocio.cumpleanos_activo is False


def test_barbero_ve_la_etiqueta_en_sus_citas(app, client, promo, barbero):
    barbero.tiene_acceso_web = True
    cliente = _cliente(barbero, estado_cita=None)
    cliente.cumpleanos_descuento, cliente.cumpleanos_pct = date(2026, 3, 10), 20
    db.session.commit()
    _cita_en(cliente, barbero, datetime(2026, 3, 10, 10))
    login_as(client, barbero)
    html = client.get('/barbero/citas?mostrar_todo=1').get_data(as_text=True)
    assert html.count('Cumpleaños: 20 %') == 2   # tabla y tarjeta móvil
