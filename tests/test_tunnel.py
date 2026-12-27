"""The tunnel ready line follows a loopback accept and names the remote host."""

import os
from pathlib import Path
import selectors
import shutil
import signal
import socket
import subprocess
import tempfile
import textwrap
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ZSH = SRC / "sshgo.zsh"


class Tunnel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.lib = self.home / "lib"
        self.lib.mkdir()
        shutil.copyfile(SRC / "sshgo-hosts.py", self.lib / "sshgo-hosts.py")
        self.log = self.home / "tunnel-log"
        self.listen_log = self.home / "listen-log"
        auth = self.lib / "sshgo-auth"
        auth.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import os, socket, sys, time
            args = sys.argv[1:]
            with open(os.environ["TUNNEL_LOG"], "a") as handle:
                handle.write("\\0".join(args) + "\\n")
            mode = os.environ.get("TUNNEL_MODE", "listen")
            if mode == "exit":
                raise SystemExit(1)
            if mode == "nolisten":
                time.sleep(30)
                raise SystemExit(0)
            forward = args[args.index("-L") + 1]
            local_port = int(forward.split(":", 2)[1])
            server = socket.socket()
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("127.0.0.1", local_port))
            server.listen(8)
            with open(os.environ["LISTEN_LOG"], "a") as handle:
                handle.write("bound\\n")
            server.settimeout(0.2)
            deadline = time.time() + 20
            while time.time() < deadline:
                try:
                    conn, _addr = server.accept()
                except socket.timeout:
                    continue
                with open(os.environ["LISTEN_LOG"], "a") as handle:
                    handle.write("accept\\n")
                conn.close()
            """))
        auth.chmod(0o755)
        self.env = dict(os.environ)
        self.env.update(
            HOME=str(self.home),
            SSHGO_LIBDIR=str(self.lib),
            TUNNEL_LOG=str(self.log),
            LISTEN_LOG=str(self.listen_log),
            TUNNEL_MODE="listen",
            SSHGO_TUNNEL_PROBE_SECONDS="2",
            NO_COLOR="1",
        )

    def free_port(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def launch(self, *args):
        self.log.write_text("")
        self.listen_log.write_text("")
        proc = subprocess.Popen(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH), "tunnel", *args],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        return proc

    def stop(self, proc):
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            stdout, stderr = proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate(timeout=3)
        return stdout, stderr

    def read_stderr_until(self, proc, needle, timeout):
        selector = selectors.DefaultSelector()
        selector.register(proc.stderr, selectors.EVENT_READ)
        data = b""
        deadline = time.monotonic() + timeout
        try:
            while needle.encode() not in data and time.monotonic() < deadline:
                if proc.poll() is not None and not selector.select(timeout=0):
                    break
                events = selector.select(timeout=min(0.1, max(0, deadline - time.monotonic())))
                if not events:
                    continue
                chunk = os.read(proc.stderr.fileno(), 4096)
                if not chunk:
                    break
                data += chunk
        finally:
            selector.close()
        return data

    def test_ready_line_follows_loopback_accept(self):
        port = self.free_port()
        proc = self.launch("sample", "5432", str(port), "db.internal")
        try:
            seen = self.read_stderr_until(proc, "is open", 5)
            self.assertIn(b"accept", self.listen_log.read_bytes())
            text = seen.decode()
            self.assertIn(f"127.0.0.1:{port} -> db.internal:5432 is open", text)
            self.assertNotIn("http://", text)
            argv = self.log.read_text()
            self.assertIn(f"-L\x00127.0.0.1:{port}:db.internal:5432", argv)
            self.assertIn("-N", argv)
            self.assertIn("ExitOnForwardFailure=yes", argv)
            self.assertIn("ControlPath=none", argv)
            self.assertNotIn("-f", argv.split("\0"))
        finally:
            stdout, stderr = self.stop(proc)
        blob = stdout.decode() + stderr.decode()
        self.assertNotIn("http://", blob)

    def test_default_remote_host_is_loopback(self):
        port = self.free_port()
        proc = self.launch("sample", "5432", str(port))
        try:
            seen = self.read_stderr_until(proc, "is open", 5)
            self.assertIn(f"127.0.0.1:{port} -> 127.0.0.1:5432 is open".encode(), seen)
            self.assertIn(b"accept", self.listen_log.read_bytes())
        finally:
            self.stop(proc)

    def test_ready_line_is_absent_before_accept(self):
        self.env["TUNNEL_MODE"] = "nolisten"
        self.env["SSHGO_TUNNEL_PROBE_SECONDS"] = "0.4"
        port = self.free_port()
        proc = self.launch("sample", "5432", str(port), "db.internal")
        try:
            seen = self.read_stderr_until(proc, "not accepting", 4)
            text = seen.decode()
            self.assertIn(
                f"sshgo: tunnel process is running, but 127.0.0.1:{port} is not accepting connections yet.",
                text,
            )
            self.assertNotIn("is open", text)
            self.assertNotIn("http://", text)
        finally:
            stdout, stderr = self.stop(proc)
        self.assertNotIn("is open", (stdout + stderr).decode())

    def test_child_exit_prints_no_ready_line(self):
        self.env["TUNNEL_MODE"] = "exit"
        port = self.free_port()
        result = subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH),
             "tunnel", "sample", "5432", str(port), "db.internal"],
            env=self.env, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertNotIn("is open", result.stdout + result.stderr)
        self.assertNotIn("http://", result.stdout + result.stderr)

    def test_invalid_remote_host_does_not_start_ssh(self):
        for host in ("::1", "bad%name", "-jump", "name with space"):
            self.log.write_text("")
            result = subprocess.run(
                ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH),
                 "tunnel", "sample", "5432", "5432", host],
                env=self.env, capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(
                "The remote host must be a hostname, an IPv4 address, or a bracketed IPv6 address.",
                result.stderr,
            )
            self.assertEqual(self.log.read_text(), "")
            self.assertNotIn("is open", result.stdout + result.stderr)

    def test_bracketed_ipv6_reaches_the_forward(self):
        self.env["TUNNEL_MODE"] = "exit"
        result = subprocess.run(
            ["zsh", "-f", "-c", 'source "$0"; sshgo "$@"', str(ZSH),
             "tunnel", "sample", "5432", "54321", "[::1]"],
            env=self.env, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("-L\x00127.0.0.1:54321:[::1]:5432", self.log.read_text())
        self.assertNotIn("is open", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
