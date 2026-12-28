"""Session actions share one parser and list does not create a tmux session."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ZSH = SRC / "sshgo.zsh"


class Session(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.lib = self.home / "lib"
        self.lib.mkdir()
        self.fake = self.home / "fakebin"
        self.fake.mkdir()
        shutil.copyfile(SRC / "sshgo-hosts.py", self.lib / "sshgo-hosts.py")
        shutil.copyfile(SRC / "sshgo_ssh.py", self.lib / "sshgo_ssh.py")
        self.auth_log = self.home / "auth-log"
        self.tmux_log = self.home / "tmux-log"
        auth = self.lib / "sshgo-auth"
        auth.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "open(os.environ['AUTH_LOG'], 'a').write('\\\\0'.join(sys.argv) + '\\n')\n"
            "if len(sys.argv) < 3 or sys.argv[-1].startswith('-'):\n"
            "    raise SystemExit(0)\n"
            "env = dict(os.environ)\n"
            "env['PATH'] = os.environ['FAKE_BIN'] + ':/usr/bin:/bin'\n"
            "env['SHELL'] = '/bin/sh'\n"
            "env['HOME'] = os.environ['TEST_HOME']\n"
            "os.execvpe('/bin/sh', ['sh', '-c', sys.argv[-1]], env)\n"
        )
        auth.chmod(0o755)
        bash = self.fake / "bash"
        bash.write_text("#!/bin/sh\nexec /bin/sh -c \"$3\" \"$4\" \"$5\" \"$6\" \"$7\"\n")
        bash.chmod(0o755)
        tmux = self.fake / "tmux"
        tmux.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"$TMUX_LOG\"\n"
            "if [ \"$1\" = list-sessions ]; then\n"
            "  echo 'no server running on /tmp/tmux-test' >&2\n"
            "  exit 1\n"
            "fi\n"
            "echo \"unexpected tmux: $*\" >&2\n"
            "exit 99\n"
        )
        tmux.chmod(0o755)
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh" / "config").write_text("Host sample\n  HostName sample.invalid\n")
        self.env = dict(os.environ)
        self.env.update(
            HOME=str(self.home),
            TEST_HOME=str(self.home),
            SSHGO_LIBDIR=str(self.lib),
            AUTH_LOG=str(self.auth_log),
            TMUX_LOG=str(self.tmux_log),
            FAKE_BIN=str(self.fake),
            NO_COLOR="1",
        )

    def run_cli(self, *args):
        return subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), *args],
            env=self.env, capture_output=True, text=True, timeout=15,
        )

    def test_list_does_not_create_a_session_named_list(self):
        result = self.run_cli("session", "sample", "list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No tmux sessions.", result.stdout)
        logged = self.tmux_log.read_text()
        self.assertIn("list-sessions", logged)
        self.assertNotIn("new-session", logged)
        self.assertNotIn("-s list", logged)
        auth = self.auth_log.read_text()
        self.assertIn("list", auth)
        self.assertIn("-T", auth)
        self.assertIn("-n", auth)

    def test_new_without_a_terminal_does_not_connect(self):
        result = self.run_cli("session", "sample", "new")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("A remote session needs an interactive terminal.", result.stderr)
        self.assertFalse(self.auth_log.exists())
        self.assertFalse(self.tmux_log.exists())

    def test_list_rejects_a_session_name(self):
        result = self.run_cli("session", "sample", "list", "work")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(self.auth_log.exists())


if __name__ == "__main__":
    unittest.main()
