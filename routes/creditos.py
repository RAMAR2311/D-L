from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user
from models import (
    db, ClienteCredito, CreditoVenta, CreditoAbono, Sale, SaleDetail,
    Product, ProductVariant, StockAdjustment, Asesor, obtener_hora_bogota
)
from decimal import Decimal
from datetime import datetime
from urllib.parse import quote
from sqlalchemy import or_
from sqlalchemy.orm import joinedload, selectinload

creditos_bp = Blueprint('creditos_bp', __name__)


def _limpiar_telefono_whatsapp(telefono):
    """Normaliza un número de teléfono colombiano para wa.me (57...)."""
    digits = ''.join(ch for ch in (telefono or '') if ch.isdigit())
    if not digits:
        return ''
    if len(digits) == 10 and not digits.startswith('57'):
        return f'57{digits}'
    return digits


@creditos_bp.route('/creditos/', methods=['GET'])
@login_required
def index():
    q = request.args.get('q', '').strip()
    estado_filtro = request.args.get('estado', 'activos').strip()
    local_filtro = request.args.get('local', 'central').strip().lower()

    if current_user.rol != 'admin':
        local_filtro = str(getattr(current_user, 'local_asignado', 1) or 1)

    query = CreditoVenta.query.options(
        joinedload(CreditoVenta.cliente),
        joinedload(CreditoVenta.asesor),
        selectinload(CreditoVenta.abonos),
        selectinload(CreditoVenta.venta).selectinload(Sale.detalles).selectinload(SaleDetail.producto),
        selectinload(CreditoVenta.venta).selectinload(Sale.detalles).selectinload(SaleDetail.variante)
    )

    if local_filtro != 'central' and local_filtro.isdigit():
        query = query.filter(CreditoVenta.local_id == int(local_filtro))

    if q:
        like_q = f"%{q}%"
        query = query.join(ClienteCredito).filter(
            or_(
                ClienteCredito.nombre.ilike(like_q),
                ClienteCredito.documento.ilike(like_q),
                ClienteCredito.telefono.ilike(like_q)
            )
        )

    creditos_todos = query.order_by(CreditoVenta.fecha_creacion.desc()).all()

    hoy = obtener_hora_bogota().date()
    total_cartera = Decimal('0.00')
    conteo_pendientes = 0
    conteo_listos_entrega = 0
    conteo_proximos_vencer = 0

    creditos_filtrados = []
    for c in creditos_todos:
        if c.estado != 'Anulado':
            total_cartera += c.saldo_pendiente
            if c.saldo_pendiente > Decimal('0.00'):
                conteo_pendientes += 1
                if c.fecha_proximo_pago and c.fecha_proximo_pago <= hoy:
                    conteo_proximos_vencer += 1
            elif not c.entregado:
                conteo_listos_entrega += 1

        if estado_filtro == 'activos':
            if c.estado in ('Pendiente', 'Pagado') and not c.entregado:
                creditos_filtrados.append(c)
        elif estado_filtro == 'pendientes':
            if c.estado == 'Pendiente' and c.saldo_pendiente > Decimal('0.00'):
                creditos_filtrados.append(c)
        elif estado_filtro == 'listos':
            if c.saldo_pendiente <= Decimal('0.00') and not c.entregado and c.estado != 'Anulado':
                creditos_filtrados.append(c)
        elif estado_filtro == 'entregados':
            if c.entregado or c.estado == 'Entregado':
                creditos_filtrados.append(c)
        elif estado_filtro == 'anulados':
            if c.estado == 'Anulado':
                creditos_filtrados.append(c)
        else:
            creditos_filtrados.append(c)

    return render_template(
        'creditos/list.html',
        creditos=creditos_filtrados,
        total_cartera=total_cartera,
        conteo_pendientes=conteo_pendientes,
        conteo_listos_entrega=conteo_listos_entrega,
        conteo_proximos_vencer=conteo_proximos_vencer,
        q=q,
        estado_filtro=estado_filtro,
        active_local=local_filtro,
        hoy=hoy
    )


