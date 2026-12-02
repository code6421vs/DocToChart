import importlib.util
import json
import sys

entry, request, output = sys.argv[1:]
spec = importlib.util.spec_from_file_location("extension", entry)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
with open(request, encoding="utf-8") as source:
    result = module.run(json.load(source))
with open(output, "w", encoding="utf-8") as destination:
    json.dump(result, destination, ensure_ascii=False, allow_nan=False)
