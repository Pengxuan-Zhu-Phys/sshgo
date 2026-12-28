"""Local integration checks for the SSHGo command line and both transfer peers."""

import gzip
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock
import zlib

SRC = Path(__file__).resolve().parents[1] / "src"
spec = importlib.util.spec_from_file_location("transfer", SRC / "sshgo-transfer.py")
transfer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transfer)


class Transfers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.local = self.root / "source"
        self.remote = self.root / "remote"
        self.down = self.root / "download"
        for directory in (self.remote, self.down):
            directory.mkdir()
        self.local.write_bytes((b"original data\n" * 30000) + bytes(range(256)))
        self.target = self.remote / "target"
        self.target.write_bytes(b"old")

    def wire(self, compressed=False):
        out = io.BytesIO()
        transfer.send(out, self.local, compressed)
        return out.getvalue()

    def unchanged(self):
        self.assertEqual(self.target.read_bytes(), b"old")
        self.assertFalse(list(self.remote.glob(".sshgo-*")))

    def test_compression_adapts_within_a_single_stream(self):
        data = os.urandom(transfer.BLOCK)
        stream = io.BytesIO()
        writer = transfer.ArchiveWriter(stream, False)
        writer.write(data)
        stored = stream.getvalue()
        self.assertEqual(stored, gzip.compress(data, compresslevel=0, mtime=0))
        text = b"x" * transfer.BLOCK
        writer.write(text)
        self.assertLess(stream.tell() - len(stored), len(text) // 10)
        self.assertEqual(gzip.decompress(stream.getvalue()), data + text)
        forced = io.BytesIO()
        transfer.ArchiveWriter(forced, True).write(data)
        self.assertEqual(forced.getvalue(), gzip.compress(data, compresslevel=3, mtime=0))

    def test_single_file_digest_and_atomic_replace(self):
        wire = self.wire()
        self.target.chmod(0o600)
        with self.target.open("rb") as old:
            result = transfer.receive(io.BytesIO(wire), self.target)
            self.assertEqual(old.read(), b"old")
        self.assertEqual(result, hashlib.sha256(self.local.read_bytes()).hexdigest())
        self.assertEqual(self.local.read_bytes(), self.target.read_bytes())
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)

    def test_corruption_with_valid_gzip_fails_before_publish(self):
        changed = gzip.decompress(self.wire()).replace(b"original data", b"modified data", 1)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            transfer.receive(io.BytesIO(gzip.compress(changed)), self.target)
        self.unchanged()

    def test_broken_stream_and_missing_trailer(self):
        for compressed in (False, True):
            body = self.wire(compressed)
            for bad in (body[:len(body)//2], body[:-1], gzip.compress(gzip.decompress(body)[:1024])):
                with self.assertRaises(transfer.ERRORS):
                    transfer.receive(io.BytesIO(bad), self.target, True)
                self.unchanged()

    def test_missing_final_gzip_member_after_valid_checksum(self):
        # Align either the checksum or the two tar end blocks with a gzip
        # boundary. The final member then contains only zero padding.
        for padding in (0, 2 * tarfile.BLOCKSIZE):
            self.local.write_bytes(b"x" * (transfer.BLOCK - 3 * tarfile.BLOCKSIZE - padding))
            wire = self.wire()
            first = zlib.decompressobj(wbits=31)
            data = first.decompress(wire)
            self.assertIn(transfer.END.encode(), data)
            self.assertTrue(first.unused_data)
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                transfer.receive(io.BytesIO(wire[:-len(first.unused_data)]), self.target)
            self.unchanged()

    def test_atomic_directory_replacement_preserves_private_access(self):
        folder = self.root / "tree"
        folder.mkdir()
        folder.chmod(0o755)
        (folder / "data").write_bytes(b"private")
        target = self.remote / "tree"
        target.mkdir(mode=0o700)
        wire = io.BytesIO()
        transfer.send(wire, folder)
        mask = os.umask(0o022)
        try:
            transfer.receive(io.BytesIO(wire.getvalue()), target, atomic=True)
        finally:
            os.umask(mask)
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)
        self.assertEqual((target / "data").read_bytes(), b"private")

    def test_readonly_target_vetoes_entire_merge(self):
        folder = self.root / "tree"
        folder.mkdir()
        (folder / "other").write_bytes(b"new")
        (folder / self.target.name).write_bytes(b"overwrite")
        self.target.chmod(0o400)
        wire = io.BytesIO()
        transfer.send(wire, folder)
        # Also exercise the denial when the test runner has elevated privileges.
        access = os.access
        def allowed(path, mode):
            if path == self.target and mode & os.W_OK:
                return False
            return access(path, mode)
        with mock.patch.object(os, "access", allowed):
            with self.assertRaises(PermissionError):
                transfer.receive(io.BytesIO(wire.getvalue()), self.remote)
        self.assertFalse((self.remote / "other").exists())
        self.unchanged()

    def test_transport_failure_or_cancellation_vetoes_download(self):
        def failed():
            raise OSError("SSH failed")
        def cancelled():
            raise KeyboardInterrupt
        for finish, error in ((failed, OSError), (cancelled, KeyboardInterrupt)):
            with self.assertRaises(error):
                transfer.receive(io.BytesIO(self.wire()), self.target, True, finish)
            self.unchanged()

    def test_archive_rejects_links_traversal_and_duplicates(self):
        for name, kind in (("../other", tarfile.REGTYPE), ("/payload", tarfile.REGTYPE),
                           ("payload/../escape", tarfile.REGTYPE), ("payload", tarfile.DIRTYPE),
                           ("payload/link", tarfile.SYMTYPE), ("payload/link", tarfile.LNKTYPE),
                           ("payload/pipe", tarfile.FIFOTYPE)):
            out = io.BytesIO()
            with tarfile.open(mode="w:gz", fileobj=out) as archive:
                root = tarfile.TarInfo("payload")
                root.type = tarfile.DIRTYPE
                archive.addfile(root)
                info = tarfile.TarInfo(name)
                info.type = kind
                archive.addfile(info)
                archive.addfile(tarfile.TarInfo(transfer.END))
            with self.assertRaises(transfer.ERRORS):
                transfer.receive(io.BytesIO(out.getvalue()), self.target, True)
            self.unchanged()
            self.assertFalse((self.remote / "escape").exists())
            self.assertFalse((self.remote / "other").exists())

    def test_merge_checks_conflicts_before_changing_files(self):
        src = self.root / "tree"
        dst = self.remote / "tree"
        src.mkdir()
        dst.mkdir()
        (src / "a").write_text("new")
        (src / "z").write_text("other")
        (dst / "a").write_text("old")
        (dst / "keep").touch()
        (dst / "z").symlink_to(self.target)
        buf = io.BytesIO()
        transfer.send(buf, src, True)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            transfer.receive(io.BytesIO(buf.getvalue()), dst)
        self.assertEqual((dst / "a").read_text(), "old")
        self.unchanged()
        (dst / "z").unlink()
        with self.assertRaisesRegex(ValueError, "atomically"):
            transfer.receive(io.BytesIO(buf.getvalue()), dst, True)
        self.assertEqual((dst / "a").read_text(), "old")
        transfer.receive(io.BytesIO(buf.getvalue()), dst)
        self.assertEqual((dst / "a").read_text(), "new")
        self.assertTrue((dst / "keep").exists())
        self.assertFalse(list(self.remote.glob(".sshgo-*")))

    def test_reject_symlink_source(self):
        link = self.root / "link"
        link.symlink_to(self.local)
        with self.assertRaises(ValueError):
            transfer.source_path(str(link))
        folder = self.root / "links"
        folder.mkdir()
        (folder / "child").symlink_to(self.local)
        with self.assertRaises(ValueError):
            transfer.send(io.BytesIO(), folder, True)


    def test_manifest_requires_unique_ordered_entries_and_safe_paths(self):
        for rows in (
            [], [["payload/x", 0]], [["payload", None], ["payload", None]],
            [["payload", 0], ["payload/data", 1]], [["payload", -1]],
            [["payload", None], ["payload/../file", 3]],
            [["payload", None], ["payload/missing/leaf", 2]],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                transfer.load_inventory({"entries": rows})

    def test_incremental_archive_must_exactly_match_requested_paths_types_and_sizes(self):
        tree = self.root / "tree"
        tree.mkdir()
        (tree / "data").write_bytes(b"new")
        (tree / "empty").mkdir()
        entries = transfer.inventory(tree)
        target = self.remote / "tree"
        target.mkdir()
        (target / "data").write_bytes(b"old")
        (target / "other").write_bytes(b"keep")
        requested = set(entries) - {"payload"}
        for change in ("missing", "extra", "type", "size"):
            with self.subTest(change=change):
                actual = dict(entries)
                if change == "missing":
                    (tree / "empty").rmdir()
                elif change == "extra":
                    (tree / "other").write_bytes(b"unlisted")
                elif change == "type":
                    actual["payload/empty"] = 0
                else:
                    actual["payload/data"] = 4
                wire = io.BytesIO()
                sent = transfer.inventory(tree)
                transfer.send(wire, tree, entries=sent, requested=set(sent) - {"payload"})
                if change == "missing":
                    (tree / "empty").mkdir()
                if change == "extra":
                    (tree / "other").unlink()
                with self.assertRaises(ValueError):
                    transfer.receive(io.BytesIO(wire.getvalue()), target, entries=actual,
                                     requested=requested, hashes={})
                self.assertEqual((target / "data").read_bytes(), b"old")
                self.assertEqual((target / "other").read_bytes(), b"keep")
                self.assertFalse((target / "empty").exists())
                self.assertFalse(list(target.glob(".sshgo-*")))

    def test_existing_case_alias_cannot_overwrite_a_skipped_file(self):
        lower = self.remote / "a.txt"
        upper = self.remote / "A.txt"
        lower.write_bytes(b"old")
        entries = {"payload": None, "payload/A.txt": 3, "payload/a.txt": 3}
        if not upper.exists():
            # A case-sensitive filesystem must allow both names. Also
            # simulate case-insensitive lookup so Linux exercises the veto.
            self.assertEqual(transfer.candidates(entries, self.remote), ([2], [1]))
        original = Path.lstat

        def lookup(path):
            return original(lower if path == upper else path)

        with mock.patch.object(Path, "lstat", lookup if not upper.exists() else original):
            with self.assertRaisesRegex(ValueError, "name collision"):
                transfer.candidates(entries, self.remote)
        self.assertEqual(lower.read_bytes(), b"old")

    def test_missing_or_changed_skipped_entries_veto_publication(self):
        source = self.root / "tree"
        source.mkdir()
        (source / "changed").write_text("new")
        (source / "same").write_text("same")
        (self.remote / "same").write_text("same")
        (self.remote / "changed").write_text("old")
        entries = transfer.inventory(source)
        hashes = {"payload/same": transfer.hash_file(source / "same")}
        requested = {"payload/changed"}
        wire = io.BytesIO()
        transfer.send(wire, source, entries=entries, requested=requested, hashes=hashes.copy())
        (self.remote / "same").write_text("edit")
        with self.assertRaisesRegex(ValueError, "Skipped file changed"):
            transfer.receive(io.BytesIO(wire.getvalue()), self.remote, entries=entries,
                             requested=requested, hashes=hashes)
        self.assertEqual((self.remote / "changed").read_text(), "old")

    def test_first_send_reads_source_content_once_and_no_unverified_skips(self):
        with mock.patch.object(transfer, "hash_file", side_effect=AssertionError("pre-hash")):
            entries = transfer.inventory(self.local)
            selected, hashes = transfer.offer_files(io.BytesIO(b'{"send":[0]}\n'), io.BytesIO(),
                                                     self.local, entries)
            stream = io.BytesIO()
            digest = transfer.send(stream, self.local, entries=entries, requested=selected, hashes=hashes)
        self.assertEqual(digest, hashlib.sha256(self.local.read_bytes()).hexdigest())
        for response in (b'{"send":[]}\n', b'{"send":[0,0]}\n', b'{"send":[1]}\n'):
            with self.assertRaises(ValueError):
                transfer.offer_files(io.BytesIO(response), io.BytesIO(), self.local, entries)

    def test_source_directory_replaced_during_negotiation_is_rejected(self):
        tree = self.root / "tree"
        tree.mkdir()
        (tree / "data").write_text("data")
        entries = transfer.inventory(tree)
        moved = self.root / "moved"
        tree.rename(moved)
        tree.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Source directory changed"):
            transfer.offer_files(io.BytesIO(b'{"hash":[1]}\n'), io.BytesIO(), tree, entries)
        with self.assertRaisesRegex(ValueError, "Source directory changed"):
            transfer.send(io.BytesIO(), tree, entries=entries, requested={"payload/data"})

    def test_hashing_checks_size_and_timestamp(self):
        with self.assertRaisesRegex(ValueError, "before hashing"):
            transfer.hash_file(self.local, self.local.stat().st_size + 1)
        original = os.read

        def touch_once(fd, count):
            data = original(fd, count)
            if data:
                os.utime(self.local, ns=(0, 0))
            return data

        with mock.patch.object(os, "read", touch_once), self.assertRaisesRegex(ValueError, "while hashing"):
            transfer.hash_file(self.local)

    def test_modified_same_size_readonly_file_still_vetoes_the_merge(self):
        msg = io.BytesIO()
        transfer.write_control(msg, {"entries": [["payload", None], ["payload/target", 3]]})
        transfer.write_control(msg, {"hashes": [hashlib.sha256(b"new").hexdigest()]})
        msg.seek(0)
        with mock.patch.object(os, "access", side_effect=lambda path, mode: mode != os.W_OK):
            with self.assertRaisesRegex(PermissionError, "not writable"):
                transfer.request_files(msg, io.BytesIO(), self.remote)
        self.unchanged()

    def test_partial_send_does_not_scan_the_selection_for_each_skipped_path(self):
        class Selection(set):
            def __iter__(self):
                raise AssertionError("linear scan of selected paths")

        entries = {"payload": None}
        entries.update({f"payload/f{i}": 0 for i in range(4000)})
        selected = Selection(name for i, name in enumerate(entries) if i % 2)
        digest = hashlib.sha256(b"").hexdigest()
        hashes = dict.fromkeys(entries, digest)
        with mock.patch.object(transfer, "add", return_value=digest) as add:
            transfer.send(io.BytesIO(), self.root, entries=entries, requested=selected, hashes=hashes)
        self.assertEqual(add.call_count, len(selected))


class Commands(unittest.TestCase):
    """Replace only the SSH process. Run the actual shell and streamed remote helper."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.host = self.root / "server"
        self.host.mkdir()
        self.lib = self.root / "lib"
        self.lib.mkdir()
        shutil.copyfile(SRC / "sshgo-transfer.py", self.lib / "sshgo-transfer.py")
        shutil.copyfile(SRC / "sshgo-hosts.py", self.lib / "sshgo-hosts.py")
        shutil.copyfile(SRC / "sshgo_ssh.py", self.lib / "sshgo_ssh.py")
        auth = self.lib / "sshgo-auth"
        auth.write_text(
            "#!/usr/bin/env python3\n"
            "import os, shlex, sys\n"
            "assert sys.argv[-2] == 'sample'\n"
            "assert '-T' in sys.argv\n"
            "os.chdir(os.environ['TEST_REMOTE'])\n"
            "os.environ['HOME'] = os.environ['TEST_REMOTE']\n"
            "if os.path.exists('simulate'):\n"
            "    exec(open('simulate').read())\n"
            "os.execvp('python3', shlex.split(sys.argv[-1]))\n")
        auth.chmod(0o700)
        (self.root / ".ssh").mkdir()
        (self.root / ".ssh/config").write_text("Host sample\n  HostName sample.invalid\n")

    def run_cli(self, *args, rc=0):
        env = dict(os.environ, TEST_REMOTE=str(self.host), HOME=str(self.root),
                   SSHGO_LIBDIR=str(self.lib), XDG_CONFIG_HOME=str(self.root / "config"))
        # No test may reach a real SSH server, even on an unexpected fallback.
        script = ('source "$0"; _sshgo_sftp() { print -rl -- "$@" > "$HOME/fallback"; }; '
                  'sshgo "$@"')
        result = subprocess.run(["zsh", "-f", "-c", script,
                                 str(SRC / "sshgo.zsh"), *args], env=env, cwd=self.root,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, rc, result.stdout + result.stderr)
        return result

    def test_defaults_use_saved_directory_and_verified_merge(self):
        folder = self.root / "inputs"
        folder.mkdir()
        (folder / "data").write_bytes(os.urandom(transfer.BLOCK * 2))
        saved = self.host / "incoming"
        saved.mkdir()
        self.run_cli("setup", "sample", "upload-dir", saved)
        first = self.run_cli("--upload", "sample", folder)
        self.assertIn("SHA-256 verified", first.stderr)
        (saved / folder.name / "keep").write_text("preserved")
        (folder / "data").write_text("updated")
        self.run_cli("--upload", "1", folder)
        dest = self.root / "copy"
        result = self.run_cli("--download", "sample", "incoming/inputs", dest)
        self.assertIn("SHA-256 verified", result.stderr)
        self.assertEqual((dest / "keep").read_text(), "preserved")
        self.assertEqual((dest / "data").read_text(), "updated")
        self.assertFalse((self.root / "fallback").exists())

    def test_dot_source_copies_contents(self):
        src = self.root / "src"
        src.mkdir()
        (src / "item").write_text("from local")
        self.run_cli("--upload", "sample", "src/.", ".")
        self.assertEqual((self.host / "item").read_text(), "from local")
        dest = self.root / "dest"
        dest.mkdir()
        self.run_cli("--download", "sample", ".", "dest/")
        self.assertEqual((dest / "item").read_text(), "from local")
        self.assertFalse((dest / "src").exists())
        self.assertFalse((self.root / "fallback").exists())

    def test_unavailable_peer_falls_back_only_for_defaults(self):
        file = self.root / "data"
        file.write_text("test")
        fallback = self.root / "fallback"
        for response in ("sys.exit(127)", "sys.exit(78)",
                         "print('This service allows sftp connections only.'); sys.exit(1)"):
            (self.host / "simulate").write_text(response)
            result = self.run_cli("--upload", "sample", file, "out")
            self.assertIn("Using SFTP", result.stderr)
            self.assertNotIn("SHA-256 verified", result.stderr)
            self.assertEqual(fallback.read_text().splitlines()[:4],
                             ["upload", "sample", str(file), "out"])
            fallback.unlink()
        for flag in ("--verify", "--archive", "--atomic"):
            self.run_cli("--upload", "sample", file, flag, rc=1)
            self.assertFalse(fallback.exists())
        (self.lib / "sshgo-transfer.py").unlink()
        self.run_cli("--download", "sample", "in[1]")
        self.assertEqual(fallback.read_text().splitlines()[:4],
                         ["download", "sample", ".", "in[1]"])

    def test_no_retry_after_ssh_error_or_transfer_start(self):
        dest = self.root / "old"
        dest.write_text("keep")
        for response in ("sys.exit(255)", "print('unexpected banner')",
                         "print('sshgo-ready', flush=True); sys.stdin.buffer.read(1); sys.exit(78)"):
            (self.host / "simulate").write_text(response)
            self.run_cli("--download", "sample", "data", dest, rc=1)
            self.assertFalse((self.root / "fallback").exists())
            self.assertEqual(dest.read_text(), "keep")
        (self.host / "simulate").unlink()
        self.run_cli("--download", "sample", "missing", dest, rc=1)
        self.assertFalse((self.root / "fallback").exists())
        self.assertEqual(dest.read_text(), "keep")

    def test_directory_round_trip(self):
        folder = self.root / "my folder [x]?* '文件"
        folder.mkdir()
        (folder / "empty").mkdir()
        (folder / ".dot").write_bytes(os.urandom(300000))
        name = "long" * 40
        (folder / name).write_text("echo test")
        (folder / name).chmod(0o700)
        down = self.root / "down"
        down.mkdir()
        self.run_cli("--upload", "1", folder, "--archive", "--verify", "--atomic")
        result = self.run_cli("--download", "--verify", "sample", folder.name, down, "--archive", "--atomic")
        self.assertIn("SHA-256 verified", result.stderr)
        copy = down / folder.name
        self.assertTrue((copy / "empty").is_dir())
        self.assertEqual((copy / ".dot").read_bytes(), (folder / ".dot").read_bytes())
        self.assertTrue(os.access(copy / name, os.X_OK))

    def test_independent_options_saved_directory_and_literals(self):
        saved = self.host / "incoming"
        saved.mkdir()
        self.run_cli("setup", "sample", "upload-dir", saved)
        literal = self.root / "--archive"
        literal.write_text("source")
        self.run_cli("--upload", "sample", "--atomic", "--", literal.name)
        self.assertEqual((saved / literal.name).read_text(), "source")
        self.run_cli("--upload", "sample", literal, "other", "--archive")
        self.assertEqual((self.host / "other").read_text(), "source")
        self.run_cli("--download", "sample", "other", "copy", "--verify")
        self.assertEqual((self.root / "copy").read_text(), "source")

    def test_cli_errors_and_help(self):
        self.run_cli("--download", "sample", "remote", "--verfy", rc=2)
        self.run_cli("--upload", "sample", "--archive", rc=2)
        self.run_cli("--download", "sample", "data", "absent/target", "--verify", rc=1)
        for action in ("--upload", "--download"):
            help_text = self.run_cli(action, "--help").stdout
            for flag in ("--archive", "--verify", "--atomic"):
                self.assertIn(flag, help_text)

    def test_symlink_upload_fails_before_ssh(self):
        marker = self.root / "ssh-started"
        auth = self.lib / "sshgo-auth"
        auth.write_text(auth.read_text().replace(
            "import os, shlex, sys\n",
            "import os, shlex, sys\n"
            "open(os.environ['HOME'] + '/ssh-started', 'w').close()\n",
        ))
        folder = self.root / "tree"
        folder.mkdir()
        (folder / "file").write_text("ok")
        (folder / "link").symlink_to(folder / "file")
        result = self.run_cli("--upload", "sample", folder, "out", rc=1)
        self.assertIn("Refusing to transfer a symbolic link", result.stderr)
        self.assertNotIn("sshgo-ok", result.stderr)
        self.assertNotIn("Using SFTP", result.stderr)
        self.assertFalse(marker.exists())
        self.assertFalse((self.root / "fallback").exists())
        self.assertFalse((self.host / "out").exists())

    def test_progress_stays_on_stderr_and_repeat_skips_matching_files(self):
        folder = self.root / "tree"
        folder.mkdir()
        (folder / "same").write_text("same-bytes")
        (folder / "change").write_text("one")
        first = self.run_cli("--upload", "sample", folder, ".")
        self.assertIn("SHA-256 verified", first.stderr)
        self.assertIn("sent ", first.stderr)
        self.assertNotIn("sshgo-ok", first.stderr)
        self.assertNotIn("sent ", first.stdout)
        saved = self.host / "tree" / "same"
        self.assertEqual(saved.read_text(), "same-bytes")
        self.assertNotIn(b"sshgo-ok", saved.read_bytes())
        self.assertNotIn(b"sent ", saved.read_bytes())
        stamp = saved.stat().st_mtime_ns
        second = self.run_cli("--upload", "sample", folder, ".")
        self.assertIn("unchanged, 0 B sent", second.stderr)
        self.assertIn("SHA-256 verified", second.stderr)
        self.assertNotIn("sshgo-ok", second.stderr)
        self.assertEqual(saved.stat().st_mtime_ns, stamp)
        (folder / "change").write_text("two")
        third = self.run_cli("--upload", "sample", folder, ".")
        self.assertIn("skipping 1 unchanged", third.stderr)
        self.assertIn("SHA-256 verified", third.stderr)
        self.assertEqual(saved.stat().st_mtime_ns, stamp)
        self.assertEqual((self.host / "tree" / "change").read_text(), "two")

    def test_readonly_unchanged_file_does_not_block_other_updates(self):
        tree = self.root / "tree"
        tree.mkdir()
        (tree / "readonly").write_text("unchanged")
        (tree / "readonly").chmod(0o444)
        (tree / "data").write_text("old")
        self.run_cli("--upload", "sample", tree, ".")
        target = self.host / "tree"
        old = (target / "readonly").stat()
        (tree / "data").write_text("new")
        result = self.run_cli("--upload", "sample", tree, ".", "--verify")
        self.assertIn("skipping 1 unchanged", result.stderr)
        self.assertEqual((target / "data").read_text(), "new")
        self.assertEqual(old.st_ino, (target / "readonly").stat().st_ino)
        self.assertEqual((target / "readonly").stat().st_mode & 0o777, 0o444)

    def test_incremental_download_skips_unchanged_and_delivers_empty_directories(self):
        tree = self.host / "tree"
        (tree / "nested").mkdir(parents=True)
        (tree / "nested" / "same").write_text("same")
        (tree / "other").write_text("old")
        dest = self.root / "copy"
        dest.mkdir()
        self.run_cli("--download", "sample", "tree", dest, "--verify")
        same = dest / "tree/nested/same"
        old = same.stat()
        (tree / "nested/empty").mkdir()
        (tree / "other").write_text("new")
        result = self.run_cli("--download", "sample", "tree", dest, "--verify")
        self.assertIn("skipping 1 unchanged", result.stderr)
        self.assertTrue((dest / "tree/nested/empty").is_dir())
        self.assertEqual((dest / "tree/other").read_text(), "new")
        self.assertEqual(old.st_ino, same.stat().st_ino)
        again = self.run_cli("--download", "sample", "tree", dest)
        self.assertIn("unchanged, 0 B sent", again.stderr)
        self.assertEqual(result.stderr.split("SHA-256 verified  ")[1].splitlines()[0],
                         again.stderr.split("SHA-256 verified  ")[1].splitlines()[0])

    def test_disappearing_empty_directory_never_gets_a_verified_receipt(self):
        tree = self.root / "tree"
        (tree / "empty").mkdir(parents=True)
        (tree / "data").write_text("changed")
        (self.host / "simulate").write_text(
            "import pathlib\n"
            "(pathlib.Path(os.environ['TEST_REMOTE']).parent / 'tree/empty').rmdir()\n"
        )
        result = self.run_cli("--upload", "sample", tree, ".", "--verify", rc=1)
        self.assertNotIn("SHA-256 verified", result.stderr)
        self.assertFalse((self.host / "tree").exists())
        self.assertFalse((self.root / "fallback").exists())

    def test_veto_leaves_destination_unchanged(self):
        folder = self.root / "tree"
        folder.mkdir()
        (folder / "file").write_text("new")
        (folder / "other").write_text("also")
        dest = self.host / "tree"
        dest.mkdir()
        (dest / "file").write_text("old")
        (dest / "other").symlink_to(dest / "file")
        blocked = self.run_cli("--upload", "sample", folder, ".", rc=1)
        self.assertIn("Refusing to replace a symbolic link", blocked.stderr)
        self.assertEqual((dest / "file").read_text(), "old")
        self.assertTrue((dest / "other").is_symlink())
        (dest / "other").unlink()
        (dest / "file").unlink()
        (dest / "file").mkdir()
        (dest / "file" / "child").write_text("stay")
        conflict = self.run_cli("--upload", "sample", folder, ".", rc=1)
        self.assertIn("Destination type conflict", conflict.stderr)
        self.assertEqual((dest / "file" / "child").read_text(), "stay")
        shutil.rmtree(dest / "file")
        (dest / "file").write_text("kept")
        (dest / "file").chmod(0o400)
        denied = self.run_cli("--upload", "sample", folder, ".", rc=1)
        self.assertIn("not writable", denied.stderr)
        self.assertEqual((dest / "file").read_text(), "kept")
        (dest / "file").chmod(0o600)
        atomic = self.run_cli("--upload", "sample", folder, ".", "--atomic", rc=1)
        self.assertIn("Cannot atomically merge a nonempty directory", atomic.stderr)
        self.assertEqual((dest / "file").read_text(), "kept")
        self.assertFalse((self.root / "fallback").exists())


if __name__ == "__main__":
    unittest.main()
