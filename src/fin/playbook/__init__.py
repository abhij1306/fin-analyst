"""The decision playbook (SPEC-22 section 0): the user's standing decisions in
`playbook.toml` in the data folder, which Claude reads before a judgement call and fin's rules read
their value from.

- `rules`: the registry of rules fin reads (name, allowed values, fin's default).
- `rule(root, company, name)`: a rule's value for a company and where it came from.
- `store`: reading, checking and writing the file; `entries`: the changes; `settings`: fin's
  settings shown beside it."""

from fin.playbook.resolve import Resolved, rule

__all__ = ["Resolved", "rule"]
