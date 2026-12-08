"""Generate 5 realistic synthetic test invoices for InvoiceGuard AI.

Uses purely synthetic council & supplier data — never real customer/supplier details.
"""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf as fitz
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


OUT_DIR = Path(__file__).resolve().parent


def _draw_clean_pdf(
    path: Path,
    *,
    vendor_name: str,
    vendor_addr: str,
    vendor_email: str,
    vendor_phone: str,
    vat_no: str,
    inv_no: str,
    inv_date: str,
    due_date: str,
    po_no: str,
    items: list[tuple[str, str, str, str]],
    subtotal: str,
    tax: str,
    grand_total: str,
    payment_terms: str = "Net 30 Days",
) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4

    c.setFillColor(colors.HexColor("#1E3A8A"))
    c.setFont("Helvetica-Bold", 18)
    c.drawString(48, h - 56, vendor_name)

    c.setFillColor(colors.black)
    c.setFont("Helvetica", 10)
    c.drawString(48, h - 74, vendor_addr)
    c.drawString(48, h - 88, f"Email: {vendor_email}  |  Tel: {vendor_phone}")
    c.drawString(48, h - 102, f"VAT No: {vat_no}")

    c.setFont("Helvetica-Bold", 15)
    c.drawRightString(w - 48, h - 56, "TAX INVOICE")

    c.setFont("Helvetica", 10)
    c.drawRightString(w - 48, h - 76, f"Invoice Number: {inv_no}")
    c.drawRightString(w - 48, h - 90, f"Invoice Date: {inv_date}")
    c.drawRightString(w - 48, h - 104, f"Due Date: {due_date}")
    c.drawRightString(w - 48, h - 118, f"PO Number: {po_no}")

    c.line(48, h - 134, w - 48, h - 134)

    c.setFont("Helvetica-Bold", 10)
    c.drawString(48, h - 154, "Bill To:")
    c.setFont("Helvetica", 10)
    c.drawString(48, h - 168, "Accounts Payable Department, Oakshire City Council")
    c.drawString(48, h - 182, "Civic Centre, High Street, Oakshire, OX1 2AB")

    y = h - 220
    c.setFont("Helvetica-Bold", 10)
    c.drawString(48, y, "Description")
    c.drawRightString(330, y, "Qty")
    c.drawRightString(420, y, "Unit Price")
    c.drawRightString(w - 48, y, "Line Total")
    c.line(48, y - 6, w - 48, y - 6)

    c.setFont("Helvetica", 10)
    y -= 24
    for desc, qty, unit_p, ltot in items:
        c.drawString(48, y, desc)
        c.drawRightString(330, y, qty)
        c.drawRightString(420, y, unit_p)
        c.drawRightString(w - 48, y, ltot)
        y -= 20

    y -= 14
    c.line(320, y, w - 48, y)
    y -= 20
    c.drawString(330, y, "Subtotal:")
    c.drawRightString(w - 48, y, f"£{subtotal}")
    y -= 18
    c.drawString(330, y, "VAT (20%):")
    c.drawRightString(w - 48, y, f"£{tax}")
    y -= 22
    c.setFont("Helvetica-Bold", 11)
    c.drawString(330, y, "Grand Total:")
    c.drawRightString(w - 48, y, f"£{grand_total}")

    c.setFont("Helvetica", 9)
    c.drawString(48, 90, f"Payment Terms: {payment_terms}")
    c.drawString(48, 74, "Sort Code: 20-00-00  Account No: 12345678  Currency: GBP")
    c.save()


