"""
Rutas públicas del sitio.

Este módulo define las vistas y endpoints del Blueprint `public` orientados a la
parte pública del sitio: página principal, productos, servicios, checkout de
tienda, contacto, y APIs de soporte para disponibilidad y agenda de citas.

Resumen de rutas y responsabilidades
- Home (`GET /`):
  - Carga sliders activos (si el modelo `Slider` está disponible) en orden.
  - Obtiene productos destacados (últimos por fecha de creación).
  - Lista barberos activos y servicios activos (ordenados por `orden`, `nombre`).
  - Genera un rango de fechas próximas para el calendario de cita.
  - Renderiza `templates/public/Home.html`.

- About (`GET /about`):
  - Redirige (301) a la sección `#about-section` de la home; no hay página aparte.

- Contacto (`GET/POST /contacto`):
  - Muestra formulario de contacto (GET) y persiste `Cliente` y `Mensaje` (POST).
  - Realiza `flush()` para obtener IDs y `commit()` con manejo básico de errores.
  - Renderiza `contacto.html` en GET; retorna estado 201 en POST exitoso.

- Productos (`GET /productos`):
  - Construye `categorias_con_productos` agrupando productos activos por
    `Categoria` para la vista pública.
  - Renderiza `templates/public/productos.html`.

- Checkout y confirmación de pedido:
  - `GET/POST /checkout`: Usa `CheckoutForm` para datos del cliente y carrito
    (JSON en `cart_data`). Crea `Pedido` y `PedidoItem`, calcula totales y
    confirma transacción. Renderiza `templates/public/checkout.html`.
  - `GET /confirmacion-pedido/<pedido_id>`: Muestra `templates/public/confirmacion_pedido.html`.

- Servicios (`GET /servicios`):
  - Verifica conectividad y lista solo `Servicio` activos.
  - Renderiza `templates/public/servicios.html`.

- API: Servicio (`GET /api/servicio/<servicio_id>`):
  - Retorna JSON con datos de un servicio activo, precio formateado con
    `utils.format_cop`, imagen principal y galería (`get_imagenes_activas`).

- API: Disponibilidad (`GET /api/disponibilidad/<barbero_id>/<fecha>`):
  - Calcula horarios disponibles para un barbero y fecha dada (YYYY-MM-DD),
    considerando la duración del servicio (`get_duracion_minutos`) y su
    disponibilidad horaria. Devuelve lista de strings de horas y mensaje.

- API: Agendar Cita (`POST /api/agendar-cita`):
  - Valida datos obligatorios, calcula rango horario de la nueva cita y verifica
    solapamientos con citas existentes del día (confirmadas o pendientes).
  - Crea/actualiza `Cliente`, crea `Cita` con duración del servicio y estado
    inicial `pendiente_confirmacion`. Genera token y envía correo de
    confirmación (`send_appointment_confirmation_email`). Responde JSON.

- Confirmar Cita (`GET /confirmar-cita/<token>`):
  - Verifica token y expira/valida. Doble verificación de conflicto: si el
    slot ya está tomado, marca la cita como cancelada por conflicto; si no, la
    confirma y persiste. Renderiza `templates/public/confirmation_status.html`.

Dependencias clave
- Modelos: `Producto`, `Categoria`, `Servicio`, `Barbero`, `DisponibilidadBarbero`,
  `Cliente`, `Mensaje`, `Cita`, `Pedido`, `PedidoItem`, `Slider` (opcional).
- Formularios: `CheckoutForm` (en `app/public/forms.py`).
- Utilidades: `send_appointment_confirmation_email`, `utils.format_cop`.
- Plantillas: `public/Home.html`, `public/productos.html`, `public/servicios.html`,
  `public/checkout.html`, `public/confirmacion_pedido.html`,
  `public/confirmation_status.html`, `contacto.html`.

Seguridad y notas
- Rutas públicas sin autenticación. La integridad se asegura con validaciones de
  servidor y verificación de solapamientos al agendar.
- El modelo `Slider` es opcional: si no está disponible, se procede con lista
  vacía. Existen logs/prints de depuración en `home()` y APIs para diagnóstico.
"""
from flask import render_template, request, redirect, url_for, flash, jsonify, current_app, make_response, Response, g
from datetime import datetime
from flask_login import login_required, current_user
from app.public import bp
from app.models.producto import Producto
from app.models.cliente import Cliente, Mensaje, Cita
from app.models.servicio import Servicio # Asegúrate de que este modelo existe
from app.models.barbero import Barbero, DisponibilidadBarbero
from app.models.categoria import Categoria # <<< IMPORT Categoria MODEL
from app.models.pedido import Pedido  # Necesario para confirmacion_pedido
try:
    from app.models.slider import Slider
except Exception as e:
    print(f"Warning: No se pudo importar el modelo Slider: {e}")
    Slider = None
from app.models.email import send_appointment_confirmation_email # Importar la función de envío
from sqlalchemy.exc import OperationalError, InterfaceError, SQLAlchemyError
from app.utils.error_handler import respuesta_bd_no_disponible
from app.utils.cumpleanos import hoy_del_negocio
from app import db, csrf
from datetime import datetime, timedelta, time, timezone
from flask import send_from_directory
from app.utils.decorators import requiere_tienda
from flask import Response

@bp.route('/privacidad')
def privacidad():
    """Renderiza la página de política de privacidad."""
    return render_template('public/privacidad.html', now=datetime.utcnow())

@bp.route('/terminos')
def terminos():
    """Renderiza la página de términos y condiciones."""
    return render_template('public/terminos.html', now=datetime.utcnow())

@bp.route('/cookies')
def cookies():
    """Renderiza la página de política de cookies."""
    return render_template('public/cookies.html', now=datetime.utcnow())

# Sitemap duplicado eliminado - usando sitemap_xml() en su lugar

# Redirecciones 301 para canonicalización SEO - Simplificadas
@bp.route('/index')
@bp.route('/home')
@bp.route('/inicio')
def redirect_to_home():
    """Redirecciona variantes de URL a la página home canónica"""
    return redirect(url_for('public.home'), code=301)

