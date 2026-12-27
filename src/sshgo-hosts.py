"""Read OpenSSH user config aliases and cached ssh -G endpoints.

The parser does not execute Match exec, command substitution, or backticks.
"""

import concurrent.futures
import getpass
import glob
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import tempfile


MAX_FILE = 8 * 1024 * 1024
MAX_DEPTH = 16
ENDPOINT_TIMEOUT = 2.0
ENDPOINT_WORKERS = 8
HOST_TOKENS = frozenset("hnprCkj")
SKIP = object()


class ConfigError(Exception):
    pass


class MissingConfig(ConfigError):
    pass


class HopUsesProxyCommand(Exception):
    pass


def _version():
    """Include tokens exist only in OpenSSH 9.9 and later. Do not use SSHGO_SSH_BIN."""
    try:
        result = subprocess.run(
            ["/usr/bin/ssh", "-V"], capture_output=True, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return (0, 0)
    match = re.search(r"OpenSSH_(\d+)\.(\d+)", (result.stderr or "") + (result.stdout or ""))
    if not match:
        return (0, 0)
    return (int(match.group(1)), int(match.group(2)))


def _expand_tokens(text):
    home = str(Path.home())
    host = socket.gethostname()
    short = host.split(".")[0]
    user = getpass.getuser()
    uid = str(os.getuid())
    out = []
    index = 0
    while index < len(text):
        if text[index] == "%":
            if index + 1 >= len(text):
                return SKIP
            token = text[index + 1]
            index += 2
            if token == "%":
                out.append("%")
            elif token == "d":
                out.append(home)
            elif token == "i":
                out.append(uid)
            elif token == "u":
                out.append(user)
            elif token == "L":
                out.append(short)
            elif token == "l":
                out.append(host)
            else:
                return SKIP
            continue
        if text.startswith("${", index):
            end = text.find("}", index + 2)
            if end < 0:
                return SKIP
            name = text[index + 2:end]
            if not name or name not in os.environ:
                return SKIP
            out.append(os.environ[name])
            index = end + 1
            continue
        out.append(text[index])
        index += 1
    return "".join(out)


def _anchor_path(text, anchor):
    if text.startswith("~/"):
        text = str(Path.home()) + text[1:]
    elif text == "~":
        text = str(Path.home())
    elif text.startswith("~"):
        text = os.path.expanduser(text)
    if not os.path.isabs(text):
        text = os.path.join(anchor, text)
    return text


def _logical_text(data):
    text = data.decode("utf-8", "surrogateescape").replace("\r\n", "\n").replace("\r", "\n")
    parts = []
    index = 0
    while index < len(text):
        if text[index] == "\\" and index + 1 < len(text) and text[index + 1] == "\n":
            index += 2
            continue
        parts.append(text[index])
        index += 1
    return "".join(parts)


def _tokens(line):
    found = []
    index = 0
    size = len(line)
    while index < size:
        while index < size and line[index] in " \t":
            index += 1
        if index >= size or line[index] == "#":
            break
        if line[index] == '"':
            index += 1
            buf = []
            closed = False
            while index < size:
                if line[index] == '"':
                    closed = True
                    index += 1
                    break
                if line[index] == "\\" and index + 1 < size:
                    buf.append(line[index + 1])
                    index += 2
                    continue
                buf.append(line[index])
                index += 1
            if not closed:
                raise ConfigError("unclosed quote")
            found.append("".join(buf))
            continue
        buf = []
        while index < size and line[index] not in " \t#\"":
            if line[index] == "\\" and index + 1 < size:
                buf.append(line[index + 1])
                index += 2
                continue
            buf.append(line[index])
            index += 1
        if buf:
            found.append("".join(buf))
    return found


def _keyword(tokens):
    raw = tokens[0]
    rest = list(tokens[1:])
    if "=" in raw:
        key, _, first = raw.partition("=")
        if first:
            rest.insert(0, first)
        return key.lower(), rest
    if rest and rest[0] == "=":
        rest = rest[1:]
    return raw.lower(), rest


def _match_pattern(pattern, name):
    parts = []
    for char in pattern:
        if char == "*":
            parts.append(".*")
        elif char == "?":
            parts.append(".")
        else:
            parts.append(re.escape(char))
    return re.fullmatch("".join(parts), name) is not None


def _host_active(patterns, name):
    active = 0
    for pattern in patterns:
        negated = pattern.startswith("!")
        body = pattern[1:] if negated else pattern
        if _match_pattern(body, name):
            if negated:
                return 0
            active = 1
    return active


def _passes(gates, name):
    return all(_host_active(patterns, name) for patterns in gates)


def _read_file(path):
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_FILE + 1)
    except OSError as exc:
        raise ConfigError(f"unreadable file: {path}") from exc
    if len(data) > MAX_FILE:
        raise ConfigError(f"file exceeds 8 MiB: {path}")
    return data


