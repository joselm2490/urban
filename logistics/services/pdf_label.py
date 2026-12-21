import io
import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A6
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


def generate_shipping_label_pdf(shipment, tracking_url: str, thermal: bool = False) -> bytes:
    """
    Generate a print-ready A6 (or 100x150mm 4x6" thermal) shipping label PDF with QR code.
    """
    buffer = io.BytesIO()
    page_size = (100 * mm, 150 * mm) if thermal else A6
    width, height = page_size
    c = canvas.Canvas(buffer, pagesize=page_size)
    c.setTitle(f"Guía {shipment.tracking_code}")

    tenant = shipment.tenant
    primary = _hex_to_rgb(getattr(tenant, 'primary_color', '#FF4D00'), '#FF4D00')
    obsidian = colors.HexColor('#141517')
    dark_text = colors.HexColor('#141517')
    muted_text = colors.HexColor('#52525B')
    border_color = colors.HexColor('#E2E0D8')
    light_bg = colors.HexColor('#F6F5F0')

    # Header bar (ink-saving white background + thin primary accent stripe)
    c.setFillColor(colors.white)
    c.rect(0, height - 22 * mm, width, 22 * mm, fill=1, stroke=0)
    c.setFillColor(primary)
    c.rect(0, height - 22 * mm, width, 1.5 * mm, fill=1, stroke=0)

    # UK Isotipo Badge
    c.setFillColor(light_bg)
    c.setStrokeColor(primary)
    c.setLineWidth(0.8)
    c.roundRect(5 * mm, height - 16.5 * mm, 8.5 * mm, 8.5 * mm, 1.5 * mm, fill=1, stroke=1)
    c.setFillColor(primary)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawCentredString(9.25 * mm, height - 13.5 * mm, "UK")

    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(15.5 * mm, height - 10 * mm, (tenant.name if tenant else 'UrbiKargo')[:26])
    c.setFillColor(muted_text)
    c.setFont("Helvetica", 7.2)
    rif_str = f"RIF: {tenant.rif}" if (tenant and tenant.rif) else "UrbiKargo • Logística Urbana"
    c.drawString(15.5 * mm, height - 15.2 * mm, rif_str)

    # Service badge
    badge_text = shipment.get_service_level_display().upper()
    c.setFillColor(colors.white)
    c.setStrokeColor(primary)
    c.setLineWidth(0.8)
    c.roundRect(width - 31 * mm, height - 15 * mm, 25 * mm, 8 * mm, 2 * mm, fill=1, stroke=1)
    c.setFillColor(primary)
    c.setFont("Helvetica-Bold", 7.5)
    c.drawCentredString(width - 18.5 * mm, height - 12.2 * mm, badge_text[:12])

    # Tracking Code banner
    y = height - 35 * mm
    c.setFillColor(light_bg)
    c.roundRect(5 * mm, y, width - 10 * mm, 10.5 * mm, 2 * mm, fill=1, stroke=0)
    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 15)
    c.drawCentredString(width / 2.0, y + 3.2 * mm, shipment.tracking_code)

    # QR Code generation
    qr = qrcode.QRCode(version=2, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=1)
    qr.add_data(tracking_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white")
    qr_buf = io.BytesIO()
    qr_img.save(qr_buf, format='PNG')
    qr_buf.seek(0)

    qr_size = 30 * mm
    qr_x = width - qr_size - 6 * mm
    qr_y = y - qr_size - 4 * mm
    c.drawImage(ImageReader(qr_buf), qr_x, qr_y, width=qr_size, height=qr_size)
    c.setFont("Helvetica", 6.2)
    c.setFillColor(muted_text)
    c.drawCentredString(qr_x + qr_size / 2.0, qr_y - 3 * mm, "Escanea para rastreo en vivo")

    # Sender & Recipient info (left of QR)
    left_x = 6 * mm
    info_y = y - 4.5 * mm
    c.setFillColor(muted_text)
    c.setFont("Helvetica-Bold", 7)
    c.drawString(left_x, info_y, "REMITENTE")
    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(left_x, info_y - 3.8 * mm, shipment.sender_name[:28])
    c.setFont("Helvetica", 7.2)
    sender_doc = f"C.I.: {shipment.sender_document}" if shipment.sender_document else ""
    sender_meta = f"{sender_doc}  Tel: {shipment.sender_phone}".strip()
    c.drawString(left_x, info_y - 7.5 * mm, sender_meta[:34])

    info_y -= 14.5 * mm
    c.setFillColor(muted_text)
    c.setFont("Helvetica-Bold", 7)
    c.drawString(left_x, info_y, "TITULAR / DESTINATARIO")
    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 8.8)
    c.drawString(left_x, info_y - 3.8 * mm, shipment.recipient_name[:28])
    c.setFont("Helvetica", 7.2)
    recip_doc = f"C.I.: {shipment.recipient_document}" if shipment.recipient_document else ""
    recip_meta = f"{recip_doc}  Tel: {shipment.recipient_phone}".strip()
    c.drawString(left_x, info_y - 7.5 * mm, recip_meta[:34])

    # Divider line
    div_y = qr_y - 6.5 * mm
    c.setStrokeColor(border_color)
    c.setLineWidth(0.7)
    c.line(5 * mm, div_y, width - 5 * mm, div_y)

    # Origin & Destination addresses
    addr_y = div_y - 5 * mm
    c.setFillColor(muted_text)
    c.setFont("Helvetica-Bold", 7)
    c.drawString(left_x, addr_y, "ORIGEN:")
    c.setFillColor(dark_text)
    c.setFont("Helvetica", 7.8)
    c.drawString(left_x + 14 * mm, addr_y, (shipment.origin_address or '')[:44])

    addr_y -= 6 * mm
    c.setFillColor(muted_text)
    c.setFont("Helvetica-Bold", 7)
    c.drawString(left_x, addr_y, "DESTINO:")
    c.setFillColor(dark_text)
    c.setFont("Helvetica-Bold", 8)
    dest_addr = shipment.destination_address or ''
    c.drawString(left_x + 15 * mm, addr_y, dest_addr[:42])
    if len(dest_addr) > 42:
        addr_y -= 4 * mm
        c.drawString(left_x + 15 * mm, addr_y, dest_addr[42:86])

    # Package Description
    addr_y -= 7 * mm
    c.setFillColor(muted_text)
    c.setFont("Helvetica-Bold", 7)
    c.drawString(left_x, addr_y, "CONTENIDO:")
    c.setFillColor(dark_text)
    c.setFont("Helvetica", 7.8)
    c.drawString(left_x + 20 * mm, addr_y, (shipment.description or '')[:40])

    # Metrics Box (Weight, Modality, Total USD, Total Bs.)
    box_y = 22 * mm
    box_h = 20 * mm
    c.setFillColor(light_bg)
    c.setStrokeColor(border_color)
    c.roundRect(5 * mm, box_y, width - 10 * mm, box_h, 2 * mm, fill=1, stroke=1)

    col_w = (width - 10 * mm) / 4.0
    sym = tenant.currency_symbol if tenant else '$'
    pay_tag = 'COD' if shipment.payment_modality == 'cod' else 'PRE'
    bs_fmt = f"{shipment.quoted_price_bs:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
    metrics = [
        ("PESO FACT.", f"{shipment.chargeable_weight_kg:.2f} kg"),
        ("MODALIDAD", f"{pay_tag} / {'OFI' if shipment.delivery_modality == 'pickup_office' else 'P2P'}"),
        ("TOTAL USD", f"{sym}{shipment.quoted_price:.2f}"),
        ("TOTAL BS.", f"Bs.{bs_fmt}"),
    ]
    for i, (lbl, val) in enumerate(metrics):
        cx = 5 * mm + col_w * i + col_w / 2.0
        c.setFillColor(muted_text)
        c.setFont("Helvetica-Bold", 6.2)
        c.drawCentredString(cx, box_y + 13.5 * mm, lbl)
        c.setFillColor(primary if i >= 2 else dark_text)
        c.setFont("Helvetica-Bold", 7.8 if i == 3 else 8.5)
        c.drawCentredString(cx, box_y + 6 * mm, val)

    # Footer
    c.setFillColor(muted_text)
    c.setFont("Helvetica", 6.2)
    rate_str = f"{shipment.exchange_rate_value:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
    c.drawCentredString(width / 2.0, 15.5 * mm, f"Tasa BCV aplicada: Bs. {rate_str} / $  •  Rastreo: {tracking_url}")
    created_str = shipment.create_date.strftime('%d/%m/%Y %H:%M') if shipment.create_date else ''
    c.drawCentredString(width / 2.0, 10 * mm, f"Emitido: {created_str}  •  UrbiKargo Freight OS")

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer.getvalue()
