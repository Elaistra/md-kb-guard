"""Plan first, then rename and apply verified replacements with an undo journal."""
import codecs
import csv
import difflib
import io
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .checker import Checker, blocking, read_baseline
from .markdown_parser import content_lines, line_references, local_target
from .paths import (absolute, atomic_write, check_device, is_junction, is_link_or_reparse,
                    nearest_existing_parent, norm_case, path_key, read_markdown, regular,
                    snapshot, unsafe_path, within)
from .scope import MARKDOWN, PRIVATE_NAME, walk_error

TEXT = {".py", ".sh", ".bat", ".cmd", ".ps1", ".txt", ".toml", ".json", ".yaml",
        ".yml", ".js", ".ts", ".html", ".css", ".ini", ".rst", ".csv", ".tsv"}
ESCAPE = re.compile(r"%(?:20|[89A-Fa-f][0-9A-Fa-f])")


def mapped(path, source, destination):
    return destination.joinpath(*path.parts[len(source.parts):]) if within(path, source) else path


def check_junctions(scope, source):
    for root in scope.junctions:
        if not root.exists():
            continue
        if unsafe_path(root):
            raise ValueError(f"Unsafe junction search root: {root}")
        for folder, dirs, _ in os.walk(root, followlinks=False, onerror=walk_error):
            for name in dirs.copy():
                entry = Path(folder) / name
                if is_junction(entry) or is_link_or_reparse(entry):
                    dirs.remove(name)
                    try:
                        resolved = entry.resolve()
                    except (OSError, RuntimeError):
                        continue
                    if within(resolved, source):
                        raise ValueError(f"Linked directory points into move: {entry}")


