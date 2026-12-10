from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from datetime import datetime
from decimal import Decimal
import pytz
import secrets

db = SQLAlchemy()

def obtener_hora_bogota():
    """Inyecta el uso de red horario en Colombia a nivel de sistema operativo."""
    return datetime.now(pytz.timezone('America/Bogota')).replace(tzinfo=None)

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    telefono = db.Column(db.String(20)) # Nuevo Campo de Contacto (Nullable por Defecto)
    password_hash = db.Column(db.String(256), nullable=False)
    rol = db.Column(db.String(50), nullable=False, default='vendedor')
    local_asignado = db.Column(db.Integer, nullable=True, default=1) # 1, 2, 3
    permitir_fecha_retroactiva = db.Column(db.Boolean, nullable=False, default=False)
    
    ventas = db.relationship('Sale', backref='vendedor', lazy=True)
    ajustes_stock = db.relationship('StockAdjustment', backref='admin', lazy=True)
    arqueos = db.relationship('ArqueoCaja', backref='cajero', lazy=True)

    def __init__(self, nombre=None, email=None, telefono=None, password_hash=None, rol=None, local_asignado=None, permitir_fecha_retroactiva=None, **kwargs):
        if nombre is not None: kwargs['nombre'] = nombre
        if email is not None: kwargs['email'] = email
        if telefono is not None: kwargs['telefono'] = telefono
        if password_hash is not None: kwargs['password_hash'] = password_hash
        if rol is not None: kwargs['rol'] = rol
        if local_asignado is not None: kwargs['local_asignado'] = local_asignado
        if permitir_fecha_retroactiva is not None: kwargs['permitir_fecha_retroactiva'] = permitir_fecha_retroactiva
        super(User, self).__init__(**kwargs)

    def puede_cambiar_fecha_venta(self):
        """Determina si el usuario tiene autorización para emitir ventas con fecha modificada o retroactiva."""
        if self.rol == 'admin':
            return True
        if getattr(self, 'permitir_fecha_retroactiva', False):
            return True
        loc_id = getattr(self, 'local_asignado', 1) or 1
        try:
            cfg = LocalConfig.query.filter_by(local_id=loc_id).first()
            if cfg and getattr(cfg, 'permitir_fecha_retroactiva', False):
                return True
        except Exception:
            pass
        return False

class Product(db.Model):
    __tablename__ = 'products'
    
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(150), nullable=False)
    sku = db.Column(db.String(50), unique=True, nullable=False, index=True)
    tipo_inventario = db.Column(db.String(50), nullable=False, server_default='tienda') # 'tienda' o 'bodega'
    cantidad_stock = db.Column(db.Integer, nullable=False, default=0)
    precio_costo = db.Column(db.Numeric(10, 2), nullable=False, default=0.00) # El Costo de Bodega
    precio_minimo = db.Column(db.Numeric(10, 2), nullable=False)
    precio_sugerido = db.Column(db.Numeric(10, 2), nullable=False)
    imagen = db.Column(db.String(255), nullable=True) # Nombre de la foto subida
    observacion = db.Column(db.Text, nullable=True) # Nota descriptiva
    fecha_creacion = db.Column(db.DateTime, default=obtener_hora_bogota)
    
    
    detalles_venta = db.relationship('SaleDetail', backref='producto', lazy=True)
    ajustes_stock = db.relationship('StockAdjustment', backref='producto_rel', lazy=True)
    variantes = db.relationship('ProductVariant', backref='producto', lazy=True, cascade="all, delete-orphan")

    stock_local_1 = db.Column(db.Integer, nullable=False, default=0)
    stock_local_2 = db.Column(db.Integer, nullable=False, default=0)
    stock_local_3 = db.Column(db.Integer, nullable=False, default=0)
    descontar_inventario = db.Column(db.Boolean, nullable=False, default=False)

    def __init__(self, **kwargs):
        super(Product, self).__init__(**kwargs)

    @property
    def total_stock(self):
        if self.variantes:
            return sum(v.total_stock for v in self.variantes)
        return (self.stock_local_1 or 0) + (self.stock_local_2 or 0) + (self.stock_local_3 or 0)

    def get_stock_local(self, local_code='central'):
        local_code = str(local_code or 'central').lower()
        if self.variantes:
            return sum(v.get_stock_local(local_code) for v in self.variantes)
        if local_code in ['1', 'local1', 'local 1']:
            return self.stock_local_1 or 0
        elif local_code in ['2', 'local2', 'local 2']:
            return self.stock_local_2 or 0
        elif local_code in ['3', 'local3', 'local 3']:
            return self.stock_local_3 or 0
        else:
            return (self.stock_local_1 or 0) + (self.stock_local_2 or 0) + (self.stock_local_3 or 0)

    @property
    def rango_precios(self):
        if not self.variantes:
            return None
        precios = [v.precio_sugerido for v in self.variantes if v.precio_sugerido is not None]
        if not precios:
            return None
        min_p = min(precios)
        max_p = max(precios)
        if min_p == max_p:
            return min_p
        return (min_p, max_p)

    @property
    def rango_costos(self):
        if not self.variantes:
            return None
        precios = [v.precio_costo for v in self.variantes if v.precio_costo is not None]
        if not precios:
            return None
        min_p = min(precios)
        max_p = max(precios)
        if min_p == max_p:
            return min_p
        return (min_p, max_p)

    @property
    def rango_minimos(self):
        if not self.variantes:
            return None
        precios = [v.precio_minimo for v in self.variantes if v.precio_minimo is not None]
        if not precios:
            return None
        min_p = min(precios)
        max_p = max(precios)
        if min_p == max_p:
            return min_p
        return (min_p, max_p)

