"""Line-oriented Markdown subset. Offsets always refer to the original string."""
import html
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from .paths import absolute

DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
SCHEME = re.compile(r"^[a-zA-Z][\w+.-]*:")
FENCE = re.compile(r" {0,3}(?:(`{3,})[^`]*|(~{3,}).*)$")
CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
START = re.compile(r"(?<!\\)!?\[(?:\\.|[^\[\]\\]|\[[^\[\]]*\])*\]\([ \t]*")
DEFINITION = re.compile(r" {0,3}\[[^\]]+\]:[ \t]*")
TAIL = re.compile(r"""(?:[ \t]+(?:"[^"]*"|'[^']*'|\([^)]*\)))?[ \t]*\)""")
DEF_TAIL = re.compile(r"""(?:[ \t]+(?:"[^"]*"|'[^']*'|\([^)]*\)))?[ \t]*$""")
IMG_START = re.compile(r"(?<!\\)!\[(?:\\.|[^\[\]\\])*\]\([ \t]*")
AUTO = re.compile(r"<((?:file:/|[a-z]:[\\/])[^<>]+)>", re.I)
TAG = re.compile(r"<(?:a|h[1-6]|span|div)\b[^>]*>", re.I)
ATTR = re.compile(r"""\s(?:name|id)\s*=\s*(["'])(.*?)\1""", re.I)


@dataclass(frozen=True)
class Reference:
    line: int
    start: int
    end: int
    raw: str
    destination: str
    bracketed: bool = False
    code: bool = False
    raw_start: int = 0
    raw_end: int = 0


def mask(line, start, end):
    return line[:start] + " " * (end - start) + line[end:]


def content_lines(body):
    fence = ""
    comment = False
    for number, original in enumerate(body.splitlines(keepends=True), 1):
        line = original.rstrip("\r\n")
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", line):
                fence = ""
            line = ""
        elif not comment and (match := FENCE.match(line)):
            fence = match[1] or match[2]
            line = ""
        else:
            probe = line
            if not comment and "`" in probe:
                for span in CODE.finditer(probe):
                    probe = mask(probe, *span.span())
            pos = 0
            while comment or "<!--" in probe[pos:]:
                start = pos if comment else probe.index("<!--", pos)
                end = line.find("-->", start if comment else start + 4)
                comment = end == -1
                pos = len(line) if comment else end + 3
                line = mask(line, start, pos)
                probe = mask(probe, start, pos)
                if comment:
                    break
        yield number, original, line


def bounds(line, start):
    if line.startswith("<", start):
        end = line.find(">", start + 1)
        if end > start + 1:
            return start + 1, end, end + 1
        return None
    depth = 0
    i = start
    while i < len(line):
        char = line[i]
        if char == "\\" and line[i + 1:i + 2] in ("(", ")"):
            i += 2
            continue
        if not depth and (char.isspace() or char == ")"):
            break
        depth += (char == "(") - (char == ")")
        i += 1
    if not depth and i > start:
        return start, i, i
    return None


