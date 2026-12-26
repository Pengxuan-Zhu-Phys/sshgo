"""Automatic streaming transfers. Both peers run the same Python 3.9+ endpoint."""

import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import zlib


BLOCK = 256 * 1024
SAMPLE = 16 * 1024
END = "sshgo.complete"
READY = b"sshgo-ready\n"
UNAVAILABLE = 78  # Reserved for capability failures before the first request byte.
ERRORS = (OSError, ValueError, EOFError, tarfile.TarError, zlib.error)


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


class HashReader:
    """Hash exactly the file bytes passed to the tar writer."""

    def __init__(self, stream):
        self.stream = stream
        self.sha = hashlib.sha256()

    def read(self, size):
        data = self.stream.read(size)
        self.sha.update(data)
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


def add(archive, path, name, tree):
    meta = path.lstat()
    entry = tarfile.TarInfo(name)
    entry.mode = meta.st_mode & 0o777
    if stat.S_ISDIR(meta.st_mode):
        entry.type = tarfile.DIRTYPE
        archive.addfile(entry)
        tree.record(name, None)
        for child in sorted(path.iterdir()):
            add(archive, child, name + "/" + child.name, tree)
    elif stat.S_ISREG(meta.st_mode):
        entry.size = meta.st_size
        with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as f:
            reader = HashReader(f)
            archive.addfile(entry, reader)
            end = os.fstat(f.fileno())
            if not os.path.samestat(meta, end) or (meta.st_size, meta.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
                raise ValueError(f"Source changed during transfer: {path}")
            tree.record(name, reader.sha.hexdigest())
    else:
        raise ValueError(f"Only regular files and directories are supported: {path}")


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


def send(stream, source, archive=False):
    tree = Manifest()
    wire = ArchiveWriter(stream, archive)
    with tarfile.open(fileobj=wire, mode="w|", bufsize=BLOCK) as tar:
        tar.copybufsize = BLOCK
        add(tar, source, "payload", tree)
        checksum = tree.hexdigest()
        trailer = tarfile.TarInfo(END)
        trailer.size = len(checksum)
        tar.addfile(trailer, io.BytesIO(checksum.encode("ascii")))
    return checksum


def unpack(stream, stage):
    """Build a private tree without tar extraction, links or privileged metadata."""
    tree = Manifest()
    checksum = None
    modes = []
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
                if parts[0] != "payload" or any(p in ("", ".", "..") for p in parts):
                    raise ValueError("Invalid transfer path.")
                target = stage.joinpath(*parts)
                if item.isdir():
                    target.mkdir(mode=0o700)
                    tree.record(item.name, None)
                elif item.type in (tarfile.REGTYPE, tarfile.AREGTYPE):
                    with target.open("xb") as f:
                        shutil.copyfileobj(tar.extractfile(item), f, BLOCK)
                    sha = hashlib.sha256()
                    with target.open("rb") as f:
                        for data in iter(lambda: f.read(BLOCK), b""):
                            sha.update(data)
                    tree.record(item.name, sha.hexdigest())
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
    if checksum != tree.hexdigest():
        raise ValueError("SHA-256 verification failed.")
    return checksum, modes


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
    if not atomic and source.is_dir() and target.is_dir():
        for child in list(source.iterdir()):
            publish(child, target / child.name, atomic)
    else:
        if target.exists():
            # The same permission ceiling applies to files and empty directories.
            source.chmod(source.stat().st_mode & target.lstat().st_mode & 0o777)
        os.replace(source, target)


def receive(stream, target, atomic=False, finish=None):
    # During a merge only the directory itself needs to be writable. For
    # single-rename delivery the staged copy has to sit beside the target.
    merging = not atomic and not target.is_symlink() and target.is_dir()
    with tempfile.TemporaryDirectory(dir=target if merging else target.parent, prefix=".sshgo-") as tmp:
        stage = Path(tmp)
        checksum, modes = unpack(stream, stage)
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


def remote():
    # Paths arrive as JSON on stdin, never as remote shell syntax.
    stream = sys.stdin.buffer
    request = json.loads(stream.readline())
    path = os.path.expanduser(request["path"])
    if request["upload"]:
        target = destination(path, request["basename"])
        checksum = receive(stream, target, request["atomic"])
        print("sshgo-ok " + checksum)
    else:
        send(sys.stdout.buffer, source_path(path), request["archive"])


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


def transfer(transport, host, upload, local, remote_path, flags):
    basename = source_name(local if upload else remote_path)
    source = source_path(local) if upload else None
    target = None if upload else destination(local, basename)
    request = dict(upload=upload, path=remote_path, basename=basename, archive="--archive" in flags,
                   atomic="--atomic" in flags)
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
            child.stdin.write(code)
            child.stdin.write(json.dumps(request).encode("ascii") + b"\n")
            if upload:
                checksum = send(child.stdin, source, request["archive"])
                child.stdin.close()
                receipt = child.stdout.read(128)
                finish()
                if receipt != b"sshgo-ok " + checksum.encode("ascii") + b"\n":
                    raise ValueError("Missing or invalid upload confirmation.")
            else:
                child.stdin.close()
                checksum = receive(child.stdout, target, request["atomic"], finish)
        finally:
            child.stdout.close()
            if child.poll() is None:
                child.terminate()
    print(f"  SHA-256 verified  {checksum}", file=sys.stderr)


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
