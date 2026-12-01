"""The named margins (SPEC-22 item 5): every margin fin shows is named from one list (`NAMES`), so
revenue less materials is never called gross margin. The figures are SQL
(db/schema/diligence_margins.sql): `margin_by` gives the transaction margin (core sales matched to
their purchases by Purchase Id, and the coverage) per year, segment and product line;
`margin_bridge` sets the four margins side by side per period, each with its source, a note when an
input is missing (the margin is then empty, never 0) and its evidence class. Both are tables of
`fin.diligence.analysis_tables`, which shows `margin_bridge`'s names in these words.
"""

NAMES = {
    "transaction_margin": "Transaction margin (matched sales less their purchases)",
    "ledger_material_margin": (
        "Ledger material margin (revenue ledgers less material and stock ledgers)"
    ),
    "gross_margin": "Gross margin (as the statements define it)",
    "reported_ebitda": "Reported EBITDA",
}
