import json
import os
from pathlib import Path

from support import Project


class CLI(Project):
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
