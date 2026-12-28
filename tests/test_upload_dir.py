"""A failed remote upload-dir check leaves the saved path unchanged."""

import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ZSH = SRC / "sshgo.zsh"


class UploadDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.lib = self.home / "lib"
        self.lib.mkdir()
        self.log = self.home / "auth-log"
        auth = self.lib / "sshgo-auth"
        auth.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import os, sys
            with open(os.environ["AUTH_LOG"], "a") as handle:
                handle.write("\\0".join(sys.argv[1:]) + "\\n")
            mode = os.environ.get("CHECK_MODE", "exec")
            if mode == "ssh-fail":
                raise SystemExit(7)
            os.execvp("sh", ["sh", "-c", sys.argv[-1]])
            """))
        auth.chmod(0o755)
        self.setting = self.home / ".config" / "sshgo" / "hosts" / "sample.upload-dir"
        self.setting.parent.mkdir(parents=True)
        self.setting.write_text("/old/incoming\n")
        self.remote = self.home / "incoming"
        self.remote.mkdir()
        self.env = dict(os.environ)
        self.env.update(
            HOME=str(self.home),
            SSHGO_LIBDIR=str(self.lib),
            AUTH_LOG=str(self.log),
            CHECK_MODE="exec",
            NO_COLOR="1",
        )

    def run_setup(self, directory):
        self.log.write_text("")
        return subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH),
             "setup", "sample", "upload-dir", directory],
            env=self.env, capture_output=True, text=True, timeout=15,
        )

    def test_remote_rejection_keeps_the_saved_path(self):
        missing = self.home / "missing"
        result = self.run_setup(str(missing))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"sshgo: upload directory is not a directory: {missing}", result.stderr)
        self.assertEqual(self.setting.read_text(), "/old/incoming\n")
        self.assertIn("sample", self.log.read_text())
        self.assertIn("-T", self.log.read_text().split("\0"))

    def test_symlink_rejection_keeps_the_saved_path(self):
        link = self.home / "linked"
        link.symlink_to(self.remote, target_is_directory=True)
        result = self.run_setup(str(link))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"sshgo: upload directory cannot be a symlink: {link}", result.stderr)
        self.assertEqual(self.setting.read_text(), "/old/incoming\n")

    def test_symlink_with_directory_suffix_is_still_rejected(self):
        link = self.home / "linked"
        link.symlink_to(self.remote, target_is_directory=True)
        for suffix in ("/", "/.", "//./"):
            with self.subTest(suffix=suffix):
                result = self.run_setup(str(link) + suffix)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("cannot be a symlink", result.stderr)
                self.assertEqual(self.setting.read_text(), "/old/incoming\n")

    def test_ssh_failure_keeps_the_saved_path(self):
        self.env["CHECK_MODE"] = "ssh-fail"
        result = self.run_setup(str(self.remote))
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn(
            "sshgo: could not check the upload directory on sample (SSH exit 7). The saved path was not changed.",
            result.stderr,
        )
        self.assertNotIn("Saved the default upload directory", result.stderr)
        self.assertEqual(self.setting.read_text(), "/old/incoming\n")

    def test_invalid_path_does_not_connect_or_write(self):
        result = self.run_setup("relative/incoming")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("absolute path", result.stderr)
        self.assertEqual(self.log.read_text(), "")
        self.assertEqual(self.setting.read_text(), "/old/incoming\n")

    def test_successful_check_saves_the_new_path(self):
        result = self.run_setup(str(self.remote))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Saved the default upload directory", result.stderr)
        self.assertEqual(self.setting.read_text(), f"{self.remote}\n")
        logged = self.log.read_text()
        self.assertIn("sshgo-dir-ok", logged)
        self.assertIn("--", logged.split("\0"))
        self.assertIn("sample", logged.split("\0"))


if __name__ == "__main__":
    unittest.main()
