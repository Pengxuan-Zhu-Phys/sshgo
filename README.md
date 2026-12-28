# sshgo

SSH connection picker, file transfers and download speed tests for macOS, Ubuntu and Debian. It uses your existing OpenSSH configuration and SSH keys. Use OpenSSH 8.9 or newer. File transfers automatically use streaming or fall back to SFTP when streaming is unavailable.

## Install

The Debian package can be built on macOS, Ubuntu or Debian with Python 3:

```sh
./scripts/build-deb.sh
sudo apt install ./dist/sshgo_1.0.6_all.deb
```

Run the `apt install` command on an Ubuntu or Debian machine. A Homebrew tap and a signed APT repository can be prepared as described below; they are not automatically published.

Configure hosts in `~/.ssh/config`. No user SSH configuration, keys or passwords are included in the project or package.

```sshconfig
Host example
  HostName server.example.com
  User your_username
```

Each explicit alias gets its own entry in the picker and `--list`. For example, `Host lab work` lists both `lab` and `work`, even if they connect to the same endpoint.

Include-aware listing uses those same aliases, including names brought in by `Include`. A piped `sshgo --list` prints one alias per line in config order. Relative include paths are resolved from `~/.ssh`, and nested includes keep that same directory. `Host * !other` does not list the negated name, and `Host lab` does not list `secretlab`. Recent hosts change the order of the interactive picker only. A piped `--list` and a bare numeric `sshgo N` stay in config order.

```sh
sshgo                         # Pick a server
sshgo --list                  # List servers
sshgo example                 # Connect
sshgo show example            # Show connection settings and default directories
sshgo doctor example          # Diagnose a connection without prompting
sshgo session example         # Open or resume the remote tmux session named work
sshgo session example list    # List remote tmux sessions
sshgo example --screen list    # List remote tmux sessions
sshgo forget example          # Delete the saved password for that endpoint
sshgo tunnel example 8888     # Forward remote port 8888 to local port 8888
sshgo tunnel example 5432 15432 db.internal  # Forward a remote host and port
sshgo setup example remote-root /scratch/your_username/tools
sshgo setup example upload-dir /scratch/your_username/incoming
sshgo setup example warpify --dry-run
sshgo --download example /remote/file ~/Downloads/
sshgo --upload example ./file /remote/directory/
sshgo --speed example         # Download 10 MiB of test data
sshgo --speed example 100     # Change the test size in MiB
sshgo export ./sshgo.yaml     # Save SSH config and per-host directories
sshgo import ./sshgo.yaml     # Restore them on this machine
sshgo --version               # Show the installed version
sshgo --help
```

`sshgo show HOST` displays selected settings resolved by OpenSSH, such as the hostname, user, port, jump host and identity file paths. Identity files are listed only when the path exists and is not a directory. `ProxyJump none` is omitted. It also displays SSHGo's saved `RemoteRoot` and `UploadDir`. It does not display passwords, key contents, `ProxyCommand`, or arbitrary configured commands. To connect to an alias that shares a command name, put `--` before the alias, as in `sshgo -- session`.

## File transfers

Upload and download files or folders with the same commands. Quote paths containing spaces or shell metacharacters. Downloads default to the current local directory.

```sh
sshgo --upload example ./inputs
sshgo --download example /scratch/run-42/results.json
sshgo --upload example ./inputs/. /scratch/run-42/
```

SSHGo sends the directory tree over one SSH connection. Each block is sampled to skip compression when it saves little space. The receiver rereads the staged files and checks SHA-256 before publishing anything. The printed digest covers the file contents or, for a directory, the relative names, empty directories and file digests.

An existing destination directory receives the source under its original name. Use `dir/.` or `.` to copy just the contents. A new destination path sets the name explicitly. A trailing slash on the destination requires an existing directory. Files and new directories are published with one rename. When merging into an existing directory, SSHGo checks the whole tree for conflicts first, then replaces entries individually. Unrelated files remain. SSHGo refuses to overwrite a target without write access. Replacements keep the more restrictive permission bits of the source and destination. A failure during the merge can leave some entries updated.

