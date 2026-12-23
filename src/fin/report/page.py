"""The findings document as one HTML file that opens in a browser with nothing else beside it:
`fin.report.document`'s Markdown through markdown-it-py (CommonMark and tables), a table of contents
and a small style sheet. No script, no font or picture from anywhere, and raw HTML in the text is
shown as text; a link or an image in it is not made one.
"""

import re

from markdown_it import MarkdownIt
from markdown_it.token import Token

from fin.output import escape

STYLE = """
body { font: 15px/1.5 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; color: #1f2328;
  max-width: 1100px; margin: 2rem auto; padding: 0 1.25rem; }
h1, h2, h3 { line-height: 1.25; }
h2 { margin-top: 2.5rem; border-bottom: 1px solid #d0d7de; padding-bottom: .3rem; }
nav ul { columns: 2; list-style: none; padding: 0; }
.wide { overflow-x: auto; margin: 1rem 0; }
table { border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
th, td { border: 1px solid #d0d7de; padding: .3rem .55rem; text-align: left; vertical-align: top; }
th { background: #f6f8fa; }
td.n { text-align: right; white-space: nowrap; }
code { background: #f6f8fa; padding: .1rem .3rem; }
@media print { nav { display: none; } body { max-width: none; } table { font-size: 10px; } }
"""
_AMOUNT = re.compile(r"[(₹-]*(?:\d[\d,.]*|–)[)%x]*(?: [A-Za-z†]+){0,3}(?: \(\w+\))?")
_PARSER = MarkdownIt("commonmark", {"html": False}).enable("table").disable(
    ["link", "image", "autolink", "reference"]
)  # fmt: skip


def page(title: str, markdown: str) -> str:
    """The whole HTML file for `markdown`."""
    tokens = _PARSER.parse(markdown)
    contents = []
    for at, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag == "h2":
            token.attrSet("id", f"s{len(contents) + 1}")
            contents.append(_text(tokens[at + 1]))
        elif token.type == "td_open" and _AMOUNT.fullmatch(_text(tokens[at + 1])):
            token.attrSet("class", "n")
    body = _PARSER.renderer.render(tokens, _PARSER.options, {})
    body = body.replace("<table>", '<div class="wide"><table>').replace(
        "</table>", "</table></div>"
    )
    links = "".join(
        f'<li><a href="#s{number}">{escape.html(text)}</a></li>'
        for number, text in enumerate(contents, start=1)
    )
    first, rest = body.split("<h2", 1) if contents else (body, "")
    nav = f"<nav><ul>{links}</ul></nav>\n<h2" if contents else ""
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{escape.html(title)}</title>\n<style>{STYLE}</style>\n</head>\n<body>\n"
        f"{first}{nav}{rest}</body>\n</html>\n"
    )


def _text(inline: Token) -> str:
    """The plain text of a heading or a cell."""
    return "".join(child.content for child in inline.children or [])