class ProductVariant(db.Model):
    __tablename__ = 'product_variants'

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    nombre_variante = db.Column(db.String(100), nullable=False)
    cantidad_stock = db.Column(db.Integer, nullable=False, default=0)
    stock_local_1 = db.Column(db.Integer, nullable=False, default=0)
    stock_local_2 = db.Column(db.Integer, nullable=False, default=0)
    stock_local_3 = db.Column(db.Integer, nullable=False, default=0)
    
    # Nuevos precios específicos para variantes
    precio_costo = db.Column(db.Numeric(10, 2), nullable=True) 
    precio_minimo = db.Column(db.Numeric(10, 2), nullable=True)
    precio_sugerido = db.Column(db.Numeric(10, 2), nullable=True)
    descontar_inventario = db.Column(db.Boolean, nullable=False, default=False)

    def __init__(self, **kwargs):
        super(ProductVariant, self).__init__(**kwargs)

    @property
    def total_stock(self):
        return (self.stock_local_1 or 0) + (self.stock_local_2 or 0) + (self.stock_local_3 or 0)

    def get_stock_local(self, local_code='central'):
        local_code = str(local_code or 'central').lower()
        if local_code in ['1', 'local1', 'local 1']:
            return self.stock_local_1 or 0
        elif local_code in ['2', 'local2', 'local 2']:
            return self.stock_local_2 or 0
        elif local_code in ['3', 'local3', 'local 3']:
            return self.stock_local_3 or 0
        else:
            return (self.stock_local_1 or 0) + (self.stock_local_2 or 0) + (self.stock_local_3 or 0)

class Sale(db.Model):
    __tablename__ = 'sales'
    
    id = db.Column(db.Integer, primary_key=True)
    vendedor_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    local_id = db.Column(db.Integer, nullable=True, default=1) # 1, 2, 3
    fecha_venta = db.Column(db.DateTime, default=obtener_hora_bogota)
    monto_total = db.Column(db.Numeric(10, 2), nullable=False, default=0.0)
    metodo_pago = db.Column(db.String(50), nullable=False, default='efectivo')

    detalles = db.relationship('SaleDetail', backref='venta', lazy=True, cascade="all, delete-orphan")
    pagos = db.relationship('SalePayment', backref='venta', lazy=True, cascade="all, delete-orphan")
    asesor = db.relationship('Asesor', backref='ventas', lazy=True)

    def __init__(self, **kwargs):
        super(Sale, self).__init__(**kwargs)

    @property
    def metodo_pago_display(self):
        """Retorna un resumen legible del método de pago.
        Si es pago único, retorna el nombre del método.
        Si es mixto, retorna 'Pago Mixto' con desglose."""
        if not self.pagos:
            # Retrocompatibilidad con ventas antiguas que solo tienen metodo_pago
            return self.metodo_pago.capitalize() if self.metodo_pago else 'Efectivo'
        if len(self.pagos) == 1:
            return self.pagos[0].metodo_pago.capitalize()
        return 'Pago Mixto'

    @property
    def costo_total(self):
        """Calcula el costo total de la mercancía vendida en esta factura."""
        if not self.detalles:
            return Decimal('0.00')
        return sum((d.costo_total for d in self.detalles), Decimal('0.00'))

    @property
    def utilidad(self):
        """Calcula la utilidad bruta de la venta (Total facturado - Costo de mercancía)."""
        monto = Decimal(str(self.monto_total or 0))
        return monto - self.costo_total

    @property
    def margen_porcentaje(self):
        """Calcula el porcentaje de rentabilidad sobre la venta neta."""
        monto = Decimal(str(self.monto_total or 0))
        if monto > 0:
            return (self.utilidad / monto) * Decimal('100.0')
        return Decimal('0.00')

