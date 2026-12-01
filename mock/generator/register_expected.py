"""Its part of mock/EXPECTED.md: the register analyses of SPEC-22 items 1, 3, 6, 7 and 9 on the
data room's sales register and on `extra/registers_customer_cases.xlsx`. No file of its own: every
figure is computed here from the register rows the workbooks hold, by the rules of the spec, so a
reader can check each one by hand:

- a sales line belongs to the period of its invoice date (the stub is 1 Apr to 30 Sep 2025; a line
  invoiced after the stub belongs to no period);
- by half (item 6, revenue_timing = service_days, fin's default): each line's amount is spread over
  its service days, and a half's share is the amount times the half's days over the line's days,
  rounded to paise once on the running total (only the billed-ahead renewal spans two halves);
- retention (item 3) compares each unit's revenue with the prior year's; a size band is the band of
  the prior year's revenue (the current year's for a new unit), with fin's default size_bands;
- a share or a growth is rounded half up to six places (fin's `div6`)."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from math import floor

from mock.generator import books as b
from mock.generator import customers_extra as cx
from mock.generator import data as d
from mock.generator.sources import Sheet, registers

BANDS = (1_000_000, 10_000_000, 50_000_000)  # fin's default size_bands
CENT = Fraction(1, 100)


@dataclass(frozen=True)
class Line:
    customer: str
    location: str
    billed: date
    product: str
    start: date
    end: date
    amount: Decimal
    number: str

    @property
    def period(self) -> str | None:
        return next((p for p, (s, e) in d.PERIODS.items() if s <= self.billed <= e), None)


def _day(x: datetime) -> date:
    return x.date()


def lines(sheets: list[Sheet]) -> list[Line]:
    """The Sales Register's invoice lines (its header and Total row left out)."""
    rows = sheets[0].rows[1:]
    return [
        Line(r[3], r[4] or "", _day(r[8]), r[10], _day(r[11]), _day(r[12]), Decimal(r[18]), r[5])
        for r in rows
        if r[0] != "Total"
    ]


def data_room() -> list[Line]:
    return lines(registers(b.build()))


def customer_cases() -> list[Line]:
    return lines(cx.sheet(b.build()))


def div6(n: Fraction | Decimal | int, den: Fraction | Decimal | int) -> Decimal | None:
    """n / den rounded half away from zero to six places; None for a zero divisor."""
    if den == 0:
        return None
    x = Fraction(n) / Fraction(den) * 1_000_000
    r = floor(abs(x) + Fraction(1, 2)) * (1 if x >= 0 else -1)
    return Decimal(r) / Decimal(1_000_000)


def _money(x: Fraction) -> Decimal:
    return Decimal(x.numerator) / Decimal(x.denominator)


# --- by half (item 6) ---


def half_of(day: date) -> tuple[str, int]:
    fy = day.year + (1 if day.month >= 4 else 0)
    return f"FY{fy % 100:02d}", 1 if 4 <= day.month <= 9 else 2


def _half_end(period: str, half: int) -> date:
    year = 2000 + int(period[2:]) - 1
    return date(year, 9, 30) if half == 1 else date(year + 1, 3, 31)


def recognised(rows: list[Line]) -> dict[tuple[str, int], Decimal]:
    """(period, half) -> revenue recognised by service day, in the engagement's halves: the annual
    periods and the stub's half."""
    out: dict[tuple[str, int], Fraction] = defaultdict(Fraction)
    for line in rows:
        days: dict[tuple[str, int], int] = defaultdict(int)
        day = line.start
        while day <= line.end:
            days[half_of(day)] += 1
            day += timedelta(days=1)
        total, done, before = sum(days.values()), 0, Fraction(0)
        for key, n in sorted(days.items()):
            done += n
            upto = Fraction(line.amount) * done / total
            upto = floor(upto / CENT + Fraction(1, 2)) * CENT
            out[key] += upto - before
            before = upto
    stub_end = d.PERIODS[d.STUB][1]
    return {
        k: _money(v)
        for k, v in sorted(out.items())
        if k[0] in d.ANNUAL or (k[0] == d.STUB[:4] and _half_end(*k) <= stub_end)
    }


