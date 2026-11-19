"""Offline regression tests; never source the project's private credentials."""

from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest


class LegacyLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="porimon-launcher-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        (self.root / "configs").mkdir()
        (self.root / "repos" / "PokeLLMon").mkdir(parents=True)
        source = Path(__file__).resolve().parents[1] / "scripts" / "run_gpt_paper.sh"
        self.launcher = self.root / "scripts" / "run_gpt_paper.sh"
        shutil.copyfile(source, self.launcher)
        self.env = {"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1"}
        self.command = [
            sys.executable, "-B", "-c",
            "import os; from pathlib import Path; "
            "print(os.environ['OPENAI_MODEL']); print(Path.cwd().name)",
        ]

    def run_launcher(self, *args):
        return subprocess.run(
            ["/bin/bash", str(self.launcher), *args],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10,
        )

    def configure(self, path, model):
        path.write_text(f"OPENAI_API_KEY=offline-dummy-key\nOPENAI_MODEL={model}\n", encoding="utf-8")

    def test_exported_settings_work_without_env_file(self):
        self.env.update(OPENAI_API_KEY="offline-dummy-key", OPENAI_MODEL="exported-model")
        result = self.run_launcher(*self.command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["exported-model", "PokeLLMon"])

    def test_project_file_precedes_root_file_and_exported_values(self):
        self.configure(self.root / "configs" / "gpt_paper.env", "project-model")
        self.configure(self.root / ".env", "root-model")
        self.env.update(OPENAI_API_KEY="offline-dummy-key", OPENAI_MODEL="exported-model")
        result = self.run_launcher(*self.command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], "project-model")

    def test_explicit_env_file_takes_precedence(self):
        self.configure(self.root / "configs" / "gpt_paper.env", "project-model")
        explicit = self.root / "custom settings.env"
        self.configure(explicit, "explicit-model")
        self.env["GPT_PAPER_ENV_FILE"] = str(explicit)
        result = self.run_launcher(*self.command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], "explicit-model")

    def test_root_env_file_is_supported(self):
        self.configure(self.root / ".env", "root-model")
        result = self.run_launcher(*self.command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], "root-model")

    def test_missing_explicit_env_file_fails_without_running_command(self):
        self.env.update(OPENAI_API_KEY="offline-dummy-key", OPENAI_MODEL="exported-model")
        self.env["GPT_PAPER_ENV_FILE"] = str(self.root / "missing.env")
        result = self.run_launcher(*self.command)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not name an existing file", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_missing_settings_fail_without_running_command(self):
        result = self.run_launcher(*self.command)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Set OPENAI_API_KEY and OPENAI_MODEL", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_help_does_not_source_a_configuration_file(self):
        (self.root / "configs" / "gpt_paper.env").write_text("exit 99\n", encoding="utf-8")
        result = self.run_launcher("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage:", result.stdout)


if __name__ == "__main__":
    unittest.main()
