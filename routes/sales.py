from flask import Blueprint, request, jsonify, flash, redirect, render_template, abort, url_for, session
from flask_login import login_required, current_user
from models import db, Product, ProductVariant, Sale, SaleDetail, SalePayment, Expense, User, Punto, PuntoTransaction, Asesor, ClienteCredito, CreditoVenta, CreditoAbono, obtener_hora_bogota
from decorators import admin_required
from decimal import Decimal
from datetime import datetime, timedelta
from sqlalchemy import or_, and_
from sqlalchemy.orm import joinedload, selectinload

sales_bp = Blueprint('sales_bp', __name__)

@sales_bp.route('/nueva', methods=['GET', 'POST'])
@login_required
def procesar_venta():
    if request.method == 'GET':
        return redirect(url_for('sales_bp.caja_visual'))

    """
    Se espera que los datos vengan en el cuerpo de la petición (JSON)
    Ej: {'items': [{ 'product_id': 1, 'cantidad': 2, 'precio_final': 15.50}, ...], 'metodo_pago': 'transferencia'}
    """
    data = request.get_json()
    items = data.get('items', [])
    pagos_data = data.get('pagos', [])  # Nuevo: array de pagos mixtos
    metodo_pago_legacy = data.get('metodo_pago', 'efectivo')  # Retrocompatibilidad
    es_credito = bool(data.get('es_credito', False))
    credito_data = data.get('credito') or {}
    
    if not items:
        return jsonify({'error': 'No se enviaron productos para la venta'}), 400

    # Si no se envían pagos en el nuevo formato, crear uno único con el método legacy
    if not pagos_data and not es_credito:
        pagos_data = [{'metodo_pago': metodo_pago_legacy, 'monto': None}]  # monto=None se llenará con el total

    try:
        # Determinar el método de pago principal (para la columna legacy de retrocompatibilidad)
        if es_credito:
            metodo_pago_principal = 'credito'
        elif len(pagos_data) == 1:
            metodo_pago_principal = pagos_data[0].get('metodo_pago', 'efectivo')
        else:
            metodo_pago_principal = 'mixto'

        # Manejar Fecha de Venta para registros de fechas anteriores (Requiere autorización)
        fecha_venta_str = data.get('fecha_venta')
        fecha_venta_obj = obtener_hora_bogota()
        if fecha_venta_str and current_user.puede_cambiar_fecha_venta():
            try:
                fecha_seleccionada = datetime.strptime(fecha_venta_str, '%Y-%m-%d').date()
                if fecha_seleccionada != fecha_venta_obj.date():
                    fecha_venta_obj = datetime.combine(fecha_seleccionada, fecha_venta_obj.time())
            except ValueError:
                pass

        # Validar Asesor Responsable obligatorio
        asesor_id_raw = data.get('asesor_id')
        if not asesor_id_raw:
            return jsonify({'error': 'Debes asignar obligatoriamente un Asesor Responsable para registrar la venta.'}), 400
        try:
            asesor_id_val = int(asesor_id_raw)
            asesor_obj = db.session.get(Asesor, asesor_id_val)
            if not asesor_obj:
                return jsonify({'error': 'El Asesor seleccionado no existe o no es válido.'}), 400
        except (ValueError, TypeError):
            return jsonify({'error': 'Asesor no válido.'}), 400

        # Determinar Sede Venta según rol
        if current_user.rol != 'admin':
            local_id_venta = current_user.local_asignado or 1
        else:
            try:
                local_id_venta = int(data.get('local_id') or 1)
            except (ValueError, TypeError):
                local_id_venta = 1
            session['pos_active_local'] = str(local_id_venta)

        nueva_venta = Sale(
            vendedor_id=current_user.id,
            asesor_id=asesor_id_val,
            monto_total=Decimal('0.00'),
            metodo_pago=metodo_pago_principal,
            fecha_venta=fecha_venta_obj,
            local_id=local_id_venta
        )
        db.session.add(nueva_venta)
        db.session.flush()


        monto_total = Decimal('0.00')

        for item in items:
            product_id = item.get('product_id')
            variant_id = item.get('variant_id') # Posible variante
            cantidad_vendida = int(item.get('cantidad', 0))
            precio_venta_final = Decimal(str(item.get('precio_final', '0.00')))
            es_manual = item.get('es_manual', False)
            es_obsequio = item.get('es_obsequio', False)

            if cantidad_vendida <= 0:
                raise ValueError("La cantidad vendida debe ser mayor a 0.")

            if es_manual:
                # Producto manual / externo (Punto) — no descuenta stock de inventario propio
                nombre_manual = item.get('nombre_manual', 'Producto Externo')
                precio_costo_manual = Decimal(str(item.get('precio_costo', '0.00')))
                punto_id_item = item.get('punto_id')
                nombre_punto_item = item.get('nombre_punto', '').strip()

                punto_obj = None
                if punto_id_item:
                    punto_obj = Punto.query.get(int(punto_id_item))
                elif nombre_punto_item:
                    punto_obj = Punto.query.filter_by(nombre=nombre_punto_item).first()
                    if not punto_obj:
                        punto_obj = Punto(nombre=nombre_punto_item)
                        db.session.add(punto_obj)
                        db.session.flush()

                detalle = SaleDetail(
                    sale_id=nueva_venta.id,
                    product_id=None,
                    variant_id=None,
                    punto_id=punto_obj.id if punto_obj else None,
                    cantidad_vendida=cantidad_vendida,
                    precio_venta_final=precio_venta_final,
                    nombre_manual=nombre_manual,
                    precio_costo_manual=precio_costo_manual
                )
                db.session.add(detalle)
                monto_total += (precio_venta_final * cantidad_vendida)

                # Si está asociado a un Punto, registrar la deuda (Cargo) en su estado de cuenta
                if punto_obj and precio_costo_manual > 0:
                    cargo_punto = PuntoTransaction(
                        punto_id=punto_obj.id,
                        sale_id=nueva_venta.id,
                        usuario_id=current_user.id,
                        tipo_movimiento='cargo',
                        monto=(precio_costo_manual * cantidad_vendida),
                        local_id=local_id_venta,
                        fecha=fecha_venta_obj,
                        descripcion=f"Venta POS D&L {local_id_venta}: {nombre_manual} ({cantidad_vendida} uds)"
                    )
                    db.session.add(cargo_punto)
                elif not punto_obj and precio_costo_manual > 0:
                    # Retrocompatibilidad si no se seleccionó punto
                    gasto_externo = Expense(
                        usuario_id=current_user.id,
                        tipo_gasto='Gasto Diario',
                        categoria='Pago Prod. Externo',
                        descripcion=f"Pago por producto manual prestado: {nombre_manual}",
                        monto=(precio_costo_manual * cantidad_vendida),
                        local_id=local_id_venta,
                        fecha_gasto=fecha_venta_obj
                    )
                    db.session.add(gasto_externo)
            else:
                # Producto del inventario propio
                producto = Product.query.with_for_update().get(product_id)
                
                if not producto:
                    raise ValueError(f"El producto con ID {product_id} no existe.")

                es_traslado = item.get('es_traslado', False)
                local_origen_id = item.get('local_origen_id')
                asesor_id_traslado = item.get('asesor_id_traslado')
                observacion_traslado = item.get('observacion_traslado', '')

                if variant_id:
                    variante = ProductVariant.query.with_for_update().get(variant_id)
                    if not variante:
                        raise ValueError(f"La variante con ID {variant_id} no existe.")
                    
                    # Manejo de Traslado previo si el item fue solicitado desde otra sede
                    if es_traslado and local_origen_id:
                        loc_origen_num = int(local_origen_id)
                        stock_origen = variante.get_stock_local(str(loc_origen_num))
                        if cantidad_vendida > stock_origen:
                            raise ValueError(f"Stock insuficiente en D&L {loc_origen_num} para trasladar '{variante.nombre_variante}' de '{producto.nombre}'. Disponible: {stock_origen}.")
                        
                        setattr(variante, f'stock_local_{loc_origen_num}', getattr(variante, f'stock_local_{loc_origen_num}') - cantidad_vendida)
                        setattr(variante, f'stock_local_{local_id_venta}', getattr(variante, f'stock_local_{local_id_venta}', 0) + cantidad_vendida)

                        from models import StockTransfer
                        nuevo_traslado = StockTransfer(
                            product_id=producto.id,
                            variant_id=variante.id,
                            local_origen_id=loc_origen_num,
                            local_destino_id=local_id_venta,
                            cantidad=cantidad_vendida,
                            usuario_id=current_user.id,
                            asesor_id=int(asesor_id_traslado) if asesor_id_traslado else asesor_id_val,
                            sale_id=nueva_venta.id,
                            es_facturado=True,
                            observacion=observacion_traslado if observacion_traslado else f"Traslado automático al facturar ticket",
                            fecha_transferencia=fecha_venta_obj
                        )
                        db.session.add(nuevo_traslado)

                    precio_limite_autorizado = variante.precio_costo if current_user.rol == 'admin' else variante.precio_minimo
                    debe_descontar = variante.descontar_inventario if (hasattr(variante, 'descontar_inventario') and variante.descontar_inventario) else producto.descontar_inventario

                    # Solo si el Toggle Switch del producto/variante está ENCENDIDO (ON) validamos y descontamos stock
                    if debe_descontar:
                        stock_disponible = variante.get_stock_local(str(local_id_venta))
                        if cantidad_vendida > stock_disponible:
                            raise ValueError(f"Stock insuficiente en Local {local_id_venta} para la variante '{variante.nombre_variante}' de '{producto.nombre}'. Solicitado: {cantidad_vendida}, Disponible: {stock_disponible}.")
                        
                        stock_anterior = variante.total_stock
                        if local_id_venta == 1:
                            variante.stock_local_1 -= cantidad_vendida
                        elif local_id_venta == 2:
                            variante.stock_local_2 -= cantidad_vendida
                        elif local_id_venta == 3:
                            variante.stock_local_3 -= cantidad_vendida

                        variante.cantidad_stock = variante.total_stock
                        producto.cantidad_stock = producto.total_stock
                        
                        from models import StockAdjustment
                        ajuste = StockAdjustment(
                            product_id=producto.id,
                            admin_id=current_user.id,
                            tipo_movimiento=f"Venta Local {local_id_venta} (Subcat: {variante.nombre_variante})",
                            stock_anterior=stock_anterior,
                            stock_nuevo=variante.total_stock
                        )
                        db.session.add(ajuste)
                else:
                    # Manejo de Traslado previo si el item fue solicitado desde otra sede
                    if es_traslado and local_origen_id:
                        loc_origen_num = int(local_origen_id)
                        stock_origen = producto.get_stock_local(str(loc_origen_num))
                        if cantidad_vendida > stock_origen:
                            raise ValueError(f"Stock insuficiente en D&L {loc_origen_num} para trasladar '{producto.nombre}'. Disponible: {stock_origen}.")
                        
                        setattr(producto, f'stock_local_{loc_origen_num}', getattr(producto, f'stock_local_{loc_origen_num}') - cantidad_vendida)
                        setattr(producto, f'stock_local_{local_id_venta}', getattr(producto, f'stock_local_{local_id_venta}', 0) + cantidad_vendida)

                        from models import StockTransfer
                        nuevo_traslado = StockTransfer(
                            product_id=producto.id,
                            variant_id=None,
                            local_origen_id=loc_origen_num,
                            local_destino_id=local_id_venta,
                            cantidad=cantidad_vendida,
                            usuario_id=current_user.id,
                            asesor_id=int(asesor_id_traslado) if asesor_id_traslado else asesor_id_val,
                            sale_id=nueva_venta.id,
                            es_facturado=True,
                            observacion=observacion_traslado if observacion_traslado else f"Traslado automático al facturar ticket",
                            fecha_transferencia=fecha_venta_obj
                        )
                        db.session.add(nuevo_traslado)

                    precio_limite_autorizado = producto.precio_costo if current_user.rol == 'admin' else producto.precio_minimo
                    debe_descontar = producto.descontar_inventario

                    # Solo si el Toggle Switch del producto está ENCENDIDO (ON) validamos y descontamos stock
                    if debe_descontar:
                        stock_disponible = producto.get_stock_local(str(local_id_venta))
                        if cantidad_vendida > stock_disponible:
                            raise ValueError(f"Stock insuficiente en Local {local_id_venta} para el producto '{producto.nombre}'. Solicitado: {cantidad_vendida}, Disponible: {stock_disponible}.")
                        
                        stock_anterior = producto.total_stock
                        if local_id_venta == 1:
                            producto.stock_local_1 -= cantidad_vendida
                        elif local_id_venta == 2:
                            producto.stock_local_2 -= cantidad_vendida
                        elif local_id_venta == 3:
                            producto.stock_local_3 -= cantidad_vendida

                        producto.cantidad_stock = producto.total_stock
                        
                        from models import StockAdjustment
                        ajuste = StockAdjustment(
                            product_id=producto.id,
                            admin_id=current_user.id,
                            tipo_movimiento=f"Venta Local {local_id_venta}",
                            stock_anterior=stock_anterior,
                            stock_nuevo=producto.total_stock
                        )
                        db.session.add(ajuste)

                if not es_obsequio and precio_venta_final < precio_limite_autorizado:
                    raise ValueError(f"No autorizado: El precio ({precio_venta_final}) del producto '{producto.nombre}' está por debajo del límite permitido ({precio_limite_autorizado}).")

                detalle = SaleDetail(
                    sale_id=nueva_venta.id,
                    product_id=producto.id,
                    variant_id=variant_id,
                    cantidad_vendida=cantidad_vendida,
                    precio_venta_final=precio_venta_final
                )
                db.session.add(detalle)
                db.session.flush() # Importante para tener el id de la venta si se quisiera, pero ya lo tenemos en nueva_venta.id
                
                # Para añadir el ID de la venta al tipo de movimiento ahora que la venta tiene ID asignado:
                if 'ajuste' in locals() and ajuste:
                    ajuste.tipo_movimiento = f"{ajuste.tipo_movimiento} #{nueva_venta.id}"
                
                monto_total += (precio_venta_final * cantidad_vendida)

        nueva_venta.monto_total = monto_total
        credito_creado_id = None

        if es_credito:
            # Validar/obtener cliente de crédito
            cliente_id_raw = credito_data.get('cliente_id')
            nuevo_cli = credito_data.get('nuevo_cliente') or {}
            cliente_obj = None

            if cliente_id_raw:
                cliente_obj = ClienteCredito.query.get(int(cliente_id_raw))
                if not cliente_obj:
                    raise ValueError("El cliente seleccionado para el crédito no existe.")
            else:
                cli_nombre = (nuevo_cli.get('nombre') or '').strip()
                cli_doc = (nuevo_cli.get('documento') or '').strip()
                cli_tel = (nuevo_cli.get('telefono') or '').strip()
                cli_email = (nuevo_cli.get('email') or '').strip() or None
                cli_dir = (nuevo_cli.get('direccion') or '').strip() or None

                if not cli_nombre or not cli_doc or not cli_tel:
                    raise ValueError("Para ventas a Crédito / Apartado debes ingresar Nombre, Cédula/Documento y WhatsApp del cliente.")

                cliente_obj = ClienteCredito.query.filter_by(documento=cli_doc).first()
                if not cliente_obj:
                    cliente_obj = ClienteCredito(
                        nombre=cli_nombre,
                        documento=cli_doc,
                        telefono=cli_tel,
                        email=cli_email,
                        direccion=cli_dir,
                        local_id=local_id_venta,
                        creado_por_id=current_user.id
                    )
                    db.session.add(cliente_obj)
                    db.session.flush()

            abono_inicial = Decimal(str(credito_data.get('abono_inicial', '0') or '0'))
            if abono_inicial < Decimal('0.00'):
                raise ValueError("El abono inicial no puede ser negativo.")
            if abono_inicial > monto_total:
                raise ValueError(f"El abono inicial (${abono_inicial:,.0f}) no puede superar el total del apartado (${monto_total:,.0f}).")

            metodo_inicial = (credito_data.get('metodo_inicial') or 'efectivo').strip().lower()
            if metodo_inicial == 'credito':
                metodo_inicial = 'efectivo'

            fecha_prox_obj = None
            fecha_prox_str = (credito_data.get('fecha_proximo_pago') or '').strip()
            if fecha_prox_str:
                try:
                    fecha_prox_obj = datetime.strptime(fecha_prox_str, '%Y-%m-%d').date()
                except ValueError:
                    pass

            observaciones_cred = (credito_data.get('observaciones') or '').strip() or None

            estado_cred = 'Pagado' if abono_inicial >= monto_total else 'Pendiente'
            nuevo_credito = CreditoVenta(
                sale_id=nueva_venta.id,
                cliente_id=cliente_obj.id,
                local_id=local_id_venta,
                vendedor_id=current_user.id,
                asesor_id=asesor_id_val,
                monto_total=monto_total,
                estado=estado_cred,
                entregado=False,
                fecha_proximo_pago=fecha_prox_obj,
                observaciones=observaciones_cred,
                fecha_creacion=fecha_venta_obj
            )
            db.session.add(nuevo_credito)
            db.session.flush()
            credito_creado_id = nuevo_credito.id

            if abono_inicial > Decimal('0.00'):
                pago_inicial = SalePayment(
                    sale_id=nueva_venta.id,
                    metodo_pago=metodo_inicial,
                    monto=abono_inicial
                )
                db.session.add(pago_inicial)

                abono_reg = CreditoAbono(
                    credito_id=nuevo_credito.id,
                    usuario_id=current_user.id,
                    asesor_id=asesor_id_val,
                    local_id=local_id_venta,
                    monto=abono_inicial,
                    metodo_pago=metodo_inicial,
                    es_inicial=True,
                    observacion=f"Cuota inicial Apartado Ticket #{nueva_venta.id:05d}",
                    fecha_abono=fecha_venta_obj
                )
                db.session.add(abono_reg)
        else:
            # Registrar los pagos mixtos en la tabla sale_payments
            total_pagos = Decimal('0.00')
            for pago_info in pagos_data:
                metodo = pago_info.get('metodo_pago', 'efectivo')
                monto_pago = pago_info.get('monto')
                
                if monto_pago is None:
                    # Si solo hay un pago sin monto explícito, asignar el total completo
                    monto_pago = monto_total
                else:
                    monto_pago = Decimal(str(monto_pago))
                
                if monto_pago <= 0:
                    raise ValueError(f"El monto del pago por '{metodo}' debe ser mayor a 0.")
                
                pago = SalePayment(
                    sale_id=nueva_venta.id,
                    metodo_pago=metodo,
                    monto=monto_pago
                )
                db.session.add(pago)
                total_pagos += monto_pago

            # Validar que la suma de pagos cubra el total de la venta
            if total_pagos != monto_total:
                raise ValueError(f"La suma de los pagos (${total_pagos}) no coincide con el total de la venta (${monto_total}). Diferencia: ${monto_total - total_pagos}.")


        db.session.commit()
        
        return jsonify({
            'success': True, 
            'message': 'Apartado / Crédito registrado con éxito.' if es_credito else 'Venta registrada e inventario descontado con éxito.',
            'sale_id': nueva_venta.id,
            'credito_id': credito_creado_id,
            'total': str(monto_total)
        }), 201

    except ValueError as val_err:
        db.session.rollback()
        return jsonify({'error': str(val_err)}), 400
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': 'Ocurrió un error interno al procesar la venta.'}), 500

