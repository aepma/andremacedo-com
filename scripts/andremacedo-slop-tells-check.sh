#!/usr/bin/env bash
# andremacedo-slop-tells-check.sh — deterministic gate for the 20 AI-slop
# design & copy tells on andremacedo.com.
#
# Usage:
#   andremacedo-slop-tells-check.sh <html-file>
#
# Exit codes (fail-closed):
#   0  HTML file checked and 0 of the 20 tells were found.
#   1  One or more tells were found (one line per hit: "TELL <N>: <reason> | <snippet>").
#   2  Usage error or unreadable input file.
set -euo pipefail

if [ "$#" -ne 1 ]; then
  printf 'usage: %s <html-file>\n' "$(basename "$0")" >&2
  exit 2
fi

HTML_FILE="$1"
if [ ! -f "$HTML_FILE" ] || [ ! -r "$HTML_FILE" ]; then
  printf 'error: HTML file missing or unreadable: %s\n' "$HTML_FILE" >&2
  exit 2
fi

PY_CODE='
import colorsys
from html.parser import HTMLParser
import re
import sys

# Small documented allowlist for verified false positives on andremacedo.com.
ALLOWLIST = [
    {"tell": 18, "pattern": re.compile(r"^For\s+Laura\.?$", re.I),
     "reason": "Mandated dedication plaque in Laura'\''s garden (For Laura, first name only)."},
    {"tell": 13, "pattern": re.compile(r"\.dock\s+button::before\b", re.I),
     "reason": "CSS geometric play/pause icon on button::before, not an accent border on a block or quote."},
]

VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

ARROW_GLYPH_RE = re.compile(r"[→↗➜➔⟶⇒↳↵←↖]")
DOT_SEP_RE = re.compile(r"[^\s·•∙⋅・]\s*[·•∙⋅・]\s*[^\s·•∙⋅・]")
CSS_ARROW_CONTENT_RE = re.compile(r"(?:→|↗|➜|➔|⟶|⇒|\\2192|\\2197|\\279c|\\2794)", re.I)
CSS_DOT_CONTENT_RE = re.compile(r"(?:·|•|∙|⋅|\\0*b7|\\2022)", re.I)
SPARKLE_GLYPH_RE = re.compile(r"[✦✧✨✴✵✶✷✸✹⋆❇❈🌟💫]")
CSS_SPARKLE_CONTENT_RE = re.compile(r"(?:✦|✧|✨|\\2726|\\2727|\\2728)", re.I)
EYEBROW_CLASS_RE = re.compile(r"\b(?:eyebrow|kicker|overline|supertitle|pre-?heading|section-?label|section-?eyebrow|section-?kicker)\b", re.I)
CARD_CLASS_RE = re.compile(r"\b(?:card|bento-?card|bento-?item|feature-?card|info-?card|grid-?card)\b", re.I)
PILL_CLASS_RE = re.compile(r"\b(?:pill|badge|chip|hero-?badge|hero-?pill|status-?badge|status-?pill|announcement-?pill|tag-?pill)\b", re.I)
STATUS_CLASS_RE = re.compile(r"\b(?:status|status-?dot|live-?dot|online-?dot|pulse-?dot|ping-?dot|beacon|available-?dot|indicator|dot)\b", re.I)
GLOW_CLASS_RE = re.compile(r"\b(?:hero-?glow|hero-?blob|glow-?blob|bg-?blob|bg-?glow|ambient-?glow|gradient-?orb|blur-?orb|mesh-?glow|hero-?aura|bg-?orb|blob)\b", re.I)
STATS_CLASS_RE = re.compile(r"\b(?:stats|metrics|kpis|stat-?grid|metric-?grid|stat-?card|stat-?item|stat-?num|stat-?number|stat-?value)\b", re.I)
NUM_CLASS_RE = re.compile(r"\b(?:section-?num|section-?number|section-?index|step-?num|chapter-?num|idx)\b", re.I)
SCROLL_REVEAL_CLASS_RE = re.compile(r"(?:\.(?:reveal|scroll-?reveal|fade-?in|fade-?up|slide-?up|slide-?in|animate-on-scroll|aos-init)\b)", re.I)
CREAM_NAMED_COLORS = {
    "antiquewhite", "beige", "bisque", "blanchedalmond", "cornsilk", "floralwhite",
    "ghostwhite", "ivory", "linen", "mintcream", "oldlace", "papayawhip",
    "seashell", "snow", "wheat", "whitesmoke",
}
BG_VAR_RE = re.compile(r"^--(?:bg|background|surface|page|plate|section|card|ground|canvas|cream|paper|parchment|beige|ivory|linen|off-?white)", re.I)
FG_VAR_RE = re.compile(r"^--(?:text|fg|ink|color|font|accent|white|amber|gold|teal|blue|t-text|dim)", re.I)
GREEN_COLOR_RE = re.compile(
    r"(?:#(?:22c55e|10b981|16a34a|4ade80|34d399|00e676|00ff\w\w|0f0|2ecc71|27ae60|15803d|059669|86efac)\b|"
    r"\b(?:green|lime|limegreen|mediumseagreen|springgreen|emerald)\b|"
    r"rgba?\(\s*(?:0|[1-6]\d)\s*,\s*(?:1[5-9]\d|2[0-5]\d)\s*,\s*(?:[0-9]|[1-9]\d|1[0-4]\d))", re.I,
)


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "text_parts", "line")

    def __init__(self, tag, attrs, parent, line):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []
        self.parent = parent
        self.text_parts = []
        self.line = line

    def attr(self, name, default=""):
        val = self.attrs.get(name)
        return default if val is None else val

    def classes(self):
        return self.attr("class").split()

    def is_hidden(self):
        if "hidden" in self.attrs:
            return True
        st = self.attr("style").lower().replace(" ", "")
        if "display:none" in st:
            return True
        return False

    def visible_text(self):
        if self.tag in ("script", "style", "noscript", "template", "svg", "head", "title"):
            return ""
        if self.is_hidden():
            return ""
        parts = []
        for item in self.text_parts:
            if isinstance(item, Node):
                t = item.visible_text()
                if t:
                    parts.append(t)
            else:
                parts.append(item)
        return re.sub(r"\s+", " ", "".join(parts)).strip()

    def iter_visible(self):
        if self.tag in ("script", "style", "svg", "noscript", "template", "head", "title") or self.is_hidden():
            return
        yield self
        for ch in self.children:
            yield from ch.iter_visible()

    def iter_nodes(self):
        yield self
        for ch in self.children:
            yield from ch.iter_nodes()

    def descendants_by_tag(self, tags):
        for n in self.iter_nodes():
            if n is not self and n.tag in tags:
                yield n


class DOMBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("document", [], None, 1)
        self.stack = [self.root]
        self.styles = []
        self.scripts = []
        self.links = []

    def _append(self, tag, attrs, push):
        tag = tag.lower()
        node = Node(tag, [(k.lower(), "" if v is None else v) for k, v in attrs], self.stack[-1], self.getpos()[0])
        self.stack[-1].children.append(node)
        self.stack[-1].text_parts.append(node)
        if tag == "link":
            self.links.append(node)
        if push and tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_starttag(self, tag, attrs):
        self._append(tag, attrs, True)

    def handle_startendtag(self, tag, attrs):
        self._append(tag, attrs, False)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == tag:
                node = self.stack[idx]
                if tag == "style":
                    raw = "".join(p for p in node.text_parts if isinstance(p, str))
                    self.styles.append((node.line, raw))
                elif tag == "script":
                    raw = "".join(p for p in node.text_parts if isinstance(p, str))
                    self.scripts.append((node.line, raw))
                del self.stack[idx:]
                break

    def handle_data(self, data):
        if data:
            self.stack[-1].text_parts.append(data)


def strip_css_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def parse_css_blocks(css_text):
    """Extract (selector, decls_str, in_keyframes) and keyframes map from CSS."""
    clean = strip_css_comments(css_text)
    rules = []
    keyframes = {}

    def walk(s, in_kf=False):
        i = 0
        n = len(s)
        while i < n:
            while i < n and s[i] in " \t\r\n;":
                i += 1
            if i >= n:
                break
            start = i
            while i < n and s[i] not in "{};":
                i += 1
            if i >= n:
                break
            if s[i] == ";":
                header = s[start:i].strip()
                if header.lower().startswith("@import"):
                    rules.append(("@import", header, False))
                i += 1
                continue
            if s[i] == "}":
                i += 1
                continue
            header = s[start:i].strip()
            # Find matching closing brace
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                if s[j] == "{":
                    depth += 1
                elif s[j] == "}":
                    depth -= 1
                j += 1
            body = s[i + 1 : j - 1]
            i = j
            hl = header.lower()
            if hl.startswith("@keyframes") or hl.startswith("@-webkit-keyframes"):
                m = re.match(r"@(?:-webkit-)?keyframes\s+([^\s{]+)", header, re.I)
                if m:
                    keyframes[m.group(1)] = body
                walk(body, in_kf=True)
            elif hl.startswith(("@media", "@supports", "@layer", "@container")):
                walk(body, in_kf=in_kf)
            elif hl.startswith("@"):
                rules.append((header, body, in_kf))
            else:
                rules.append((header, body, in_kf))

    walk(clean, False)
    return rules, keyframes


def parse_decls(decls_str):
    out = []
    for part in decls_str.split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip().lower()
        v = v.strip()
        if k and v:
            out.append((k, v))
    return out


def hsl_to_rgb(h, s, l):
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360.0, max(0.0, min(1.0, l / 100.0)), max(0.0, min(1.0, s / 100.0)))
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def parse_color_rgb(token):
    t = token.strip().lower()
    if t in CREAM_NAMED_COLORS:
        return ("named", t)
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})", t)
    if m:
        hx = m.group(1)
        if len(hx) == 3:
            r, g, b = int(hx[0] * 2, 16), int(hx[1] * 2, 16), int(hx[2] * 2, 16)
            return ("rgb", (r, g, b, 1.0))
        r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
        a = int(hx[6:8], 16) / 255.0 if len(hx) == 8 else 1.0
        return ("rgb", (r, g, b, a))
    m = re.fullmatch(
        r"rgba?\(\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)(?:\s*[,/]\s*(\d*(?:\.\d+)?)(%?))?\s*\)",
        t,
    )
    if m:
        r, g, b = int(float(m.group(1))), int(float(m.group(2))), int(float(m.group(3)))
        a = 1.0
        if m.group(4):
            a = float(m.group(4))
            if m.group(5) == "%":
                a /= 100.0
        return ("rgb", (r, g, b, a))
    m = re.fullmatch(
        r"hsla?\(\s*(\d+(?:\.\d+)?)(?:deg)?\s*[,\s]\s*(\d+(?:\.\d+)?)%\s*[,\s]\s*(\d+(?:\.\d+)?)%(?:\s*[,/]\s*(\d*(?:\.\d+)?)(%?))?\s*\)",
        t,
    )
    if m:
        r, g, b = hsl_to_rgb(float(m.group(1)), float(m.group(2)), float(m.group(3)))
        a = 1.0
        if m.group(4):
            a = float(m.group(4))
            if m.group(5) == "%":
                a /= 100.0
        return ("rgb", (r, g, b, a))
    return None


