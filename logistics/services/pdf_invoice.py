import io
from decimal import Decimal
import qrcode
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def _hex_to_rgb(hex_color, fallback='#FF4D00'):
    raw = (hex_color or fallback).strip().lstrip('#')
    if len(raw) != 6:
        raw = fallback.lstrip('#')
    try:
        return colors.HexColor(f"#{raw}")
    except Exception:
        return colors.HexColor(fallback)


def _fmt_bs(val) -> str:
    try:
        num = Decimal(str(val or 0))
    except Exception:
        num = Decimal('0.00')
    return f"{num:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')


def _fmt_usd(val, sym='$') -> str:
    try:
        num = Decimal(str(val or 0))
    except Exception:
        num = Decimal('0.00')
    return f"{sym}{num:,.2f}"


def _wrap_text(text, max_chars=52):
    words = (text or '').split()
    lines = []
    cur = ''
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) <= max_chars:
            cur = f"{cur} {w}".strip()
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or ['—']


def generate_invoice_pdf(invoice, tracking_url: str) -> bytes:
    """
    Generate an official Venezuelan Fiscal Invoice PDF (Letter size) with:
    - Company & Issuing Branch header, sequential Invoice & Control Numbers
    - Diagonal red 'ANULADA' watermark and cancellation banner when state == 'cancel'
    - Client fiscal snapshot & Shipment operational summary
    - Full Venezuelan fiscal breakdown (Flete, Protección 2%, Subtotal, IVA 16%, FPO 8%, IGTF 3%, Total USD & Bs.)
    - QR code pointing to live tracking & fiscal traceability footer
    """
    buffer = io.BytesIO()
    width, height = letter  # 215.9mm x 279.4mm
    c = canvas.Canvas(buffer, pagesize=letter)
    c.setTitle(f"Factura {invoice.invoice_number} — Guía {invoice.shipment.tracking_code}")

    tenant = invoice.tenant
    shipment = invoice.shipment
    branch = invoice.branch or shipment.origin_branch
    sym = tenant.currency_symbol if tenant else '$'

    primary = _hex_to_rgb(getattr(tenant, 'primary_color', '#FF4D00'), '#FF4D00')
    navy = colors.HexColor('#141517')
    dark_text = colors.HexColor('#141517')
    muted_text = colors.HexColor('#52525B')
    border_color = colors.HexColor('#E2E0D8')
    light_bg = colors.HexColor('#F6F5F0')
    accent_bg = colors.HexColor('#FAF9F6')
    danger_red = colors.HexColor('#dc2626')
    danger_bg = colors.HexColor('#fef2f2')
    success_green = colors.HexColor('#059669')
    amber_color = colors.HexColor('#d97706')

    margin = 16 * mm
    content_w = width - 2 * margin

    # ── Top Header Banner (ink-saving white background + thin primary accent stripe) ──
    header_h = 34 * mm
    c.setFillColor(colors.white)
    c.rect(0, height - header_h, width, header_h, fill=1, stroke=0)
    c.setFillColor(primary)
    c.rect(0, height - header_h, width, 1.8 * mm, fill=1, stroke=0)

    # UK Isotipo Badge (top-left inside header)
    logo_x = margin
    logo_y = height - 15.5 * mm
    c.setFillColor(light_bg)
    c.setStrokeColor(primary)
    c.setLineWidth(0.8)
    c.roundRect(logo_x, logo_y, 10 * mm, 10 * mm, 1.8 * mm, fill=1, stroke=1)
    c.setFillColor(primary)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawCentredString(logo_x + 5 * mm, logo_y + 3.4 * mm, "UK")

    text_x = margin + 12.5 * mm
    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 15.5)
    company_name = (tenant.name if tenant else 'UrbiKargo — Logística Urbana')[:34]
    c.drawString(text_x, height - 10.5 * mm, company_name)

    c.setFont("Helvetica", 8)
    c.setFillColor(muted_text)
    rif_str = f"RIF: {tenant.rif}" if (tenant and tenant.rif) else "RIF: J-40819204-5"
    branch_str = f"Sucursal Emisora: {branch.name} ({branch.code})" if branch else "Sucursal Emisora: Agencia Principal"
    c.drawString(text_x, height - 16 * mm, f"{rif_str}  •  {branch_str}"[:68])

    if branch and branch.address:
        c.setFont("Helvetica", 7.3)
        c.drawString(margin, height - 21.5 * mm, f"Dirección: {branch.address[:68]}")

    attended_by = invoice.create_by or shipment.create_by
    if attended_by:
        attended_str = f"Atendido por: {attended_by.display_name} ({attended_by.worker_code or attended_by.username})"
        c.setFont("Helvetica-Bold", 7.6)
        c.setFillColor(dark_text)
        c.drawString(margin, height - 26.5 * mm, attended_str[:76])

    # Right Fiscal Document Badge inside Header
    box_w = 56 * mm
    box_x = width - margin - box_w
    c.setFillColor(colors.white)
    c.setStrokeColor(primary)
    c.setLineWidth(0.9)
    c.roundRect(box_x, height - 26.5 * mm, box_w, 20.5 * mm, 2.5 * mm, fill=1, stroke=1)
    c.setFillColor(primary)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawCentredString(box_x + box_w / 2.0, height - 11.5 * mm, "FACTURA FISCAL")
    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(box_x + box_w / 2.0, height - 17.5 * mm, invoice.invoice_number)
    c.setFillColor(muted_text)
    c.setFont("Helvetica", 7.8)
    c.drawCentredString(box_x + box_w / 2.0, height - 23 * mm, f"N° Control: {invoice.control_number}")

    y = height - header_h - 6 * mm

    # ── Cancellation Alert Banner if ANULADA ──
    if invoice.is_cancelled:
        banner_h = 15 * mm
        c.setFillColor(danger_bg)
        c.setStrokeColor(danger_red)
        c.setLineWidth(1.2)
        c.roundRect(margin, y - banner_h, content_w, banner_h, 2 * mm, fill=1, stroke=1)
        c.setFillColor(danger_red)
        c.setFont("Helvetica-Bold", 10)
        cancel_dt = timezone.localtime(invoice.cancelled_at).strftime('%d/%m/%Y %H:%M') if invoice.cancelled_at else ''
        cancel_who = (
            invoice.cancelled_by.display_name
            if (invoice.cancelled_by and hasattr(invoice.cancelled_by, 'display_name'))
            else (invoice.cancelled_by.username if invoice.cancelled_by else 'Sistema')
        )
        c.drawString(margin + 4 * mm, y - 5.8 * mm, f"DOCUMENTO ANULADO — {cancel_dt} por {cancel_who}")
        c.setFont("Helvetica", 8)
        c.setFillColor(dark_text)
        c.drawString(margin + 4 * mm, y - 11.2 * mm, f"Motivo: {(invoice.cancellation_reason or 'Sin motivo especificado')[:98]}")
        y -= (banner_h + 5 * mm)

    # ── Metadata Strip (Date, Guide, State, BCV Rate) ──
    strip_h = 14 * mm
    c.setFillColor(light_bg)
    c.setStrokeColor(border_color)
    c.setLineWidth(0.7)
    c.roundRect(margin, y - strip_h, content_w, strip_h, 2 * mm, fill=1, stroke=1)

    created_local = timezone.localtime(invoice.create_date).strftime('%d/%m/%Y %H:%M') if invoice.create_date else ''
    state_color = danger_red if invoice.state == 'cancel' else (success_green if invoice.state == 'paid' else amber_color)
    meta_cols = [
        ("FECHA DE EMISIÓN", created_local, dark_text),
        ("GUÍA DE ENVÍO", shipment.tracking_code, primary),
        ("ESTADO FISCAL", invoice.get_state_display().upper(), state_color),
        ("TASA BCV APLICADA", f"Bs. {_fmt_bs(invoice.exchange_rate_value)} / $ ({invoice.exchange_rate_date or 'Vigente'})", dark_text),
    ]
    m_col_w = content_w / 4.0
    for idx, (lbl, val, val_color) in enumerate(meta_cols):
        cx = margin + idx * m_col_w + 3.5 * mm
        c.setFillColor(muted_text)
        c.setFont("Helvetica-Bold", 6.5)
        c.drawString(cx, y - 4.8 * mm, lbl)
        c.setFillColor(val_color)
        c.setFont("Helvetica-Bold", 8.2 if idx < 3 else 7.6)
        c.drawString(cx, y - 10.2 * mm, val)

    y -= (strip_h + 6 * mm)

    # ── Two-Column Client & Shipment Cards ──
    card_h = 38 * mm
    gap = 5 * mm
    card_w = (content_w - gap) / 2.0

    # Left Card: Datos del Titular Facturado
    c.setFillColor(colors.white)
    c.setStrokeColor(border_color)
    c.setLineWidth(0.7)
    c.roundRect(margin, y - card_h, card_w, card_h, 2 * mm, fill=1, stroke=1)
    c.setFillColor(accent_bg)
    c.rect(margin + 0.5, y - 7.5 * mm, card_w - 1, 7 * mm, fill=1, stroke=0)
    c.setFillColor(primary)
    c.setFont("Helvetica-Bold", 7.8)
    c.drawString(margin + 3.5 * mm, y - 5.2 * mm, "DATOS DEL CLIENTE / TITULAR FACTURADO")

    cy = y - 12.2 * mm
    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(margin + 3.5 * mm, cy, (invoice.client_name or '—')[:40])
    cy -= 5 * mm
    c.setFont("Helvetica", 8)
    c.setFillColor(muted_text)
    c.drawString(margin + 3.5 * mm, cy, f"Cédula / RIF: {invoice.client_document or 'No indicado'}")
    cy -= 4.5 * mm
    c.drawString(margin + 3.5 * mm, cy, f"Teléfono: {invoice.client_phone or 'No indicado'}")
    cy -= 4.5 * mm
    addr_lines = _wrap_text(f"Dirección: {invoice.client_address or 'Retiro en oficina'}", 46)
    for line in addr_lines[:2]:
        c.drawString(margin + 3.5 * mm, cy, line)
        cy -= 4.2 * mm

    # Right Card: Datos Operativos del Envío
    rx = margin + card_w + gap
    c.setFillColor(colors.white)
    c.setStrokeColor(border_color)
    c.roundRect(rx, y - card_h, card_w, card_h, 2 * mm, fill=1, stroke=1)
    c.setFillColor(accent_bg)
    c.rect(rx + 0.5, y - 7.5 * mm, card_w - 1, 7 * mm, fill=1, stroke=0)
    c.setFillColor(primary)
    c.setFont("Helvetica-Bold", 7.8)
    c.drawString(rx + 3.5 * mm, y - 5.2 * mm, "DETALLE DE LA ENCOMIENDA")

    ry = y - 12.0 * mm
    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 7.8)
    origin_name = shipment.origin_branch.name if shipment.origin_branch else 'Oficina Origen'
    dest_name = shipment.destination_branch.name if shipment.destination_branch else 'Oficina Destino'
    route_lines = _wrap_text(f"{origin_name} -> {dest_name}", 44)
    for rline in route_lines[:2]:
        c.drawString(rx + 3.5 * mm, ry, rline)
        ry -= 3.8 * mm
    ry -= 0.6 * mm
    c.setFont("Helvetica", 7.8)
    c.setFillColor(muted_text)
    c.drawString(rx + 3.5 * mm, ry, f"Remitente: {shipment.sender_name[:34]} ({shipment.sender_document or 'S/D'})")
    ry -= 4.2 * mm
    c.drawString(rx + 3.5 * mm, ry, f"Destinatario: {shipment.recipient_name[:32]} ({shipment.recipient_document or 'S/D'})")
    ry -= 4.2 * mm
    mod_str = "Cobro en Destino (COD)" if invoice.payment_modality == 'cod' else "Prepagado (Contado)"
    c.drawString(rx + 3.5 * mm, ry, f"Peso: {invoice.weight_kg:.2f} kg ({shipment.pieces_count} pza)  •  {mod_str}")
    ry -= 4.2 * mm
    c.drawString(rx + 3.5 * mm, ry, f"Método Pago: {invoice.get_payment_method_display()[:40]}")

    y -= (card_h + 7 * mm)

    # ── Fiscal Concept Table ──
    col_x = [
        margin,
        margin + 92 * mm,
        margin + 132 * mm,
        margin + 157 * mm,
        margin + content_w,
    ]
    th_h = 8.5 * mm
    c.setFillColor(navy)
    c.roundRect(margin, y - th_h, content_w, th_h, 1.5 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 7.8)
    c.drawString(col_x[0] + 3 * mm, y - 5.6 * mm, "CONCEPTO / DESCRIPCIÓN DEL SERVICIO")
    c.drawString(col_x[1] + 2 * mm, y - 5.6 * mm, "DETALLE / BASE")
    c.drawRightString(col_x[3] - 2.5 * mm, y - 5.6 * mm, "MONTO (USD)")
    c.drawRightString(col_x[4] - 3 * mm, y - 5.6 * mm, "MONTO (Bs.)")
    y -= th_h

    rows = [
        (
            f"Servicio de Flete Nacional por Peso — {shipment.description[:42]}",
            f"{invoice.weight_kg:.2f} kg • {invoice.weight_bracket_label or 'Tarifa Peso'}",
            _fmt_usd(invoice.freight_usd, sym),
            f"Bs. {_fmt_bs(invoice.freight_bs)}",
            False,
        ),
    ]
    if invoice.insurance_usd > 0:
        rows.append((
            "Protección de Encomienda (Seguro 2% sobre valor declarado)",
            f"Valor decl.: {_fmt_usd(shipment.declared_value, sym)}",
            _fmt_usd(invoice.insurance_usd, sym),
            f"Bs. {_fmt_bs(invoice.insurance_bs)}",
            False,
        ))
    rows.append((
        "SUBTOTAL / BASE IMPONIBLE",
        invoice.zone_label[:26] or "Tarifa Nacional",
        _fmt_usd(invoice.subtotal_usd, sym),
        f"Bs. {_fmt_bs(invoice.subtotal_bs)}",
        True,
    ))
    rows.append((
        f"Impuesto al Valor Agregado (IVA {invoice.iva_rate_pct:.0f}%)",
        "Sobre Base Imponible",
        _fmt_usd(invoice.iva_usd, sym),
        f"Bs. {_fmt_bs(invoice.iva_bs)}",
        False,
    ))
    fpo_label = (
        f"Franqueo Postal Obligatorio ({invoice.postal_stamp_rate_pct:.0f}%)"
        if invoice.postal_stamp_usd > 0
        else "Franqueo Postal Obligatorio (Exento >= 30 kg)"
    )
    rows.append((
        fpo_label,
        "Flete base < 30 kg" if invoice.postal_stamp_usd > 0 else "Exonerado",
        _fmt_usd(invoice.postal_stamp_usd, sym),
        f"Bs. {_fmt_bs(invoice.postal_stamp_bs)}",
        False,
    ))
    if invoice.igtf_usd > 0 or invoice.payment_method == 'usd_cash':
        rows.append((
            "Impuesto a las Grandes Transacciones Financieras (IGTF 3%)",
            "Pago en Divisas Efectivo",
            _fmt_usd(invoice.igtf_usd, sym),
            f"Bs. {_fmt_bs(invoice.igtf_bs)}",
            False,
        ))

    row_h = 8.5 * mm
    for idx, (concept, detail, usd_s, bs_s, is_sub) in enumerate(rows):
        bg = colors.HexColor('#eef2f7') if is_sub else (colors.white if idx % 2 == 0 else light_bg)
        c.setFillColor(bg)
        c.setStrokeColor(colors.HexColor('#e2e8f0'))
        c.setLineWidth(0.5)
        c.rect(margin, y - row_h, content_w, row_h, fill=1, stroke=1)

        c.setFillColor(navy if is_sub else dark_text)
        c.setFont("Helvetica-Bold" if is_sub else "Helvetica", 8)
        c.drawString(col_x[0] + 3 * mm, y - 5.6 * mm, concept[:56])

        c.setFillColor(muted_text)
        c.setFont("Helvetica", 7.4)
        c.drawString(col_x[1] + 2 * mm, y - 5.6 * mm, detail[:28])

        c.setFillColor(navy if is_sub else dark_text)
        c.setFont("Helvetica-Bold" if is_sub else "Helvetica", 8.2)
        c.drawRightString(col_x[3] - 2.5 * mm, y - 5.6 * mm, usd_s)
        c.drawRightString(col_x[4] - 3 * mm, y - 5.6 * mm, bs_s)
        y -= row_h

    # ── Highlighted Grand Total Row ──
    tot_h = 12 * mm
    c.setFillColor(primary if not invoice.is_cancelled else colors.HexColor('#64748b'))
    c.roundRect(margin, y - tot_h, content_w, tot_h, 2 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(col_x[0] + 3.5 * mm, y - 7.5 * mm, "TOTAL FACTURADO")
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(col_x[3] - 2.5 * mm, y - 7.5 * mm, _fmt_usd(invoice.total_usd, sym))
    c.drawRightString(col_x[4] - 3 * mm, y - 7.5 * mm, f"Bs. {_fmt_bs(invoice.total_bs)}")
    y -= (tot_h + 4 * mm)
    c.setFillColor(muted_text)
    c.setFont("Helvetica", 6.8)
    c.drawString(margin, y, "Incluye tributos aplicables: IVA 16% (Valor Agregado), FPO 8% (Franqueo Postal Obligatorio < 30 kg) e IGTF 3% (Divisas en efectivo).")
    y -= 4.5 * mm

    # ── Notes & Reference Box + QR Code ──
    qr = qrcode.QRCode(version=2, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=1)
    qr.add_data(tracking_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white")
    qr_buf = io.BytesIO()
    qr_img.save(qr_buf, format='PNG')
    qr_buf.seek(0)

    qr_size = 28 * mm
    qr_x = width - margin - qr_size
    qr_y = max(32 * mm, y - qr_size)

    notes_w = content_w - qr_size - 6 * mm
    notes_h = qr_size
    c.setFillColor(light_bg)
    c.setStrokeColor(border_color)
    c.setLineWidth(0.7)
    c.roundRect(margin, qr_y, notes_w, notes_h, 2 * mm, fill=1, stroke=1)

    ny = qr_y + notes_h - 5 * mm
    c.setFillColor(primary)
    c.setFont("Helvetica-Bold", 7.8)
    c.drawString(margin + 3.5 * mm, ny, "OBSERVACIONES Y TRAZABILIDAD FISCAL")
    ny -= 4.5 * mm
    c.setFillColor(muted_text)
    c.setFont("Helvetica", 7.4)

    note_items = []
    if invoice.affected_invoice:
        note_items.append(f"• Factura emitida en reemplazo de factura anulada N° {invoice.affected_invoice.invoice_number}.")
    if invoice.notes:
        note_items.append(f"• Observaciones: {invoice.notes[:140]}")
    note_items.append("• Este documento fiscal cuenta con trazabilidad inmutable; no puede ser eliminado del sistema.")
    note_items.append("• Para rastrear tu encomienda en tiempo real escanea el código QR lateral con tu teléfono.")

    for line in note_items[:4]:
        c.drawString(margin + 3.5 * mm, ny, line[:92])
        ny -= 4.4 * mm

    c.drawImage(ImageReader(qr_buf), qr_x, qr_y, width=qr_size, height=qr_size)
    c.setFont("Helvetica", 6.5)
    c.setFillColor(muted_text)
    c.drawCentredString(qr_x + qr_size / 2.0, qr_y - 3.5 * mm, "Rastreo de Guía en Vivo")

    # ── Footer ──
    c.setStrokeColor(border_color)
    c.setLineWidth(0.6)
    c.line(margin, 20 * mm, width - margin, 20 * mm)
    c.setFillColor(muted_text)
    c.setFont("Helvetica", 7)
    operator_name = (
        invoice.create_by.display_name
        if (invoice.create_by and hasattr(invoice.create_by, 'display_name'))
        else 'Taquilla URBAN'
    )
    c.drawString(margin, 15.5 * mm, f"Operador emisor: {operator_name}  •  Oficina: {branch.name if branch else 'Principal'}")
    c.drawRightString(width - margin, 15.5 * mm, f"Documento: {invoice.invoice_number} • Control: {invoice.control_number}")
    c.setFont("Helvetica", 6.5)
    c.drawCentredString(width / 2.0, 10.5 * mm, f"UrbiKargo • Logística Urbana  •  Verificación en línea: {tracking_url}")

    # ── Large Translucent Diagonal 'ANULADA' Watermark ──
    if invoice.is_cancelled:
        c.saveState()
        c.translate(width / 2.0, height / 2.0)
        c.rotate(38)
        c.setFillColorRGB(0.86, 0.15, 0.15, alpha=0.18)
        c.setFont("Helvetica-Bold", 82)
        c.drawCentredString(0, 0, "ANULADA")
        c.restoreState()

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer.getvalue()


def generate_invoice_thermal_80mm_pdf(invoice, tracking_url: str) -> bytes:
    """Generate an ink-saving 80mm POS thermal ticket PDF for a fiscal invoice."""
    buffer = io.BytesIO()
    width, height = 80 * mm, 210 * mm
    c = canvas.Canvas(buffer, pagesize=(width, height))
    c.setTitle(f"Ticket {invoice.invoice_number}")

    tenant = invoice.tenant
    shipment = invoice.shipment
    branch = invoice.branch or (shipment.origin_branch if shipment else None)

    y = height - 8 * mm
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString(width / 2.0, y, (tenant.name if tenant else 'UrbiKargo')[:30])
    y -= 4.2 * mm
    c.setFont("Helvetica", 7.2)
    rif = f"RIF: {tenant.rif}" if (tenant and tenant.rif) else "UrbiKargo • Logística"
    c.drawCentredString(width / 2.0, y, rif)
    if branch:
        y -= 3.8 * mm
        c.drawCentredString(width / 2.0, y, f"{branch.code} • {branch.city}"[:38])

    y -= 3.5 * mm
    c.setDash(2, 2)
    c.line(4 * mm, y, width - 4 * mm, y)
    c.setDash()

    y -= 5 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(width / 2.0, y, f"FACTURA: {invoice.invoice_number}")
    if invoice.control_number:
        y -= 4 * mm
        c.setFont("Helvetica", 7.5)
        c.drawCentredString(width / 2.0, y, f"CTRL: {invoice.control_number}")
    if invoice.is_cancelled:
        y -= 4.5 * mm
        c.setFont("Helvetica-Bold", 9)
        c.drawCentredString(width / 2.0, y, "*** DOCUMENTO ANULADO ***")

    y -= 5 * mm
    c.setFont("Helvetica", 7.2)
    issued = timezone.localtime(invoice.create_date).strftime('%d/%m/%Y %H:%M') if invoice.create_date else '—'
    c.drawString(4 * mm, y, f"Fecha: {issued}")
    y -= 3.8 * mm
    c.drawString(4 * mm, y, f"Cliente: {(invoice.client_name or '—')[:32]}")
    y -= 3.8 * mm
    c.drawString(4 * mm, y, f"RIF/CI: {invoice.client_document or '—'}")
    if shipment:
        y -= 3.8 * mm
        c.drawString(4 * mm, y, f"Guía: {shipment.tracking_code} ({shipment.get_payment_modality_display()})")

    y -= 3.5 * mm
    c.setDash(2, 2)
    c.line(4 * mm, y, width - 4 * mm, y)
    c.setDash()

    def _row(label, val, bold=False):
        nonlocal y
        y -= 4.2 * mm
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 8 if bold else 7.4)
        c.drawString(4 * mm, y, label)
        c.drawRightString(width - 4 * mm, y, val)

    _row("Base Imponible:", f"Bs. {_fmt_bs(invoice.subtotal_bs)}")
    _row("IVA (16%):", f"Bs. {_fmt_bs(invoice.iva_bs)}")
    _row("Franqueo Postal:", f"Bs. {_fmt_bs(invoice.postal_stamp_bs)}")
    if getattr(invoice, 'igtf_bs', 0) and Decimal(str(invoice.igtf_bs)) > 0:
        _row("IGTF (3%):", f"Bs. {_fmt_bs(invoice.igtf_bs)}")

    y -= 2.5 * mm
    c.line(4 * mm, y, width - 4 * mm, y)
    _row("TOTAL BS.:", f"Bs. {_fmt_bs(invoice.total_bs)}", bold=True)
    _row("TOTAL USD:", _fmt_usd(invoice.total_usd), bold=True)
    _row("Tasa BCV:", f"Bs. {invoice.exchange_rate_value:.2f}")
    _row("Estatus:", invoice.get_state_display().upper())

    y -= 6 * mm
    qr = qrcode.QRCode(box_size=3, border=1)
    qr.add_data(tracking_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert('RGB')
    qr_buf = io.BytesIO()
    qr_img.save(qr_buf, format='PNG')
    qr_buf.seek(0)
    qr_size = 24 * mm
    c.drawImage(ImageReader(qr_buf), (width - qr_size) / 2.0, y - qr_size, width=qr_size, height=qr_size)
    y -= (qr_size + 4 * mm)
    c.setFont("Helvetica", 6.5)
    c.drawCentredString(width / 2.0, y, "Escanea para rastreo en línea")

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer.getvalue()
