"""Saved metric formulas (SPEC-23 row 3): the parser, the units of what is added, and the SQL.

A formula has names, numbers, + - * / and brackets, and two operators for an earlier period:
`before(x)` is x a year earlier (the prior fiscal year, or the same quarter or half of it) and
`quarter_before(x)` is x in the previous quarter. They are compiled as joins on the prior_period
and previous_quarter macros, so growth and averages are formulas: `revenue / before(revenue) - 1`.
One earlier period only: `before()` inside `before()` is refused.

A name is a built-in metric, a saved metric confirmed before it, an account, or a confirmed measure
(SPEC-23 row 7: the sum of its operating figures over the items of the period, from
operating_figures_current; a measure not confirmed yet is E726); a name that is both
a metric and an account (revenue, pat, cfo) is the metric, which is the printed value. An account is
its current_facts value. A missing input or a zero divisor gives no value. The formula is computed
in DOUBLE and rounded once: rupees to 2 places, the other units to 6.

Units: adding or subtracting two operands of different units (rupees and days) is refused (E506);
a number goes with any unit. Multiplying or dividing by a number keeps the unit; any other product
or quotient is its own kind, which may be stated as any unit but not added to an operand with a
unit other than a ratio (`cfo / revenue + cfo` is refused). `ratio` and `times` are one kind (a
times ratio prints "2.35x", a ratio as a percentage). A measure is a quantity in its unit of
measure: it adds only to the same measure's unit, never to rupees, and is stated as `quantity`;
rupees over a quantity is a product or quotient, stated as `per_unit`.
"""

import re
from dataclasses import dataclass, field

from fin.audit.errors import MeasureUnknown, SavedMetricInvalid

UNITS = ("ratio", "times", "rupees", "days", "count", "quantity", "per_unit")
PERIODS = ("annual", "quarter", "all")
SAME = "same"
SHIFTS = {"before": "year-1", "quarter_before": "quarter-1"}
ALIASES = {SAME: ("w", "a", "o"), "year-1": ("wy", "ay", "oy"), "quarter-1": ("wq", "aq", "oq")}
QUANTITY = "quantity:"
JOINS = {"year-1": "prior_period", "quarter-1": "previous_quarter"}
_KIND = {"times": "ratio", "rupees_per_share": "rupees per share"}
_TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|([a-z_][a-z0-9_]*)|(\S))")
_OPERATORS = frozenset("+-*/()")
DERIVED = "a product or quotient"


@dataclass(frozen=True)
class Builtin:
    periods: str
    unit: str


@dataclass(frozen=True)
class Compiled:
    """A formula as SQL over metrics_wide (`w`, a year earlier `wy`, a quarter earlier `wq`)
    the account values (`a`, `ay`, `aq`) and the measures (`o`, `oy`, `oq`). `operands` are
    (name, kind, shift)."""

    sql: str
    periods: str
    uses: tuple[str, ...]
    operands: frozenset[tuple[str, str, str]]
    formula: str
    unit: str


@dataclass
class Catalogue:
    metrics: dict[str, Builtin]
    accounts: dict[str, str]
    saved: dict[str, Compiled] = field(default_factory=dict)
    measures: dict[str, str] = field(default_factory=dict)
    unconfirmed: frozenset[str] = frozenset()

    def fresh(self) -> "Catalogue":
        """The same built-in metrics, accounts and measures, no saved metrics yet."""
        return Catalogue(self.metrics, self.accounts, measures=self.measures,
                         unconfirmed=self.unconfirmed)  # fmt: skip


def invalid(formula: str, why: str) -> SavedMetricInvalid:
    return SavedMetricInvalid(f"the formula {formula!r} cannot be used: {why}. Nothing saved")


def kind(unit: str | None) -> str | None:
    """What can be added to what: ratio and times are one kind."""
    return None if unit is None else _KIND.get(unit, unit)


def _base(unit: str) -> str | None:
    """The unit a formula's result may be stated as: a quantity of any unit of measure is
    `quantity`."""
    return "quantity" if unit.startswith(QUANTITY) else kind(unit)


def _clash(unit: str | None, other: str | None) -> bool:
    """True when two operands of these units cannot be added: different kinds, where a product or
    quotient goes with another one or a ratio (both have no unit of money, days or count)."""
    if unit is None or other is None or kind(unit) == kind(other):
        return False
    return not {kind(unit), kind(other)} <= {DERIVED, "ratio"}


