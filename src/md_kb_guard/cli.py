"""Command-line contracts. Operational errors use exit 2, new link failures exit 1."""
import argparse
import csv
import json
import os
import sys
from pathlib import Path

from . import hook, mover
from .checker import Checker, baseline_rows, blocking, read_baseline, repo_root, tsv
from .paths import absolute, atomic_write, snapshot, unsafe_path
from .scope import MARKDOWN, PRIVATE_NAME, Scope


def parser():
    top = argparse.ArgumentParser(prog="md-kb-guard")
    commands = top.add_subparsers(dest="command", required=True)
    for name in ("check", "baseline", "move", "install-hook", "init"):
        sub = commands.add_parser(name)
        if name == "init":
            sub.add_argument("--dir", type=Path, default=Path("."))
            sub.add_argument("--force", action="store_true")
            continue
        sub.add_argument("--config", type=Path)
        if name != "move":
            sub.add_argument("--repo", type=Path, help="use the Git root containing DIR, or DIR outside Git",
                             metavar="DIR")
        if name != "baseline":
            sub.add_argument("--baseline", type=Path)
        if name in ("check", "baseline"):
            mode = sub.add_mutually_exclusive_group(required=name == "check")
            mode.add_argument("--all", action="store_true")
            file_help = "files relative to the current directory, even with --repo. Directories are invalid."
            if name == "baseline":
                file_help += " Include at least one editable Markdown file."
            mode.add_argument("--files", nargs="+", type=Path, metavar="FILE", help=file_help)
            sub.add_argument("--output", type=Path)
            if name == "check":
                mode.add_argument("--staged", action="store_true")
                sub.add_argument("--format", choices=("tsv", "json"), default="tsv")
                sub.add_argument("--check-code-paths", action="store_true")
                sub.add_argument("--only-blocking", action="store_true",
                                 help="show only editable failures outside the baseline that cause exit 1")
        elif name == "move":
            sub.add_argument("paths", nargs="*", type=Path, metavar="PATH")
            sub.add_argument("--manifest", type=Path)
            sub.add_argument("--apply", action="store_true")
    return top


def init(folder, force):
    path = absolute(folder) / "kb-guard.json"
    if unsafe_path(path):
        raise ValueError(f"Unsafe configuration path: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    current = snapshot(path)
    if current is not None and not force:
        print(f"Already exists: {path}")
        return
    atomic_write(path, b'{\n  "editable": ["."]\n}\n', current)
    print(path)


def move(args, scope):
    if args.manifest is not None:
        if args.paths or args.apply:
            raise ValueError("Use --manifest alone for batch preview")
        mover.preview_manifest(scope, absolute(args.manifest))
        return
    if len(args.paths) != 2:
        raise ValueError("Expected SRC DST or --manifest TSV")
    source, destination = map(absolute, args.paths)
    changes = mover.plan(scope, source, destination)
    if args.apply:
        mover.apply(scope, source, destination, changes,
                    absolute(args.baseline) if args.baseline else None)
    print(f"{'Applied' if args.apply else 'Preview'}: {len(changes)} Markdown rewrites")


def explicit_files(args, scope):
    files = []
    has_editable = False
    for item in args.files:
        path = absolute(item)
        area = scope.region(path)
        if area == "ignored" or PRIVATE_NAME.search(path.name):
            continue
        markdown = path.suffix.lower() in MARKDOWN
        if args.repo and area == "outside" and markdown:
            raise ValueError(f"--files path is outside the configured scope: {path}. "
                             "Paths start at the current directory. Pass a path within the --repo scope.")
        if unsafe_path(path):
            raise ValueError(f"Unsafe --files path: {path}")
        if path.is_dir():
            raise ValueError(f"--files received a directory: {path}. "
                             "List Markdown files or use --all for the entire configured scope.")
        if not path.is_file():
            raise ValueError(f"--files requires an existing file: {path}")
        if markdown:
            files.append(path)
            if area == "editable":
                has_editable = True
    if args.command == "baseline" and not has_editable:
        raise ValueError("baseline --files requires at least one editable Markdown file.")
    return files


def same_destination(output, source):
    if source is None:
        return False
    if output == source:
        return True
    try:
        return output.samefile(source)  # Also covers case-insensitive volumes on macOS.
    except (FileNotFoundError, NotADirectoryError):
        return False


def report(args, scope, repo):
    exporting = args.command == "baseline"
    base_root = repo if args.repo else scope.base
    output = absolute(args.output) if args.output else scope.baseline if exporting else None
    baseline_path = absolute(args.baseline) if not exporting and args.baseline else None
    if output and not exporting and any(same_destination(output, p) for p in (scope.baseline, baseline_path)):
        raise ValueError("Choose a different --output file. A check report cannot overwrite a baseline.")
    if output and (same_destination(output, scope.file) or output.suffix.lower() in MARKDOWN):
        raise ValueError("Output must be separate from configuration and Markdown sources")
    if output and args.files and any(same_destination(output, absolute(p)) for p in args.files):
        raise ValueError("Output must be separate from all --files inputs, including non-Markdown files")
    files = explicit_files(args, scope) if args.files else None
    expected = snapshot(output) if output else None
    checker = Checker(scope, repo, getattr(args, "staged", False),
                      getattr(args, "check_code_paths", False))
    result = 0
    if exporting:
        text = tsv(baseline_rows(checker.check(files), base_root))
    else:
        baseline = read_baseline(baseline_path, base_root)
        rows = []
        for row in checker.check(files):
            if blocking(row, baseline, base_root):
                result = 1
            elif args.only_blocking:
                continue
            rows.append(row)
        text = json.dumps(rows, ensure_ascii=False, indent=2) + "\n" if args.format == "json" else tsv(rows)
    if output:
        atomic_write(output, text.encode(), expected)
        print(output)
    else:
        sys.stdout.write(text)
    return result


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = parser().parse_args(argv)
    try:
        if args.command == "init":
            init(args.dir, args.force)
            return 0
        repo = repo_root(absolute(args.repo)) if getattr(args, "repo", None) else None
        if not repo and getattr(args, "staged", False) and not args.config:
            repo = repo_root(Path.cwd(), required=True)
        root = repo or Path.cwd()
        default = root / "kb-guard.json"
        scope = Scope(args.config or (default if os.path.lexists(default) else None), root)
        if args.command == "move":
            move(args, scope)
        elif args.command == "install-hook":
            baseline = absolute(args.baseline) if args.baseline else scope.baseline
            print(hook.install(repo or scope.repo, scope.file, baseline, bool(args.baseline)))
        else:
            return report(args, scope, repo or scope.repo)
        return 0
    except (OSError, ValueError, csv.Error) as error:
        print(f"md-kb-guard: {error}", file=sys.stderr)
        return 2
