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
from .scope import Scope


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
            sub.add_argument("--repo", type=Path)
        if name != "baseline":
            sub.add_argument("--baseline", type=Path)
        if name in ("check", "baseline"):
            mode = sub.add_mutually_exclusive_group(required=name == "check")
            mode.add_argument("--all", action="store_true")
            mode.add_argument("--files", nargs="+", type=Path)
            sub.add_argument("--output", type=Path)
            if name == "check":
                mode.add_argument("--staged", action="store_true")
                sub.add_argument("--format", choices=("tsv", "json"), default="tsv")
                sub.add_argument("--check-code-paths", action="store_true")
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


def report(args, scope, repo):
    exporting = args.command == "baseline"
    base_root = repo if args.repo else scope.base
    output = absolute(args.output) if args.output else scope.baseline if exporting else None
    baseline_path = absolute(args.baseline) if not exporting and args.baseline else None
    if output and not exporting and output in (scope.baseline, baseline_path):
        raise ValueError("Choose a different --output file. A check report cannot overwrite a baseline.")
    if output and (output == scope.file or output.suffix.lower() in (".md", ".markdown")):
        raise ValueError("Output must be separate from configuration and Markdown sources")
    expected = snapshot(output) if output else None
    files = [absolute(f) for f in args.files] if args.files else None
    checker = Checker(scope, repo, getattr(args, "staged", False),
                      getattr(args, "check_code_paths", False))
    rows = list(checker.check(files))
    result = 0
    if exporting:
        text = tsv(baseline_rows(rows, base_root))
    else:
        baseline = read_baseline(baseline_path, base_root)
        result = int(any(blocking(row, baseline, base_root) for row in rows))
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
