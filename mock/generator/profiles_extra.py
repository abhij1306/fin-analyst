"""The SPEC-23 row 1 files of the mock set (mock/extra/profiles/): a payroll export and an FY24
trial balance in layouts no shipped profile reads, the drafts Claude would propose for them, and
their EXPECTED.md section. The figures are the data room's: only the layout and the unit differ."""

from mock.generator import books as b
from mock.generator import data as d
from mock.generator.sources import Sheet, at, period_line

PAYROLL_FILE = "profiles/corvane_staff_list_2025-03-31.xlsx"
TB_FILE = "profiles/corvane_tb_fy24_lakhs.xlsx"
TB_PERIOD = "FY24"
LAKH = 100_000
PAYROLL_DRAFT = """kind = "payroll"
date_format = ["%d-%b-%Y"]
period = 'as on\\s+(?P<date>\\d{1,2}-[A-Za-z]{3}-\\d{4})'
unit = 1

[columns]
"Emp ID" = "employee_code"
"Employee" = "employee_name"
"Joining Date" = "joining_date"
"Annual Gross" = "gross_salary"
"Annual CTC" = "ctc"

[rows]
skip = ["Total"]
"""
TB_DRAFT = """kind = "trial_balance"
date_format = "%d-%b-%Y"
period = '(?P<start>\\d{1,2}-[A-Za-z]{3}-\\d{4})\\s+to\\s+(?P<end>\\d{1,2}-[A-Za-z]{3}-\\d{4})'

[columns]
"Account Name" = "name"
"Debit" = "debit"
"Credit" = "credit"

[rows]
group = "bold"
level = "indent"
skip = ["Grand Total"]
"""


def payroll_renamed() -> list[Sheet]:
    """The employee master as another HR tool exports it: other headers, no designation,
    department, vertical or resignation columns."""
    s = Sheet("Staff")
    s.add([d.COMPANY])
    s.add([f"Staff list as on {d.PAYROLL_AS_ON.day}-{d.PAYROLL_AS_ON:%b-%Y}"])
    s.add(["Emp ID", "Employee", "Joining Date", "Annual Gross", "Annual CTC"])
    for e in d.EMPLOYEES:
        s.add([e.code, e.name, at(e.joined), e.ctc * 9 // 10, e.ctc])
    total = [sum(e.ctc * 9 // 10 for e in d.EMPLOYEES), sum(e.ctc for e in d.EMPLOYEES)]
    s.add(["Total", None, None, *total], bold=True)
    return [s]


def _lakhs(rupees: int) -> float | None:
    return round(rupees / LAKH, 5) if rupees else None


def trial_balance_lakhs() -> list[Sheet]:
    """The FY24 trial balance in one header row and in lakhs, with its unit line."""
    books = b.build()
    tb = b.balances(books, TB_PERIOD, True)
    s = Sheet("TB")
    for line in (d.COMPANY, "Trial Balance", "(Rs. in Lakhs)", period_line(TB_PERIOD)):
        s.add([line])
    s.add(["Account Name", "Debit", "Credit"])
    groups: dict[str, list[str]] = {}
    for ledger, (group, _) in d.LEDGERS.items():
        if tb[ledger]:
            groups.setdefault(group, []).append(ledger)
    for group, ledgers in groups.items():
        net = sum(tb[ledger] for ledger in ledgers)
        s.add([group, _lakhs(max(net, 0)), _lakhs(max(-net, 0))], bold=True)
        for ledger in ledgers:
            v = tb[ledger]
            s.add([ledger, _lakhs(max(v, 0)), _lakhs(max(-v, 0))], indent=1)
    debit = sum(v for v in tb.values() if v > 0)
    s.add(["Grand Total", _lakhs(debit), _lakhs(debit)], bold=True)
    return [s]


def extra() -> dict:
    return {PAYROLL_FILE: payroll_renamed, TB_FILE: trial_balance_lakhs}


def drafts() -> dict[str, str]:
    """mock/extra/ name -> the draft profile Claude would propose (the answer key)."""
    return {
        "profiles/corvane_staff_list.toml": PAYROLL_DRAFT,
        "profiles/corvane_tb_lakhs.toml": TB_DRAFT,
    }


def section() -> list[str]:
    tb = b.balances(b.build(), TB_PERIOD, True)
    debit = sum(v for v in tb.values() if v > 0)
    return [
        "## Column profiles (SPEC-23 row 1)",
        "",
        f"- `mock/extra/{PAYROLL_FILE}`: the employee master of the data room as another HR tool "
        "prints it (Emp ID, Employee, Joining Date, Annual Gross, Annual CTC; no designation, "
        "department, vertical or resignation column). `fin ingest corvane <file> --kind payroll` "
        "is E807 naming `fin profile propose`. Proposed with `mock/extra/profiles/"
        "corvane_staff_list.toml`, the preview maps the five headers, reads the snapshot "
        f"{d.PAYROLL_AS_ON:%d-%b-%Y} and unit 1 from the profile, and records nothing; once "
        f"confirmed it loads {len(d.EMPLOYEES)} employees with department, designation and "
        "vertical empty (optional fields).",
        f"- `mock/extra/{TB_FILE}`: the {TB_PERIOD} trial balance in one header row (Account "
        'Name, Debit, Credit) and printed "(Rs. in Lakhs)". No shipped profile reads it: it '
        "loads as a plain table with a `no_profile` finding naming `fin profile propose`. "
        "Proposed with `mock/extra/profiles/corvane_tb_lakhs.toml` (no `unit`), the unit is "
        "read from the line (100,000 rupees per unit, from the file's unit line) and the trial "
        f"balance ties at {debit:,} rupees a side, as the data room's {TB_PERIOD} trial balance; "
        "loaded after it, it supersedes it. The same draft with `unit = 1` reads the file's unit "
        "line and notes the difference (finding `unit_differs`).",
        "",
    ]