@sales_bp.route('/api/search_products')
@login_required
def api_search_products():
    query = request.args.get('q', '').strip()
    
    if len(query) < 1:
        return jsonify([])

    if current_user.rol == 'admin':
        local_code = str(request.args.get('local_id') or '1')
    else:
        local_code = str(current_user.local_asignado or '1')
    
    words = query.split()
    filters = []
    for word in words:
        filters.append(
            or_(
                Product.sku.ilike(f'%{word}%'),
                Product.nombre.ilike(f'%{word}%')
            )
        )
        
    productos = Product.query.filter_by(tipo_inventario='tienda').filter(
        and_(*filters)
    ).limit(15).all()
    
    results = []
    for p in productos:
        variantes_data = []
        if p.variantes:
            for v in p.variantes:
                variantes_data.append({
                    'id': v.id,
                    'nombre': v.nombre_variante,
                    'stock': v.get_stock_local(local_code),
                    'descontar_inventario': v.descontar_inventario if (hasattr(v, 'descontar_inventario') and v.descontar_inventario) else p.descontar_inventario,
                    'precio_costo': float(v.precio_costo) if v.precio_costo else None,
                    'precio_minimo': float(v.precio_minimo) if v.precio_minimo else None,
                    'precio_sugerido': float(v.precio_sugerido) if v.precio_sugerido else None
                })
        
        results.append({
            'id': p.id,
            'nombre': p.nombre,
            'sku': p.sku,
            'tipo_inventario': p.tipo_inventario,
            'cantidad_stock': p.get_stock_local(local_code),
            'descontar_inventario': p.descontar_inventario,
            'precio_minimo': float(p.precio_minimo),
            'precio_sugerido': float(p.precio_sugerido),
            'precio_costo': float(p.precio_costo),
            'variantes': variantes_data
        })
    
    return jsonify(results)

