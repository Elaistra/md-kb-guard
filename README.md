# md-kb-guard

[简体中文](README.zh-CN.md) · [MIT License](LICENSE) · Python 3.10+ · Zero Dependencies · Windows / macOS / Linux

**Keep local Markdown knowledge bases (`docs/`, `AGENTS.md`, Obsidian vaults) from rotting.**  
Offline link & heading-anchor checks, legacy dead-link baselines (block only *new* breaks), safe file/folder moves with automatic link rewriting, and a portable Git `pre-commit` hook — using only the Python standard library.

## What Problem Does It Solve?

1. **Old broken links block everything** → `baseline` snapshots existing dead links into a portable relative-path TSV so CI / `pre-commit` **only blocks newly introduced breaks**.
2. **Renaming a folder breaks dozens of links** → `move` previews every Markdown diff (and warns about non-Markdown text references), rewrites relative/CJK/`file:///` links atomically on `--apply`, re-checks the result, and **rolls back automatically** if anything fails.
3. **Editing a heading silently breaks other pages** → `check --staged` inspects the full Git index snapshot (not dirty working files), catching broken `#anchors` even when the linking file was not edited.

> **Scope vs. `lychee`**: `lychee` checks live HTTP/HTTPS URLs across web formats. `md-kb-guard` is strictly offline and focuses on local files, Git staged snapshots, legacy debt baselines, and reversible moves.

## Quick Start (Zero Install)

Run directly from a checkout (or install once with `python -m pip install .` to use `md-kb-guard` directly):

```sh
# 1. Point Python to src/ (PowerShell: $env:PYTHONPATH = (Resolve-Path ./src).Path)
export PYTHONPATH="$PWD/src"
cd /path/to/your/notes

# 2. Check all local links and heading anchors (zero config needed)
python3 -B -X utf8 -m md_kb_guard check --all

# 3. Record existing broken links as a portable baseline, then block only new ones
python3 -B -X utf8 -m md_kb_guard baseline
python3 -B -X utf8 -m md_kb_guard check --all --baseline .kb-guard-baseline.tsv

# Show only the new failures that block this check
python3 -B -X utf8 -m md_kb_guard check --all --baseline .kb-guard-baseline.tsv --only-blocking

# 4. Preview a move, then apply safely with auto-rewrite & rollback protection
python3 -B -X utf8 -m md_kb_guard move docs/start.md "guides/First page.md"
python3 -B -X utf8 -m md_kb_guard move docs/start.md "guides/First page.md" --apply

# 5. Install the Git pre-commit guard
python3 -B -X utf8 -m md_kb_guard install-hook --repo .
```

Use a separate file such as `--output report.tsv` for check results. `check` exits with code `2` if the output would overwrite the default or configured baseline, or the file passed to `--baseline`.

`check --only-blocking` keeps only new `dead` and `anchor_missing` rows from editable files. Omit `--baseline` to see all such failures. The flag works with `--all`, `--files` and `--staged` and leaves exit codes unchanged. A passing check prints the TSV header alone or `[]` with `--format json`. Omit the flag for the full report, including warnings, read-only rows and known failures.

For a few pages, use `check --files docs/start.md docs/faq.md`. Both `check` and `baseline` resolve paths from the current directory. From a parent directory, use `check --repo notes --files notes/index.md`. With `--repo`, Markdown paths outside the configured scope cause an error. Inside Git, `--repo DIR` selects the containing repository root, so `--all` can still scan the whole repository.

A directory or missing file outside the exclusions stops the whole list with exit code `2` before any report or baseline is written. Existing non-Markdown files and excluded paths are skipped, but none of the listed inputs can be used as an output. To guard against accidentally clearing an existing baseline, `baseline --files` requires at least one editable Markdown file.

## Quick Reference for AI Agents

