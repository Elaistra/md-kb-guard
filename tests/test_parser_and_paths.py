import os
import stat
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest.mock import patch

from md_kb_guard.markdown_parser import anchors, local_target, references
from md_kb_guard.mover import absolute_pattern, file_uri, rewrite
from md_kb_guard.paths import (glob_match, is_junction, is_link_or_reparse, norm_case,
                               path_key, read_markdown)
from md_kb_guard.scope import Rule, Scope
from support import Project


class Parsing(Project):
    def test_inline_images_definitions_code_and_masking(self):
        text = """[`a`](a.md "title") ![alt](a(b).png)
[id]: <file name.md> 'title'
<!-- [hidden](x)
--> <file:///local.md> `[ignored](x)`
~~~lang
[hidden](x)
~~~~
```
[hidden](x)
```
`/api/v1/users` `file:///abc` `E:/example.md`"""
        refs = list(references(text))
        self.assertEqual([r.destination for r in refs],
                         ["a.md", "a(b).png", "file name.md", "file:///local.md"])
        self.assertEqual([r.line for r in refs], [1, 1, 2, 4])
        self.assertEqual(refs[0].raw, '[`a`](a.md "title")')
        self.assertEqual([r.destination for r in references(text, True) if r.code],
                         ["file:///abc", "E:/example.md"])
        inline_edge = "```code``` [after-backticks](a.md)\nUse `<!--` to start comments [after-comment-code](b.md)\n"
        self.assertEqual([r.destination for r in references(inline_edge)], ["a.md", "b.md"])
        nested_and_label = "[![badge](img/ok.svg)](guide.md)\n[Note]: prose with [real](target.md)\n"
        self.assertEqual([r.destination for r in references(nested_and_label)], ["img/ok.svg", "guide.md", "target.md"])

    def test_headings(self):
        body = """# **Hello** [world](x) ###
# Hello world
你好，世界
---
<a NAME="Case"><h6 id='one'><span id="two"><div name="three">
<!-- # Hidden -->
```
# Hidden
```"""
        self.assertEqual(anchors(body),
                         {"hello-world", "hello-world-1", "你好世界", "Case", "one", "two", "three"})

    def test_uri_and_relative_decoding(self):
        source = self.root / "home.md"
        target = self.root / "本地 #.md"
        for uri in (target.as_uri(), target.as_uri().replace("file:///", "file://LOCALHOST/")):
            self.assertEqual(local_target(uri + "#A%20B", source), (target, "A B", "file"))
        self.assertEqual(local_target(r".\a%23b.md#x", source), (self.root / "a#b.md", "x", "relative"))
        self.assertEqual(local_target("#top", source), (source, "top", "relative"))
        self.assertEqual(local_target(r"a\(b\).md", source)[0], self.root / "a(b).md")
        if os.name == "nt":
            self.assertEqual(local_target("file:///E:/notes/a.md", source)[0], Path("E:/notes/a.md"))
            self.assertEqual(local_target(r"E:\notes\a.md", source)[2], "absolute")
        else:
            self.assertEqual(local_target("file:///notes/a.md", source)[0], Path("/notes/a.md"))

    def test_network_and_root_routes_rejected(self):
        for url in ["http://x", "https://x", "mailto:a@b", "//host/share", r"\\host\share",
                    "file://host/share", "file:////host/share", "file://localhost//host",
                    "file:///%2Fhost", "file:///%5Chost", "/docs/intro", "%2F%2Fhost", "a%00b"]:
            with self.subTest(url=url):
                self.assertIsNone(local_target(url, self.root / "a.md"))

    def test_uri_rewrite_both_styles(self):
        self.assertEqual(file_uri(PurePosixPath("/notes/甲#%.md"), ""), "file:///notes/甲%23%25.md")
        self.assertEqual(file_uri(PureWindowsPath("E:/notes/甲&.md"), ""), "file:///E:/notes/甲%26.md")
        self.assertEqual(file_uri(PurePosixPath("/notes/甲 #1.md"), "甲 %231.md"), "file:///notes/甲 %231.md")
        target = self.root / "old.md"
        new = self.root / "new (2).md"
        home = self.root / "home.md"
        body = f"<{target.as_uri()}> [w](/docs) [n](//host/share)"
        result = rewrite(body, home, home, target, new, absolute_pattern(target))
        self.assertNotIn("file:////", result)
        self.assertEqual(local_target(next(references(result)).destination, home)[0], new)
        self.assertTrue(result.endswith("[w](/docs) [n](//host/share)"))

    def test_case_globs_and_rule_roots(self):
        folded = os.name == "nt"
        self.assertEqual(norm_case("ABC"), "abc" if folded else "ABC")
        self.assertEqual(path_key(self.root / "B") == path_key(self.root / "b"), folded)
        rule = Rule(self.root, ("**/*.MD",), ("tmp/**",))
        self.assertEqual(rule.matches(self.root / "a.md"), folded)
        self.assertFalse(rule.matches(self.root / "tmp/a.MD"))
        scope = self.config(editable=["nested"], readonly_patterns=["logs/**"],
                            global_exclude=["cache"])
        self.assertEqual(scope.region(self.root / "nested/logs/a.md"), "readonly")
        self.assertEqual(scope.region(self.root / "nested/LOGS/a.md"), "readonly" if folded else "editable")
        self.assertEqual(scope.region(self.root / "nested/CACHE/a.md"), "ignored" if folded else "editable")
        self.assertEqual(scope.region(self.root / "logs/a.md"), "outside")
        self.assertFalse(glob_match(("a",) * 35, ("**",) * 12 + ("x",)))
        self.assertGreater(glob_match.cache_info().hits, 0)
        pattern = absolute_pattern(PurePosixPath("/notes/Ref"))
        self.assertTrue(pattern.search("/notes/Ref/p"))
        self.assertFalse(pattern.search("other/notes/Ref/p"))
        self.assertFalse(pattern.search("notes/Ref/p"))
        self.assertEqual(bool(pattern.search("/notes/ref/p")), folded)

    def test_special_files_and_reparse_points(self):
        path = self.root / "pipe.md"
        scope = Scope(root=self.root)
        if hasattr(os, "mkfifo"):
            os.mkfifo(path)
        else:
            self.write("pipe.md")
        with patch.object(stat, "S_ISREG", return_value=False):
            self.assertEqual(scope.scan(), [])
            with self.assertRaises(ValueError):
                read_markdown(path)
        if hasattr(os, "mkfifo"):
            self.assertEqual(scope.scan(), [])
            with self.assertRaises(ValueError):
                read_markdown(path)
        self.assertFalse(is_junction(path))
        with patch("md_kb_guard.paths.os.lstat") as info:
            info.return_value.st_file_attributes = 0x400
            info.return_value.st_reparse_tag = 0
            info.return_value.st_mode = stat.S_IFREG
            with patch.object(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400, create=True):
                self.assertTrue(is_link_or_reparse(path))
            info.return_value.st_reparse_tag = 0x9000001A  # Non-link cloud placeholder tag
            with patch.object(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400, create=True):
                self.assertFalse(is_link_or_reparse(path))
            info.return_value.st_reparse_tag = 0xA000000C  # IO_REPARSE_TAG_SYMLINK
            with patch.object(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400, create=True):
                self.assertTrue(is_link_or_reparse(path))
