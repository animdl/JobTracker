"""Turn posting descriptions (HTML) and pasted posting text into plain text.

Both inputs are split into *units*: headings, paragraphs and list items.
Headings come from HTML formatting, plain-text markup, or recognizable
standalone labels. A boilerplate heading removes its section, including
subheadings known to belong to it (see :func:`filter_sections`). Retained text keeps the employer's wording, with plain-text list
markers and blank lines between paragraphs.
"""

from __future__ import annotations

import dataclasses
import re
import warnings
from collections import deque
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
    r"|how [\w&.'’-]+(?: [\w&.'’-]+){0,3} (?:supports?|takes? care of|invests? in|rewards?)"
    r" (?:its |our |their )?(?:employees|people|team(?: members)?)"
    r"|what makes [\w&.'’-]+(?: [\w&.'’-]+){0,2} (?:special|different|unique)\??"
    r"|why (?:join|work (?:at|for|with)) [\w&.'’-]+(?: [\w&.'’-]+){0,2}\??|life at [\w&.'’-]+(?: [\w&.'’-]+){0,2}"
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
# Keywords that mark a boilerplate section when they appear anywhere in a
# heading (e.g. "Annual Base Salary Range:", "Equal Opportunity at Acme:").
_DROP_KEYWORDS = (
    r"compensation|salar(?:y|ies)|(?:salary|pay) ranges?"
    r"|pay transparency|benefits?|perks?|about us|our mission|who we are"
    r"|eeoc?|equal (?:employment )?opportunit(?:y|ies)|accommodations?|privacy|legal"
    r"|disclosures?|what we offer"
)
_DROP_SEARCH_RE = re.compile(rf"\b(?:{_DROP_KEYWORDS})\b", re.IGNORECASE)
_DROP_TAIL_RE = re.compile(rf"(?:^|\s)(?:{_DROP_KEYWORDS})$", re.IGNORECASE)
# "About Acme" / "About Acme Labs": the employer's about-us section. Not
# "About the role", "About this team", "About you", ...
_ABOUT_COMPANY_RE = re.compile(
    r"[Aa]bout (?!(?i:the|this|that|a|an|you|your|our|us|me)\b)"
    r"[A-Z0-9][\w.&'’-]*(?: [A-Z0-9][\w.&'’-]*){0,2}"
)
# Job-title words: a heading such as "Privacy Engineer" or "Benefits
# Analyst" is the role, not a boilerplate section.
_TITLE_NOUN_RE = re.compile(
    r"\b(?:engineers?|analysts?|managers?|counsel|specialists?|directors?|leads?"
    r"|architects?|scientists?|designers?|administrators?|officers?|consultants?"
    r"|associates?|coordinators?|partners?|head of|interns?|developers?|attorneys?"
    r"|paralegals?|advisors?|representatives?|recruiters?|technicians?|auditors?"
    r"|accountants?|program manager|researchers?)\b",
    re.IGNORECASE,
)
# Role content that may mention a keyword ("Experience with privacy law:").
_ROLE_CONTENT_RE = re.compile(
    r"\b(?:responsibilit\w*|qualifications?|requirements?|skills?|experience"
    r"|what you(?:['’]ll| will) do|about the (?:role|team|position)|in this role|duties)\b",
    re.IGNORECASE,
)
# While a boilerplate section is being dropped, later headings usually belong
# to it ("Benefits" > "United States", "Canada"). A heading that looks like
# role content (or a job title) ends the drop.
_RESUME_HEADING_RE = re.compile(
    r"\b(?:you|your|role|team|position|job|responsibilit\w*|qualifications?"
    r"|requirements?|skills?|experience|duties|projects?|stack|technolog\w*|tools"
    r"|day[- ]to[- ]day|opportunity|looking for|nice[- ]to[- ]haves?|bonus"
    r"|preferred|minimum|basic|overview|description|how to apply|application process"
    r"|interview(?:ing)? process|hiring process)\b",
    re.IGNORECASE,
)
# Region labels that subdivide a boilerplate section, mostly per-country
# benefits: "United States", "Canada & UK", "For EMEA employees",
# "US-based employees", "Global".
_REGION = (
    r"united states(?: of america)?|u\.?s\.?a?\.?|canada|mexico|brazil|latam"
    r"|latin america|north america|south america|americas|united kingdom|uk"
    r"|ireland|europe|eu|emea|germany|france|spain|portugal|italy|netherlands"
    r"|poland|sweden|denmark|norway|finland|switzerland|austria|belgium|israel"
    r"|india|singapore|japan|china|korea|australia|new zealand|anz|apac|asia"
    r"(?: pacific)?|global|international|worldwide|all (?:other )?(?:countries|regions|locations)"
)
_REGION_HEADING_RE = re.compile(
    rf"(?:for |in )?(?:{_REGION})(?:\s*(?:,|&|and|/)\s*(?:{_REGION}))*"
    r"(?:[- ]based)?(?: (?:employees|residents|team members|only))?",
    re.IGNORECASE,
)
# Benefits subsections that continue a dropped section ("Time Off",
# "Financial Wellness", "Parental Leave").
_BENEFIT_TOPIC_RE = re.compile(
    r"\b(?:time off|pto|vacation|holidays?|leave|insurance|retirement|401\(?k\)?|pension"
    r"|wellness|well-?being|health(?:care)?|medical|dental|vision|financial|family|perks?"
    r"|stock|espp)\b",
    re.IGNORECASE,
)
# A heading that is wholly a benefits label ("Time Off", "Paid Time Off",
# "Parental Leave", "Health & Wellness"). Even with a stated level it
# continues a dropped section, unlike "Medical Imaging" or "Financial
# Modeling", which only share a word with one.
_BENEFIT_LABEL = (
    r"(?:flexible |paid |unlimited )*(?:time off|pto|vacation|holidays?)"
    r"|(?:parental |family |medical |sick |bereavement )?leave(?: programs?)?"
    r"|insurance|retirement(?: savings)?|401\(?k\)?|pensions?|wellness|well-?being"
    r"|health(?:care)?|medical|dental|vision|perks?|family(?: forming)?"
)
_BENEFIT_LABEL_RE = re.compile(
    rf"(?:{_BENEFIT_LABEL})(?:\s*(?:,|&|and|/)\s*(?:{_BENEFIT_LABEL}))*",
    re.IGNORECASE,
)
# Available locations are kept even inside a dropped section: a line that
# states them ("Available Location: Dubai") survives the drop, and a heading
# naming them ("Available Locations" over a list of cities) ends it.
_KEY_FACT_RE = re.compile(r"\bavailable locations?\s*:", re.IGNORECASE)
_KEY_FACT_HEADING_RE = re.compile(r"\bavailable locations?\b", re.IGNORECASE)
# Application deadlines are not kept: postings are added after applying.
# A short line stating one is removed wherever it appears ("CO ONLY
# Application Deadline: January 17, 2027").
_DEADLINE = r"application (?:deadline|closing date)|closing date|apply by|applications? (?:close|are due)"
_DEADLINE_RE = re.compile(rf"\b(?:{_DEADLINE})\b", re.IGNORECASE)
_DEADLINE_LINE_MAX_WORDS = 20
# A paragraph that is only a date: "January 17, 2027", "Fri, 17 Jan 2027",
# "2027-01-17", "01/17/2027", "17.01.2027".
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
    r"|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_WEEKDAY = r"(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+"
_DATE_ONLY_RE = re.compile(
    rf"(?:{_WEEKDAY})?(?:"
    rf"{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH},?\s+\d{{4}}"
    r"|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4}"
    r")\.?",
    re.IGNORECASE,
)
_DROP_SEARCH_MAX_WORDS = 10
_DROP_LABEL_MAX_WORDS = 6

_PAGE_LABELS = frozenset({
    "back to jobs", "apply", "apply now", "apply for this job", "*",
    "indicates a required field", "* indicates a required field",
})
_BOILERPLATE_LINE_RE = re.compile(
    r"(?:applicant )?privacy:|equal (?:employment )?opportunity:"
    r"|the (?:[\w-]+ ){0,3}(?:base |salary |pay ){1,2}ranges? for this\b"
    r"|compensation for this (?:role|position)\b"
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
# Elements that group a section; a Unit's scope lists the ones enclosing it.
_SECTION_TAGS = frozenset({"div", "section", "article"})
_LIST_TAGS = frozenset({"ul", "ol"})
_BOLD_TAGS = frozenset({"b", "strong"})
_HIDDEN_CLASSES = frozenset({"hidden", "sr-only", "visually-hidden"})
_HIDDEN_STYLE_RE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_BOLD_STYLE_RE = re.compile(r"font-weight\s*:\s*(?:bold|bolder|[6-9]00)\b", re.I)
_WS_RE = re.compile(r"\s+")

# Pasted plain text cues.
_MD_HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<text>.+?)(?:\s+#+)?$")
_BOLD_LINE_RE = re.compile(r"^(\*\*|__)(?P<text>\S(?:.*\S)?)\1(?P<colon>:?)$")
# Inside a dropped section of pasted text, a short Title Case line that
# starts a paragraph counts as a heading (see filter_sections).
_TITLE_LINE_MAX_WORDS = 6
_TITLE_LINE_MAX_CHARS = 50
_TITLE_SMALL_WORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "to", "for", "in", "on", "at", "with", "by", "&",
})
_BULLET_RE = re.compile(r"^[-*•·▪◦‣●○■–—]\s+(?P<text>\S.*)$")


