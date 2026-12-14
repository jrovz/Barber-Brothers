"""save_image valida con Pillow que el contenido subido sea de verdad una imagen."""
import io
import os

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from app.admin.utils import save_image


@pytest.fixture
def carpeta_uploads(app, tmp_path):
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    return tmp_path


def _imagen(formato):
    datos = io.BytesIO()
    Image.new('RGB', (8, 8), (200, 30, 30)).save(datos, format=formato)
    datos.seek(0)
    return datos


@pytest.mark.parametrize('nombre, formato', [('foto.png', 'PNG'), ('foto.jpg', 'JPEG'), ('foto.webp', 'WEBP')])
def test_guarda_una_imagen_valida(app, carpeta_uploads, nombre, formato):
    with app.test_request_context():
        url = save_image(FileStorage(stream=_imagen(formato), filename=nombre), 'productos')
    assert url and url.startswith('/static/uploads/productos/')
    assert os.path.exists(os.path.join(carpeta_uploads, 'productos', os.path.basename(url)))


def test_rechaza_un_archivo_que_no_es_imagen_aunque_tenga_extension_de_imagen(app, carpeta_uploads):
    falso = FileStorage(stream=io.BytesIO(b'<?php echo "hola"; ?>'), filename='foto.png')
    with app.test_request_context():
        assert save_image(falso, 'productos') is None
    assert os.listdir(os.path.join(carpeta_uploads, 'productos')) == []   # se borró del disco


def test_rechaza_una_extension_no_permitida(app, carpeta_uploads):
    with app.test_request_context():
        assert save_image(FileStorage(stream=_imagen('PNG'), filename='foto.exe'), 'productos') is None
