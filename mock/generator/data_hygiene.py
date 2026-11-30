"""The SPEC-22 additions to the mock set (items 8 and 10): the fixed-asset registers, the sales
register line whose date has day and month swapped, and the Ledger Vouchers cut short."""

from datetime import date

from mock.generator import data as d

FA_PERIODS = ("FY24", "FY25")
FA_HEADERS = [
    "Asset Id",
    "Description",
    "Asset Class",
    "Date Put to Use",
    "Opening Cost",
    "Additions",
    "Disposals",
    "Depreciation for the Year",
    "Accumulated Depreciation",
    "Rate (%)",
    "Useful Life (Years)",
]
COMPUTERS = "Computers"
SERVERS = "Servers"
OPENING_ASSET = ("FA-001", "Laptops and workstations (opening block)", date(2020, 4, 1), 1800000)
OPENING_ACCUMULATED = 400000  # cost less accumulated = data.OPENING["Computer Equipment"]
ADDITIONS = {  # the books' CAPEX of each annual period, one asset each
    "FY23": ("FA-002", "Developer laptops"),
    "FY24": ("FA-003", "Analytics workstations"),
    "FY25": ("FA-004", "GPU workstations"),
}
RETIRED = ("FA-000", "Rack servers (fully depreciated, still in use)", date(2018, 4, 1), 300000)
TERMS = {COMPUTERS: {"FY24": (25, 4), "FY25": (25, 4)}, SERVERS: {"FY24": (25, 4), "FY25": (40, 3)}}

SWAPPED = {  # the billing system wrote 11 May 2025 month-first: it reads as 5 November 2025
    "number": "INV-2511-01",
    "date": date(2025, 11, 5),
    "meant": date(2025, 5, 11),
    "customer": "C1",
    "amount": 120000,
    "service": (date(2025, 5, 1), date(2025, 5, 31)),
}

CUT_SHORT_TO = date(2025, 7, 31)  # the stub's Ledger Vouchers as first sent: up to July only
CUT_SHORT_FILE = f"ledgers/{d.CODE}_ledger_vouchers_fy26_h1_cut_short.xlsx"