# Endpoint API asíncrono para el escáner del Punto de Venta
@sales_bp.route('/api/producto/<path:sku>', methods=['GET'])
@login_required
def api_buscar_producto(sku):
    producto = Product.query.filter(Product.sku == sku, Product.tipo_inventario == 'tienda').first()
    auto_select_variant = None
    
    if not producto:
        return jsonify({'error': 'Código SKU no encontrado en el sistema'}), 404
        
    return jsonify({
        'id': producto.id,
        'nombre': producto.nombre,
        'sku': producto.sku,
        'tipo_inventario': producto.tipo_inventario,
        'cantidad_stock': producto.total_stock,
        'precio_minimo': float(producto.precio_minimo),
        'precio_limite': float(producto.precio_costo) if current_user.rol == 'admin' else float(producto.precio_minimo),
        'precio_sugerido': float(producto.precio_sugerido),
        'variantes': [{"id": v.id, "nombre": v.nombre_variante, "stock": v.cantidad_stock, "precio_minimo": float(v.precio_minimo or producto.precio_minimo), "precio_limite": float(v.precio_costo or producto.precio_costo) if current_user.rol == 'admin' else float(v.precio_minimo or producto.precio_minimo), "precio_sugerido": float(v.precio_sugerido or producto.precio_sugerido)} for v in producto.variantes],
        'auto_select_variant': auto_select_variant
    })