def line_references(number, original, visible, check_code_paths=False):
    line = visible
    for span in CODE.finditer(visible):
        if check_code_paths and (DRIVE.match(span[2]) or span[2].lower().startswith("file:///")):
            yield Reference(number, *span.span(2), span[0], span[2], code=True,
                            raw_start=span.start(), raw_end=span.end())
        line = mask(line, *span.span())
    definition = DEFINITION.match(line)
    if definition:
        result = bounds(line, definition.end())
        if result and DEF_TAIL.match(line, result[2]):
            start, end, tail = result
            yield Reference(number, start, end, original[definition.start():tail],
                            original[start:end], end != tail,
                            raw_start=definition.start(), raw_end=tail)
            line = mask(line, definition.start(), tail)
    consumed = 0
    for match in START.finditer(line):
        if match.start() < consumed:
            continue
        result = bounds(line, match.end())
        if not result:
            continue
        start, end, tail = result
        close = TAIL.match(line, tail)
        if not close:
            continue
        consumed = close.end()
        if not original[match.start():match.start() + 1] == "!":
            label_slice = line[match.start() + 1:match.end() - 2]
            inner_offset = match.start() + 1
            for img in IMG_START.finditer(label_slice):
                img_res = bounds(label_slice, img.end())
                if not img_res:
                    continue
                is_, ie_, it_ = img_res
                img_close = TAIL.match(label_slice, it_)
                if not img_close:
                    continue
                yield Reference(
                    number,
                    inner_offset + is_,
                    inner_offset + ie_,
                    original[inner_offset + img.start():inner_offset + img_close.end()],
                    original[inner_offset + is_:inner_offset + ie_],
                    ie_ != it_,
                    raw_start=inner_offset + img.start(),
                    raw_end=inner_offset + img_close.end(),
                )
        yield Reference(number, start, end, original[match.start():consumed],
                        original[start:end], end != tail,
                        raw_start=match.start(), raw_end=consumed)
        line = mask(line, match.start(), consumed)
    for auto in AUTO.finditer(line):
        yield Reference(number, *auto.span(1), auto[0], auto[1], True,
                        raw_start=auto.start(), raw_end=auto.end())


def references(body, check_code_paths=False):
    for args in content_lines(body):
        yield from sorted(line_references(*args, check_code_paths), key=lambda ref: ref.start)


def local_target(destination, source, code=False):
    text = destination if code else html.unescape(destination)
    if text.lower().startswith("file:"):
        try:
            uri = urlsplit(text)
            if uri.netloc.lower() not in ("", "localhost"):
                return None
            decoded = unquote(uri.path).replace("\\", "/")
            if not decoded.startswith("/") or decoded.startswith("//"):
                return None
            path = url2pathname(uri.path)
        except (OSError, ValueError):
            return None
        fragment, kind = uri.fragment, "file"
        if os.name == "nt" and not DRIVE.match(path):
            return None
        if os.name != "nt" and DRIVE.match(path.lstrip("/")):
            return None
    else:
        text, _, fragment = (text, "", "") if code else text.partition("#")
        path = text if code else unquote(text.partition("?")[0])
        if DRIVE.match(path):
            if os.name != "nt":
                return None
            kind = "absolute"
        elif code or path.startswith(("/", "\\")) or SCHEME.match(path):
            return None
        else:
            kind = "relative"
            path = re.sub(r"\\([()])", r"\1", path)
        path = path.replace("\\", "/")
    if "\0" in path or path.startswith(("//", "\\\\")):
        return None
    return (absolute(Path(path), source.parent) if path else source, unquote(fragment), kind)


def slug(value):
    value = re.sub(r"<[^>]*>", "", value)
    value = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"(?<!\w)(_+)(\S.*?)\1(?!\w)", r"\2", value)
    return "".join("-" if c == " " else c for c in html.unescape(value).lower().strip()
                   if c in " -_" or unicodedata.category(c)[0] in "LMN")


def anchors(body):
    headings = set()
    next_number = {}
    previous = ""
    for _, _, line in content_lines(body):
        for tag in TAG.finditer(CODE.sub("", line)):
            headings.update(html.unescape(a[2]) for a in ATTR.finditer(tag[0]))
        line = re.sub(r"^(?: {0,3}(?:>[ \t]?|(?:[-*+]|\d+[.)])[ \t]+))+", "", line)
        atx = re.match(r" {0,3}#{1,6}[ \t]+(.*)", line)
        if atx:
            value = re.sub(r"\s+#+\s*$", "", atx[1])
        elif previous and re.fullmatch(r" {0,3}(?:=+|-+)\s*", line):
            value = previous
        else:
            previous = "" if line.startswith(("    ", "\t")) else line.strip()
            continue
        base = candidate = slug(value)
        n = next_number.get(base, 1)
        while candidate in headings:
            candidate = f"{base}-{n}"
            n += 1
        headings.add(candidate)
        next_number[base] = n
        previous = ""
    return headings