@dataclass(frozen=True)
class Unit:
    """One piece of cleaned text. ``kind`` is heading, para or item.

    ``depth`` is list nesting for items. ``level`` is a heading's outline
    level when the source states one (``<h2>`` is 2, ``## x`` is 2); it is
    ``None`` for headings inferred from bold, a trailing colon or a known
    label, whose place in the outline is unknown. ``scope`` identifies the
    HTML block elements enclosing the unit, outermost first (empty for
    pasted text), so a section can end where its container ends.
    """

    kind: str
    text: str
    depth: int = 0
    level: int | None = None
    scope: tuple[int, ...] = ()


# --- Shared ------------------------------------------------------------------

def _collapse(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _is_colon_heading(text: str) -> bool:
    return (
        text.endswith(":")
        and len(text) <= _COLON_HEADING_MAX_CHARS
        and len(text.split()) <= _COLON_HEADING_MAX_WORDS
    )


def _label(text: str) -> str:
    return _collapse(text).rstrip(":").rstrip()


def is_dropped_heading(text: str) -> bool:
    """True if a heading starts a boilerplate section.

    Matches an exact label ("Benefits"), a heading that mentions a keyword
    ("Annual Base Salary Range", "Equal Opportunity at Acme"), or "About
    <Company>". Headings naming a job title (Legal Counsel, Privacy
    Engineer) or role content (Experience with privacy law) are kept.
    """
    label = _label(text)
    if _DROP_HEADING_RE.fullmatch(label):
        return True
    if _TITLE_NOUN_RE.search(label) or _ROLE_CONTENT_RE.search(label):
        return False
    if _ABOUT_COMPANY_RE.fullmatch(label):
        return True
    return len(label.split()) <= _DROP_SEARCH_MAX_WORDS and bool(_DROP_SEARCH_RE.search(label))


def _is_drop_label(text: str) -> bool:
    """True if a standalone line is a boilerplate section label and should
    be treated as a heading: an exact label, or a short label ending in a
    keyword ("United States Salary Range", "Health & Welfare Benefits").
    Stricter than :func:`is_dropped_heading` so body sentences that mention
    benefits are not mistaken for headings."""
    label = _label(text)
    if _DROP_HEADING_RE.fullmatch(label):
        return True
    if label[-1:] in ".!?," or len(label.split()) > _DROP_LABEL_MAX_WORDS:
        return False
    if _TITLE_NOUN_RE.search(label) or _ROLE_CONTENT_RE.search(label):
        return False
    return bool(_DROP_TAIL_RE.search(label))


def _resumes_section(text: str) -> bool:
    """True if a heading met while dropping starts kept content again: role
    content, a job title, or a fact about applying ("Available Locations",
    "Application Deadline"), so the list under it is kept too."""
    label = _label(text)
    return bool(
        _RESUME_HEADING_RE.search(label)
        or _TITLE_NOUN_RE.search(label)
        or _ROLE_HEADING_RE.fullmatch(label)
        or _KEY_FACT_HEADING_RE.search(label)
    )


def _continues_section(text: str) -> bool:
    """True if a heading met while dropping is a known subsection of
    boilerplate: a per-region label ("United States", "For EMEA
    employees"), a line of any length that mentions a boilerplate keyword
    ("For Denver based hires: Estimated annual salary of …"), or a short
    benefits topic ("Time Off", "Retirement")."""
    label = _label(text)
    return bool(
        _REGION_HEADING_RE.fullmatch(label)
        or _DROP_SEARCH_RE.search(label)
        or (len(label.split()) <= _DROP_LABEL_MAX_WORDS and _BENEFIT_TOPIC_RE.search(label))
    )


def _is_deeper(level: int | None, parent: int | None) -> bool:
    """True only when both levels are stated and ``level`` nests under
    ``parent`` (``<h3>`` under ``<h2>``)."""
    return level is not None and parent is not None and level > parent


def _is_deadline_line(text: str) -> bool:
    """A short line stating when applications close."""
    return len(text.split()) <= _DEADLINE_LINE_MAX_WORDS and bool(_DEADLINE_RE.search(text))


def _stays_in_drop(heading: Unit, drop_level: int | None) -> bool:
    """For a non-boilerplate heading met while dropping: True if it still
    belongs to the dropped section.

    A heading with a stated level (``<h2>``, ``## x``) is the strongest
    sign of structure: unless it nests under the dropped heading, it starts
    a new section even if its wording resembles a benefits topic ("Medical
    Imaging", "Financial Modeling"). Region labels and headings that are
    wholly a benefits label are the exceptions ("<h2>Benefits</h2> …
    <h2>United States</h2>", "<h3>Time Off</h3>"). Headings without a
    stated level fall back to wording (:func:`_continues_section`).
    """
    if _resumes_section(heading.text):
        return False
    if heading.level is not None:
        label = _label(heading.text)
        return (
            _is_deeper(heading.level, drop_level)
            or bool(_REGION_HEADING_RE.fullmatch(label))
            or bool(_BENEFIT_LABEL_RE.fullmatch(label))
        )
    return _continues_section(heading.text)


def _common_prefix(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[int, ...]:
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return a[:n]


def filter_sections(units: list[Unit], *, pasted: bool = False) -> list[Unit]:
    """Remove each boilerplate section.

    A section starts at a heading that matches the drop list. It ends at:

    * a later heading not known to belong to it (:func:`_stays_in_drop`).
      Another boilerplate heading or a region label continues it. A heading
      with a stated level continues it only as a subheading (``<h3>`` under
      an ``<h2>``); one without a stated level continues it if it mentions a
      boilerplate keyword or a benefits topic. A heading that looks like
      role content, a job title, or names the available locations always
      ends it.
    * in HTML, the end of the grouping element (div, section, article) that
      contained the heading and its text
      (``<div class="intro"><h3>About Us</h3><p>…</p></div>``). A heading
      wrapped alone in an element does not end there.

    An unrecognized heading therefore ends the drop: an extra paragraph of
    boilerplate is visible in the draft and easy to delete, while a dropped
    section is silently lost. For the same reason, lines that state the
    available locations are kept even inside boilerplate. Short lines
    stating an application deadline are removed everywhere without
    affecting sections. ``pasted`` enables Title Case heading inference for plain
    text, which has no formatting to mark headings.
    """
    kept: list[Unit] = []
    dropping = False
    drop_level: int | None = None  # level of the heading that began the drop
    drop_scope: tuple[int, ...] = ()  # HTML elements enclosing that heading
    drop_has_body = False  # text was dropped inside drop_scope
    queue = deque(units)
    while queue:
        unit = queue.popleft()
        if unit.text.casefold() in _PAGE_LABELS:
            continue
        if pasted and dropping and unit.kind == "para":
            # Plain text copied from a browser loses heading formatting, so
            # "The Challenge" arrives as the first line of a paragraph.
            # While dropping, treat such a line as the heading it likely is.
            first, _, rest = unit.text.partition("\n")
            if _is_title_line(first):
                if rest:
                    queue.appendleft(dataclasses.replace(unit, text=rest))
                unit = dataclasses.replace(unit, kind="heading", text=first)
        if unit.kind == "heading" and _is_deadline_line(unit.text):
            # Removed on its own; it neither starts nor ends a section. When
            # the label carries no date ("Application Deadline:"), a next
            # paragraph that is only a date goes with it.
            if (
                not any(ch.isdigit() for ch in unit.text)
                and queue and queue[0].kind == "para"
                and _DATE_ONLY_RE.fullmatch(_collapse(queue[0].text))
            ):
                queue.popleft()
            continue
        if dropping and unit.scope[: len(drop_scope)] != drop_scope:
            if drop_has_body:
                dropping = False
            else:
                # The heading sat alone in a wrapper; its section is the
                # content that follows in the shared parent.
                drop_scope = _common_prefix(drop_scope, unit.scope)
        if unit.kind == "heading":
            if is_dropped_heading(unit.text):
                # A boilerplate subheading of the section being dropped
                # keeps the outer section's level and extent.
                if not (dropping and _is_deeper(unit.level, drop_level)):
                    drop_level, drop_scope, drop_has_body = unit.level, unit.scope, False
                dropping = True
            elif dropping and not _stays_in_drop(unit, drop_level):
                dropping = False
        elif dropping:
            drop_has_body = True
        lines = [line for line in unit.text.split("\n") if not _is_deadline_line(line)]
        if dropping:
            lines = [line for line in lines if _KEY_FACT_RE.search(line)]
            kind = "para"
        else:
            lines = [line for line in lines if not _BOILERPLATE_LINE_RE.match(line)]
            kind = unit.kind
        text = "\n".join(lines).strip("\n")
        if text:
            kept.append(dataclasses.replace(unit, kind=kind, text=text))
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


def has_role_heading(units: list[Unit]) -> bool:
    """True if a heading names job content ("Responsibilities", "What
    you'll do", "About the Role"), as a posting has and a job board listing
    or careers homepage does not."""
    return any(
        u.kind == "heading"
        and (_ROLE_HEADING_RE.fullmatch(_label(u.text)) or _ROLE_CONTENT_RE.search(_label(u.text)))
        for u in units
    )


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
        # Ids of the block elements being walked, outermost first.
        self._scope: list[int] = []
        self._next_scope = 0

    def _add(self, kind: str, text: str, depth: int = 0, level: int | None = None) -> None:
        self.units.append(Unit(kind, text, depth, level, tuple(self._scope)))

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
            if (bold_only and len(text) <= _BOLD_HEADING_MAX_CHARS) or _is_colon_heading(text) or _is_drop_label(text):
                self._add_para(para)
                para = []
                self._add("heading", text)
            else:
                para.append(text)
        self._add_para(para)
        self._lines = [[]]

    def _add_para(self, lines: list[str]) -> None:
        if lines:
            self._add("para", "\n".join(lines))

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
                    self._add("heading", text, level=int(name[1]))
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
                # Only grouping elements bound a section; a paragraph that
                # holds a heading and its intro (<p><b>Benefits</b><br>…</p>)
                # does not end the section when it closes.
                grouping = name in _SECTION_TAGS
                if grouping:
                    self._next_scope += 1
                    self._scope.append(self._next_scope)
                self.walk(child, bold, depth)
                self._flush()
                if grouping:
                    self._scope.pop()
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
            self._add("item", text, depth)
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

def _is_title_line(line: str) -> bool:
    """A short Title Case line, as headings look when copied from a browser
    without their formatting ("The Challenge", "Available Locations")."""
    words = line.split()
    if not 1 <= len(words) <= _TITLE_LINE_MAX_WORDS or len(line) > _TITLE_LINE_MAX_CHARS:
        return False
    if line[-1] in ".!?,;" or not words[0][:1].isupper():
        return False
    return all(
        word.casefold() in _TITLE_SMALL_WORDS or not word[:1].isalpha() or word[:1].isupper()
        for word in words
    )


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
            units.append(Unit("heading", m["text"], level=len(m["hashes"])))
        elif m := _BOLD_LINE_RE.match(line):
            flush()
            units.append(Unit("heading", m["text"] + m["colon"]))
        elif m := _BULLET_RE.match(line):
            flush()
            units.append(Unit("item", m["text"].strip()))
        elif (
            _is_colon_heading(line)
            or _is_drop_label(line)
            or _ROLE_HEADING_RE.fullmatch(line)
            or (len(line.split()) <= 4 and _ABOUT_COMPANY_RE.fullmatch(line))
        ):
            flush()
            units.append(Unit("heading", line))
        else:
            para.append(line)
    flush()
    return units


def clean_pasted_units(text: str) -> list[Unit]:
    return filter_sections(pasted_units(text), pasted=True)


def clean_pasted_text(text: str) -> str:
    """Clean pasted posting text into editable plain text.

    Heading cues in plain text include Markdown formatting, short lines
    ending in ``:``, and recognizable standalone labels. Bullet markers such as
    ``*``, ``•`` and ``–`` become ``- ``. Line breaks inside a paragraph are
    kept.
    """
    return render(clean_pasted_units(text))