# Ruta para la Impresión del formato Térmico (Ticket)
@sales_bp.route('/recibo/<int:sale_id>', methods=['GET'])
@login_required # Proteger confidencialidad del cajero
def imprimir_ticket(sale_id):
    # Regla: Retorna 404 si alguien ingresa un ID falso
    venta = Sale.query.get_or_404(sale_id)
    return render_template('sales/ticket.html', venta=venta)

# Endpoint Historial de Ventas (Administradores)
@sales_bp.route('/historial', methods=['GET'])
@login_required
@admin_required
def historial():
    # Calcular el valor exacto de 'HOY' en Bogotá
    hoy_bogota = obtener_hora_bogota().strftime('%Y-%m-%d')
    
    # Si existen los args, los usa, de lo contrario colapsa a HOY por defecto
    fecha_inicio = request.args.get('fecha_inicio', hoy_bogota)
    fecha_fin = request.args.get('fecha_fin', hoy_bogota)
    active_local = request.args.get('local', 'central').lower()
    if active_local not in ['central', '1', '2', '3']:
        active_local = 'central'
    
    # Optimización: eager loading (evita N+1 con joinedload y selectinload)
    query = Sale.query.options(
        joinedload(Sale.vendedor),
        joinedload(Sale.credito).joinedload(CreditoVenta.cliente),
        selectinload(Sale.detalles).selectinload(SaleDetail.producto),
        selectinload(Sale.detalles).selectinload(SaleDetail.variante),
        selectinload(Sale.detalles).selectinload(SaleDetail.punto),
        selectinload(Sale.pagos),
        selectinload(Sale.punto_transacciones).joinedload(PuntoTransaction.punto)
    )
    if active_local != 'central':
        local_num = int(active_local)
        query = query.filter(Sale.local_id == local_num)
    
    # Motor de búsqueda por Rango Restricto
    if fecha_inicio:
        inicio_dt = datetime.strptime(fecha_inicio, '%Y-%m-%d')
        query = query.filter(Sale.fecha_venta >= inicio_dt)
        
    if fecha_fin:
        fin_dt = datetime.strptime(fecha_fin, '%Y-%m-%d')
        # Sumar 1 día matemáticamente para incluir los registros hasta las 23:59:59 del último día
        query = query.filter(Sale.fecha_venta < fin_dt + timedelta(days=1))
        
    ventas = query.order_by(Sale.fecha_venta.desc()).all()
    
    # Auditar y cruzar sumatorios de métricas de pago
    # Sistema híbrido: usa SalePayment si existe, caso contrario cae al metodo_pago legacy
    total_efectivo = Decimal('0')
    total_nequi = Decimal('0')
    total_bancolombia = Decimal('0')
    total_daviplata = Decimal('0')
    total_bold = Decimal('0')
    total_addi = Decimal('0')
    total_qr_llave = Decimal('0')
    total_transferencia_legacy = Decimal('0')
    total_mixto = 0  # Contador de ventas con pago mixto

    for v in ventas:
        if v.pagos:  # Pagos nuevos con tabla sale_payments
            for pago in v.pagos:
                met = (pago.metodo_pago or '').lower().strip()
                if met == 'efectivo':
                    total_efectivo += pago.monto
                elif met == 'nequi':
                    total_nequi += pago.monto
                elif met == 'bancolombia':
                    total_bancolombia += pago.monto
                elif met == 'daviplata':
                    total_daviplata += pago.monto
                elif met == 'bold':
                    total_bold += pago.monto
                elif met == 'addi':
                    total_addi += pago.monto
                elif met in ['qr_llave', 'qr', 'llave']:
                    total_qr_llave += pago.monto
                elif met == 'transferencia':
                    total_transferencia_legacy += pago.monto
            if len(v.pagos) > 1:
                total_mixto += 1
        else:  # Retrocompatibilidad con ventas antiguas sin SalePayment
            met = (v.metodo_pago or '').lower().strip()
            if met == 'efectivo':
                total_efectivo += v.monto_total
            elif met == 'nequi':
                total_nequi += v.monto_total
            elif met == 'bancolombia':
                total_bancolombia += v.monto_total
            elif met == 'daviplata':
                total_daviplata += v.monto_total
            elif met == 'bold':
                total_bold += v.monto_total
            elif met == 'addi':
                total_addi += v.monto_total
            elif met in ['qr_llave', 'qr', 'llave']:
                total_qr_llave += v.monto_total
            elif met == 'transferencia':
                total_transferencia_legacy += v.monto_total

    # Abonos posteriores de Crédito / Apartado recibidos en el rango de fechas
    query_abonos_cred = CreditoAbono.query.join(CreditoVenta).options(
        joinedload(CreditoAbono.credito).joinedload(CreditoVenta.cliente),
        joinedload(CreditoAbono.asesor),
        joinedload(CreditoAbono.usuario)
    ).filter(
        CreditoAbono.es_inicial == False,
        CreditoVenta.estado != 'Anulado'
    )
    if active_local != 'central':
        query_abonos_cred = query_abonos_cred.filter(CreditoAbono.local_id == int(active_local))
    if fecha_inicio:
        query_abonos_cred = query_abonos_cred.filter(CreditoAbono.fecha_abono >= inicio_dt)
    if fecha_fin:
        query_abonos_cred = query_abonos_cred.filter(CreditoAbono.fecha_abono < fin_dt + timedelta(days=1))
    abonos_credito = query_abonos_cred.order_by(CreditoAbono.fecha_abono.desc()).all()

    for ab in abonos_credito:
        met = (ab.metodo_pago or 'efectivo').lower().strip()
        monto_ab = Decimal(str(ab.monto or 0))
        if met == 'efectivo':
            total_efectivo += monto_ab
        elif met == 'nequi':
            total_nequi += monto_ab
        elif met == 'bancolombia':
            total_bancolombia += monto_ab
        elif met == 'daviplata':
            total_daviplata += monto_ab
        elif met == 'bold':
            total_bold += monto_ab
        elif met == 'addi':
            total_addi += monto_ab
        elif met in ['qr_llave', 'qr', 'llave']:
            total_qr_llave += monto_ab
        elif met == 'transferencia':
            total_transferencia_legacy += monto_ab

    # Envío al Engine de HTML
    asesores = Asesor.query.filter_by(estado='Activo').order_by(Asesor.nombre.asc()).all()
    puntos = Punto.query.order_by(Punto.nombre.asc()).all()
    return render_template('sales/historial.html', 
                           ventas=ventas, 
                           abonos_credito=abonos_credito,
                           asesores=asesores,
                           puntos=puntos,
                           total_efectivo=total_efectivo,
                           total_nequi=total_nequi,
                           total_bancolombia=total_bancolombia,
                           total_daviplata=total_daviplata,
                           total_bold=total_bold,
                           total_addi=total_addi,
                           total_qr_llave=total_qr_llave,
                           total_transferencia_legacy=total_transferencia_legacy,
                           total_mixto=total_mixto,
                           fecha_inicio=fecha_inicio,
                           fecha_fin=fecha_fin,
                           active_local=active_local)