class SalePayment(db.Model):
    """Modelo para soportar pagos mixtos/parciales por venta.
    Permite registrar múltiples métodos de pago en una sola venta.
    Ej: $50.000 en efectivo + $30.000 por Nequi = $80.000 total."""
    __tablename__ = 'sale_payments'

    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey('sales.id'), nullable=False)
    metodo_pago = db.Column(db.String(50), nullable=False)  # efectivo, nequi, bancolombia, daviplata
    monto = db.Column(db.Numeric(10, 2), nullable=False)

    def __init__(self, **kwargs):
        super(SalePayment, self).__init__(**kwargs)



class SaleDetail(db.Model):
    __tablename__ = 'sale_details'
    
    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey('sales.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=True)
    variant_id = db.Column(db.Integer, db.ForeignKey('product_variants.id'), nullable=True)
    punto_id = db.Column(db.Integer, db.ForeignKey('puntos.id'), nullable=True)
    cantidad_vendida = db.Column(db.Integer, nullable=False)
    precio_venta_final = db.Column(db.Numeric(10, 2), nullable=False)
    # Campos para productos manuales (prestados de otros locales / puntos)
    nombre_manual = db.Column(db.String(200), nullable=True)
    precio_costo_manual = db.Column(db.Numeric(10, 2), nullable=True)

    variante = db.relationship('ProductVariant', backref='ventas_rel', lazy=True)
    punto = db.relationship('Punto', backref='detalles_venta', lazy=True)

    def __init__(self, **kwargs):
        super(SaleDetail, self).__init__(**kwargs)

    @property
    def costo_unitario(self):
        """Obtiene el costo unitario según si es manual, con variante o producto base."""
        if self.nombre_manual:
            return Decimal(str(self.precio_costo_manual or 0))
        elif self.variant_id and self.variante:
            if self.variante.precio_costo is not None:
                return Decimal(str(self.variante.precio_costo))
            elif self.producto and self.producto.precio_costo is not None:
                return Decimal(str(self.producto.precio_costo))
        elif self.product_id and self.producto:
            if self.producto.precio_costo is not None:
                return Decimal(str(self.producto.precio_costo))
        return Decimal('0.00')

    @property
    def costo_total(self):
        return self.costo_unitario * self.cantidad_vendida

    @property
    def subtotal(self):
        return Decimal(str(self.precio_venta_final or 0)) * self.cantidad_vendida

    @property
    def utilidad(self):
        return self.subtotal - self.costo_total


class Punto(db.Model):
    __tablename__ = 'puntos'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(150), nullable=False, unique=True)
    telefono = db.Column(db.String(50), nullable=True)
    direccion = db.Column(db.String(200), nullable=True)
    observaciones = db.Column(db.Text, nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=obtener_hora_bogota)

    transacciones = db.relationship('PuntoTransaction', backref='punto', lazy=True, cascade='all, delete-orphan')

    def __init__(self, **kwargs):
        super(Punto, self).__init__(**kwargs)

    @property
    def saldo_deuda(self):
        cargos = sum((t.monto for t in self.transacciones if t.tipo_movimiento == 'cargo'), Decimal('0.00'))
        abonos = sum((t.monto for t in self.transacciones if t.tipo_movimiento == 'abono'), Decimal('0.00'))
        return Decimal(str(cargos)) - Decimal(str(abonos))