@bp.route('/')
def home():
    # Verificar canonicalización - redireccionar si hay trailing slash
    if request.path != '/' and request.path.endswith('/'):
        return redirect(url_for('public.home'), code=301)
    
    # Inicializar todas las variables al principio para evitar errores
    featured_products = []
    barberos = []
    servicios = []
    servicios_por_barbero = {}
    fechas_disponibles = []
    sliders = []
    
    # NUEVO: Cargar personalización comercial
    from app.utils.business_cookies import BusinessCookieManager, ConversionOptimizer
    from app.utils.cart_optimizer import CartOptimizer
    from flask import g
    
    personalization_data = getattr(g, 'personalization', BusinessCookieManager.get_personalization_data())
    smart_recommendations = getattr(g, 'smart_recommendations', ConversionOptimizer.get_smart_recommendations())
    conversion_probability = getattr(g, 'conversion_probability', BusinessCookieManager.calculate_conversion_probability())
    
    try:
        # Obtener sliders activos ordenados por orden
        if Slider is not None:
            sliders = Slider.get_active_slides_ordered()
        else:
            print("Warning: Modelo Slider no disponible, usando lista vacía")
            sliders = []
        
        # Productos destacados
        # CORREGIDO: Usar 'creado' en lugar de 'created_at'
        featured_products = Producto.query.order_by(Producto.creado.desc()).limit(3).all() 
        
        # --- START REFINED DEBUG ---
        print("--- DEBUG: Querying ALL Barberos ---")
        all_barberos = Barbero.query.all()
        print(f"Total barberos found (before filter): {len(all_barberos)}")
        for b in all_barberos:
            # Imprimir valor y tipo del campo activo
            print(f"  ID: {b.id}, Nombre: {b.nombre}, Activo (DB value): {b.activo}, Type: {type(b.activo)}")
            
        print("--- DEBUG: Querying ACTIVE Barberos ---")
        barberos = Barbero.query.filter_by(activo=True).all()
        print(f"Barberos found with filter_by(activo=True): {len(barberos)}")
        for b in barberos:
            print(f"  Active Barbero ID: {b.id}, Nombre: {b.nombre}")

        print("--- DEBUG: Querying ALL Servicios ---")
        all_servicios = Servicio.query.all()
        print(f"Total servicios found (before filter): {len(all_servicios)}")
        for s in all_servicios:
             # Imprimir valor y tipo del campo activo
             print(f"  ID: {s.id}, Nombre: {s.nombre}, Activo (DB value): {s.activo}, Type: {type(s.activo)}")

        print("--- DEBUG: Querying ACTIVE Servicios ---")
        servicios = Servicio.query.filter_by(activo=True).order_by(Servicio.orden.asc(), Servicio.nombre.asc()).all()
        print(f"Servicios found with filter_by(activo=True): {len(servicios)}")
        for s in servicios:
            print(f"  Active Servicio ID: {s.id}, Nombre: {s.nombre}")
        # --- END REFINED DEBUG ---

        # Precios/servicios por barbero, precargados en el servidor para el
        # selector de tarjetas: así el precio que se muestra es siempre
        # exactamente el que calculará /api/agendar-cita (misma función),
        # sin depender de una llamada AJAX posterior.
        from app.utils.pricing import obtener_servicios_barbero
        servicios_por_barbero = {
            b.id: [item for item in obtener_servicios_barbero(b.id) if item['activo']]
            for b in barberos
        }

        # Generar fechas para el calendario
        hoy = datetime.now().date()
        fechas_disponibles = [hoy + timedelta(days=i) for i in range(60)]
        
    except Exception as e:
        print(f"Error in home(): {str(e)}")
        import traceback
        traceback.print_exc()
    
    # Final check before rendering
    print(f"--- FINAL CHECK before render ---")
    print(f"Barberos to template: {len(barberos)}")
    print(f"Servicios to template: {len(servicios)}")
    
    # Eliminar los prints de depuración anteriores si aún existen
    # print(f"Enviando a template: {len(barberos)} barberos, {len(servicios)} servicios")
    # print("--- DEBUG HOME ---")
    # ... (eliminar bucles for anteriores) ...
    # print("--- FIN DEBUG HOME ---")
    
    # NUEVO: Personalizar contenido basado en cookies comerciales
    # Reorganizar barberos si hay preferencias
    if personalization_data.get('preferences', {}).get('barbero_favorito'):
        fav_barbero_id = personalization_data['preferences']['barbero_favorito']
        barbero_favorito = next((b for b in barberos if b.id == fav_barbero_id), None)
        if barbero_favorito:
            barberos = [barbero_favorito] + [b for b in barberos if b.id != fav_barbero_id]
    
    # Reorganizar servicios si hay preferencias
    if personalization_data.get('preferences', {}).get('servicio_favorito'):
        fav_servicio_id = personalization_data['preferences']['servicio_favorito']
        servicio_favorito = next((s for s in servicios if s.id == fav_servicio_id), None)
        if servicio_favorito:
            servicios = [servicio_favorito] + [s for s in servicios if s.id != fav_servicio_id]
    
    # Productos recomendados basados en visualizaciones
    productos_recomendados = []
    if smart_recommendations.get('show_quick_booking'):
        recommended_product_ids = CartOptimizer.get_smart_recommendations(limit=3)
        if recommended_product_ids:
            productos_recomendados = Producto.query.filter(
                Producto.id.in_(recommended_product_ids[:3])
            ).all()
    
    # Datos de personalización para el template
    personalization_context = {
        'is_returning_customer': personalization_data.get('client', {}).get('is_returning', False),
        'conversion_probability': conversion_probability,
        'show_quick_booking': smart_recommendations.get('show_quick_booking', False),
        'suggested_barbero_id': smart_recommendations.get('suggested_barbero'),
        'suggested_servicio_id': smart_recommendations.get('suggested_servicio'),
        'suggested_time_slots': smart_recommendations.get('suggested_time_slots', []),
        'total_reservas': personalization_data.get('preferences', {}).get('total_reservas', 0),
        'client_name': personalization_data.get('client', {}).get('nombre', ''),
    }

    return render_template('public/Home.html',
                          featured_products=featured_products,
                          barberos=barberos,
                          servicios=servicios,
                          servicios_por_barbero=servicios_por_barbero,
                          fechas_disponibles=fechas_disponibles,
                          sliders=sliders,
                          productos_recomendados=productos_recomendados,
                          personalization=personalization_context)


@bp.route('/ads.txt')
def ads_txt():
    """Sirve el archivo ads.txt desde la carpeta static para verificación de AdSense."""
    try:
        return send_from_directory(current_app.static_folder, 'ads.txt', mimetype='text/plain')
    except Exception as e:
        current_app.logger.error(f"ads.txt no encontrado o error al servirlo: {e}")
        return ('Not Found', 404)

@bp.route('/robots.txt')
def robots_txt():
    """Sirve el archivo robots.txt optimizado para SEO."""
    try:
        from flask import Response
        
        robots_content = f"""User-agent: *
Allow: /

# Permitir acceso a archivos de estilo y scripts
Allow: /static/css/
Allow: /static/js/
Allow: /static/images/
Allow: /static/favicon.svg
Allow: /static/logo.png

# Bloquear panel de administración
Disallow: /admin/
Disallow: /barbero/

# Bloquear API interna
Disallow: /api/

# Bloquear archivos de configuración
Disallow: /.env
Disallow: /config/

# Bloquear carpetas del sistema
Disallow: /instance/
Disallow: /logs/
Disallow: /migrations/
Disallow: /venv/

# Bloquear variantes de URL para evitar contenido duplicado
Disallow: /index
Disallow: /index.html
Disallow: /home
Disallow: /inicio
Disallow: /service
Disallow: /services
Disallow: /servicio
Disallow: /product
Disallow: /products
Disallow: /producto
Disallow: /tienda
Disallow: /shop

# Sitemap - URL canónica (usando sitemap_xml)
Sitemap: {request.url_root.rstrip('/')}/sitemap.xml

# Información de rastreo
Crawl-delay: 1"""

        return Response(robots_content, mimetype='text/plain')
    except Exception as e:
        current_app.logger.error(f"Error al generar robots.txt: {e}")
        return ('Error', 500)

