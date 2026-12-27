"""Automatic streaming transfers. Both peers run the same Python 3.9+ endpoint."""

import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zlib


BLOCK = 256 * 1024
SAMPLE = 16 * 1024
END = "sshgo.complete"
READY = b"sshgo-ready\n"
UNAVAILABLE = 78  # Reserved for capability failures before the first request byte.
ERRORS = (OSError, ValueError, EOFError, tarfile.TarError, zlib.error)
MANIFEST_LIMIT = 64 * 1024 * 1024
MANIFEST_TOO_BIG = "directory manifest exceeds 64 MiB; not sending a partial tree."
MERGE_STOP = (
    "Directory merge stopped after replacing some entries. "
    "Earlier files in this destination may already be updated."
)


def source_name(name):
    # Keep the final dot. scp copies the contents of "dir/." into the target.
    basename = os.path.basename(name.rstrip("/"))
    if not basename or basename == "..":
        raise ValueError("Specify a file or directory other than / or ..")
    return basename


def source_path(name):
    path = Path(name)
    if path.is_symlink():
        raise ValueError("Symbolic links cannot be transferred in this mode.")
    if (name.endswith("/") or source_name(name) == ".") and not path.is_dir():
        raise ValueError("The source must be a directory.")
    return path


def destination(name, basename):
    if not basename or basename == ".." or os.path.basename(basename) != basename:
        raise ValueError("Invalid source name.")
    path = Path(name)
    if path.is_symlink():
        raise ValueError("The destination cannot be a symbolic link.")
    if path.is_dir():
        path = path / basename
    elif name.endswith("/") or name.endswith("/."):
        raise ValueError("The destination directory does not exist.")
    if not path.parent.is_dir():
        raise ValueError(f"Destination parent does not exist: {path.parent}")
    return path


