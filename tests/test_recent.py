"""Recent hosts reorder only the interactive picker."""

import os
import pty
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ZSH = SRC / "sshgo.zsh"


class RecentHosts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.lib = self.home / "lib"
        self.lib.mkdir()
        shutil.copyfile(SRC / "sshgo-hosts.py", self.lib / "sshgo-hosts.py")
        shutil.copyfile(SRC / "sshgo_ssh.py", self.lib / "sshgo_ssh.py")
        self.auth_log = self.home / "auth-log"
        self.auth_rc = self.home / "auth-rc"
        self.auth_rc.write_text("0\n")
        auth = self.lib / "sshgo-auth"
        auth.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$1\" >> \"$TEST_AUTH_LOG\"\n"
            "code=$(cat \"$TEST_AUTH_RC\")\n"
            "exit \"$code\"\n"
        )
        auth.chmod(0o755)
        ssh_dir = self.home / ".ssh"
        ssh_dir.mkdir()
        names = ["a", "b", "c", "d", "e", "f", "g", "h", "i"]
        (ssh_dir / "config").write_text("".join(f"Host {name}\n" for name in names))
        self.env = dict(os.environ)
        self.env.update(
            HOME=str(self.home),
            SSHGO_LIBDIR=str(self.lib),
            SSHGO_SSH_BIN="/usr/bin/false",
            XDG_CONFIG_HOME=str(self.home / "xdg"),
            TEST_AUTH_LOG=str(self.auth_log),
            TEST_AUTH_RC=str(self.auth_rc),
            NO_COLOR="1",
            COLUMNS="120",
            TERM="dumb",
        )
        self.recent = self.home / "xdg" / "sshgo" / "recent"

    def run_cli(self, *args):
        result = subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), *args],
            env=self.env, capture_output=True, text=True, timeout=15,
        )
        return result

    def run_pty(self, args, feed=b""):
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), *args],
            stdin=slave, stdout=slave, stderr=subprocess.PIPE,
            env=self.env, cwd=self.home,
        )
        os.close(slave)
        chunks = []

        def drain():
            try:
                while True:
                    data = os.read(master, 4096)
                    if not data:
                        break
                    chunks.append(data)
            except OSError:
                pass

        thread = threading.Thread(target=drain, daemon=True)
        thread.start()
        if feed:
            os.write(master, feed)
        try:
            _, err = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, err = proc.communicate()
        os.close(master)
        thread.join(timeout=2)
        return proc.returncode, b"".join(chunks).decode(errors="replace"), err.decode(errors="replace")

    def test_successful_tty_connect_records_and_piped_list_stays_config_order(self):
        code, _, err = self.run_pty(["a"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.recent.read_text(), "a\n")
        self.assertEqual(stat_mode(self.recent) & 0o777, 0o600)

        code, _, err = self.run_pty(["b"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.recent.read_text(), "b\na\n")

        self.auth_rc.write_text("255\n")
        code, _, err = self.run_pty(["c"])
        self.assertEqual(code, 255, err)
        self.assertEqual(self.recent.read_text(), "b\na\n")
        self.auth_rc.write_text("0\n")

        listed = self.run_cli("--list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(listed.stdout, "a\nb\nc\nd\ne\nf\ng\nh\ni\n")
        self.assertNotIn("recent", listed.stdout)
        self.assertNotIn("@", listed.stdout)

        number = self.run_cli("1")
        self.assertEqual(number.returncode, 0, number.stderr)
        self.assertEqual(self.auth_log.read_text().splitlines()[-1], "a")
        self.assertEqual(self.recent.read_text(), "b\na\n")

        code, _, err = self.run_pty([], feed=b"1\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.auth_log.read_text().splitlines()[-1], "b")
        self.assertLess(err.find(" b "), err.find(" a "))

        code, tty_list, err = self.run_pty(["--list"])
        self.assertEqual(code, 0, err)
        self.assertLess(tty_list.find("a"), tty_list.find("b"))
        marked = [line for line in tty_list.splitlines() if "recent" in line]
        self.assertTrue(any(" b " in line for line in marked), tty_list)
        self.assertFalse(any(" c " in line and "recent" in line for line in tty_list.splitlines()), tty_list)

    def test_remember_preserves_caller_umask(self):
        result = subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; hosts=(a); umask 022; _sshgo_remember a; umask', str(ZSH)],
            env=self.env, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(int(result.stdout.strip(), 8), 0o022)
        self.assertEqual(stat_mode(self.recent) & 0o777, 0o600)

    def test_ninth_alias_drops_the_oldest(self):
        for name in ("a", "b", "c", "d", "e", "f", "g", "h", "i"):
            code, _, err = self.run_pty([name])
            self.assertEqual(code, 0, err)
        self.assertEqual(
            self.recent.read_text().splitlines(),
            ["i", "h", "g", "f", "e", "d", "c", "b"],
        )

    def test_symlink_recent_file_is_not_followed(self):
        self.recent.parent.mkdir(parents=True)
        outside = self.home / "outside"
        outside.write_text("kept\n")
        self.recent.symlink_to(outside)
        code, _, err = self.run_pty(["a"])
        self.assertEqual(code, 0, err)
        self.assertIn("Refusing to use a symlink for recent hosts:", err)
        self.assertEqual(outside.read_text(), "kept\n")
        self.assertTrue(self.recent.is_symlink())


def stat_mode(path):
    return path.stat().st_mode


if __name__ == "__main__":
    unittest.main()
