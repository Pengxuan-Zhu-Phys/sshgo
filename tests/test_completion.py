"""zsh completion reads aliases from sshgo --list and does not connect."""

from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
COMPLETION = SRC / "_sshgo"


class Completion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.lib = self.home / "lib"
        self.lib.mkdir()
        shutil.copyfile(SRC / "sshgo-hosts.py", self.lib / "sshgo-hosts.py")
        shutil.copyfile(SRC / "sshgo_ssh.py", self.lib / "sshgo_ssh.py")
        shutil.copyfile(SRC / "sshgo.zsh", self.lib / "sshgo.zsh")
        self.log = self.home / "sshgo-args"
        self.ssh_log = self.home / "ssh-calls"
        wrapper = self.bin / "sshgo"
        wrapper.write_text(
            "#!/usr/bin/env zsh\n"
            "print -r -- \"$*\" >> \"$SSHGO_ARG_LOG\"\n"
            "if [[ $# -eq 1 && $1 == --list ]]; then\n"
            "  source \"$SSHGO_LIBDIR/sshgo.zsh\"\n"
            "  sshgo --list\n"
            "  exit $?\n"
            "fi\n"
            "print -u2 'unexpected sshgo invocation'\n"
            "exit 99\n"
        )
        wrapper.chmod(0o755)
        ssh = self.bin / "ssh"
        ssh.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"$SSHGO_SSH_LOG\"\n"
            "exit 97\n"
        )
        ssh.chmod(0o755)
        absolute = self.home / "usr-bin-ssh"
        absolute.write_text(ssh.read_text())
        absolute.chmod(0o755)
        ssh_dir = self.home / ".ssh"
        ssh_dir.mkdir()
        (ssh_dir / "config").write_text("Include extra.conf\nHost local\n")
        (ssh_dir / "extra.conf").write_text("Host included\n")
        self.env = dict(os.environ)
        self.env.update(
            HOME=str(self.home),
            PATH=f"{self.bin}:{os.environ.get('PATH', '')}",
            SSHGO_LIBDIR=str(self.lib),
            SSHGO_ARG_LOG=str(self.log),
            SSHGO_SSH_LOG=str(self.ssh_log),
            SSHGO_SSH_BIN=str(absolute),
            NO_COLOR="1",
        )

    def complete(self, words):
        self.log.write_text("")
        self.ssh_log.write_text("")
        quoted = " ".join("'" + word.replace("'", "'\\''") + "'" for word in words)
        directory = "'" + str(SRC).replace("'", "'\\''") + "'"
        script = (
            "compadd() {\n"
            "  local -i literal=0\n"
            "  local arg\n"
            "  for arg in \"$@\"; do\n"
            "    if (( ! literal )); then\n"
            "      case \"$arg\" in\n"
            "        --) literal=1; continue ;;\n"
            "        -*) continue ;;\n"
            "      esac\n"
            "    fi\n"
            "    printf '%s\\n' \"$arg\"\n"
            "  done\n"
            "}\n"
            f"words=({quoted})\n"
            f"CURRENT={len(words)}\n"
            f"fpath=({directory})\n"
            "autoload -Uz _sshgo\n"
            "_sshgo\n"
        )
        result = subprocess.run(
            ["zsh", "-f", "-c", script],
            env=self.env, cwd=self.home, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return [line for line in result.stdout.splitlines() if line]

    def test_source_does_not_invoke_ssh(self):
        text = COMPLETION.read_text()
        self.assertNotIn("ssh -G", text)
        self.assertNotIn("/usr/bin/ssh", text)
        self.assertNotRegex(text, r"(^|[^A-Za-z0-9_])_ssh([^A-Za-z0-9_]|$)")

    def test_forget_completes_included_alias_from_list_only(self):
        found = self.complete(["sshgo", "forget", ""])
        self.assertIn("included", found)
        self.assertIn("local", found)
        self.assertIn("--yes", found)
        self.assertEqual(self.log.read_text().splitlines(), ["--list"])
        self.assertEqual(self.ssh_log.read_text(), "")

    def test_manual_is_only_offered_once(self):
        first = self.complete(["sshgo", ""])
        self.assertIn("--manual", first)
        self.assertIn("included", first)
        again = self.complete(["sshgo", "--manual", ""])
        self.assertNotIn("--manual", again)
        self.assertIn("included", again)
        self.assertIn("forget", again)
        self.assertEqual(self.log.read_text().splitlines(), ["--list"])

    def test_session_actions_have_no_remote_names(self):
        found = self.complete(["sshgo", "session", "included", ""])
        self.assertEqual(found, ["list", "new", "resume", "detach"])
        self.assertEqual(self.log.read_text(), "")
        screen = self.complete(["sshgo", "included", "--screen", ""])
        self.assertEqual(screen, ["list", "new", "resume", "detach"])

    def test_dashdash_and_setup_actions(self):
        hosts = self.complete(["sshgo", "--", ""])
        self.assertIn("included", hosts)
        self.assertNotIn("forget", hosts)
        actions = self.complete(["sshgo", "setup", "included", ""])
        self.assertEqual(actions, ["remote-root", "upload-dir", "warpify", "vscode-server"])
        clear = self.complete(["sshgo", "setup", "included", "upload-dir", ""])
        self.assertEqual(clear, ["--clear"])
        dry = self.complete(["sshgo", "setup", "included", "warpify", ""])
        self.assertEqual(dry, ["--dry-run"])
        tunnel = self.complete(["sshgo", "tunnel", "included", ""])
        self.assertEqual(tunnel, [])

    def test_packaging_installs_helper_and_completion(self):
        deb = (ROOT / "scripts/build-deb.sh").read_text()
        self.assertIn("usr/lib/sshgo/sshgo-hosts.py", deb)
        self.assertIn("usr/lib/sshgo/sshgo_ssh.py", deb)
        self.assertIn("usr/share/zsh/vendor-completions/_sshgo", deb)
        formula = (ROOT / "packaging/homebrew/sshgo.rb.in").read_text()
        self.assertIn('zsh_completion.install "src/_sshgo"', formula)
        self.assertIn("src/sshgo-hosts.py", formula)
        self.assertIn("src/sshgo_ssh.py", formula)
        renderer = (ROOT / "scripts/render-homebrew-formula.py").read_text()
        self.assertIn("@VERSION@", renderer)
        self.assertIn("@SHA256@", renderer)


if __name__ == "__main__":
    unittest.main()