Streaming requires Python 3.9+ locally and a remote account that can run `python3` 3.9+ over SSH. No remote installation is needed. Leave room for a staged copy. Streaming accepts regular files and directories, including hidden entries. It rejects symbolic links and special files before SSH starts when the source is local, and it does not preserve owners, timestamps or extended attributes. Progress is printed on stderr and is not part of the transferred bytes or the `sshgo-ok` receipt. SSHGo hashes new files as it sends them. It compares SHA-256 before sending only when a file at the same relative path already has the same size. Matching files stay in place, including read-only files. A changed read-only file blocks the merge.

The receiver checks that the stream contains exactly the requested entries, including empty directories. It stops before publishing if two names would collide on the destination filesystem. For example, a directory containing both `A.txt` and `a.txt` needs a case-sensitive destination.

If the helper or Python is unavailable or OpenSSH reports an SFTP-only account before transfer, SSHGo announces a fallback to SFTP. This uses `scp -r`, which follows symbolic links and can overwrite files without staging or a SHA-256 check. Authentication failures, interrupted transfers and checksum errors never trigger a retry. If the connection drops after a remote rename but before confirmation, check the destination before retrying.

### Optional transfer requirements

Use these options only when you need a specific guarantee. Any of them disables SFTP fallback. Use `--` before a path that looks like an option.

| Option | Behavior |
| --- | --- |
| `--archive` | Force compression on every block. |
| `--verify` | Fail if the transfer cannot be verified with SHA-256. |
| `--atomic` | Require one rename. Refuse to merge into a nonempty directory. |

Use `sshgo setup HOST upload-dir DIR` to save an existing absolute directory on the remote host. SSHGo checks that the directory is writable and rejects a symbolic link even with a trailing slash. A failed check leaves the saved path unchanged. `sshgo --upload HOST LOCAL` uses that directory if set and otherwise uses the remote home. An explicit `REMOTE` argument takes precedence. Run `sshgo setup HOST upload-dir` to view the setting or append `--clear` to remove it.

If you already have a shell function or alias named `sshgo`, it may take precedence over the installed executable. Remove that existing definition or call the executable by its installed path when migrating.

### Reusing connections

`sshgo show HOST` reports the effective OpenSSH `ControlMaster`, `ControlPersist` and, when configured, `ControlPath`. These are settings. To check a running master use `ssh -O check HOST`.

For repeated commands or transfers, opt in per alias in your own `~/.ssh/config`. Keep the socket in a private directory such as `~/.ssh` with mode 700. Use a separate path for aliases with different authentication or routing policies.

```sshconfig
Host example
  ControlMaster auto
  ControlPath ~/.ssh/sshgo-%n-%C
  ControlPersist 60s
```

Subsequent sessions can use the existing authenticated connection until the idle timeout. Use `ssh -O exit example` to close it. SSHGo leaves these settings to OpenSSH. The fresh connection probe in `doctor` and the dedicated tunnel disable connection sharing.

## Passwords and host keys

Run `sshgo HOST` to log in. If a verified host asks for an SSH password, SSHGo tries its saved password once. With a terminal available, you can enter a password when no saved password works. SSHGo saves the new password only after OpenSSH confirms password authentication. It uses macOS Keychain or Linux Secret Service through `secret-tool` (package `libsecret-tools`). Without a Linux keyring, OpenSSH handles passwords interactively.

For a standard `ProxyJump` route, SSHGo applies this behavior to each jump host and the destination separately. Each record uses the SSH user, hostname, and port. Existing keyring entries with matching addresses are reused. One-time codes and private-key passphrases remain interactive. A keyboard-interactive password is not written to the keyring. If a saved password is rejected, the next prompt says so. Custom `ProxyCommand` programs handle their own authentication.

`sshgo forget HOST` deletes only that endpoint's sshgo keyring item. It does not open an SSH connection. Pass `--yes` when there is no terminal. Aliases with the same user, hostname, and port share the item. A keyring failure is reported as a failure, not as an empty item.

Use `sshgo --manual HOST` for a connection without reading or saving passwords in the keyring. The same option works before transfer and tunnel commands. Use `sshgo --manual doctor HOST` to skip the keyring check entirely. OpenSSH prompts to verify new host keys before password authentication.

