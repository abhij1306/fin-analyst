"""A reconciliation with no detail line says "0 lines", not "0 line lines"."""

from decimal import Decimal

from fin.reconcile.format import format_result


def test_no_detail_line_reads_zero_lines() -> None:
    result = {
        "name": "sales_cutoff",
        "period": "FY25",
        "recon_id": 1,
        "threshold": Decimal("100000"),
        "lines": [],
        "unmapped": 0,
    }

    head = format_result(result).splitlines()[0]

    assert "): 0 lines, 0 matched" in head
