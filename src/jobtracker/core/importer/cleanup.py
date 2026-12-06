"""Turn posting descriptions (HTML) and pasted posting text into plain text.

Both inputs are split into *units*: headings, paragraphs and list items.
Headings come from HTML formatting, plain-text markup, or recognizable
standalone labels. A boilerplate heading removes its section up to the next
heading. Retained text keeps the employer's wording, with plain-text list
markers and blank lines between paragraphs.
"""

from __future__ import annotations

import re
import warnings
from collections.abc import Iterator
from dataclasses import dataclass

from bs4 import BeautifulSoup, MarkupResemblesLocatorWarning, NavigableString, Tag
from bs4.element import PreformattedString

_PAY_OR_PERKS = (
    r"(?:total )?compensation(?: package)?|(?:base )?salar(?:y|ies)(?: ranges?)?"
    r"|(?:base )?pay ranges?(?: transparency)?|pay transparency(?: disclosure)?"
    r"|(?:employee |comprehensive )?benefits?(?: package)?|perks?|equity"
)
_DROP_HEADING_RE = re.compile(
    rf"(?:{_PAY_OR_PERKS})(?:\s*(?:&|and|,|/)\s*(?:{_PAY_OR_PERKS}))*"
    r"|what we offer|how we['’]ll take care of you"
    r"|about (?:us|the company)|(?:our )?mission|who we are"
    r"|(?:applicant )?disclosures?|eeoc?(?: statement)?"
    r"|equal (?:employment )?opportunit(?:y|ies)(?: (?:statement|policy|employer))?"
    r"|(?:reasonable )?accommodations?|(?:applicant )?privacy(?: (?:notice|policy|statement))?"
    r"|legal(?: (?:notice|disclaimer|disclosures?))?",
    re.IGNORECASE,
)
_ROLE_HEADING_RE = re.compile(
    r"about the (?:role|team)(?: \+ role)?|the (?:role|opportunity)|role overview|job description"
    r"|(?:[\w-]+ ){0,5}(?:responsibilities|qualifications|requirements|skills)"
    r"|what you(?:['’]ll| will) do|what you (?:bring|need)(?: to the table)?"
    r"|what we['’]re looking for|bonus points|nice to haves?(?: \(but not required\))?"
    r"|a typical day|the impact you will drive|desirable skills, knowledge, and experience",
    re.IGNORECASE,
)
_PAGE_LABELS = frozenset({"back to jobs", "apply", "apply now", "apply for this job"})
_BOILERPLATE_LINE_RE = re.compile(
    r"(?:applicant )?privacy:|equal (?:employment )?opportunity:"
    r"|[^.!?]{1,60} is (?:proud to be )?an equal (?:employment )?opportunity (?:employer|workplace)\b"
    r"|[^.!?]{1,60} (?:provides|offers) reasonable accommodations? to (?:qualified |eligible )?(?:individuals|applicants)\b"
    r"|(?:please tell us|let us know) if you require a reasonable accommodation to apply\b"
    r"|in addition to the base pay range\b|base pay for the successful applicant\b",
    re.IGNORECASE,
)

# A short line ending in ":" counts as a heading.
_COLON_HEADING_MAX_CHARS = 60
_COLON_HEADING_MAX_WORDS = 8
# A line whose text is all bold counts as a heading up to this length.
_BOLD_HEADING_MAX_CHARS = 100

_SKIP_TAGS = frozenset({
    "script", "style", "noscript", "template", "svg", "head", "title", "meta",
    "link", "iframe", "object", "embed", "canvas", "select", "option",
    "input", "textarea", "button",
})
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "body", "caption", "center",
    "dd", "details", "dialog", "div", "dl", "dt", "fieldset", "figcaption",
    "figure", "footer", "form", "h5", "h6", "header", "hgroup", "hr", "html",
    "main", "nav", "p", "section", "summary", "table", "tbody", "td", "tfoot",
    "th", "thead", "tr",
})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4"})
_LIST_TAGS = frozenset({"ul", "ol"})
_BOLD_TAGS = frozenset({"b", "strong"})
_HIDDEN_CLASSES = frozenset({"hidden", "sr-only", "visually-hidden"})
_HIDDEN_STYLE_RE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_BOLD_STYLE_RE = re.compile(r"font-weight\s*:\s*(?:bold|bolder|[6-9]00)\b", re.I)
_WS_RE = re.compile(r"\s+")

