"""Turn an email into a page that is safe and pleasant to read.

Email is written by strangers, so three things stand between it and the control panel. Only known tags and attributes get
through here. The page is then shown in a sandboxed frame, where scripts and forms are off and nothing can reach the panel.
And its content policy blocks every request to the internet, apart from pictures if the user asks for them.
"""

from __future__ import annotations

import base64
import email
import email.policy
import html
import re
from dataclasses import dataclass, field
from email.message import EmailMessage
from html.parser import HTMLParser
from urllib.parse import urlsplit

from .mailbox import _INVISIBLE, _header, _part_text

VOID = {"br", "hr", "img", "col", "wbr"}
# These go away with everything inside them.
DROP = {
    "script", "title", "iframe", "object", "embed", "applet", "svg", "math", "template", "noscript", "select",
    "textarea", "audio", "video", "canvas", "frameset", "noembed", "noframes", "xmp", "plaintext",
}  # fmt: skip
SIMPLE = {
    "p", "br", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "a", "b", "strong", "i", "em", "u", "s",
    "blockquote", "pre", "code", "hr", "img", "sub", "sup",
}  # fmt: skip
# In the simple view, the tables and boxes that mail is laid out with become plain blocks.
BLOCKS = {"div", "td", "th", "tr", "table", "section", "article", "header", "footer", "center", "dt", "dd", "address"}
FULL = SIMPLE | BLOCKS | {
    "span", "font", "small", "big", "tbody", "thead", "tfoot", "caption", "colgroup", "col", "main", "figure",
    "figcaption", "dl", "strike", "del", "ins", "q", "cite", "abbr", "wbr", "tt", "label",
}  # fmt: skip
ATTRIBUTES = {
    "align", "valign", "width", "height", "bgcolor", "color", "face", "size", "border", "cellpadding", "cellspacing",
    "colspan", "rowspan", "class", "id", "dir", "lang", "style", "start", "type", "nowrap",
}  # fmt: skip
HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(px|pt|em)?\s*(;|!|$)|max-height\s*:\s*0(px)?\s*(;|!|$)", re.I)
PICTURES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
LINK = re.compile(r"https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]]")

SIMPLE_STYLE = """
:root { color-scheme: light dark; --ink: #1b1d22; --soft: #63676f; --line: #e3e5e9; --link: #1b64be; --page: #ffffff; }
@media (prefers-color-scheme: dark) {
  :root { --ink: #e9eaec; --soft: #a2a6ad; --line: #34373d; --link: #84b9f3; --page: #1a1c20; } }
html { background: var(--page); }
body { margin: 0 auto; padding: 4px 32px 64px; max-width: 42rem; box-sizing: border-box; color: var(--ink); overflow-wrap: anywhere;
  font: 17px/1.65 "Segoe UI", system-ui, -apple-system, Roboto, sans-serif; }
@media (max-width: 600px) { body { padding: 4px 18px 48px; } }
h1, h2, h3, h4, h5, h6 { font-size: 1.15em; line-height: 1.35; margin: 1.4em 0 .4em; }
h1 { font-size: 1.4em; }
p { margin: 0 0 .9em; } div + div { margin-top: .35em; }
a[href] { color: var(--link); text-underline-offset: 2px; }
img { max-width: 100%; height: auto; border-radius: 6px; }
blockquote { margin: 1em 0; padding-left: 1em; border-left: 3px solid var(--line); color: var(--soft); }
pre { white-space: pre-wrap; font-size: .9em; } hr { border: 0; border-top: 1px solid var(--line); margin: 1.5em 0; }
.plain { white-space: pre-wrap; }
"""
FULL_STYLE = "html { background: #fff; color: #000; } body { margin: 0; padding: 12px; } img { max-width: 100%; }"


