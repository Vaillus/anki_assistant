"""Anki field HTML -> safe display HTML. Spec: specs/review.md#rendering.

Anki stores field values as HTML fragments written by its own editor: `<br>` for line breaks,
`<div>`/`<p>` wrappers, and `<img>` tags — rendered LaTeX (whose `alt` carries the source) or
pasted pictures (a bare media file name in `src`, no alt). The review UI wants none of that
markup, but does want cloze deletions marked up so they can be highlighted, pictures shown,
and tables kept as tables. So: flatten to text, escape it, then re-introduce exactly the tags
we control (`<span class="cloze">`, `<br>`, `<img>` pointing at `/api/media/`, and table tags
without attributes).
"""

from __future__ import annotations

import html
import re
from urllib.parse import quote

__all__ = ["render_field"]

_BR = re.compile(r"<br\s*/?>", re.I)
_BLOCK_END = re.compile(r"</\s*(?:p|div|li)\s*>", re.I)
_IMG = re.compile(r"<img\b[^>]*>", re.I)
_ALT = re.compile(r"\balt\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s\">]+))", re.I)
_SRC = re.compile(r"\bsrc\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s\">]+))", re.I)
# A picture is held out of the flatten/escape steps as this marker, then swapped for an `<img>`
# the module writes. NUL never survives in a field (it is stripped on input), so the marker
# cannot be forged by a note.
_PIC = re.compile("\x00(\\d+)\x00")
_TAG = re.compile(r"<[^>]+>")
# A table tag of the note, opening or closing, with whatever attributes it carries.
_TABLE_TAG = re.compile(r"<(/?)(table|thead|tbody|tfoot|tr|th|td)(?=[\s/>])[^>]*>", re.I)
# A table tag is held out of the flatten/escape steps as this marker (NUL again, so a note
# cannot forge it), then swapped for the bare tag: the note's attributes never reach the output.
_TABLE_MARK = re.compile("\x00(/?)(table|thead|tbody|tfoot|tr|th|td)\x00")
# The elements each table element may sit in; None is "outside any table".
_TABLE_PARENTS: dict[str, set[str | None]] = {
    "table": {None, "td", "th"},
    "thead": {"table"},
    "tbody": {"table"},
    "tfoot": {"table"},
    "tr": {"table", "thead", "tbody", "tfoot"},
    "td": {"tr"},
    "th": {"tr"},
}
# {{cN::answer}} or {{cN::answer::hint}}. The answer is non-greedy so nested braces in a hint
# do not swallow the closing delimiter; DOTALL because an answer may span a line break.
_CLOZE = re.compile(r"\{\{c(\d+)::(.*?)(?:::(.*?))?\}\}", re.S)
_CONTEXT = re.compile(r'^\s*<div\s+class\s*=\s*"context"\s*>(.*?)</div\s*>', re.I | re.S)


def _attr(pattern: re.Pattern[str], tag: str) -> str:
    """The (unescaped) value of one attribute of `tag`, or "" when absent."""
    m = pattern.search(tag)
    if not m:
        return ""
    return html.unescape(next((g for g in m.groups()[1:] if g is not None), ""))


def _media_name(src: str) -> str | None:
    """`src` when it is a bare file name in Anki's media folder, else None."""
    src = src.strip()
    if not src or "/" in src or "\\" in src or src in {".", ".."}:
        return None
    return src


def _picture_tag(name: str) -> str:
    """The only `<img>` the transform emits: the media route, nothing else from the note."""
    return f'<img src="/api/media/{html.escape(quote(name, safe=""))}" alt="" class="field-img">'


def _img_to_text(match: re.Match[str], pictures: list[str]) -> str:
    """An `<img>` becomes its alt text (LaTeX source, for Anki's rendered maths), a picture
    marker (a pasted picture: media file name in `src`, recorded in `pictures`), or `[image]`."""
    tag = match.group(0)
    alt = _ALT.search(tag)
    if alt:
        text = next((g for g in alt.groups()[1:] if g is not None), "")
        if text.strip():
            return text
    name = _media_name(_attr(_SRC, tag))
    if name is None:
        return "[image]"
    pictures.append(name)
    return f"\x00{len(pictures) - 1}\x00"


