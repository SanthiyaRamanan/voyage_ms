"""Sea Sync booking receipt (PDF) with a QR code that is unique to each booking."""
from io import BytesIO

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import code128, qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor, black, white
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

ACCENT = HexColor("#0047AB")          # orange venumna "#F4813F"
BODY = HexColor("#E6F1F8")
W, H, SPLIT = 800, 340, 590


def fit(c, text, x, y, width, size=12, font="Helvetica", centre=False):
    """Draw text, shrinking (then trimming) it so it never leaves its box."""
    text = str(text)
    while size > 7 and stringWidth(text, font, size) > width:
        size -= 0.5
    while stringWidth(text, font, size) > width and len(text) > 4:
        text = text[:-4] + "..."
    c.setFont(font, size)
    (c.drawCentredString if centre else c.drawString)(x, y, text)


def build_receipt(b):
    number = f"SS-{b['id']:06d}"
    route = f"{b['src']} to {b['dst']}"
    ship = f"{b['ship_code'] or '-'} {b['ship_name'] or ''}".strip()
    booked = b["created_at"].strftime("%d-%m-%Y %I:%M %p") if b.get("created_at") else "-"
    schedule = f"{b['departure_date']}  |  ETA {b['eta']}" if b.get("departure_date") else "Not scheduled yet"

    out = BytesIO()
    c = canvas.Canvas(out, pagesize=(W, H))
    c.setTitle(f"Sea Sync Booking Receipt {number}")

    # two cards: main receipt + customer copy
    for x, width in ((20, SPLIT - 20), (SPLIT, W - 20 - SPLIT)):
        c.setFillColor(ACCENT)
        c.roundRect(x, 20, width, H - 40, 14, fill=1, stroke=0)
        c.setFillColor(BODY)
        c.rect(x, 36, width, H - 126, fill=1, stroke=0)
    c.setStrokeColor(black)
    c.setLineWidth(3)
    c.setDash(14, 9)
    c.line(SPLIT, 28, SPLIT, H - 28)
    c.setDash()
    c.setLineWidth(0.7)

    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 28)
    c.drawString(48, H - 60, "SEA SYNC")
    c.setFont("Helvetica-Bold", 13)
    c.drawString(48, H - 78, "BOOKING RECEIPT")
    c.drawRightString(SPLIT - 22, H - 52, number)
    fit(c, f"Carrier: {b['company']}", 370, H - 74, 198)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(SPLIT + 18, H - 52, "CUSTOMER")
    c.drawString(SPLIT + 18, H - 69, "COPY")

    c.setFillColor(black)
    rows = [("CUSTOMER", b["customer"]), ("FROM", b["src"]), ("TO", b["dst"]),
            ("CARGO", b["description"]), ("PREF. DATE", b["preferred_date"]), ("SCHEDULE", schedule)]
    y = 220
    for label, value in rows:
        c.roundRect(40, y, 282, 24, 6, fill=0, stroke=1)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(49, y + 8, label)
        fit(c, value, 122, y + 8, 192, 11)
        y -= 31

    for label, value, y in (("Ship No.", b["ship_code"] or "-", 174), ("Weight (t)", b["weight"], 65)):
        c.roundRect(334, y, 92, 70, 9, fill=0, stroke=1)
        fit(c, label, 380, y + 52, 84, 10, "Helvetica-Bold", centre=True)
        fit(c, value, 380, y + 23, 84, 16, centre=True)
    fit(c, f"Status: {b['status']}", 380, 152, 92, 10, "Helvetica-Bold", centre=True)

    details = "\n".join([
        "SEA SYNC - BOOKING RECEIPT", f"Receipt: {number}", f"Customer: {b['customer']}",
        f"Carrier: {b['company']}", f"Ship: {ship}", f"Route: {route}",
        f"Cargo: {str(b['description'])[:120]}", f"Weight: {b['weight']} t",
        f"Preferred date: {b['preferred_date']}", f"Schedule: {schedule}",
        f"Booked on: {booked}", f"Status: {b['status']}"])
    code = qr.QrCodeWidget(details, barLevel="M")
    x1, y1, x2, y2 = code.getBounds()
    size = 140
    d = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    d.add(code)
    c.setFillColor(white)
    c.rect(434, 95, size, size, fill=1, stroke=0)
    renderPDF.draw(d, c, 434, 95)
    c.setFillColor(black)
    fit(c, "Scan for booking details", 504, 80, size, 10, centre=True)
    fit(c, f"Booked on {booked}", 504, 52, 150, 9, centre=True)

    y = 224
    for label, value in (("NO", number), ("DATE", b["preferred_date"]), ("FROM", b["src"]), ("TO", b["dst"]),
                         ("SHIP", b["ship_code"] or "-"), ("WEIGHT", f"{b['weight']} t"), ("STATUS", b["status"])):
        c.setFont("Helvetica-Bold", 9)
        c.drawString(SPLIT + 16, y, label)
        c.drawString(SPLIT + 66, y, ":")
        fit(c, value, SPLIT + 74, y, 108, 9)
        y -= 19
    bar = code128.Code128(number, barHeight=36, barWidth=1.1)
    bar.drawOn(c, SPLIT + (W - 20 - SPLIT - bar.width) / 2, 55)
    fit(c, number, (SPLIT + W - 20) / 2, 44, 150, 9, centre=True)

    c.showPage()
    c.save()
    out.seek(0)
    return out