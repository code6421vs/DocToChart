import json
import re
import unicodedata
from decimal import Decimal

from pydantic import BaseModel


class Evidence(BaseModel):
    block: int
    quote: str


class ExtractedRow(BaseModel):
    values: list[str | int | float | bool | None]
    evidence: list[Evidence]


class ExtractedTable(BaseModel):
    title: str
    columns: list[str]
    rows: list[ExtractedRow]


class Extraction(BaseModel):
    tables: list[ExtractedTable]


def source_blocks(document):
    blocks = []

    def append(kind, source, text, **metadata):
        blocks.append({"id": len(blocks), "kind": kind, "source": source, "text": text, **metadata})
    for block in document.get("text", []):
        text = block.get("text", "").strip()
        if text:
            append("text", block["source"], text)
    for table_index, table in enumerate(document.get("tables", [])):
        if table.get("evidence"):
            continue
        title = table["source"]
        append("table_header", title, json.dumps(table["columns"], ensure_ascii=False), table=table_index)
        for index, row in enumerate(table["rows"], 1):
            append("table_row", f"{title}／資料列 {index}",
                   json.dumps(row, ensure_ascii=False), table=table_index)
    return blocks


def validated_tables(extraction, blocks):
    tables = []
    for candidate in extraction.tables[:10]:
        columns = [name.strip() for name in candidate.columns]
        if not 1 <= len(columns) <= 30 or not all(columns) or len(set(columns)) != len(columns):
            continue
        rows, references = [], []
        for row in candidate.rows[:200]:
            if len(row.values) != len(columns) or not row.evidence:
                continue
            citations = []
            for reference in row.evidence:
                if not 0 <= reference.block < len(blocks):
                    break
                block = blocks[reference.block]
                quote = reference.quote.strip()
                if not quote or quote not in block["text"]:
                    break
                citations.append({"source": block["source"], "quote": quote})
            else:
                numbers = set()
                for citation in citations:
                    text = unicodedata.normalize("NFKC", citation["quote"])
                    numbers.update(Decimal(value.replace(",", "")) for value in re.findall(
                        r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?", text))
                metrics = [value for value in row.values if type(value) in (int, float)]
                if metrics and all(Decimal(str(value)) in numbers for value in metrics):
                    rows.append(row.values)
                    references.append(citations)
        if rows:
            sources = dict.fromkeys(ref["source"] for row in references for ref in row)
            tables.append({"source": candidate.title.strip() or "資料擷取", "columns": columns,
                           "rows": rows, "evidence": references, "origin": list(sources)})
    return tables
