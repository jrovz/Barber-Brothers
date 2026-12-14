"""Cabeceras y contenido de los correos que afectan a la puntuación de spam."""
from datetime import datetime

import pytest

from app import db, mail
from app.models import email as correo
from app.models.cliente import Cita, Cliente


@pytest.fixture
def envio_sincrono(monkeypatch):
    """send_email envía en un hilo; en los tests se envía en el momento para poder capturarlo."""
    class HiloInmediato:
        def __init__(self, target, args):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(correo, 'Thread', HiloInmediato)


def _correo_de_confirmacion(app, barbero, base_url='https://barberia.test'):
    cliente = Cliente(nombre='Ana', email='ana@ejemplo.com')
    db.session.add(cliente)
    db.session.flush()
    cita = Cita(cliente_id=cliente.id, barbero_id=barbero.id, fecha=datetime(2026, 12, 20, 10))
    db.session.add(cita)
    db.session.commit()
    with app.test_request_context(base_url=base_url), mail.record_messages() as enviados:
        correo.send_appointment_confirmation_email(cliente.email, cliente.nombre, cita, 'TOKEN')
    assert len(enviados) == 1
    return enviados[0]


def test_confirmacion_no_muestra_rutas_de_archivos(app, barbero, envio_sincrono):
    msg = _correo_de_confirmacion(app, barbero)
    assert 'filepath' not in msg.body and 'filepath' not in msg.html
    assert msg.body.startswith('Hola Ana')


def test_confirmacion_usa_el_dominio_del_negocio_en_el_message_id(app, negocio, barbero, envio_sincrono):
    negocio.dominio = 'https://barberia.test/'
    negocio.email_contacto = 'hola@barberia.test'
    db.session.commit()
    msg = _correo_de_confirmacion(app, barbero)
    assert msg.msgId.endswith('@barberia.test>')
    assert msg.reply_to == 'hola@barberia.test'
    texto = msg.as_string()
    assert 'Reply-To: hola@barberia.test' in texto
    assert '@barberia.test>' in texto.split('Message-ID:')[1].splitlines()[0]


def test_sin_dominio_configurado_usa_el_de_la_peticion(app, barbero, envio_sincrono):
    msg = _correo_de_confirmacion(app, barbero, base_url='https://reservas.ejemplo.co:8443')
    assert msg.msgId.endswith('@reservas.ejemplo.co>')
    assert msg.reply_to is None          # sin correo de contacto no se pone Reply-To


@pytest.mark.parametrize('dominio', [None, 'localhost', 'mal dominio', 'a.b/../\r\nX: y'])
def test_dominio_no_valido_deja_el_message_id_por_defecto(dominio):
    class Negocio:
        email_contacto = 'hola@x.co\r\nBcc: otro@x.co'
    Negocio.dominio = dominio
    msg = correo.Message('Asunto', sender='a@x.co', recipients=['b@x.co'])
    antes = msg.msgId
    correo.aplicar_cabeceras_del_negocio(msg, Negocio())
    assert msg.msgId == antes
    assert msg.reply_to is None          # un correo con saltos de línea no entra en la cabecera