def _create_scanned_pdf_from_image(path: Path) -> None:
    """Create a realistic image-only scanned PDF (no embedded text layer)."""
    img = Image.new("RGB", (1240, 1754), color=(248, 248, 244))
    draw = ImageDraw.Draw(img)
    try:
        font_lg = ImageFont.truetype("arial.ttf", 34)
        font_md = ImageFont.truetype("arial.ttf", 24)
    except OSError:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()

    draw.text((80, 90), "Northgate Civil Engineering Ltd", fill=(20, 20, 40), font=font_lg)
    draw.text((80, 140), "Unit 9, Docklands Industrial Park, Bristol, BS1 6QT", fill=(35, 35, 35), font=font_md)
    draw.text((80, 178), "Email: accounts@northgatecivil.example.co.uk", fill=(35, 35, 35), font=font_md)
    draw.text((80, 214), "VAT No: GB551908321", fill=(35, 35, 35), font=font_md)

    draw.text((80, 290), "INVOICE", fill=(20, 40, 100), font=font_lg)
    draw.text((80, 345), "Invoice Number: NRC-2026-088", fill=(20, 20, 20), font=font_md)
    draw.text((80, 385), "Invoice Date: 2026-11-15", fill=(20, 20, 20), font=font_md)
    draw.text((80, 425), "Due Date: 2026-12-15", fill=(20, 20, 20), font=font_md)
    draw.text((80, 465), "PO Number: PO-CC-9014", fill=(20, 20, 20), font=font_md)

    draw.line((80, 520, 1140, 520), fill=(60, 60, 60), width=2)
    draw.text((80, 550), "Road Resurfacing Zone B   2   850.00   1700.00", fill=(20, 20, 20), font=font_md)
    draw.text((80, 595), "Safety Signage Hire        4   175.00    700.00", fill=(20, 20, 20), font=font_md)
    draw.line((80, 650, 1140, 650), fill=(60, 60, 60), width=2)

    draw.text((680, 685), "Subtotal: £2400.00", fill=(20, 20, 20), font=font_md)
    draw.text((680, 725), "VAT (20%): £480.00", fill=(20, 20, 20), font=font_md)
    draw.text((680, 770), "Grand Total: £2880.00", fill=(10, 10, 10), font=font_lg)
    draw.text((80, 860), "Payment Terms: Net 30 Days", fill=(40, 40, 40), font=font_md)

    # Slight rotation + subtle scanner noise
    rotated = img.rotate(1.6, fillcolor=(245, 245, 240), resample=Image.BICUBIC)
    arr = np.array(rotated).astype(np.int16)
    rng = np.random.default_rng(42)
    noise = rng.integers(-8, 9, size=arr.shape, dtype=np.int16)
    noisy = np.clip(arr + noise, 0, 255).astype(np.uint8)
    final_img = Image.fromarray(noisy)

    buf = io.BytesIO()
    final_img.save(buf, format="PNG")
    pdf_doc = fitz.open()
    page = pdf_doc.new_page(width=595, height=842)
    page.insert_image(fitz.Rect(0, 0, 595, 842), stream=buf.getvalue())
    pdf_doc.save(str(path))
    pdf_doc.close()


def _create_messy_png(path: Path) -> None:
    """Create a lower-resolution, slightly blurred, skewed messy invoice image."""
    img = Image.new("RGB", (820, 1020), color=(238, 236, 229))
    draw = ImageDraw.Draw(img)
    try:
        font_lg = ImageFont.truetype("arial.ttf", 26)
        font_md = ImageFont.truetype("arial.ttf", 19)
    except OSError:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()

    draw.text((45, 55), "Crestview Cleaning Services", fill=(30, 30, 30), font=font_lg)
    draw.text((45, 100), "14 Mill Lane, Leeds LS2 8AA", fill=(55, 55, 55), font=font_md)
    draw.text((45, 165), "Inv #: CC-99X", fill=(30, 30, 30), font=font_md)
    draw.text((45, 198), "Dated: 18/11/2026", fill=(30, 30, 30), font=font_md)
    draw.text((45, 270), "Town Hall Deep Clean   1   350.00   350.00", fill=(25, 25, 25), font=font_md)
    draw.text((45, 340), "Subtotal: £350.00", fill=(30, 30, 30), font=font_md)
    draw.text((45, 372), "VAT: £70.00", fill=(30, 30, 30), font=font_md)
    draw.text((45, 410), "Grand Total: £420.00", fill=(15, 15, 15), font=font_lg)

    skewed = img.rotate(-2.2, fillcolor=(235, 233, 226), resample=Image.BICUBIC)
    blurred = skewed.filter(ImageFilter.GaussianBlur(radius=0.9))
    blurred.save(str(path), format="PNG")


