import codecs
import contextlib
import io
import os
import stat
from pathlib import Path
from unittest.mock import patch

from md_kb_guard import hook, mover
from md_kb_guard.paths import atomic_write, check_device
from md_kb_guard.scope import Scope
from support import Project


class Moves(Project):
    def setUp(self):
        super().setUp()
        self.scope = Scope(root=self.root)
        self.old = self.root / "dir"
        self.new = self.root / "nested/renamed"
        self.home = self.write("index.md", "[a](./dir/a.md) [b](.\\dir\\b.md)\r\n")
        self.a = self.write("dir/a.md", "\ufeff[b](../dir/b.md) [short](./b.md) [up](../index.md)\r\n")
        self.b = self.write("dir/b.md")

    def plan(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return mover.plan(self.scope, self.old, self.new)

    def test_directory_detour_separators_and_bom(self):
        changes = self.plan()
        self.assertEqual(len(changes), 2)
        mover.apply(self.scope, self.old, self.new, changes)
        self.assertFalse(self.old.exists())
        self.assertEqual(self.home.read_bytes(),
                         b"[a](./nested/renamed/a.md) [b](.\\nested\\renamed\\b.md)\r\n")
        self.assertEqual((self.new / "a.md").read_bytes(),
                         codecs.BOM_UTF8 + b"[b](b.md) [short](./b.md) [up](../../index.md)\r\n")
        self.cli("check", "--all")

    def test_second_write_failure_restores_all_bytes(self):
        originals = {p: p.read_bytes() for p in (self.a, self.b, self.home)}
        changes = self.plan()
        calls = []

        def interrupted(path, data, expected):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("injected failure")
            atomic_write(path, data, expected)

        with patch.object(mover, "atomic_write", interrupted):
            with self.assertRaisesRegex(OSError, "injected failure"):
                mover.apply(self.scope, self.old, self.new, changes)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0], calls[2])
        self.assertFalse(self.new.parent.exists())
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)
        self.assertFalse(list(self.root.rglob(".guard-*")))

    def test_postcheck_rolls_back_and_reuses_baseline(self):
        self.write("dir/b.md", "[old](missing.md)")
        self.write("index.md", "[ref](dir/a.md) [bad](gone.md)")
        original = self.home.read_bytes()
        self.cli("move", "dir", "nested/renamed", "--apply", code=2)
        self.assertEqual(self.home.read_bytes(), original)
        self.assertTrue(self.b.exists())
        self.config(baseline_file="known.tsv", move_log="changes.tsv")
        self.cli("baseline")
        self.cli("move", "dir", "nested/renamed", "--apply")
        self.assertTrue(self.new.exists())
        self.assertIn("renamed", (self.root / "changes.tsv").read_text(encoding="utf-8"))

    def test_postcheck_remaps_rewritten_baseline_links(self):
        self.write("dir/b.md", "[outer](../missing.md)")
        self.write("index.md", "[anchor](dir/b.md#missing)\n[![bad](dir/gone.png)](dir/b.md#missing)\n")
        self.cli("baseline")
        self.cli("move", "dir", "nested/renamed", "--apply")
        self.assertTrue((self.root / "nested/renamed/b.md").is_file())
        self.assertIn("../../missing.md", (self.root / "nested/renamed/b.md").read_text(encoding="utf-8"))
        home_text = self.home.read_text(encoding="utf-8")
        self.assertIn("nested/renamed/b.md#missing", home_text)
        self.assertIn("[![bad](nested/renamed/gone.png)](nested/renamed/b.md#missing)", home_text)

    def test_check_junctions_blocks_linked_directory_into_source(self):
        links = self.root / "links"
        link_entry = links / "alias"
        link_entry.mkdir(parents=True)
        scope = self.config(junction_roots=["links"])
        with patch.object(mover, "is_junction", lambda p: p == link_entry), \
                patch.object(Path, "resolve", lambda p: self.old if p == link_entry else Path.resolve(p)):
            with self.assertRaisesRegex(ValueError, "Linked directory points into move"):
                mover.check_junctions(scope, self.old)

    def test_code_path_with_hash_does_not_duplicate_suffix(self):
        if os.name != "nt":
            return
        src_file = self.write("dir/a#1.md", "hi")
        body = f"`{src_file.as_posix()}`"
        updated = mover.rewrite(body, self.home, self.home, self.old, self.new,
                                mover.absolute_pattern(self.old))
        self.assertEqual(updated, f"`{(self.new / 'a#1.md').as_posix()}`")

    def test_explicit_baseline_and_log_failure(self):
        self.write("index.md", "[a](dir/a.md) [old](missing.md)")
        self.cli("baseline", "--output", "prior.tsv")
        self.config(move_log="missing-folder/log.tsv")
        self.cli("move", "dir", "out", "--apply", "--baseline", "prior.tsv", code=2)
        self.assertTrue(self.a.exists())
        self.assertEqual(self.home.read_bytes(), b"[a](dir/a.md) [old](missing.md)")
        self.config()
        self.cli("move", "dir", "out", "--apply", "--baseline", "prior.tsv")
        self.assertTrue((self.root / "out/a.md").is_file())

    def test_guards_and_stale_plan(self):
        changes = self.plan()
        self.write("index.md", "edited")
        with self.assertRaises(OSError):
            mover.apply(self.scope, self.old, self.new, changes)
        self.assertTrue(self.a.exists())
        for options in [dict(readonly=["dir"]), dict(readonly_patterns=["dir/b.md"]),
                        dict(protected_move=["dir/a.md"]), dict(private_paths=["nested"]),
                        dict(ignored=["nested"])]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                mover.guard(self.config(**options), self.old, self.new)
        for dest in [self.old / "child", self.home, self.root.parent / "outside-target"]:
            with self.assertRaises(ValueError):
                mover.guard(self.scope, self.old, dest)
        original = os.lstat

        def device(path):
            info = original(path)
            if Path(path) == self.old:
                return os.stat_result((*info[:2], info.st_dev + 1, *info[3:]))
            return info

        with patch("md_kb_guard.paths.os.lstat", device):
            with self.assertRaisesRegex(ValueError, "same filesystem"):
                check_device(self.old, self.new)

    def test_hard_link_source_and_reference(self):
        os.link(self.home, self.root / "copy.md")
        with self.assertRaises(ValueError):
            self.plan()
        os.link(self.a, self.root / "alias.md")
        with self.assertRaises(ValueError):
            mover.guard(self.scope, self.old, self.new)

    def test_sensitive_names_are_never_read(self):
        names = [".env", ".env.local.md", "credential.txt", "mySecret.md", "Api_access_KEY.md",
                 "refreshToken.json", "a.pem", "a.key", "x.p12", "x.pfx", "id_rsa.pub",
                 "id_ed25519.md", ".npmrc", ".pypirc", ".netrc"]
        private = {self.write(name, "[a](dir/a.md)") for name in names}
        self.assertTrue(all(mover.PRIVATE_NAME.search(p.name) for p in private))
        read = Path.read_bytes
        seen = []

        def audited(path):
            seen.append(path)
            return read(path)

        with patch.object(Path, "read_bytes", audited):
            self.plan()
        self.assertIn(self.home, seen)
        self.assertFalse(private.intersection(seen))

    def test_plain_and_uri_rewrite_protects_code_comments_and_remote(self):
        body = (f"{self.old.as_posix()}/a.md\n<!-- {self.old.as_posix()} -->\n"
                f"~~~\n{self.old.as_posix()}\n~~~\n<{self.a.as_uri()}>")
        result = mover.rewrite(body, self.home, self.home, self.old, self.new,
                               mover.absolute_pattern(self.old))
        self.assertEqual(result.splitlines()[0], self.new.as_posix() + "/a.md")
        self.assertEqual(result.splitlines()[1:5], body.splitlines()[1:5])
        self.assertTrue(result.endswith("<" + (self.new / "a.md").as_uri() + ">"))


