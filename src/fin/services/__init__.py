"""One function per user action, called by the CLI and by `fin view apply`
for the deal page's presses (docs/product.md, SPEC-02).
Each takes typed arguments, does the work inside an audited run of the CLI command's name and
returns an `ActionResult` (`fin.services.result`). The commands only parse, call and print."""