def generate_all_sample_invoices(out_dir: Path = OUT_DIR) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)

    clean_path = out_dir / "clean_invoice.pdf"
    _draw_clean_pdf(
        clean_path,
        vendor_name="Apex Municipal Supplies Ltd",
        vendor_addr="42 Civic Way, Manchester, M1 4BT",
        vendor_email="billing@apexmunicipal.example.co.uk",
        vendor_phone="+44 161 555 0192",
        vat_no="GB847291044",
        inv_no="INV-2026-1042",
        inv_date="2026-11-10",
        due_date="2026-12-10",
        po_no="PO-CC-8821",
        items=[
            ("A4 Recycled Copier Paper (Box)", "20", "22.50", "450.00"),
            ("Ergonomic Desk Chairs", "5", "160.00", "800.00"),
            ("Council Stationery Pack", "4", "50.00", "200.00"),
        ],
        subtotal="1450.00",
        tax="290.00",
        grand_total="1740.00",
    )

    scanned_path = out_dir / "scanned_invoice.pdf"
    _create_scanned_pdf_from_image(scanned_path)

    messy_path = out_dir / "messy_invoice.png"
    _create_messy_png(messy_path)

    dup_path = out_dir / "duplicate_invoice.pdf"
    _draw_clean_pdf(
        dup_path,
        vendor_name="Apex Municipal Supplies Ltd",
        vendor_addr="42 Civic Way, Manchester, M1 4BT",
        vendor_email="billing@apexmunicipal.example.co.uk",
        vendor_phone="+44 161 555 0192",
        vat_no="GB847291044",
        inv_no="INV-2026-1042",
        inv_date="2026-11-10",
        due_date="2026-12-10",
        po_no="PO-CC-8821",
        items=[
            ("A4 Recycled Copier Paper (Box)", "20", "22.50", "450.00"),
            ("Ergonomic Desk Chairs", "5", "160.00", "800.00"),
            ("Council Stationery Pack", "4", "50.00", "200.00"),
        ],
        subtotal="1450.00",
        tax="290.00",
        grand_total="1740.00",
        payment_terms="Net 30 Days (Re-submitted copy)",
    )

    inconsistent_path = out_dir / "inconsistent_invoice.pdf"
    _draw_clean_pdf(
        inconsistent_path,
        vendor_name="Harbour IT Solutions Ltd",
        vendor_addr="88 Pier Road, Southampton, SO14 3QX",
        vendor_email="finance@harbourit.example.co.uk",
        vendor_phone="+44 23 8055 0144",
        vat_no="GB912340555",
        inv_no="HIS-2026-419",
        inv_date="2026-11-20",
        due_date="2026-12-20",
        po_no="PO-CC-9102",
        items=[
            ("Annual Firewall License", "1", "600.00", "600.00"),
            ("On-site Network Audit", "2", "200.00", "400.00"),
        ],
        subtotal="1000.00",
        tax="200.00",
        grand_total="1550.00",  # Deliberate 350.00 mismatch!
    )

    return {
        "clean": clean_path,
        "scanned": scanned_path,
        "messy": messy_path,
        "duplicate": dup_path,
        "inconsistent": inconsistent_path,
    }


if __name__ == "__main__":
    generated = generate_all_sample_invoices()
    for k, p in generated.items():
        print(f"{k}: {p} ({p.stat().st_size} bytes)")