class Hooks(Project):
    def setUp(self):
        super().setUp()
        self.git("init", "-q")

    def test_lf_permissions_same_and_different(self):
        target = hook.install(self.root)
        content = target.read_bytes()
        self.assertTrue(content.startswith(b"#!/bin/sh\n"))
        self.assertNotIn(b"\r", content)
        self.assertIn(b"*WindowsApps*", content)
        self.assertIn(b"import md_kb_guard", content)
        self.assertIn(b"(3, 10)", content)
        self.assertLess(content.index(b"KB_GUARD_PYTHON"), content.index(b"command -v md-kb-guard"))
        self.assertTrue(os.access(target, os.X_OK))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
        self.assertEqual(hook.install(self.root), target)
        target.write_bytes(b"my hook\n")
        with self.assertRaises(ValueError):
            hook.install(self.root)
        self.assertEqual(target.read_bytes(), b"my hook\n")

    def test_dangling_symlink(self):
        target = self.root / ".git/hooks/pre-commit"
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.symlink_to("gone")
        except OSError as error:
            if getattr(error, "winerror", None) != 1314:
                raise
            # Windows without symlink privileges: exercise the same lstat branch.
            lexists = os.path.lexists
            islink = os.path.islink
            with patch("os.path.lexists", lambda p: p == target or lexists(p)), \
                    patch("os.path.islink", lambda p: p == target or islink(p)):
                with self.assertRaisesRegex(ValueError, "Unsafe hook"):
                    hook.install(self.root)
            self.assertFalse(target.exists())
        else:
            with self.assertRaisesRegex(ValueError, "Unsafe hook"):
                hook.install(self.root)
            self.assertTrue(target.is_symlink())

    def test_worktree_and_custom_path(self):
        self.git("commit", "--allow-empty", "-qm", "start")
        tree = self.root / "linked tree"
        self.git("worktree", "add", "--detach", tree)
        self.assertEqual(hook.install(tree), self.root / ".git/hooks/pre-commit")
        self.git("config", "core.hooksPath", ".hooks here")
        self.assertEqual(hook.install(self.root), self.root / ".hooks here/pre-commit")

    def test_hook_executes_and_blocks_new_failure(self):
        config = self.write("guard settings.json", '{"editable":["."]}')
        self.write("a.md", "[old](missing)")
        self.cli("baseline", "--output", "existing issues.tsv")
        self.cli("install-hook", "--config", config, "--baseline", "existing issues.tsv")
        self.git("add", "a.md")
        self.git("commit", "-qm", "allowed")
        self.write("a.md", "[bad](other)")
        self.git("add", "a.md")
        self.git("commit", "-qm", "blocked", code=1)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "allowed")
