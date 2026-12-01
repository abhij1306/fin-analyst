# Manufacturing reference pack

Reference material for a company that makes goods in its own plants. Nothing here is a rule or a
switch: Claude adapts it to the company and proposes; the user confirms each item. Whatever this
pack says varies by company (the units, the plants, the stock groups) is the company's, read from
its documents.

## Documents to ask for

- The stock summary (or inventory register) for each year end and the stub: item, stock group,
  unit, godown, opening, inwards, outwards and closing quantity and value. Load it with
  `fin ingest <co> <file> --kind stock` (shipped profile `stock_summary`, or a profile Claude
  proposes for another layout).
- A plant report or MIS: installed capacity and production per plant and year, with the unit of
  measure as printed. Claude reads it into a reading and loads it with `fin figures load`.
- Sales volumes by product (despatches), where the company keeps them.
- The inventory valuation policy and the provision for slow-moving or obsolete stock, from the
  notes to the accounts.
- Consumption of raw materials by item, when cost per unit is in question.

## Candidate measures

- `production` and `installed_capacity`, in the unit the plant report prints (this pack starts in
  MT; a company that reports in units, kilolitres or square metres needs its own measures, one unit
  each).
- Sales volume (despatches) and consumption of the main raw material, when the documents give them.

## Candidate metrics and checks

- Capacity utilisation: production over installed capacity (a ratio; both in the same unit).
- Material cost per unit produced: cost of materials consumed over production (rupees per unit).
- The stock summary against inventories in the balance sheet (`stock_vs_inventories`): fin
  records a finding when they differ by more than the cross-document tolerance.
- Production against the inwards quantity of work in progress or finished goods in the stock
  summary, where the company books production through stock.

## Judgement calls the user makes

- Which inventory class (raw materials, work in progress, finished goods, stores and spares, loose
  tools, stock in trade, others) each stock group belongs to (`fin map stock`, then the review).
- Whether a difference between the stock summary and inventories is explained (a provision, goods
  in transit, a cut-off) and accepted, or raised as a query.
- Whether capacity is the nameplate or an assessed figure, and which one the analysis uses.

## Pitfalls

- A stock summary is often at cost before the provision for slow-moving stock: the balance sheet
  prints the net figure.
- Quantities in different units never add up: tonnes and kilograms of one stock group stay apart.
- Scrap and by-products may sit in a stock group of their own with a nil or notional value.
- Interest income printed under revenue from operations does not make the company a lender: fin
  shows lender metrics only when an interest expended line or a credit charge is printed.
