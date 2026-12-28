"""Keyring deletion and askpass must not confuse failure, absence, or keyboard-interactive."""

import fcntl
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import subprocess
import tempfile
import termios
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ZSH = SRC / "sshgo.zsh"


def load_auth():
    # The shipped helper has no .py suffix, so the path-based finder returns no spec.
    loader = importlib.machinery.SourceFileLoader("sshgo_auth", str(SRC / "sshgo-auth"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _load_snippet():
    return (
        "import importlib.machinery, importlib.util\n"
        f"loader = importlib.machinery.SourceFileLoader('sshgo_auth', {str(SRC / 'sshgo-auth')!r})\n"
        "spec = importlib.util.spec_from_loader(loader.name, loader)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "loader.exec_module(mod)\n"
    )


class SecretTool(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.log = self.home / "tool-log"
        self.tool = self.home / "secret-tool"
        self.tool.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "open(os.environ['TOOL_LOG'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
            "mode = os.environ['TOOL_MODE']\n"
            "if mode == 'daemon-down':\n"
            "    sys.stdout.buffer.write(b'SECRET\\n')\n"
            "    raise SystemExit(1)\n"
            "if sys.argv[1] == 'search' and mode == 'absent':\n"
            "    raise SystemExit(0)\n"
            "if sys.argv[1] == 'search':\n"
            "    sys.stdout.write('label = item\\n')\n"
            "    raise SystemExit(0)\n"
            "if sys.argv[1] == 'clear' and mode == 'clear-fails':\n"
            "    sys.stdout.buffer.write(b'SECRET\\n')\n"
            "    raise SystemExit(1)\n"
            "if sys.argv[1] == 'clear':\n"
            "    raise SystemExit(0)\n"
            "sys.stdout.buffer.write(b'SECRET\\n')\n"
            "raise SystemExit(1)\n"
        )
        self.tool.chmod(0o755)

    def delete(self, mode):
        env = dict(os.environ, TOOL_LOG=str(self.log), TOOL_MODE=mode)
        code = (
            _load_snippet()
            + f"print(mod.SecretService({str(self.tool)!r}).delete("
            "b'sshgo:ssh:sample.invalid:22', b'testuser'))\n"
        )
        self.log.write_text("")
        result = subprocess.run(
            ["python3", "-c", code], env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        blob = result.stdout + result.stderr
        self.assertNotIn("SECRET", blob)
        self.assertNotIn("No sshgo password stored", blob)
        return result.stdout.strip(), self.log.read_text().splitlines()

    def test_mac_existence_check_requests_only_the_item_reference(self):
        mod = load_auth()
        backend = object.__new__(mod.MacKeychain)
        backend.find = mock.Mock(return_value=0)
        backend.release = mock.Mock()
        self.assertTrue(backend.exists(b"service", b"account"))
        self.assertEqual(backend.find.call_args.args[-3:-1], (None, None))
        self.assertIsNotNone(backend.find.call_args.args[-1])
        backend.release.assert_called_once()

    def test_exists_queries_metadata_only_or_omits_the_hint(self):
        mod = load_auth()
        backend = mod.SecretService(str(self.tool))
        with mock.patch.object(mod.shutil, "which", return_value=None), \
                mock.patch.object(mod.subprocess, "run") as call:
            self.assertFalse(backend.exists(b"test", b"alice"))
            call.assert_not_called()
        with mock.patch.object(mod.shutil, "which", return_value="/test/gdbus"), \
                mock.patch.object(mod.subprocess, "run") as call:
            call.return_value.returncode = 0
            call.return_value.stdout = b"(@ao [], @ao [])"
            self.assertFalse(backend.exists(b"test", b"alice"))
            call.return_value.stdout = b"([objectpath '/test/item'], @ao [])"
            self.assertTrue(backend.exists(b"test", b"alice"))
            argv = call.call_args.args[0]
            self.assertEqual(argv[0], "/test/gdbus")
            self.assertIn("org.freedesktop.Secret.Service.SearchItems", argv)
            self.assertEqual(json.loads(argv[-1]), {"service": "test", "account": "alice"})

    def test_backend_failure_is_not_reported_as_absence(self):
        status, calls = self.delete("daemon-down")
        self.assertEqual(status, "error")
        self.assertTrue(calls)
        self.assertNotIn("clear", calls[0])

    def test_empty_search_is_absence_without_clear(self):
        status, calls = self.delete("absent")
        self.assertEqual(status, "absent")
        self.assertEqual(len(calls), 1)
        self.assertIn("search", calls[0])

    def test_clear_failure_stays_an_error(self):
        status, calls = self.delete("clear-fails")
        self.assertEqual(status, "error")
        self.assertEqual(len(calls), 2)
        self.assertIn("clear", calls[1])


class ForgetCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.lib = self.home / "lib"
        self.lib.mkdir()
        shutil.copyfile(SRC / "sshgo-hosts.py", self.lib / "sshgo-hosts.py")
        shutil.copyfile(SRC / "sshgo_ssh.py", self.lib / "sshgo_ssh.py")
        self.ssh_log = self.home / "ssh-log"
        self.auth_log = self.home / "auth-log"
        stub = self.home / "ssh"
        # OpenSSH expands ~/.ssh from the passwd home, not $HOME, so the stub
        # is the config resolver. The CLI still parses its -G text.
        stub.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"$SSH_LOG\"\n"
            "if [ \"$1\" != -G ]; then\n"
            "  echo 'ssh was not config-only' >&2\n"
            "  exit 99\n"
            "fi\n"
            "printf '%s\\n' 'user testuser' 'hostname sample.invalid' 'port 2222'\n"
        )
        stub.chmod(0o755)
        self.auth = self.lib / "sshgo-auth"
        self.auth.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"$AUTH_LOG\"\n"
            "exit \"$AUTH_RC\"\n"
        )
        self.auth.chmod(0o755)
        ssh_dir = self.home / ".ssh"
        ssh_dir.mkdir()
        (ssh_dir / "config").write_text(
            "Host sample\n  HostName sample.invalid\n  User testuser\n  Port 2222\n"
        )
        self.env = dict(os.environ)
        self.env.update(
            HOME=str(self.home),
            SSHGO_LIBDIR=str(self.lib),
            SSHGO_SSH_BIN=str(stub),
            SSH_LOG=str(self.ssh_log),
            AUTH_LOG=str(self.auth_log),
            AUTH_RC="0",
            NO_COLOR="1",
        )

    def run_cli(self, *args):
        self.ssh_log.write_text("")
        self.auth_log.write_text("")
        return subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), *args],
            env=self.env, capture_output=True, text=True, timeout=15,
        )

    def test_non_tty_without_yes_does_not_delete(self):
        result = self.run_cli("forget", "sample")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Refusing to delete a keyring item without a terminal. Pass --yes.", result.stderr)
        self.assertEqual(self.auth_log.read_text(), "")

    def test_yes_distinguishes_removed_absent_and_backend_failure(self):
        self.env["AUTH_RC"] = "0"
        removed = self.run_cli("forget", "sample", "--yes")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertIn("Removed the sshgo password for sample (testuser@sample.invalid:2222).", removed.stdout)
        self.assertIn("--forget testuser sample.invalid 2222", self.auth_log.read_text())
        self.assertTrue(all(line.startswith("-G ") for line in self.ssh_log.read_text().splitlines()))

        self.env["AUTH_RC"] = "4"
        absent = self.run_cli("forget", "--yes", "sample")
        self.assertEqual(absent.returncode, 0, absent.stderr)
        self.assertIn("No sshgo password stored for sample (testuser@sample.invalid:2222).", absent.stdout)

        self.env["AUTH_RC"] = "1"
        failed = self.run_cli("forget", "sample", "--yes")
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertIn("sshgo: could not delete the keyring item.", failed.stderr)
        self.assertNotIn("No sshgo password stored", failed.stdout + failed.stderr)