def halves(rows: list[Line]) -> list[tuple[str, Decimal, Decimal | None, Decimal | None]]:
    """(label, revenue, prior half's revenue, growth) per half."""
    found = recognised(rows)
    out = []
    for (period, half), revenue in found.items():
        prior = found.get((f"FY{int(period[2:]) - 1:02d}", half))
        growth = div6(revenue - prior, prior) if prior else None
        out.append((f"{period}-H{half}", revenue, prior, growth))
    return out


def invoiced(rows: list[Line]) -> dict[str, Decimal]:
    """Annual period -> revenue by invoice period."""
    out: dict[str, Decimal] = defaultdict(Decimal)
    for line in rows:
        if line.period in d.ANNUAL:
            out[line.period] += line.amount
    return dict(out)


def halves_vs_year(rows: list[Line]) -> dict[str, Decimal]:
    """Annual period -> its two halves less its revenue by invoice period."""
    found = recognised(rows)
    return {p: found[(p, 1)] + found[(p, 2)] - v for p, v in invoiced(rows).items()}


def stub_vs_prior(rows: list[Line]) -> tuple[Decimal, Decimal, Decimal | None]:
    """The stub's months against the same months a year before: (stub, prior, growth)."""
    found = recognised(rows)
    stub, prior = found[(d.STUB[:4], 1)], found[("FY25", 1)]
    return stub, prior, div6(stub - prior, prior)


# --- per customer, by invoice period ---


def by_customer(rows: list[Line]) -> dict[str, dict[str, Decimal]]:
    """Annual period -> customer -> revenue."""
    out: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for line in rows:
        if line.period in d.ANNUAL:
            out[line.period][line.customer] += line.amount
    return {p: dict(c) for p, c in out.items()}


def band(x: Decimal) -> str:
    """The size band of a revenue, as fin labels it."""
    n = sum(1 for limit in BANDS if limit <= x)
    if n == 0:
        return f"below {BANDS[0]}"
    if n == len(BANDS):
        return f"{BANDS[-1]} and above"
    return f"{BANDS[n - 1]} to below {BANDS[n]}"


def _prior(period: str) -> str:
    return f"FY{int(period[2:]) - 1:02d}"


FIGURES = ("prior_units", "prior_revenue", "retained_units", "retained_revenue", "lost_units",
           "lost_revenue", "expansion", "contraction", "new_units", "new_revenue")  # fmt: skip