@bp.route('/sitemap.xml')
def sitemap_xml():
    """Genera sitemap.xml dinámico para mejor indexación SEO."""
    try:
        from flask import Response
        from datetime import datetime
        
        # URLs estáticas principales - OPTIMIZADAS para canonicalización
        static_urls = [
            {
                'loc': url_for('public.home', _external=True).rstrip('/'),
                'changefreq': 'daily',
                'priority': '1.0',
                'lastmod': datetime.now().strftime('%Y-%m-%d')
            },
            {
                'loc': url_for('public.servicios', _external=True).rstrip('/'),
                'changefreq': 'weekly',
                'priority': '0.9',
                'lastmod': datetime.now().strftime('%Y-%m-%d')
            },
            {
                'loc': url_for('public.contact', _external=True).rstrip('/'),
                'changefreq': 'monthly',
                'priority': '0.7',
                'lastmod': datetime.now().strftime('%Y-%m-%d')
            }
        ]

        # URLs dinámicas de servicios (con manejo de errores)
        try:
            from app.models.servicio import Servicio
            servicios = Servicio.query.filter_by(activo=True).all()
            for servicio in servicios:
                static_urls.append({
                    'loc': url_for('public.servicios', _external=True) + f'#servicio-{servicio.id}',
                    'changefreq': 'monthly',
                    'priority': '0.6',
                    'lastmod': servicio.fecha_actualizacion.strftime('%Y-%m-%d') if hasattr(servicio, 'fecha_actualizacion') and servicio.fecha_actualizacion else datetime.now().strftime('%Y-%m-%d')
                })
        except Exception as e:
            current_app.logger.warning(f"No se pudieron cargar servicios para sitemap: {e}")

        # La tienda (productos y categorías) solo se indexa si el negocio la tiene activa
        if g.negocio.tienda_activa:
            static_urls.append({
                'loc': url_for('public.productos', _external=True).rstrip('/'),
                'changefreq': 'weekly',
                'priority': '0.8',
                'lastmod': datetime.now().strftime('%Y-%m-%d')
            })

        # URLs dinámicas de productos (con manejo de errores)
        try:
            from app.models.producto import Producto
            productos = Producto.query.filter_by(activo=True).all() if g.negocio.tienda_activa else []
            for producto in productos:
                static_urls.append({
                    'loc': url_for('public.productos', _external=True) + f'#producto-{producto.id}',
                    'changefreq': 'monthly',
                    'priority': '0.5',
                    'lastmod': producto.fecha_actualizacion.strftime('%Y-%m-%d') if hasattr(producto, 'fecha_actualizacion') and producto.fecha_actualizacion else datetime.now().strftime('%Y-%m-%d')
                })
        except Exception as e:
            current_app.logger.warning(f"No se pudieron cargar productos para sitemap: {e}")

        # URLs dinámicas de categorías (con manejo de errores)
        try:
            from app.models.categoria import Categoria
            categorias = Categoria.query.filter_by(activo=True).all() if g.negocio.tienda_activa else []
            for categoria in categorias:
                static_urls.append({
                    'loc': url_for('public.productos', _external=True) + f'#categoria-{categoria.id}',
                    'changefreq': 'monthly',
                    'priority': '0.4',
                    'lastmod': datetime.now().strftime('%Y-%m-%d')
                })
        except Exception as e:
            current_app.logger.warning(f"No se pudieron cargar categorías para sitemap: {e}")

        # Construir XML del sitemap
        sitemap_xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
        sitemap_xml += '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        
        for url_info in static_urls:
            sitemap_xml += '  <url>\n'
            sitemap_xml += f'    <loc>{url_info["loc"]}</loc>\n'
            sitemap_xml += f'    <changefreq>{url_info["changefreq"]}</changefreq>\n'
            sitemap_xml += f'    <priority>{url_info["priority"]}</priority>\n'
            sitemap_xml += f'    <lastmod>{url_info["lastmod"]}</lastmod>\n'
            sitemap_xml += '  </url>\n'
        
        sitemap_xml += '</urlset>'

        return Response(sitemap_xml, mimetype='application/xml')
        
    except Exception as e:
        current_app.logger.error(f"Error al generar sitemap.xml: {e}")
        # Fallback: sitemap básico solo con URLs estáticas
        try:
            basic_sitemap = '''<?xml version="1.0" encoding="UTF-8"?>
                                    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
                                    <url>
                                        <loc>''' + url_for('public.home', _external=True).rstrip('/') + '''</loc>
                                        <changefreq>daily</changefreq>
                                        <priority>1.0</priority>
                                        <lastmod>''' + datetime.now().strftime('%Y-%m-%d') + '''</lastmod>
                                    </url>
                                    <url>
                                        <loc>''' + url_for('public.servicios', _external=True).rstrip('/') + '''</loc>
                                        <changefreq>weekly</changefreq>
                                        <priority>0.9</priority>
                                        <lastmod>''' + datetime.now().strftime('%Y-%m-%d') + '''</lastmod>
                                    </url>
                                    ''' + ('''<url>
                                        <loc>''' + url_for('public.productos', _external=True).rstrip('/') + '''</loc>
                                        <changefreq>weekly</changefreq>
                                        <priority>0.8</priority>
                                        <lastmod>''' + datetime.now().strftime('%Y-%m-%d') + '''</lastmod>
                                    </url>''' if g.negocio.tienda_activa else '') + '''
                                    </urlset>'''
            return Response(basic_sitemap, mimetype='application/xml')
        except Exception as e2:
            current_app.logger.error(f"Error en sitemap fallback: {e2}")
            return Response("Error generating sitemap", status=500)

@bp.route('/sitemap-index.xml')
def sitemap_index():
    """Genera un sitemap index para organizar múltiples sitemaps."""
    try:
        from flask import Response
        from datetime import datetime
        
        sitemap_index_xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
        sitemap_index_xml += '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        sitemap_index_xml += '  <sitemap>\n'
        sitemap_index_xml += f'    <loc>{url_for("public.sitemap_xml", _external=True)}</loc>\n'
        sitemap_index_xml += f'    <lastmod>{datetime.now().strftime("%Y-%m-%d")}</lastmod>\n'
        sitemap_index_xml += '  </sitemap>\n'
        sitemap_index_xml += '</sitemapindex>'
        
        return Response(sitemap_index_xml, mimetype='application/xml')
        
    except Exception as e:
        current_app.logger.error(f"Error al generar sitemap index: {e}")
        return ('Error', 500)