@creditos_bp.route('/creditos/<int:id>', methods=['GET'])
@login_required
def detalle(id):
    credito = CreditoVenta.query.options(
        joinedload(CreditoVenta.cliente),
        joinedload(CreditoVenta.asesor),
        joinedload(CreditoVenta.vendedor),
        selectinload(CreditoVenta.abonos).joinedload(CreditoAbono.usuario),
        selectinload(CreditoVenta.abonos).joinedload(CreditoAbono.asesor),
        selectinload(CreditoVenta.venta).selectinload(Sale.detalles).selectinload(SaleDetail.producto),
        selectinload(CreditoVenta.venta).selectinload(Sale.detalles).selectinload(SaleDetail.variante)
    ).get_or_404(id)

    asesores = Asesor.query.filter_by(estado='Activo').order_by(Asesor.nombre.asc()).all()
    link_publico = url_for('creditos_bp.estado_cuenta_publico', token=credito.token_publico, _external=True)

    # Construir mensaje de WhatsApp prearmado
    productos_txt = []
    if credito.venta and credito.venta.detalles:
        for d in credito.venta.detalles:
            nom = d.nombre_manual or (d.producto.nombre if d.producto else 'Producto')
            if d.variante:
                nom += f" ({d.variante.nombre_variante})"
            productos_txt.append(f"{d.cantidad_vendida}x {nom}")
    resumen_prods = ', '.join(productos_txt) if productos_txt else f"Ticket #{credito.sale_id:05d}"

    fecha_prox_txt = credito.fecha_proximo_pago.strftime('%d/%m/%Y') if credito.fecha_proximo_pago else 'Por definir'
    mensaje_wa = (
        f"Hola {credito.cliente.nombre} 👋, te recordamos el estado de tu apartado en D&L:\n"
        f"📦 Producto(s): {resumen_prods}\n"
        f"💰 Total: ${int(credito.monto_total):,}\n"
        f"✅ Abonado: ${int(credito.total_abonado):,}\n"
        f"⏳ Saldo pendiente: ${int(credito.saldo_pendiente):,}\n"
        f"📅 Próximo pago: {fecha_prox_txt}\n\n"
        f"Puedes revisar tu estado de cuenta actualizado aquí (sin iniciar sesión):\n{link_publico}"
    )
    wa_phone = _limpiar_telefono_whatsapp(credito.cliente.telefono)
    whatsapp_url = f"https://wa.me/{wa_phone}?text={quote(mensaje_wa)}" if wa_phone else None

    hoy = obtener_hora_bogota().date()
    return render_template(
        'creditos/detail.html',
        credito=credito,
        asesores=asesores,
        link_publico=link_publico,
        whatsapp_url=whatsapp_url,
        hoy=hoy
    )


