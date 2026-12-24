"""The closed field set of each kind of source file (`fin.extract.profiles`): what a profile of the
kind must map, what it may, and the dates, periods and months fin reads when the profile states no
format of its own.

A field the kind needs is one its rows mean nothing without; any other field a file lacks is stored
blank and named once when it loads (`EXPECTED`)."""

KINDS = (
    "trial_balance", "ledger_vouchers", "registers", "payroll", "bank", "orderbook", "gst",
    "fixed_assets", "stock",
)  # fmt: skip
FIELDS = {
    "trial_balance": {"name", "debit", "credit"},
    "ledger_vouchers": {"date", "voucher_type", "voucher_no", "debit", "credit"},
    "payroll": {"employee_name", "employee_code", "gross_salary"},
    "bank": {"date", "remarks", "debit", "credit", "balance"},
    "orderbook": {"customer", "order_no", "value"},
    "fixed_assets": {"asset_id", "asset_class", "depreciation"},
    "gst": {"month", "taxable_value", "igst", "cgst", "sgst"},
    "stock": {"item", "closing_value"},
}
ONE_COLUMN = {
    "trial_balance": ("balance", {"name", "balance"}),
    "bank": ("amount", {"date", "remarks", "amount", "balance"}),
}
GST_RETURNS = ("gstr1", "gstr3b", "gstr2b")
GST3B_FIELDS = {
    "itc", "itc_igst", "itc_cgst", "itc_sgst", "itc_cess", "rcm_liability", "paid_cash",
    "paid_credit",
}  # fmt: skip
GSTR2B_FIELDS = {"vendor", "taxable_value", "igst", "cgst", "sgst"}
GSTR2B_DOCUMENT = {"invoice_no", "invoice_date"}
"""What names a supplier's document: a 2B sheet has both, or neither (one total a supplier)."""
GSTR2B_OPTIONAL = GSTR2B_DOCUMENT | {
    "document_type", "cess", "invoice_value", "return_period", "filing_date", "itc_available",
}  # fmt: skip
REGISTER_PARTS = ("sales", "purchase")
REGISTER_FIELDS = {
    "bill_id", "purchase_id", "customer_id", "customer", "vendor_id", "vendor", "location",
    "invoice_no", "contract_start", "contract_end", "invoice_date", "order_type", "product",
    "service_start", "service_end", "quantity", "rate", "amount", "currency", "currency_rate",
    "amount_inr", "service_type", "product_line", "handler", "submitted_by",
    "igst", "cgst", "sgst", "cess", "gst_total", "booked_on", "dispatched_on", "received_on",
    "reference", "category", "gstin",
}  # fmt: skip
REGISTER_REQUIRED = {
    "sales": {"invoice_no", "invoice_date", "customer", "amount_inr"},
    "purchase": {"invoice_no", "invoice_date", "vendor", "amount_inr"},
}
OPTIONAL = {
    "trial_balance": {
        "balance", "dr_cr", "group", "sub_group", "opening_debit", "opening_credit", "opening",
    },
    "ledger_vouchers": {"particulars", "ledger", "narration", "reference"},
    "payroll": {
        "ctc", "designation", "department", "vertical", "sub_vertical", "joining_date",
        "resign_date",
    },
    "bank": {"reference", "amount", "dr_cr"},
    "orderbook": {"billed", "order_date", "currency", "start_date", "end_date"},
    "fixed_assets": {
        "opening_cost", "additions", "description", "put_to_use", "disposals", "accumulated",
        "rate", "useful_life",
    },
    "gst": {"cess"},
    "stock": {
        "stock_group", "unit_of_measure", "godown", "opening_quantity", "opening_value",
        "inward_quantity", "inward_value", "outward_quantity", "outward_value",
        "closing_quantity", "last_issue", "aged_1_to_2_years", "aged_2_to_3_years",
        "aged_over_1_year", "aged_over_2_years", "aged_over_3_years",
    },
}  # fmt: skip
STOCK_AGE = {f for f in OPTIONAL["stock"] if f.startswith("aged_")} | {"last_issue"}
EXPECTED = {
    "payroll": {"joining_date", "resign_date"},
    "orderbook": {"billed", "order_date", "end_date"},
    "fixed_assets": {"opening_cost", "additions", "disposals", "accumulated", "put_to_use"},
    "gst": {"cess"},
    "gstr3b": {"cess", "itc", "rcm_liability", "paid_cash", "paid_credit"},
    "gstr2b": {"cess", "document_type"},
    "stock": OPTIONAL["stock"] - STOCK_AGE - {"godown"},
}

_DAY = r"\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ]\d{2,4}"
STANDARD_RANGE = rf"(?P<start>{_DAY})\s+(?:to|till|-)\s+(?P<end>{_DAY})"
STANDARD_PERIOD = (
    STANDARD_RANGE + rf"|(?:as (?:on|at)|(?<!quarter )(?<!month )ended)\s+(?P<date>{_DAY})"
    r"|\b(?:(?P<half>H[12])\s+)?(?<!Q[1-4] )(?<!\dM )(?<!quarter \d )(?:FY|F\.\s?Y\.?)\s*"
    r"(?P<year>\d{4}|\d{2})\s?-\s?\d{2}\b(?!\s*\(?\s*(?:Q[1-4]|H[12]|\dM)\b)"
)
STANDARD_DATES = (
    "%d-%b-%Y", "%d-%b-%y", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%y", "%d/%m/%y", "%d.%m.%y",
    "%d-%B-%Y", "%d %b %Y", "%d %B %Y", "%d/%b/%Y", "%Y-%m-%d",
)  # fmt: skip
STANDARD_MONTHS = ("%b-%Y", "%b-%y", "%b %Y", "%B-%Y", "%B %Y", "%b'%y", "%m-%Y", "%m/%Y", "%Y-%m")
STANDARD_ACCOUNT = r"\b(?:A/?c|Account)\b[^\dXx*]{0,20}(?P<value>[Xx*\d][Xx*\d -]*\d{3,})"


def fields_of(kind: str, gst_return: object = None) -> tuple[set[str], set[str]]:
    """(the fields a profile of the kind must map, every field it may map)."""
    if kind == "gst" and gst_return == "gstr2b":
        return set(GSTR2B_FIELDS), GSTR2B_FIELDS | GSTR2B_OPTIONAL
    extra = GST3B_FIELDS if kind == "gst" and gst_return == "gstr3b" else set()
    return set(FIELDS[kind]), FIELDS[kind] | OPTIONAL[kind] | extra