class AuthenticationEvents(unittest.TestCase):
    def record(self, message):
        mod = load_auth()
        state = mock.Mock(service=b"endpoint", account=b"alice", pending=b"pending")
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb") as log, mock.patch.object(mod.sys, "stderr") as stderr:
            with os.fdopen(writer, "wb") as sink:
                sink.write(message + b"\r\n")
            mod.auth_events(log.fileno(), mock.Mock(pid=3921), state)
        return state, stderr

    def test_openssh_password_success_with_or_without_binary_name(self):
        for tag in (b"pid=3921", b"bin=ssh, pid=3921"):
            with self.subTest(tag=tag):
                state, stderr = self.record(
                    b'sshconnect2.c:ssh_userauth2():577 (' + tag +
                    b'): Authenticated to 127.0.0.1 (via proxy) using "password".')
                state.backend.store.assert_called_once_with(b"endpoint", b"alice", b"pending")
                self.assertIsNone(state.pending)
                stderr.buffer.write.assert_not_called()

    def test_auth_success_requires_matching_process_source_and_method(self):
        prefix = b"sshconnect2.c:ssh_userauth2():573 (pid=3921): "
        message = b'Authenticated to 127.0.0.1 ([127.0.0.1]:24101) using "password".'
        for line in (message, prefix.replace(b"3921", b"3925") + message,
                     prefix + message.replace(b"password", b"keyboard-interactive"),
                     prefix + message.replace(b"password", b"publickey")):
            with self.subTest(line=line):
                state, _ = self.record(line)
                state.backend.store.assert_not_called()