@creditos_bp.route('/creditos/<int:id>/abonar', methods=['POST'])
@login_required
def abonar(id):
    credito = CreditoVenta.query.get_or_404(id)
    if credito.estado == 'Anulado':
        flash('No se pueden registrar abonos a un apartado anulado.', 'danger')
        return redirect(url_for('creditos_bp.detalle', id=credito.id))

    monto_str = request.form.get('monto', '').replace(',', '').strip()
    metodo_pago = request.form.get('metodo_pago', 'efectivo').strip().lower()
    observacion = request.form.get('observacion', '').strip()
    local_id_str = request.form.get('local_id')
    asesor_id_str = request.form.get('asesor_id')
    nueva_fecha_prox_str = request.form.get('fecha_proximo_pago', '').strip()

    try:
        monto = Decimal(monto_str)
    except Exception:
        flash('El monto del abono no es válido.', 'danger')
        return redirect(url_for('creditos_bp.detalle', id=credito.id))

    if monto <= Decimal('0.00'):
        flash('El monto del abono debe ser mayor a $0.', 'danger')
        return redirect(url_for('creditos_bp.detalle', id=credito.id))

    saldo_actual = credito.saldo_pendiente
    if monto > saldo_actual:
        flash(f'El abono (${monto:,.0f}) no puede superar el saldo pendiente (${saldo_actual:,.0f}).', 'warning')
        return redirect(url_for('creditos_bp.detalle', id=credito.id))

    if current_user.rol != 'admin':
        local_id = current_user.local_asignado or credito.local_id or 1
    else:
        local_id = int(local_id_str) if (local_id_str and local_id_str.isdigit()) else (credito.local_id or 1)

    asesor_id = int(asesor_id_str) if (asesor_id_str and asesor_id_str.isdigit()) else credito.asesor_id

    try:
        nuevo_abono = CreditoAbono(
            credito_id=credito.id,
            usuario_id=current_user.id,
            asesor_id=asesor_id,
            local_id=local_id,
            monto=monto,
            metodo_pago=metodo_pago,
            es_inicial=False,
            observacion=observacion or f"Abono Apartado Ticket #{credito.sale_id:05d}",
            fecha_abono=obtener_hora_bogota()
        )
        db.session.add(nuevo_abono)
        db.session.flush()

        # Actualizar fecha de próximo pago si se indicó
        if nueva_fecha_prox_str:
            try:
                credito.fecha_proximo_pago = datetime.strptime(nueva_fecha_prox_str, '%Y-%m-%d').date()
            except ValueError:
                pass

        # Refrescar estado si completó el pago
        if credito.saldo_pendiente <= Decimal('0.00') and not credito.entregado:
            credito.estado = 'Pagado'
            credito.fecha_proximo_pago = None

        db.session.commit()
        flash(f'Abono de ${monto:,.0f} ({metodo_pago.upper()}) registrado exitosamente.', 'success')
    except Exception:
        db.session.rollback()
        flash('Error al registrar el abono.', 'danger')

    return redirect(url_for('creditos_bp.detalle', id=credito.id))


@creditos_bp.route('/creditos/<int:id>/proximo-pago', methods=['POST'])
@login_required
def actualizar_proximo_pago(id):
    credito = CreditoVenta.query.get_or_404(id)
    fecha_str = request.form.get('fecha_proximo_pago', '').strip()
    observaciones = request.form.get('observaciones', '').strip()

    try:
        if fecha_str:
            credito.fecha_proximo_pago = datetime.strptime(fecha_str, '%Y-%m-%d').date()
        else:
            credito.fecha_proximo_pago = None
        credito.observaciones = observaciones if observaciones else None
        db.session.commit()
        flash('Fecha de próximo pago actualizada.', 'success')
    except Exception:
        db.session.rollback()
        flash('Error al actualizar la fecha de próximo pago.', 'danger')

    return redirect(url_for('creditos_bp.detalle', id=credito.id))


@creditos_bp.route('/creditos/<int:id>/entregar', methods=['POST'])
@login_required
def marcar_entregado(id):
    credito = CreditoVenta.query.get_or_404(id)
    if credito.estado == 'Anulado':
        flash('No se puede entregar un apartado anulado.', 'danger')
        return redirect(url_for('creditos_bp.detalle', id=credito.id))

    if credito.saldo_pendiente > Decimal('0.00'):
        flash(f'No se puede entregar el producto: aún tiene un saldo pendiente de ${credito.saldo_pendiente:,.0f}.', 'warning')
        return redirect(url_for('creditos_bp.detalle', id=credito.id))

    try:
        credito.entregado = True
        credito.fecha_entrega = obtener_hora_bogota()
        credito.estado = 'Entregado'
        db.session.commit()
        flash('Apartado marcado como ENTREGADO al cliente.', 'success')
    except Exception:
        db.session.rollback()
        flash('Error al marcar como entregado.', 'danger')

    return redirect(url_for('creditos_bp.detalle', id=credito.id))


