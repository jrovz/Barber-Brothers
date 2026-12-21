"""Horarios de barberos en domingo: se pueden configurar y, si no hay horario, el día queda cerrado."""
import re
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


def _estado_del_domingo(client, barbero):
    """Texto accesible ('Con horario' / 'Sin horario') de la fila del domingo en la página de admin."""
    html = client.get(f'/admin/barberos/{barbero.id}/disponibilidad').get_data(as_text=True)
    encontrado = re.search(r'<strong>Domingo</strong>\s*<span class="sr-only">(.*?)</span>', html)
    assert encontrado, 'no se encontró la fila del domingo'
    return encontrado.group(1)


def test_pagina_de_horarios_usa_selector_de_hora(client, admin_user, barbero):
    login_as(client, admin_user)
    html = client.get(f'/admin/barberos/{barbero.id}/disponibilidad').get_data(as_text=True)
    assert re.search(r'<input[^>]*id="hora_inicio"[^>]*type="time"|<input[^>]*type="time"[^>]*id="hora_inicio"', html)
    assert re.search(r'<input[^>]*id="hora_fin"[^>]*type="time"|<input[^>]*type="time"[^>]*id="hora_fin"', html)


def test_domingo_con_tramo_activo_se_marca_con_horario(client, admin_user, barbero):
    _horario_domingo(barbero)
    login_as(client, admin_user)
    assert _estado_del_domingo(client, barbero) == 'Con horario'


def test_domingo_sin_tramos_activos_se_marca_sin_horario(client, admin_user, barbero):
    crear_disponibilidad_predeterminada(barbero.id)  # lunes a sábado: la tabla de días se muestra
    login_as(client, admin_user)
    assert _estado_del_domingo(client, barbero) == 'Sin horario'

    db.session.add(DisponibilidadBarbero(
        barbero_id=barbero.id, dia_semana=6, hora_inicio=time(10, 0), hora_fin=time(14, 0), activo=False
    ))
    db.session.commit()
    assert _estado_del_domingo(client, barbero) == 'Sin horario'