def _units(rows: list[Line], period: str, basis: str) -> dict[tuple[str, str], list[Decimal]]:
    """(slice, customer) -> [prior year's revenue, this year's]: product_line slices by product;
    size_band slices each customer by its prior year's revenue (this year's when new)."""
    units: dict[tuple[str, str], list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for line in rows:
        if line.period in (period, _prior(period)):
            product = line.product if basis == "product_line" else ""
            units[(product, line.customer)][line.period == period] += line.amount
    if basis == "product_line":
        return dict(units)
    return {
        (band(prev if prev > 0 else cur), c): [prev, cur] for (_, c), (prev, cur) in units.items()
    }


def retention(rows: list[Line], period: str, basis: str) -> dict[str, dict[str, object]]:
    """Slice -> the retention figures of one period on basis product_line or size_band."""
    out: dict[str, dict[str, object]] = {}
    for (slice_, _), (prev, cur) in sorted(_units(rows, period, basis).items()):
        f = out.setdefault(slice_, dict.fromkeys(FIGURES, 0))
        if prev > 0:
            f["prior_units"] += 1
            f["prior_revenue"] += prev
        if prev > 0 and cur > 0:
            f["retained_units"] += 1
            f["retained_revenue"] += cur
            f["expansion"] += max(cur - prev, 0)
            f["contraction"] += max(prev - cur, 0)
        elif prev > 0:
            f["lost_units"] += 1
            f["lost_revenue"] += prev
        elif cur > 0:
            f["new_units"] += 1
            f["new_revenue"] += cur
    for f in out.values():
        f["net_retention"] = div6(f["retained_revenue"], f["prior_revenue"])
    return out


# --- concentration, the top customer trail and the customer profile (items 7 and 9) ---


def ranked(rows: list[Line]) -> dict[str, list[tuple[str, Decimal]]]:
    """Annual period -> its customers by revenue, largest first."""
    return {p: sorted(c.items(), key=lambda x: -x[1]) for p, c in by_customer(rows).items()}


def concentration(rows: list[Line]) -> dict[str, dict[str, Decimal | int]]:
    """Annual period -> customers, revenue and the top 1, 5, 10, 20, 100 and 300 revenue."""
    out: dict[str, dict[str, Decimal | int]] = {}
    for period, top in ranked(rows).items():
        f: dict[str, Decimal | int] = {"customers": len(top), "revenue": sum(v for _, v in top)}
        for n in (1, 5, 10, 20, 100, 300):
            f[f"top{n}_revenue"] = sum(v for _, v in top[:n])
        out[period] = f
    return out


def trail(rows: list[Line]) -> dict[str, dict[str, tuple[int | None, str | None]]]:
    """Customer -> annual period -> (rank, mark): 'new' when billed this year and not the year
    before, 'lapsed' the other way; no mark in the first loaded year. top_customers is 10 and no
    year has more than 10 customers, so every customer is on the trail."""
    years = ranked(rows)
    ranks = {p: {c: n for n, (c, _) in enumerate(top, 1)} for p, top in years.items()}
    out: dict[str, dict[str, tuple[int | None, str | None]]] = defaultdict(dict)
    for customer in sorted({c for r in ranks.values() for c in r}):
        for period in d.ANNUAL:
            now, before = ranks[period].get(customer), ranks.get(_prior(period))
            mark = None
            if before is not None and now and customer not in before:
                mark = "new"
            elif before is not None and not now and customer in before:
                mark = "lapsed"
            out[customer][period] = (now, mark)
    return dict(out)


Bucket = tuple[str, str, int, Decimal]  # dimension, bucket, customers, revenue


def profile(rows: list[Line], period: str) -> list[Bucket]:
    """The customer profile of one annual period: size band, tenure (years billed among the loaded
    years up to this one), product lines, cross-sell and invoice location."""
    years = by_customer(rows)
    loaded = [p for p in d.ANNUAL if p <= period and p in years]
    customers = years[period]
    products: dict[str, set[str]] = defaultdict(set)
    where: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for line in rows:
        if line.period == period:
            products[line.customer].add(line.product)
            where[line.location or "not given"][line.customer] += line.amount
    out: list[Bucket] = []

    def add(dimension: str, key: Callable[[str, Decimal], str | None]) -> None:
        groups: dict[str, list[Decimal]] = defaultdict(list)
        for customer, revenue in customers.items():
            if (bucket := key(customer, revenue)) is not None:
                groups[bucket].append(revenue)
        out.extend((dimension, k, len(v), sum(v)) for k, v in sorted(groups.items()))

    def tenure(customer: str, _: Decimal) -> str:
        billed = sum(1 for p in loaded if customer in years[p])
        n = len(loaded)
        return f"billed every year ({billed} of {n})" if billed == n else f"{billed} of {n} years"

    def lines_of(customer: str, _: Decimal) -> str:
        n = len(products[customer])
        return f"{n} product line" + ("" if n == 1 else "s")

    add("size_band", lambda _, revenue: band(revenue))
    add("tenure", tenure)
    add("product_lines", lines_of)
    add("cross_sell", lambda c, _: "two or more product lines" if len(products[c]) >= 2 else None)
    out.extend(("location", k, len(v), sum(v.values())) for k, v in sorted(where.items()))
    return out


def _rs(x: Decimal | int | None) -> str:
    if x is None:
        return "n/a"
    text = f"{abs(x):,.2f}".removesuffix(".00")
    return text if x >= 0 else f"({text})"


def _share(x: Decimal | None) -> str:
    return "n/a" if x is None else f"{x:.6f}"


def _rows(header: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return out + ["| " + " | ".join(r) + " |" for r in rows] + [""]


def section() -> list[str]:
    """The register analyses' expected figures (`fin analytics corvane`, `fin sql`)."""
    room, cases = data_room(), customer_cases()
    stub, prior, growth = stub_vs_prior(room)
    out = [
        "## Register analyses: halves, retention slices, concentration, trail and profile "
        "(SPEC-22 items 1, 3, 6, 7 and 9)",
        "",
        "Load the data room's registers (`fin ingest corvane 01_company/billing/"
        "corvane_registers_fy23_to_fy26_h1.xlsx --kind registers`) on the engagement above, with "
        "no product classed and fin's default rules. Every figure below is computed by "
        "`mock/generator/register_expected.py` from the register rows: a line belongs to the "
        "period of its invoice date, and by half it is spread over its service days (only "
        "INV-2503-90, billed 25-Mar-2025 for 1-Apr-2025 to 31-Mar-2026, spans two halves: 183 "
        "of its 365 days fall in FY26-H1; INV-2511-01, dated 5-Nov-2025 by the swapped date, is in "
        "no period by invoice date but counts in FY26-H1 by its May 2025 service days). Shares and "
        "growth are rounded half up to six places.",
        "",
        "Revenue by half (`register_halves`, core, all classes; revenue_timing = service_days):",
        "",
        *_rows(
            ["Half", "Revenue", "Same half a year before", "Growth"],
            [[label, _rs(r), _rs(p), _share(g)] for label, r, p, g in halves(room)],
        ),
        "Halves against the year (`halves_vs_year`, halves less revenue by invoice period): "
        + ", ".join(f"{p} {_rs(v)}" for p, v in halves_vs_year(room).items())
        + " (FY25: the renewal billed ahead is recognised in FY26).",
        "",
        f"The stub against the same months a year before (`stub_vs_prior`, core): Apr to Sep "
        f"2025 {_rs(stub)} against Apr to Sep 2024 {_rs(prior)}, growth {_share(growth)}, "
        "comparable (the register covers every month), basis unaudited.",
        "",
        "Retention slices (`retention_by_basis`, FY25 against FY24):",
        "",
    ]
    table = []
    for basis in ("product_line", "size_band"):
        for slice_, f in retention(room, "FY25", basis).items():
            table.append([basis, slice_, str(f["prior_units"]), _rs(f["prior_revenue"]),
                          str(f["retained_units"]), _rs(f["retained_revenue"]),
                          str(f["lost_units"]), str(f["new_units"]), _rs(f["new_revenue"]),
                          _share(f["net_retention"])])  # fmt: skip
    out += _rows(["Basis", "Slice", "Prior units", "Prior revenue", "Retained", "Retained revenue",
                  "Lost", "New", "New revenue", "Net retention"], table)  # fmt: skip
    out += [
        f"Then load `extra/{cx.NAME}` in its place (no merge or group confirmed). Concentration "
        "(`customer_concentration`, core; top 20, 100 and 300 are every customer, as no year "
        "has 20):",
        "",
    ]
    conc = concentration(cases)
    out += _rows(["Period", "Customers", "Revenue", "Top 1", "Top 5", "Top 10", "Top 20",
                  "Top 100", "Top 300"],
                 [[p, str(f["customers"]), *(_rs(f[k]) for k in ("revenue", "top1_revenue",
                   "top5_revenue", "top10_revenue", "top20_revenue", "top100_revenue",
                   "top300_revenue"))] for p, f in conc.items()])  # fmt: skip
    out += ["Top customer trail (`top_customer_trail`, rank and mark per year):", ""]
    out += _rows(["Customer", *d.ANNUAL],
                 [[c, *(f"{n or '-'}{f' ({m})' if m else ''}" for n, m in years.values())]
                  for c, years in trail(cases).items()])  # fmt: skip
    out += ["FY25 customer profile (`customer_profile()`):", ""]
    out += _rows(
        ["Dimension", "Bucket", "Customers", "Revenue"],
        [[dim, k, str(n), _rs(v)] for dim, k, n, v in profile(cases, "FY25")],
    )
    out += [
        "Evidence class (item 1): with only registers loaded, no year has an audited document, so "
        "every row above reads `management` (a retention slice with no prior revenue, such as "
        "the FY25 annual renewal, reads `open`: there is nothing to retain); once the FY24 "
        "audited statements are loaded "
        "(`02_auditor/corvane_fy24_audited_statements.xlsx`), the FY24 rows read `confirmed` "
        "and FY25 stays `management`. The stub is always `management`.",
        "",
    ]
    return out