def tokens(formula: str) -> list[str]:
    found, position, text = [], 0, formula.strip()
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            raise invalid(formula, f"unreadable at {text[position:]!r}")
        token = match.group(match.lastindex or 0)
        if match.lastindex == 3 and token not in _OPERATORS:
            raise invalid(
                formula,
                f"{token!r} is not allowed (use names, numbers, + - * /, () and before())",
            )
        found.append(token)
        position = match.end()
    return found


def names(formula: str) -> set[str]:
    """The names a formula uses (no check that they exist)."""
    return {t for t in tokens(formula) if t[0].isalpha() or t[0] == "_"}


def _rounded(expression: str, unit: str) -> str:
    places = 2 if unit == "rupees" else 6
    return f"CAST(round({expression}, {places}) AS DECIMAL(38, 6))"


Part = tuple[str, str | None]


class _Parser:
    """expr := term (+|- term)*; term := factor (*|/ factor)*; factor := -factor | (expr) |
    before(expr) | quarter_before(expr) | number | name."""

    def __init__(self, formula: str, catalogue: Catalogue, shift: str = SAME) -> None:
        self.formula, self.catalogue, self.shift = formula, catalogue, shift
        self.tokens, self.i = tokens(formula), 0
        self.operands: set[tuple[str, str, str]] = set()
        self.uses: list[str] = []
        self.annual = False
        self.quarter = shift == "quarter-1"

    def peek(self, ahead: int = 0) -> str | None:
        at = self.i + ahead
        return self.tokens[at] if at < len(self.tokens) else None

    def take(self) -> str | None:
        token = self.peek()
        self.i += 1
        return token

    def expr(self) -> Part:
        left, unit = self.term()
        while self.peek() in ("+", "-"):
            operator = self.take()
            right, other = self.term()
            if _clash(unit, other):
                raise invalid(self.formula, f"it adds or subtracts {unit} and {other}")
            left, unit = f"({left} {operator} {right})", unit or other
        return left, unit

    def term(self) -> Part:
        left, unit = self.factor()
        while self.peek() in ("*", "/"):
            operator, (right, other) = self.take(), self.factor()
            left = f"({left} * {right})" if operator == "*" else f"({left} / nullif({right}, 0))"
            if other is None:
                continue
            unit = other if operator == "*" and unit is None else DERIVED
        return left, unit

    def factor(self) -> Part:
        part = self.take()
        if part is None:
            raise invalid(self.formula, "it ends too early")
        if part == "-":
            inner, unit = self.factor()
            return f"(-{inner})", unit
        if part == "(":
            return self.closed(self.expr())
        if part[0].isdigit():
            return f"CAST({part} AS DOUBLE)", None
        if part in _OPERATORS:
            raise invalid(self.formula, f"{part!r} where a name or number should be")
        if part in SHIFTS and self.peek() == "(":
            return self.earlier(part)
        return self.name(part)

    def closed(self, inner: Part) -> Part:
        if self.take() != ")":
            raise invalid(self.formula, "a bracket is not closed")
        return inner

    def earlier(self, operator: str) -> Part:
        if self.shift != SAME:
            raise invalid(self.formula, f"{operator}() inside before() or quarter_before()")
        self.take()
        self.shift = SHIFTS[operator]
        self.quarter |= operator == "quarter_before"
        inner = self.closed(self.expr())
        self.shift = SAME
        return inner

    def name(self, token: str) -> Part:
        catalogue = self.catalogue
        if token in catalogue.saved:
            return self.saved(token, catalogue.saved[token])
        if token in catalogue.metrics:
            builtin = catalogue.metrics[token]
            self.operands.add((token, "metric", self.shift))
            self.annual |= builtin.periods == "annual"
            self.quarter |= builtin.periods == "quarter"
            return f'CAST({ALIASES[self.shift][0]}."{token}" AS DOUBLE)', builtin.unit
        if token in catalogue.accounts:
            self.operands.add((token, "account", self.shift))
            return f'CAST({ALIASES[self.shift][1]}."{token}" AS DOUBLE)', catalogue.accounts[token]
        if token in catalogue.measures:
            self.operands.add((token, "measure", self.shift))
            unit = QUANTITY + catalogue.measures[token]
            return f'CAST({ALIASES[self.shift][2]}."{token}" AS DOUBLE)', unit
        if token in catalogue.unconfirmed:
            raise MeasureUnknown(
                f"the formula {self.formula!r} names {token}, a measure not confirmed yet; "
                "the user confirms it first (`fin measure confirm`). Nothing saved"
            )
        raise invalid(
            self.formula,
            f"{token} is not an account or a metric (`uv run fin map accounts`, "
            "`SELECT metric FROM metric_definitions`)",
        )

    def saved(self, token: str, saved: Compiled) -> Part:
        self.uses.append(token)
        self.annual |= saved.periods == "annual"
        self.quarter |= saved.periods == "quarter"
        if self.shift == SAME:
            self.operands |= saved.operands
            return f"CAST({saved.sql} AS DOUBLE)", saved.unit
        if any(shift != SAME for _, _, shift in saved.operands):
            raise invalid(self.formula, f"{token} already uses an earlier period")
        inner = _Parser(saved.formula, self.catalogue, self.shift)
        expression, _ = inner.expr()
        self.operands |= inner.operands
        return f"CAST({_rounded(expression, saved.unit)} AS DOUBLE)", saved.unit