class ManagedChild(unittest.TestCase):
    def test_terminating_only_the_wrapper_reaps_its_child(self):
        script = _load_snippet() + (
            "import os, sys\n"
            "reader, writer = os.pipe()\n"
            "child = 'import os, time; print(os.getpid(), flush=True); time.sleep(15)'\n"
            "sys.exit(mod.run_child([sys.executable, '-c', child], os.environ, reader, object()))\n"
        )
        with subprocess.Popen(["python3", "-c", script], start_new_session=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as wrapper:
            try:
                self.assertTrue(select.select([wrapper.stdout], [], [], 5)[0])
                pid = int(wrapper.stdout.readline())
                wrapper.terminate()
                _, stderr = wrapper.communicate(timeout=4)
                self.assertEqual(wrapper.returncode, 128 + signal.SIGTERM, stderr)
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
            finally:
                try:
                    os.killpg(wrapper.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


class Askpass(unittest.TestCase):
    def test_rejected_password_is_labeled_and_keyboard_interactive_is_not_stored(self):
        auth = load_auth()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sock = str(Path(tmp.name) / "auth.sock")
        state_path = Path(tmp.name) / "state.json"
        prompt = "user@host's password: "
        server_script = (
            _load_snippet()
            + "import json, os\n"
            "from pathlib import Path\n"
            "class Backend:\n"
            "    def lookup(self, service, account):\n"
            "        return b'saved-secret'\n"
            "class Recording(mod.Credential):\n"
            "    def handle(self):\n"
            "        super().handle()\n"
            "        pending = self.server.pending\n"
            "        Path(os.environ['STATE']).write_text(json.dumps({\n"
            "            'sent_saved': bool(self.server.sent_saved),\n"
            "            'pending': None if pending is None else pending.decode(),\n"
            "            'noted': bool(self.server.noted_interactive),\n"
            "        }))\n"
            "server = mod.socketserver.UnixStreamServer(os.environ['SOCK'], Recording)\n"
            "server.backend = Backend()\n"
            "server.service = b'svc'\n"
            "server.account = b'acct'\n"
            "server.tried_saved = False\n"
            "server.sent_saved = False\n"
            "server.noted_interactive = False\n"
            "server.pending = None\n"
            "server.serve_forever(poll_interval=0.05)\n"
        )
        server_env = dict(os.environ, SOCK=sock, STATE=str(state_path))
        server = subprocess.Popen(
            ["python3", "-c", server_script], env=server_env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

        def stop_server():
            if server.poll() is None:
                server.kill()
            server.wait(timeout=3)
            server.stdout.close()
            server.stderr.close()

        self.addCleanup(stop_server)
        deadline = time.monotonic() + 5
        while not os.path.exists(sock):
            if time.monotonic() > deadline or server.poll() is not None:
                self.fail(server.stderr.read().decode(errors="replace"))
            time.sleep(0.02)
        script = (
            _load_snippet()
            + "import os, sys\n"
            "kind = sys.argv[1]\n"
            "prompt = os.environ['PROMPT']\n"
            "if kind == 'saved':\n"
            "    raise SystemExit(mod.askpass(prompt))\n"
            "if kind == 'again':\n"
            "    raise SystemExit(mod.askpass(prompt))\n"
            "raise SystemExit(mod.askpass('Password: '))\n"
        )
        env = dict(os.environ)
        env[auth.SOCKET_VAR] = sock
        env[auth.PROMPT_VAR] = prompt
        env["PROMPT"] = prompt

        def invoke(kind, feed=b""):
            master, slave = pty.openpty()

            def own_tty():
                os.setsid()
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)

            proc = subprocess.Popen(
                ["python3", "-c", script, kind],
                stdin=slave, stdout=slave, stderr=slave,
                env=env, close_fds=True, preexec_fn=own_tty,
            )
            os.close(slave)
            chunks = []
            sent = not feed
            limit = time.monotonic() + 8
            while time.monotonic() < limit:
                ready, _, _ = select.select([master], [], [], 0.2)
                if ready:
                    try:
                        data = os.read(master, 4096)
                    except OSError:
                        break
                    if not data:
                        break
                    chunks.append(data)
                    # getpass flushes unread input when it turns echo off.
                    if not sent and b"password" in b"".join(chunks).lower():
                        os.write(master, feed)
                        sent = True
                if proc.poll() is not None:
                    while select.select([master], [], [], 0)[0]:
                        try:
                            data = os.read(master, 4096)
                        except OSError:
                            data = b""
                        if not data:
                            break
                        chunks.append(data)
                    break
            else:
                proc.kill()
            code = proc.wait(timeout=3)
            os.close(master)
            return code, b"".join(chunks)

        def recorded():
            return json.loads(state_path.read_text())

        code, output = invoke("saved")
        self.assertEqual(code, 0, output)
        self.assertIn(b"saved-secret", output)
        self.assertTrue(recorded()["sent_saved"])
        self.assertIsNone(recorded()["pending"])

        code, output = invoke("again", b"typed-secret\n")
        text = output.decode(errors="replace")
        self.assertEqual(code, 0, text)
        self.assertIn("saved password was rejected", text)
        self.assertIn(b"typed-secret", output)
        self.assertEqual(recorded()["pending"], "typed-secret")

        code, output = invoke("keyboard", b"interactive-secret\n")
        text = output.decode(errors="replace")
        self.assertEqual(code, 0, text)
        self.assertIn("keyboard-interactive and will not be written to the keyring", text)
        self.assertEqual(recorded()["pending"], "typed-secret")
        self.assertTrue(recorded()["noted"])


if __name__ == "__main__":
    unittest.main()
