from app import db
from datetime import datetime, timedelta # Asegúrate que timedelta esté importado
from flask import current_app
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadTimeSignature
from app.models.barbero import Barbero
from app.models.servicio import Servicio # Importar Servicio
from sqlalchemy import event

class Cliente(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False, index=True)
    telefono = db.Column(db.String(20))
    fecha_nacimiento = db.Column(db.Date, nullable=True)
    # Consentimiento explícito para recibir promociones por correo (Ley 1581).
    acepta_promociones = db.Column(db.Boolean, default=False, nullable=False, server_default=db.false())
    fecha_consentimiento = db.Column(db.DateTime(timezone=True), nullable=True)
    # Último descuento de cumpleaños enviado por correo: la fecha del cumpleaños y el porcentaje
    # prometido. La etiqueta de las citas sale de aquí, no de la configuración actual.
    cumpleanos_descuento = db.Column(db.Date, nullable=True)
    cumpleanos_pct = db.Column(db.Integer, nullable=True)
    creado = db.Column(db.DateTime, default=datetime.utcnow)
    ultima_visita = db.Column(db.DateTime, nullable=True)
    total_visitas = db.Column(db.Integer, default=0)
    segmento = db.Column(db.String(50), default='nuevo')  # nuevo, ocasional, recurrente, vip
    fuente_captacion = db.Column(db.String(50), nullable=True)  # web, redes_sociales, recomendacion, walk_in
    citas = db.relationship('Cita', backref='cliente', lazy='dynamic')
    mensajes = db.relationship('Mensaje', backref='cliente', lazy='dynamic')
    
    def __repr__(self):
        return f'<Cliente {self.nombre}>'

    def fecha_consentimiento_local(self):
        """fecha_consentimiento en la zona del negocio (SQLite la devuelve sin zona: es UTC)."""
        if not self.fecha_consentimiento:
            return None
        from datetime import timezone
        from app.utils.cumpleanos import zona_del_negocio
        from app.utils.negocio_actual import obtener_negocio
        fecha = self.fecha_consentimiento
        if fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=timezone.utc)
        return fecha.astimezone(zona_del_negocio(obtener_negocio()))
    
    def clasificar_segmento(self):
        """Clasifica al cliente según su patrón de visitas"""
        today = datetime.utcnow()
        
        # Asegurar que total_visitas no sea None
        if self.total_visitas is None:
            self.total_visitas = 0
        
        # Sin visitas anteriores
        if not self.ultima_visita:
            self.segmento = 'nuevo'
            return self.segmento
            
        # Calcula días desde última visita
        dias_desde_ultima = (today - self.ultima_visita).days
        
        # Clasificación por frecuencia y total de visitas
        if self.total_visitas >= 10:
            self.segmento = 'vip'
        elif self.total_visitas >= 5:
            if dias_desde_ultima <= 45:
                self.segmento = 'recurrente'
            else:
                self.segmento = 'inactivo'
        elif self.total_visitas >= 2:
            if dias_desde_ultima <= 60:
                self.segmento = 'ocasional'
            else:
                self.segmento = 'inactivo'
        else:
            self.segmento = 'nuevo'
            
        return self.segmento

class Mensaje(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey('cliente.id'), nullable=False)
    asunto = db.Column(db.String(150))
    mensaje = db.Column(db.Text, nullable=False)
    leido = db.Column(db.Boolean, default=False)
    creado = db.Column(db.DateTime, default=datetime.utcnow)
    
    def __repr__(self):
        return f'<Mensaje {self.id}>'