class PuntoTransaction(db.Model):
    __tablename__ = 'punto_transactions'

    id = db.Column(db.Integer, primary_key=True)
    punto_id = db.Column(db.Integer, db.ForeignKey('puntos.id'), nullable=False)
    sale_id = db.Column(db.Integer, db.ForeignKey('sales.id'), nullable=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    tipo_movimiento = db.Column(db.String(20), nullable=False)  # 'cargo' o 'abono'
    monto = db.Column(db.Numeric(12, 2), nullable=False)
    metodo_pago = db.Column(db.String(50), nullable=True, default='efectivo')
    descripcion = db.Column(db.String(255), nullable=True)
    local_id = db.Column(db.Integer, nullable=True, default=1) # 1, 2, 3
    fecha = db.Column(db.DateTime, default=obtener_hora_bogota)

    usuario = db.relationship('User', backref='punto_transacciones', lazy=True)
    venta = db.relationship('Sale', backref='punto_transacciones', lazy=True)
    asesor = db.relationship('Asesor', backref='punto_transacciones', lazy=True)

    def __init__(self, **kwargs):
        super(PuntoTransaction, self).__init__(**kwargs)


class StockAdjustment(db.Model):
    __tablename__ = 'stock_adjustments'
    
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    admin_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    tipo_movimiento = db.Column(db.String(100), nullable=True) # Ej: Creación Inicial, Ajuste Manual
    stock_anterior = db.Column(db.Integer, nullable=False)
    stock_nuevo = db.Column(db.Integer, nullable=False)
    fecha_ajuste = db.Column(db.DateTime, default=obtener_hora_bogota)

    def __init__(self, **kwargs):
        super(StockAdjustment, self).__init__(**kwargs)

class StockTransfer(db.Model):
    __tablename__ = 'stock_transfers'

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    variant_id = db.Column(db.Integer, db.ForeignKey('product_variants.id'), nullable=True)
    local_origen_id = db.Column(db.Integer, nullable=False)  # 1, 2, 3
    local_destino_id = db.Column(db.Integer, nullable=False) # 1, 2, 3
    cantidad = db.Column(db.Integer, nullable=False, default=1)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    sale_id = db.Column(db.Integer, db.ForeignKey('sales.id'), nullable=True)
    es_facturado = db.Column(db.Boolean, default=False)
    observacion = db.Column(db.String(255), nullable=True)
    fecha_transferencia = db.Column(db.DateTime, default=obtener_hora_bogota)

    producto = db.relationship('Product', backref='traslados', lazy=True)
    variante = db.relationship('ProductVariant', backref='traslados', lazy=True)
    usuario = db.relationship('User', backref='traslados_realizados', lazy=True)
    asesor = db.relationship('Asesor', backref='traslados_solicitados', lazy=True)
    venta = db.relationship('Sale', backref='traslados_asociados', lazy=True)

    def __init__(self, **kwargs):
        super(StockTransfer, self).__init__(**kwargs)

class ArqueoCaja(db.Model):
    __tablename__ = 'arqueo_caja'
    
    id = db.Column(db.Integer, primary_key=True)
    vendedor_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    fecha_arqueo = db.Column(db.Date, nullable=False)

    base_inicial = db.Column(db.Numeric(10, 2), nullable=False, default=0.0)
    gastos_del_dia = db.Column(db.Numeric(10, 2), nullable=False, default=0.0)
    observaciones_gastos = db.Column(db.String(255), nullable=True)
    total_efectivo_sistema = db.Column(db.Numeric(10, 2), nullable=False, default=0.0)
    total_transferencia_sistema = db.Column(db.Numeric(10, 2), nullable=False, default=0.0)
    total_unidades_ch = db.Column(db.Numeric(10, 2), nullable=False, default=0.0)
    local_id = db.Column(db.Integer, nullable=True, default=1) # 1, 2, 3

    # Campos para Conciliación Física de Efectivo (Sobrante / Faltante)
    efectivo_fisico = db.Column(db.Numeric(10, 2), nullable=True, default=0.0)
    diferencia = db.Column(db.Numeric(10, 2), nullable=True, default=0.0)

    fecha_creacion = db.Column(db.DateTime, default=obtener_hora_bogota)

    asesor = db.relationship('Asesor', backref='arqueos', lazy=True)

    @property
    def efectivo_esperado(self):
        base = self.base_inicial or 0
        efectivo_sis = self.total_efectivo_sistema or 0
        gastos = self.gastos_del_dia or 0
        return float(base) + float(efectivo_sis) - float(gastos)

    @property
    def efectivo_contado(self):
        if self.efectivo_fisico is not None:
            return float(self.efectivo_fisico)
        return self.efectivo_esperado

    @property
    def monto_diferencia(self):
        if self.diferencia is not None:
            return float(self.diferencia)
        return float(self.efectivo_contado) - float(self.efectivo_esperado)

    @property
    def estado_cuadre(self):
        dif = self.monto_diferencia
        if dif > 0:
            return 'SOBRANTE'
        elif dif < 0:
            return 'FALTANTE'
        return 'CUADRADO'

    def __init__(self, **kwargs):
        super(ArqueoCaja, self).__init__(**kwargs)

class Maneo(db.Model):
    __tablename__ = 'maneos'

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    variant_id = db.Column(db.Integer, db.ForeignKey('product_variants.id'), nullable=True)
    local_vecino = db.Column(db.String(150), nullable=False)
    cantidad = db.Column(db.Integer, nullable=False)
    valor_unidad = db.Column(db.Numeric(12, 2), nullable=True, default=0)  # Valor pactado por unidad
    estado = db.Column(db.String(50), nullable=False, default='PENDIENTE') # PENDIENTE, FACTURADO, DEVUELTO
    local_id = db.Column(db.Integer, nullable=True, default=1) # 1, 2, 3
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    fecha_prestamo = db.Column(db.DateTime, default=obtener_hora_bogota)
    fecha_resolucion = db.Column(db.DateTime, nullable=True)

    producto = db.relationship('Product', backref='maneos', lazy=True)
    variante = db.relationship('ProductVariant', backref='maneos_rel', lazy=True)
    usuario = db.relationship('User', backref='maneos', lazy=True)
    asesor = db.relationship('Asesor', backref='maneos', lazy=True)

    def __init__(self, **kwargs):
        super(Maneo, self).__init__(**kwargs)

class Expense(db.Model):
    __tablename__ = 'expenses'
    
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    tipo_gasto = db.Column(db.String(50), nullable=False) # 'Gasto Diario' o 'Costo Indirecto'
    categoria = db.Column(db.String(100), nullable=False)
    descripcion = db.Column(db.String(255), nullable=True)
    monto = db.Column(db.Numeric(10, 2), nullable=False)
    metodo_pago = db.Column(db.String(50), nullable=False, default='efectivo')
    local_id = db.Column(db.Integer, nullable=True, default=1) # 1, 2, 3
    fecha_gasto = db.Column(db.DateTime, default=obtener_hora_bogota)

    usuario = db.relationship('User', backref='gastos', lazy=True)

    def __init__(self, **kwargs):
        super(Expense, self).__init__(**kwargs)

class Cliente(db.Model):
    __tablename__ = 'clientes'

    id = db.Column(db.Integer, primary_key=True)
    nombre_o_razon_social = db.Column(db.String(150), nullable=False)
    documento_o_nit = db.Column(db.String(50), unique=True, nullable=False, index=True)
    telefono = db.Column(db.String(50), nullable=False)
    email = db.Column(db.String(120), nullable=True)
    direccion = db.Column(db.String(255), nullable=True)
    creado_por_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True) # ID del vendedor/admin que lo creó
    fecha_registro = db.Column(db.DateTime, default=obtener_hora_bogota)

    facturas = db.relationship('FacturaBodega', backref='cliente', lazy=True)
    abonos = db.relationship('AbonoBodega', backref='cliente', lazy=True)

    def __init__(self, **kwargs):
        super(Cliente, self).__init__(**kwargs)

    @property
    def total_contado(self):
        return sum(f.monto_total for f in self.facturas if f.modalidad == 'contado')

    @property
    def total_credito(self):
        return sum(f.monto_total for f in self.facturas if f.modalidad == 'credito')

    @property
    def total_abonado(self):
        # Solo sumamos abonos que NO son de facturas de contado (los de contado ya se reflejan en total_contado)
        return sum(a.monto for a in self.abonos if not (a.factura and a.factura.modalidad == 'contado'))

    @property
    def deuda_total(self):
        # La deuda es el total de crédito menos lo abonado a crédito o a cuenta global
        return self.total_credito - self.total_abonado

    @property
    def estado_global(self):
        return "Con Deuda" if self.deuda_total > 0 else "Al Día"

