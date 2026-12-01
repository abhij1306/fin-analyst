"""The checks card's Withdraw button (audit fixes, 2026-12-01): it passes actor `user`, keeps the
record and takes the check off the confirmed list."""

from pathlib import Path

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.logger import Run
from fin.checks import decide, list_checks, propose
from fin.ui import checks_card
from tests.unit import forensic_mock as fm
from tests.unit.test_saved_checks import FLAGS

pytestmark = pytest.mark.timeout(240)


def test_the_checks_card_withdraws_a_confirmed_check(tmp_path: Path) -> None:
    root = fm.build(tmp_path / "data", ("FY25",))
    propose(Run("check", {}, root), fm.COMPANY, "large_debits", form="flags",
            definition="The largest debits", sql=FLAGS, every_company=False,
            actor=CLAUDE)  # fmt: skip
    decide(Run("check", {}, root), fm.COMPANY, "large_debits", "confirmed", actor=USER)

    result = checks_card.act(root, fm.COMPANY, "withdraw", "large_debits")

    assert result.ok, result.lines
    assert result.lines[0] == "check large_debits withdrawn"
    [check] = list_checks(root, fm.COMPANY)
    assert (check["status"], check["actor"]) == ("withdrawn", USER)
    assert checks_card.checks_card(root, fm.COMPANY)["confirmed"] == []
