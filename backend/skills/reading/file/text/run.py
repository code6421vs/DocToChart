from pathlib import Path


def run(request):
    path = Path(request["path"])
    try:
        content = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        content = path.read_text(encoding="utf-16")
    blocks = [{"source": f"文字第 {index} 行", "text": line}
              for index, line in enumerate(content.splitlines(), 1) if line.strip()]
    return {"tables": [], "text": blocks, "warnings": []}