@bp.route('/favicon.ico')
def favicon():
    """Sirve el archivo favicon.ico desde la carpeta static."""
    try:
        return send_from_directory(current_app.static_folder, 'favicon.svg', mimetype='image/svg+xml')
    except Exception as e:
        current_app.logger.error(f"Error al servir favicon: {e}")
        # Fallback: intentar con favicon.ico si existe
        try:
            return send_from_directory(current_app.static_folder, 'favicon.ico', mimetype='image/x-icon')
        except:
            return ('Favicon not found', 404)

@bp.route('/google<codigo>.html')
def google_verification(codigo):
    """Sirve el archivo de verificación de Google Search Console del negocio actual."""
    archivo = f'google{codigo}.html'
    if not g.negocio.google_verificacion or archivo != g.negocio.google_verificacion:
        return ('Not Found', 404)
    return Response(f'google-site-verification: {archivo}', mimetype='text/plain')

@bp.route('/about')
def about():
    # No existe una página "Nosotros" aparte: esa información está en la sección #about-section
    # de la home. Antes esta ruta renderizaba una plantilla inexistente y daba error 500 siempre.
    return redirect(url_for('public.home', _anchor='about-section'), code=301)

@bp.route('/contacto', methods=['GET', 'POST'])
def contact():
    if request.method == 'POST':
        # Guardar mensaje en la base de datos
        nuevo_cliente = Cliente(
            nombre=request.form.get('nombre'),
            email=request.form.get('email'),
            telefono=request.form.get('telefono')
        )
        
        db.session.add(nuevo_cliente)
        db.session.flush()  # Para obtener el ID antes del commit final
        
        nuevo_mensaje = Mensaje(
            cliente_id=nuevo_cliente.id,
            asunto=request.form.get('asunto'),
            mensaje=request.form.get('mensaje')
        )
        
        db.session.add(nuevo_mensaje)
        db.session.commit()
        
        return 'Formulario enviado correctamente', 201
    return render_template("contacto.html")

# Redirecciones para productos - Simplificadas
@bp.route('/product')
@bp.route('/products')
@bp.route('/producto')
@bp.route('/tienda')
@requiere_tienda
def redirect_to_productos():
    """Redirecciona variantes de URL a la página productos canónica"""
    return redirect(url_for('public.productos'), code=301)

@bp.route('/productos')
@requiere_tienda
def productos():
    """Página de productos agrupados por categoría."""
    
    # Verificar canonicalización - redireccionar si hay trailing slash
    if request.path.endswith('/'):
        return redirect(url_for('public.productos'), code=301)
    
    categorias_con_productos = [] # Nueva estructura para pasar a la plantilla

    try:
        # Obtener todas las categorías ordenadas por nombre
        todas_categorias = Categoria.query.order_by(Categoria.nombre).all()
        
        for categoria in todas_categorias:
            # Obtener productos activos para esta categoría
            # Asumiendo que Producto tiene una relación llamada 'categoria_rel' y un campo 'activo'
            productos_activos = Producto.query.filter_by(
                categoria_id=categoria.id, 
                activo=True
            ).order_by(Producto.nombre).all()
            
            # Si la categoría tiene productos activos, añadirla a la lista
            if productos_activos:
                categorias_con_productos.append({
                    'categoria': categoria, # Pasamos el objeto categoría completo
                    'productos': productos_activos
                })
                
    except Exception as e:
        flash(f"Error al cargar productos: {str(e)}", "danger")
        # Log the error for debugging
        current_app.logger.error(f"Error in /productos route: {e}")

    return render_template(
        'public/productos.html',
        categorias_con_productos=categorias_con_productos # Pasamos la nueva estructura
    )

@bp.route('/checkout', methods=['GET', 'POST'])
@requiere_tienda
def checkout():
    from app.public.forms import CheckoutForm
    from app.models.pedido import Pedido, PedidoItem
    from app.models.producto import Producto
    import json
    
    form = CheckoutForm()
    
    if request.method == 'POST':
        if form.validate_on_submit():
            try:
                # Obtener datos del carrito desde el formulario
                cart_data = request.form.get('cart_data')
                if not cart_data:
                    flash('El carrito está vacío', 'error')
                    return redirect(url_for('public.checkout'))
                
                cart_items = json.loads(cart_data)
                
                if not cart_items:
                    flash('El carrito está vacío', 'error')
                    return redirect(url_for('public.checkout'))
                
                # Crear el pedido
                nuevo_pedido = Pedido(
                    numero_pedido=f"PED{datetime.now().strftime('%Y%m%d%H%M%S')}",
                    cliente_nombre=form.nombre.data,
                    cliente_email=form.email.data,
                    cliente_telefono=form.telefono.data,
                    notas=form.notas.data,
                    total=0  # Se calculará después
                )
                
                db.session.add(nuevo_pedido)
                db.session.flush()  # Para obtener el ID
                
                # Procesar items del carrito
                total_pedido = 0
                for item in cart_items:
                    producto = Producto.query.get(item['id'])
                    if producto:
                        cantidad = int(item['quantity'])
                        subtotal = float(producto.precio) * cantidad
                        
                        pedido_item = PedidoItem(
                            pedido_id=nuevo_pedido.id,
                            producto_id=producto.id,
                            producto_nombre=producto.nombre,
                            producto_precio=producto.precio,
                            cantidad=cantidad,
                            subtotal=subtotal
                        )
                        
                        db.session.add(pedido_item)
                        total_pedido += subtotal
                
                # Actualizar el total del pedido
                nuevo_pedido.total = total_pedido
                db.session.commit()
                
                # NUEVO: Procesar cookies comerciales para e-commerce
                response = make_response(redirect(url_for('public.confirmacion_pedido', pedido_id=nuevo_pedido.id)))
                
                from app.utils.cart_optimizer import CartOptimizer
                from app.utils.business_cookies import BusinessCookieManager
                
                # Limpiar carrito persistente después de compra exitosa
                response.set_cookie('persistent_cart', '', expires=0)
                
                # Guardar datos del cliente para futuras compras
                client_data = {
                    'nombre': form.nombre.data,
                    'email': form.email.data,
                    'telefono': form.telefono.data
                }
                BusinessCookieManager.save_client_data_smart(response, client_data)
                
                # Tracking de conversión de compra
                response = BusinessCookieManager.update_booking_step(
                    response, 'purchase_completed', {
                        'pedido_id': nuevo_pedido.id,
                        'total_compra': float(total_pedido),
                        'items_cantidad': len(cart_items),
                        'conversion_time': datetime.now().isoformat()
                    }
                )
                
                flash('¡Pedido creado exitosamente!', 'success')
                return response
                
            except Exception as e:
                db.session.rollback()
                flash('Error al procesar el pedido. Intenta de nuevo.', 'error')
                print(f"Error en checkout: {e}")
    
    return render_template('public/checkout.html', form=form)

@bp.route('/confirmacion-pedido/<int:pedido_id>')
@requiere_tienda
def confirmacion_pedido(pedido_id):
    pedido = Pedido.query.get_or_404(pedido_id)
    return render_template('public/confirmacion_pedido.html', pedido=pedido)