@creditos_bp.route('/creditos/<int:id>/anular', methods=['POST'])
@login_required
def anular(id):
    credito = CreditoVenta.query.get_or_404(id)
    if credito.estado == 'Anulado':
        flash('Este apartado ya fue anulado.', 'info')
        return redirect(url_for('creditos_bp.detalle', id=credito.id))

    try:
        venta = credito.venta
        local_id_venta = credito.local_id or (venta.local_id if venta else 1) or 1

        # Retornar stock al inventario si la venta aún existe y el producto descuenta inventario
        if venta and venta.detalles:
            for detalle in venta.detalles:
                if detalle.variant_id and detalle.variante:
                    variante = ProductVariant.query.with_for_update().get(detalle.variant_id)
                    producto = Product.query.with_for_update().get(detalle.product_id) if detalle.product_id else None
                    debe_descontar = (variante.descontar_inventario if hasattr(variante, 'descontar_inventario') and variante.descontar_inventario else (producto.descontar_inventario if producto else True))
                    if debe_descontar:
                        stock_anterior = variante.total_stock
                        col_local = f'stock_local_{local_id_venta}'
                        if hasattr(variante, col_local):
                            setattr(variante, col_local, (getattr(variante, col_local) or 0) + detalle.cantidad_vendida)
                        variante.cantidad_stock = variante.total_stock
                        if producto:
                            producto.cantidad_stock = producto.total_stock
                            db.session.add(StockAdjustment(
                                product_id=producto.id,
                                admin_id=current_user.id,
                                tipo_movimiento=f"Anulación Apartado #{credito.id} (Subcat: {variante.nombre_variante})",
                                stock_anterior=stock_anterior,
                                stock_nuevo=variante.total_stock
                            ))
                elif detalle.product_id and detalle.producto:
                    producto = Product.query.with_for_update().get(detalle.product_id)
                    if producto and producto.descontar_inventario:
                        stock_anterior = producto.total_stock
                        col_local = f'stock_local_{local_id_venta}'
                        if hasattr(producto, col_local):
                            setattr(producto, col_local, (getattr(producto, col_local) or 0) + detalle.cantidad_vendida)
                        producto.cantidad_stock = producto.total_stock
                        db.session.add(StockAdjustment(
                            product_id=producto.id,
                            admin_id=current_user.id,
                            tipo_movimiento=f"Anulación Apartado #{credito.id}",
                            stock_anterior=stock_anterior,
                            stock_nuevo=producto.total_stock
                        ))

        credito.estado = 'Anulado'
        credito.entregado = False
        credito.fecha_proximo_pago = None
        db.session.commit()
        flash('Apartado anulado y stock devuelto al inventario.', 'success')
    except Exception:
        db.session.rollback()
        flash('Ocurrió un error al intentar anular el apartado.', 'danger')

    return redirect(url_for('creditos_bp.detalle', id=credito.id))


@creditos_bp.route('/creditos/api/clientes', methods=['GET'])
@login_required
def api_buscar_clientes():
    q = request.args.get('q', '').strip()
    if len(q) < 1:
        return jsonify([])
    like_q = f"%{q}%"
    clientes = ClienteCredito.query.filter(
        or_(
            ClienteCredito.nombre.ilike(like_q),
            ClienteCredito.documento.ilike(like_q),
            ClienteCredito.telefono.ilike(like_q)
        )
    ).order_by(ClienteCredito.nombre.asc()).limit(10).all()

    return jsonify([
        {
            'id': c.id,
            'nombre': c.nombre,
            'documento': c.documento,
            'telefono': c.telefono
        }
        for c in clientes
    ])


@creditos_bp.route('/estado-cuenta/<token>', methods=['GET'])
def estado_cuenta_publico(token):
    """Vista pública sin inicio de sesión para que el cliente consulte su estado de cuenta."""
    credito = CreditoVenta.query.options(
        joinedload(CreditoVenta.cliente),
        selectinload(CreditoVenta.abonos),
        selectinload(CreditoVenta.venta).selectinload(Sale.detalles).selectinload(SaleDetail.producto),
        selectinload(CreditoVenta.venta).selectinload(Sale.detalles).selectinload(SaleDetail.variante)
    ).filter_by(token_publico=token).first_or_404()

    return render_template('creditos/publico.html', credito=credito)