# Pasted plain text cues.
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+(?P<text>.+?)(?:\s+#+)?$")
_BOLD_LINE_RE = re.compile(r"^(\*\*|__)(?P<text>\S(?:.*\S)?)\1(?P<colon>:?)$")
_BULLET_RE = re.compile(r"^[-*•·▪◦‣●○■–—]\s+(?P<text>\S.*)$")


@dataclass(frozen=True)
class Unit:
    """One piece of cleaned text. ``kind`` is heading, para or item."""

    kind: str
    text: str
    depth: int = 0


# --- Shared ------------------------------------------------------------------

def _collapse(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _is_colon_heading(text: str) -> bool:
    return (
        text.endswith(":")
        and len(text) <= _COLON_HEADING_MAX_CHARS
        and len(text.split()) <= _COLON_HEADING_MAX_WORDS
    )


def is_dropped_heading(text: str) -> bool:
    """Match complete section labels so role headings like Legal Counsel stay."""
    return bool(_DROP_HEADING_RE.fullmatch(_collapse(text).rstrip(":").rstrip()))


def filter_sections(units: list[Unit]) -> list[Unit]:
    """Remove each section whose heading matches the drop list, up to the
    next heading."""
    kept: list[Unit] = []
    dropping = False
    for unit in units:
        if unit.text.casefold() in _PAGE_LABELS:
            continue
        if unit.kind == "heading":
            dropping = is_dropped_heading(unit.text)
        if not dropping:
            text = "\n".join(
                line for line in unit.text.split("\n")
                if not _BOILERPLATE_LINE_RE.match(line)
            ).strip("\n")
            if text:
                kept.append(Unit(unit.kind, text, unit.depth))
    return kept


def render(units: list[Unit]) -> str:
    """Join units: consecutive list items one per line as ``- `` bullets,
    every other block separated by a blank line."""
    blocks: list[str] = []
    items: list[str] = []
    for unit in units:
        if unit.kind == "item":
            items.append("  " * unit.depth + "- " + unit.text)
            continue
        if items:
            blocks.append("\n".join(items))
            items = []
        blocks.append(unit.text)
    if items:
        blocks.append("\n".join(items))
    return "\n\n".join(blocks)


def has_body(units: list[Unit]) -> bool:
    """True if there is description text beyond headings."""
    return any(u.kind != "heading" for u in units)


# --- HTML --------------------------------------------------------------------

def is_hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden"):
        return True
    if str(tag.get("aria-hidden", "")).lower() == "true":
        return True
    if _HIDDEN_STYLE_RE.search(str(tag.get("style", ""))):
        return True
    classes = tag.get("class") or []
    return any(c in _HIDDEN_CLASSES for c in classes)


def _is_text(node: object) -> bool:
    """Visible text node (not a comment, doctype, CDATA, ...)."""
    return isinstance(node, NavigableString) and not isinstance(node, PreformattedString)


class _Builder:
    """Walks an HTML tree and collects :class:`Unit` objects."""

    def __init__(self, exclude: frozenset[str] = frozenset()) -> None:
        self.units: list[Unit] = []
        self._exclude = exclude
        # Lines of the paragraph being built; each line is a list of
        # (text, bold) runs.
        self._lines: list[list[tuple[str, bool]]] = [[]]

    def _skip(self, tag: Tag) -> bool:
        name = (tag.name or "").lower()
        return name in _SKIP_TAGS or name in self._exclude or is_hidden(tag)

    # Paragraph buffer

    def _flush(self) -> None:
        para: list[str] = []
        for runs in self._lines:
            text = _collapse("".join(s for s, _ in runs))
            if not text:
                continue
            bold_only = all(bold for s, bold in runs if s.strip())
            if (bold_only and len(text) <= _BOLD_HEADING_MAX_CHARS) or _is_colon_heading(text) or is_dropped_heading(text):
                self._add_para(para)
                para = []
                self.units.append(Unit("heading", text))
            else:
                para.append(text)
        self._add_para(para)
        self._lines = [[]]

    def _add_para(self, lines: list[str]) -> None:
        if lines:
            self.units.append(Unit("para", "\n".join(lines)))

    # Inline text of an element (headings, list items)

    def _strings(self, node: Tag, skip_lists: bool) -> Iterator[str]:
        for child in node.children:
            if _is_text(child):
                yield str(child)
            elif isinstance(child, Tag):
                name = (child.name or "").lower()
                if self._skip(child) or (skip_lists and name in _LIST_TAGS):
                    continue
                if name == "br" or name in _BLOCK_TAGS or name in _HEADING_TAGS:
                    yield " "
                yield from self._strings(child, skip_lists)
                if name in _BLOCK_TAGS or name in _HEADING_TAGS:
                    yield " "

    # Tree walk

    def walk(self, node: Tag, bold: bool = False, depth: int = 0) -> None:
        for child in node.children:
            if _is_text(child):
                self._lines[-1].append((str(child), bold))
                continue
            if not isinstance(child, Tag) or self._skip(child):
                continue
            name = (child.name or "").lower()
            if name == "br":
                self._lines.append([])
            elif name in _HEADING_TAGS:
                self._flush()
                text = _collapse("".join(self._strings(child, skip_lists=False)))
                if text:
                    self.units.append(Unit("heading", text))
            elif name in _LIST_TAGS:
                self._flush()
                self._list(child, depth)
            elif name == "li":
                self._flush()
                self._item(child, depth)
            elif name == "pre":
                self._flush()
                lines = [ln.rstrip() for ln in child.get_text().splitlines()]
                self._add_para([ln for ln in lines if ln.strip()])
            elif name in _BLOCK_TAGS:
                self._flush()
                self.walk(child, bold, depth)
                self._flush()
            else:
                is_bold = (
                    bold
                    or name in _BOLD_TAGS
                    or bool(_BOLD_STYLE_RE.search(str(child.get("style", ""))))
                )
                self.walk(child, is_bold, depth)

    def _list(self, node: Tag, depth: int) -> None:
        for child in node.children:
            if not isinstance(child, Tag) or self._skip(child):
                continue
            name = (child.name or "").lower()
            if name == "li":
                self._item(child, depth)
            elif name in _LIST_TAGS:
                self._list(child, depth + 1)
            else:
                # Wrapper elements inside a list: treat their children as
                # part of the same list.
                self._list(child, depth)

    def _item(self, li: Tag, depth: int) -> None:
        text = _collapse("".join(self._strings(li, skip_lists=True)))
        if text:
            self.units.append(Unit("item", text, depth))
        for nested in li.find_all(["ul", "ol"]):
            if nested.find_parent("li") is li and not self._skip(nested):
                self._list(nested, depth + 1)

    def finish(self) -> list[Unit]:
        self._flush()
        return self.units


def html_units(node: Tag, exclude: frozenset[str] = frozenset()) -> list[Unit]:
    """Units for an HTML element, skipping hidden and non-content elements
    and any tag named in ``exclude``."""
    builder = _Builder(exclude)
    builder.walk(node)
    return builder.finish()


def parse_html(markup: str) -> BeautifulSoup:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", MarkupResemblesLocatorWarning)
        return BeautifulSoup(markup, "lxml")


def clean_html_units(markup: str) -> list[Unit]:
    """Kept units of an HTML description fragment."""
    if not markup.strip():
        return []
    soup = parse_html(markup)
    return filter_sections(html_units(soup.body or soup))


def clean_description_html(markup: str) -> str:
    """Clean an HTML posting description into editable plain text."""
    return render(clean_html_units(markup))


# --- Pasted plain text -------------------------------------------------------

def pasted_units(text: str) -> list[Unit]:
    """Units of pasted plain text, before section filtering."""
    units: list[Unit] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            units.append(Unit("para", "\n".join(para)))
            para.clear()

    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            flush()
            continue
        if m := _MD_HEADING_RE.match(line):
            flush()
            units.append(Unit("heading", m["text"]))
        elif m := _BOLD_LINE_RE.match(line):
            flush()
            units.append(Unit("heading", m["text"] + m["colon"]))
        elif m := _BULLET_RE.match(line):
            flush()
            units.append(Unit("item", m["text"].strip()))
        elif _is_colon_heading(line) or is_dropped_heading(line) or _ROLE_HEADING_RE.fullmatch(line):
            flush()
            units.append(Unit("heading", line))
        else:
            para.append(line)
    flush()
    return units


def clean_pasted_units(text: str) -> list[Unit]:
    return filter_sections(pasted_units(text))


def clean_pasted_text(text: str) -> str:
    """Clean pasted posting text into editable plain text.

    Heading cues in plain text include Markdown formatting, short lines
    ending in ``:``, and recognizable standalone labels. Bullet markers such as
    ``*``, ``•`` and ``–`` become ``- ``. Line breaks inside a paragraph are
    kept.
    """
    return render(clean_pasted_units(text))