def _stat_stamp(path, data):
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise ConfigError(f"unreadable file: {path}") from exc
    digest = hashlib.sha256(data).hexdigest()
    return (os.path.realpath(path), info.st_size, info.st_mtime_ns, digest)


def _include_patterns(argument, anchor, version):
    if version >= (9, 9):
        expanded = _expand_tokens(argument)
        if expanded is SKIP:
            return SKIP
    else:
        expanded = argument
    return _anchor_path(expanded, anchor)


def _parse_file(path, depth, stack, gates, anchor, version, aliases, seen, opened):
    if depth > MAX_DEPTH:
        raise ConfigError("include depth exceeds 16")
    real = os.path.realpath(path)
    if real in stack:
        raise ConfigError(f"include loop: {path}")
    data = _read_file(path)
    opened.setdefault(real, _stat_stamp(path, data))
    current = None
    closed = False
    for line in _logical_text(data).split("\n"):
        tokens = _tokens(line)
        if not tokens:
            continue
        key, args = _keyword(tokens)
        if key == "host":
            closed = False
            current = args
            for name in args:
                if any(char in name for char in "*?!"):
                    continue
                if name not in seen and _passes(gates, name):
                    seen.add(name)
                    aliases.append(name)
            continue
        if key == "match":
            if args == ["all"]:
                closed = False
                current = None
            else:
                closed = True
                current = None
            continue
        if key != "include" or closed:
            continue
        nested = list(gates)
        if current is not None:
            nested.append(current)
        for argument in args:
            pattern = _include_patterns(argument, anchor, version)
            if pattern is SKIP:
                continue
            matches = sorted(glob.glob(pattern))
            if not matches and not glob.has_magic(pattern) and os.path.lexists(pattern):
                matches = [pattern]
            for match in matches:
                try:
                    info = os.lstat(match)
                except OSError as exc:
                    raise ConfigError(f"unreadable file: {match}") from exc
                if not os.path.isfile(match) or os.path.isdir(match):
                    continue
                _parse_file(match, depth + 1, stack + (real,), nested, anchor, version,
                            aliases, seen, opened)


def list_aliases(config_path):
    """Return (aliases, stamp). Stamp entries are (realpath, size, mtime_ns, sha256)."""
    path = os.path.expanduser(config_path)
    if not os.path.exists(path):
        raise MissingConfig(path)
    if not os.path.isfile(path):
        raise ConfigError(f"unreadable file: {path}")
    aliases = []
    opened = {}
    _parse_file(path, 0, (), [], os.path.dirname(os.path.abspath(path)), _version(),
                aliases, set(), opened)
    stamp = tuple(sorted(opened.values(), key=lambda item: item[0]))
    return aliases, stamp


def config_home():
    raw = os.environ.get("XDG_CONFIG_HOME", "")
    base = raw if raw.startswith("/") else os.path.join(str(Path.home()), ".config")
    return os.path.join(base, "sshgo")


def _symlink_blocked(path):
    candidate = Path(path)
    if candidate.is_symlink():
        return True
    parent = candidate.parent
    return parent.is_symlink()


def _load_cache(path):
    if _symlink_blocked(path) or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        stamp = tuple(tuple(item) for item in payload["stamp"])
        return {
            "stamp": stamp,
            "aliases": list(payload["aliases"]),
            "endpoints": dict(payload["endpoints"]),
        }
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save_cache(path, stamp, aliases, endpoints):
    if _symlink_blocked(path):
        return
    parent = os.path.dirname(path)
    if _symlink_blocked(parent):
        return
    old = os.umask(0o077)
    try:
        os.makedirs(parent, exist_ok=True)
    finally:
        os.umask(old)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        return
    payload = json.dumps({
        "v": 1,
        "stamp": [list(item) for item in stamp],
        "aliases": list(aliases),
        "endpoints": endpoints,
    }, sort_keys=True).encode("utf-8")
    fd, temporary = tempfile.mkstemp(prefix=".endpoints-", dir=parent)
    try:
        os.write(fd, payload)
        os.fchmod(fd, 0o600)
        os.close(fd)
        fd = None
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except OSError:
        if fd is not None:
            os.close(fd)
        try:
            os.unlink(temporary)
        except OSError:
            pass