The optional speed test uses `pv` and measures remote-to-local SSH throughput without writing the test data to disk. A test only succeeds if the requested byte count arrives. Measurements include SSH transport overhead.

## Connection diagnostics and port forwarding

`sshgo doctor HOST` resolves the OpenSSH configuration and tests a fresh connection. A direct host runs `true`. It checks connectivity, verifies the server host key, and attempts non-interactive authentication. It does not use a saved password or update host trust. A `ProxyJump` route is probed hop by hop with `StrictHostKeyChecking=yes`, `UpdateHostKeys=no`, and `CheckHostIP=no`. SSHGo skips the probe if it detects a user `ProxyCommand`. After an authentication failure it can report whether a saved password exists by checking item metadata. This optional hint requires `gdbus` on Linux.

`sshgo tunnel HOST REMOTE_PORT [LOCAL_PORT] [REMOTE_HOST]` forwards `REMOTE_HOST:REMOTE_PORT` to `127.0.0.1:LOCAL_PORT`. The local port defaults to the remote port, and the tunnel remote host defaults to `127.0.0.1`. The remote host may be a hostname, an IPv4 address, or a bracketed IPv6 address. When OpenSSH sets up the local listener, SSHGo prints `127.0.0.1:<local> -> <remote host>:<remote port> is open`. This confirms the local bind only. SSHGo makes no test connections to the remote service. For example, `sshgo tunnel thread 5432 15432 db.internal` forwards the database port, and `sshgo tunnel thread 8888 8889` forwards the server's own port 8888. The tunnel runs in the foreground. Press Ctrl+C to stop it. Use `sshgo --manual tunnel HOST REMOTE_PORT` to leave authentication to OpenSSH.

## Resume a remote session

`sshgo session HOST [NAME]` creates a named tmux session or attaches to it if it exists. The name defaults to `work`. The actions are `list`, `new`, `resume`, and `detach`. `sshgo session HOST list` only lists sessions; it does not create a session named `list`. For example, run `sshgo session example analysis`, detach with the default tmux keys Ctrl+B then d, and run the same command to return to your work. The remote host must have `tmux` on its SSH command PATH.

`sshgo HOST --screen` opens the same `work` session. Pass a name to open or resume a different session, or use an action:

```sh
sshgo example --screen analysis        # Open or resume analysis
sshgo example --screen new             # Start a new session named w01, w02, and so on
sshgo example --screen new analysis    # Start a new session with an explicit name
sshgo example --screen list            # List sessions on the remote node
sshgo example --screen resume analysis # Attach only if analysis exists
sshgo example --screen detach analysis # Disconnect clients and keep the session running
sshgo --screen --help
```

`new` uses the first available name in the `w01`, `w02`, … sequence. Pass a name to `new` to choose it yourself. If that name already exists, use `resume` to attach to it. The list shows the session name, attachment status, age since creation, and window count.

To leave a session running from inside it, press Ctrl+B then d. To finish it after your work is done, run `exit` in its last shell. Sessions stay on the node where you started them. Reconnect to that node after a network interruption.

## Prepare remote tools on project or scratch storage

Save a default directory once per SSH alias. Choose an existing absolute path on the remote host outside its home directory. The remote host needs Python 3.6 or later.

```sh
sshgo setup example remote-root /scratch/your_username/tools
sshgo setup example remote-root                   # Print the saved path
sshgo show example                                # Show the saved path and SSH settings
sshgo setup example warpify --dry-run             # Preview using the saved path
sshgo setup example warpify
sshgo setup example vscode-server
sshgo setup example vscode-server /project/other/tools --dry-run
```

SSHGo saves these settings locally under `${XDG_CONFIG_HOME:-$HOME/.config}/sshgo/hosts/`. `sshgo setup HOST remote-root DIR` only saves the default locally. An explicit path passed to a tool setup takes precedence for that invocation.

Use `sshgo COMMAND --help` for command-specific usage, for example `sshgo doctor --help` or `sshgo --download --help`. For details on a setup action, use `sshgo setup HOST ACTION --help`.

Shell completion uses Include-aware listing. It offers the same aliases as a piped `sshgo --list`, including names brought in by `Include`, and it does not open an SSH connection. Put `src/_sshgo` on `fpath`, or install the Debian or Homebrew package so zsh loads it.