- **When to use**: Before committing Markdown changes, after renaming/moving docs or headings, or when auditing a local knowledge base / `AGENTS.md` tree.
- **When NOT to use**: Checking remote `http://` / `https://` URLs, web routes like `/docs/intro`, or wiki-link syntax (`[[Note]]`).
- **Required workflow for moves**: Always run `move SRC DST` (preview) first and inspect text-reference warnings before running with `--apply`. Never delete baseline rows or skip checks to fake a pass.

| Command | Purpose | Key Flags |
| :--- | :--- | :--- |
| `md-kb-guard init` | Create minimal `kb-guard.json` | `--dir DIR`, `--force` |
| `md-kb-guard check` | Verify local links & `#anchors` | `--all \| --files ... \| --staged`, `--repo DIR`, `--baseline FILE`, `--only-blocking`, `--format tsv\|json`, `--output FILE`, `--check-code-paths` |
| `md-kb-guard baseline` | Export current editable failures as portable relative TSV | `--all \| --files ...`, `--repo DIR`, `--output FILE` |
| `md-kb-guard move` | Preview or apply safe move with link rewriting | `SRC DST [--apply]`, `--manifest TSV` (preview only), `--baseline FILE` |
| `md-kb-guard install-hook` | Install portable Git `pre-commit` hook (worktree-safe) | `--repo DIR`, `--config FILE`, `--baseline FILE` |

**Exit Codes (Machine-Readable Contract)**:
- `0` — Clean (no new blocking failures in `editable` files).
- `1` — New `dead` or `anchor_missing` link found in `editable` files outside the baseline.
- `2` — Invalid arguments/config, unreadable files, unsafe symlink/hardlink, or aborted/rolled-back move.

## Configuration (Optional)

Without a config file, `--repo` (or current directory) is treated as `editable`. Place `kb-guard.json` at the root or pass `--config FILE` for multi-zone control (see [examples/kb-guard.example.json](examples/kb-guard.example.json)):

```json
{
  "editable": ["."],
  "readonly": ["archive"],
  "readonly_patterns": ["**/logs/**"],
  "ignored": ["generated"],
  "private_paths": ["personal"],
  "protected_move": ["index.md"],
  "baseline_file": ".kb-guard-baseline.tsv"
}
```

| Zone / Key | Behavior |
| :--- | :--- |
| `editable` | Checked, blocks on new failures, eligible for `move` and rewriting. |
| `readonly` / `readonly_patterns` | Reported in output, **never blocks exit code** and **never rewritten/moved**. |
| `ignored` / `private_paths` / `global_exclude` | Completely skipped during scans. |
| `protected_move` / `junction_roots` | Prevents moving protected paths or directories targeted by junctions/symlinks. |
| `move_log` | Optional TSV log path (default `null`) recording applied `src -> dst` moves. |

## Safety Guardrails & Limits

- **Atomic writes & rollback**: `move --apply` verifies files did not change after preview, writes atomically, re-runs `check` (reusing the baseline and remapping rewritten baseline links), and rolls back all changes if any write, postcheck, or log step fails.
- **Symlink & secret protection**: Refuses symlinks, junctions, special files (e.g., FIFOs), and hard-linked rewrite targets; skips sensitive filenames (`.env*`, `*secret*`, `*token*`, `*.pem`, `*.key`, `id_rsa*`, etc.) during content scans.
- **Markdown subset**: Covers single-line links, images, reference definitions, `<file:///...>` autolinks, ATX/Setext headings, duplicate slugs, and common HTML `id`/`name` anchors; ignores fenced code blocks and HTML comments. Inline code paths are ignored unless `--check-code-paths` is passed.
- **Git hook resolution**: `install-hook` locates hooks via `git rev-parse --git-path hooks`, writes LF with `0o755`, refuses to overwrite unrelated hooks, and probes `KB_GUARD_PYTHON` → `md-kb-guard` → `python3` → `python` → `py -3` (skipping broken Windows Store stubs).

## Tests

```sh
PYTHONPATH=src python3 -B -X utf8 -m unittest discover -s tests -v
```

All tests run offline inside disposable temporary repositories.
