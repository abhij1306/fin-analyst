"""Measures as items of the one lifecycle (fin.figures.measures, `fin measure`): a confirmed measure
is withdrawn only once no live saved metric names it, the record and the name stay, and every
change is a change row with its actor."""

from pathlib import Path

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import MeasureInvalid, MeasureUnknown
from fin.audit.logger import Run
from fin.figures import measures
from fin.metrics import saved
from tests.engagement_root import engagement_root


def run(root: Path) -> Run:
    return Run("measure", {}, root)


def offer(adder: Run) -> None:
    measures.propose(adder, "tonnes_sold", unit_of_measure="MT", label="Tonnes sold",
                     description="Tonnes dispatched", actor=CLAUDE)  # fmt: skip


def test_a_measure_a_live_metric_names_is_not_withdrawn_and_its_name_stays(tmp_path: Path) -> None:
    root = engagement_root(tmp_path)
    proposer, decider = run(root), run(root)
    offer(proposer)
    with pytest.raises(MeasureUnknown, match="only a confirmed measure is withdrawn"):
        measures.decide(run(root), "tonnes_sold", "withdrawn", actor=USER)
    measures.decide(decider, "tonnes_sold", "confirmed", actor=USER)
    saved.propose(run(root), "revenue_per_tonne", "revenue / tonnes_sold", unit="per_unit",
                  label="Revenue per tonne", category="operations", definition="D.", company=None,
                  actor=CLAUDE)  # fmt: skip

    with pytest.raises(MeasureUnknown, match=r"named by the saved metric\(s\) revenue_per_tonne"):
        measures.decide(run(root), "tonnes_sold", "withdrawn", actor=USER)

    saved.decide(run(root), "revenue_per_tonne", "rejected", None, actor=USER)
    withdrawer = run(root)
    done = measures.decide(withdrawer, "tonnes_sold", "withdrawn", actor=CLAUDE)

    assert (done["status"], done["actor"], done["on_request"]) == ("withdrawn", CLAUDE, True)
    assert measures.show(root, "tonnes_sold")["status"] == "withdrawn"
    found = [(r["store"], r["item"], r["action"], r["actor"])
             for d in (proposer, decider, withdrawer)
             for t, r in d._records if t == "item_changes"]  # fmt: skip
    assert found == [
        ("measure", "tonnes_sold", "proposed", CLAUDE),
        ("measure", "tonnes_sold", "confirmed", USER),
        ("measure", "tonnes_sold", "withdrawn", CLAUDE),
    ]
    with pytest.raises(MeasureInvalid, match="already a measure"):
        offer(run(root))
