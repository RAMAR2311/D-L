import os
from dotenv import load_dotenv
load_dotenv()

from flask import Flask, redirect, url_for
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_login import LoginManager, current_user
from flask_wtf.csrf import CSRFProtect

# Importar la instancia de db desde models
from models import db, User

def create_app():
    app = Flask(__name__)
    
    # Configuración mediante variables de entorno (con fallback a PostgreSQL local)
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-key-super-secreta')
    
    # Para la conexión a PostgreSQL, psycopg2 es el default de SQLALchemy al usar postgresql://
    app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'postgresql://postgres:admin123@localhost:5432/RC')
    
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'uploads')
    app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024  # 32 MB límite de subida

    @app.errorhandler(413)
    def request_entity_too_large(error):
        from flask import flash, redirect, request
        flash('El archivo enviado es demasiado grande (máximo 32MB).', 'danger')
        return redirect(request.referrer or url_for('inventory_bp.index'))

    # Inicializar Extensiones
    db.init_app(app)
    Migrate(app, db)
    csrf = CSRFProtect(app)
    
    login_manager = LoginManager()
    login_manager.login_view = 'auth_bp.login'
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    # Importar y Registrar Blueprints
    from routes.sales import sales_bp
    from routes.inventory import inventory_bp
    from routes.auth import auth_bp
    from routes.arqueo import arqueo_bp
    from routes.gastos import gastos_bp
    
    from routes.puntos import puntos_bp
    from routes.traslados import traslados_bp

    app.register_blueprint(sales_bp, url_prefix='/sales')
    app.register_blueprint(inventory_bp, url_prefix='/inventory')
    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(arqueo_bp, url_prefix='/arqueo')
    app.register_blueprint(gastos_bp, url_prefix='/gastos')
    app.register_blueprint(puntos_bp, url_prefix='/puntos')
    app.register_blueprint(traslados_bp, url_prefix='/traslados')
    
    # Registro de Blueprint Admin
    from routes.admin import admin_bp
    app.register_blueprint(admin_bp, url_prefix='/admin')

    # Registro de Blueprint Bodega
    from routes.bodega import bodega_bp
    app.register_blueprint(bodega_bp, url_prefix='/bodega')

    # Registro de Blueprint Proveedores
    from routes.providers import providers_bp
    app.register_blueprint(providers_bp)

    # Registro de Blueprint Asesores
    from routes.asesores import asesores_bp
    app.register_blueprint(asesores_bp)

    # Registro de Blueprint Maneos
    from routes.maneos import maneos_bp
    app.register_blueprint(maneos_bp, url_prefix='/maneos')

    # Registro de Blueprint Créditos / Apartados
    from routes.creditos import creditos_bp
    app.register_blueprint(creditos_bp)


    @app.template_filter('cop')
    def cop_filter(value):
        if value is None:
            return "0"
        try:
            # Formateo a moneda colombiana (separador de miles con coma, como pidió el usuario)
            return "{:,.0f}".format(float(value))
        except (ValueError, TypeError):
            return value

    @app.context_processor
    def inject_pago_servidor():
        import urllib.parse
        from models import ServerPayment, obtener_hora_bogota
        from itsdangerous import URLSafeTimedSerializer

        try:
            ahora = obtener_hora_bogota()
            anio_actual = ahora.year
            mes_actual = ahora.month
            dia_actual = ahora.day

            # Buscar si el mes actual está pagado
            pago = ServerPayment.query.filter_by(anio=anio_actual, mes=mes_actual, estado='pagado').first()

            # Generar token de confirmación firmado con SECRET_KEY para este mes
            serializer = URLSafeTimedSerializer(app.config['SECRET_KEY'])
            token_confirmacion = serializer.dumps({'anio': anio_actual, 'mes': mes_actual}, salt='server-payment-salt')

            # Construir URL de confirmación completa
            from flask import request
            server_host = request.host_url.rstrip('/') if request else ''
            url_confirmacion = f"{server_host}/servidor/confirmar-pago?token={token_confirmacion}"

            # Nombres de meses en español
            nombres_meses = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]
            nombre_mes = nombres_meses[mes_actual] if 1 <= mes_actual <= 12 else str(mes_actual)

            monto_servidor = os.environ.get('VALOR_MENSUALIDAD_SERVIDOR', '100.000')

            # Mensaje encoded para WhatsApp
            msg_txt = f"Hola, adjunto el comprobante de pago de la mensualidad del servidor Zenic (${monto_servidor} COP) para {nombre_mes} {anio_actual}.\n\nPara confirmar mi pago en el sistema con 1 solo clic, toca aquí:\n{url_confirmacion}"
            whatsapp_url = f"https://wa.me/573115643557?text={urllib.parse.quote(msg_txt)}"

            dias_para_el_15 = 15 - dia_actual
            dias_gabela = (20 - dia_actual + 1) if (16 <= dia_actual <= 20) else 0

            if pago:
                estado = 'pagado'
            elif dia_actual <= 6:
                # Días 1 al 6: Notificación pequeña circular arriba a la derecha ("Al Día")
                estado = 'al_dia'
            elif dia_actual < 15:
                # Días 7 al 14: Alerta preventiva compacta (semana de anticipación)
                estado = 'preventivo'
            elif dia_actual == 15:
                # Día 15: Día de Pago
                estado = 'hoy'
            elif dia_actual <= 20:
                # Días 16 al 20: 5 Días de Gabela (Periodo de Gracia)
                estado = 'gabela'
            else:
                # Día 21+: Vencido tras agotar los 5 días de gabela
                estado = 'vencido'

            return {
                'pago_servidor': {
                    'estado': estado,
                    'mes_nombre': nombre_mes,
                    'anio': anio_actual,
                    'monto': monto_servidor,
                    'dias_restantes': dias_para_el_15,
                    'dias_vencido': abs(dias_para_el_15),
                    'dias_gabela': dias_gabela,
                    'whatsapp_url': whatsapp_url,
                    'nu_llave': '@QEI910',
                    'nequi_num': '3505422186'
                }
            }


        except Exception:
            return {'pago_servidor': {'estado': 'pagado'}}

    @app.route('/servidor/confirmar-pago', methods=['GET', 'POST'])
    @csrf.exempt
    def confirmar_pago_servidor():
        import html
        from flask import request, url_for
        from itsdangerous import URLSafeTimedSerializer, BadSignature
        from models import ServerPayment, db, obtener_hora_bogota

        nombres_meses = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]
        ahora = obtener_hora_bogota()
        anio_default = ahora.year
        mes_default = ahora.month

        token = request.args.get('token') or request.form.get('token')
        if token:
            token = token.strip()

        token_invalido = False
        anio = None
        mes = None

        if token:
            serializer = URLSafeTimedSerializer(app.config['SECRET_KEY'])
            try:
                data = serializer.loads(token, salt='server-payment-salt')
                anio = int(data.get('anio', anio_default))
                mes = int(data.get('mes', mes_default))
            except (BadSignature, Exception):
                token_invalido = True

        if not anio or not mes:
            try:
                anio = int(request.values.get('anio', anio_default))
                mes = int(request.values.get('mes', mes_default))
            except (ValueError, TypeError):
                anio = anio_default
                mes = mes_default

        if mes < 1 or mes > 12:
            mes = mes_default

        nombre_mes = nombres_meses[mes] if 1 <= mes <= 12 else str(mes)
        pago = ServerPayment.query.filter_by(anio=anio, mes=mes).first()

        error_msg = ""
        success_msg = ""
        pin_esperado = os.environ.get('PIN_CONFIRMACION_SERVIDOR', '9876')

        if request.method == 'POST':
            pin_ingresado = request.form.get('pin', '').strip()
            action = request.form.get('action', 'confirmar')

            if action == 'confirmar':
                if pin_ingresado == pin_esperado:
                    if not pago:
                        pago = ServerPayment(anio=anio, mes=mes, estado='pagado', fecha_pago=obtener_hora_bogota())
                        db.session.add(pago)
                    else:
                        pago.estado = 'pagado'
                        pago.fecha_pago = obtener_hora_bogota()

                    db.session.commit()
                    success_msg = f"¡Pago de {nombre_mes} {anio} registrado con éxito!"
                else:
                    error_msg = "🚨 PIN de confirmación incorrecto. Inténtalo nuevamente."

        # Si ya está pagado y no hubo error de PIN en POST
        if pago and pago.estado == 'pagado' and not error_msg:
            return f"""
            <!DOCTYPE html>
            <html lang="es">
            <head>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <title>Pago Confirmado - Servidor Zenic</title>
                <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
                <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css">
                <style>
                    body {{ background: #f4f6f8; font-family: 'Segoe UI', sans-serif; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; padding: 20px; }}
                    .card-success {{ background: #fff; border: 3px solid #100F0D; border-radius: 1.25rem; box-shadow: 6px 6px 0px #100F0D; padding: 2.5rem; text-align: center; max-width: 480px; width: 100%; }}
                </style>
            </head>
            <body>
                <div class="card-success">
                    <div class="mb-3 text-success">
                        <i class="fa-solid fa-circle-check fa-4x"></i>
                    </div>
                    <h2 class="fw-bold text-dark mb-2">¡Pago Confirmado!</h2>
                    <p class="text-secondary fs-5 mb-3">La mensualidad del <strong>Servidor Zenic</strong> para <strong>{nombre_mes} {anio}</strong> está registrada como <strong>PAGADA</strong>.</p>
                    <div class="alert alert-success border-2 border-dark rounded-3 py-2 fw-semibold mb-4">
                        ✅ Alerta de pago desactivada en el sistema.
                    </div>
                    <div class="d-grid gap-2">
                        <a href="{url_for('index')}" class="btn btn-dark btn-lg fw-bold border-2 shadow-sm">Ir a la Aplicación</a>
                        <a href="?mes={mes}&anio={anio}" class="btn btn-outline-secondary btn-sm fw-semibold mt-2">Ver / Cambiar Mes</a>
                    </div>
                </div>
            </body>
            </html>
            """

        meses_options = "".join([f'<option value="{i}" {"selected" if i == mes else ""}>{nombres_meses[i]}</option>' for i in range(1, 13)])
        anios_options = "".join([f'<option value="{y}" {"selected" if y == anio else ""}>{y}</option>' for y in range(anio_default - 1, anio_default + 3)])

        token_warning_html = ""
        if token_invalido:
            token_warning_html = '<div class="alert alert-warning border-2 border-dark rounded-3 py-2 fw-semibold mb-3 small">⚠️ El token del enlace no es válido o cambió la clave secreta. Puedes confirmar seleccionando el mes abajo.</div>'

        return f"""
        <!DOCTYPE html>
        <html lang="es">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>Autorizar Pago - Servidor Zenic</title>
            <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
            <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css">
            <style>
                body {{ background: #f4f6f8; font-family: 'Segoe UI', sans-serif; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; padding: 20px; }}
                .card-pin {{ background: #fff; border: 3px solid #100F0D; border-radius: 1.25rem; box-shadow: 6px 6px 0px #100F0D; padding: 2.2rem; text-align: center; max-width: 480px; width: 100%; }}
                .form-control, .form-select {{ border: 2px solid #100F0D; border-radius: 0.6rem; }}
                .form-control:focus, .form-select:focus {{ border-color: #100F0D; box-shadow: 0 0 0 0.25rem rgba(0,0,0,0.1); }}
            </style>
        </head>
        <body>
            <div class="card-pin">
                <div class="mb-3 text-warning">
                    <i class="fa-solid fa-shield-halved fa-3x text-dark"></i>
                </div>
                <h3 class="fw-bold text-dark mb-1">Confirmar Pago Servidor</h3>
                <p class="text-muted small mb-3">Mensualidad <strong>Servidor Zenic</strong></p>

                {f'<div class="alert alert-danger border-2 border-dark rounded-3 py-2 fw-semibold mb-3 small">{html.escape(error_msg)}</div>' if error_msg else ''}
                {token_warning_html}

                <form method="POST" action="">
                    <input type="hidden" name="token" value="{html.escape(token or '')}">
                    <input type="hidden" name="action" value="confirmar">

                    <div class="row g-2 mb-3 text-start">
                        <div class="col-7">
                            <label class="form-label small fw-bold text-secondary mb-1">Mes a Confirmar</label>
                            <select name="mes" class="form-select fw-bold" onchange="this.form.submit()">
                                {meses_options}
                            </select>
                        </div>
                        <div class="col-5">
                            <label class="form-label small fw-bold text-secondary mb-1">Año</label>
                            <select name="anio" class="form-select fw-bold" onchange="this.form.submit()">
                                {anios_options}
                            </select>
                        </div>
                    </div>

                    <div class="mb-3 text-start">
                        <label class="form-label small fw-bold text-secondary mb-1">Token de Verificación (Opcional / Automático)</label>
                        <input type="text" name="token" class="form-control form-control-sm font-monospace" placeholder="Pega el token aquí si tienes uno..." value="{html.escape(token or '')}">
                    </div>

                    <div class="mb-4 text-start">
                        <label class="form-label small fw-bold text-dark mb-1">
                            <i class="fa-solid fa-key me-1"></i> Ingresa el PIN Secreto del Proveedor:
                        </label>
                        <input type="password" name="pin" class="form-control form-control-lg text-center fw-bold" placeholder="••••" maxlength="10" required autofocus autocomplete="off" style="letter-spacing: 4px; font-size: 1.5rem;">
                        <span class="text-muted small" style="font-size: 0.75rem;">PIN Maestro del Sistema Zenic</span>
                    </div>

                    <button type="submit" class="btn btn-success btn-lg w-100 fw-bold border-2 border-dark shadow-sm py-2">
                        <i class="fa-solid fa-check-double me-2"></i> Confirmar Pago ({nombre_mes} {anio})
                    </button>
                </form>

                <div class="mt-4 pt-3 border-top">
                    <a href="{url_for('index')}" class="btn btn-link text-decoration-none text-muted small fw-semibold">
                        <i class="fa-solid fa-arrow-left me-1"></i> Regresar a la Aplicación
                    </a>
                </div>
            </div>
        </body>
        </html>
        """

    @app.route('/')
    def index():

        # Redirección de sesión y rol de usuario
        if not current_user.is_authenticated:
            return redirect(url_for('auth_bp.login'))
            
        if current_user.rol == 'admin':
            return redirect(url_for('admin_bp.dashboard'))
            
        if current_user.rol == 'bodega' or current_user.rol == 'vendedor_bodega':
            return redirect(url_for('bodega_bp.dashboard'))
            
        # Por defecto, Vendedores van directo a Cajas
        return redirect(url_for('sales_bp.procesar_venta'))

    @app.route('/sw.js')
    def service_worker():
        from flask import send_from_directory
        return send_from_directory('static', 'sw.js', mimetype='application/javascript')

    return app

if __name__ == '__main__':
    app = create_app()
    
    # ---------------- LÓGICA DE INICIALIZACIÓN ----------------
    with app.app_context():
        from models import db, User
        from werkzeug.security import generate_password_hash
        
        # Aseguramos que las tablas existan sin romper migraciones
        db.create_all()
        
        # Crear la carpeta de imágenes si no existe
        os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
        
        # Verificamos e instanciamos al Administrador si no existe
        if not User.query.filter_by(email='admin@dl.com').first() and not User.query.filter_by(email='admin@koba.com').first():
            master_admin = User(
                nombre='Administrador Principal',
                email='admin@dl.com',
                password_hash=generate_password_hash('Admin123'),
                rol='admin' # Rol dictaminado por los requerimientos
            )
            db.session.add(master_admin)
            db.session.commit()
            print("🚀 [INFO] Usuario maestro 'admin@dl.com' fue creado automáticamente.")
            
    port = int(os.environ.get('PORT', 5000))
    app.run(debug=True, port=port)
