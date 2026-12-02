from reader_data import add_table

import pdfplumber

def run(request):
    tables, text, warnings = [], [], []
    with pdfplumber.open(request["path"]) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            content = page.extract_text()
            if content:
                text.append({"source": f"PDF 第 {i} 頁", "text": content})
            else:
                warnings.append(f"第 {i} 頁無文字層，可能需要 OCR")
            for j, rows in enumerate(page.extract_tables(), 1):
                add_table(tables, rows, f"PDF 第 {i} 頁／表格 {j}")
    return dict(tables=tables, text=text, warnings=warnings)
