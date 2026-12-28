"""show lists only identity files on disk and omits ProxyJump none."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ZSH = SRC / "sshgo.zsh"


class Show(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.lib = self.home / "lib"
        self.lib.mkdir()
        shutil.copyfile(SRC / "sshgo-hosts.py", self.lib / "sshgo-hosts.py")
        shutil.copyfile(SRC / "sshgo_ssh.py", self.lib / "sshgo_ssh.py")
        key = self.home / ".ssh"
        key.mkdir()
        self.identity = key / "id_real"
        self.identity.write_text("not-a-real-key\n")
        self.identity_dir = key / "id_dir"
        self.identity_dir.mkdir()
        self.log = self.home / "ssh-log"
        self.stub = self.home / "ssh"
        self.stub.write_text(textwrap.dedent("""\
            #!/bin/sh
            printf '%s\\n' "$*" >> "$SSH_LOG"
            if [ "$1" != -G ]; then
              echo 'ssh was not config-only' >&2
              exit 99
            fi
            cat "$SSH_G"
            """))
        self.stub.chmod(0o755)
        self.config = self.home / "ssh-g"
        self.env = dict(os.environ)
        self.env.update(
            HOME=str(self.home),
            SSHGO_LIBDIR=str(self.lib),
            SSHGO_SSH_BIN=str(self.stub),
            SSH_LOG=str(self.log),
            SSH_G=str(self.config),
            NO_COLOR="1",
        )

    def show(self, text):
        self.config.write_text(text)
        self.log.write_text("")
        return subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), "show", "sample"],
            env=self.env, capture_output=True, text=True, timeout=10,
        )

    def test_omits_missing_identities_and_proxyjump_none(self):
        missing = self.home / ".ssh" / "id_missing"
        result = self.show(textwrap.dedent(f"""\
            hostname sample.invalid
            user testuser
            port 2222
            identityfile {missing}
            identityfile {self.identity_dir}
            identityfile {self.home}/.ssh/~/not-expanded
            proxyjump none
            proxycommand /tmp/evil-proxy
            controlmaster no
            controlpersist no
            controlpath none
            identitiesonly yes
            stricthostkeychecking accept-new
            localcommand echo-secret-cmd
            identityagent SSH_AUTH_SOCK
            """))
        self.assertEqual(result.returncode, 0, result.stderr)
        text = result.stdout
        self.assertIn("IdentityFile none on disk", text)
        self.assertNotIn(str(missing), text)
        self.assertNotIn(str(self.identity_dir), text)
        self.assertNotIn("ProxyJump", text)
        self.assertIn(
            'Sharing off. See the README section "Reusing connections" to turn it on.',
            text,
        )
        self.assertNotIn("echo-secret-cmd", text)
        self.assertNotIn("SSH_AUTH_SOCK", text)
        self.assertNotIn("/tmp/evil-proxy", text)
        self.assertNotIn("proxycommand", text.lower())
        self.assertTrue(all(line.startswith("-G ") for line in self.log.read_text().splitlines()))

    def test_tilde_identity_paths_are_expanded_before_checking_disk(self):
        result = self.show("identityfile ~/.ssh/id_missing\nidentityfile ~/.ssh/id_real\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.identity), result.stdout)
        self.assertNotIn("none on disk", result.stdout)

    def test_lists_an_identity_on_disk_and_a_real_jump(self):
        result = self.show(textwrap.dedent(f"""\
            hostname sample.invalid
            user testuser
            port 2222
            identityfile {self.home}/.ssh/id_missing
            identityfile {self.identity}
            proxyjump jump.example
            controlmaster auto
            controlpersist 60s
            controlpath {self.home}/.ssh/cm-%n
            """))
        self.assertEqual(result.returncode, 0, result.stderr)
        text = result.stdout
        self.assertIn(f"IdentityFile {self.identity}", text)
        self.assertNotIn("id_missing", text)
        self.assertNotIn("none on disk", text)
        self.assertIn("ProxyJump", text)
        self.assertIn("jump.example", text)
        self.assertNotIn("Sharing off", text)
        self.assertIn("ControlMaster", text)
        self.assertIn("ControlPath", text)


if __name__ == "__main__":
    unittest.main()
