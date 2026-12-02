from io import BytesIO

from docx import Document
from openpyxl import Workbook


def word_sample(text=None):
    document = Document()
    if text:
        document.add_paragraph(text)
    table = document.add_table(rows=2, cols=2)
    for row, values in zip(table.rows, [("部門", "營收"), ("北區", "1200")]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def excel_sample():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "銷售"
    sheet.append(["部門", "營收"])
    sheet.append(["北區", 1200])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def pdf_sample():
    """Create a two-row, two-column PDF table with a text layer."""
    commands = (
        b"50 600 200 40 re S 50 620 m 250 620 l S 150 600 m 150 640 l S\n"
        b"BT /F1 10 Tf 60 627 Td (Region) Tj 100 0 Td (Revenue) Tj ET\n"
        b"BT /F1 10 Tf 60 607 Td (North) Tj 100 0 Td (1200) Tj ET\n"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
        b" /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(commands) + commands + b"endstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n" % index + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    return bytes(pdf)


def word_text_sample(text):
    document = Document()
    lines = text.splitlines()
    document.add_paragraph(lines[0], style="Title")
    for line in lines[1:]:
        document.add_paragraph(line)
    output = BytesIO()
    document.save(output)
    return output.getvalue()