def _tables_well_formed(text: str) -> bool:
    """True when the table tags of `text` nest as a browser expects, every one closed.

    An unclosed or misplaced table tag would change how the browser parses the markup that
    follows the field, so such a field gets no table at all.
    """
    stack: list[str] = []
    for m in _TABLE_TAG.finditer(text):
        name = m.group(2).lower()
        if m.group(1):
            if not stack or stack.pop() != name:
                return False
        else:
            if (stack[-1] if stack else None) not in _TABLE_PARENTS[name]:
                return False
            stack.append(name)
    return not stack


def _flatten_table_tag(match: re.Match[str]) -> str:
    """Fallback for ill-formed tables: one row per line, cells separated by a space."""
    if not match.group(1):
        return ""
    name = match.group(2).lower()
    return "\n" if name == "tr" else " " if name in {"td", "th"} else ""


def _hold_tables(text: str) -> str:
    """Table tags become markers when the tables are well formed, else text separators."""
    if not _tables_well_formed(text):
        return _TABLE_TAG.sub(_flatten_table_tag, text)
    return _TABLE_TAG.sub(lambda m: f"\x00{m.group(1)}{m.group(2).lower()}\x00", text)


def _cloze_to_span(match: re.Match[str]) -> str:
    """`{{cN::answer::hint}}` -> a span carrying the cloze number and, if any, the hint.

    The hint lives in an attribute so the UI can show `[hint]` when it hides the answer
    (question state). The text was already escaped, quotes included, so it is attribute-safe.
    """
    number, answer, hint = match.group(1), match.group(2), match.group(3)
    if hint:
        hint = _PIC.sub("[image]", hint)  # a picture cannot sit inside an attribute
        hint = re.sub(f"(?:{_TABLE_MARK.pattern})+", " ", hint)  # nor can a table tag
    hint_attr = f' data-hint="{hint}"' if hint else ""
    return f'<span class="cloze" data-n="{number}"{hint_attr}>{answer}</span>'


def render_field(raw: str) -> str:
    """Turn one raw Anki field value into display HTML.

    Escaped first, so nothing from the note can inject markup; the only tags in the output are
    `<br>`, `<span class="cloze" data-n="N" data-hint="…">`,
    `<img src="/api/media/<name>" alt="" class="field-img">`, and the table tags without
    attributes (`table`, `thead`, `tbody`, `tfoot`, `tr`, `th`, `td`) of a well-formed table.
    """
    if not raw:
        return ""
    raw = raw.replace("\x00", "")  # reserved for picture markers
    # Extract context header before stripping tags so we can re-wrap it.
    ctx = ""
    rest = raw
    m = _CONTEXT.match(raw)
    if m:
        ctx = m.group(1)
        rest = raw[m.end() :]
    text = _BR.sub("\n", rest)
    text = _BLOCK_END.sub("\n", text)
    pictures: list[str] = []
    text = _IMG.sub(lambda m: _img_to_text(m, pictures), text)
    text = _hold_tables(text)
    text = _TAG.sub("", text)
    text = html.unescape(text)
    text = html.escape(text.strip())
    text = _CLOZE.sub(_cloze_to_span, text)
    text = _PIC.sub(lambda m: _picture_tag(pictures[int(m.group(1))]), text)
    # Whitespace next to a table tag goes with it: a `<br>` between two rows would be moved
    # out of the table by the browser.
    text = re.sub(r"\s*" + _TABLE_MARK.pattern + r"\s*", r"<\1\2>", text)
    out = text.replace("\n", "<br>")
    if ctx:
        ctx_text = html.escape(html.unescape(_TAG.sub("", ctx)).strip())
        out = f'<span class="context">{ctx_text}</span><br>{out}'
    return out