@sales_bp.route('/ventas_hoy', methods=['GET'])
@login_required
def ventas_hoy():
    # Obtener la fecha de hoy en Bogotá
    hoy_bogota = obtener_hora_bogota().date()
    hoy_str = hoy_bogota.strftime('%Y-%m-%d')
    
    fecha_inicio = request.args.get('fecha_inicio', hoy_str)
    fecha_fin = request.args.get('fecha_fin', hoy_str)
    
    try:
        inicio_dt = datetime.strptime(fecha_inicio, '%Y-%m-%d')
    except (ValueError, TypeError):
        fecha_inicio = hoy_str
        inicio_dt = datetime.strptime(fecha_inicio, '%Y-%m-%d')
        
    try:
        fin_dt = datetime.strptime(fecha_fin, '%Y-%m-%d')
    except (ValueError, TypeError):
        fecha_fin = hoy_str
        fin_dt = datetime.strptime(fecha_fin, '%Y-%m-%d')
        
    fin_dt_end = fin_dt + timedelta(days=1)
    
    is_admin = (current_user.rol == 'admin')
    if is_admin:
        active_local = request.args.get('local', 'central').lower()
        if active_local not in ['central', '1', '2', '3']:
            active_local = 'central'
    else:
        active_local = str(getattr(current_user, 'local_asignado', 1) or '1')
    
    query = Sale.query.options(
        joinedload(Sale.vendedor),
        joinedload(Sale.asesor),
        selectinload(Sale.detalles).selectinload(SaleDetail.producto),
        selectinload(Sale.detalles).selectinload(SaleDetail.variante),
        selectinload(Sale.pagos)
    ).filter(
        Sale.fecha_venta >= inicio_dt,
        Sale.fecha_venta < fin_dt_end
    )
    
    if not is_admin or active_local != 'central':
        query = query.filter(Sale.local_id == int(active_local))
        
    ventas = query.order_by(Sale.fecha_venta.desc()).all()
    
    # Acumuladores de las ventas
    total_efectivo = Decimal('0')
    total_transferencias = Decimal('0')
    total_mixto = 0
    
    for v in ventas:
        if v.pagos:
            for pago in v.pagos:
                if pago.metodo_pago == 'efectivo':
                    total_efectivo += pago.monto
                else: 
                    total_transferencias += pago.monto
            if len(v.pagos) > 1:
                total_mixto += 1
        else:
            if v.metodo_pago == 'efectivo':
                total_efectivo += v.monto_total
            else:
                total_transferencias += v.monto_total
                
    return render_template('sales/ventas_hoy.html',
                           ventas=ventas,
                           total_efectivo=total_efectivo,
                           total_transferencias=total_transferencias,
                           total_mixto=total_mixto,
                           fecha_inicio=fecha_inicio,
                           fecha_fin=fecha_fin,
                           active_local=active_local,
                           is_admin=is_admin,
                           hoy=hoy_str)


