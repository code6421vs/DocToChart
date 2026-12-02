from reader_data import add_table

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

def run(request):
    tables, warnings = [], []
    workbook = load_workbook(request["path"], read_only=True, data_only=True)
    formulas = load_workbook(request["path"], read_only=True, data_only=False)
    try:
        for sheet in workbook:
            rows = list(sheet.values)
            for i, row in enumerate(formulas[sheet.title].iter_rows()):
                for j, cell in enumerate(row):
                    if cell.data_type == "f" and rows[i][j] is None:
                        warnings.append(f"{sheet.title}!{cell.coordinate} 缺少公式快取")
            add_table(tables, rows, f"{sheet.title}!A1:{get_column_letter(sheet.max_column)}{sheet.max_row}")
    finally:
        workbook.close()
        formulas.close()
    return dict(tables=tables, text=[], warnings=warnings)
