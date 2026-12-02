"""Prepare grouped chart data after the user selects an analysis goal."""
import re
from collections import defaultdict

from arithmetic import calculate, number_for_output, total

GROUPED_KINDS = {"trend", "comparison", "composition"}
OPERATIONS = {
    "sum": total,
    "mean": lambda values: calculate("/", total(values), len(values)),
    "count": len,
    "min": min,
    "max": max,
}


def chart_groups(pairs, kind, operation, already_grouped=False):
    if kind == "composition" and operation not in {"sum", "count"}:
        return {}
    groups = defaultdict(list)
    for key, value in pairs:
        if any(part is None or part == "" for part in key):
            continue
        if kind == "composition" and operation == "sum" and value < 0:
            return {}
        if kind == "trend" and not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?(T.*)?", str(key[0])):
            return {}
        if already_grouped and (key in groups or operation != "sum"):
            return {}
        groups[key].append(value)
    if kind in {"trend", "composition"} and len(groups) < 2:
        return {}
    if kind == "composition" and operation == "sum" and not any(
            value > 0 for values in groups.values() for value in values):
        return {}
    return groups


def prepare_points(groups, kind, operation, already_grouped=False):
    points = []
    labels = set()
    for key, values in groups.items():
        label = "／".join(map(str, key))
        while label in labels:
            label += "（另一組）"
        labels.add(label)
        result = values[0] if already_grouped else OPERATIONS[operation](values)
        points.append((label, number_for_output(result)))
    return sorted(points) if kind == "trend" else points
