"""Include-aware host listing through the shipped sshgo CLI and helper."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ZSH = SRC / "sshgo.zsh"
HELPER = SRC / "sshgo-hosts.py"


class HostListing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.ssh = self.home / ".ssh"
        self.ssh.mkdir()
        self.lib = self.home / "lib"
        self.lib.mkdir()
        shutil.copyfile(HELPER, self.lib / "sshgo-hosts.py")
        shutil.copyfile(SRC / "sshgo_ssh.py", self.lib / "sshgo_ssh.py")
        self.ssh_log = self.home / "ssh-calls"
        stub = self.home / "ssh-stub"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import os, pathlib, sys\n"
            "pathlib.Path(os.environ['SSHGO_CALL_LOG']).open('a').write(' '.join(sys.argv) + '\\n')\n"
            "target = sys.argv[-1]\n"
            "sys.stdout.write(f'user tester\\nhostname {target}.invalid\\nport 22\\n')\n"
        )
        stub.chmod(0o755)
        self.stub = stub

    def plant(self, config, **files):
        (self.ssh / "config").write_text(config)
        for name, text in files.items():
            path = self.ssh / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def run_list(self):
        env = dict(os.environ)
        env.update(
            HOME=str(self.home),
            SSHGO_LIBDIR=str(self.lib),
            SSHGO_SSH_BIN=str(self.stub),
            SSHGO_CALL_LOG=str(self.ssh_log),
            XDG_CONFIG_HOME=str(self.home / "config"),
            NO_COLOR="1",
        )
        return subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), "--list"],
            env=env, capture_output=True, text=True, timeout=15,
        )

    def aliases(self):
        env = dict(os.environ, HOME=str(self.home))
        return subprocess.run(
            ["python3", "-I", str(HELPER), "aliases"],
            env=env, capture_output=True, text=True, timeout=15,
        )

    def test_include_fixtures_and_config_order(self):
        self.plant(
            "Include star.conf\n"
            "Host first\n"
            "Host * !other\n"
            "  Include gated.conf\n"
            "Host * extra\n"
            "  Include extra.conf\n"
            "Host lab\n"
            "  Include lab.conf\n"
            "Host lab *.example work\n"
            "Host last\n",
            **{
                "star.conf": "Host fromstar\n",
                "gated.conf": "Host otherstar\nHost other\n",
                "extra.conf": "Host inner\n",
                "lab.conf": "Host secretlab\n",
            },
        )
        result = self.run_list()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "fromstar\nfirst\notherstar\nextra\ninner\nlab\nwork\nlast\n",
        )
        self.assertNotIn("secretlab", result.stdout)
        self.assertNotIn("other\n", result.stdout)
        self.assertNotIn("recent", result.stdout)
        self.assertNotIn("@", result.stdout)
        self.assertEqual(self.ssh_log.read_text() if self.ssh_log.exists() else "", "")

    def test_relative_include_anchors_at_ssh_directory(self):
        self.plant(
            "Include nested/mid.conf\nHost visible\n",
            **{
                "nested/mid.conf": "Include rel.conf\n",
                "rel.conf": "Host anchored\n",
                "nested/rel.conf": "Host beside\n",
            },
        )
        result = self.run_list()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "anchored\nvisible\n")
        self.assertNotIn("beside", result.stdout)

    def test_glob_order_equals_and_quotes(self):
        self.plant(
            'Include config.d/*.conf\nHost=quoted "my host"\nHost b\nHost a\n',
            **{
                "config.d/b.conf": "Host fromb\n",
                "config.d/a.conf": "Host froma\n",
            },
        )
        result = self.run_list()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "froma\nfromb\nquoted\nmy host\nb\na\n")

    def test_example_shape_stays_one_alias(self):
        self.plant("Host example\n  HostName example.invalid\n  User testuser\n")
        result = self.run_list()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "example\n")
        self.assertEqual(result.stderr, "")

    def test_missing_empty_and_parse_failures(self):
        missing = self.run_list()
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(missing.stdout, "")
        self.assertIn("No SSH config at ~/.ssh/config.", missing.stderr)
        self.assertIn("Add a Host entry, then run sshgo.", missing.stderr)
        self.assertNotIn("No servers configured.", missing.stderr)

        self.plant("Host *\n")
        empty = self.run_list()
        self.assertEqual(empty.returncode, 1)
        self.assertEqual(empty.stdout, "")
        self.assertIn("No explicit host aliases to list.", empty.stderr)
        self.assertIn("Wildcard Host lines and Include files that add no alias are not servers.", empty.stderr)
        self.assertNotIn("No SSH config", empty.stderr)

        self.plant('Host "oops\nHost later\n')
        broken = self.run_list()
        self.assertEqual(broken.returncode, 2)
        self.assertEqual(broken.stdout, "")
        self.assertIn("Could not read SSH configuration:", broken.stderr)
        self.assertIn("Host aliases were not listed. This is not an empty server list.", broken.stderr)
        self.assertNotIn("later", broken.stdout)
        self.assertNotIn("No explicit host aliases", broken.stderr)

    def test_skipped_include_keeps_later_alias(self):
        self.plant(
            "Include %h.conf\n"
            "Include ${SSHGO_MISSING_INCLUDE}\n"
            "Include adir\n"
            "Host later\n",
        )
        (self.ssh / "adir").mkdir()
        (self.ssh / "token-only.conf").write_text("Host onlytoken\n")
        result = self.run_list()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "later\n")
        self.assertNotIn("onlytoken", result.stdout)

    def test_include_depth_and_cycle(self):
        lines = []
        previous = "config"
        for depth in range(1, 17):
            name = f"d{depth}.conf"
            lines.append((previous, f"Include {name}\n"))
            previous = name
        lines.append((previous, "Host deep\n"))
        text = {name: body for name, body in lines if name != "config"}
        self.plant(lines[0][1], **text)
        ok = self.run_list()
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(ok.stdout, "deep\n")

        (self.ssh / "d16.conf").write_text("Include d17.conf\n")
        (self.ssh / "d17.conf").write_text("Host toodeep\nHost deep\n")
        too_deep = self.run_list()
        self.assertEqual(too_deep.returncode, 2)
        self.assertEqual(too_deep.stdout, "")
        self.assertIn("include depth exceeds 16", too_deep.stderr)

        (self.ssh / "config").write_text("Include loop.conf\nHost after\n")
        (self.ssh / "loop.conf").write_text("Include config\n")
        cycle = self.run_list()
        self.assertEqual(cycle.returncode, 2)
        self.assertEqual(cycle.stdout, "")
        self.assertIn("include loop", cycle.stderr)

    def test_helper_exit_codes_stay_internal(self):
        env = dict(os.environ, HOME=str(self.home))
        missing = subprocess.run(
            ["python3", "-I", str(HELPER), "aliases"],
            env=env, capture_output=True, timeout=15,
        )
        self.assertEqual(missing.returncode, 3)
        self.assertEqual(missing.stdout, b"")

        (self.ssh / "config").write_text("Host *\n")
        none = self.aliases()
        self.assertEqual(none.returncode, 0)
        self.assertEqual(none.stdout, "")

        (self.ssh / "config").write_text('Host "oops\n')
        bad = self.aliases()
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, "")
        self.assertIn("unclosed quote", bad.stderr)

    def test_endpoint_cache_ignores_preserved_mtime_after_content_change(self):
        self.plant("Host sample\n  HostName sample.invalid\n  User tester\n")
        env = dict(
            os.environ,
            HOME=str(self.home),
            SSHGO_SSH_BIN=str(self.stub),
            SSHGO_CALL_LOG=str(self.ssh_log),
            XDG_CONFIG_HOME=str(self.home / "config"),
        )
        command = ["python3", "-I", str(HELPER), "endpoints"]
        first = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, "sample\ttester\tsample.invalid\t22\n")
        self.assertEqual(self.ssh_log.read_text().count("\n"), 1)

        second = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout, first.stdout)
        self.assertEqual(self.ssh_log.read_text().count("\n"), 1)

        config = self.ssh / "config"
        info = config.stat()
        config.write_text("Host sample\n  HostName changed.invalid\n  User tester\n")
        os.utime(config, ns=(info.st_atime_ns, info.st_mtime_ns))
        third = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(third.returncode, 0, third.stderr)
        self.assertEqual(self.ssh_log.read_text().count("\n"), 2)

        cache = self.home / "config/sshgo/cache/endpoints-v1.json"
        os.utime(cache, (0, 0))
        expired = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(expired.returncode, 0, expired.stderr)
        self.assertEqual(self.ssh_log.read_text().count("\n"), 3)

    def test_alias_quotes_equals_negation_and_match_include(self):
        self.plant(
            "Host 'lab'\nHost =work\nHost gone keep !gone\n"
            "Match host dev*,!dev-old\n  Include 'dev hosts'\nHost end\n",
            **{"dev hosts": "Host dev-a dev-old other\n"},
        )
        result = self.run_list()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "lab\nwork\nkeep\ndev-a\nend\n")

    def test_match_include_endpoint_is_always_resolved_by_openssh(self):
        options = self.ssh / "options"
        cfg = self.ssh / "config"
        self.plant(f'Match host lab\n  Include "{options}"\nHost lab\n  User tester\n')
        self.stub.write_text(f'#!/bin/sh\nexec /usr/bin/ssh -F "{cfg}" "$@"\n')
        env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / "xdg"),
                   SSHGO_SSH_BIN=str(self.stub))
        for host in ("first", "second"):
            options.write_text(f"HostName {host}.example\n")
            result = subprocess.run(["python3", "-I", str(HELPER), "endpoints"],
                                    env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"lab\ttester\t{host}.example\t22\n")

    def test_oversized_config_is_a_parse_failure(self):
        payload = "Host later\n" + ("# pad\n" * (8 * 1024 * 1024 // 6))
        self.assertGreater(len(payload.encode()), 8 * 1024 * 1024)
        (self.ssh / "config").write_text(payload)
        result = self.run_list()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("8 MiB", result.stderr)

    def test_help_names_forget_and_session_actions(self):
        env = dict(os.environ, HOME=str(self.home), SSHGO_LIBDIR=str(self.lib), NO_COLOR="1")
        result = subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), "--help"],
            env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for word in ("forget", "list", "new", "resume", "detach"):
            self.assertIn(word, result.stdout)


if __name__ == "__main__":
    unittest.main()
