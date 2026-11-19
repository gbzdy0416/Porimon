"""Check fresh-checkout launch preparation without starting a server."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


class ShowdownLauncherTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="porimon-showdown-launcher-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "scripts").mkdir()
        self.server = self.root / "repos" / "pokemon-showdown"
        (self.server / "config").mkdir(parents=True)
        (self.server / "config" / "config-example.js").write_text("exports.port = 8000;\n")
        launcher = Path(__file__).resolve().parents[1] / "scripts" / "start_showdown.sh"
        self.launcher = self.root / "scripts" / "start_showdown.sh"
        shutil.copyfile(launcher, self.launcher)
        binaries = self.root / "bin"
        binaries.mkdir()
        stub = binaries / "node"
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        stub.chmod(0o755)
        self.env = {"PATH": str(binaries) + os.pathsep + os.defpath}

    def launch(self):
        result = subprocess.run(["/bin/bash", str(self.launcher)],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-3:],
                         ["pokemon-showdown", "start", "--no-security"])
        return result

    def test_first_launch_creates_config_and_runtime_directories(self):
        self.launch()
        self.assertEqual((self.server / "config" / "config.js").read_text(),
                         "exports.port = 8000;\n")
        self.assertTrue((self.server / "logs" / "repl").is_dir())
        self.assertTrue((self.server / "config" / "chat-plugins").is_dir())

    def test_existing_local_config_is_preserved(self):
        config = self.server / "config" / "config.js"
        config.write_text("exports.port = 18000;\n")
        self.launch()
        self.assertEqual(config.read_text(), "exports.port = 18000;\n")


if __name__ == "__main__":
    unittest.main()