class FacturaBodega(db.Model):
    __tablename__ = 'facturas_bodega'

    id = db.Column(db.Integer, primary_key=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey('clientes.id'), nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    numero_factura = db.Column(db.String(100), nullable=False)
    archivo_ruta = db.Column(db.String(255), nullable=True)
    monto_total = db.Column(db.Numeric(10, 2), nullable=False, default=0.0)
    modalidad = db.Column(db.String(50), nullable=False, default='credito') # contado o credito
    estado = db.Column(db.String(50), nullable=False, default='Pendiente') # Pendiente, Parcial, Pagado
    fecha_subida = db.Column(db.DateTime, default=obtener_hora_bogota)

    usuario = db.relationship('User', backref='facturas_subidas', lazy=True)
    abonos = db.relationship('AbonoBodega', backref='factura', lazy=True, cascade="all, delete-orphan")
    detalles = db.relationship('FacturaBodegaDetalle', backref='factura', lazy=True, cascade="all, delete-orphan")

    def __init__(self, **kwargs):
        super(FacturaBodega, self).__init__(**kwargs)

    @property
    def saldo_pendiente(self):
        # Esta propiedad se vuelve menos relevante con abonos globales, 
        # pero podemos mantenerla como una referencia teórica si no hay abonos.
        # Sin embargo, para no romper código existente, la dejamos así por ahora.
        total_abonado_factura = sum(abono.monto for abono in self.abonos) or 0
        return self.monto_total - total_abonado_factura

class FacturaBodegaDetalle(db.Model):
    __tablename__ = 'facturas_bodega_detalles'

    id = db.Column(db.Integer, primary_key=True)
    factura_id = db.Column(db.Integer, db.ForeignKey('facturas_bodega.id'), nullable=False)
    producto_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    variant_id = db.Column(db.Integer, db.ForeignKey('product_variants.id'), nullable=True)
    cantidad = db.Column(db.Integer, nullable=False)
    precio_venta = db.Column(db.Numeric(10, 2), nullable=True) # Opcional para futuros análisis

    producto = db.relationship('Product', backref='detalles_factura_bodega', lazy=True)
    variante = db.relationship('ProductVariant', backref='detalles_factura_bodega_rel', lazy=True)

    def __init__(self, **kwargs):
        super(FacturaBodegaDetalle, self).__init__(**kwargs)

class AbonoBodega(db.Model):
    __tablename__ = 'abonos_bodega'

    id = db.Column(db.Integer, primary_key=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey('clientes.id'), nullable=False)
    factura_id = db.Column(db.Integer, db.ForeignKey('facturas_bodega.id'), nullable=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    monto = db.Column(db.Numeric(10, 2), nullable=False)
    metodo_pago = db.Column(db.String(50), nullable=False, default='efectivo')
    observacion = db.Column(db.String(255), nullable=True)
    fecha_abono = db.Column(db.DateTime, default=obtener_hora_bogota)

    usuario = db.relationship('User', backref='abonos_registrados', lazy=True)
    asesor = db.relationship('Asesor', backref='abonos_bodega', lazy=True)

    def __init__(self, **kwargs):
        super(AbonoBodega, self).__init__(**kwargs)

class LocalConfig(db.Model):
    __tablename__ = 'local_configs'

    id = db.Column(db.Integer, primary_key=True)
    local_id = db.Column(db.Integer, unique=True, nullable=False) # 1, 2, 3
    descontar_inventario = db.Column(db.Boolean, nullable=False, default=False)
    permitir_fecha_retroactiva = db.Column(db.Boolean, nullable=False, default=False)
    fecha_actualizacion = db.Column(db.DateTime, default=obtener_hora_bogota, onupdate=obtener_hora_bogota)

    def __init__(self, **kwargs):
        super(LocalConfig, self).__init__(**kwargs)


class Provider(db.Model):
    __tablename__ = 'providers'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(150), nullable=False)
    empresa = db.Column(db.String(150), nullable=True)
    telefono = db.Column(db.String(50), nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=obtener_hora_bogota)

    invoices = db.relationship('ProviderInvoice', backref='provider', lazy=True, cascade='all, delete-orphan')
    payments = db.relationship('ProviderPayment', backref='provider', lazy=True, cascade='all, delete-orphan')

    def __init__(self, **kwargs):
        super(Provider, self).__init__(**kwargs)


class ProviderInvoice(db.Model):
    __tablename__ = 'provider_invoices'

    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey('providers.id', ondelete='CASCADE'), nullable=False)
    monto_total = db.Column(db.Numeric(12, 2), nullable=False)
    numero_factura = db.Column(db.String(100), nullable=True)
    descripcion = db.Column(db.String(255), nullable=True)
    comprobante = db.Column(db.String(255), nullable=True)
    fecha_factura = db.Column(db.DateTime, default=obtener_hora_bogota)

    def __init__(self, **kwargs):
        super(ProviderInvoice, self).__init__(**kwargs)


