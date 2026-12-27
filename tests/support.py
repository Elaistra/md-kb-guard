import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from md_kb_guard.scope import Scope

SRC = Path(__file__).resolve().parents[1] / "src"


class Project(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="notes with spaces ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.env = dict(os.environ, PYTHONPATH=str(SRC), PYTHONDONTWRITEBYTECODE="1",
                        KB_GUARD_PYTHON=Path(sys.executable).as_posix(),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT="0",
                        GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.org",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.org")
        override = patch.dict(os.environ, self.env)
        override.start()
        self.addCleanup(override.stop)

    def write(self, name, text=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def config(self, **options):
        return Scope(self.write("kb-guard.json", json.dumps(options)))

    def git(self, *args, data=None, code=0):
        result = subprocess.run(["git", *map(str, args)], cwd=self.root, input=data,
                                env=self.env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, result.stderr.decode(errors="replace"))
        return result.stdout.decode().strip()

    def cli(self, *args, cwd=None, code=0):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "md_kb_guard",
                                 *map(str, args)], cwd=cwd or self.root, env=self.env,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        self.assertNotIn(b"Traceback", result.stderr)
        return result.stdout.decode()
