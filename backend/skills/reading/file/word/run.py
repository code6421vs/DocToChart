from reader_data import add_table

from docx import Document

def run(request):
    document = Document(request["path"])
    tables = []
    for i, table in enumerate(document.tables, 1):
        add_table(tables, [[cell.text for cell in row.cells] for row in table.rows], f"Word 表格 {i}")
    return dict(tables=tables, text=[{"source": f"Word 段落 {i}", "text": p.text}
                for i, p in enumerate(document.paragraphs, 1) if p.text], warnings=[])