def _periods(parser: _Parser, formula: str, asked: str | None) -> str:
    if parser.annual and parser.quarter:
        raise invalid(
            formula, "it mixes annual-only and quarter-only inputs, so no period has a value"
        )
    natural = "all"
    if parser.annual:
        natural = "annual"
    elif parser.quarter:
        natural = "quarter"
    if asked not in (None, "all", natural) and natural != "all":
        raise invalid(
            formula, f"it has a value for {natural} periods only; use --periods {natural}"
        )
    return natural if asked in (None, "all") else asked


def compile_formula(
    formula: str, unit: str, catalogue: Catalogue, periods: str | None = None
) -> Compiled:
    """The SQL of `formula` (E506 when it does not parse, names something unknown, adds two
    units, or gives another unit than `unit`)."""
    parser = _Parser(formula, catalogue)
    expression, found = parser.expr()
    if parser.peek() is not None:
        raise invalid(formula, f"unexpected {parser.peek()!r}")
    if found not in (None, DERIVED) and _base(found) != kind(unit):
        raise invalid(formula, f"it gives {found}, not {unit}")
    return Compiled(
        sql=_rounded(expression, unit),
        periods=_periods(parser, formula, periods),
        uses=tuple(dict.fromkeys(parser.uses)),
        operands=frozenset(parser.operands),
        formula=formula,
        unit=unit,
    )


def _joins(compiled: dict[str, Compiled]) -> list[str]:
    used = {(kind, shift) for c in compiled.values() for _, kind, shift in c.operands}
    joins = []
    for shift, (metrics, accounts, measures) in ALIASES.items():
        on = "w.period" if shift == SAME else f"{JOINS[shift]}(w.period)"
        if ("measure", shift) in used:
            joins.append(
                f"LEFT JOIN o AS {measures} ON {measures}.period = {on} "
                f"AND {measures}.scope = w.scope"
            )
        if shift != SAME and ("metric", shift) in used:
            joins.append(
                f"LEFT JOIN metrics_wide {metrics} ON {metrics}.period = {on} "
                f"AND {metrics}.scope = w.scope"
            )
        if ("account", shift) in used:
            joins.append(
                f"LEFT JOIN a AS {accounts} ON {accounts}.period = {on} "
                f"AND {accounts}.scope = w.scope"
            )
    return joins


def view_sql(compiled: dict[str, Compiled]) -> str:
    """saved_metrics_wide: metrics_wide plus one column per confirmed saved metric."""
    head = "CREATE OR REPLACE VIEW saved_metrics_wide AS "
    if not compiled:
        return head + "SELECT * FROM metrics_wide"
    columns = ", ".join(f'{c.sql} AS "{name}"' for name, c in compiled.items())
    operands = (o for c in compiled.values() for o in c.operands)
    used = {(n, kind) for n, kind, _ in operands}
    body = " ".join([f"SELECT w.*, {columns} FROM metrics_wide w", *_joins(compiled)])
    ctes = []
    for alias, kind_, table, key, total in (
        ("a", "account", "current_facts", "account", "max"),
        ("o", "measure", "operating_figures_current", "measure", "sum"),
    ):
        found = sorted(n for n, k in used if k == kind_)
        if found:
            pivot = ", ".join(
                f"{total}(value) FILTER (WHERE {key} = '{n}') AS \"{n}\"" for n in found
            )
            ctes.append(
                f"{alias} AS (SELECT period, scope, {pivot} FROM {table} GROUP BY period, scope)"
            )
    return f"{head}WITH {', '.join(ctes)} {body}" if ctes else head + body