class ProviderPayment(db.Model):
    __tablename__ = 'provider_payments'

    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey('providers.id', ondelete='CASCADE'), nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    local_id = db.Column(db.Integer, nullable=True, default=1) # 1, 2, 3
    expense_id = db.Column(db.Integer, db.ForeignKey('expenses.id', ondelete='SET NULL'), nullable=True)
    monto_abonado = db.Column(db.Numeric(12, 2), nullable=False)
    metodo_pago = db.Column(db.String(50), nullable=False, default='efectivo')
    observacion = db.Column(db.String(255), nullable=True)
    comprobante = db.Column(db.String(255), nullable=True)
    fecha_pago = db.Column(db.DateTime, default=obtener_hora_bogota)

    usuario = db.relationship('User', backref='provider_payments', lazy=True)
    expense = db.relationship('Expense', backref='provider_payment_rel', lazy=True)
    asesor = db.relationship('Asesor', backref='pagos_proveedores', lazy=True)

    @property
    def metodo_pago_display(self):
        mapa = {
            'efectivo': 'Efectivo',
            'nequi': 'Nequi',
            'bancolombia': 'Bancolombia',
            'daviplata': 'Daviplata',
            'bold': 'Bold',
            'addi': 'Addi',
            'qr_llave': 'QR / Llave'
        }
        return mapa.get((self.metodo_pago or '').lower(), (self.metodo_pago or 'Efectivo').capitalize())

    def __init__(self, **kwargs):
        super(ProviderPayment, self).__init__(**kwargs)



