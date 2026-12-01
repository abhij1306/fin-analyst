"""The data folder's templates (`fin template`, the Reports screen; `fin.data_templates`): fin
checks a proposed text the way the command that reads it would, then stores it; the decisions are
the user's. Each change is an audited run (`perform`). The UI passes actor `user`."""

from pathlib import Path
from typing import Any

from fin.audit.errors import TemplateChangeRefused
from fin.audit.logger import Run
from fin.config import load_config
from fin.data_templates import FILES, REPORTS, decide, propose, rows, shown
from fin.diligence.inquiries import standard_questions
from fin.diligence.requests import read_items
from fin.proposals import VERB
from fin.report.sections import own_problem
from fin.services.result import ActionResult, perform


def _checked(root: Path, name: str, source: Path) -> str:
    """The text of `source` once it can be used as template `name`. E607 when it cannot be read
    or (a report template) types a number or runs code; E884 or E910 for a list fin cannot read."""
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TemplateChangeRefused(f"cannot read {source}: {exc}") from exc
    if name in REPORTS and (problem := own_problem(text)):
        raise TemplateChangeRefused(f"{source.name} cannot be the {name} template: {problem}")
    if name == "data_pack":
        read_items(source)
    if name == "inquiries":
        standard_questions(load_config(root).fdd["inquiry_topics"], source)
    return text


def propose_template(root: Path, name: str, source: Path, *, via: str, actor: str) -> ActionResult:
    """`fin template propose`: check the text and store it proposed; nothing in the data folder
    changes until the user confirms it."""

    def body(run: Run) -> list[str]:
        if name not in FILES:
            raise TemplateChangeRefused(f"no template {name[:40]!r}; one of {', '.join(FILES)}")
        propose(run, name, _checked(run.root, name, source), actor=actor)
        return [f"template {name} proposed from {source.name}; nothing in the data folder changed",
                f"the user confirms it (fin template confirm {name}) or rejects it "
                f"(fin template reject {name})"]  # fmt: skip

    args = {"name": name, "from": str(source), "via": via, "actor": actor}
    return perform(root, "template propose", args, body)


def decide_template(root: Path, name: str, target: str, *, via: str, actor: str) -> ActionResult:
    """`fin template confirm|reject|withdraw` and the Reports screen's buttons."""

    def body(run: Run) -> list[str]:
        done = decide(run, name, target, actor=actor)
        return [f"template {name} {done['status']} by {done['actor_label']}"]

    verb = VERB.get(target, target)
    return perform(root, f"template {verb}", {"name": name, "via": via, "actor": actor}, body)


def decide_names(
    root: Path, company: str, names: list[str], *, target: str, via: str, actor: str
) -> ActionResult:
    """The Reports screen's Confirm and Withdraw: one template by name (`company` is the
    screen's; a template is kept for every company)."""
    [name] = names
    return decide_template(root, name, target, via=via, actor=actor)


def list_templates(root: Path) -> list[dict[str, Any]]:
    """Every template with its state and the version proposed, if any."""
    return [shown(root, name) for name in FILES]


def show_template(root: Path, name: str) -> dict[str, Any]:
    """One template: its state and every stored version with its text."""
    return shown(root, name) | {"versions": rows(root, name)}