@dataclass
class Letter:
    """One whole email, ready to be shown."""

    html: str = ""
    plain: str = ""
    to: str = ""
    cc: str = ""
    attachments: list[str] = field(default_factory=list)
    pictures: dict[str, str] = field(default_factory=dict)  # those inside the email, by Content-ID


def read(raw: bytes) -> Letter:
    message: EmailMessage = email.message_from_bytes(raw, policy=email.policy.default)
    letter = Letter(to=_header(message, "To"), cc=_header(message, "Cc"))
    for part in message.walk():
        if part.is_multipart():
            continue
        kind = part.get_content_type()
        try:
            name = part.get_filename() or ""
        except Exception:  # malformed names raise many different errors
            name = "unnamed"
        attached = part.get_content_disposition() == "attachment"
        if kind in PICTURES and part.get("Content-ID"):
            data = base64.b64encode(part.get_payload(decode=True) or b"").decode()
            letter.pictures[str(part["Content-ID"]).strip().strip("<>")] = f"data:{kind};base64,{data}"
        elif name or attached:
            letter.attachments.append(re.sub(r"\s+", " ", name) or "unnamed")
        elif kind == "text/html" and not letter.html:
            letter.html = _part_text(part)
        elif kind == "text/plain" and not letter.plain:
            letter.plain = _part_text(part)
    return letter


def _web_link(url: str) -> str | None:
    url = re.sub(r"[\x00-\x20]+", "", url)
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return url if parts.scheme.lower() == "mailto" or (parts.scheme.lower() in ("http", "https") and parts.netloc) else None


class _Cleaner(HTMLParser):
    """Writes a new page from the parts that are allowed, instead of trying to remove what is not."""

    def __init__(self, letter: Letter, simple: bool, remote: bool):
        super().__init__(convert_charrefs=True)
        self.letter, self.simple, self.remote = letter, simple, remote
        self.out: list[str] = []
        self.open: list[tuple[str, str, bool]] = []  # the email's tag, what was written for it, whether it hides its content
        self.hidden = 0
        self.blocked = 0  # pictures on the internet that were not loaded

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or "" for k, v in attrs}
        if tag == "body":  # whatever the head forgot to close ends here
            self.open, self.hidden = [], 0
        written, hides = "", tag in DROP or tag == "style" or tag == "head" and self.simple
        if self.simple and (HIDDEN.search(attrs.get("style", "")) or "hidden" in attrs):
            hides = True
        if tag == "style" and not self.simple:
            hides = False
        if not hides and not self.hidden:
            if tag == "img":
                self.picture(attrs)
            elif self.simple and tag in BLOCKS:
                written = "div"
                self.out.append("<div>")
            elif tag in (SIMPLE if self.simple else FULL):
                written = tag
                self.out.append(f"<{tag}{self.attributes(tag, attrs)}>")
            elif tag == "style":
                written = "style"
                self.out.append("<style>")
            elif tag == "body" and not self.simple:
                written = "div"  # keeps the background the sender gave the page
                self.out.append(f"<div{self.attributes(tag, attrs)}>")
        if tag in VOID or tag in ("link", "meta", "base", "input", "source", "area", "param", "track", "embed", "frame"):
            return
        self.open.append((tag, written, hides))
        self.hidden += hides

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.open and self.open[-1][0] == tag and tag not in BLOCKS | {"a", "p", "span"}:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if not any(name == tag for name, *_ in self.open):
            return
        if tag not in ("table", "body", "html") and any(name == "table" for name, *_ in self.open):
            inside = next(i for i, (name, *_) in enumerate(reversed(self.open)) if name == "table")
            if tag not in [name for name, *_ in self.open[len(self.open) - inside :]]:
                return  # a stray end tag in a table does not close what is around the table
        while self.open:
            name, written, hides = self.open.pop()
            self.hidden -= hides
            if written:
                self.out.append(f"</{written}>")
            if name == tag:
                break

    def handle_data(self, data):
        if self.hidden:
            return
        if self.open and self.open[-1][1] == "style":
            self.out.append(data.replace("<", ""))  # so that it cannot end the style early
        else:
            self.out.append(html.escape(_INVISIBLE.sub("", data) if self.simple else data))

    def attributes(self, tag: str, attrs: dict[str, str]) -> str:
        kept = {} if self.simple else {k: v for k, v in attrs.items() if k in ATTRIBUTES}
        if tag == "a" and (link := _web_link(attrs.get("href", ""))):
            kept |= {"href": link, "title": link[:200], "rel": "noopener noreferrer"}
        return "".join(f' {k}="{html.escape(v)}"' for k, v in kept.items())

    def picture(self, attrs: dict[str, str]) -> None:
        source, alt = attrs.get("src", "").strip(), attrs.get("alt", "").strip()
        sizes = [attrs.get("width", ""), attrs.get("height", "")]
        if any(re.fullmatch(r"[0-3](px)?", size.strip()) for size in sizes):
            return  # a tracking dot or a spacer
        if source.lower().startswith("cid:"):
            source = self.letter.pictures.get(source[4:], "")
        elif re.match(r"https?://", source, re.I):
            self.blocked += not self.remote
            source = re.sub(r"^http:", "https:", source, flags=re.I) if self.remote else ""
        elif not re.match(r"data:image/(png|jpeg|gif|webp);base64,", source, re.I):
            source = ""
        if source:
            size = "" if self.simple else self.attributes("img", attrs)
            self.out.append(f'<img src="{html.escape(source)}" alt="{html.escape(alt)}"{size}>')
        elif alt:
            self.out.append(html.escape(alt))

    def finish(self) -> str:
        self.close()
        while self.open:
            _, written, _ = self.open.pop()
            if written:
                self.out.append(f"</{written}>")
        return "".join(self.out)


