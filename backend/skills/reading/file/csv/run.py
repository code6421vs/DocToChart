from reader_data import add_table

import csv

def run(request):
    tables = []
    with open(request["path"], encoding="utf-8-sig", newline="") as file:
        add_table(tables, list(csv.reader(file)), "CSV 表頭與資料列")
    return dict(tables=tables, text=[], warnings=[])