class Asesor(db.Model):
    __tablename__ = 'asesores'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(150), nullable=False)
    local_id = db.Column(db.Integer, nullable=False, default=1) # 1, 2, 3
    estado = db.Column(db.String(20), nullable=False, default='Activo') # 'Activo' o 'Inactivo'
    fecha_registro = db.Column(db.DateTime, default=obtener_hora_bogota)

    def __init__(self, **kwargs):
        super(Asesor, self).__init__(**kwargs)


class ServerPayment(db.Model):
    __tablename__ = 'server_payments'

    id = db.Column(db.Integer, primary_key=True)
    anio = db.Column(db.Integer, nullable=False)
    mes = db.Column(db.Integer, nullable=False)
    estado = db.Column(db.String(20), nullable=False, default='pagado') # 'pagado', 'pendiente'
    fecha_pago = db.Column(db.DateTime, default=obtener_hora_bogota)
    observacion = db.Column(db.String(255), nullable=True)

    def __init__(self, **kwargs):
        super(ServerPayment, self).__init__(**kwargs)


class TreasuryAdjustment(db.Model):
    """Modelo para registrar saldos a favor, cadenas, aportes de capital y ajustes
    de liquidez en cuentas bancarias/efectivo sin inflar las ventas de las sedes."""
    __tablename__ = 'treasury_adjustments'

    id = db.Column(db.Integer, primary_key=True)
    tipo_movimiento = db.Column(db.String(20), nullable=False, default='ingreso') # 'ingreso' o 'egreso'
    categoria = db.Column(db.String(100), nullable=False) # 'Saldo a Favor', 'Cadena / Ahorro', 'Aporte de Capital', 'Reintegro Bancario', 'Otros Ingresos'
    concepto = db.Column(db.String(255), nullable=False)
    monto = db.Column(db.Numeric(12, 2), nullable=False)
    metodo_pago = db.Column(db.String(50), nullable=False) # 'nequi', 'bancolombia', 'efectivo', 'daviplata', 'bold', 'addi'
    local_id = db.Column(db.Integer, nullable=True) # 1, 2, 3 o None (Bolsa General)
    fecha_efectiva = db.Column(db.DateTime, nullable=False, default=obtener_hora_bogota)
    fecha_registro = db.Column(db.DateTime, default=obtener_hora_bogota)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    comprobante = db.Column(db.String(255), nullable=True)
    grupo_operacion_id = db.Column(db.String(50), nullable=True)

    usuario = db.relationship('User', backref='ajustes_tesoreria', lazy=True)
    asesor = db.relationship('Asesor', backref='ajustes_tesoreria', lazy=True)

    def __init__(self, **kwargs):
        super(TreasuryAdjustment, self).__init__(**kwargs)