# Redirecciones para servicios - Simplificadas
@bp.route('/service')
@bp.route('/services')
def redirect_to_servicios():
    """Redirecciona variantes de URL a la página servicios canónica"""
    return redirect(url_for('public.servicios'), code=301)

@bp.route('/servicios')
def servicios():
    # Verificar canonicalización - redireccionar si hay trailing slash
    if request.path.endswith('/'):
        return redirect(url_for('public.servicios'), code=301)
    
    try:
        # Inicializar servicios con una lista vacía por si acaso falla
        servicios_activos = []
        
        # Intentar verificar la conexión a la base de datos primero
        from sqlalchemy.sql import text
        from app import db
        db.session.execute(text("SELECT 1"))
        print("Conexión a la base de datos verificada correctamente")
        
        # Obtener solo los servicios marcados como activos
        print("Consultando servicios activos...")
        servicios_activos = Servicio.query.filter_by(activo=True).order_by(Servicio.nombre).all()
        print(f"Servicios encontrados: {len(servicios_activos)}")
        
        return render_template("public/servicios.html", 
                            servicios=servicios_activos)
    except Exception as e:
        print(f"Error al consultar servicios: {str(e)}")
        import traceback
        traceback.print_exc()
        # Devolver una lista vacía en caso de error para no romper la página
        return render_template("public/servicios.html", 
                            servicios=[], error_msg=f"No se pudieron cargar los servicios: {str(e)}")

@bp.route('/api/servicio/<int:servicio_id>')
def get_servicio_data(servicio_id):
    """API endpoint para obtener datos de un servicio específico.
    
    Query params:
        barbero_id (int, optional): ID del barbero para obtener precio personalizado
    """
    try:
        servicio = Servicio.query.filter_by(id=servicio_id, activo=True).first()
        if not servicio:
            return jsonify({'error': 'Servicio no encontrado'}), 404
        
        # Formatear el precio usando la función format_cop
        from app.utils import format_cop
        from app.utils.pricing import obtener_precio_servicio
        
        # Obtener barbero_id del query parameter (opcional)
        barbero_id = request.args.get('barbero_id', type=int)
        
        # Calcular precio según el barbero seleccionado
        activo_para_barbero = True
        if barbero_id:
            precio_info = obtener_precio_servicio(barbero_id, servicio_id)
            if precio_info:
                activo_para_barbero = precio_info['servicio_activo_para_barbero']
                precio_base = float(precio_info['precio_base'])
                if activo_para_barbero:
                    precio_valor = float(precio_info['precio'])
                    es_personalizado = precio_info['es_personalizado']
                else:
                    precio_valor = precio_base
                    es_personalizado = False
            else:
                precio_valor = float(servicio.precio)
                precio_base = float(servicio.precio)
                es_personalizado = False
        else:
            # Sin barbero seleccionado, usar precio base
            precio_valor = float(servicio.precio)
            precio_base = float(servicio.precio)
            es_personalizado = False
        
        # Obtener todas las imágenes del servicio
        imagenes_galeria = servicio.get_imagenes_activas()
        imagenes_urls = [img.ruta_imagen for img in imagenes_galeria] if imagenes_galeria else []
        
        # Si no hay imágenes en la galería, usar imagen_url como fallback
        if not imagenes_urls and servicio.imagen_url:
            imagenes_urls = [servicio.imagen_url]
        
        servicio_data = {
            'id': servicio.id,
            'nombre': servicio.nombre,
            'descripcion': servicio.descripcion or 'Sin descripción disponible',
            'precio_formateado': format_cop(precio_valor),
            'precio_valor': precio_valor,
            'precio_base': precio_base,
            'es_precio_personalizado': es_personalizado,
            'activo_para_barbero': activo_para_barbero,
            'duracion_estimada': servicio.duracion_estimada,
            'duracion_minutos': servicio.get_duracion_minutos(),
            'imagen_url': servicio.get_imagen_principal(),  # Imagen principal para compatibilidad
            'imagenes': imagenes_urls,  # Array de todas las imágenes
            'total_imagenes': len(imagenes_urls),
            'activo': servicio.activo
        }
        
        return jsonify(servicio_data)
        
    except Exception as e:
        current_app.logger.error(f"Error al obtener datos del servicio {servicio_id}: {e}")
        return jsonify({'error': 'Error interno del servidor'}), 500

@bp.route('/api/barbero/<int:barbero_id>/servicios')
def get_servicios_barbero(barbero_id):
    """API endpoint para obtener todos los servicios con precios para un barbero específico.
    
    Retorna lista de servicios activos con el precio correspondiente al barbero.
    Si el barbero tiene precio personalizado, se usa ese; de lo contrario, precio base.
    """
    try:
        from app.utils import format_cop
        from app.utils.pricing import obtener_servicios_barbero
        
        barbero = Barbero.query.get(barbero_id)
        if not barbero or not barbero.activo:
            return jsonify({'error': 'Barbero no encontrado o inactivo'}), 404
        
        servicios_info = obtener_servicios_barbero(barbero_id)
        
        servicios_data = []
        for item in servicios_info:
            if item['activo']:  # Solo incluir servicios activos para este barbero
                servicio = item['servicio']
                servicios_data.append({
                    'id': servicio.id,
                    'nombre': servicio.nombre,
                    'precio_valor': float(item['precio_final']),
                    'precio_formateado': format_cop(item['precio_final']),
                    'precio_base': float(servicio.precio),
                    'es_precio_personalizado': item['precio_personalizado'] is not None,
                    'duracion_estimada': servicio.duracion_estimada,
                    'duracion_minutos': servicio.get_duracion_minutos()
                })
        
        return jsonify({
            'barbero_id': barbero_id,
            'barbero_nombre': barbero.nombre,
            'servicios': servicios_data,
            'total': len(servicios_data)
        })
        
    except (OperationalError, InterfaceError) as e:
        return respuesta_bd_no_disponible(e, reintentar=True)
    except Exception as e:
        current_app.logger.error(f"Error al obtener servicios del barbero {barbero_id}: {e}")
        return jsonify({'error': 'Error interno del servidor'}), 500


# @bp.route('/barberos/<int:id>/disponibilidad', methods=['GET', 'POST'])
# @login_required
# def gestionar_disponibilidad(id):
#     if not current_user.is_admin():
#         abort(403)
    
#     barbero = Barbero.query.get_or_404(id)
#     form = DisponibilidadForm()
    
#     if form.validate_on_submit():
#         # Convertir strings a objetos time
#         from datetime import datetime
#         hora_inicio = datetime.strptime(form.hora_inicio.data, '%H:%M').time()
#         hora_fin = datetime.strptime(form.hora_fin.data, '%H:%M').time()
        
#         disponibilidad = DisponibilidadBarbero(
#             barbero_id=barbero.id,
#             dia_semana=form.dia_semana.data,
#             hora_inicio=hora_inicio,
#             hora_fin=hora_fin,
#             activo=form.activo.data
#         )
        
