"""The rules fin reads from the playbook (SPEC-22 section 0): each standing choice fin encodes,
with the values it allows, fin's default and its readers, by area (`rules_analysis`,
`rules_diligence`, `rules_forensic`; the kinds of value in `rule_kinds`). A spec that adds a
standing choice adds it there, never as a constant in code or a key of config.toml; Python resolves
its value with `fin.playbook.rule` (or `fin.playbook.values.read` on an open company database) and
a view reads the table `rule_values` (SPEC-23 row 4). Each reader, a module under src/fin or a
schema file, names the rule; a test checks that every rule has one."""

from fin.audit.errors import PlaybookEntryInvalid
from fin.playbook.rule_kinds import Rule, Value
from fin.playbook.rules_analysis import ANALYSIS_RULES, VALIDATION_RULES
from fin.playbook.rules_diligence import DILIGENCE_RULES
from fin.playbook.rules_forensic import FORENSIC_RULES

RULES = {
    rule.name: rule
    for rule in (*ANALYSIS_RULES, *VALIDATION_RULES, *DILIGENCE_RULES, *FORENSIC_RULES)
}


def known_rule(name: str) -> Rule:
    """The rule called `name`. E710 for an unknown one."""
    rule = RULES.get(name)
    if rule is None:
        raise PlaybookEntryInvalid(
            f"unknown rule {name[:40]!r}; use one of {', '.join(RULES)}"
        ).with_context(rule=name)
    return rule


def parse_value(name: str, text: str) -> Value:
    """The typed value of `text` for the rule. E710 for an unknown rule or a value it does not
    allow."""
    rule = known_rule(name)
    try:
        return rule.parse(text.strip())
    except ValueError as exc:
        raise PlaybookEntryInvalid(f"{text[:40]!r} is not a value of {name}: {exc}").with_context(
            rule=name, value=text
        ) from exc


def format_value(value: Value) -> str:
    """A value as the playbook stores and output shows it."""
    if value is None:
        return "not set"
    if isinstance(value, tuple):
        return ",".join(str(limit) for limit in value)
    return str(value)