def is_cream_or_offwhite_color(token):
    parsed = parse_color_rgb(token)
    if not parsed:
        return False
    kind, val = parsed
    if kind == "named":
        return True
    r, g, b, a = val
    if a < 0.5:
        return False
    if (r, g, b) == (255, 255, 255):
        return False
    # Warm cream / beige / parchment / ivory / linen range
    if r >= 225 and g >= 215 and b >= 190 and r >= g >= b and 4 <= (r - b) <= 65:
        return True
    # Neutral off-white (e.g. #fafafa, #f8f9fa, #f5f5f5)
    if 240 <= r <= 254 and 240 <= g <= 254 and 240 <= b <= 254 and (max(r, g, b) - min(r, g, b)) <= 6:
        return True
    return False


def extract_color_tokens(val, css_vars):
    # Resolve var(--foo) across all values that custom property takes
    expanded = [val]
    for m in re.finditer(r"var\(\s*(--[a-zA-Z0-9_-]+)(?:\s*,\s*([^)]+))?\s*\)", val):
        var_name = m.group(1).lower()
        fallback = m.group(2) or ""
        vals = css_vars.get(var_name, [])
        if vals:
            expanded.extend(vals)
        elif fallback:
            expanded.append(fallback)
    tokens = []
    for chunk in expanded:
        for m in re.finditer(r"rgba?\([^)]*\)|hsla?\([^)]*\)|#[0-9a-fA-F]{3,8}\b|\b[a-zA-Z]+\b", chunk):
            tokens.append(m.group(0))
    return tokens


def is_allowlisted(tell_num, snippet):
    for entry in ALLOWLIST:
        if entry["tell"] == tell_num and entry["pattern"].search(snippet):
            return True
    return False


def is_arrow_svg(svg_node):
    """Detect inline SVG arrow icons inside CTA buttons/links (not envelopes or illustrations)."""
    meta = " ".join([
        svg_node.attr("class"),
        svg_node.attr("id"),
        svg_node.attr("aria-label"),
        svg_node.attr("data-lucide"),
        svg_node.attr("data-icon"),
    ]).lower()
    if re.search(r"\barrow\b|arrow-?right|arrow-?up-?right|arrow-?left|chevron-?right", meta):
        return True
    shapes = list(svg_node.descendants_by_tag({"path", "polyline", "line", "polygon", "rect", "circle", "ellipse"}))
    # Complex or framed icons (e.g. envelope with <rect>, cameo with <ellipse>) are not bare arrows
    if any(s.tag in ("rect", "circle", "ellipse") for s in shapes):
        return False
    paths = [s.attr("d") for s in shapes if s.tag == "path" and s.attr("d")]
    has_line = any(s.tag == "line" for s in shapes)
    has_poly = any(s.tag == "polyline" for s in shapes)
    if has_line and has_poly and len(shapes) <= 4:
        return True
    for d in paths:
        # Horizontal or vertical shaft + chevron head in one path, e.g. "M2 12h17M12 5l7 7-7 7"
        if re.search(r"[mM][^mM]*[hHvV][^mM]*[mM][^mM]*[lL]", d) and len(paths) <= 2:
            return True
        # Two-segment chevron arrowhead paired with another shaft path (Lucide arrow-right / arrow-up-right)
        if len(paths) == 2 and re.search(r"[mM]\s*[\d.-]+[\s,]+[\d.-]+\s*[lLhHvV]", d):
            joined = " ".join(paths)
            if re.search(r"(?:[hH]\s*[\d.-]+|[lL]\s*[\d.-]+[\s,]+[\d.-]+)", joined) and re.search(
                r"(?:[lL]\s*[-+]?\d+(?:\.\d+)?[\s,]+[-+]?\d+(?:\.\d+)?[\s,]+[-+]?\d+(?:\.\d+)?[\s,]+[-+]?\d+|"
                r"[hH]\s*[-+]?\d+(?:\.\d+)?\s*[vV]\s*[-+]?\d+)",
                joined,
            ):
                return True
    # Single polyline + path shaft
    if paths and has_poly and len(shapes) <= 3:
        return True
    return False


def is_sparkle_svg(svg_node):
    meta = " ".join([
        svg_node.attr("class"),
        svg_node.attr("id"),
        svg_node.attr("aria-label"),
        svg_node.attr("data-lucide"),
        svg_node.attr("data-icon"),
    ]).lower()
    if re.search(r"sparkle|ai-?star|magic-?star", meta):
        return True
    for p in svg_node.descendants_by_tag({"path"}):
        d = re.sub(r"\s+", " ", p.attr("d")).strip()
        # Lucide sparkles / 4-point star paths
        if re.search(r"M9\.937\s*15\.5|M12\s*2[L\s].*22\s*12.*12\s*22.*2\s*12", d, re.I):
            return True
        if len(re.findall(r"[qQcC]", d)) >= 4 and re.search(r"M12\s*[012]\b", d):
            return True
    return False


def split_sentences(text):
    """Split visible prose into sentences without breaking domains, emails, or decimals."""
    # Protect email addresses, domains (RealWorld.fi, andremacedo.com), and numbers (99.9)
    protected = re.sub(r"\b[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}\b", "EMAILTOKEN", text)
    protected = re.sub(r"\b[A-Za-z0-9-]+\.(?:com|fi|org|io|ai|dev|net|co|app|html|js|css)\b", "DOMAINTOKEN", protected)
    protected = re.sub(r"\b\d+\.\d+\b", "NUMTOKEN", protected)
    protected = re.sub(r"\b(?:Mr|Mrs|Ms|Dr|St|No|vs|etc)\.", "ABBRTOKEN", protected, flags=re.I)
    # Only sentences terminated by explicit sentence punctuation (., !, ?)
    return [m.group(1).strip() for m in re.finditer(r"([^.!?]+[.!?])", protected)]


def word_count(sentence):
    return len(re.findall(r"[A-Za-z][A-Za-z'\''’-]*", sentence))