#         db.session.add(disponibilidad)
#         try:
#             db.session.commit()
#             flash('Disponibilidad añadida correctamente', 'success')
#         except Exception as e:
#             db.session.rollback()
#             flash(f'Error al añadir disponibilidad: {str(e)}', 'danger')
            
#         return redirect(url_for('admin.gestionar_disponibilidad', id=barbero.id))
    
#     # Mostrar disponibilidad actual
#     disponibilidades = DisponibilidadBarbero.query.filter_by(barbero_id=barbero.id).order_by(DisponibilidadBarbero.dia_semana).all()
    
#     return render_template('admin/disponibilidad.html', 
#                            title=f'Disponibilidad de {barbero.nombre}',
#                            form=form,
#                            barbero=barbero,
#                            disponibilidades=disponibilidades)

@bp.route('/api/disponibilidad/<int:barbero_id>/<string:fecha>')
def disponibilidad_barbero(barbero_id, fecha):
    """
    Obtiene los horarios disponibles para un barbero en una fecha específica,
    considerando la duración de un servicio.

    Args:
        barbero_id (int): ID del barbero.
        fecha (str): Fecha en formato YYYY-MM-DD.

    Query Params:
        servicio_id (int): ID del servicio seleccionado.
    """
    try:
        fecha_dt = datetime.strptime(fecha, '%Y-%m-%d').date()
        barbero = Barbero.query.get_or_404(barbero_id)

        servicio_id = request.args.get('servicio_id', type=int)
        validate_slot = request.args.get('validate_slot')  # Para validación en tiempo real
        duracion_servicio = 30 

        if servicio_id:
            servicio = Servicio.query.get(servicio_id)
            if servicio:
                duracion_servicio = servicio.get_duracion_minutos()
                current_app.logger.info(f"Servicio '{servicio.nombre}': {duracion_servicio} minutos")
            else:
                current_app.logger.warning(f"Servicio con ID {servicio_id} no encontrado. Usando duración por defecto.")
        else:
            current_app.logger.warning("No se proporcionó servicio_id. Usando duración por defecto.")

        # Limpiar citas expiradas antes de obtener horarios para tener datos actualizados
        try:
            citas_limpiadas = Cita.limpiar_citas_expiradas()
            if citas_limpiadas > 0:
                current_app.logger.info(f"Limpieza automática: {citas_limpiadas} citas expiradas")
        except Exception as e:
            current_app.logger.warning(f"Error en limpieza automática de citas: {e}")

        # Debug detallado
        current_app.logger.info(f"Solicitando horarios disponibles para barbero {barbero.id}, fecha {fecha_dt}, duración {duracion_servicio}min")
        
        try:
            horarios_obj_list = barbero.obtener_horarios_disponibles(fecha_dt, duracion_servicio)
            current_app.logger.info(f"Horarios obtenidos: {len(horarios_obj_list)} slots")
            
            # Debug: Mostrar cada slot obtenido
            for i, slot in enumerate(horarios_obj_list[:5]):  # Primeros 5 para no llenar el log
                current_app.logger.debug(f"Slot {i+1}: {slot}")
                
            horarios_disponibles_str = []
            if horarios_obj_list:
                for slot in horarios_obj_list:
                    if slot['disponible']:
                        horarios_disponibles_str.append(slot['hora'])
                        
            current_app.logger.info(f"Slots disponibles finales: {len(horarios_disponibles_str)}")
        except Exception as slot_error:
            current_app.logger.error(f"Error procesando slots: {str(slot_error)}", exc_info=True)
            raise
        
        mensaje_respuesta = f'Horarios disponibles para {barbero.nombre} el {fecha}'
        if not horarios_disponibles_str: # Comprobar la lista de strings filtrada
             disponibilidades_dia = barbero.get_disponibilidad_por_dia(fecha_dt.weekday())
             if not disponibilidades_dia:
                 mensaje_respuesta = f"{barbero.nombre} no tiene horario configurado para este día."
             else:
                 mensaje_respuesta = f"No hay horarios disponibles para {barbero.nombre} el {fecha} con duración de {duracion_servicio} min."

        # Logging mejorado para debugging
        current_app.logger.info(f"Disponibilidad solicitada - Barbero: {barbero.nombre}, Fecha: {fecha}, "
                               f"Servicio: {servicio_id}, Duración: {duracion_servicio}min, "
                               f"Horarios encontrados: {len(horarios_disponibles_str)}")
        
        # Si se está validando un slot específico, verificar si está disponible
        if validate_slot and validate_slot not in horarios_disponibles_str:
            current_app.logger.warning(f"Slot {validate_slot} ya no disponible para {barbero.nombre} en {fecha}")

        return jsonify({
            'barbero': barbero.nombre,
            'fecha': fecha,
            'horarios': horarios_disponibles_str, # Usar la lista de strings de horas disponibles
            'mensaje': mensaje_respuesta,
            'total_slots': len(horarios_disponibles_str),
            'duracion_servicio': duracion_servicio
        })

    except ValueError as ve:
         current_app.logger.error(f"Error de formato en disponibilidad_barbero: {str(ve)}")
         return jsonify({'error': 'Formato de fecha inválido. Use YYYY-MM-DD.'}), 400
    except (OperationalError, InterfaceError) as e:
        return respuesta_bd_no_disponible(e, reintentar=True)
    except Exception as e:
        current_app.logger.error(f"Error en disponibilidad_barbero: {str(e)}", exc_info=True)
        return jsonify({'error': 'Error interno al obtener disponibilidad.'}), 500