def _ssh_g(ssh_bin, target, timeout):
    try:
        proc = subprocess.Popen(
            [ssh_bin, "-G", "-o", "LogLevel=ERROR", "--", target],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except OSError:
        return None
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.wait()
        return None
    if proc.returncode != 0:
        return None
    parsed = {}
    for line in out.decode("utf-8", "surrogateescape").splitlines():
        if " " in line:
            key, value = line.split(" ", 1)
            parsed[key] = value
    if not {"user", "hostname", "port"} <= parsed.keys():
        return None
    return parsed


def _query_all(aliases, ssh_bin):
    found = {}
    if not aliases:
        return found

    def one(alias):
        parsed = _ssh_g(ssh_bin, alias, ENDPOINT_TIMEOUT)
        if not parsed:
            return alias, None
        return alias, (parsed["user"], parsed["hostname"], parsed["port"])

    workers = min(ENDPOINT_WORKERS, len(aliases))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one, alias) for alias in aliases]
        for future in concurrent.futures.as_completed(futures):
            try:
                alias, value = future.result()
            except Exception:
                continue
            if value is not None:
                found[alias] = value
    return found


def endpoints(aliases, stamp, cache_path, ssh_bin):
    """Return (user, hostname, port) or None for each alias. Failures are not cached."""
    cached = _load_cache(cache_path)
    stored = {}
    if cached and cached["stamp"] == tuple(stamp) and cached["aliases"] == list(aliases):
        stored = cached["endpoints"]
    missing = [alias for alias in aliases if alias not in stored]
    if missing:
        for alias, value in _query_all(missing, ssh_bin).items():
            stored[alias] = list(value)
        _save_cache(cache_path, stamp, aliases, {key: stored[key] for key in aliases if key in stored})
    rows = []
    for alias in aliases:
        value = stored.get(alias)
        rows.append(tuple(value) if value else None)
    return rows


def valid_forward_host(host):
    if not host or any(char in host for char in " /?*?,%") or host.startswith("-"):
        return False
    if host.startswith("[") and host.endswith("]"):
        inner = host[1:-1]
        if not inner or "%" in inner:
            return False
        try:
            ipaddress.IPv6Address(inner)
        except ValueError:
            return False
        return True
    parts = host.split(".")
    if len(parts) == 4 and all(part.isdecimal() for part in parts):
        try:
            return all(0 <= int(part) <= 255 for part in parts)
        except ValueError:
            return False
    if len(host) > 253 or ":" in host:
        return False
    labels = host.split(".")
    for label in labels:
        if not label or len(label) > 63 or label.startswith("-") or label.endswith("-"):
            return False
        if not re.fullmatch(r"[A-Za-z0-9_-]+", label):
            return False
    return True


# Outer ssh -o options do not reach ProxyJump children.
HOP_OPTIONS = (
    "BatchMode=yes",
    "StrictHostKeyChecking=yes",
    "UpdateHostKeys=no",
    "CheckHostIP=no",
    "NumberOfPasswordPrompts=0",
    "PasswordAuthentication=no",
    "KbdInteractiveAuthentication=no",
    "ConnectTimeout=5",
    "ConnectionAttempts=1",
    "ControlPath=none",
    "ForwardAgent=no",
    "ForwardX11=no",
    "ClearAllForwardings=yes",
    "PermitLocalCommand=no",
    "ExitOnForwardFailure=yes",
)


def _split_jumps(value):
    if value is None or value == "" or value == "none":
        return []
    hops = [item.strip() for item in value.split(",")]
    if any(not hop or hop.startswith("-") for hop in hops):
        raise ValueError("invalid ProxyJump hop")
    return hops


def _flatten(ssh_bin, hops, depth, seen):
    if depth > MAX_DEPTH:
        raise ValueError("proxyjump depth exceeds 16")
    route = []
    for hop in hops:
        if hop in seen:
            raise ValueError("proxyjump depth exceeds 16")
        parsed = _ssh_g(ssh_bin, hop, 10)
        if not parsed:
            raise ValueError(f"could not resolve jump host {hop}")
        if parsed.get("proxycommand") not in (None, "", "none"):
            raise HopUsesProxyCommand()
        nested = _split_jumps(parsed.get("proxyjump"))
        if nested:
            route.extend(_flatten(ssh_bin, nested, depth + 1, seen | {hop}))
        route.append({
            "hop": hop,
            "hostname": parsed["hostname"],
            "port": parsed["port"],
        })
    return route


def _hop_argv(ssh_bin, hop, dest_host, dest_port, inner):
    if not dest_port.isdecimal() or not dest_host or any(char in dest_host for char in "\n\r\0"):
        raise ValueError("invalid jump endpoint")
    argv = [ssh_bin]
    for option in HOP_OPTIONS:
        argv.extend(["-o", option])
    argv.extend(["-o", "ProxyJump=none"])
    if inner:
        argv.extend(["-o", "ProxyCommand=" + inner])
    argv.extend(["-W", f"[{dest_host}]:{dest_port}", "--", hop])
    return argv


