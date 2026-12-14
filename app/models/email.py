# filepath: app/email.py
import re

from email.utils import make_msgid

from flask import current_app, has_request_context, render_template, request, url_for
from flask_mail import Message
from app import mail # Asegúrate que mail esté disponible aquí (desde app/__init__.py)
from threading import Thread
from app.utils.negocio_actual import obtener_negocio

def send_async_email(app, msg):
    with app.app_context():
        try:
            mail.send(msg)
        except Exception as e:
            app.logger.error(f"Error al enviar email: {str(e)}")


_DOMINIO = re.compile(r'[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}')


def _dominio_del_negocio(negocio):
    """Dominio del sitio (sin esquema, ruta ni puerto), o None si no hay uno válido."""
    dominio = (getattr(negocio, 'dominio', None) or '').strip()
    if not dominio and has_request_context():
        dominio = request.host
    dominio = re.sub(r'^https?://', '', dominio).split('/')[0].split(':')[0]
    return dominio if _DOMINIO.fullmatch(dominio) else None


def aplicar_cabeceras_del_negocio(msg, negocio):
    """Cabeceras que bajan la puntuación de spam.

    - Message-ID con el dominio del sitio: Flask-Mail pone el nombre de la máquina
      (p. ej. "@vps-1234"), que no es un dominio válido y los filtros lo penalizan.
    - Reply-To al correo de contacto: las respuestas llegan a alguien y no al buzón de envío.
    """
    dominio = _dominio_del_negocio(negocio)
    if dominio:
        msg.msgId = make_msgid(domain=dominio)
    contacto = (getattr(negocio, 'email_contacto', None) or '').strip()
    if contacto and '@' in contacto and not any(c in contacto for c in '\r\n'):
        msg.reply_to = contacto
    return msg


def send_email(subject, recipients, text_body, html_body, sender=None, negocio=None):
    app = current_app._get_current_object()
    if sender is None:
        sender = app.config.get('MAIL_DEFAULT_SENDER', 'noreply@example.com')
    msg = Message(subject, sender=sender, recipients=recipients)
    msg.body = text_body
    msg.html = html_body
    if negocio is not None:
        aplicar_cabeceras_del_negocio(msg, negocio)
    Thread(target=send_async_email, args=(app, msg)).start()

def send_appointment_confirmation_email(cliente_email, cliente_nombre, cita, token):
    # Asegúrate que 'public.confirmar_cita_route' sea el nombre de tu endpoint de confirmación
    confirm_url = url_for('public.confirmar_cita_route', token=token, _external=True)
    negocio = obtener_negocio()
    subject = f"Confirma tu cita en {negocio.nombre}"
    remitente = (negocio.remitente_nombre or negocio.nombre, current_app.config.get('MAIL_USERNAME'))

    # Para acceder a cita.servicio_rel.nombre y cita.barbero.nombre en la plantilla,
    # asegúrate que estas relaciones estén cargadas.
    # Si usas lazy='dynamic', necesitarías .all() o .first(), pero aquí son relaciones directas.
    # Si hay problemas, puedes pasar los nombres directamente:
    # servicio_nombre = cita.servicio_rel.nombre if cita.servicio_rel else "No especificado"
    # barbero_nombre = cita.barbero.nombre if cita.barbero else "No especificado"

    send_email(
        subject=subject,
        recipients=[cliente_email],
        sender=remitente,
        negocio=negocio,
        text_body=render_template('email/confirm_appointment.txt',
                                  cliente_nombre=cliente_nombre,
                                  cita=cita, # Pasas el objeto cita completo
                                  confirm_url=confirm_url,
                                  negocio=negocio),
        html_body=render_template('email/confirm_appointment.html',
                                  cliente_nombre=cliente_nombre,
                                  cita=cita, # Pasas el objeto cita completo
                                  confirm_url=confirm_url,
                                  negocio=negocio)
    )

_DIAS = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')
_MESES = ('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
          'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre')


def _color_valido(valor, por_defecto):
    """Solo #RRGGBB: el color va dentro de un atributo style del correo."""
    return valor if valor and re.fullmatch(r'#[0-9a-fA-F]{6}', valor) else por_defecto


def _texto_sobre(fondo):
    """Blanco o casi negro, el que se lea mejor sobre el color de fondo."""
    r, g, b = (int(fondo[i:i + 2], 16) for i in (1, 3, 5))
    return '#ffffff' if (0.299 * r + 0.587 * g + 0.114 * b) < 150 else '#1a1a1a'


def crear_mensaje_cumpleanos(cliente, cumple, negocio):
    """Tarjeta de felicitación de cumpleaños con el descuento y el regalo.

    Necesita un contexto de petición para armar los enlaces. Los colores y el logo son los del
    negocio. El nombre del cliente no va en el asunto: un salto de línea rompería la cabecera.
    """
    from app.utils.cumpleanos import REGALO_CUMPLEANOS, generar_token_baja

    fondo = _color_valido(getattr(negocio, 'color_primario', None), '#1a1a1a')
    acento = _color_valido(getattr(negocio, 'color_acento', None), '#c9a24b')
    logo = negocio.url_logo(request.url_root) if hasattr(negocio, 'url_logo') else None
    # Gmail y Outlook no muestran SVG ni WebP: sin logo se ve el nombre del negocio.
    if logo and not logo.lower().split('?')[0].endswith(('.png', '.jpg', '.jpeg', '.gif')):
        logo = None
    contexto = {
        'cliente_nombre': cliente.nombre,
        'negocio': negocio,
        'descuento': negocio.descuento_cumpleanos_pct,
        'regalo': REGALO_CUMPLEANOS,
        # Ej.: "martes 10 de marzo"
        'dia_cumpleanos': f"{_DIAS[cumple.weekday()]} {cumple.day} de {_MESES[cumple.month - 1]}",
        'reservar_url': url_for('public.home', _external=True, _anchor='booking-section'),
        'baja_url': url_for('public.baja_promociones', token=generar_token_baja(cliente), _external=True),
        'logo': logo,
        'color_fondo': fondo,
        'color_texto_fondo': _texto_sobre(fondo),
        'color_acento': acento,
        'color_texto_acento': _texto_sobre(acento),
    }
    msg = Message(
        f"🎂 ¡Feliz cumpleaños! Un regalo de {negocio.nombre} para ti",
        sender=(negocio.remitente_nombre or negocio.nombre, current_app.config.get('MAIL_USERNAME')),
        recipients=[cliente.email],
    )
    msg.body = render_template('email/cumpleanos.txt', **contexto)
    msg.html = render_template('email/cumpleanos.html', **contexto)
    aplicar_cabeceras_del_negocio(msg, negocio)
    # Baja en un clic (RFC 8058): Gmail y Yahoo hacen POST a la misma URL.
    msg.extra_headers = {'List-Unsubscribe': f"<{contexto['baja_url']}>",
                         'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click'}
    return msg