@bp.route('/api/agendar-cita', methods=['POST'])
def agendar_cita():
    # A partir de intentar guardar, un fallo de la base de datos es ambiguo: la cita pudo quedar
    # registrada. Antes de ese punto es seguro que el cliente reintente.
    llego_a_guardar = False
    try:
        data = request.get_json(silent=True) or {}
        # No registrar nombre, correo ni teléfono completos (Ley 1581: minimizar datos personales).
        current_app.logger.info(
            f"Solicitud de cita - barbero: {data.get('barbero_id')}, servicio: {data.get('servicio_id')}, "
            f"fecha: {data.get('fecha')} {data.get('hora')}"
        )

        required_fields = ['barbero_id', 'servicio_id', 'fecha', 'hora', 'nombre', 'email', 'telefono']
        for field in required_fields:
            if field not in data or not data[field]:
                current_app.logger.error(f"Campo faltante o vacío: {field}")
                return jsonify({'error': f'Falta el campo o está vacío: {field}'}), 400

        fecha_hora_str = f"{data['fecha']} {data['hora']}"
        fecha_hora = datetime.strptime(fecha_hora_str, '%Y-%m-%d %H:%M')
        # Hora actual de Colombia (UTC-5, sin horario de verano), independiente de la zona
        # horaria del servidor. En la fase multi-tenant pasará a ser la zona de cada negocio.
        ahora_colombia = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=5)
        if fecha_hora < ahora_colombia - timedelta(minutes=5):
            return jsonify({'error': 'No se puede agendar una cita en una fecha u hora pasada.'}), 400

        # Bloquear la fila del barbero hasta el commit: dos reservas simultáneas para el
        # mismo barbero se atienden en fila y la segunda ve la cita de la primera.
        # (En PostgreSQL es SELECT ... FOR UPDATE; SQLite lo ignora.)
        barbero = (Barbero.query
                   .filter_by(id=int(data['barbero_id']))
                   .with_for_update()
                   .first())
        if not barbero or not barbero.activo:
            db.session.rollback()
            return jsonify({'error': 'El barbero seleccionado no está disponible.'}), 400

        servicio = db.session.get(Servicio, int(data['servicio_id']))
        if not servicio or not servicio.activo:
            db.session.rollback()
            return jsonify({'error': 'El servicio seleccionado no está disponible.'}), 400

        # Obtener la duración del servicio para verificar conflictos
        duracion_servicio = servicio.get_duracion_minutos()
        
        # Calcular el rango de tiempo que ocupará la nueva cita
        inicio_nueva_cita = fecha_hora
        fin_nueva_cita = inicio_nueva_cita + timedelta(minutes=duracion_servicio)
        
        # Obtener todas las citas del barbero para el día seleccionado
        fecha_inicio_dia = datetime.combine(fecha_hora.date(), datetime.min.time())
        fecha_fin_dia = fecha_inicio_dia + timedelta(days=1)
        
        citas_del_dia = Cita.query.filter(
            Cita.barbero_id == int(data['barbero_id']),
            Cita.estado.in_(['confirmada', 'pendiente_confirmacion']),
            Cita.fecha >= fecha_inicio_dia,
            Cita.fecha < fecha_fin_dia
        ).all()

        # Verificar solapamientos en Python
        hay_solapamiento = False
        for cita_existente in citas_del_dia:
            inicio_existente = cita_existente.fecha
            fin_existente = inicio_existente + timedelta(minutes=cita_existente.duracion or 30)
            
            # Verificar si hay solapamiento: la nueva cita no debe empezar antes de que termine una existente
            # ni terminar después de que empiece otra existente
            if not (fin_nueva_cita <= inicio_existente or inicio_nueva_cita >= fin_existente):
                hay_solapamiento = True
                current_app.logger.warning(f"Solapamiento detectado con cita ID {cita_existente.id}: "
                                         f"Existente: {inicio_existente} - {fin_existente}, "
                                         f"Nueva: {inicio_nueva_cita} - {fin_nueva_cita}")
                break

        if hay_solapamiento:
            db.session.rollback()  # liberar el bloqueo del barbero
            current_app.logger.warning(f"CONFLICTO DE HORARIO - Barbero {data['barbero_id']}, "
                                      f"Horario solicitado: {fecha_hora} - {fin_nueva_cita}, "
                                      f"Servicio: {data['servicio_id']} ({duracion_servicio}min)")
            return jsonify({
                'error': 'Este horario se solapa con otra cita. Por favor, selecciona otro horario.',
                'conflict_details': {
                    'barbero_id': data['barbero_id'],
                    'horario_solicitado': fecha_hora.isoformat(),
                    'duracion_servicio': duracion_servicio
                }
            }), 409 # 409 Conflict

        fecha_nacimiento = None
        if data.get('fecha_nacimiento'):
            try:
                fecha_nacimiento = datetime.strptime(data['fecha_nacimiento'], '%Y-%m-%d').date()
                if fecha_nacimiento > hoy_del_negocio(g.get('negocio')):
                    db.session.rollback()
                    return jsonify({'error': 'La fecha de nacimiento no puede ser futura.'}), 400
            except ValueError:
                db.session.rollback()
                return jsonify({'error': 'Formato de fecha de nacimiento inválido. Use YYYY-MM-DD.'}), 400

        # Consentimiento explícito: solo un true de verdad cuenta (Ley 1581). Se guarda en la cita
        # y pasa al cliente cuando el dueño del correo la confirma (ver confirmar_cita_route).
        acepta_promociones = data.get('acepta_promociones') is True

        cliente = Cliente.query.filter_by(email=data['email']).first()
        if not cliente:
            cliente = Cliente(
                nombre=data['nombre'],
                email=data['email'],
                telefono=data['telefono'],
                fecha_nacimiento=fecha_nacimiento
            )
            db.session.add(cliente)
            db.session.flush() # Para obtener el ID del cliente si es nuevo
        else: # Actualizar datos si el cliente existe
            cliente.nombre = data['nombre']
            cliente.telefono = data['telefono']
            # Solo se completa si no la tenía: una reserva sin verificar no puede cambiar la
            # fecha de nacimiento de otra persona (decide el mes de su descuento).
            if fecha_nacimiento and not cliente.fecha_nacimiento:
                cliente.fecha_nacimiento = fecha_nacimiento

        # Obtener el precio que se cobrará al cliente según el barbero seleccionado
        from app.utils.pricing import obtener_precio_servicio
        precio_info = obtener_precio_servicio(int(data['barbero_id']), int(data['servicio_id']))

        if precio_info and not precio_info['servicio_activo_para_barbero']:
            current_app.logger.warning(
                f"Intento de reserva de servicio desactivado - Barbero: {data['barbero_id']}, "
                f"Servicio: {data['servicio_id']}"
            )
            db.session.rollback()
            return jsonify({'error': 'Este barbero no ofrece este servicio actualmente.'}), 400

        if precio_info:
            precio_cobrado = precio_info['precio']
            es_precio_personalizado = precio_info['es_personalizado']
        else:
            # Fallback al precio base del servicio
            precio_cobrado = servicio.precio if servicio else 0
            es_precio_personalizado = False
        
        nueva_cita = Cita(
            cliente_id=cliente.id,
            barbero_id=int(data['barbero_id']),
            servicio_id=int(data['servicio_id']),
            fecha=fecha_hora,
            estado='pendiente_confirmacion', # Estado inicial
            duracion=duracion_servicio,  # Guardar la duración del servicio
            precio_cobrado=precio_cobrado,  # Guardar el precio al momento de reserva
            es_precio_personalizado=es_precio_personalizado,  # Indicar si es precio personalizado
            acepta_promociones=acepta_promociones,
            notas=data.get('notas', '')
        )
        db.session.add(nueva_cita)
        llego_a_guardar = True
        db.session.commit() # Commit para obtener el ID de nueva_cita

        token = nueva_cita.generate_confirmation_token()
        current_app.logger.info(f"CITA CREADA EXITOSAMENTE - ID: {nueva_cita.id}, "
                               f"Cliente ID: {cliente.id}, Barbero: {data['barbero_id']}, "
                               f"Fecha: {fecha_hora}, Servicio: {data['servicio_id']}, "
                               f"Duración: {duracion_servicio}min. Token generado, enviando correo.")

        # Enviar correo de confirmación
        # Las relaciones barbero y servicio_rel se cargarán automáticamente al acceder a ellas
        # en la plantilla del correo si no son lazy='dynamic' o si se accede a ellas antes.
        # Para estar seguros, podemos precargarlas o pasar los nombres directamente.
        # Aquí, el modelo Cita ya tiene las relaciones, así que deberían funcionar.

        send_appointment_confirmation_email(
            cliente_email=cliente.email,
            cliente_nombre=cliente.nombre,
            cita=nueva_cita, # Pasamos el objeto cita completo
            token=token
        )

        # NUEVO: Crear respuesta con cookies comerciales optimizadas
        response_data = {
            'success': True,
            'mensaje': 'Solicitud de cita recibida. Por favor, revisa tu correo electrónico para confirmar la cita en la próxima hora.',
            'cita_id': nueva_cita.id
        }
        
        response = make_response(jsonify(response_data))
        
        # Actualizar cookies comerciales para maximizar futuras conversiones
        from app.utils.business_cookies import BusinessCookieManager
        
        # Guardar datos del cliente para auto-completar futuras reservas
        BusinessCookieManager.save_client_data_smart(response, data)
        
        # Guardar preferencias de barbero y servicio
        BusinessCookieManager.save_preferences_smart(
            response, 
            int(data['barbero_id']), 
            int(data['servicio_id']), 
            data['hora']
        )
        
        # Tracking de conversión exitosa
        response = BusinessCookieManager.update_booking_step(
            response, 'booking_completed', {
                'cita_id': nueva_cita.id,
                'conversion_time': datetime.now().isoformat(),
                'barbero_seleccionado': data['barbero_id'],
                'servicio_seleccionado': data['servicio_id']
            }
        )
        
        return response

    except ValueError as ve:
        db.session.rollback()
        current_app.logger.error(f"Error de formato en agendar_cita: {str(ve)}")
        return jsonify({'error': f'Formato de fecha u hora inválido: {str(ve)}'}), 400
    except (OperationalError, InterfaceError) as e:
        if llego_a_guardar:
            return respuesta_bd_no_disponible(
                e, reintentar=False,
                mensaje='Hubo un problema temporal al registrar tu cita. Revisa tu correo: si recibes el '
                        'mensaje de confirmación, tu cita quedó registrada; si no, vuelve a intentarlo en unos minutos.')
        return respuesta_bd_no_disponible(e, reintentar=True)
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error al agendar cita: {str(e)}", exc_info=True)
        return jsonify({'error': 'Ocurrió un error al procesar tu solicitud. Inténtalo de nuevo más tarde.'}), 500