- **Warp SSH extension** uses a stable Warp client. SSHGo links the remote `~/.warp` to `REMOTE_ROOT/warpify`, and Warp installs the matching SSH extension the next time you connect from Warp and accept the prompt. If `~/.warp` already exists at a different location, SSHGo stops so you can review the existing files. Use storage that allows running binaries and creating Unix sockets, and check the [Warp SSH requirements](https://docs.warp.dev/terminal/warpify/ssh).
- **VS Code Server** uses the Remote-SSH extension. SSHGo prepares `REMOTE_ROOT/vscode-server` and prints a `remote.SSH.serverInstallPath` entry. Merge it into your local VS Code User Settings JSON, then connect using the same SSH alias. VS Code installs the matching server on connect.

If a host alias is named `setup`, connect with `sshgo -- setup`.

## Move configuration to another machine

Run `sshgo export ./sshgo.yaml`, transfer the file privately, then run `sshgo import ./sshgo.yaml` on the new machine. These commands require local Python 3 with PyYAML. On Debian or Ubuntu, install `python3-yaml`. On macOS, install PyYAML in the Python environment used by `sshgo`, such as an active virtual environment.

The YAML contains `~/.ssh/config` and SSHGo's per-alias `remote-root` and `upload-dir` settings. Private keys, passwords in the system keyring, and `known_hosts` are separate. Treat the export as private because it contains SSH configuration text, including any sensitive values entered directly in that file. `Include` files need to be migrated separately.

Export requires a new filename. Import accepts identical local files and stops on conflicts before writing configuration. Use a YAML backup you trust, since the restored OpenSSH configuration will be used for future connections.

## Prepare a Homebrew tap

After creating the matching GitHub tag, download its source archive from `https://github.com/Pengxuan-Zhu-Phys/sshgo/archive/refs/tags/v1.0.4.tar.gz`. Then render a formula using the exact downloaded archive:

```sh
python3 scripts/render-homebrew-formula.py 1.0.4 sshgo-1.0.4.tar.gz --output /path/to/homebrew-tap/Formula/sshgo.rb
```

Review and publish the formula in your tap. Once published, users can install it with `brew install Pengxuan-Zhu-Phys/tap/sshgo` if the tap repository is named `homebrew-tap`. The renderer embeds the archive's SHA-256; use the archive downloaded from the tag, not a locally generated substitute.

## Prepare a signed APT repository

On Debian or Ubuntu, install `apt-utils`, `dpkg-dev`, `gnupg`, `gzip` and Python 3. Use an existing signing key managed outside this repository:

```sh
./scripts/build-deb.sh
./scripts/build-apt-repo.sh dist/apt-repo YOUR_KEY_FINGERPRINT dist/sshgo_1.0.6_all.deb
```

The output path must not already exist. The generated snapshot includes `Packages`, `Release`, `InRelease`, `Release.gpg`, the public key, and the package. Multiple `.deb` arguments preserve multiple package versions in a snapshot. Publish this directory to an HTTPS static host such as GitHub Pages. Configure clients with the verified public key using APT's `signed-by` option; never commit a private signing key. Repository creation, key management, hosting, and deployment are not performed by the build script.

After publishing, a Debian or Ubuntu user can configure the source as follows, replacing the placeholder URL. Verify the key fingerprint through a separate trusted channel before installing the key:

```sh
APT_REPO_URL="https://YOUR_APT_HOST"
curl -fsSL "$APT_REPO_URL/sshgo-archive-key.asc" -o /tmp/sshgo-archive-key.asc
gpg --show-keys --fingerprint /tmp/sshgo-archive-key.asc
sudo install -d -m 755 /etc/apt/keyrings
sudo install -m 644 /tmp/sshgo-archive-key.asc /etc/apt/keyrings/sshgo.asc
printf 'deb [signed-by=/etc/apt/keyrings/sshgo.asc] %s stable main\n' "$APT_REPO_URL" | sudo tee /etc/apt/sources.list.d/sshgo.list
sudo apt update
sudo apt install sshgo
```

The prepared repository publishes indices for amd64 and arm64 clients and contains architecture-independent packages.

## License

MIT. See [LICENSE](LICENSE).
