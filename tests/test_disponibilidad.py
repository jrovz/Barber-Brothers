"""Horarios de barberos en domingo: se pueden configurar y, si no hay horario, el día queda cerrado."""
from datetime import date, datetime, time, timedelta

from app import db
from app.models.barbero import DisponibilidadBarbero, crear_disponibilidad_predeterminada
from tests.conftest import login_as


def _proximo_domingo():
    """Un domingo siempre en el futuro, para no depender del día en que corren las pruebas."""
    dia = date.today() + timedelta(days=7)
    return dia + timedelta(days=(6 - dia.weekday()) % 7)


def _horario_domingo(barbero, inicio=time(10, 0), fin=time(14, 0)):
    db.session.add(DisponibilidadBarbero(
        barbero_id=barbero.id, dia_semana=6, hora_inicio=inicio, hora_fin=fin, activo=True
    ))
    db.session.commit()


def test_admin_puede_crear_horario_de_domingo(client, admin_user, barbero):
    login_as(client, admin_user)
    resp = client.post(f'/admin/barberos/{barbero.id}/disponibilidad', data={
        'dia_semana': '6', 'hora_inicio': '10:00', 'hora_fin': '14:00', 'activo': 'y',
    })
    assert resp.status_code == 302

    disp = DisponibilidadBarbero.query.filter_by(barbero_id=barbero.id).one()
    assert disp.dia_semana == 6
    assert disp.hora_inicio == time(10, 0)
    assert disp.hora_fin == time(14, 0)


def test_api_devuelve_horarios_en_domingo_con_horario(client, barbero, servicio):
    _horario_domingo(barbero)
    domingo = _proximo_domingo().isoformat()

    resp = client.get(f'/api/disponibilidad/{barbero.id}/{domingo}?servicio_id={servicio.id}')
    assert resp.status_code == 200
    horarios = resp.get_json()['horarios']
    assert horarios[0] == '10:00'
    assert '13:30' in horarios
    assert '14:00' not in horarios


def test_domingo_sin_horario_sigue_cerrado(client, barbero, servicio):
    crear_disponibilidad_predeterminada(barbero.id)  # lunes a sábado
    domingo = _proximo_domingo().isoformat()

    resp = client.get(f'/api/disponibilidad/{barbero.id}/{domingo}?servicio_id={servicio.id}')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['horarios'] == []
    assert 'no tiene horario configurado' in data['mensaje']


def test_esta_disponible_en_domingo_respeta_el_horario(app, barbero):
    _horario_domingo(barbero)
    domingo = _proximo_domingo()

    assert barbero.esta_disponible(datetime.combine(domingo, time(11, 0))) is True
    assert barbero.esta_disponible(datetime.combine(domingo, time(15, 0))) is False


def test_esta_disponible_en_domingo_sin_horario_es_falso(app, barbero):
    crear_disponibilidad_predeterminada(barbero.id)  # lunes a sábado
    domingo = _proximo_domingo()

    assert barbero.esta_disponible(datetime.combine(domingo, time(11, 0))) is False


def test_admin_no_puede_crear_horario_con_dia_invalido(client, admin_user, barbero):
    login_as(client, admin_user)
    client.post(f'/admin/barberos/{barbero.id}/disponibilidad', data={
        'dia_semana': '7', 'hora_inicio': '10:00', 'hora_fin': '14:00', 'activo': 'y',
    })

    assert DisponibilidadBarbero.query.filter_by(barbero_id=barbero.id).count() == 0


def test_pagina_de_horarios_ofrece_domingo(client, admin_user, barbero):
    """El síntoma que reportó el cliente: el desplegable de días no mostraba el domingo."""
    login_as(client, admin_user)
    resp = client.get(f'/admin/barberos/{barbero.id}/disponibilidad')
    assert resp.status_code == 200
    assert '<option value="6">Domingo</option>' in resp.get_data(as_text=True)