def _squeeze(text: str) -> str:
    """Layout tables leave many empty blocks behind. Take them out, from the inside outwards."""
    text = re.sub(r"[ \t\r\n\xa0]+", " ", text)
    for _ in range(30):
        shorter = re.sub(r"<(div|p|li|ul|ol|h[1-6]|b|strong|i|em|u|blockquote)>(\s|<br>)*</\1>|<a [^>]*>\s*</a>", " ", text)
        shorter = re.sub(r"<div>\s*<div>((?:(?!</?div>).)*)</div>\s*</div>", r"<div>\1</div>", shorter)
        if shorter == text:
            break
        text = shorter
    return re.sub(r"(<br>\s*){3,}", "<br><br>", text)


def _linked(text: str) -> str:
    out, last = [], 0
    for match in LINK.finditer(text):
        link = html.escape(match.group())
        out += [html.escape(text[last : match.start()]), f'<a href="{link}" rel="noopener noreferrer">{link}</a>']
        last = match.end()
    return "".join([*out, html.escape(text[last:])])


def page(letter: Letter, *, simple: bool = True, remote: bool = False) -> tuple[str, int]:
    """The email as a whole HTML page, and how many pictures were left out because they are on the internet."""
    blocked = 0
    if letter.html:
        cleaner = _Cleaner(letter, simple, remote)
        cleaner.feed(letter.html)
        body, blocked = cleaner.finish(), cleaner.blocked
        if simple:
            body = _squeeze(body)
    else:
        body = f'<div class="plain">{_linked(letter.plain.strip()) or "(This email has no text.)"}</div>'
    style = SIMPLE_STYLE if simple or not letter.html else FULL_STYLE
    return (
        '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f'<base target="_blank"><style>{style}</style></head><body>{body}</body></html>'
    ), blocked


def policy(remote: bool) -> str:
    """The Content-Security-Policy for that page."""
    pictures = "data: https:" if remote else "data:"
    return (
        f"sandbox allow-popups allow-popups-to-escape-sandbox; default-src 'none'; style-src 'unsafe-inline'; "
        f"img-src {pictures}; form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
    )
