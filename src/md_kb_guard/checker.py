"""Offline checking, Git index snapshots and portable TSV baselines."""
import csv
import io
import os
import stat
import subprocess
from pathlib import Path

from .markdown_parser import anchors, local_target, references
from .paths import absolute, path_key, read_markdown, unsafe_path, within
from .scope import MARKDOWN, PRIVATE_NAME

COLUMNS = ("area", "source", "line", "raw_link", "resolved_path", "status")
FAILURES = {"dead", "anchor_missing"}
# Import-only aliases for historical TSV exports.
LEGACY = ("\u72b6\u6001", "\u6e90\u6587\u4ef6", "\u94fe\u63a5\u539f\u6587")


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace").strip() or "Git failed")
    return result.stdout


def repo_root(repo, required=False):
    if not repo.is_dir():
        raise ValueError(f"Repository directory not found: {repo}")
    try:
        return Path(git(repo, "rev-parse", "--show-toplevel").decode().rstrip("\r\n"))
    except (FileNotFoundError, ValueError):
        if required:
            raise
        return repo


class Index:
    """Use all stage-zero entries. Untracked working files cannot heal a broken commit."""
    def __init__(self, repo):
        self.root = repo_root(repo, required=True)
        self.files = {}
        self.links = set()
        self.staged_dirs = {path_key(self.root)}
        for item in git(self.root, "ls-files", "-s", "-z").split(b"\0"):
            if not item:
                continue
            metadata, raw = item.split(b"\t", 1)
            mode, _, stage = metadata.split()
            if stage != b"0":
                raise ValueError("Unmerged index entries")
            path = self.root / raw.decode("utf-8")
            for parent in path.parents:
                if parent == self.root:
                    break
                self.staged_dirs.add(path_key(parent))
            key = path_key(path)
            if mode in (b"120000", b"160000"):
                self.links.add(key)
            else:
                self.files[key] = path

    def body(self, path):
        name = self.files[path_key(path)].relative_to(self.root).as_posix()
        return git(self.root, "show", ":" + name).decode("utf-8-sig")


class Checker:
    def __init__(self, scope, repo=None, staged=False, check_code_paths=False):
        self.scope = scope
        self.index = Index(repo or scope.repo) if staged else None
        self.code = check_code_paths
        self.headings = {}

    def body(self, path):
        if self.index and within(path, self.index.root):
            return self.index.body(path)
        return read_markdown(path)

    def status(self, target, fragment):
        key = path_key(target)
        if self.scope.region(target) == "ignored" or PRIVATE_NAME.search(target.name):
            return "warn"
        if self.index and within(target, self.index.root):
            if key in self.index.links or key in self.index.staged_dirs:
                return "warn" if fragment else "ok"
            if key not in self.index.files:
                return "dead"
        else:
            if unsafe_path(target, root=self.scope.base if within(target, self.scope.base) else None):
                return "warn"
            info = os.lstat(target)
            if not stat.S_ISREG(info.st_mode):
                return "ok" if stat.S_ISDIR(info.st_mode) and not fragment else "warn"
        if not fragment:
            return "ok"
        if target.suffix.lower() not in MARKDOWN or self.scope.region(target) == "outside":
            return "warn"
        if key not in self.headings:
            self.headings[key] = anchors(self.body(target))
        names = self.headings[key]
        return "ok" if fragment in names or fragment.lower() in names else "anchor_missing"

    def check(self, files=None):
        if files is None:
            files = sorted(self.index.files.values()) if self.index else self.scope.scan()
        for source in files:
            area = self.scope.region(source)
            if (source.suffix.lower() not in MARKDOWN or PRIVATE_NAME.search(source.name)
                    or area == "ignored" or (area == "outside" and self.index)):
                continue
            for ref in references(self.body(source), self.code):
                parsed = local_target(ref.destination, source, ref.code)
                if parsed is None:
                    continue
                target, fragment, _ = parsed
                try:
                    status = self.status(target, fragment)
                except (FileNotFoundError, NotADirectoryError):
                    status = "dead"
                except (OSError, UnicodeError):
                    status = "warn"
                if ref.code:
                    if status == "ok":
                        continue
                    status = "warn"
                yield dict(zip(COLUMNS, (area, str(source), ref.line, ref.raw, str(target), status)))


def match_key(row, base_root):
    return path_key(absolute(row["source"], base_root)), row["raw_link"]


def blocking(row, baseline, base_root):
    return (row["area"] == "editable" and row["status"] in FAILURES
            and match_key(row, base_root) not in baseline)


def read_baseline(path, base_root):
    if path is None:
        return set()
    reader = csv.DictReader(io.StringIO(read_markdown(path), newline=""), delimiter="\t")
    headers = set(reader.fieldnames or ())
    names = ("status", "source", "raw_link")
    if not headers.issuperset(names):
        if not headers.issuperset(LEGACY):
            raise ValueError(f"Missing baseline columns: {path}")
        names = LEGACY
    result = set()
    for row in reader:
        status, source, raw = (row[k] for k in names)
        if not all((status, source, raw)):
            raise ValueError(f"Invalid baseline row {reader.line_num}")
        if status in FAILURES:
            normalized = source.replace("\\", "/") if os.name != "nt" and not source.startswith("/") and ":" not in source[:2] else source
            result.add(match_key({"source": normalized, "raw_link": raw}, base_root))
    return result


def tsv(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, COLUMNS, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def baseline_rows(rows, base_root):
    for row in rows:
        if blocking(row, set(), base_root):
            result = row.copy()
            for field in ("source", "resolved_path"):
                path = Path(row[field])
                if within(path, base_root):
                    result[field] = path.relative_to(base_root).as_posix()
            yield result
