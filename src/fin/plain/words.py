"""The text of a Word or PowerPoint file (.docx, .pptx), a paragraph a row: what a management
presentation says can then be read with `fin sql`. The text only: no layout, no picture."""

import posixpath
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree

from fin.audit.errors import FileUnreadable

TEXT_SUFFIXES = (".docx", ".pptx")
WORD = "word/document.xml"
DECK = "ppt/presentation.xml"
LINKS = "ppt/_rels/presentation.xml.rels"
_SLIDE = re.compile(r"ppt/slides/slide(\d+)\.xml")
MOST = 200_000_000
"""The bytes of text parts read of one file: a small file can claim to hold far more."""
_LINK = re.compile(r"\{.*/relationships\}id")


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


def _slides(archive: zipfile.ZipFile) -> list[str]:
    """The slides' parts in the order the deck shows them, which their file names do not follow once
    a slide was moved; by file name when the deck does not list them."""
    names = {name for name in archive.namelist() if _SLIDE.fullmatch(name)}
    if not {DECK, LINKS} <= set(archive.namelist()):
        return sorted(names, key=lambda name: int(_SLIDE.sub(r"\1", name)))
    links = {
        link.get("Id"): posixpath.normpath(posixpath.join("/ppt", link.get("Target", "")))[1:]
        for link in ElementTree.fromstring(archive.read(LINKS))  # noqa: S314
    }
    deck = ElementTree.fromstring(archive.read(DECK))  # noqa: S314
    return [
        part
        for slide in deck.iter()
        if slide.tag.endswith("}sldId")
        for key, value in slide.attrib.items()
        if _LINK.fullmatch(key) and (part := links.get(value)) in names
    ]


def paragraphs(path: Path) -> list[tuple[int | None, str]]:
    """(the slide's place in the deck, None in a Word file; the text) of each paragraph with text,
    in order; a table's cells are paragraphs too. E101 for a file that cannot be read."""
    out: list[tuple[int | None, str]] = []
    try:
        with zipfile.ZipFile(path) as archive:
            word = [(None, WORD)] if WORD in archive.namelist() else []
            if (
                sum(
                    i.file_size
                    for i in archive.infolist()
                    if i.filename.endswith((".xml", ".rels"))
                )
                > MOST
            ):
                raise FileUnreadable(f"{path.name}: its text is over {MOST:,} bytes")
            for slide, part in word or enumerate(_slides(archive), 1):
                page = ElementTree.fromstring(archive.read(part))  # noqa: S314
                said = (" ".join(_said(node).split()) for node in _paragraphs(page))
                out += [(slide, text) for text in said if text]
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError, RuntimeError) as exc:
        raise FileUnreadable(f"{path.name}: not a readable Word or PowerPoint file") from exc
    return out
