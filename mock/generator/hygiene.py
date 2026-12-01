"""The SPEC-22 files of the mock set (`data_hygiene`): the fixed-asset registers (FY24 and FY25,
read off the books' capex and depreciation), the Ledger Vouchers of the stub cut short at
`CUT_SHORT_TO` (mock/extra/) and their EXPECTED.md section."""

from dataclasses import replace

from mock.generator import books as b
from mock.generator import data as d
from mock.generator import data_hygiene as h
from mock.generator.sources import Cell, Sheet, at, ledger_vouchers, period_line


def _depreciation() -> dict[str, int]:
    """The books' depreciation of each annual period (`books._year_end`)."""
    block, out = d.OPENING["Computer Equipment"], {}
    for p in d.ANNUAL:
        cost = d.CAPEX[p][1]
        out[p] = int(round((block + cost) * d.DEPRECIATION_RATE, -3))
        block += cost - out[p]
    return out


def _assets() -> dict[str, dict[str, list[int]]]:
    """Per period, per computer asset: [cost, accumulated at the start, depreciation]. Each year's
    depreciation is shared over the assets in proportion to their net value, the last taking the
    rest, so the register's total is the books'."""
    cost = {h.OPENING_ASSET[0]: h.OPENING_ASSET[3]}
    accumulated = {h.OPENING_ASSET[0]: h.OPENING_ACCUMULATED}
    out: dict[str, dict[str, list[int]]] = {}
    for p, dep in _depreciation().items():
        asset = h.ADDITIONS[p][0]
        cost[asset], accumulated[asset] = d.CAPEX[p][1], 0
        net = {a: cost[a] - accumulated[a] for a in cost}
        shares, left = {}, dep
        for a in list(cost)[:-1]:
            shares[a] = int(round(dep * net[a] / sum(net.values()), -3))
            left -= shares[a]
        shares[list(cost)[-1]] = left
        out[p] = {a: [cost[a], accumulated[a], shares[a]] for a in cost}
        for a in cost:
            accumulated[a] += shares[a]
    return out


def _row(asset: str, what: str, cls: str, when: object, figures: list[int], p: str) -> list[Cell]:
    cost, before, dep = figures
    start = d.PERIODS[p][0]
    added = when >= start  # type: ignore[operator]
    rate, life = h.TERMS[cls][p]
    return [asset, what, cls, at(when), 0 if added else cost, cost if added else 0, 0, dep,
            before + dep, rate, life]  # fmt: skip


def fixed_asset_register(period: str) -> list[Sheet]:
    s = Sheet("Fixed Asset Register")
    for line in (d.COMPANY, "Fixed Asset Register (Rs. in Rupees)", period_line(period)):
        s.add([line])
    s.add(h.FA_HEADERS)
    first, name, cls = h.RETIRED[2], h.RETIRED[1], h.SERVERS
    rows = [_row(h.RETIRED[0], name, cls, first, [h.RETIRED[3], h.RETIRED[3], 0], period)]
    described = {h.OPENING_ASSET[0]: (h.OPENING_ASSET[1], h.OPENING_ASSET[2])}
    described |= {a: (what, d.CAPEX[p][0]) for p, (a, what) in h.ADDITIONS.items()}
    for asset, figures in _assets()[period].items():
        what, when = described[asset]
        rows.append(_row(asset, what, h.COMPUTERS, when, figures, period))
    for row in rows:
        s.add(row)
    s.add(["Total", None, None, None, *(sum(r[i] for r in rows) for i in range(4, 9)), None, None],
          bold=True)  # fmt: skip
    return [s]


def cut_short_vouchers() -> list[Sheet]:
    """The stub's Ledger Vouchers with the vouchers up to `CUT_SHORT_TO` only (header unchanged)."""
    books = b.build()
    kept = [v for v in books.vouchers if v.when <= h.CUT_SHORT_TO]
    return ledger_vouchers(replace(books, vouchers=kept), d.STUB)


def section() -> list[str]:
    register = {p: fixed_asset_register(p)[0].rows[-1] for p in h.FA_PERIODS}
    sw = h.SWAPPED
    return [
        "",
        "## Data-pack hygiene, fixed assets and quality of earnings checks (SPEC-22)",
        "",
        f"- `register_date_swap`: sales register invoice {sw['number']} is dated "
        f"{sw['date']:%d-%b-%Y}, outside the engagement; read day-first it is "
        f"{sw['meant']:%d-%b-%Y} ({d.STUB}). One finding on the registers file; the line is "
        "loaded as filed and counted outside the engagement's periods.",
        f"- `books_cut_short`: `mock/extra/{h.CUT_SHORT_FILE}` is the stub's Ledger Vouchers "
        f"with vouchers up to {h.CUT_SHORT_TO:%d-%b-%Y} only (header to "
        f"{d.PERIODS[d.STUB][1]:%d-%b-%Y}). Loaded after the stub trial balance it is a finding "
        "naming that trial balance (books_end_days 31, fin's default) and supersedes the stub's "
        "Ledger Vouchers; the data-room copy has no such finding.",
        "- `tb_unbalanced`: none; every trial balance nets to zero and has profit and loss "
        "ledgers.",
        "- Fixed-asset registers (`--kind fixed_assets`): FY24 and FY25; additions "
        + ", ".join(f"{p} {register[p][5]:,}" for p in h.FA_PERIODS)
        + " (the books' capex), depreciation "
        + ", ".join(f"{p} {register[p][7]:,}" for p in h.FA_PERIODS)
        + " (the year-end DEP journals). `fa_additions` ties: the cash flow's capex and the "
        "Computer Equipment ledger's debits (once it is confirmed to ppe_net) are the same "
        "amounts. `fa_rate_change`: class Servers, rate 25 and useful "
        "life 4 in FY24, rate 40 and useful life 3 in FY25 (one finding on the FY25 register). "
        f"{h.RETIRED[0]} is fully depreciated (`fa_depreciation`).",
        "- `fin fdd checks corvane`: the rules' values are fin's defaults "
        "(stale_receivable_years 3, cash_conversion_note 0.70).",
        "",
    ]