def check_html(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        raw = f.read()

    builder = DOMBuilder()
    builder.feed(raw)
    root = builder.root

    body_nodes = [n for n in root.iter_nodes() if n.tag == "body"]
    scope_root = body_nodes[0] if body_nodes else root

    # Parse all <style> blocks
    all_rules = []
    all_keyframes = {}
    for _line, css in builder.styles:
        rules, kfs = parse_css_blocks(css)
        all_rules.extend(rules)
        all_keyframes.update(kfs)

    # Collect CSS custom properties (all assigned values) and class->decls index
    css_vars = {}
    class_decls = {}
    for sel, body, in_kf in all_rules:
        if in_kf or sel == "@import":
            continue
        decls = parse_decls(body)
        for k, v in decls:
            if k.startswith("--"):
                css_vars.setdefault(k, []).append(v)
        for m in re.finditer(r"\.([A-Za-z_-][A-Za-z0-9_-]*)", sel):
            class_decls.setdefault(m.group(1), []).append((sel, decls))

    hits = []
    seen = set()

    def add_hit(tell_num, reason, snippet):
        snip = re.sub(r"\s+", " ", str(snippet)).strip()[:160]
        if is_allowlisted(tell_num, snip):
            return
        key = (tell_num, snip)
        if key in seen:
            return
        seen.add(key)
        hits.append((tell_num, reason, snip))

    # ── TELL 1: arrows on every button/link ──────────────────────────
    for n in scope_root.iter_nodes():
        if n.tag in ("a", "button") or n.attr("role") == "button":
            if n.is_hidden():
                continue
            txt = n.visible_text()
            if ARROW_GLYPH_RE.search(txt):
                add_hit(1, "arrow glyph on CTA/link", f"<{n.tag}> {txt}")
            for svg in n.descendants_by_tag({"svg"}):
                if is_arrow_svg(svg):
                    cls = n.attr("class")
                    ident = f"<{n.tag}" + (f" class=\"{cls}\"" if cls else "") + ">"
                    add_hit(1, "arrow SVG icon on CTA/link", f"{ident} {txt}")
                    break
    for sel, body, in_kf in all_rules:
        if in_kf:
            continue
        if re.search(r"::(?:after|before)", sel, re.I) and re.search(r"\b(?:a|button|\.btn|\.cta|\.link|\.go)\b", sel, re.I):
            for k, v in parse_decls(body):
                if k == "content" and CSS_ARROW_CONTENT_RE.search(v):
                    add_hit(1, "CSS arrow content on CTA/link", f"{sel} {{ content: {v} }}")

    # ── TELL 2: little dots between words (· separators) ─────────────
    for n in scope_root.iter_visible():
        for part in n.text_parts:
            if isinstance(part, str) and DOT_SEP_RE.search(part):
                add_hit(2, "middle-dot word separator in visible text", part.strip())
    for sel, body, in_kf in all_rules:
        if in_kf:
            continue
        if re.search(r"::(?:after|before)", sel, re.I):
            for k, v in parse_decls(body):
                if k == "content" and CSS_DOT_CONTENT_RE.search(v):
                    add_hit(2, "CSS middle-dot separator content", f"{sel} {{ content: {v} }}")

    # ── TELL 3: eyebrow/kicker labels above headings ─────────────────
    for n in scope_root.iter_nodes():
        if n.tag in ("script", "style", "svg") or n.is_hidden():
            continue
        meta = " ".join([n.attr("class"), n.attr("id")])
        if EYEBROW_CLASS_RE.search(meta):
            add_hit(3, "eyebrow/kicker class or id", f"<{n.tag} class=\"{n.attr('\''class'\'')}\"> {n.visible_text()}")
        # Structural check: short uppercase tracked label immediately preceding h1/h2/h3
        kids = [c for c in n.children if c.tag not in ("script", "style") and not c.is_hidden()]
        for idx in range(len(kids) - 1):
            cur, nxt = kids[idx], kids[idx + 1]
            if nxt.tag in ("h1", "h2", "h3") or nxt.attr("role") == "heading":
                if cur.tag in ("p", "span", "div", "small", "label"):
                    ct = cur.visible_text()
                    if 2 <= len(ct) <= 60:
                        decls_all = list(parse_decls(cur.attr("style")))
                        for cl in cur.classes():
                            for _s, ds in class_decls.get(cl, []):
                                decls_all.extend(ds)
                        has_upper = any(k == "text-transform" and "uppercase" in v.lower() for k, v in decls_all)
                        has_track = any(
                            k == "letter-spacing" and re.search(r"0?\.[0-9]+em|[1-9](?:\.\d+)?px", v, re.I)
                            for k, v in decls_all
                        )
                        if has_upper and has_track:
                            add_hit(3, "uppercase tracked eyebrow above heading", f"<{cur.tag}> {ct}")

    # ── TELL 4: cream or off-white page/section backgrounds ──────────
    LAYOUT_SEL_RE = re.compile(
        r"(?:^|[\s,>+~])(?::root|html|body|main|section|article|header|footer|aside|div|"
        r"\.(?:page|hero|section|band|container|wrapper|card|panel|plate|surface|content|layout|wrap|sheet|box))\b",
        re.I,
    )
    for sel, body, in_kf in all_rules:
        if in_kf or sel == "@import":
            continue
        if not LAYOUT_SEL_RE.search(sel):
            continue
        for k, v in parse_decls(body):
            if k in ("background", "background-color"):
                for tok in extract_color_tokens(v, css_vars):
                    if is_cream_or_offwhite_color(tok):
                        add_hit(4, "cream/off-white background", f"{sel} {{ {k}: {v} }}")
                        break
            elif k.startswith("--") and BG_VAR_RE.match(k) and not FG_VAR_RE.match(k):
                for tok in extract_color_tokens(v, css_vars):
                    if is_cream_or_offwhite_color(tok):
                        add_hit(4, "cream/off-white background variable", f"{sel} {{ {k}: {v} }}")
                        break
    for n in scope_root.iter_nodes():
        if n.tag in ("body", "main", "section", "article", "header", "footer", "aside", "div") and n.attr("style"):
            for k, v in parse_decls(n.attr("style")):
                if k in ("background", "background-color"):
                    for tok in extract_color_tokens(v, css_vars):
                        if is_cream_or_offwhite_color(tok):
                            add_hit(4, "cream/off-white inline background", f"<{n.tag} style=\"{k}:{v}\">")
                            break

    # ── TELL 5: one italic word in a headline ────────────────────────
    for n in scope_root.iter_nodes():
        if n.is_hidden():
            continue
        if n.tag in ("h1", "h2", "h3", "h4") or n.attr("role") == "heading" or re.search(r"\b(?:headline|hero-?title|display-?title)\b", n.attr("class"), re.I):
            full_txt = n.visible_text()
            if not full_txt:
                continue
            for ch in n.descendants_by_tag({"em", "i", "span"}):
                ct = ch.visible_text()
                if not ct or len(ct) >= len(full_txt):
                    continue
                is_ital = ch.tag in ("em", "i")
                if not is_ital:
                    decls_all = list(parse_decls(ch.attr("style")))
                    for cl in ch.classes():
                        for _s, ds in class_decls.get(cl, []):
                            decls_all.extend(ds)
                    if any(k == "font-style" and re.search(r"italic|oblique", v, re.I) for k, v in decls_all):
                        is_ital = True
                    if "italic" in ch.classes():
                        is_ital = True
                if is_ital:
                    add_hit(5, "italic word inside headline", f"<{n.tag}> {full_txt} (<{ch.tag}>{ct}</{ch.tag}>)")
                    break

    # ── TELL 6: sparkle icons (✦ ✨) ─────────────────────────────────
    for n in scope_root.iter_nodes():
        if n.tag in ("script", "style", "noscript", "template") or n.is_hidden():
            continue
        if n.tag == "svg":
            if is_sparkle_svg(n):
                add_hit(6, "sparkle SVG icon", f"<svg class=\"{n.attr('\''class'\'')}\">")
    for n in scope_root.iter_visible():
        for part in n.text_parts:
            if isinstance(part, str) and SPARKLE_GLYPH_RE.search(part):
                add_hit(6, "sparkle glyph in visible text", part.strip())
    for sel, body, in_kf in all_rules:
        if in_kf:
            continue
        for k, v in parse_decls(body):
            if k == "content" and CSS_SPARKLE_CONTENT_RE.search(v):
                add_hit(6, "sparkle glyph in CSS content", f"{sel} {{ content: {v} }}")

    # ── TELL 7: everything in a card ─────────────────────────────────
    card_classed = []
    card_styled = []
    card_css_classes = set()
    for cl, rules_list in class_decls.items():
        has_radius = False
        has_chrome = False
        for _s, ds in rules_list:
            for k, v in ds:
                if k == "border-radius":
                    m = re.search(r"(\d+(?:\.\d+)?)(px|rem|em)", v)
                    if m:
                        val = float(m.group(1))
                        unit = m.group(2)
                        if (unit == "px" and val >= 6) or (unit in ("rem", "em") and val >= 0.375):
                            has_radius = True
                if k in ("border", "box-shadow") and not re.fullmatch(r"none|0", v.strip().lower()):
                    has_chrome = True
        if has_radius and has_chrome:
            card_css_classes.add(cl)

    for n in scope_root.iter_nodes():
        if n.tag not in ("div", "article", "section", "li") or n.is_hidden():
            continue
        cls_str = n.attr("class")
        if CARD_CLASS_RE.search(cls_str):
            card_classed.append(n)
        else:
            cls_set = set(n.classes())
            tw_card = ("rounded-lg" in cls_set or "rounded-xl" in cls_set or "rounded-2xl" in cls_set) and (
                "border" in cls_set or any(c.startswith("shadow") for c in cls_set)
            )
            if tw_card or (cls_set & card_css_classes):
                card_styled.append(n)
    if len(card_classed) >= 4:
        add_hit(7, f"everything in a card ({len(card_classed)} card-classed blocks)", f"{len(card_classed)} elements with card class")
    elif len(card_styled) >= 4:
        add_hit(7, f"everything in a card ({len(card_styled)} bordered/rounded card boxes)", f"{len(card_styled)} bordered rounded containers")

    # ── TELL 8: the word "quiet" (visible text only) ─────────────────
    body_text_nodes = []
    for n in scope_root.iter_visible():
        for part in n.text_parts:
            if isinstance(part, str) and part.strip():
                body_text_nodes.append((n, part.strip()))

    for n, txt in body_text_nodes:
        if re.search(r"\bquiet(?:ly|ness|er|est)?\b", txt, re.I):
            add_hit(8, "word '\''quiet'\'' in visible text", txt)

    # ── TELL 9: numbered sections (01/02/03) ─────────────────────────
    standalone_zero_nums = []
    for n in scope_root.iter_nodes():
        if n.is_hidden() or n.tag in ("script", "style", "svg"):
            continue
        if n.tag in ("h1", "h2", "h3", "h4", "h5", "h6") or n.attr("role") == "heading":
            t = n.visible_text()
            if re.match(r"^(?:0[1-9]\b|§\s*\d+|No\.\s*\d+\b)", t):
                add_hit(9, "numbered section heading", f"<{n.tag}> {t}")
        elif NUM_CLASS_RE.search(" ".join([n.attr("class"), n.attr("id")])):
            t = n.visible_text()
            if re.fullmatch(r"0[1-9]\.?", t):
                add_hit(9, "numbered section label", f"<{n.tag} class=\"{n.attr('\''class'\'')}\"> {t}")
        elif n.tag in ("span", "div", "p", "small") and not n.children:
            t = n.visible_text()
            if re.fullmatch(r"0[1-9]\.?", t):
                standalone_zero_nums.append(t)
    if len(set(standalone_zero_nums)) >= 2:
        add_hit(9, "sequential 01/02 section numbers", ", ".join(sorted(set(standalone_zero_nums))[:6]))

    # ── TELL 10: pulsing green status dots, "all systems nominal" ────
    NOMINAL_RE = re.compile(
        r"\b(?:all\s+systems\s+nominal|all\s+systems\s+operational|systems\s+nominal|"
        r"available\s+for\s+(?:work|hire|projects|commissions|freelance|consulting)|"
        r"open\s+to\s+(?:work|opportunities|new\s+projects)|"
        r"status:\s*(?:online|nominal|operational|active))\b",
        re.I,
    )
    for n in scope_root.iter_nodes():
        if n.is_hidden() or n.tag in ("script", "style", "svg"):
            continue
        if n.tag in ("p", "span", "div", "a", "button", "small", "li", "header", "footer"):
            if not any(c.tag in ("p", "div", "section", "article") for c in n.children):
                t = n.visible_text()
                if t and NOMINAL_RE.search(t):
                    add_hit(10, "stock status badge copy", t)
        cls_str = n.attr("class")
        cls_set = set(n.classes())
        if ("animate-pulse" in cls_set or "animate-ping" in cls_set) and (
            STATUS_CLASS_RE.search(cls_str) or "rounded-full" in cls_set
        ):
            add_hit(10, "pulsing status dot element", f"<{n.tag} class=\"{cls_str}\">")
    pulse_kf_names = {
        name for name, body in all_keyframes.items()
        if re.search(r"pulse|ping|blink|beacon|status", name, re.I)
        or (re.search(r"opacity|scale|box-shadow", body, re.I) and "transform" in body.lower())
    }
    def _pulse_dot_props(dmap):
        anim = (dmap.get("animation", "") + " " + dmap.get("animation-name", "")).strip()
        has_pulse = bool(anim) and (
            any(re.search(r"\b" + re.escape(kfn) + r"\b", anim) for kfn in pulse_kf_names)
            or bool(re.search(r"pulse|ping|blink|beacon", anim, re.I))
        )
        is_dot = bool(re.search(r"50%|999", dmap.get("border-radius", ""))) and bool(
            re.search(r"\b(?:[4-9]|1[0-6])px\b", dmap.get("width", "") + " " + dmap.get("height", ""))
        )
        return anim, has_pulse, is_dot

    for sel, body, in_kf in all_rules:
        if in_kf:
            continue
        dmap = dict(parse_decls(body))
        anim, has_pulse, is_dot = _pulse_dot_props(dmap)
        if has_pulse and (STATUS_CLASS_RE.search(sel) or (is_dot and GREEN_COLOR_RE.search(body))):
            add_hit(10, "pulsing status dot CSS", f"{sel} {{ animation: {anim} }}")
    for cl, rules_list in class_decls.items():
        merged = {k: v for _s, ds in rules_list for k, v in ds}
        anim, has_pulse, is_dot = _pulse_dot_props(merged)
        if has_pulse and is_dot and GREEN_COLOR_RE.search(" ".join(merged.values())):
            add_hit(10, "pulsing green status dot class", f".{cl} {{ animation: {anim} }}")

    # ── TELL 11: blurry glow blobs behind the hero ───────────────────
    for sel, body, in_kf in all_rules:
        if in_kf:
            continue
        decls = parse_decls(body)
        dmap = {k: v for k, v in decls}
        filt = dmap.get("filter", "")
        m_blur = re.search(r"blur\(\s*(\d+(?:\.\d+)?)px\s*\)", filt, re.I)
        blur_px = float(m_blur.group(1)) if m_blur else 0.0
        if blur_px >= 30:
            add_hit(11, f"blurry glow blob (blur {blur_px:g}px)", f"{sel} {{ filter: {filt} }}")
        elif blur_px >= 20 and re.search(r"absolute|fixed", dmap.get("position", ""), re.I) and (
            "radial-gradient" in body.lower() or "50%" in dmap.get("border-radius", "")
        ):
            add_hit(11, f"positioned blurry glow blob (blur {blur_px:g}px)", f"{sel} {{ filter: {filt} }}")
        elif GLOW_CLASS_RE.search(sel) and ("blur(" in body.lower() or "radial-gradient" in body.lower()):
            add_hit(11, "hero glow/blob CSS rule", f"{sel}")
    for n in scope_root.iter_nodes():
        if n.is_hidden():
            continue
        cls_str = n.attr("class") + " " + n.attr("id")
        cls_set = set(n.classes())
        if ("blur-2xl" in cls_set or "blur-3xl" in cls_set) and (
            GLOW_CLASS_RE.search(cls_str) or "rounded-full" in cls_set or "absolute" in cls_set
        ):
            add_hit(11, "blurry glow blob Tailwind element", f"<{n.tag} class=\"{n.attr('\''class'\'')}\">")
        st = n.attr("style")
        if st:
            m_blur = re.search(r"blur\(\s*(\d+(?:\.\d+)?)px\s*\)", st, re.I)
            if m_blur and float(m_blur.group(1)) >= 30:
                add_hit(11, "inline blurry glow blob", f"<{n.tag} style=\"{st[:100]}\">")

    # ── TELL 12: Instrument Serif ────────────────────────────────────
    INST_SERIF_RE = re.compile(r"instrument(?:[\s+_-]|%20)*serif", re.I)
    for lk in builder.links:
        href = lk.attr("href")
        if INST_SERIF_RE.search(href):
            add_hit(12, "Instrument Serif font link", href)
    for _line, css in builder.styles:
        clean_css = strip_css_comments(css)
        m = INST_SERIF_RE.search(clean_css)
        if m:
            start = max(0, m.start() - 30)
            end = min(len(clean_css), m.end() + 40)
            add_hit(12, "Instrument Serif in CSS", clean_css[start:end])
    for n in scope_root.iter_nodes():
        st = n.attr("style")
        if st and INST_SERIF_RE.search(st):
            add_hit(12, "Instrument Serif in inline style", st)

    # ── TELL 13: colored left borders on blocks/quotes ───────────────
    def is_accent_left_border(decls_list, sel=""):
        dmap = {k: v for k, v in decls_list}
        bl = dmap.get("border-left") or dmap.get("border-inline-start") or ""
        blw = dmap.get("border-left-width") or dmap.get("border-inline-start-width") or ""
        blc = dmap.get("border-left-color") or dmap.get("border-inline-start-color") or ""
        # Skip CSS triangles (width:0 + transparent top/bottom borders)
        if re.fullmatch(r"0(?:px)?", dmap.get("width", "").strip()) and "transparent" in dmap.get("border-top", "").lower():
            return None
        # Skip CSS pause-icon pseudo-elements (::before/::after with content:"" and matching border-left & border-right)
        if re.search(r"::(?:before|after)", sel, re.I) and dmap.get("content", "").strip() in ("\"\"", "'\'''\''"):
            if bl and dmap.get("border-right") == bl:
                return None
        if bl and not re.fullmatch(r"none|0(?:px)?", bl.strip().lower()):
            m = re.search(r"(\d+(?:\.\d+)?)px", bl)
            if m and float(m.group(1)) >= 2 and "transparent" not in bl.lower():
                return f"border-left: {bl}"
        if blw and blc and "transparent" not in blc.lower():
            m = re.search(r"(\d+(?:\.\d+)?)px", blw)
            if m and float(m.group(1)) >= 2:
                return f"border-left-width: {blw}; border-left-color: {blc}"
        return None

    for sel, body, in_kf in all_rules:
        if in_kf:
            continue
        hit_decl = is_accent_left_border(parse_decls(body), sel)
        if hit_decl:
            add_hit(13, "colored left border on block/quote", f"{sel} {{ {hit_decl} }}")
    for n in scope_root.iter_nodes():
        if n.is_hidden() or not n.attr("style"):
            continue
        hit_decl = is_accent_left_border(parse_decls(n.attr("style")), n.tag)
        if hit_decl:
            add_hit(13, "inline colored left border on block/quote", f"<{n.tag} style=\"{hit_decl}\">")

    # ── TELL 14: three icon cards in a row ───────────────────────────
    three_col_classes = set()
    for cl, rules_list in class_decls.items():
        for _s, ds in rules_list:
            for k, v in ds:
                if k == "grid-template-columns" and re.search(r"repeat\(\s*3\s*,|1fr\s+1fr\s+1fr", v, re.I):
                    three_col_classes.add(cl)

    def has_icon_and_title(el):
        has_icon = any(
            d.tag in ("svg", "img")
            or (d.tag == "i" and bool(d.attr("class")))
            or bool(re.search(r"\bicon\b", d.attr("class"), re.I))
            for d in el.iter_nodes()
            if d is not el
        )
        has_title = any(
            d.tag in ("h2", "h3", "h4", "h5", "strong", "b")
            or bool(re.search(r"\b(?:title|heading)\b", d.attr("class"), re.I))
            for d in el.iter_nodes()
            if d is not el
        )
        return has_icon and has_title

    for n in scope_root.iter_nodes():
        if n.tag not in ("div", "section", "ul", "ol") or n.is_hidden():
            continue
        kids = [c for c in n.children if c.tag in ("div", "article", "li", "section") and not c.is_hidden()]
        if len(kids) < 3:
            continue
        cls_set = set(n.classes())
        is_3col = (
            bool(cls_set & three_col_classes)
            or any(c in cls_set for c in ("grid-cols-3", "md:grid-cols-3", "lg:grid-cols-3"))
            or bool(re.search(r"grid-template-columns\s*:\s*(?:repeat\(\s*3\s*,|1fr\s+1fr\s+1fr)", n.attr("style"), re.I))
        )
        icon_card_kids = [c for c in kids if has_icon_and_title(c)]
        if len(icon_card_kids) == 3 and (len(kids) == 3 or is_3col):
            add_hit(14, "three icon cards in a row", f"<{n.tag} class=\"{n.attr('\''class'\'')}\"> with 3 icon cards")

    # ── TELL 15: pill badges above the headline ──────────────────────
    pill_css_classes = set()
    for cl, rules_list in class_decls.items():
        for _s, ds in rules_list:
            for k, v in ds:
                if k == "border-radius" and re.search(r"(?:999\d*|50|100)px|99em|2em", v, re.I):
                    pill_css_classes.add(cl)

    for h1 in scope_root.iter_nodes():
        if h1.tag != "h1" or h1.is_hidden() or not h1.parent:
            continue
        siblings = [c for c in h1.parent.children if c.tag not in ("script", "style") and not c.is_hidden()]
        if h1 not in siblings:
            continue
        h1_idx = siblings.index(h1)
        for prev in siblings[:h1_idx]:
            txt = prev.visible_text()
            if not txt or len(txt) > 80:
                continue
            cls_str = prev.attr("class") + " " + prev.attr("id")
            cls_set = set(prev.classes())
            is_pill = (
                bool(PILL_CLASS_RE.search(cls_str))
                or "rounded-full" in cls_set
                or bool(cls_set & pill_css_classes)
                or bool(re.search(r"border-radius\s*:\s*(?:999\d*|50|100)px", prev.attr("style"), re.I))
            )
            if is_pill:
                add_hit(15, "pill badge above headline", f"<{prev.tag} class=\"{prev.attr('\''class'\'')}\"> {txt}")

    # ── TELL 16: the word "real" as emphasis (visible text only) ─────
    for n, txt in body_text_nodes:
        if re.search(r"\breal\b", txt, re.I):
            add_hit(16, "word '\''real'\'' in visible text", txt)

    # ── TELL 17: made-up stats (visible text only) ───────────────────
    STAT_PATTERNS = [
        re.compile(r"\b99\.9\d*%"),
        re.compile(r"\b100%\s+(?:uptime|satisfaction|guaranteed|authentic|organic|custom|human|bespoke)\b", re.I),
        re.compile(r"\b(?:[2-9]|[1-9]\d+)x\s+(?:faster|better|more|growth|roi|speed|productivity|efficiency|impact|output|return)\b", re.I),
        re.compile(
            r"\b\d{1,3}(?:,\d{3})*[kKmMbB]?\+\s+(?:clients|customers|projects|users|teams|companies|brands|downloads|"
            r"hours|countries|years|reviews|deployments|apps|sites|products|founders|enterprises|happy|trusted|shipped)\b",
            re.I,
        ),
        re.compile(r"\b(?:4\.[89]|5\.0)\s*/\s*5\b"),
    ]
    for n in scope_root.iter_nodes():
        if n.is_hidden() or n.tag in ("script", "style", "svg"):
            continue
        if n.tag in ("p", "span", "div", "li", "dd", "h2", "h3", "h4", "strong", "b"):
            if not any(c.tag in ("p", "div", "section", "article", "li") for c in n.children):
                t = n.visible_text()
                if not t:
                    continue
                for pat in STAT_PATTERNS:
                    if pat.search(t):
                        add_hit(17, "vanity/made-up stat in visible text", t)
                        break
        if STATS_CLASS_RE.search(n.attr("class") + " " + n.attr("id")):
            t = n.visible_text()
            if re.search(r"(?:\d+\+|\d+(?:\.\d+)?%|\$\d+[kKmMbB]\+?|\b\d+x\b)", t):
                add_hit(17, "vanity stat block", f"<{n.tag} class=\"{n.attr('\''class'\'')}\"> {t}")

    # ── TELL 18: two-word sentences as a copy device ─────────────────
    all_two_word = []
    for n in scope_root.iter_nodes():
        if n.is_hidden() or n.tag not in ("p", "h1", "h2", "h3", "h4", "li", "dd", "blockquote", "figcaption"):
            continue
        t = n.visible_text()
        if not t:
            continue
        sents = split_sentences(t)
        run = []
        for s in sents:
            if is_allowlisted(18, s):
                run = []
                continue
            if word_count(s) == 2:
                run.append(s)
                all_two_word.append(s)
                if len(run) >= 2:
                    add_hit(18, "consecutive two-word sentences copy device", " ".join(run))
            else:
                run = []
    if len(all_two_word) >= 3:
        add_hit(18, f"repeated two-word sentences ({len(all_two_word)} across copy)", " / ".join(all_two_word[:5]))

    # ── TELL 19: sections fading/sliding in on scroll ────────────────
    for n in scope_root.iter_nodes():
        for attr_name in ("data-aos", "data-scroll-reveal", "data-reveal", "data-sal"):
            if attr_name in n.attrs:
                add_hit(19, f"scroll-reveal attribute {attr_name}", f"<{n.tag} {attr_name}=\"{n.attr(attr_name)}\">")
    for _line, js in builder.scripts:
        if re.search(r"\bIntersectionObserver\b", js) and re.search(
            r"reveal|visible|in-?view|fade|slide|animate|opacity|translate|isIntersecting", js, re.I
        ):
            add_hit(19, "IntersectionObserver scroll-reveal script", "IntersectionObserver reveal handler in <script>")
        m = re.search(r"\b(?:AOS\.init|ScrollReveal|ScrollTrigger|new\s+WOW)\b", js)
        if m:
            add_hit(19, "scroll-reveal library in <script>", m.group(0))
    for sel, body, in_kf in all_rules:
        if in_kf:
            continue
        bl = body.lower()
        if SCROLL_REVEAL_CLASS_RE.search(sel) and "opacity" in bl and ("translate" in bl or "transition" in bl):
            add_hit(19, "scroll-reveal CSS class", f"{sel}")
        if re.search(r"animation-timeline\s*:\s*(?:view|scroll)\(", bl):
            add_hit(19, "scroll-driven reveal animation CSS", f"{sel} {{ animation-timeline }}")

    # ── TELL 20: dithering ───────────────────────────────────────────
    for n in root.iter_nodes():
        if n.tag == "feturbulence":
            add_hit(20, "SVG feTurbulence noise/dither filter", "<feTurbulence>")
        cls_str = n.attr("class") + " " + n.attr("id")
        if re.search(r"\b(?:dither|dithered|film-?grain|grain-?overlay|noise-?overlay|bayer)\b", cls_str, re.I):
            add_hit(20, "dither/grain overlay element", f"<{n.tag} class=\"{n.attr('\''class'\'')}\">")
    for sel, body, in_kf in all_rules:
        if in_kf:
            continue
        if re.search(r"feturbulence|dither|bayer|film-?grain|noise-?overlay", sel + " " + body, re.I):
            add_hit(20, "dither/noise filter in CSS", f"{sel}")
    for _line, js in builder.scripts:
        m = re.search(r"\b(?:bayerMatrix|bayer4|bayer8|floydSteinberg|atkinsonDither|orderedDither|applyDither|ditherImage)\b", js, re.I)
        if m:
            add_hit(20, "dithering routine in <script>", m.group(0))

    hits.sort(key=lambda h: (h[0], h[1], h[2]))
    for tell_num, reason, snippet in hits:
        print(f"TELL {tell_num}: {reason} | {snippet}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(check_html(sys.argv[1]))
'

exec /usr/bin/env PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -I -B -c "$PY_CODE" "$HTML_FILE"
