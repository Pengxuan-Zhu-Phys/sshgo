"""Doctor probes ProxyJump and never executes a user ProxyCommand."""

import json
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


class Doctor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.lib = self.home / "lib"
        self.lib.mkdir()
        shutil.copyfile(SRC / "sshgo.zsh", self.lib / "sshgo.zsh")
        shutil.copyfile(SRC / "sshgo-hosts.py", self.lib / "sshgo-hosts.py")
        self.log = self.home / "ssh-log"
        self.stub = self.home / "ssh"
        self.stub.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import json, os, sys, time
            log = os.environ["SSH_LOG"]
            with open(log, "a") as handle:
                handle.write(json.dumps(sys.argv[1:]) + "\\n")
            if "-G" in sys.argv:
                configs = json.loads(os.environ["SSH_G"])
                text = configs.get(sys.argv[-1])
                if text is None:
                    sys.stderr.write("missing config\\n")
                    raise SystemExit(1)
                sys.stdout.write(text)
                raise SystemExit(0)
            mode = os.environ.get("SSH_PROBE_MODE", "ok")
            if mode == "denied":
                sys.stderr.write("Permission denied\\n")
                raise SystemExit(255)
            if mode == "sleep":
                time.sleep(30)
            if any(arg.startswith("ProxyCommand=/tmp/evil") for arg in sys.argv):
                sys.stderr.write("executed user proxy\\n")
                raise SystemExit(99)
            raise SystemExit(0)
            """))
        self.stub.chmod(0o755)
        auth = self.lib / "sshgo-auth"
        auth.write_text("#!/bin/sh\nexit 0\n")
        auth.chmod(0o755)
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh" / "config").write_text("Host lab\n  HostName lab.example\n")
        self.configs = {
            "lab": "user tester\nhostname lab.example\nport 22\nproxyjump none\nproxycommand none\n",
            "jump": "user jumper\nhostname jump.example\nport 2222\nproxyjump none\nproxycommand none\n",
        }

    def run_doctor(self, *args, mode="ok", timeout=8):
        self.log.write_text("")
        env = dict(os.environ)
        env.update(
            HOME=str(self.home),
            SSHGO_LIBDIR=str(self.lib),
            SSHGO_SSH_BIN=str(self.stub),
            SSH_LOG=str(self.log),
            SSH_G=json.dumps(self.configs),
            SSH_PROBE_MODE=mode,
            NO_COLOR="1",
        )
        return subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), "doctor", *args],
            env=env, capture_output=True, text=True, timeout=timeout,
        )

    def invocations(self):
        return [json.loads(line) for line in self.log.read_text().splitlines() if line]

    def test_proxyjump_hop_disables_trust_updates_and_passwords(self):
        self.configs["lab"] = (
            "user tester\nhostname lab.example\nport 22\n"
            "proxyjump jump\nproxycommand none\n"
        )
        result = self.run_doctor("lab")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("authenticated without a password prompt", result.stdout + result.stderr)
        probes = [item for item in self.invocations() if "-G" not in item]
        self.assertEqual(len(probes), 1, self.invocations())
        argv = probes[0]
        options = {}
        index = 0
        while index < len(argv):
            if argv[index] == "-o" and index + 1 < len(argv):
                key, _, value = argv[index + 1].partition("=")
                options[key] = value
                index += 2
                continue
            index += 1
        for key in ("CheckHostIP", "StrictHostKeyChecking", "UpdateHostKeys"):
            self.assertIn(key, options)
        self.assertEqual(options["CheckHostIP"], "no")
        self.assertEqual(options["StrictHostKeyChecking"], "yes")
        self.assertEqual(options["UpdateHostKeys"], "no")
        self.assertEqual(options["PasswordAuthentication"], "no")
        self.assertEqual(options["KbdInteractiveAuthentication"], "no")
        self.assertEqual(options["ProxyJump"], "none")
        self.assertNotIn("UserKnownHostsFile", options)
        chain = options["ProxyCommand"]
        for option in (
            "CheckHostIP=no", "StrictHostKeyChecking=yes", "UpdateHostKeys=no",
            "PasswordAuthentication=no", "KbdInteractiveAuthentication=no", "BatchMode=yes",
        ):
            self.assertIn(option, chain)
        self.assertNotIn("UserKnownHostsFile", chain)
        self.assertNotIn("/tmp/evil", chain)
        self.assertNotIn("executed user proxy", result.stderr)

    def test_user_proxycommand_is_not_executed(self):
        self.configs["lab"] = (
            "user tester\nhostname lab.example\nport 22\nproxyjump none\n"
            "proxycommand /tmp/evil-proxy %h %p\n"
        )
        result = self.run_doctor("lab")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Connection probe skipped because lab uses ProxyCommand.", result.stderr)
        self.assertTrue(all("-G" in item for item in self.invocations()))
        self.assertNotIn("/tmp/evil-proxy", result.stdout)

    def test_jump_hop_proxycommand_is_not_executed(self):
        self.configs["lab"] = (
            "user tester\nhostname lab.example\nport 22\nproxyjump jump\nproxycommand none\n"
        )
        self.configs["jump"] = (
            "user jumper\nhostname jump.example\nport 2222\nproxyjump none\n"
            "proxycommand /tmp/evil-proxy %h %p\n"
        )
        result = self.run_doctor("lab")
        self.assertEqual(result.returncode, 1)
        self.assertIn("uses ProxyCommand", result.stderr)
        self.assertTrue(all("-G" in item for item in self.invocations()))

    def test_saved_password_is_not_used(self):
        result = self.run_doctor("lab", mode="denied")
        self.assertEqual(result.returncode, 1)
        self.assertIn("A saved sshgo password exists for this endpoint. This probe does not use it.", result.stderr)
        probes = [item for item in self.invocations() if "-G" not in item]
        self.assertEqual(len(probes), 1)
        joined = " ".join(probes[0])
        self.assertIn("CheckHostIP=no", joined)
        self.assertNotIn("PasswordAuthentication=no", joined)
        self.assertNotIn("saved-secret", joined)

    def test_jump_probe_timeout_is_reported(self):
        self.configs["lab"] = (
            "user tester\nhostname lab.example\nport 22\nproxyjump jump\nproxycommand none\n"
        )
        env_timeout = os.environ.get("SSHGO_DOCTOR_TIMEOUT")
        os.environ["SSHGO_DOCTOR_TIMEOUT"] = "0.4"
        try:
            result = self.run_doctor("lab", mode="sleep", timeout=8)
        finally:
            if env_timeout is None:
                os.environ.pop("SSHGO_DOCTOR_TIMEOUT", None)
            else:
                os.environ["SSHGO_DOCTOR_TIMEOUT"] = env_timeout
        self.assertEqual(result.returncode, 1)
        self.assertIn("The SSH probe timed out (20s) through ProxyJump.", result.stderr)