def _refuse(path, mode):
    if stat.S_ISLNK(mode):
        raise ValueError(f"Refusing to transfer a symbolic link: {path}")
    if stat.S_ISFIFO(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or stat.S_ISSOCK(mode):
        raise ValueError(f"Refusing to transfer a special file: {path}")
    if not stat.S_ISDIR(mode) and not stat.S_ISREG(mode):
        raise ValueError(f"Only regular files and directories are supported: {path}")


def preflight_tree(path):
    """Count regular files without following links. nbytes is st_size, not blocks."""
    files = 0
    nbytes = 0

    def walk(current):
        nonlocal files, nbytes
        meta = current.lstat()
        _refuse(current, meta.st_mode)
        if stat.S_ISDIR(meta.st_mode):
            for child in sorted(current.iterdir()):
                walk(child)
        else:
            files += 1
            nbytes += meta.st_size

    walk(Path(path))
    return files, nbytes


def format_bytes(value):
    number = float(value)
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    index = 0
    while number >= 1024 and index < len(units) - 1:
        number /= 1024
        index += 1
    if index == 0:
        return f"{int(number)} B"
    return f"{number:.1f} {units[index]}"


class Progress:
    """File-content bytes on stderr. Never written to the SSH payload."""

    def __init__(self, total):
        self.total = total
        self.sent = 0
        self.tty = sys.stderr.isatty()
        self.start = time.monotonic()
        self.last = 0
        self.drew = False

    def add(self, count):
        if count <= 0:
            return
        self.sent += count
        if not self.tty:
            return
        now = time.monotonic()
        if self.sent < self.total and now - self.last < 0.1:
            return
        self.last = now
        self.drew = True
        rate = self.sent / max(now - self.start, 0.001)
        sys.stderr.write(
            f"\r  {format_bytes(self.sent)} / {format_bytes(self.total)}  {format_bytes(rate)}/s"
        )
        sys.stderr.flush()

    def finish(self):
        if self.tty:
            if self.drew:
                sys.stderr.write("\n")
                sys.stderr.flush()
            return
        elapsed = max(time.monotonic() - self.start, 0.001)
        rate = self.sent / elapsed
        print(
            f"  sent {format_bytes(self.sent)} in {elapsed:.1f}s ({format_bytes(rate)}/s)",
            file=sys.stderr,
        )


class Pushback:
    """Read a control line, then leave the following gzip bytes on the same stream."""

    def __init__(self, stream):
        self.stream = stream
        self.pending = b""

    def read_line(self, limit):
        data = self.pending
        self.pending = b""
        while b"\n" not in data:
            if len(data) > limit:
                raise ValueError(MANIFEST_TOO_BIG)
            # BufferedReader.read(n) waits until n bytes or EOF. A short control
            # line would stall the peer that is waiting to write the next one.
            reader = getattr(self.stream, "read1", self.stream.read)
            chunk = reader(min(65536, max(1, limit - len(data) + 1)))
            if not chunk:
                break
            data += chunk
        newline = data.find(b"\n")
        if newline < 0:
            if len(data) > limit:
                raise ValueError(MANIFEST_TOO_BIG)
            return data
        if newline > limit:
            raise ValueError(MANIFEST_TOO_BIG)
        self.pending = data[newline + 1:]
        return data[:newline + 1]

    def read(self, size=-1):
        if size is None or size < 0:
            data = self.pending
            self.pending = b""
            rest = self.stream.read()
            return data + (rest or b"")
        if self.pending:
            take = self.pending[:size]
            self.pending = self.pending[size:]
            if len(take) == size:
                return take
            rest = self.stream.read(size - len(take))
            return take + (rest or b"")
        return self.stream.read(size)


def write_bytes(stream, data):
    stream.write(data)
    stream.flush()


class HashReader:
    """Hash exactly the file bytes passed to the tar writer."""

    def __init__(self, stream, on_bytes=None):
        self.stream = stream
        self.sha = hashlib.sha256()
        self.on_bytes = on_bytes

    def read(self, size):
        data = self.stream.read(size)
        self.sha.update(data)
        if data and self.on_bytes is not None:
            self.on_bytes(len(data))
        return data


class Manifest:
    """Use the ordinary file digest for a single file, or hash the ordered tree."""

    def __init__(self):
        self.tree = hashlib.sha256()
        self.single = None

    def record(self, name, checksum):
        if name == "payload":
            self.single = checksum
        row = json.dumps([name, checksum], ensure_ascii=True)
        self.tree.update(row.encode("ascii") + b"\n")

    def hexdigest(self):
        return self.single or self.tree.hexdigest()


def hash_file(path):
    digest = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        while True:
            data = os.read(fd, BLOCK)
            if not data:
                break
            digest.update(data)
    finally:
        os.close(fd)
    return digest.hexdigest()


def _covered(name, only):
    if only is None or name in only:
        return True
    prefix = name + "/"
    return any(item.startswith(prefix) for item in only)


def add(archive, path, name, tree, only=None, on_bytes=None):
    if only is not None and not _covered(name, only):
        return
    meta = path.lstat()
    _refuse(path, meta.st_mode)
    entry = tarfile.TarInfo(name)
    entry.mode = meta.st_mode & 0o777
    if stat.S_ISDIR(meta.st_mode):
        if only is None or name in only:
            entry.type = tarfile.DIRTYPE
            archive.addfile(entry)
            tree.record(name, None)
        for child in sorted(path.iterdir()):
            add(archive, child, name + "/" + child.name, tree, only, on_bytes)
    else:
        if only is not None and name not in only:
            return
        entry.size = meta.st_size
        with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as handle:
            reader = HashReader(handle, on_bytes)
            archive.addfile(entry, reader)
            end = os.fstat(handle.fileno())
            if not os.path.samestat(meta, end) or (meta.st_size, meta.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
                raise ValueError(f"Source changed during transfer: {path}")
            tree.record(name, reader.sha.hexdigest())


def manifest_of(path):
    entries = []
    tree = Manifest()

    def walk(current, name):
        meta = current.lstat()
        _refuse(current, meta.st_mode)
        if stat.S_ISDIR(meta.st_mode):
            entries.append([name, None, 0])
            tree.record(name, None)
            for child in sorted(current.iterdir()):
                walk(child, name + "/" + child.name)
        else:
            digest = hash_file(current)
            entries.append([name, digest, meta.st_size])
            tree.record(name, digest)

    walk(Path(path), "payload")
    return {"digest": tree.hexdigest(), "entries": entries}


def dump_manifest(manifest):
    line = json.dumps(manifest, ensure_ascii=True).encode("ascii") + b"\n"
    if len(line) > MANIFEST_LIMIT:
        raise ValueError(MANIFEST_TOO_BIG)
    return line


def load_manifest(line):
    if not line or len(line) > MANIFEST_LIMIT or not line.endswith(b"\n"):
        raise ValueError(MANIFEST_TOO_BIG if line and len(line) > MANIFEST_LIMIT else "Invalid transfer manifest.")
    try:
        payload = json.loads(line.decode("ascii"))
        entries = []
        for name, digest, size in payload["entries"]:
            if not isinstance(name, str):
                raise ValueError("Invalid transfer path.")
            if digest is not None and (not isinstance(digest, str) or len(digest) != 64):
                raise ValueError("Invalid transfer manifest.")
            entries.append([name, digest, int(size)])
        digest = payload["digest"]
        if not isinstance(digest, str) or len(digest) != 64:
            raise ValueError("Invalid transfer manifest.")
    except (KeyError, TypeError, ValueError) as exc:
        if str(exc).startswith("Invalid") or str(exc) == MANIFEST_TOO_BIG:
            raise
        raise ValueError("Invalid transfer manifest.") from exc
    return {"digest": digest, "entries": entries}


def entry_path(root, name):
    if not isinstance(name, str) or "\0" in name or name.startswith("/"):
        raise ValueError("Invalid transfer path.")
    parts = name.split("/")
    if not parts or parts[0] != "payload" or any(part in ("", ".", "..") for part in parts):
        raise ValueError("Invalid transfer path.")
    return root.joinpath(*parts[1:]) if len(parts) > 1 else root


def compare_manifest(manifest, root):
    """Veto the whole tree before naming paths to resend."""
    send = []
    for name, digest, _size in manifest["entries"]:
        path = entry_path(root, name)
        if path.is_symlink():
            raise ValueError(f"Refusing to replace a symbolic link: {path}")
        exists = path.exists()
        if digest is None:
            if exists and not path.is_dir():
                raise ValueError(f"Destination type conflict: {path}")
        elif exists and not path.is_file():
            raise ValueError(f"Destination type conflict: {path}")
        if exists and not os.access(path, os.W_OK):
            raise PermissionError(f"Destination is not writable: {path}")
    for name, digest, size in manifest["entries"]:
        path = entry_path(root, name)
        if digest is None:
            if not path.is_dir():
                send.append(name)
            continue
        if not path.is_file() or path.is_symlink():
            send.append(name)
            continue
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != size or hash_file(path) != digest:
            send.append(name)
    return {"send": send}


def manifest_totals(manifest):
    files = 0
    nbytes = 0
    for _name, digest, size in manifest["entries"]:
        if digest is not None:
            files += 1
            nbytes += size
    return files, nbytes


def sent_totals(manifest, names):
    chosen = set(names)
    files = 0
    nbytes = 0
    for name, digest, size in manifest["entries"]:
        if digest is not None and name in chosen:
            files += 1
            nbytes += size
    return files, nbytes


def unchanged_count(manifest, names):
    chosen = set(names)
    return sum(1 for name, digest, _size in manifest["entries"] if digest is not None and name not in chosen)


class ArchiveWriter:
    """One gzip member per tar block. Mixed trees need no scan or file type rules."""

    def __init__(self, stream, force):
        self.stream = stream
        self.force = force

    def write(self, data):
        # Save CPU on incompressible blocks. Stored gzip blocks still have a CRC.
        level = 3
        if not self.force and len(data) > SAMPLE:
            start = (len(data) - SAMPLE) // 2
            sample = data[start:start + SAMPLE]
            if len(zlib.compress(sample, 1)) > len(sample) * 0.90:
                level = 0
        self.stream.write(gzip.compress(data, compresslevel=level, mtime=0))
        return len(data)


def send(stream, source, archive=False, only=None, checksum=None, on_bytes=None):
    tree = Manifest()
    wire = ArchiveWriter(stream, archive)
    with tarfile.open(fileobj=wire, mode="w|", bufsize=BLOCK) as tar:
        tar.copybufsize = BLOCK
        add(tar, source, "payload", tree, only, on_bytes)
        if checksum is None:
            checksum = tree.hexdigest()
        trailer = tarfile.TarInfo(END)
        trailer.size = len(checksum)
        tar.addfile(trailer, io.BytesIO(checksum.encode("ascii")))
    return checksum


def unpack(stream, stage, verify_digest=True):
    """Build a private tree without tar extraction, links or privileged metadata."""
    tree = Manifest()
    checksum = None
    modes = []
    recorded = {}
    with gzip.GzipFile(fileobj=stream, mode="rb") as wire:
        with tarfile.open(fileobj=wire, mode="r|", bufsize=BLOCK) as tar:
            for item in tar:
                if checksum is not None:
                    raise ValueError("Unexpected data after the transfer manifest.")
                if item.name == END:
                    if not item.isfile() or item.size != 64:
                        raise ValueError("Invalid transfer manifest.")
                    checksum = tar.extractfile(item).read().decode("ascii")
                    continue
                parts = item.name.split("/")
                if parts[0] != "payload" or any(part in ("", ".", "..") for part in parts):
                    raise ValueError("Invalid transfer path.")
                target = stage.joinpath(*parts)
                if item.isdir():
                    if verify_digest:
                        target.mkdir(mode=0o700)
                    else:
                        target.mkdir(parents=True, exist_ok=True, mode=0o700)
                    tree.record(item.name, None)
                    recorded[item.name] = None
                elif item.type in (tarfile.REGTYPE, tarfile.AREGTYPE):
                    if not verify_digest:
                        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    with target.open("xb") as handle:
                        src = tar.extractfile(item)
                        while True:
                            data = src.read(BLOCK)
                            if not data:
                                break
                            handle.write(data)
                            if stream is not None and getattr(stream, "on_bytes", None):
                                stream.on_bytes(len(data))
                    sha = hashlib.sha256()
                    with target.open("rb") as handle:
                        for data in iter(lambda: handle.read(BLOCK), b""):
                            sha.update(data)
                    tree.record(item.name, sha.hexdigest())
                    recorded[item.name] = sha.hexdigest()
                else:
                    raise ValueError("Unsupported transfer entry.")
                modes.append((target, item.mode))
        # A clean EOF between gzip members can still truncate the tar after
        # its manifest. Require both end blocks and the writer's record padding.
        end = tar.offset + 2 * tarfile.BLOCKSIZE
        expected_size = end + (-end % tarfile.RECORDSIZE)
        while wire.read(BLOCK):
            pass
        if checksum is None or not modes or wire.tell() != expected_size:
            raise ValueError("Incomplete transfer.")
    if verify_digest and checksum != tree.hexdigest():
        raise ValueError("SHA-256 verification failed.")
    return checksum, modes, recorded


def _note_bytes(stream, count):
    callback = getattr(stream, "on_bytes", None)
    if callback is not None and count:
        callback(count)


def check_target(source, target, atomic):
    """Preflight the entire merge before moving any staged entry."""
    if target.is_symlink():
        raise ValueError(f"Refusing to replace a symbolic link: {target}")
    if not target.exists():
        return
    # A rename needs access only to the parent. Preserve the write check
    # users expect when overwriting a file, before publishing any siblings.
    if not os.access(target, os.W_OK):
        raise PermissionError(f"Destination is not writable: {target}")
    if source.is_file() and target.is_file():
        return
    if not source.is_dir() or not target.is_dir():
        raise ValueError(f"Destination type conflict: {target}")
    if atomic and any(target.iterdir()):
        raise ValueError(f"Cannot atomically merge a nonempty directory: {target}. Choose a new destination.")
    for child in source.iterdir():
        check_target(child, target / child.name, atomic)


def publish(source, target, atomic):
    """Return True when at least one os.replace has already succeeded."""
    if not atomic and source.is_dir() and target.is_dir():
        replaced = False
        for child in sorted(source.iterdir(), key=lambda item: item.name):
            try:
                if publish(child, target / child.name, atomic):
                    replaced = True
            except Exception as exc:
                if str(exc).startswith("Directory merge stopped"):
                    raise
                if replaced:
                    raise ValueError(MERGE_STOP) from exc
                raise
        return replaced
    if target.exists():
        # The same permission ceiling applies to files and empty directories.
        source.chmod(source.stat().st_mode & target.lstat().st_mode & 0o777)
    os.replace(source, target)
    return True


def recheck_skipped(root, manifest, names):
    chosen = set(names)
    for name, digest, _size in manifest["entries"]:
        if name in chosen:
            continue
        path = entry_path(root, name)
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"Refusing to replace a symbolic link: {path}")
        if digest is None and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Destination type conflict: {path}")
        if digest is not None and not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Destination type conflict: {path}")


def verify_skipped(root, manifest, recorded, trailer):
    tree = Manifest()
    for name, digest, _size in manifest["entries"]:
        if name in recorded:
            got = recorded[name]
        elif digest is None:
            got = None
        else:
            got = hash_file(entry_path(root, name))
        if got != digest:
            raise ValueError("SHA-256 verification failed.")
        tree.record(name, got)
    if tree.hexdigest() != trailer:
        raise ValueError("SHA-256 verification failed.")


def receive(stream, target, atomic=False, finish=None, manifest=None, send_names=None):
    # During a merge only the directory itself needs to be writable. For
    # single-rename delivery the staged copy has to sit beside the target.
    merging = not atomic and not target.is_symlink() and target.is_dir()
    with tempfile.TemporaryDirectory(dir=target if merging else target.parent, prefix=".sshgo-") as tmp:
        stage = Path(tmp)
        checksum, modes, recorded = unpack(stream, stage, verify_digest=manifest is None)
        if manifest is not None:
            verify_skipped(target, manifest, recorded, checksum)
            recheck_skipped(target, manifest, send_names or ())
        if finish is not None:
            finish()
        payload = stage / "payload"
        check_target(payload, target, atomic)
        mask = os.umask(0o077)
        os.umask(mask)
        for path, mode in reversed(modes):
            path.chmod((mode & 0o777 & ~mask) | (0o700 if path.is_dir() else 0))
        publish(payload, target, atomic)
    return checksum


def _reply(manifest, root):
    try:
        return compare_manifest(manifest, root)
    except (OSError, ValueError) as exc:
        return {"error": str(exc)}


def _write_dest(stream, path):
    text = str(path)
    if "\n" in text or "\r" in text:
        raise ValueError("Invalid destination header.")
    write_bytes(stream, b"sshgo-dest " + text.encode("utf-8", "surrogateescape") + b"\n")


def _write_size(stream, files, nbytes):
    line = f"sshgo-size {files} {nbytes}\n".encode("ascii")
    if len(line) > 64:
        raise ValueError("Invalid transfer size.")
    write_bytes(stream, line)


def _parse_size(line):
    if not re.fullmatch(rb"sshgo-size [0-9]+ [0-9]+\n", line or b"") or len(line) > 64:
        raise ValueError("Invalid transfer size.")
    _tag, files, nbytes = line.split()
    return int(files), int(nbytes)


def _parse_dest(line):
    prefix = b"sshgo-dest "
    if not line.startswith(prefix) or not line.endswith(b"\n") or b"\n" in line[:-1]:
        raise ValueError("Invalid destination header.")
    return line[len(prefix):-1].decode("utf-8", "surrogateescape")


def remote():
    # Paths arrive as JSON on stdin, never as remote shell syntax.
    incoming = Pushback(sys.stdin.buffer)
    outgoing = sys.stdout.buffer
    request = json.loads(incoming.read_line(1024 * 1024) or b"")
    path = os.path.expanduser(request["path"])
    skip = bool(request.get("skip", True))
    if request["upload"]:
        target = destination(path, request["basename"])
        send_names = None
        manifest = None
        if skip:
            manifest = load_manifest(incoming.read_line(MANIFEST_LIMIT))
            reply = _reply(manifest, target)
            write_bytes(outgoing, json.dumps(reply, ensure_ascii=True).encode("ascii") + b"\n")
            if "error" in reply:
                raise ValueError(reply["error"])
            send_names = reply["send"]
        _write_dest(outgoing, path)
        if skip and not send_names:
            write_bytes(outgoing, b"sshgo-ok " + manifest["digest"].encode("ascii") + b"\n")
            return
        checksum = receive(
            incoming, target, request["atomic"], manifest=manifest, send_names=send_names,
        )
        write_bytes(outgoing, b"sshgo-ok " + checksum.encode("ascii") + b"\n")
        return
    source = source_path(path)
    files, nbytes = preflight_tree(source)
    if skip:
        manifest = manifest_of(source)
        write_bytes(outgoing, dump_manifest(manifest))
        reply = json.loads(incoming.read_line(MANIFEST_LIMIT) or b"")
        if reply.get("error"):
            raise ValueError(reply["error"])
        names = reply.get("send") or []
        if not names:
            write_bytes(outgoing, b"sshgo-skip " + manifest["digest"].encode("ascii") + b"\n")
            return
        sent_files, sent_bytes = sent_totals(manifest, names)
        _write_size(outgoing, sent_files, sent_bytes)
        send(outgoing, source, request["archive"], set(names), manifest["digest"])
        return
    _write_size(outgoing, files, nbytes)
    send(outgoing, source, request["archive"])


def require_peer(child):
    """Negotiate on the transfer channel before sending any code, path or payload."""
    hello = child.stdout.readline(128)
    if hello == READY:
        return
    child.stdin.close()
    if hello == b"":
        status = child.wait()
        if status in (126, 127, UNAVAILABLE):
            sys.exit(UNAVAILABLE)
        raise ValueError(f"SSH ended before transfer setup (exit {status}).")
    if hello.strip() == b"This service allows sftp connections only." and child.wait() == 1:
        sys.exit(UNAVAILABLE)
    raise ValueError("Unexpected response during SSH transfer setup.")


def _print_verified(checksum):
    print(f"  SHA-256 verified  {checksum}", file=sys.stderr)


def _print_totals(files, nbytes):
    print(f"  {files} files, {format_bytes(nbytes)}", file=sys.stderr)


def transfer(transport, host, upload, local, remote_path, flags):
    basename = source_name(local if upload else remote_path)
    source = source_path(local) if upload else None
    target = None if upload else destination(local, basename)
    skip = "--atomic" not in flags
    request = dict(upload=upload, path=remote_path, basename=basename, archive="--archive" in flags,
                   atomic="--atomic" in flags, skip=skip)
    manifest = None
    manifest_line = b""
    files = nbytes = 0
    if upload:
        files, nbytes = preflight_tree(source)
        if skip:
            manifest = manifest_of(source)
            manifest_line = dump_manifest(manifest)
        _print_totals(files, nbytes)
    # Bootstrap a single uninstalled peer over the authenticated SSH channel.
    # A fixed byte count leaves stdin positioned at the JSON request.
    code = Path(__file__).read_bytes()
    bootstrap = (
        "import sys\n"
        f"if sys.version_info < (3, 9): sys.exit({UNAVAILABLE})\n"
        f"sys.stdout.buffer.write({READY!r}); sys.stdout.flush()\n"
        f"exec(compile(sys.stdin.buffer.read({len(code)}), '<sshgo-transfer>', 'exec'))"
    )
    command = [transport, "-T", "-o", "ClearAllForwardings=yes", "-o", "StdinNull=no",
               "-o", "RemoteCommand=none", "-o", "SessionType=default", "-o", "ForkAfterAuthentication=no",
               "--", host, shlex.join(["python3", "-I", "-c", bootstrap, "remote"])]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        def finish():
            result = child.wait()
            if result:
                raise ValueError(f"SSH exited with status {result}.")

        try:
            require_peer(child)
            remote_out = Pushback(child.stdout)
            child.stdin.write(code)
            child.stdin.write(json.dumps(request).encode("ascii") + b"\n")
            child.stdin.flush()
            if upload:
                send_names = None
                if skip:
                    child.stdin.write(manifest_line)
                    child.stdin.flush()
                    reply = json.loads(remote_out.read_line(MANIFEST_LIMIT) or b"")
                    if reply.get("error"):
                        raise ValueError(reply["error"])
                    send_names = reply.get("send") or []
                dest_path = _parse_dest(remote_out.read_line(8192))
                if remote_path == "~":
                    print(f"  {'To':<10} {dest_path}", file=sys.stderr)
                if skip and not send_names:
                    receipt = remote_out.read_line(128)
                    finish()
                    if receipt != b"sshgo-ok " + manifest["digest"].encode("ascii") + b"\n":
                        raise ValueError("Missing or invalid upload confirmation.")
                    print("  unchanged, 0 B sent", file=sys.stderr)
                    _print_verified(manifest["digest"])
                    return
                progress = Progress(sent_totals(manifest, send_names)[1] if skip else nbytes)
                skipped = unchanged_count(manifest, send_names) if skip else 0
                if skipped:
                    print(f"  skipping {skipped} unchanged files", file=sys.stderr)
                checksum = send(
                    child.stdin, source, request["archive"],
                    None if not skip else set(send_names),
                    None if not skip else manifest["digest"],
                    progress.add,
                )
                child.stdin.close()
                receipt = remote_out.read_line(128)
                finish()
                if receipt != b"sshgo-ok " + checksum.encode("ascii") + b"\n":
                    raise ValueError("Missing or invalid upload confirmation.")
                progress.finish()
                _print_verified(checksum)
                return
            if skip:
                manifest = load_manifest(remote_out.read_line(MANIFEST_LIMIT))
                try:
                    reply = compare_manifest(manifest, target)
                except (OSError, ValueError) as exc:
                    reply = {"error": str(exc)}
                child.stdin.write(json.dumps(reply, ensure_ascii=True).encode("ascii") + b"\n")
                child.stdin.flush()
                if reply.get("error"):
                    child.stdin.close()
                    finish()
                    raise ValueError(reply["error"])
                send_names = reply["send"]
                full_files, full_bytes = manifest_totals(manifest)
                if not send_names:
                    child.stdin.close()
                    line = remote_out.read_line(128)
                    finish()
                    match = re.fullmatch(rb"sshgo-skip ([0-9a-f]{64})\n", line or b"")
                    if not match or match.group(1).decode("ascii") != manifest["digest"]:
                        raise ValueError("Missing or invalid download confirmation.")
                    _print_totals(full_files, full_bytes)
                    print("  unchanged, 0 B sent", file=sys.stderr)
                    _print_verified(manifest["digest"])
                    return
                sent_files, sent_bytes = _parse_size(remote_out.read_line(64))
                _print_totals(full_files, full_bytes)
                skipped = unchanged_count(manifest, send_names)
                if skipped:
                    print(f"  skipping {skipped} unchanged files", file=sys.stderr)
                progress = Progress(sent_bytes)
                remote_out.on_bytes = progress.add
                child.stdin.close()
                checksum = receive(
                    remote_out, target, request["atomic"], finish, manifest, send_names,
                )
                progress.finish()
                _print_verified(checksum)
                return
            child.stdin.close()
            got_files, got_bytes = _parse_size(remote_out.read_line(64))
            _print_totals(got_files, got_bytes)
            progress = Progress(got_bytes)
            remote_out.on_bytes = progress.add
            checksum = receive(remote_out, target, request["atomic"], finish)
            progress.finish()
            _print_verified(checksum)
        finally:
            child.stdout.close()
            if child.poll() is None:
                child.terminate()


def interrupt(signum, frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        if sys.version_info < (3, 9):
            sys.exit(UNAVAILABLE)
        if sys.argv[1:] == ["remote"]:
            remote()
        else:
            _, transport, host, mode, local, path, *flags = sys.argv
            transfer(transport, host, mode == "upload", local, path, flags)
    except KeyboardInterrupt:
        sys.exit(130)
    except ERRORS as error:
        print(f"sshgo: {error}", file=sys.stderr)
        sys.exit(1)
