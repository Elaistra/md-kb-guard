import csv
import json
import os
from pathlib import Path

from support import Project


class CLI(Project):
    def test_only_blocking_filters_reports_without_changing_exit_codes(self):
        self.config(readonly=["archive"], ignored=["generated"])
        self.write("archive/index.md", "[archive](gone.md)")
        self.write("guide.md", "# Intro")
        body = "[known](old.md) [ok](guide.md#intro) [warn](generated/data.md)"
        home = self.write("index.md", body)
        self.cli("baseline")
        baseline = self.root / ".kb-guard-baseline.tsv"
        original = baseline.read_bytes()
        args = ("check", "--all", "--baseline", baseline)
        self.assertEqual(json.loads(self.cli(*args, "--format", "json", "--only-blocking")), [])
        header = self.cli(*args, "--only-blocking")
        self.assertEqual(header.splitlines(), ["area\tsource\tline\traw_link\tresolved_path\tstatus"])
        self.write("index.md", body + "\n[broken](missing.md) [missing](guide.md#absent)")
        all_rows = json.loads(self.cli(*args, "--format", "json", code=1))
        self.assertEqual([r["status"] for r in all_rows],
                         ["dead", "dead", "ok", "warn", "dead", "anchor_missing"])
        unfiltered = self.cli("check", "--all", "--only-blocking", "--format", "json", code=1)
        self.assertEqual(json.loads(unfiltered), [all_rows[1], *all_rows[-2:]])
        self.cli(*args, "--only-blocking", "--format", "json", "--output", "out.json", code=1)
        self.assertEqual(json.loads((self.root / "out.json").read_bytes()), all_rows[-2:])
        data = self.cli("check", "--files", home, "--only-blocking", "--baseline", baseline, code=1)
        rows = list(csv.DictReader(data.splitlines(), delimiter="\t"))
        self.assertEqual([r["raw_link"] for r in rows], ["[broken](missing.md)", "[missing](guide.md#absent)"])
        self.cli(*args, "--only-blocking", "--output", baseline, code=2)
        self.assertEqual(baseline.read_bytes(), original)
        self.cli("baseline", "--only-blocking", code=2)
        self.assertIn("--only-blocking", self.cli("check", "--help"))

    def test_invalid_file_lists_do_not_replace_any_output(self):
        home = self.write("docs/index.md", "[bad](gone.md)")
        self.cli("baseline")
        baseline = self.root / ".kb-guard-baseline.tsv"
        original = baseline.read_bytes()
        self.write("docs/index.md", "[changed](other.md)")
        report = self.write("report.tsv", "keep me")
        for invalid in ("docs", "missing", "missing.md"):
            self.cli("check", "--files", invalid, code=2)
            self.cli("check", "--files", home, invalid, "--only-blocking", "--output", report, code=2)
            self.cli("baseline", "--files", home, invalid, code=2)
            self.assertEqual(report.read_bytes(), b"keep me")
            self.assertEqual(baseline.read_bytes(), original)
        self.cli("baseline", "--files", "docs", code=2)
        self.assertEqual(baseline.read_bytes(), original)
        if os.name != "nt":
            (self.root / "linked").symlink_to(home.parent, target_is_directory=True)
            self.cli("check", "--files", "linked", code=2)
            self.cli("baseline", "--files", "linked", code=2)
            self.assertEqual(baseline.read_bytes(), original)

    def test_reports_cannot_overwrite_an_explicit_non_markdown_input(self):
        home = self.write("docs.md", "# Hello")
        note = self.write("reference.txt", "user notes")
        for command in ("check", "baseline"):
            with self.subTest(command=command):
                self.cli(command, "--files", home, "reference.txt", "--output", "./reference.txt", code=2)
                self.assertEqual(note.read_bytes(), b"user notes")

    def test_explicit_files_preserve_exclusions_and_resolve_from_cwd(self):
        self.config(ignored=["ignored"], private_paths=["private"])
        self.write("docs/index.md", "[bad](bad.md)")
        self.write("docs/info.txt", "[skip](skip.md)")
        output = self.cli("check", "--repo", self.root, "--files", "../ignored/not-present",
                          "../private/not-present", "secret.md", "info.txt", "index.md",
                          "--format", "json", cwd=self.root / "docs", code=1)
        self.assertEqual([r["raw_link"] for r in json.loads(output)], ["[bad](bad.md)"])

    def test_repo_rejects_an_unrelated_cwd_file_with_the_same_name(self):
        self.write("index.md", "[outside](wrong.md)")
        page = self.write("notes/index.md", "[inside](gone.md)")
        self.git("init", "-q", "notes")
        report = self.write("out.json", "keep")
        self.cli("baseline", "--repo", "notes")
        baseline = page.parent / ".kb-guard-baseline.tsv"
        original = baseline.read_bytes()
        self.cli("check", "--repo", "notes", "--files", "index.md", "--output", report, code=2)
        self.cli("baseline", "--repo", "notes", "--files", page, "index.md", code=2)
        self.assertEqual(report.read_bytes(), b"keep")
        self.assertEqual(baseline.read_bytes(), original)
        rows = self.cli("check", "--repo", "notes", "--files", "notes/index.md", "--format", "json", code=1)
        self.assertEqual([row["raw_link"] for row in json.loads(rows)], ["[inside](gone.md)"])
        self.write("notes/kb-guard.json", '{"editable":[".", "../index.md"]}')
        self.cli("check", "--repo", "notes", "--files", "index.md", code=1)

    def test_baseline_requires_an_editable_markdown_file_in_explicit_lists(self):
        self.config(ignored=["generated"], private_paths=["private"], readonly=["archive"])
        self.write("index.md", "[bad](gone.md)")
        self.write("archive/old.md", "[old](old.md)")
        self.write("notes.txt", "skip")
        self.cli("baseline")
        baseline = self.root / ".kb-guard-baseline.tsv"
        original = baseline.read_bytes()
        for files in [("notes.txt",), ("generated/missing.md", "private/missing.md", "secret.md"),
                      ("archive/old.md", "notes.txt")]:
            self.cli("check", "--files", *files)
            self.cli("baseline", "--files", *files, code=2)
            self.assertEqual(baseline.read_bytes(), original)
        self.write("index.md", "fixed")
        self.cli("baseline", "--files", "notes.txt", "index.md")
        self.assertEqual(baseline.read_bytes().splitlines(), original.splitlines()[:1])

    def test_zero_config_and_all_five_commands(self):
        self.git("init", "-q")
        self.write("docs/old.md", "# Title")
        home = self.write("index.md", "[page](docs/old.md#Title) [prior](missing.md)")
        self.cli("check", "--all", code=1)
        self.assertFalse((self.root / "kb-guard.json").exists())
        self.cli("init")
        self.cli("baseline", "--all")
        baseline = self.root / ".kb-guard-baseline.tsv"
        self.cli("check", "--files", home, "--baseline", baseline)
        self.cli("move", "docs/old.md", "docs/new.md", "--apply")
        self.assertIn("[page](docs/new.md#Title)", home.read_text(encoding="utf-8"))
        self.cli("check", "--all", "--baseline", baseline, "--format", "json", "--output", "out.json")
        data = json.loads((self.root / "out.json").read_bytes())
        self.assertEqual([row["status"] for row in data], ["ok", "dead"])
        self.cli("install-hook", "--repo", ".")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        self.assertTrue((self.root / ".git/hooks/pre-commit").is_file())

    def test_check_cannot_turn_new_failures_into_baseline_entries(self):
        self.write("index.md", "[old](missing.md)")
        self.cli("baseline")
        baseline = self.root / ".kb-guard-baseline.tsv"
        original = baseline.read_bytes()
        self.cli("baseline", "--output", "custom.tsv")
        self.write("index.md", "[old](missing.md) [new](broken.md)")
        self.cli("check", "--all", "--output", baseline, code=2)
        self.assertEqual(baseline.read_bytes(), original)
        self.cli("check", "--all", "--baseline", "custom.tsv", "--output", "./custom.tsv", code=2)
        self.assertEqual((self.root / "custom.tsv").read_bytes(), original)
        self.config(baseline_file="custom.tsv")
        self.cli("check", "--all", "--format", "json", "--output", "custom.tsv", code=2)
        self.assertEqual((self.root / "custom.tsv").read_bytes(), original)
        self.cli("check", "--all", "--baseline", "custom.tsv", "--output", "report.tsv", code=1)
        self.assertIn("broken.md", (self.root / "report.tsv").read_text(encoding="utf-8"))

    def test_init_force_and_link_guards(self):
        config = self.write("docs/kb-guard.json", '{"editable":[]}')
        self.cli("init", "--dir", "docs")
        self.assertEqual(config.read_bytes(), b'{"editable":[]}')
        self.cli("init", "--dir", "docs", "--force")
        self.assertEqual(json.loads(config.read_bytes()), {"editable": ["."]})
        os.link(config, self.root / "other")
        self.cli("init", "--dir", "docs", "--force", code=2)
        if os.name != "nt":
            config.unlink()
            config.symlink_to("absent")
            self.cli("init", "--dir", "docs", "--force", code=2)
            self.assertTrue(config.is_symlink())

    def test_code_paths_opt_in_and_zero_config_repo(self):
        uri = (self.root / "docs/missing.md").as_uri()
        self.write("docs/one.md", f"`/api/v1/users` `{uri}`")
        self.write("outside.md", "[bad](unrelated)")
        args = ("check", "--all", "--repo", "docs", "--format", "json")
        self.assertEqual(json.loads(self.cli(*args)), [])
        data = json.loads(self.cli(*args, "--check-code-paths"))
        self.assertEqual([row["status"] for row in data], ["warn"])
        self.assertEqual(data[0]["raw_link"], f"`{uri}`")

    def test_preview_manifest_and_readable_cjk(self):
        before = self.write("old.md", "# Hello")
        home = self.write("home.md", '[x](./old.md#Hello "label")')
        text = self.write("app.txt", "old.md")
        dest = "新 文章(一)#&%.md"
        manifest = self.write("moves.tsv", f"src\tdst\nold.md\t{dest}\napp.txt\tmore.txt\n")
        for args in [("old.md", dest), ("--manifest", manifest)]:
            output = self.cli("move", *args)
            self.assertIn("--- ", output)
            self.assertIn("+++ ", output)
            self.assertIn("Text reference", output)
            self.assertTrue(before.exists())
            self.assertEqual(home.read_bytes(), b'[x](./old.md#Hello "label")')
        self.cli("move", "--manifest", manifest, "--apply", code=2)
        self.cli("move", "old.md", dest, "--apply")
        self.assertEqual(home.read_text(encoding="utf-8"), '[x](<./新 文章(一)%23%26%25.md#Hello> "label")')
        self.assertEqual(text.read_bytes(), b"old.md")
        self.assertTrue((self.root / dest).is_file())
        self.cli("check", "--all")
        self.assertEqual({p.name for p in self.root.iterdir()}, {dest, "home.md", "app.txt", "moves.tsv"})

    def test_bad_arguments_and_invalid_config(self):
        self.cli("check", code=2)
        self.cli("check", "--all", "--staged", code=2)
        self.cli("move", "a", code=2)
        self.cli("check", "--config", "missing.json", "--all", code=2)
        self.write("kb-guard.json", '{"editable":"."}')
        self.cli("check", "--all", code=2)
