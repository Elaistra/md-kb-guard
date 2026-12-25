"""Install a portable pre-commit check without replacing unrelated hooks."""
import os
import shlex
from pathlib import Path

from .checker import git, repo_root
from .paths import absolute, atomic_write, is_link_or_reparse, snapshot, unsafe_path, within

PROBE = r'''
try_python() {
    candidate=$1
    shift
    executable=$(command -v "$candidate" 2>/dev/null) || return 0
    case "$executable" in *WindowsApps*) return 0 ;; esac
    if "$executable" "$@" -B -X utf8 -c 'import sys; sys.exit(1) if sys.version_info < (3, 10) else None; import md_kb_guard' >/dev/null 2>&1; then
        run_check "$executable" "$@" -B -X utf8 -m md_kb_guard
    fi
}

if [ -n "${KB_GUARD_PYTHON:-}" ]; then
    try_python "$KB_GUARD_PYTHON"
fi
cli=$(command -v md-kb-guard 2>/dev/null || true)
case "$cli" in
    ""|*WindowsApps*) ;;
    *) run_check "$cli" ;;
esac
try_python python3
try_python python
try_python py -3
echo "pre-commit: Set KB_GUARD_PYTHON to Python 3.10+ with md_kb_guard installed." >&2
exit 1
'''


def shell_path(path, root):
    if within(path, root):
        return '"$repo"/' + shlex.quote(path.relative_to(root).as_posix())
    return shlex.quote(path.as_posix())


def render(repo, config=None, baseline=None, required=False):
    lines = ["#!/bin/sh", "set -eu", 'repo=$(git rev-parse --show-toplevel)',
             "run_check() {", '    set -- "$@" check --staged --repo "$repo"']
    if config:
        lines += [f"    config={shell_path(config, repo)}", '    set -- "$@" --config "$config"']
    if baseline:
        lines.append(f"    baseline={shell_path(baseline, repo)}")
        if required:
            lines.append('    set -- "$@" --baseline "$baseline"')
        else:
            lines.append('    if [ -f "$baseline" ]; then set -- "$@" --baseline "$baseline"; fi')
    lines.extend(['    exec "$@"', "}"])
    return ("\n".join(lines) + "\n" + PROBE).encode("utf-8")


def install(repo, config=None, baseline=None, required=False):
    root = repo_root(repo, required=True)
    hooks = absolute(Path(git(root, "rev-parse", "--git-path", "hooks").decode().rstrip("\r\n")), root)
    target = hooks / "pre-commit"
    if unsafe_path(hooks) or (os.path.lexists(target) and is_link_or_reparse(target)):
        raise ValueError(f"Unsafe hook path: {target}")
    content = render(root, config, baseline, required)
    previous = snapshot(target)
    if previous is not None and previous != content:
        raise ValueError(f"Different pre-commit already exists: {target}")
    if previous is None:
        hooks.mkdir(parents=True, exist_ok=True)
        atomic_write(target, content, None)
    os.chmod(target, 0o755)
    return target
