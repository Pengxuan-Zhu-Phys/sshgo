# Changelog

## Unreleased
- Save passwords after confirmed logins on OpenSSH clients that report the process ID without a binary name, including Ubuntu 24.04.
- Check incremental transfers against the requested paths, sizes and types, including empty directories. Reject filename collisions before publishing. Skip unchanged read-only files and hash new files while sending.
- Announce tunnels after OpenSSH binds the local port. Avoid probe connections and clean up the SSH child on interruption.
- Resolve jump hosts and explicit ports consistently for login and diagnostics. Skip keyring access in `--manual doctor` and refresh dynamic host settings.
- Handle quoted aliases, `Host =name`, home-relative identity files and upload directory symlinks with trailing slashes.

## 1.0.6 — 2026-12-28
- List explicit aliases from `Include` files. A piped `sshgo --list` stays in config order. Recent hosts reorder only the interactive picker, and shell completion uses that listing without opening SSH.
- Skip unchanged files on a repeated directory transfer when the relative path, size, and SHA-256 match. Keep progress on stderr. Reject an upload that contains a symbolic link before SSH starts. Fall back to SFTP only when streaming is unavailable before any payload and `--archive`, `--verify`, and `--atomic` are not set.
- Probe `ProxyJump` from `sshgo doctor` hop by hop without executing a user `ProxyCommand`, without updating host trust, and without using a saved password.
- Add `list`, `new`, `resume`, and `detach` to `sshgo session`. `list` does not create a tmux session.
- Add `sshgo forget HOST` to delete only that endpoint's saved password. Report a keyring failure instead of saying nothing was stored. Label a rejected saved password, and do not store keyboard-interactive input.
- Accept an optional remote host on `sshgo tunnel` and print a ready line only after local loopback accepts a connection.
- Check `upload-dir` on the remote before saving it, and leave the saved path unchanged when the check fails.
- Omit identity files that are not on disk from `sshgo show`, and omit `ProxyJump none`.

## 1.0.5 — 2026-12-27
- Automatically stream uploads and downloads over one SSH connection with adaptive compression, SHA-256 verification and staged delivery. Merge existing folders entry by entry. Fall back to SFTP if streaming support is unavailable before transfer.
- Keep the usual upload and download syntax. Use `--archive` to force compression, `--verify` to require verification or `--atomic` to require a single rename. These options disable fallback.
- Show effective OpenSSH connection sharing settings with `sshgo show HOST`.

## 1.0.4 — 2026-11-21
- Save verified SSH passwords automatically and reuse the keyring independently for each ProxyJump hop.
- Use `--manual` to bypass the keyring. The previous password-management flags and `setup HOST password-from` are removed.
- Set a default upload directory for each host with `sshgo setup HOST upload-dir DIR`.

## 1.0.3 — 2026-11-09
- Add `sshgo doctor HOST` to diagnose direct SSH connections without prompting or changing host trust.
- Add `sshgo tunnel HOST REMOTE_PORT [LOCAL_PORT]` to forward a remote service to local loopback.
- Add `sshgo session HOST [NAME]` to open or resume a remote tmux session.
- Add `sshgo HOST --screen` with automatic `w01`-style or explicit session names, resume and detach, and a list with status, age and window count.
- Add `sshgo setup` to prepare Warp and VS Code Server storage outside the remote home directory.
- Show or save the default tool directory per SSH alias with `sshgo setup HOST remote-root [REMOTE_ROOT]`.
- Add dedicated help for each command and each remote setup action.
- Export and restore local SSH configuration and per-alias remote roots with a private YAML file.
- Reuse an existing keyring password on a verified two-hop connection with `sshgo setup HOST password-from SOURCE`.

## 1.0.2 — 2026-11-09
- List each explicit alias on a `Host` line as a separate connection.

## 1.0.1 — 2026-11-09
- Add `sshgo show HOST` for connection settings and `sshgo --version` for the installed version.
- Add `--no-keyring` for individual connections, transfers and speed tests.
- Report invalid command arguments and preserve OpenSSH configuration errors.
- Fail speed tests if the received byte count differs from the requested size.

## 1.0.0 — 2026-11-03
- License the project under the MIT License.

- Support macOS Keychain and Linux Secret Service through one portable executable.
- Prepare Homebrew formula rendering and signed APT repository generation.
- Add the SSH server picker and file uploads and downloads.
- Add a download speed test and optional password storage.
- Add a portable Debian package builder.
