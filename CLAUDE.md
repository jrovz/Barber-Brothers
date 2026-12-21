# Barber Brothers

Sistema de gestión de una barbería real (repositorio privado del negocio): reservas online, catálogo, panel de administración y panel de barberos. Detalle de arquitectura en `ARCHITECTURE.md`.

## Stack (cerrado)
Python 3.11+, Flask 3.1, SQLAlchemy 2.0, Flask-Migrate, Flask-WTF, Flask-Mail, PostgreSQL (SQLite en memoria en los tests), plantillas Jinja2, HTML/CSS/JavaScript vanilla. En producción: Gunicorn + Nginx en un VPS, sin Docker.

**No añadas frameworks ni librerías** (ni de Python ni de frontend) sin aprobación explícita.

## Comandos
- Entorno: `source venv/bin/activate` y luego `pip install -r requirements.txt`
- Desarrollo: `python -c "from app import create_app; create_app('development').run(debug=True, port=5000)"`. `flask run` **no sirve** para desarrollar: `wsgi.py` fuerza `ProductionConfig`, y la cookie `Secure` rompe el login en http://localhost.
- Tests: `pytest tests/ -v` (lo mismo que la CI en `.github/workflows/tests.yml`)
- Auditoría de dependencias: `pip-audit -r requirements.txt`
- Migraciones: `flask db migrate -m "mensaje"` y luego `flask db upgrade`

## Estructura
- Blueprints: `app/public` (home, reservas), `app/admin` (vistas por dominio en `app/admin/routes/`), `app/barbero`, `app/api`.
- Las rutas de reservas (`/api/disponibilidad/...`, `/api/agendar-cita`, `/confirmar-cita/<token>`) están en `app/public/routes.py`, no en el blueprint `api`.
- Modelos en `app/models/`, middleware en `app/middleware/`, decoradores en `app/utils/decorators.py`.
- Plantillas en `app/templates/`, que heredan de `public_base.html` y `admin_base.html`.

## Reglas
- Todo cambio de modelo lleva su migración. Nunca edites una migración ya aplicada.
- Las rutas de admin usan `@login_required` + `@admin_required`, que es el único punto de control de rol. Hay un test que recorre todas las rutas de `/admin/*` y exige 403.
- Citas: flujo `pendiente_confirmacion` → `confirmada` → `completada`, sin solapamientos.
- Base de datos: `rollback` tras cualquier error. Los workers de Gunicorn no heredan conexiones del proceso maestro. Si la BD está caída, responde 503 con reintento seguro, nunca 500.
- Nunca confíes en la entrada del usuario: una cookie o un formulario manipulado no puede causar un 500. Escapa siempre los datos (nada de `|safe` ni `innerHTML` con datos del usuario) y valida en el servidor, no solo en el cliente.
- Fechas con zona horaria explícita; no uses `datetime.utcnow()`.
- No hagas sobreingeniería: nada de código duplicado ni abstracciones genéricas que el flujo actual no necesita.
- Respeta el estilo existente: nombres y comentarios en español, mensajes de commit `fix:`/`feat:`/`docs:` en español.
- Cada comportamiento nuevo o bug corregido lleva un test en `tests/`.
- `deployment/` contiene scripts para el servidor real: prepáralos, pero **nunca** los ejecutes ni te conectes al VPS.
- No leas ni muestres `.env`.

## Agentes del proyecto
`flask-backend` para el backend, `devops-vps` para el despliegue y `frontend-ui` para las plantillas y el CSS. Antes de hacer commit, pasa los cambios por `tester` y `revisor-codigo`, y también por `seguridad` si tocan login, formularios o cookies.