def _chain(route, target_host, target_port, ssh_bin):
    command = None
    for index, hop in enumerate(route):
        if index + 1 < len(route):
            dest_host = route[index + 1]["hostname"]
            dest_port = route[index + 1]["port"]
        else:
            dest_host = target_host
            dest_port = target_port
        argv = _hop_argv(ssh_bin, hop["hop"], dest_host, dest_port, command)
        command = shlex.join(argv).replace("%", "%%")
    return command


def _outer_argv(ssh_bin, target, chain):
    return [
        ssh_bin, "-n", "-T",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ConnectionAttempts=1",
        "-o", "StrictHostKeyChecking=yes", "-o", "CheckHostIP=no", "-o", "UpdateHostKeys=no",
        "-o", "NoHostAuthenticationForLocalhost=no",
        "-o", "ControlPath=none", "-o", "ProxyCommand=" + chain, "-o", "ClearAllForwardings=yes",
        "-o", "ForkAfterAuthentication=no", "-o", "PermitLocalCommand=no", "-o", "AddKeysToAgent=no",
        "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "Tunnel=no",
        "-o", "RemoteCommand=none", "-o", "SessionType=default", "-o", "LogLevel=ERROR",
        "-o", "ProxyJump=none",
        "-o", "NumberOfPasswordPrompts=0",
        "-o", "PasswordAuthentication=no",
        "-o", "KbdInteractiveAuthentication=no",
        target, "true",
    ]


def probe_jump(target, hostname, port, jumps, ssh_bin):
    route = _flatten(ssh_bin, _split_jumps(jumps), 1, set())
    if not route:
        raise ValueError("invalid ProxyJump hop")
    chain = _chain(route, hostname, port, ssh_bin)
    argv = _outer_argv(ssh_bin, target, chain)
    try:
        timeout = float(os.environ.get("SSHGO_DOCTOR_TIMEOUT", "20"))
    except ValueError:
        timeout = 20.0
    if timeout <= 0:
        timeout = 20.0
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    proc = subprocess.Popen(
        argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        start_new_session=True, env=env,
    )
    try:
        _, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.wait()
        return 124
    if err:
        sys.stderr.buffer.write(err)
    return proc.returncode if proc.returncode is not None else 1


def _emit_aliases(aliases):
    if aliases:
        sys.stdout.write("".join(alias + "\n" for alias in aliases))


def main(argv):
    if len(argv) < 2:
        print("usage: sshgo-hosts.py aliases|endpoints|probe-jump|forward-host", file=sys.stderr)
        return 2
    command = argv[1]
    config = os.path.join(str(Path.home()), ".ssh", "config")
    if command == "aliases":
        try:
            aliases, _stamp = list_aliases(config)
        except MissingConfig:
            return 3
        except ConfigError as exc:
            print(exc, file=sys.stderr)
            return 2
        _emit_aliases(aliases)
        return 0
    if command == "endpoints":
        try:
            aliases, stamp = list_aliases(config)
        except MissingConfig:
            return 3
        except ConfigError as exc:
            print(exc, file=sys.stderr)
            return 2
        ssh_bin = os.environ.get("SSHGO_SSH_BIN") or "/usr/bin/ssh"
        rows = endpoints(aliases, stamp, os.path.join(config_home(), "cache", "endpoints-v1.json"), ssh_bin)
        for alias, row in zip(aliases, rows):
            if row is None:
                sys.stdout.write(f"{alias}\t\t\t\n")
            else:
                user, hostname, port = row
                sys.stdout.write(f"{alias}\t{user}\t{hostname}\t{port}\n")
        return 0
    if command == "forward-host":
        if len(argv) != 3:
            return 2
        return 0 if valid_forward_host(argv[2]) else 2
    if command == "probe-jump":
        if len(argv) != 10 or argv[2:9:2] != ["--target", "--hostname", "--port", "--jump"]:
            print("invalid arguments", file=sys.stderr)
            return 2
        target, hostname, port, jumps = argv[3], argv[5], argv[7], argv[9]
        ssh_bin = os.environ.get("SSHGO_SSH_BIN") or "/usr/bin/ssh"
        try:
            return probe_jump(target, hostname, port, jumps, ssh_bin)
        except HopUsesProxyCommand:
            return 3
        except (OSError, ValueError) as exc:
            print(exc, file=sys.stderr)
            return 1
    print("invalid arguments", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except BrokenPipeError:
        sys.exit(0)
