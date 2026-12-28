# Changelog

## 1.0.6 — 2026-12-28

### Authentication and jump hosts

- Fix password saving after a successful login on Ubuntu 24.04 and other systems where OpenSSH logs the process ID without the binary name.
- Add `sshgo forget HOST` to remove the password saved for a specific user, hostname and port. Report keyring errors separately from missing entries.
- If a server rejects a saved password, explain why SSHGo is prompting again. Keep keyboard-interactive responses out of the keyring.
- Resolve explicit ports and nested `ProxyJump` routes consistently for login and diagnostics. `sshgo doctor` checks each hop without using saved passwords, changing host trust or running a custom `ProxyCommand`. Use `sshgo --manual doctor HOST` to skip all keyring access.

### File transfers

- Skip unchanged files on repeated uploads and downloads when the relative path, size and SHA-256 match. Leave matching read-only files in place and hash new files as they stream. Send progress to stderr.
- Verify the requested paths, types and sizes, including empty directories, before moving files into place. Reject names that collide on the destination filesystem.
- Reject symlinks in local upload sources before connecting. Allow SFTP fallback only if streaming is unavailable before data transfer begins. The `--archive`, `--verify` and `--atomic` options each disable fallback.
- Check that the remote `upload-dir` is writable before saving it. Reject symlinks even with a trailing slash and preserve the previous setting if validation fails.

### Host selection, sessions and tunnels

- List aliases from `Include` files and support quoted names and `Host =name`. Show recent hosts first in the interactive picker while keeping piped `sshgo --list` and `sshgo N` in config order. Add zsh completion without opening an SSH connection.
- Refresh dynamic `Match` settings. Expand `~` in identity paths and omit missing identity files and `ProxyJump none` from `sshgo show`.
- Add `list`, `new`, `resume` and `detach` to `sshgo session`. Listing sessions leaves tmux unchanged.
- Allow an optional remote host in `sshgo tunnel`. Report readiness once OpenSSH binds the local port, without probing the remote service. Stop the SSH process on Ctrl+C.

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
