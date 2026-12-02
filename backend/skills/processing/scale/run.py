from arithmetic import calculate, number_for_output

def run(request):
    document = request["document"]
    name = request["parameters"]["column"]
    factor = request["parameters"]["factor"]
    found = False
    for table in document["tables"]:
        if name not in table["columns"]:
            continue
        found = True
        position = table["columns"].index(name)
        for row in table["rows"]:
            if type(row[position]) in (int, float):
                row[position] = number_for_output(calculate("*", row[position], factor))
    if not found:
        raise ValueError(f"找不到欄位 {name}")
    return document
