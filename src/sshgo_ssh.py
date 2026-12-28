"""Shared OpenSSH configuration and jump target handling for SSHGo."""

import os
import re
import signal
import subprocess
import sys


def config_output(ssh_bin, arguments, timeout=None):
    """Ask OpenSSH for effective settings, preserving repeated IdentityFile lines."""
    proc = subprocess.Popen(
        [ssh_bin, "-G", "-o", "LogLevel=ERROR", *arguments],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=timeout is not None,
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.communicate()
        return None
    return out if proc.returncode == 0 else None


def effective_config(ssh_bin, arguments, timeout=None):
    try:
        out = config_output(ssh_bin, arguments, timeout)
    except OSError:
        return {}
    return dict(line.split(" ", 1) for line in os.fsdecode(out or b"").splitlines() if " " in line)


def split_jumps(value):
    if not value or value.lower() == "none":
        return []
    hops = [item.strip() for item in value.split(",")]
    if any(not hop or hop.startswith("-") for hop in hops):
        raise ValueError("invalid ProxyJump hop")
    return hops


def jump_arguments(hop):
    """Convert a jump spec to positional SSH arguments, including IPv6."""
    # A raw jump:port is interpreted as a hostname by ssh. Some OpenSSH
    # builds also reject bracketed IPv6 in a positional ssh:// URI.
    value = hop.removeprefix("ssh://").removesuffix("/")
    user, sep, address = value.rpartition("@")
    match = re.fullmatch(r"(?:\[([^\]]+)\]|([^:]+))(?::([0-9]+))?", address)
    if not match:
        raise ValueError(f"Invalid jump host: {hop}")
    hostname = match[1] or match[2]
    args = ["-p", match[3]] if match[3] else []
    return [*args, "--", user + sep + hostname]


if __name__ == "__main__":
    try:
        output = config_output(os.environ.get("SSHGO_SSH_BIN") or "/usr/bin/ssh", ["--", sys.argv[1]])
    except OSError:
        sys.exit(1)
    if not output:
        sys.exit(1)
    sys.stdout.buffer.write(output)
