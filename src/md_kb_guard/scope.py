"""Configuration and traversal shared by working tree and index checks."""
import fnmatch
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from .paths import absolute, glob_match, is_link_or_reparse, norm_case, read_markdown, unsafe_path, within

DEFAULTS = {
    "editable": ["."], "readonly": [], "readonly_patterns": [], "ignored": [],
    "global_exclude": [".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"],
    "private_paths": [], "protected_move": [], "junction_roots": [],
    "move_log": None, "hook_repo": ".", "baseline_file": ".kb-guard-baseline.tsv",
}
MARKDOWN = {".md", ".markdown"}
PRIVATE_NAME = re.compile(
    r"^\.env|credential|secret|api.*key|token|\.(?:pem|key|p12|pfx)$|"
    r"^id_(?:rsa|ed25519)|^\.(?:npmrc|pypirc|netrc)$", re.I,
)


def strings(values):
    if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
        raise ValueError("Expected a list of nonempty strings")
    return tuple(values)


def matches_any(parts, patterns):
    return any(glob_match(parts, tuple(p.replace("\\", "/").split("/"))) for p in patterns)


@dataclass(frozen=True)
class Rule:
    root: Path
    include: tuple = ("**",)
    exclude: tuple = ()

    @classmethod
    def parse(cls, value, base):
        item = {"root": value} if isinstance(value, str) else value
        if not isinstance(item, dict) or not isinstance(item.get("root"), str) or not item["root"]:
            raise ValueError("Each rule needs a root path")
        return cls(absolute(item["root"], base), strings(item.get("include", ["**"])),
                   strings(item.get("exclude", [])))

    def matches(self, path):
        if not within(path, self.root):
            return False
        parts = path.parts[len(self.root.parts):]
        return matches_any(parts, self.include) and not matches_any(parts, self.exclude)


def walk_error(error):
    raise error


class Scope:
    def __init__(self, config=None, root=None):
        self.file = absolute(config) if config is not None else None
        self.base = self.file.parent if self.file else absolute(root or ".")
        data = json.loads(read_markdown(self.file)) if self.file else {}
        if not isinstance(data, dict) or data.keys() - DEFAULTS.keys():
            raise ValueError("Expected a configuration object with known keys")
        self.config = {**DEFAULTS, **data}
        self.rules = {}
        for area in ("ignored", "readonly", "editable"):
            entries = self.config[area]
            if not isinstance(entries, list):
                raise ValueError(f"{area} must be an array")
            rules = [Rule.parse(entry, self.base) for entry in entries]
            self.rules[area] = sorted(rules, key=lambda r: -len(r.root.parts))
        self.patterns = strings(self.config["readonly_patterns"])
        self.excludes = strings(self.config["global_exclude"])
        self.private = self.paths("private_paths")
        self.protected = self.paths("protected_move")
        self.junctions = self.paths("junction_roots")
        for name in ("baseline_file", "hook_repo", "move_log"):
            value = self.config[name]
            if name == "move_log" and value is None:
                continue
            if not isinstance(value, str) or not value:
                raise ValueError(f"Invalid {name}")
        self.baseline = absolute(self.config["baseline_file"], self.base)
        self.repo = absolute(self.config["hook_repo"], self.base)
        self.log = absolute(self.config["move_log"], self.base) if self.config["move_log"] else None

    def paths(self, name):
        return tuple(absolute(p, self.base) for p in strings(self.config[name]))

    def excluded(self, path):
        if any(within(path, private) for private in self.private):
            return True
        anchor = self.base if within(path, self.base) else None
        if anchor is None:
            roots = [rule.root for area in ("editable", "readonly", "ignored")
                     for rule in self.rules[area] if within(path, rule.root)]
            if roots:
                anchor = max(roots, key=lambda r: len(r.parts))
        parts = path.parts[len(anchor.parts):] if anchor is not None else path.parts[1:]
        return any(fnmatch.fnmatchcase(norm_case(part), norm_case(pattern))
                   for part in parts for pattern in self.excludes)

    def region(self, path):
        if self.excluded(path):
            return "ignored"
        for area, rules in self.rules.items():
            for rule in rules:
                if rule.matches(path):
                    if area == "editable" and matches_any(path.parts[len(rule.root.parts):], self.patterns):
                        return "readonly"
                    return area
        return "outside"

    def walk(self, start):
        if unsafe_path(start, root=self.base) or not start.exists() or self.region(start) == "ignored":
            return
        info = os.lstat(start)
        if stat.S_ISREG(info.st_mode):
            yield start
        elif stat.S_ISDIR(info.st_mode):
            for folder, dirs, files in os.walk(start, followlinks=False, onerror=walk_error):
                parent = Path(folder)
                dirs[:] = [d for d in dirs if not is_link_or_reparse(parent / d)
                           and self.region(parent / d) != "ignored"]
                for name in files:
                    path = parent / name
                    if not is_link_or_reparse(path) and stat.S_ISREG(os.lstat(path).st_mode):
                        yield path

    def scan(self, extensions=MARKDOWN, areas=("editable", "readonly")):
        roots = {rule.root for area in areas for rule in self.rules[area]}
        return sorted({p for root in roots for p in self.walk(root)
                       if p.suffix.lower() in extensions and not PRIVATE_NAME.search(p.name)
                       and self.region(p) in areas})
