"""Deterministic arithmetic shared by the workflow and extension workers."""
from decimal import Decimal
from math import isfinite
from operator import add, mul, sub, truediv

OPERATORS = {"+": add, "-": sub, "*": mul, "/": truediv}


def decimal_number(value):
    if type(value) not in (int, float, Decimal):
        raise TypeError("a numeric operand is required")
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("operands must be finite")
    return number


def calculate(operator, left, right):
    return OPERATORS[operator](decimal_number(left), decimal_number(right))


def total(values):
    return sum((decimal_number(value) for value in values), Decimal(0))


def number_for_output(value):
    result = float(value)
    if not isfinite(result):
        raise ValueError("result is outside the supported numeric range")
    return result