# Endpoint para Anular/Eliminar Venta Histórica
@sales_bp.route('/eliminar/<int:sale_id>', methods=['POST'])
@login_required
@admin_required
def eliminar_venta(sale_id):
    venta = Sale.query.get_or_404(sale_id)
    
    try:
        # Revertir Stock en Sede correspondiente
        from models import StockAdjustment, StockTransfer, PuntoTransaction
        loc_id = venta.local_id or 1
        for detalle in venta.detalles:
            if detalle.variant_id:
                variante = ProductVariant.query.with_for_update().get(detalle.variant_id)
                producto = Product.query.with_for_update().get(detalle.product_id)
                if variante:
                    stock_anterior = variante.total_stock
                    if loc_id == 1:
                        variante.stock_local_1 = (variante.stock_local_1 or 0) + detalle.cantidad_vendida
                    elif loc_id == 2:
                        variante.stock_local_2 = (variante.stock_local_2 or 0) + detalle.cantidad_vendida
                    elif loc_id == 3:
                        variante.stock_local_3 = (variante.stock_local_3 or 0) + detalle.cantidad_vendida
                    variante.cantidad_stock = variante.total_stock
                    if producto:
                        producto.cantidad_stock = producto.total_stock
                    
                    ajuste = StockAdjustment(
                        product_id=detalle.product_id,
                        admin_id=current_user.id,
                        tipo_movimiento=f"Anulación Venta #{venta.id} (Subcat: {variante.nombre_variante}) en D&L {loc_id}",
                        stock_anterior=stock_anterior,
                        stock_nuevo=variante.total_stock
                    )
                    db.session.add(ajuste)
            elif detalle.product_id:
                producto = Product.query.with_for_update().get(detalle.product_id)
                if producto:
                    stock_anterior = producto.total_stock
                    if loc_id == 1:
                        producto.stock_local_1 = (producto.stock_local_1 or 0) + detalle.cantidad_vendida
                    elif loc_id == 2:
                        producto.stock_local_2 = (producto.stock_local_2 or 0) + detalle.cantidad_vendida
                    elif loc_id == 3:
                        producto.stock_local_3 = (producto.stock_local_3 or 0) + detalle.cantidad_vendida
                    producto.cantidad_stock = producto.total_stock
                    
                    ajuste = StockAdjustment(
                        product_id=producto.id,
                        admin_id=current_user.id,
                        tipo_movimiento=f"Anulación Venta #{venta.id} en D&L {loc_id}",
                        stock_anterior=stock_anterior,
                        stock_nuevo=producto.total_stock
                    )
                    db.session.add(ajuste)
                    
        # Eliminar Transacciones de Punto (Deudas y Abonos) generadas por esta venta
        transacciones_punto = PuntoTransaction.query.filter_by(sale_id=venta.id).all()
        for transaccion in transacciones_punto:
            if transaccion.tipo_movimiento == 'abono':
                punto = Punto.query.get(transaccion.punto_id)
                punto_nombre = (punto.nombre if punto else '').strip()
                gasto = Expense.query.filter(
                    (Expense.categoria.ilike('%abono%')) | 
                    (Expense.categoria.ilike('%punto%')) | 
                    (Expense.descripcion.ilike(f"%{punto_nombre}%")),
                    Expense.monto == transaccion.monto
                ).filter(
                    (Expense.local_id == transaccion.local_id) | (Expense.local_id.is_(None))
                ).order_by(Expense.id.desc()).first()
                if gasto:
                    db.session.delete(gasto)
            db.session.delete(transaccion)

        # Eliminar Traslados automáticos generados por esta venta para prevenir error de llave foránea
        traslados = StockTransfer.query.filter_by(sale_id=venta.id).all()
        for traslado in traslados:
            db.session.delete(traslado)

        # Eliminar registro de Crédito / Apartado si existe
        if venta.credito:
            db.session.delete(venta.credito)
            
        # Eliminar Venta y Detalles (Cascada)
        db.session.delete(venta)
        db.session.commit()
        flash('Venta anulada y stock devuelto exitosamente a su sede.', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Ocurrió un error al anular la venta: {str(e)}', 'danger')
        
    return redirect(request.referrer or url_for('sales_bp.historial'))

# Endpoint para editar el método de pago de una venta (Solo Admin)
@sales_bp.route('/editar_pago/<int:sale_id>', methods=['POST'])
@login_required
@admin_required
def editar_pago(sale_id):
    venta = Sale.query.get_or_404(sale_id)
    
    metodos = request.form.getlist('metodo_pago[]')
    montos = request.form.getlist('monto_pago[]')
    
    if not metodos or not montos or len(metodos) != len(montos):
        flash('Datos de pago inválidos.', 'danger')
        return redirect(url_for('sales_bp.historial'))
        
    total_pagos = Decimal('0')
    pagos_validos = []
    
    for metodo, monto_str in zip(metodos, montos):
        try:
            monto_val = Decimal(monto_str.replace(',', '').strip())
            if monto_val > 0:
                total_pagos += monto_val
                pagos_validos.append({'metodo': metodo, 'monto': monto_val})
        except:
            continue
            
    if total_pagos != venta.monto_total:
        flash(f'El total de pagos (${total_pagos:,.0f}) no coincide con el total de la venta (${venta.monto_total:,.0f}).', 'danger')
        return redirect(url_for('sales_bp.historial'))
        
    try:
        from models import SalePayment
        # Eliminar pagos anteriores
        for pago_ant in venta.pagos:
            db.session.delete(pago_ant)
            
        # Crear nuevos pagos
        for pago_info in pagos_validos:
            nuevo_pago = SalePayment(
                sale_id=venta.id,
                metodo_pago=pago_info['metodo'],
                monto=pago_info['monto']
            )
            db.session.add(nuevo_pago)
            
        # Actualizar metodo_pago principal en la venta
        if len(pagos_validos) > 1:
            venta.metodo_pago = 'mixto'
        elif len(pagos_validos) == 1:
            venta.metodo_pago = pagos_validos[0]['metodo']
            
        # Actualizar asesor si fue enviado
        asesor_id_edit = request.form.get('asesor_id')
        if asesor_id_edit:
            try:
                venta.asesor_id = int(asesor_id_edit)
            except (ValueError, TypeError):
                pass
            
        db.session.commit()
        flash('Método de pago y asesor actualizados exitosamente.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Ocurrió un error al actualizar los pagos.', 'danger')
        
    return redirect(url_for('sales_bp.historial'))


@sales_bp.route('/cambiar_punto/<int:sale_id>', methods=['POST'])
@login_required
@admin_required
def cambiar_punto(sale_id):
    venta = Sale.query.get_or_404(sale_id)
    nuevo_punto_id_str = request.form.get('nuevo_punto_id', '').strip()

    if not nuevo_punto_id_str or not nuevo_punto_id_str.isdigit():
        flash('Debes seleccionar un Punto válido.', 'danger')
        return redirect(url_for('sales_bp.historial'))

    nuevo_punto = Punto.query.get(int(nuevo_punto_id_str))
    if not nuevo_punto:
        flash('El Punto seleccionado no existe.', 'danger')
        return redirect(url_for('sales_bp.historial'))

    try:
        # Actualizar detalles de venta asociados a un Punto (o producto manual)
        for det in venta.detalles:
            if det.punto_id is not None or det.nombre_manual:
                det.punto_id = nuevo_punto.id

        # Actualizar transacciones de cargo de esta venta hacia el nuevo Punto
        cargos_actualizados = 0
        for pt in venta.punto_transacciones:
            if pt.tipo_movimiento == 'cargo':
                pt.punto_id = nuevo_punto.id
                cargos_actualizados += 1

        # Si no había cargo creado pero sí detalles con costo manual > 0, crear el cargo
        if cargos_actualizados == 0:
            for det in venta.detalles:
                if det.punto_id == nuevo_punto.id and det.precio_costo_manual and det.precio_costo_manual > 0:
                    nuevo_cargo = PuntoTransaction(
                        punto_id=nuevo_punto.id,
                        sale_id=venta.id,
                        usuario_id=venta.user_id,
                        asesor_id=venta.asesor_id,
                        tipo_movimiento='cargo',
                        monto=(det.precio_costo_manual * det.cantidad_vendida),
                        local_id=venta.local_id or 1,
                        fecha=venta.fecha_venta,
                        descripcion=f"Venta POS D&L {venta.local_id or 1}: {det.nombre_manual or 'Producto Externo'} ({det.cantidad_vendida} uds)"
                    )
                    db.session.add(nuevo_cargo)

        db.session.commit()
        flash(f'Ticket #{venta.id:05d} reasignado al Punto "{nuevo_punto.nombre}" exitosamente.', 'success')
    except Exception:
        db.session.rollback()
        flash('Ocurrió un error al intentar cambiar el Punto de la venta.', 'danger')

    fecha_inicio = request.form.get('fecha_inicio')
    fecha_fin = request.form.get('fecha_fin')
    local_param = request.form.get('local')
    return redirect(url_for(
        'sales_bp.historial',
        fecha_inicio=fecha_inicio if fecha_inicio else None,
        fecha_fin=fecha_fin if fecha_fin else None,
        local=local_param if local_param else None
    ))


# Endpoint Catálogo Estricto de solo vista para Operarios (Vista Global Multisede)
@sales_bp.route('/catalogo', methods=['GET'])
@login_required 
def catalogo():
    query_str = request.args.get('q', '').strip()
    
    if query_str:
        search_term = f"%{query_str}%"
        productos = Product.query.filter(Product.tipo_inventario == 'tienda').filter(
            or_(
                Product.sku.ilike(search_term), 
                Product.nombre.ilike(search_term)
            )
        ).order_by(Product.nombre.asc()).all()
    else:
        productos = Product.query.filter(Product.tipo_inventario == 'tienda').order_by(Product.nombre.asc()).all()
        
    return render_template('sales/catalogo.html', productos=productos, q=query_str)

@sales_bp.route('/caja_visual', methods=['GET'])
@login_required
def caja_visual():
    from models import Asesor, obtener_hora_bogota
    hoy_bogota = obtener_hora_bogota()
    
    is_admin = (current_user.rol == 'admin')
    if is_admin:
        local_param = request.args.get('local')
        if local_param in ['1', '2', '3']:
            active_local = str(local_param)
            session['pos_active_local'] = str(local_param)
        else:
            saved_local = session.get('pos_active_local')
            if saved_local and str(saved_local) in ['1', '2', '3']:
                active_local = str(saved_local)
            else:
                active_local = None
    else:
        active_local = str(getattr(current_user, 'local_asignado', 1) or '1')

    asesores = Asesor.query.filter_by(estado='Activo').order_by(Asesor.nombre.asc()).all()

    productos = Product.query.filter(Product.tipo_inventario == 'tienda').order_by(Product.nombre.asc()).all()
    puntos = Punto.query.order_by(Punto.nombre.asc()).all()

    puede_cambiar_fecha = current_user.puede_cambiar_fecha_venta()

    return render_template(
        'sales/caja_visual.html', 
        productos=productos, 
        hoy=hoy_bogota.strftime('%Y-%m-%d'),
        active_local=active_local,
        is_admin=is_admin,
        puede_cambiar_fecha=puede_cambiar_fecha,
        asesores=asesores,
        puntos=puntos
    )