class ClienteCredito(db.Model):
    """Clientes exclusivos para ventas a Crédito / Plan Separe en POS (separados de Bodega)."""
    __tablename__ = 'clientes_credito'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(150), nullable=False)
    documento = db.Column(db.String(50), unique=True, nullable=False, index=True)
    telefono = db.Column(db.String(50), nullable=False)
    email = db.Column(db.String(120), nullable=True)
    direccion = db.Column(db.String(255), nullable=True)
    observaciones = db.Column(db.Text, nullable=True)
    local_id = db.Column(db.Integer, nullable=True, default=1)
    creado_por_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    fecha_registro = db.Column(db.DateTime, default=obtener_hora_bogota)

    creditos = db.relationship('CreditoVenta', backref='cliente', lazy=True)

    def __init__(self, **kwargs):
        super(ClienteCredito, self).__init__(**kwargs)

    @property
    def deuda_total(self):
        return sum(
            (c.saldo_pendiente for c in self.creditos if c.estado != 'Anulado'),
            Decimal('0.00')
        )


class CreditoVenta(db.Model):
    """Registro de venta a Crédito / Apartado (Plan Separe) vinculada a una Sale."""
    __tablename__ = 'creditos_venta'

    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey('sales.id'), nullable=False, unique=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey('clientes_credito.id'), nullable=False)
    local_id = db.Column(db.Integer, nullable=False, default=1)
    vendedor_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    monto_total = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    estado = db.Column(db.String(30), nullable=False, default='Pendiente')  # Pendiente, Pagado, Entregado, Anulado
    entregado = db.Column(db.Boolean, nullable=False, default=False)
    fecha_entrega = db.Column(db.DateTime, nullable=True)
    fecha_proximo_pago = db.Column(db.Date, nullable=True)
    token_publico = db.Column(db.String(64), unique=True, nullable=False, index=True, default=lambda: secrets.token_urlsafe(24))
    observaciones = db.Column(db.Text, nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=obtener_hora_bogota)

    venta = db.relationship('Sale', backref=db.backref('credito', uselist=False, lazy=True), lazy=True)
    vendedor = db.relationship('User', backref='creditos_creados', lazy=True)
    asesor = db.relationship('Asesor', backref='creditos_asesor', lazy=True)
    abonos = db.relationship('CreditoAbono', backref='credito', lazy=True, cascade='all, delete-orphan', order_by='CreditoAbono.fecha_abono.desc()')

    def __init__(self, **kwargs):
        if 'token_publico' not in kwargs or not kwargs.get('token_publico'):
            kwargs['token_publico'] = secrets.token_urlsafe(24)
        super(CreditoVenta, self).__init__(**kwargs)

    @property
    def total_abonado(self):
        return sum((Decimal(str(a.monto or 0)) for a in self.abonos), Decimal('0.00'))

    @property
    def saldo_pendiente(self):
        total = Decimal(str(self.monto_total or 0))
        pend = total - self.total_abonado
        return pend if pend > Decimal('0.00') else Decimal('0.00')

    @property
    def porcentaje_pagado(self):
        total = Decimal(str(self.monto_total or 0))
        if total <= 0:
            return 100
        pct = int((self.total_abonado / total) * 100)
        return min(pct, 100)


class CreditoAbono(db.Model):
    """Abonos (inicial y posteriores) realizados a un Crédito / Apartado."""
    __tablename__ = 'creditos_abonos'

    id = db.Column(db.Integer, primary_key=True)
    credito_id = db.Column(db.Integer, db.ForeignKey('creditos_venta.id'), nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    asesor_id = db.Column(db.Integer, db.ForeignKey('asesores.id'), nullable=True)
    local_id = db.Column(db.Integer, nullable=False, default=1)
    monto = db.Column(db.Numeric(12, 2), nullable=False)
    metodo_pago = db.Column(db.String(50), nullable=False, default='efectivo')
    es_inicial = db.Column(db.Boolean, nullable=False, default=False)
    observacion = db.Column(db.String(255), nullable=True)
    fecha_abono = db.Column(db.DateTime, default=obtener_hora_bogota)

    usuario = db.relationship('User', backref='abonos_credito_registrados', lazy=True)
    asesor = db.relationship('Asesor', backref='abonos_credito_asesor', lazy=True)

    def __init__(self, **kwargs):
        super(CreditoAbono, self).__init__(**kwargs)




