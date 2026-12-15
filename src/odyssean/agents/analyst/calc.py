"""Safe arithmetic for the `calc` tool: no eval, no names, no calls (FR-42, FR-43).

Grammar: expr = term (('+'|'-') term)*; term = unary (('*'|'/') unary)*; unary = '-' unary |
atom '%'?; atom = REF | CONSTANT | '(' expr ')'. A reference names a tool-returned number. The
only literals are 1, 100 and 1000 (percent and ratio scaling), so a number cannot be invented in
an expression. `x%` means x / 100. Arithmetic is `Decimal` at 40 digits, never float.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Context, Decimal, DivisionByZero, InvalidOperation, Overflow
from typing import Final

MAX_EXPRESSION_CHARS: Final = 200
MAX_DEPTH: Final = 12
ALLOWED_CONSTANTS: Final = frozenset({Decimal(1), Decimal(100), Decimal(1000)})
PRECISION: Final = 40
_TOKEN: Final = re.compile(
    r"\s*(?:(?P<ref>[rdc]_[A-Za-z0-9]+(?:\.[a-z]+)?)|(?P<num>\d+(?:\.\d+)?)|(?P<op>[-+*/()%]))"
)
_CONTEXT: Final = Context(prec=PRECISION, traps=[InvalidOperation, DivisionByZero, Overflow])


class CalcError(ValueError):
    """The expression is not safe arithmetic over tool-returned values."""


def _tokenize(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    stripped = text.rstrip()
    while position < len(stripped):
        match = _TOKEN.match(stripped, position)
        if match is None:
            raise CalcError(f"unexpected character at {position}")
        kind = match.lastgroup or ""
        tokens.append((kind, match.group(kind)))
        position = match.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]], values: Mapping[str, Decimal]) -> None:
        self.tokens, self.values, self.index, self.depth = tokens, values, 0, 0
        self.refs_used = 0

    def _peek(self) -> str | None:
        return self.tokens[self.index][1] if self.index < len(self.tokens) else None

    def _take(self) -> tuple[str, str]:
        token = self.tokens[self.index]
        self.index += 1
        return token

    def parse(self) -> Decimal:
        result = self._expr()
        if self.index != len(self.tokens):
            raise CalcError("unexpected trailing input")
        if self.refs_used == 0:
            raise CalcError("an expression must use at least one referenced value")
        return result

    def _expr(self) -> Decimal:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise CalcError("expression is nested too deeply")
        left = self._term()
        while self._peek() in ("+", "-"):
            op = self._take()[1]
            right = self._term()
            left = _CONTEXT.add(left, right) if op == "+" else _CONTEXT.subtract(left, right)
        self.depth -= 1
        return left

    def _term(self) -> Decimal:
        left = self._unary()
        while self._peek() in ("*", "/"):
            op = self._take()[1]
            right = self._unary()
            left = _CONTEXT.multiply(left, right) if op == "*" else _CONTEXT.divide(left, right)
        return left

    def _unary(self) -> Decimal:
        if self._peek() == "-":
            self._take()
            return _CONTEXT.minus(self._unary())
        value = self._atom()
        if self._peek() == "%":
            self._take()
            return _CONTEXT.divide(value, Decimal(100))
        return value

    def _atom(self) -> Decimal:
        if self.index >= len(self.tokens):
            raise CalcError("expression ended early")
        kind, text = self._take()
        if kind == "ref":
            if text not in self.values:
                raise CalcError(f"unknown reference {text!r}")
            self.refs_used += 1
            return self.values[text]
        if kind == "num":
            number = Decimal(text)
            if number not in ALLOWED_CONSTANTS:
                raise CalcError("only the constants 1, 100 and 1000 may appear in an expression")
            return number
        if text == "(":
            inner = self._expr()
            if self._peek() != ")":
                raise CalcError("missing closing parenthesis")
            self._take()
            return inner
        raise CalcError(f"unexpected {text!r}")


def evaluate(expression: str, values: Mapping[str, Decimal]) -> Decimal:
    """The exact value of `expression`; raises `CalcError` for anything else."""
    if not expression.strip() or len(expression) > MAX_EXPRESSION_CHARS:
        raise CalcError("expression is empty or too long")
    try:
        return _Parser(_tokenize(expression), values).parse()
    except (DivisionByZero, InvalidOperation, Overflow) as exc:
        raise CalcError("arithmetic error (division by zero or overflow)") from exc