# Corregir la clase Cita
class Cita(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey('cliente.id'), nullable=False)
    barbero_id = db.Column(db.Integer, db.ForeignKey('barbero.id'), nullable=False)
    servicio_id = db.Column(db.Integer, db.ForeignKey('servicio.id'), nullable=True)
    fecha = db.Column(db.DateTime, nullable=False)
    estado = db.Column(db.String(30), default='pendiente_confirmacion', nullable=False) # Modificado: pendiente_confirmacion, confirmada, cancelada, completada, expirada
    creado = db.Column(db.DateTime, default=datetime.utcnow)
    duracion = db.Column(db.Integer, default=30)
    notas = db.Column(db.Text, nullable=True)
    confirmed_at = db.Column(db.DateTime, nullable=True) # Hora de confirmación
    
    # Campos para registro de precio al momento de la reserva
    precio_cobrado = db.Column(db.Numeric(10, 2), nullable=True)  # Precio al momento de reserva
    es_precio_personalizado = db.Column(db.Boolean, default=False)  # True si usó precio personalizado del barbero
    # Casilla de promociones marcada al reservar; pasa al cliente al confirmar la cita
    acepta_promociones = db.Column(db.Boolean, default=False, nullable=False, server_default=db.false())
    
    # Relaciones
    # cliente ya está en Cliente model via backref='cliente'
    # barbero ya está en Barbero model via backref='barbero'
    servicio_rel = db.relationship('Servicio', backref='citas_servicio', foreign_keys=[servicio_id]) # Cambiado backref para evitar conflicto si Servicio tiene otras citas

    # Alias para compatibilidad con plantillas que usan cita.servicio
    @property
    def servicio(self):
        return self.servicio_rel

    @servicio.setter
    def servicio(self, value):
        self.servicio_rel = value

    ESTADOS_OCUPAN_HORARIO = ('confirmada', 'pendiente_confirmacion', 'expirada')

    @staticmethod
    def obtener_intervalos_ocupados(barbero_id, fecha, estados=ESTADOS_OCUPAN_HORARIO, excluir_cita_id=None):
        """
        Trae en una sola consulta las citas de un barbero para un día y las devuelve
        como lista de intervalos (inicio, fin) según su duración.

        excluir_cita_id se usa al reprogramar una cita existente, para que no se
        solape contra su propio horario anterior.
        """
        inicio_dia = datetime.combine(fecha, datetime.min.time())
        fin_dia = inicio_dia + timedelta(days=1)

        query = Cita.query.filter(
            Cita.barbero_id == barbero_id,
            Cita.estado.in_(estados),
            Cita.fecha >= inicio_dia,
            Cita.fecha < fin_dia,
        )
        if excluir_cita_id is not None:
            query = query.filter(Cita.id != excluir_cita_id)

        return [
            (cita.fecha, cita.fecha + timedelta(minutes=cita.duracion or 30))
            for cita in query.all()
        ]

    @staticmethod
    def intervalo_se_solapa(inicio, fin, intervalos_ocupados):
        """Indica si [inicio, fin) se solapa con alguno de los intervalos dados."""
        return any(
            not (fin <= inicio_ocupado or inicio >= fin_ocupado)
            for inicio_ocupado, fin_ocupado in intervalos_ocupados
        )

    @staticmethod
    def hay_solapamiento(barbero_id, inicio, fin, estados=ESTADOS_OCUPAN_HORARIO, excluir_cita_id=None):
        """Indica si existe alguna cita del barbero que se solape con [inicio, fin)."""
        intervalos = Cita.obtener_intervalos_ocupados(barbero_id, inicio.date(), estados, excluir_cita_id)
        return Cita.intervalo_se_solapa(inicio, fin, intervalos)

    @staticmethod
    def limpiar_citas_expiradas():
        """Cuenta las citas pendientes de confirmación con más de 1 hora. NO las marca como
        expiradas: siguen ocupando su horario a propósito.

        Es una sola consulta COUNT y no registra nada por cita ni datos del cliente. Antes
        escribía una línea con el correo de cada cita pendiente en cada llamada (miles de
        líneas por visita) y llenó el disco del servidor con un log de 21 GB.
        """
        from datetime import datetime, timedelta

        limite_expiracion = datetime.utcnow() - timedelta(hours=1)

        total = Cita.query.filter(
            Cita.estado == 'pendiente_confirmacion',
            Cita.creado < limite_expiracion
        ).count()

        if total:
            current_app.logger.debug(f"{total} citas sin confirmar con más de 1 hora (horarios mantenidos cerrados)")

        return total

    def actualizar_segmentacion_cliente(self):
        """Actualiza la segmentación del cliente cuando se completa una cita"""
        if self.estado == 'completada' and self.cliente:
            # Actualizar última visita si es más reciente
            if not self.cliente.ultima_visita or self.fecha > self.cliente.ultima_visita:
                self.cliente.ultima_visita = self.fecha
                
            # Incrementar contador de visitas si no se había contado antes
            if self.cliente.total_visitas is None:
                self.cliente.total_visitas = 1
            else:
                self.cliente.total_visitas += 1
            
            # Recalcular segmento
            self.cliente.clasificar_segmento()
            
    @classmethod
    def __commit_insert_listener__(cls, mapper, connection, target):
        """Escucha eventos de inserción"""
        if target.estado == 'completada':
            target.actualizar_segmentacion_cliente()
    
    @classmethod
    def __commit_update_listener__(cls, mapper, connection, target):
        """Escucha eventos de actualización"""
        if target.estado == 'completada':
            target.actualizar_segmentacion_cliente()

    def descuento_cumpleanos(self):
        """Porcentaje de descuento de cumpleaños que aplica a esta cita, o None."""
        from app.utils.cumpleanos import descuento_vigente
        return descuento_vigente(self)

    def generate_confirmation_token(self):
        serializer = URLSafeTimedSerializer(current_app.config['SECRET_KEY'])
        # El token contendrá el ID de la cita. La expiración la maneja el serializador.
        return serializer.dumps(self.id, salt='email-confirmation-salt')

    @staticmethod
    def verify_confirmation_token(token, max_age_seconds=43200): # 12 horas por defecto
        serializer = URLSafeTimedSerializer(current_app.config['SECRET_KEY'])
        try:
            cita_id = serializer.loads(
                token,
                salt='email-confirmation-salt',
                max_age=max_age_seconds
            )
            cita = Cita.query.get(cita_id)
            # Verificar que la cita aún esté esperando confirmación
            if cita and cita.estado == 'pendiente_confirmacion':
                return cita
        except (SignatureExpired, BadTimeSignature):
            return None # Token expirado o inválido
        except Exception: # Otras posibles excepciones de itsdangerous o si la cita no existe
            return None
        return None

    @staticmethod
    def get_cita_from_token(token, max_age_seconds=43200):
        """Devuelve la cita asociada al token si el token es válido y no ha expirado.
        No impone estado específico; útil para flujos idempotentes (ya confirmada).
        """
        serializer = URLSafeTimedSerializer(current_app.config['SECRET_KEY'])
        try:
            cita_id = serializer.loads(
                token,
                salt='email-confirmation-salt',
                max_age=max_age_seconds
            )
            return Cita.query.get(cita_id)
        except (SignatureExpired, BadTimeSignature):
            return None
        except Exception:
            return None

    def __repr__(self):
        return f'<Cita {self.id} - {self.fecha} - {self.estado}>'
    
    # El método crear_cita estático puede eliminarse si la lógica de creación se maneja completamente en la ruta.
    # O puede adaptarse para no hacer commit y devolver el objeto cita.
    # Por ahora, lo comentaremos ya que la ruta /api/agendar-cita ya maneja la creación.
    # @staticmethod
    # def crear_cita(cliente_id, barbero_id, fecha, servicio_id, duracion=30):
    #     ...

# Registrar los listeners de eventos para actualizar la segmentación de clientes
event.listen(Cita, 'after_insert', Cita.__commit_insert_listener__)
event.listen(Cita, 'after_update', Cita.__commit_update_listener__)
