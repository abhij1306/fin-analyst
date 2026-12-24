"""The text of a Word or PowerPoint file (.docx, .pptx), a paragraph a row: what a management
presentation says can then be read with `fin sql`. The text only: no layout, no picture."""

import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree

from fin.audit.errors import FileUnreadable

TEXT_SUFFIXES = (".docx", ".pptx")
_PARTS = re.compile(r"word/document\.xml|ppt/slides/slide(\d+)\.xml")


def _paragraphs(node: ElementTree.Element) -> Iterator[ElementTree.Element]:
    """Every paragraph under `node`, without the older copy (Fallback) Word keeps of a text box."""
    for child in node:
        if child.tag.endswith("}Fallback"):
            continue
        if child.tag.endswith("}p"):
            yield child
        yield from _paragraphs(child)


def _said(node: ElementTree.Element) -> str:
    """The text of a paragraph without that of a text box in it (a paragraph of its own); a tab or
    a line break is a space."""
    out = []
    for child in node:
        if child.tag.endswith("}t"):
            out.append(child.text or "")
        elif child.tag.endswith(("}tab", "}br", "}cr")):
            out.append(" ")
        elif not child.tag.endswith(("}p", "}Fallback")):
            out.append(_said(child))
    return "".join(out)


def paragraphs(path: Path) -> list[tuple[int | None, str]]:
    """(the slide's number, None in a Word file; the text) of each paragraph with text, in order; a
    table's cells are paragraphs too. E101 for a file that cannot be read."""
    out: list[tuple[int | None, str]] = []
    try:
        with zipfile.ZipFile(path) as archive:
            found = [m for name in archive.namelist() if (m := _PARTS.fullmatch(name))]
            for part in sorted(found, key=lambda m: int(m[1] or 0)):
                slide = int(part[1]) if part[1] else None
                page = ElementTree.fromstring(archive.read(part[0]))  # noqa: S314
                said = (" ".join(_said(node).split()) for node in _paragraphs(page))
                out += [(slide, text) for text in said if text]
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError, RuntimeError) as exc:
        raise FileUnreadable(f"{path.name}: not a readable Word or PowerPoint file") from exc
    return out
