"""Operating figures (SPEC-23 row 7; docs/product.md "Operating figures"): quantities a company
reports beside its statements (production, capacity, sales volume, headcount by plant, stock by
group), each with its period, scope, item (a product, plant or stock group), measure, unit of
measure, value, source and who read it.

- `fin.figures.measures`: the measure names, proposed by Claude and confirmed by the user like
  accounts (`measures` in shared/dictionary.duckdb). A figure names a confirmed measure (E726) in
  the measure's own unit of measure (E725), so the figures of one measure always add up.
- `fin.figures.reading`: the reading CSV Claude writes from a document's pages or cells.
- `fin.figures.load`: `fin figures load|list`: a reading loaded into `operating_figures`
  (company database), replacing an earlier load of the same document; the view
  operating_figures_current keeps the latest document's figure for each period, scope, item and
  measure.

A saved metric may name a measure (`fin.metrics.formula`): its value is the sum over the items
of the period. A measure is a quantity, never rupees: adding it to rupees is refused (E506).
"""
