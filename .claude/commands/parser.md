---
description: Show or choose the PDF add-on that reads the pages pdfplumber skips (Docling, LiteParse, LlamaParse)
argument-hint: [docling|liteparse|llamaparse|none]
---

PDF add-on: $ARGUMENTS

1. `uv run fin parser show`: say what is chosen and whether it is installed.
2. fin reads PDFs itself; an add-on reads only the statement pages fin skips, and Docling
   and LlamaParse also a scanned PDF of up to 40 pages. One at a time:
   - **Docling**: on this machine, about 1.4 GB, about 15 seconds a page, 99-100% of figures in our test; not on Intel
     Macs.
   - **LiteParse**: on this machine, about 50 MB, fast; no scanned PDFs.
   - **LlamaParse**: a cloud service (it uploads the pages), paid per page, most accurate on hard tables; needs
     `LLAMA_CLOUD_API_KEY` in the shell. Never ask for, print or store its value.
   - **none**: skipped pages are listed; Claude can read them when asked.
3. Only when the user names one: `uv run fin parser use <name>`, and report what it printed.
