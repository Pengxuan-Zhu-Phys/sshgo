"""Automatic streaming transfers. Both peers run the same Python 3.9+ endpoint."""

import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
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
        if basename != "." and path.exists() and basename not in os.listdir(path.parent):
            raise ValueError(f"Destination name collision: {path}")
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


def inventory(path):
    """Snapshot names, types and sizes. Defer reading file data until needed."""
    entries = {}

    def walk(current, name):
        meta = current.lstat()
        _refuse(current, meta.st_mode)
        directory = stat.S_ISDIR(meta.st_mode)
        entries[name] = None if directory else meta.st_size
        if directory:
            for child in sorted(current.iterdir()):
                walk(child, name + "/" + child.name)

    walk(Path(path), "payload")
    return entries


def totals(entries, names=None):
    files = nbytes = 0
    for name, size in entries.items():
        if size is not None and (names is None or name in names):
            files += 1
            nbytes += size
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


def hash_file(path, size=None):
    digest = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or (size is not None and before.st_size != size):
            raise ValueError(f"File changed before hashing: {path}")
        while True:
            data = os.read(fd, BLOCK)
            if not data:
                break
            digest.update(data)
        after = os.fstat(fd)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError(f"File changed while hashing: {path}")
    finally:
        os.close(fd)
    return digest.hexdigest()


def entry_path(root, name):
    if not isinstance(name, str) or "\0" in name:
        raise ValueError("Invalid transfer path.")
    parts = name.split("/")
    if parts[0] != "payload" or any(part in ("", ".", "..") for part in parts):
        raise ValueError("Invalid transfer path.")
    return root.joinpath(*parts[1:]) if len(parts) > 1 else root


def write_control(stream, message):
    line = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"
    if len(line) > MANIFEST_LIMIT:
        raise ValueError(MANIFEST_TOO_BIG)
    write_bytes(stream, line)


def read_control(stream):
    # BufferedReader.readline leaves the following binary data in the buffer.
    line = stream.readline(MANIFEST_LIMIT + 1)
    if len(line) > MANIFEST_LIMIT:
        raise ValueError(MANIFEST_TOO_BIG)
    if not line.endswith(b"\n"):
        raise ValueError("Incomplete transfer negotiation.")
    message = json.loads(line.decode("ascii"))
    if not isinstance(message, dict):
        raise ValueError("Invalid transfer manifest.")
    return message


def load_inventory(message):
    rows = message.get("entries")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Invalid transfer manifest.")
    entries = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("Invalid transfer manifest.")
        name, size = row
        entry_path(Path("."), name)
        parent = name.rpartition("/")[0]
        if name in entries or (name != "payload" and (parent not in entries or entries[parent] is not None)):
            raise ValueError("Duplicate entry or missing parent directory.")
        if size is not None and (type(size) is not int or size < 0):
            raise ValueError("Invalid transfer size.")
        entries[name] = size
    return entries


def candidates(entries, root):
    """Reject conflicts before deciding which same-size files need hashing."""
    compare = []
    send = []
    spellings = {}
    for index, (name, size) in enumerate(entries.items()):
        path = entry_path(root, name)
        try:
            info = path.lstat()
        except FileNotFoundError:
            send.append(index)
            continue
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"Refusing to replace a symbolic link: {path}")
        if name != "payload":
            # An existing name must resolve to that directory entry, not to a
            # different spelling on a case-insensitive destination. For new
            # names the exclusive creates in the staging tree check collisions.
            if path.parent not in spellings:
                spellings[path.parent] = set(os.listdir(path.parent))
            if path.name not in spellings[path.parent]:
                raise ValueError(f"Destination name collision: {path}")
        if size is None:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"Destination type conflict: {path}")
        elif not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Destination type conflict: {path}")
        elif info.st_size == size and os.access(path, os.R_OK):
            compare.append(index)
        else:
            send.append(index)
    return compare, send


def selected_names(indices, names):
    if not isinstance(indices, list) or any(
        type(index) is not int or not 0 <= index < len(names) for index in indices
    ) or len(set(indices)) != len(indices):
        raise ValueError("Invalid transfer selection.")
    return [names[index] for index in indices]


def offer_files(incoming, outgoing, source, entries):
    """Send metadata first. Only hash a file early if the receiver could skip it."""
    names = list(entries)
    write_control(outgoing, {"entries": list(entries.items())})
    reply = read_control(incoming)
    hashes = {}
    if "hash" in reply:
        # The inventory may predate a long SSH authentication prompt.
        # Recheck directory components before opening any source files.
        for name, size in entries.items():
            if size is None and not stat.S_ISDIR(entry_path(source, name).lstat().st_mode):
                raise ValueError(f"Source directory changed during transfer: {name}")
        for name in selected_names(reply["hash"], names):
            if entries[name] is None:
                raise ValueError("Invalid transfer selection.")
            hashes[name] = hash_file(entry_path(source, name), entries[name])
        write_control(outgoing, {"hashes": list(hashes.values())})
        reply = read_control(incoming)
    requested = set(selected_names(reply.get("send"), names))
    if any(size is not None and name not in requested and name not in hashes
           for name, size in entries.items()):
        raise ValueError("Unverified file omitted from transfer.")
    return requested, hashes


