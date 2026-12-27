import csv
import json
import os

from md_kb_guard.checker import COLUMNS, Checker, match_key, read_baseline
from md_kb_guard.scope import Scope
from support import Project


class Checking(Project):
    def test_gfm_html_fallback_and_ignored(self):
        self.write("a.md", "# Overview\nTitle\n===\n<span id='Exact'>\n")
        home = self.write("home.md", " ".join(f"[a](a.md#{frag})"
                                             for frag in ("Overview", "TITLE", "Exact", "exact", "no")))
        result = Checker(Scope(root=self.root)).check([home])
        self.assertEqual([r["status"] for r in result], ["ok"] * 3 + ["anchor_missing"] * 2)
        self.write("skip/a.md", "[bad](x)")
        scope = self.config(ignored=["skip"], private_paths=["home.md"])
        self.assertEqual(list(Checker(scope).check()), [])

    def test_portable_baseline_across_trees(self):
        original = self.root / "one"
        other = self.root / "two"
        body = "[bad](missing.md)\n[anchor](#absent)"
        for name in ("one", "two"):
            self.write(f"{name}/docs/a.md", body)
            self.write(f"{name}/ref.md", "[warn](x)")
            self.write(f"{name}/kb-guard.json", '{"readonly":["ref.md"]}')
        baseline = original / ".kb-guard-baseline.tsv"
        self.cli("baseline", "--config", original / "kb-guard.json")
        text = baseline.read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), text)
        self.assertNotIn("ref.md", text)
        rows = list(csv.DictReader(text.splitlines(), delimiter="\t"))
        self.assertEqual(tuple(rows[0]), COLUMNS)
        self.assertEqual([r["status"] for r in rows], ["dead", "anchor_missing"])
        self.assertEqual(rows[0]["source"], "docs/a.md")
        self.assertEqual(rows[0]["resolved_path"], "docs/missing.md")
        self.cli("check", "--all", "--repo", other, "--baseline", baseline)
        self.write("two/docs/a.md", body + "\n[new](missing.md)")
        self.cli("check", "--all", "--repo", other, "--baseline", baseline, code=1)

    def test_legacy_absolute_and_relative_key(self):
        header = "\u72b6\u6001\t\u6e90\u6587\u4ef6\t\u94fe\u63a5\u539f\u6587"
        source = self.write("sub/page.md", "[x](broken)")
        for path in ("sub/page.md", str(source)):
            old = self.write("prior.tsv", f"{header}\ndead\t{path}\t[x](broken)\n")
            key = match_key(dict(source=source, raw_link="[x](broken)"), self.root)
            self.assertEqual(read_baseline(old, self.root), {key})
        invalid = self.write("broken.tsv", "source\tstatus\n")
        with self.assertRaises(ValueError):
            read_baseline(invalid, self.root)

    def test_output_refuses_hardlinks_and_symlinks(self):
        saved = self.write("existing", "keep")
        dest = self.root / "out.tsv"
        os.link(saved, dest)
        self.cli("baseline", "--output", dest, code=2)
        self.cli("check", "--all", "--output", dest, code=2)
        self.assertEqual(saved.read_bytes(), b"keep")
        if os.name != "nt":
            dest.unlink()
            dest.symlink_to(saved)
            self.cli("baseline", "--output", dest, code=2)
            self.assertEqual(saved.read_bytes(), b"keep")


class Staged(Project):
    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.write("home.md", "[page](docs/a.md#Overview) [folder](docs/)")
        self.page = self.write("docs/a.md", "# Overview")
        self.git("add", ".")

    def check(self, code=0):
        return json.loads(self.cli("check", "--staged", "--repo", self.root / "docs",
                                   "--format", "json", code=code))

    def test_unborn_index_and_renamed_heading(self):
        self.page.unlink()
        self.assertEqual([r["status"] for r in self.check()], ["ok", "ok"])
        self.git("commit", "-qm", "first")
        self.write("docs/a.md", "# Renamed")
        self.git("add", "docs")
        self.write("docs/a.md", "# Overview")
        self.assertEqual([r["status"] for r in self.check(1)], ["anchor_missing", "ok"])
        report = self.cli("check", "--staged", "--only-blocking", "--format", "json", code=1)
        self.assertEqual([r["status"] for r in json.loads(report)], ["anchor_missing"])

    def test_staged_delete_and_add_directory(self):
        self.git("commit", "-qm", "base")
        self.git("rm", "--cached", "docs/a.md")
        self.assertTrue(self.page.exists())
        self.assertEqual([r["status"] for r in self.check(1)], ["dead", "dead"])
        self.write("docs/other.txt")
        self.git("add", "docs/other.txt")
        self.assertEqual([r["status"] for r in self.check(1)], ["dead", "ok"])

    def test_index_symlink_readonly_and_repo_relative_baseline(self):
        blob = self.git("hash-object", "-w", "--stdin", data=b"[fake](bad)")
        self.git("update-index", "--add", "--cacheinfo", f"120000,{blob},link.md")
        self.config(readonly=["archive"])
        self.write("archive/log.md", "[old](missing)")
        self.git("add", "archive")
        rows = self.check()
        self.assertEqual([r["area"] for r in rows].count("readonly"), 1)
        self.assertEqual(len(rows), 3)
        self.write("home.md", "[bad](not-found)")
        self.git("add", "home.md")
        self.cli("baseline", "--repo", "docs")
        path = self.root / ".kb-guard-baseline.tsv"
        self.assertIn("\thome.md\t", path.read_text(encoding="utf-8"))
        self.cli("check", "--staged", "--repo", "docs", "--baseline", path)

    def test_unmerged_index_fails_fast(self):
        blob = self.git("hash-object", "-w", "--stdin", data=b"# A")
        self.git("update-index", "--index-info", data=f"100644 {blob} 1\tconflict.md\n".encode())
        self.cli("check", "--staged", "--repo", self.root, code=2)