def guard(scope, source, destination):
    check_device(source, destination)
    if os.path.lexists(destination) or within(destination, source):
        raise ValueError(f"Destination exists or is inside source: {destination}")
    for protected in (*scope.protected, scope.file, scope.log, scope.baseline):
        if protected and any(within(p, protected) or within(protected, p)
                             for p in (source, destination)):
            raise ValueError(f"Protected move path: {protected}")

    def inspect(path):
        target = mapped(path, source, destination)
        if scope.region(path) != "editable" or scope.region(target) != "editable":
            raise ValueError(f"Move crosses an editable boundary: {path} -> {target}")
        if is_link_or_reparse(path):
            raise ValueError(f"Linked move entry: {path}")
        info = os.lstat(path)
        if not stat.S_ISDIR(info.st_mode) and (
                not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise ValueError(f"Special file or hard link: {path}")

    inspect(source)
    if source.is_dir():
        check_junctions(scope, source)
        for folder, dirs, files in os.walk(source, followlinks=False, onerror=walk_error):
            for name in dirs + files:
                inspect(Path(folder) / name)


def absolute_pattern(source):
    """Match a full path prefix, including a literal POSIX root boundary."""
    sep = r"(?:[/\\]|%2[fF]|%5[cC])"
    value = source.as_posix()
    prefix = sep if value.startswith("/") else ""
    def component(part):
        pieces = []
        for char in part:
            encoded = "".join(f"%{b:02X}" for b in char.encode())
            pieces.append(f"(?:{re.escape(char)}|{encoded}|{encoded.lower()})")
        return "".join(pieces)
    body = (sep + "+").join(component(x) for x in value.split("/") if x)
    return re.compile(r"(?<![\w%./\\:])" + prefix + body +
                      rf"""(?=$|{sep}|[\s#?'"`)\]>,;，。])""",
                      re.I if norm_case("A") == "a" else 0)


def format_path(text, sample):
    if ESCAPE.search(sample):
        return quote(text, safe="/:\\")
    return text.replace("%", "%25").replace("#", "%23").replace("&", "%26").replace("?", "%3F")


def file_uri(path, sample):
    value = format_path(path.as_posix(), sample)
    return ("file://" if value.startswith("/") else "file:///") + value


def rewritten_target(ref, source, new_source, old_root, new_root):
    parsed = local_target(ref.destination, source, ref.code)
    if not parsed:
        return ref.destination
    target, _, kind = parsed
    moved = mapped(target, old_root, new_root)
    reparsed = local_target(ref.destination, new_source, ref.code)
    if reparsed and path_key(reparsed[0]) == path_key(moved):
        return ref.destination

    if ref.code:
        old, suffix = ref.destination, ""
    else:
        old, suffix = re.match(r"^([^?#]*)(.*)$", ref.destination).groups()
    if kind == "file":
        text = file_uri(moved, old)
    else:
        sep = "\\" if "\\" in old and "/" not in old else "/"
        if kind == "relative":
            text = os.path.relpath(moved, new_source.parent)
            if old.startswith(("./", ".\\")) and text.split(os.sep)[0] not in (".", ".."):
                text = "." + sep + text
        else:
            text = str(moved)
        text = text.replace(os.sep, sep)
        if not ref.code:
            text = format_path(text, old)
    if old.endswith(("/", "\\")) and not text.endswith(("/", "\\")):
        text += old[-1]
    text += suffix
    if not ref.bracketed and not ref.code and re.search(r"[\s()]", text):
        return f"<{text}>"
    return text


def rewrite_with_map(body, source, new_source, old_root, new_root, pattern):
    def replace_plain(match):
        sample = match[0]
        text = new_root.as_posix()
        if "\\" in sample and "/" not in sample:
            text = text.replace("/", "\\\\" if "\\\\" in sample else "\\")
        return quote(text, safe="/:\\") if ESCAPE.search(sample) else text

    output = []
    remapped = []
    for number, original, visible in content_lines(body):
        # Never apply a plain-text substitution inside a link (including web routes),
        # a fenced block or a comment.
        edits = []
        refs = []
        for ref in line_references(number, original, visible, True):
            value = rewritten_target(ref, source, new_source, old_root, new_root)
            edits.append((ref.start, ref.end, value))
            if ref.raw_end > ref.raw_start:
                refs.append(ref)
        for match in pattern.finditer(visible):
            if not any(a < match.end() and match.start() < b for a, b, _ in edits):
                edits.append((*match.span(), replace_plain(match)))
        for ref in refs:
            inner_edits = [(s - ref.raw_start, e - ref.raw_start, rep)
                           for s, e, rep in edits if ref.raw_start <= s and e <= ref.raw_end]
            new_raw = ref.raw
            for s, e, rep in sorted(inner_edits, reverse=True):
                new_raw = new_raw[:s] + rep + new_raw[e:]
            if new_raw != ref.raw:
                remapped.append((ref.raw, new_raw))
        for start, end, replacement in sorted(edits, reverse=True):
            original = original[:start] + replacement + original[end:]
        output.append(original)
    return "".join(output), tuple(remapped)


def rewrite(body, source, new_source, old_root, new_root, pattern):
    return rewrite_with_map(body, source, new_source, old_root, new_root, pattern)[0]


@dataclass(frozen=True)
class Change:
    before: Path
    after: Path
    original: bytes
    rewritten: bytes
    remapped: tuple = ()


def plan(scope, source, destination):
    guard(scope, source, destination)
    pattern = absolute_pattern(source)
    filename = re.compile(r"(?<![\w.-])" + re.escape(source.name) + r"(?![\w.-])",
                          re.I if norm_case("A") == "a" else 0)
    changes = []
    print(f"Move {source} -> {destination}")
    for path in scope.scan(MARKDOWN | TEXT, ("editable",)):
        if path in (scope.log, scope.baseline, scope.file):
            continue
        regular(path)
        data = path.read_bytes()
        if path.suffix.lower() in TEXT:
            text = data.decode("utf-8-sig", errors="replace")
            for i, line in enumerate(text.splitlines(), 1):
                if pattern.search(line) or filename.search(line):
                    print(f"Text reference (review only): {path}:{i}")
            continue
        body = data.decode("utf-8-sig")
        after = mapped(path, source, destination)
        updated, remapped = rewrite_with_map(body, path, after, source, destination, pattern)
        if body == updated:
            continue
        regular(path, single=True)
        encoding = "utf-8-sig" if data.startswith(codecs.BOM_UTF8) else "utf-8"
        changes.append(Change(path, after, data, updated.encode(encoding), remapped))
        for line in difflib.unified_diff(body.splitlines(), updated.splitlines(),
                                         str(path), str(after), lineterm=""):
            print(line)
    return changes


def postcheck(scope, source, destination, changes, baseline):
    files = {change.after for change in changes}
    files.update(p for p in scope.scan(areas=("editable",)) if within(p, destination))
    allowed = {(path_key(mapped(Path(key), source, destination)), raw) for key, raw in baseline}
    for change in changes:
        old_key = path_key(change.before)
        new_key = path_key(change.after)
        for old_raw, new_raw in change.remapped:
            if (old_key, old_raw) in baseline:
                allowed.add((new_key, new_raw))
    failures = [row for row in Checker(scope).check(sorted(files)) if blocking(row, allowed, scope.base)]
    if failures:
        row = failures[0]
        raise ValueError(f"Postcheck failed: {row['source']}:{row['line']} {row['raw_link']}")


def apply(scope, source, destination, changes, baseline=None):
    guard(scope, source, destination)
    if baseline is None and os.path.lexists(scope.baseline):
        baseline = scope.baseline
    allowed = read_baseline(baseline, scope.base)
    for change in changes:
        if snapshot(change.before) != change.original:
            raise OSError(f"File changed after planning: {change.before}")
    log = scope.log
    if log and (log in (baseline, scope.baseline, scope.file) or log.suffix.lower() in MARKDOWN
                or within(log, destination)):
        raise ValueError("Move log must be a separate file")
    prior = snapshot(log) if log else None
    written = []
    created = []
    renamed = False
    try:
        existing = nearest_existing_parent(destination)
        pending = []
        parent = destination.parent
        while parent != existing:
            pending.append(parent)
            parent = parent.parent
        for directory in reversed(pending):
            directory.mkdir()
            created.append(directory)
        if unsafe_path(destination) or os.path.lexists(destination):
            raise ValueError("Destination changed during move")
        source.rename(destination)
        renamed = True
        for change in changes:
            atomic_write(change.after, change.rewritten, change.original)
            written.append(change)
        postcheck(scope, source, destination, changes, allowed)
        if log:
            record = io.StringIO(newline="")
            csv.writer(record, delimiter="\t", lineterminator="\n").writerow([source, destination])
            prefix = prior or b""
            if prefix and not prefix.endswith(b"\n"):
                prefix += b"\n"
            atomic_write(log, prefix + record.getvalue().encode(), prior)
    except BaseException as error:
        failed = []
        for change in reversed(written):
            try:
                atomic_write(change.after, change.original, change.rewritten)
            except (OSError, ValueError) as exc:
                failed.append(str(exc))
        if renamed:
            try:
                if os.path.lexists(source):
                    raise OSError(f"Source was recreated: {source}")
                destination.rename(source)
            except OSError as exc:
                failed.append(str(exc))
        for directory in reversed(created):
            try:
                directory.rmdir()
            except OSError as exc:
                failed.append(str(exc))
        if failed:
            raise OSError(f"{error}. Rollback incomplete: {failed}") from error
        raise


def preview_manifest(scope, path):
    reader = csv.reader(io.StringIO(read_markdown(path), newline=""), delimiter="\t")
    if next(reader, []) != ["src", "dst"]:
        raise ValueError("Expected TSV header: src and dst")
    sources, destinations = set(), set()
    for row in reader:
        if len(row) != 2 or not all(item.strip() for item in row):
            raise ValueError(f"Invalid manifest row {reader.line_num}")
        source, destination = (absolute(item, path.parent) for item in row)
        if path_key(source) in sources or path_key(destination) in destinations:
            raise ValueError("Duplicate manifest entry")
        sources.add(path_key(source))
        destinations.add(path_key(destination))
        plan(scope, source, destination)
    if not sources:
        raise ValueError("Empty manifest")