def request_files(incoming, outgoing, target):
    entries = load_inventory(read_control(incoming))
    names = list(entries)
    compare, send = candidates(entries, target)
    hashes = {}
    if compare:
        write_control(outgoing, {"hash": compare})
        values = read_control(incoming).get("hashes")
        if not isinstance(values, list) or len(values) != len(compare):
            raise ValueError("Invalid transfer hashes.")
        for index, digest in zip(compare, values):
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("Invalid transfer hash.")
            name = names[index]
            hashes[name] = digest
            if hash_file(entry_path(target, name), entries[name]) != digest:
                send.append(index)
    requested = {names[index] for index in send}
    # Only entries that will actually be replaced require write access.
    for name in requested:
        path = entry_path(target, name)
        if path.exists() and not os.access(path, os.W_OK):
            raise PermissionError(f"Destination is not writable: {path}")
    write_control(outgoing, {"send": send})
    return entries, requested, hashes


def tree_digest(entries, hashes):
    tree = Manifest()
    for name, size in entries.items():
        tree.record(name, None if size is None else hashes[name])
    return tree.hexdigest()


def add(archive, path, name, size, on_bytes):
    meta = path.lstat()
    _refuse(path, meta.st_mode)
    if (size is None) != stat.S_ISDIR(meta.st_mode) or (size is not None and meta.st_size != size):
        raise ValueError(f"Source changed during transfer: {path}")
    entry = tarfile.TarInfo(name)
    entry.mode = meta.st_mode & 0o777
    if size is None:
        entry.type = tarfile.DIRTYPE
        archive.addfile(entry)
        return None
    entry.size = size
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as handle:
        reader = HashReader(handle, on_bytes)
        archive.addfile(entry, reader)
        end = os.fstat(handle.fileno())
        if not os.path.samestat(meta, end) or (size, meta.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
            raise ValueError(f"Source changed during transfer: {path}")
        return reader.sha.hexdigest()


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


def send(stream, source, archive=False, *, entries=None, requested=None, hashes=None, on_bytes=None):
    entries = inventory(source) if entries is None else entries
    hashes = {} if hashes is None else hashes
    wire = ArchiveWriter(stream, archive)
    with tarfile.open(fileobj=wire, mode="w|", bufsize=BLOCK) as tar:
        tar.copybufsize = BLOCK
        # The inventory is in parent-first order. A single pass with set
        # membership also covers the case where most files are unchanged.
        for name, size in entries.items():
            if requested is not None and name not in requested:
                if size is None and not stat.S_ISDIR(entry_path(source, name).lstat().st_mode):
                    raise ValueError(f"Source directory changed during transfer: {name}")
                continue
            path = entry_path(source, name)
            digest = add(tar, path, name, size, on_bytes)
            if name in hashes and hashes[name] != digest:
                raise ValueError(f"Source changed during transfer: {path}")
            hashes[name] = digest
        checksum = tree_digest(entries, hashes)
        trailer = tarfile.TarInfo(END)
        trailer.size = len(checksum)
        tar.addfile(trailer, io.BytesIO(checksum.encode("ascii")))
    return checksum


def unpack(stream, stage, entries=None, requested=None, on_bytes=None):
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
                target = entry_path(stage / "payload", item.name)
                if item.name in recorded or (requested is not None and item.name not in requested):
                    raise ValueError(f"Duplicate or unrequested entry: {item.name}")
                if entries is not None:
                    size = None if item.isdir() else item.size
                    if entries[item.name] != size or (item.isdir() and item.size):
                        raise ValueError(f"Incorrect transfer type or size: {item.name}")
                if requested is not None:
                    # A skipped parent may be absent in the private stage.
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if item.isdir():
                    target.mkdir(mode=0o700)
                    recorded[item.name] = None
                elif item.type in (tarfile.REGTYPE, tarfile.AREGTYPE):
                    with target.open("xb") as handle:
                        src = tar.extractfile(item)
                        while True:
                            data = src.read(BLOCK)
                            if not data:
                                break
                            handle.write(data)
                            if on_bytes is not None:
                                on_bytes(len(data))
                    recorded[item.name] = hash_file(target, item.size)
                else:
                    raise ValueError("Unsupported transfer entry.")
                if requested is None:
                    tree.record(item.name, recorded[item.name])
                modes.append((target, item.mode))
        # A clean EOF between gzip members can still truncate the tar after
        # its manifest. Require both end blocks and the writer's record padding.
        end = tar.offset + 2 * tarfile.BLOCKSIZE
        expected_size = end + (-end % tarfile.RECORDSIZE)
        while wire.read(BLOCK):
            pass
        if checksum is None or not modes or wire.tell() != expected_size:
            raise ValueError("Incomplete transfer.")
    if requested is None and checksum != tree.hexdigest():
        raise ValueError("SHA-256 verification failed.")
    return checksum, modes, recorded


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


def verify_merge(target, entries, requested, hashes, recorded, trailer):
    if recorded.keys() != requested:
        raise ValueError("Received entries differ from the requested transfer.")
    for name, size in entries.items():
        if name in recorded:
            digest = recorded[name]
            if name in hashes and hashes[name] != digest:
                raise ValueError("SHA-256 verification failed.")
            hashes[name] = digest
            continue
        path = entry_path(target, name)
        mode = path.lstat().st_mode
        if size is None:
            if not stat.S_ISDIR(mode):
                raise ValueError(f"Destination type conflict: {path}")
        elif not stat.S_ISREG(mode) or hash_file(path, size) != hashes[name]:
            raise ValueError(f"Skipped file changed during transfer: {path}")
    if tree_digest(entries, hashes) != trailer:
        raise ValueError("SHA-256 verification failed.")


def receive(stream, target, atomic=False, finish=None, *, entries=None, requested=None,
            hashes=None, on_bytes=None):
    # During a merge only the directory itself needs to be writable. For
    # single-rename delivery the staged copy has to sit beside the target.
    merging = not atomic and not target.is_symlink() and target.is_dir()
    with tempfile.TemporaryDirectory(dir=target if merging else target.parent, prefix=".sshgo-") as tmp:
        stage = Path(tmp)
        checksum, modes, recorded = unpack(stream, stage, entries, requested, on_bytes)
        if finish is not None:
            finish()
        if requested is not None:
            verify_merge(target, entries, requested, hashes, recorded, checksum)
        payload = stage / "payload"
        check_target(payload, target, atomic)
        mask = os.umask(0o077)
        os.umask(mask)
        for path, mode in reversed(modes):
            path.chmod((mode & 0o777 & ~mask) | (0o700 if path.is_dir() else 0))
        publish(payload, target, atomic)
    return checksum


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
    incoming = sys.stdin.buffer
    outgoing = sys.stdout.buffer
    request = read_control(incoming)
    path = os.path.expanduser(request["path"])
    atomic = request["atomic"]
    entries = requested = hashes = None
    if request["upload"]:
        target = destination(path, request["basename"])
        _write_dest(outgoing, path)
        if not atomic:
            entries, requested, hashes = request_files(incoming, outgoing, target)
        if requested == set():
            checksum = tree_digest(entries, hashes)
        else:
            checksum = receive(incoming, target, atomic, entries=entries, requested=requested, hashes=hashes)
        write_bytes(outgoing, b"sshgo-ok " + checksum.encode("ascii") + b"\n")
        return
    source = source_path(path)
    entries = inventory(source)
    if atomic:
        _write_size(outgoing, *totals(entries))
    else:
        requested, hashes = offer_files(incoming, outgoing, source, entries)
        if not requested:
            checksum = tree_digest(entries, hashes)
            write_bytes(outgoing, b"sshgo-skip " + checksum.encode("ascii") + b"\n")
            return
    send(outgoing, source, request["archive"], entries=entries, requested=requested, hashes=hashes)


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
    atomic = "--atomic" in flags
    request = dict(upload=upload, path=remote_path, basename=basename,
                   archive="--archive" in flags, atomic=atomic)
    # Validate every local entry before even starting SSH.
    entries = inventory(source) if upload else None
    if upload:
        files, nbytes = totals(entries)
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
            incoming = child.stdout
            outgoing = child.stdin
            outgoing.write(code)
            write_control(outgoing, request)
            requested = hashes = None
            if upload:
                dest_path = _parse_dest(incoming.readline(8193))
                if remote_path == "~":
                    print(f"  {'To':<10} {dest_path}", file=sys.stderr)
                if not atomic:
                    requested, hashes = offer_files(incoming, outgoing, source, entries)
            else:
                if atomic:
                    files, nbytes = _parse_size(incoming.readline(65))
                else:
                    entries, requested, hashes = request_files(incoming, outgoing, target)
                    files, nbytes = totals(entries)
                _print_totals(files, nbytes)
                outgoing.close()

            unchanged = requested == set()
            if unchanged:
                checksum = tree_digest(entries, hashes)
            else:
                if requested is not None:
                    sent_files, nbytes = totals(entries, requested)
                    if sent_files < files:
                        print(f"  skipping {files - sent_files} unchanged files", file=sys.stderr)
                progress = Progress(nbytes)
                if upload:
                    checksum = send(outgoing, source, request["archive"], entries=entries,
                                    requested=requested, hashes=hashes, on_bytes=progress.add)
                else:
                    checksum = receive(incoming, target, atomic, finish, entries=entries,
                                       requested=requested, hashes=hashes, on_bytes=progress.add)
            if upload or unchanged:
                outgoing.close()
                receipt = incoming.readline(128)
                finish()
                expected = b"sshgo-ok " if upload else b"sshgo-skip "
                if receipt != expected + checksum.encode("ascii") + b"\n":
                    raise ValueError("Missing or invalid transfer confirmation.")
            if unchanged:
                print("  unchanged, 0 B sent", file=sys.stderr)
            else:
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