@bp.route('/confirmar-cita/<token>', methods=['GET'])
def confirmar_cita_route(token):
    # Intentar obtener la cita desde el token sin imponer estado (manejo idempotente)
    cita_token = Cita.get_cita_from_token(token)
    if not cita_token:
        flash('El link expiró pero tu lugar sigue reservado. Por favor contáctanos.', 'warning')
        return render_template('public/confirmation_status.html',
                               success=False,
                               warning=True,
                               message='El enlace ha expirado, pero tu lugar sigue reservado. Por favor, ponte en contacto con la barbería para confirmar tu asistencia.')

    # Si ya está confirmada, mostrar éxito (posible prefetch del enlace por el proveedor de correo)
    if cita_token.estado == 'confirmada':
        return render_template('public/confirmation_status.html',
                               success=True,
                               message='¡Tu cita ya estaba confirmada!',
                               cita=cita_token)

    # Si está cancelada o expirada, informar claramente
    if cita_token.estado in ['cancelada', 'expirada', 'cancelada_conflicto']:
        return render_template('public/confirmation_status.html',
                               success=False,
                               message='Esta cita ya no puede ser confirmada (estado actual: {}).'.format(cita_token.estado))

    # En este punto, esperamos que esté pendiente de confirmación
    if cita_token.estado != 'pendiente_confirmacion':
        return render_template('public/confirmation_status.html',
                               success=False,
                               message='Esta cita no está en estado pendiente de confirmación.')

    # Doble verificación de conflicto antes de confirmar
    conflicting_cita = Cita.query.filter(
        Cita.barbero_id == cita_token.barbero_id,
        Cita.fecha == cita_token.fecha,
        Cita.id != cita_token.id,
        Cita.estado == 'confirmada'
    ).first()

    if conflicting_cita:
        cita_token.estado = 'cancelada_conflicto'
        db.session.commit()
        flash('Lo sentimos, este horario fue tomado justo antes de tu confirmación. Por favor, agenda de nuevo.', 'danger')
        return render_template('public/confirmation_status.html',
                               success=False,
                               message='Lo sentimos, este horario fue tomado justo antes de tu confirmación. Por favor, agenda de nuevo.')

    # Confirmar la cita
    cita_token.estado = 'confirmada'
    cita_token.confirmed_at = datetime.utcnow()
    # El enlace llega al correo del cliente: confirmar prueba que el consentimiento es suyo.
    # No marcar la casilla no revoca uno anterior; para eso está el enlace de baja.
    cliente_cita = cita_token.cliente
    if cita_token.acepta_promociones and cliente_cita and not cliente_cita.acepta_promociones:
        cliente_cita.acepta_promociones = True
        cliente_cita.fecha_consentimiento = datetime.now(timezone.utc)
    db.session.commit()
    
    flash('¡Tu cita ha sido confirmada exitosamente!', 'success')
    return render_template('public/confirmation_status.html',
                           success=True,
                           message='¡Tu cita ha sido confirmada exitosamente!',
                           cita=cita_token)


@bp.route('/promociones/baja/<token>', methods=['GET', 'POST'])
@csrf.exempt
def baja_promociones(token):
    """Baja de las promociones por correo. GET solo muestra la confirmación: los programas de
    correo abren los enlaces por adelantado y no deben dar de baja a nadie.

    Sin CSRF: el token firmado ya prueba que viene del correo, y la baja en un clic de Gmail y
    Yahoo (RFC 8058, cabecera List-Unsubscribe-Post) hace un POST sin token CSRF.
    La baja vale para todos los registros con ese correo (puede haber duplicados por mayúsculas).
    """
    from app.utils.cumpleanos import cliente_id_desde_token_baja

    cliente_id = cliente_id_desde_token_baja(token)
    if cliente_id is None:
        return render_template('public/baja_promociones.html', estado='invalido'), 400
    try:
        cliente = db.session.get(Cliente, cliente_id)
        if cliente is None:
            return render_template('public/baja_promociones.html', estado='invalido'), 400
        if request.method == 'POST':
            correo = cliente.email.strip().lower()
            for mismo in Cliente.query.filter(db.func.lower(db.func.trim(Cliente.email)) == correo):
                mismo.acepta_promociones = False
            db.session.commit()
            return render_template('public/baja_promociones.html', estado='hecho')
        return render_template('public/baja_promociones.html', estado='confirmar', token=token)
    except (OperationalError, InterfaceError) as e:
        return respuesta_bd_no_disponible(e, reintentar=True)
    except SQLAlchemyError:
        db.session.rollback()
        raise
