# Quick SSH connections for zsh. Passwords can be stored in the platform keyring.
# UI uses stderr except for command results.
_sshgo_ui() {
  local fd="$1" kind="$2"
  shift 2
  local accent='' bold='' muted='' green='' red='' reset=''
  if [[ -t "$fd" && "${TERM-}" != dumb && -z "${NO_COLOR+x}" ]]; then
    accent=$'\e[36m' bold=$'\e[1m' muted=$'\e[2m'
    green=$'\e[32m' red=$'\e[31m' reset=$'\e[0m'
  fi
  case "$kind" in
    header)
      printf '\n  %s%sSSHGO%s  %s%s%s\n\n' "$bold" "$accent" "$reset" "$muted" "$1" "$reset" >&$fd ;;
    section)
      printf '  %s%s%s\n' "$bold" "$1" "$reset" >&$fd ;;
    command)
      local -i width=${COLUMNS:-80} label_width=34
      (( width > 0 )) || width=80
      (( ${#1} <= label_width )) || label_width=${#1}
      if (( 6 + label_width + ${#2} <= width )); then
        printf '    %s%-34s%s  %s\n' "$accent" "$1" "$reset" "$2" >&$fd
      else
        printf '    %s%s%s\n      %s\n' "$accent" "$1" "$reset" "$2" >&$fd
      fi ;;
    text)
      printf '  %s\n' "$1" >&$fd ;;
    host)
      if (( ${COLUMNS:-80} >= 100 )); then
        printf '  %s%2d%s  %s%-14s%s %s%s%s\n' "$accent" "$1" "$reset" "$bold" "$2" "$reset" "$muted" "$3" "$reset" >&$fd
      else
        printf '  %s%2d%s  %s%s%s\n      %s%s%s\n' "$accent" "$1" "$reset" "$bold" "$2" "$reset" "$muted" "$3" "$reset" >&$fd
      fi ;;
    field)
      printf '  %s%-10s%s %s\n' "$muted" "$1" "$reset" "$2" >&$fd ;;
    hint)
      printf '  %s%s%s\n' "$muted" "$1" "$reset" >&$fd ;;
    prompt)
      printf '\n  %s\n  %s›%s ' "$1" "$accent" "$reset" >&$fd ;;
    info)
      printf '  %s›%s %s\n' "$accent" "$reset" "$1" >&$fd ;;
    success)
      printf '  %s✓%s %s\n' "$green" "$reset" "$1" >&$fd ;;
    error)
      printf '  %s!%s %s\n' "$red" "$reset" "$1" >&$fd ;;
    blank) printf '\n' >&$fd ;;
  esac
}

_sshgo_command_help() {
  local topic="$1" usage="$2" title detail example='' example_hint=''
  local -a details
  case "$topic" in
    list)
      title='Saved connections'
      details=('List explicit host aliases from ~/.ssh/config, including Include files.'
        'Print one alias per line when output is redirected.') ;;
    show)
      title='Connection settings'
      details=('Show effective SSH settings and saved per-host settings.'
        'Identity files are listed only when the path exists.'
        'HOST can be an SSH alias or a number from sshgo --list.') ;;
    manual)
      title='Manual login'
      details=('Connect with OpenSSH without reading or storing passwords in the keyring.'
        'Arguments after HOST are passed to SSH.')
      example='sshgo --manual example -v' example_hint='Connect with verbose SSH output' ;;
    doctor)
      title='Connection diagnostics'
      details=('Check reachability, host keys and non-interactive authentication.'
        'ProxyJump is probed. A custom ProxyCommand is reported and not run.')
      example='sshgo doctor example' example_hint='Check the connection' ;;
    tunnel)
      title='Port forwarding'
      details=('Forward REMOTE_HOST:REMOTE_PORT to local 127.0.0.1:LOCAL_PORT.'
        'REMOTE_HOST defaults to 127.0.0.1. LOCAL_PORT defaults to REMOTE_PORT.'
        'To set REMOTE_HOST, pass LOCAL_PORT as well. Ports range from 1 to 65535.'
        'The tunnel stays in the foreground. Press Ctrl+C to stop it.')
      example='sshgo tunnel example 5432 5432 db' example_hint='Open db:5432 on local 5432' ;;
    session)
      title='Persistent remote session'
      details=('Open, list, or resume a named tmux session on the remote host.'
        'The default action opens or resumes work.'
        'NAME uses letters, numbers, underscores or hyphens and cannot start with a dash.'
        'Requires a terminal and tmux on the remote host.'
        'Detach with Ctrl+B, then d. Reconnect with the same command.')
      example='sshgo session example analysis' example_hint='Open or resume analysis' ;;
    forget)
      title='Delete a saved password'
      details=('Delete the keyring item for the resolved user, hostname and port.'
        'Aliases that share that endpoint share the item.'
        'Pass --yes to skip the confirmation prompt.')
      example='sshgo forget example' example_hint='Delete the saved password' ;;
    screen)
      title='Persistent remote sessions'
      details=('Open or resume a remote tmux session. NAME defaults to work.'
        'Use new for the first free w01, w02, ... or pass a name.'
        'AGE measures time since creation.'
        'Requires tmux on the remote host. Reconnect to the same node.'
        'Use Ctrl+B, then d to leave the session running.'
        'When finished, run exit in the last shell to close the session.')
      example='sshgo example --screen' example_hint='Open or resume work' ;;
    setup)
      title='Remote tools and directories'
      details=('Set default directories or prepare remote tools outside the remote home.'
        'Omit REMOTE_ROOT to use the saved path. Tool setup needs remote Python 3.')
      example='sshgo setup example warpify --dry-run' example_hint='Preview Warp storage' ;;
    remote-root)
      title='Default remote tool directory'
      details=('Omit REMOTE_ROOT to show the saved path for HOST.'
        'Pass an absolute path to save it locally for that alias.'
        'Tool setup checks the path on the remote host.')
      example='sshgo setup example remote-root /scratch/alice/tools' example_hint='Save the default path' ;;
    upload-dir)
      title='Default upload directory'
      details=('Use an existing absolute directory on the remote host.'
        'The directory is checked on the remote host before the path is saved.'
        'Omit DIR to show the saved path. Use --clear to remove it.'
        'An explicit destination passed to --upload takes precedence.')
      example='sshgo setup example upload-dir /scratch/alice/incoming' example_hint='Save the upload destination' ;;
    warpify)
      title='Warp SSH extension'
      details=('Prepare REMOTE_ROOT/warpify and link the remote ~/.warp to it.'
        'Setup stops if ~/.warp is a directory or links elsewhere.'
        'Connect from stable Warp and accept its SSH extension prompt.'
        'Omit REMOTE_ROOT to use the saved path.')
      example='sshgo setup example warpify --dry-run' example_hint='Preview the directory and link' ;;
    vscode-server)
      title='VS Code Server'
      details=('Prepare REMOTE_ROOT/vscode-server and print a serverInstallPath entry.'
        'Merge it into local VS Code User Settings JSON, then use Remote-SSH.'
        'Omit REMOTE_ROOT to use the saved path.')
      example='sshgo setup example vscode-server --dry-run' example_hint='Preview the VS Code settings' ;;
    download)
      title='Download files'
      details=('Download a file or directory with automatic compression and verification.'
        'LOCAL defaults to the current directory. Existing files may be overwritten.')
      example='sshgo --download example /remote/file ./downloads/' example_hint='Download into ./downloads/' ;;
    upload)
      title='Upload files'
      details=('Upload a file or directory with automatic compression and verification.'
        'REMOTE defaults to the saved upload directory, then the remote home.'
        'Use sshgo setup HOST upload-dir DIR to set the default.'
        'Existing files may be overwritten.')
      example='sshgo --upload example ./file /remote/directory/' example_hint='Upload into a remote directory' ;;
    speed)
      title='Download speed test'
      details=('Measure SSH download throughput without saving the data.'
        'MiB defaults to 10. Use a whole number from 1 to 999999. Requires pv.')
      example='sshgo --speed example 100' example_hint='Test with 100 MiB' ;;
    export)
      title='Export SSH configuration'
      details=('Save ~/.ssh/config and per-host directory settings to a private YAML file.'
        'Requires Python 3 and PyYAML. Choose a new output file.'
        'SSH keys, saved passwords, and known_hosts stay separate.')
      example='sshgo export ./sshgo.yaml' example_hint='Create a portable backup' ;;
    import)
      title='Import SSH configuration'
      details=('Restore SSH config and directory settings from a trusted SSHGo YAML file.'
        'Requires Python 3 and PyYAML. Conflicting local files stop the import.')
      example='sshgo import ./sshgo.yaml' example_hint='Restore configuration on this machine' ;;
    version)
      title='Version'
      details=('Print the installed SSHGo version.') ;;
  esac
  printf 'Usage: %s\n' "$usage"
  _sshgo_ui 1 header "$title"
  for detail in "${details[@]}"; do _sshgo_ui 1 text "$detail"; done
  _sshgo_ui 1 blank
  if [[ "$topic" == setup || "$topic" == screen || "$topic" == session ]]; then
    _sshgo_ui 1 section 'ACTIONS'
    if [[ "$topic" == setup ]]; then
      _sshgo_ui 1 command 'remote-root [DIR]' 'Show or save the default tool path'
      _sshgo_ui 1 command 'upload-dir [DIR|--clear]' 'Manage the default upload directory'
      _sshgo_ui 1 command 'warpify [DIR]' 'Prepare storage for Warp'
      _sshgo_ui 1 command 'vscode-server [DIR]' 'Prepare storage for VS Code Server'
    else
      _sshgo_ui 1 command 'new [NAME]' 'Start a new session, e.g. w01'
      _sshgo_ui 1 command 'list' 'Show status, age and window count'
      _sshgo_ui 1 command 'resume [NAME]' 'Attach to an existing session'
      _sshgo_ui 1 command 'detach [NAME]' 'Detach clients, keep tasks running'
    fi
    _sshgo_ui 1 blank
  fi
  _sshgo_ui 1 section 'OPTIONS'
  _sshgo_ui 1 command '-h, --help' 'Show this message and exit.'
  case "$topic" in
    upload|download)
      _sshgo_ui 1 command '--archive' 'Force compression on every block'
      _sshgo_ui 1 command '--verify' 'Fail if SHA-256 verification is unavailable'
      _sshgo_ui 1 command '--atomic' 'Require one rename and reject nonempty directory merges'
      _sshgo_ui 1 hint 'By default, files are replaced individually when merging directories.'
      _sshgo_ui 1 hint 'Streaming needs Python 3.9+ on both ends and regular files or directories.'
      _sshgo_ui 1 hint 'Any option above disables SFTP fallback. Use -- before literal option names.' ;;
    setup|warpify|vscode-server)
      _sshgo_ui 1 command '--dry-run' 'Preview changes without creating files' ;;
  esac
  case "$topic" in
    tunnel|session|screen|setup|warpify|vscode-server|download|upload|speed)
      _sshgo_ui 1 command '--manual' 'Skip the keyring (before command)' ;;
    forget)
      _sshgo_ui 1 command '--yes' 'Delete without a confirmation prompt' ;;
  esac
  if [[ -n "$example" ]]; then
    _sshgo_ui 1 blank
    _sshgo_ui 1 section 'EXAMPLES'
    _sshgo_ui 1 command "$example" "$example_hint"
  fi
  if [[ "$topic" == setup ]]; then
    _sshgo_ui 1 blank
    _sshgo_ui 1 hint 'Action help: sshgo setup HOST ACTION --help'
  fi
  _sshgo_ui 1 blank
}

_sshgo_libdir() {
  local libdir="${SSHGO_LIBDIR-}"
  if [[ -z "$libdir" ]]; then
    local source_file="${(%):-%x}"
    libdir="${source_file:A:h}"
  fi
  printf '%s\n' "$libdir"
}

_sshgo_config_home() {
  local config_home="${XDG_CONFIG_HOME-}"
  [[ "$config_home" == /* ]] || config_home="$HOME/.config"
  printf '%s/sshgo\n' "$config_home"
}

_sshgo_ssh_bin() {
  printf '%s\n' "${SSHGO_SSH_BIN:-/usr/bin/ssh}"
}

_sshgo_load_aliases() {
  alias_status=0
  alias_error=''
  hosts=()
  if ! command -v python3 >/dev/null 2>&1; then
    alias_status=2
    alias_error='Python 3 is required to read SSH configuration'
    return
  fi
  local helper errfile output rc
  helper="$(_sshgo_libdir)/sshgo-hosts.py"
  errfile=$(command mktemp) || {
    alias_status=2
    alias_error='could not create a temporary file'
    return
  }
  output=$(command python3 -I "$helper" aliases 2>"$errfile")
  rc=$?
  alias_error=$(<"$errfile")
  command rm -f -- "$errfile"
  alias_error="${alias_error%%$'\n'*}"
  # (@f) turns an empty command substitution into one empty field.
  if [[ -n "$output" ]]; then
    hosts=("${(@f)output}")
    hosts=("${hosts[@]:#}")
  fi
  alias_status=$rc
}

_sshgo_alias_failure() {
  local reason="${alias_error:-unreadable file}"
  case "$alias_status" in
    3)
      printf '%s\n' 'No SSH config at ~/.ssh/config.' 'Add a Host entry, then run sshgo.' >&2
      return 1 ;;
    0)
      printf '%s\n' 'No explicit host aliases to list.' \
        'Wildcard Host lines and Include files that add no alias are not servers.' >&2
      return 1 ;;
    *)
      printf '%s\n' "Could not read SSH configuration: ${reason}." \
        'Host aliases were not listed. This is not an empty server list.' >&2
      return 2 ;;
  esac
}

_sshgo_recent_path() {
  printf '%s/recent\n' "$(_sshgo_config_home)"
}

_sshgo_recent() {
  # `path` is tied to PATH in zsh. A local with that name would hide mkdir.
  local recent_file="$(_sshgo_recent_path)" line
  if [[ -L "$recent_file" || -L "${recent_file:h}" ]]; then
    printf '%s\n' "Refusing to use a symlink for recent hosts: $recent_file" >&2
    return 1
  fi
  [[ -f "$recent_file" ]] || return 0
  while IFS= read -r line; do
    [[ -n "$line" ]] && printf '%s\n' "$line"
  done < "$recent_file"
}

_sshgo_remember() {
  # `path` is tied to PATH in zsh. A local with that name would hide mkdir.
  local target="$1" recent_file line found=0
  local -a kept
  for line in "${hosts[@]}"; do
    [[ "$line" == "$target" ]] && found=1
  done
  (( found )) || return 0
  recent_file="$(_sshgo_recent_path)"
  if [[ -L "$recent_file" || -L "${recent_file:h}" ]]; then
    printf '%s\n' "Refusing to use a symlink for recent hosts: $recent_file" >&2
    return 1
  fi
  kept=("$target")
  if [[ -f "$recent_file" ]]; then
    while IFS= read -r line; do
      [[ -n "$line" && "$line" != "$target" ]] && kept+=("$line")
    done < "$recent_file"
  fi
  (( ${#kept[@]} <= 8 )) || kept=("${kept[@]:0:8}")
  umask 077
  command mkdir -p -- "${recent_file:h}" || return 1
  local temporary
  temporary=$(command mktemp "${recent_file:h}/.recent.XXXXXXXX") || return 1
  {
    local item
    for item in "${kept[@]}"; do printf '%s\n' "$item"; done
  } > "$temporary" && command mv -f -- "$temporary" "$recent_file" && command chmod 600 "$recent_file"
  local rc=$?
  command rm -f -- "$temporary" 2>/dev/null
  return $rc
}

_sshgo_screen_order() {
  display=()
  local -A used
  local recent_line host
  local -a recent_lines
  recent_lines=("${(@f)$(_sshgo_recent 2>/dev/null)}")
  for recent_line in "${recent_lines[@]}"; do
    [[ -n "$recent_line" ]] || continue
    for host in "${hosts[@]}"; do
      if [[ "$host" == "$recent_line" && -z "${used[$host]}" ]]; then
        display+=("$host")
        used[$host]=1
      fi
    done
  done
  for host in "${hosts[@]}"; do
    [[ -n "${used[$host]}" ]] || display+=("$host")
  done
}

_sshgo_hosts() {
  local fd="$1" mark="$2"
  shift 2
  local host endpoint user hostname port prefix i=1
  local -A seen_user seen_host seen_port
  local helper table row alias
  helper="$(_sshgo_libdir)/sshgo-hosts.py"
  if command -v python3 >/dev/null 2>&1 && [[ -r "$helper" ]]; then
    table=$(command python3 -I "$helper" endpoints 2>/dev/null) || table=''
    while IFS=$'\t' read -r alias user hostname port; do
      [[ -n "$alias" ]] || continue
      seen_user[$alias]=$user
      seen_host[$alias]=$hostname
      seen_port[$alias]=$port
    done <<< "$table"
  fi
  local -A recent_set
  if (( mark )); then
    local recent_line
    local -a recent_lines
    recent_lines=("${(@f)$(_sshgo_recent 2>/dev/null)}")
    for recent_line in "${recent_lines[@]}"; do
      [[ -n "$recent_line" ]] && recent_set[$recent_line]=1
    done
  fi
  _sshgo_ui "$fd" header "$# saved connections"
  for host in "$@"; do
    user="${seen_user[$host]-}"
    hostname="${seen_host[$host]-}"
    port="${seen_port[$host]-}"
    if [[ -n "$user" && -n "$hostname" ]]; then
      endpoint="${user}@${hostname}"
      if [[ -n "$port" && "$port" != 22 ]]; then
        endpoint+="  ·  port $port"
      fi
    else
      endpoint='Configuration unavailable'
    fi
    prefix=''
    if (( mark )) && [[ -n "${recent_set[$host]-}" ]]; then
      prefix='recent · '
    fi
    _sshgo_ui "$fd" host "$i" "$host" "${prefix}${endpoint}"
    (( i += 1 ))
  done
}

_sshgo_doctor() {
  local target="$1" endpoint="$2" config="$3" diagnostic proxyjump proxycommand
  local -i rc=1
  local ssh_bin helper
  _sshgo_ui 1 header 'SSH connection check'
  _sshgo_ui 1 field 'Host' "$target"
  _sshgo_ui 1 field 'Endpoint' "$endpoint"
  _sshgo_ui 1 success 'OpenSSH resolved the configuration.'

  proxyjump=$(_sshgo_config_value "$config" proxyjump)
  proxycommand=$(_sshgo_config_value "$config" proxycommand)
  if [[ -n "$proxycommand" && "${proxycommand:l}" != none ]]; then
    printf '%s\n' "Connection probe skipped because $target uses ProxyCommand." \
      'A ProxyCommand performs its own authentication and host trust, so sshgo does not run it.' >&2
    return 1
  fi

  ssh_bin=$(_sshgo_ssh_bin)
  helper="$(_sshgo_libdir)/sshgo-hosts.py"
  if [[ -n "$proxyjump" && "${proxyjump:l}" != none ]]; then
    local hostname port
    hostname=$(_sshgo_config_value "$config" hostname)
    port=$(_sshgo_config_value "$config" port)
    diagnostic=$(command python3 -I "$helper" probe-jump \
      --target "$target" --hostname "$hostname" --port "$port" --jump "$proxyjump" \
      2>&1 >/dev/null)
    rc=$?
    if (( rc == 124 )); then
      printf '%s\n' 'The SSH probe timed out (20s) through ProxyJump.' >&2
      return 1
    fi
    if (( rc == 3 )); then
      printf '%s\n' "Connection probe skipped because $target uses ProxyCommand." \
        'A ProxyCommand performs its own authentication and host trust, so sshgo does not run it.' >&2
      return 1
    fi
    if (( rc == 0 )); then
      _sshgo_ui 1 success 'Connected, verified the host key, and authenticated without a password prompt.'
      return 0
    fi
  else
    # Direct probe options stay the 1.0.5 list. Jump children do not inherit them.
    if diagnostic=$(LC_ALL=C command "$ssh_bin" -n -T \
        -o BatchMode=yes -o ConnectTimeout=5 -o ConnectionAttempts=1 \
        -o StrictHostKeyChecking=yes -o CheckHostIP=no -o UpdateHostKeys=no \
        -o NoHostAuthenticationForLocalhost=no \
        -o ControlPath=none -o ProxyCommand=none -o ClearAllForwardings=yes \
        -o ForkAfterAuthentication=no -o PermitLocalCommand=no -o AddKeysToAgent=no \
        -o ForwardAgent=no -o ForwardX11=no -o Tunnel=no \
        -o RemoteCommand=none -o SessionType=default -o LogLevel=ERROR \
        "$target" true 2>&1 >/dev/null); then
      _sshgo_ui 1 success 'Connected, verified the host key, and authenticated without a password prompt.'
      return 0
    else
      rc=$?
    fi
  fi

  case "${diagnostic:l}" in
    *'remote host identification has changed'*|*'revoked host key detected'*)
      _sshgo_ui 2 error 'The server presented a changed or revoked host key.'
      _sshgo_ui 2 hint 'Verify the fingerprint with the server administrator before updating known_hosts.' ;;
    *'host key verification failed'*|*'host key is known'*)
      _sshgo_ui 2 error 'The server host key could not be verified.'
      _sshgo_ui 2 hint "Verify the fingerprint, then connect interactively with sshgo --manual ${(q)target}." ;;
    *'could not resolve hostname'*)
      _sshgo_ui 2 error 'The hostname could not be resolved.'
      _sshgo_ui 2 hint 'Check HostName and your DNS, VPN or Tailscale connection.' ;;
    *'connection refused'*)
      _sshgo_ui 2 error 'The server refused the SSH connection.'
      _sshgo_ui 2 hint 'Check the SSH port and whether the SSH service is running.' ;;
    *'timed out'*|*'operation timeout'*|*'no route to host'*|*'network is unreachable'*)
      _sshgo_ui 2 error 'The SSH connection timed out or the network route is unavailable.'
      _sshgo_ui 2 hint 'Check your network, VPN or Tailscale and the server firewall.' ;;
    *'permission denied'*|*'too many authentication failures'*)
      _sshgo_ui 2 error 'SSH authentication failed in the non-interactive probe.'
      _sshgo_ui 2 hint "Check your user and SSH key, or run sshgo --manual ${(q)target} to test a password."
      local account hostname port auth
      account=$(_sshgo_config_value "$config" user)
      hostname=$(_sshgo_config_value "$config" hostname)
      port=$(_sshgo_config_value "$config" port)
      auth="$(_sshgo_libdir)/sshgo-auth"
      if [[ -n "$account" && -n "$hostname" && -n "$port" && -x "$auth" ]]; then
        if command "$auth" --exists "$account" "$hostname" "$port" >/dev/null 2>&1; then
          printf '%s\n' 'A saved sshgo password exists for this endpoint. This probe does not use it.' >&2
        fi
      fi ;;
    *)
      _sshgo_ui 2 error "The SSH probe did not complete (SSH exit $rc)."
      _sshgo_ui 2 hint "Run sshgo --manual ${(q)target} -v for more detail." ;;
  esac
  [[ -z "$diagnostic" ]] || printf '%s\n' "$diagnostic" >&2
  return 1
}

_sshgo_valid_remote_dir() {
  [[ "$1" == /* && "$1" != *[[:cntrl:]]* ]]
}

_sshgo_hosts_config_dir() {
  local config_home="${XDG_CONFIG_HOME-}"
  [[ "$config_home" == /* ]] || config_home="$HOME/.config"
  printf '%s/sshgo/hosts\n' "$config_home"
}

_sshgo_host_config_path() {
  emulate -L zsh
  unsetopt multibyte
  local target="$1" key='' char escaped
  local -i i
  # Escape non-portable bytes, including uppercase on case-insensitive disks.
  for (( i=1; i<=${#target}; i++ )); do
    char="${target[i]}"
    case "$char" in
      [a-z0-9._-]) key+="$char" ;;
      *) printf -v escaped '%%%02x' "'$char"; key+="$escaped" ;;
    esac
  done
  printf '%s/%s.%s\n' "$(_sshgo_hosts_config_dir)" "$key" "$2"
}

_sshgo_write_host_setting() (
  local config_file="$1" temporary
  umask 077
  command mkdir -p -- "${config_file:h}" || return 1
  temporary=$(command mktemp "${config_file:h}/.sshgo.XXXXXXXX") || return 1
  trap 'command rm -f -- "$temporary"' EXIT
  printf '%s\n' "$2" > "$temporary" && command mv -f -- "$temporary" "$config_file"
)

_sshgo_config_value() {
  command awk -v key="$2" '$1 == key { print substr($0, length(key) + 2); exit }' <<< "$1"
}

_sshgo_config_bundle() {
  local libdir="${SSHGO_LIBDIR-}"
  if [[ -z "$libdir" ]]; then
    local source_file="${(%):-%x}"
    libdir="${source_file:A:h}"
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    _sshgo_ui 2 error 'Configuration export and import require Python 3 and PyYAML.'
    return 1
  fi
  command python3 -B "$libdir/sshgo-config.py" "$@" "$(_sshgo_hosts_config_dir)"
}

_sshgo_remote_directory() {
  local target="$1" setting="$2" config_file directory label='default remote root'
  [[ "$setting" != upload-dir ]] || label='default upload directory'
  config_file=$(_sshgo_host_config_path "$target" "$setting") || return 1
  if [[ -L "$config_file" || ( -e "$config_file" && ! -f "$config_file" ) ]]; then
    _sshgo_ui 2 error "Expected a regular config file: $config_file"
    return 1
  fi
  if (( $# == 2 )); then
    [[ -f "$config_file" ]] || return 0
    directory=$(<"$config_file") || return 1
    if ! _sshgo_valid_remote_dir "$directory"; then
      _sshgo_ui 2 error "Invalid $label in $config_file."
      _sshgo_ui 2 hint "Set it again with sshgo setup ${(q)target} $setting /remote/path."
      return 2
    fi
    printf '%s\n' "$directory"
    return 0
  fi

  if [[ "$setting" == upload-dir && "$3" == --clear ]]; then
    command rm -f -- "$config_file" || return 1
    _sshgo_ui 2 success "Cleared the $label for $target."
    return 0
  fi
  directory="$3"
  if ! _sshgo_valid_remote_dir "$directory"; then
    _sshgo_ui 2 error "The $label must be an absolute path on the remote host."
    return 2
  fi
  _sshgo_write_host_setting "$config_file" "$directory" || return 1
  _sshgo_ui 2 success "Saved the $label for $target."
}

_sshgo_setup() {
  emulate -L zsh
  local target="$1" tool="$2" root="$3" dry_run="$4" use_keyring="$5"
  local -a options
  (( use_keyring )) || options=(--manual)
  # Quote each argument for the remote shell. Python reads the program from SSH stdin.
  sshgo "${options[@]}" -- "$target" -T \
    -o RemoteCommand=none -o SessionType=default -o StdinNull=no \
    -o ClearAllForwardings=yes -o PermitLocalCommand=no -o ForkAfterAuthentication=no \
    "python3 -IBS - ${(qq)tool} ${(qq)root} ${(qq)target} ${(qq)dry_run}" <<'PY'
import json
import os
from pathlib import Path
import stat
import sys


def check_directory(path):
    if path.is_symlink():
        raise ValueError(f"Tool directory cannot be a symlink: {path}")
    try:
        info = path.stat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise ValueError(f"Tool directory must be a directory you own: {path}")
    if info.st_mode & 0o022 or not os.access(path, os.W_OK | os.X_OK):
        raise ValueError(f"Tool directory must be writable by you and protected from other writers: {path}")
    return True


def check_link(link, destination):
    if not os.path.lexists(link):
        return False
    if link.is_symlink() and link.resolve() == destination:
        return True
    raise ValueError(f"{link} already exists. Review it before setting up a different location.")


def prepare(tool, root, host, dry_run):
    home = Path.home().resolve(strict=True)
    root = Path(root).resolve(strict=True)
    if root == home or home in root.parents or root == Path(root.anchor):
        raise ValueError(f"Choose a project or scratch directory outside your home: {root}")
    if not root.is_dir():
        raise ValueError(f"Remote root is not a directory: {root}")

    destination = root / tool
    if destination == home:
        raise ValueError(f"Tool directory would be your home: {destination}")
    if not check_directory(destination) and not os.access(root, os.W_OK | os.X_OK):
        raise ValueError(f"Remote root is not writable: {root}")
    link = home / ".warp" if tool == "warpify" else None
    if link and not check_link(link, destination) and not os.access(home, os.W_OK | os.X_OK):
        raise ValueError(f"Cannot create a Warp symlink in {home}")

    if dry_run:
        print(f"Dry run: would prepare {destination}", file=sys.stderr)
    else:
        destination.mkdir(mode=0o700, exist_ok=True)
        check_directory(destination)
        if link and not check_link(link, destination):
            try:
                link.symlink_to(destination, target_is_directory=True)
            except FileExistsError:
                if not check_link(link, destination):
                    raise
        print(f"Ready: {destination}", file=sys.stderr)

    if link:
        print(f"Warp data path: {link} -> {destination}")
        print("After setup, connect from stable Warp and accept its SSH extension prompt.", file=sys.stderr)
    else:
        print("Merge this entry into your local VS Code User Settings JSON, then reconnect via Remote-SSH:", file=sys.stderr)
        print(json.dumps({"remote.SSH.serverInstallPath": {host: str(destination)}}, indent=2))


tool, root, host, dry_run = sys.argv[1:]
try:
    prepare(tool, root, host, dry_run == "--dry-run")
except (OSError, RuntimeError, ValueError) as exc:
    sys.exit(f"sshgo setup: {exc}")
PY
}

_sshgo_session_command() {
  emulate -L zsh
  local script
  script=$(cat <<'SH'
if ! command -v tmux >/dev/null 2>&1; then
  printf '%s\n' 'sshgo: tmux is not on the remote PATH. Install or load tmux, then retry.' >&2
  exit 127
fi

list_sessions() {
  if output=$(LC_ALL=C tmux list-sessions -F "$1" 2>&1); then
    printf '%s\n' "$output"
  else
    rc=$?
    case "$output" in
      'no server running on '*|'error connecting to '*'(No such file or directory)') return 0 ;;
      *) printf '%s\n' "$output" >&2; return "$rc" ;;
    esac
  fi
}

case "$1" in
  open) exec tmux new-session -A -s "$2" ;;
  new)
    name=$2
    if [ -z "$name" ]; then
      sessions=$(list_sessions '#{session_name}') || exit $?
      name=$(printf '%s\n' "$sessions" | LC_ALL=C awk '
        { used[$0] = 1 }
        END {
          number = 1
          while (used[sprintf("w%02d", number)]) number++
          printf "w%02d\n", number
        }
      ') || exit $?
    elif tmux has-session -t "=$name" 2>/dev/null; then
      printf 'sshgo: Session %s already exists. Use sshgo session %s resume %s.\n' "$name" "$3" "$name" >&2
      exit 1
    fi
    printf 'Starting session %s.\n' "$name" >&2
    exec tmux new-session -s "$name" ;;
  resume) exec tmux attach-session -t "=$2" ;;
  detach)
    tmux detach-client -s "=$2" || exit $?
    printf 'Session %s is detached.\n' "$2" ;;
  list)
    format='#{session_name}|#{?session_attached,attached,detached}|#{session_created}|#{session_windows}'
    output=$(list_sessions "$format") || exit $?
    if [ -n "$output" ]; then
      now=$(date +%s) || exit $?
      printf '%s\n' "$output" | LC_ALL=C awk -F '[|]' -v now="$now" '
        function age(created, seconds, days, hours, minutes) {
          if (created !~ /^[0-9]+$/) return "-"
          seconds = now - created
          if (seconds < 0) seconds = 0
          days = int(seconds / 86400)
          hours = int(seconds / 3600) % 24
          minutes = int(seconds / 60) % 60
          if (days) return sprintf("%dd %02dh", days, hours)
          if (hours) return sprintf("%dh %02dm", hours, minutes)
          if (minutes) return sprintf("%dm %02ds", minutes, seconds % 60)
          return sprintf("%ds", seconds)
        }
        BEGIN { width = 4 }
        NF >= 4 {
          # Parse the final three fields so existing names may contain a pipe.
          row = ++count
          name[row] = $0
          sub(/[|][^|]*[|][^|]*[|][^|]*$/, "", name[row])
          status[row] = $(NF-2)
          elapsed[row] = age($(NF-1))
          windows[row] = $NF
          if (length(name[row]) > width) width = length(name[row])
        }
        END {
          printf "%-*s  %-8s  %-9s  %7s\n", width, "NAME", "STATUS", "AGE", "WINDOWS"
          for (i = 1; i <= count; i++)
            printf "%-*s  %-8s  %-9s  %7s\n", width, name[i], status[i], elapsed[i], windows[i]
        }
      '
    else
      printf '%s\n' 'No tmux sessions.'
    fi ;;
esac
SH
  ) || return $?
  # $0=sshgo-session $1=action $2=name $3=host. Quote pieces outside one double-quoted scan.
  local action="$1" name="$2" host="$3"
  local qscript="${(qq)script}" qaction="${(qq)action}" qname="${(qq)name}" qhost="${(qq)host}"
  local remote='shell=${SHELL:-/bin/sh}; case $shell in */bash|*/zsh|*/ksh) exec "$shell" -l -c '
  remote+="$qscript"
  remote+=' sshgo-session '
  remote+="$qaction"
  remote+=' '
  remote+="$qname"
  remote+=' '
  remote+="$qhost"
  remote+=$';; esac; if command -v bash >/dev/null 2>&1; then exec bash -l -c '
  remote+="$qscript"
  remote+=' sshgo-session '
  remote+="$qaction"
  remote+=' '
  remote+="$qname"
  remote+=' '
  remote+="$qhost"
  remote+='; fi; exec sh -c '
  remote+="$qscript"
  remote+=' sshgo-session '
  remote+="$qaction"
  remote+=' '
  remote+="$qname"
  remote+=' '
  remote+="$qhost"
  printf '%s\n' "$remote"
}

_sshgo_parse_session_args() {
  local mode="$1" usage="$2"
  shift 2
  session_action=open
  session_name=work
  if [[ "${1-}" == (new|list|resume|detach) ]]; then
    session_action="$1"
    shift
  fi
  local unexpected='Unexpected arguments for the session.'
  [[ "$mode" == screen ]] && unexpected='Unexpected arguments for --screen.'
  if [[ "$session_action" == list ]]; then
    if (( $# > 0 )); then
      _sshgo_ui 2 error "$unexpected"
      _sshgo_ui 2 hint "Usage: $usage"
      return 2
    fi
    session_name=''
    return 0
  fi
  if (( $# > 1 )); then
    _sshgo_ui 2 error "$unexpected"
    _sshgo_ui 2 hint "Usage: $usage"
    return 2
  fi
  if [[ "$session_action" == new ]] && (( $# == 0 )); then
    session_name=''
    return 0
  fi
  (( $# == 1 )) && session_name="$1"
  if [[ -z "$session_name" || "$session_name" == -* || "$session_name" == *[^A-Za-z0-9_-]* ]]; then
    _sshgo_ui 2 error 'Use letters, numbers, hyphens or underscores. Start with a letter, number or underscore.'
    _sshgo_ui 2 hint "Usage: $usage"
    return 2
  fi
}

_sshgo_valid_forward_host() {
  command python3 -I "$(_sshgo_libdir)/sshgo-hosts.py" forward-host "$1"
}

_sshgo_check_upload_dir() {
  local target="$1" directory="$2" use_keyring="$3"
  local auth transport script remote errfile output err rc expected
  auth="$(_sshgo_libdir)/sshgo-auth"
  transport=/usr/bin/ssh
  if (( use_keyring )) && [[ -x "$auth" ]] && command -v python3 >/dev/null 2>&1; then
    transport="$auth"
  fi
  script=$'import os, sys\npath = sys.argv[1]\nif os.path.islink(path):\n    sys.exit("sshgo: upload directory cannot be a symlink: " + path)\nif not os.path.isdir(path):\n    sys.exit("sshgo: upload directory is not a directory: " + path)\nif not os.access(path, os.W_OK | os.X_OK):\n    sys.exit("sshgo: upload directory is not writable: " + path)\nsys.stdout.write("sshgo-dir-ok\\t" + path + "\\n")\n'
  remote="python3 -c ${(qq)script} ${(qq)directory}"
  errfile=$(command mktemp) || return 1
  output=$(command "$transport" -T \
    -o RemoteCommand=none -o SessionType=default -o StdinNull=no \
    -o ClearAllForwardings=yes -o PermitLocalCommand=no -o ForkAfterAuthentication=no \
    -- "$target" "$remote" 2>"$errfile")
  rc=$?
  err=$(<"$errfile")
  command rm -f -- "$errfile"
  expected=$'sshgo-dir-ok\t'"$directory"
  if (( rc == 0 )) && [[ "$output" == "$expected" ]]; then
    return 0
  fi
  if [[ "$err" == 'sshgo: upload directory '* ]]; then
    printf '%s\n' "${err%%$'\n'*}" >&2
    return 1
  fi
  printf '%s\n' "sshgo: could not check the upload directory on $target (SSH exit $rc). The saved path was not changed." >&2
  (( rc == 0 )) && return 1
  return "$rc"
}

_sshgo_forget() {
  local target="$1" confirm="$2" config account hostname port answer auth rc
  config=$(command "$(_sshgo_ssh_bin)" -G -o LogLevel=ERROR -- "$target" 2>/dev/null) || {
    _sshgo_ui 2 error "Could not resolve the SSH configuration for $target."
    return 2
  }
  account=$(_sshgo_config_value "$config" user)
  hostname=$(_sshgo_config_value "$config" hostname)
  port=$(_sshgo_config_value "$config" port)
  if [[ -z "$account" || -z "$hostname" || -z "$port" ]]; then
    _sshgo_ui 2 error "Could not resolve the SSH configuration for $target."
    return 2
  fi
  if (( ! confirm )); then
    if [[ ! -t 0 ]]; then
      printf '%s\n' 'Refusing to delete a keyring item without a terminal. Pass --yes.' >&2
      return 2
    fi
    {
      printf '%s\n' "Delete the saved sshgo password for $target (${account}@${hostname}:${port})? [y/N]" \
        'This item is stored for the endpoint. Aliases with the same user, host and port share it.'
      IFS= read -r answer
    } </dev/tty || {
      printf '%s\n' 'Refusing to delete a keyring item without a terminal. Pass --yes.' >&2
      return 2
    }
    case "${answer:l}" in
      y|yes) ;;
      *)
        printf '%s\n' 'Cancelled. The keyring item was not deleted.' >&2
        return 2 ;;
    esac
  fi
  auth="$(_sshgo_libdir)/sshgo-auth"
  if [[ ! -x "$auth" ]]; then
    printf '%s\n' 'sshgo: could not delete the keyring item.' >&2
    return 1
  fi
  command "$auth" --forget "$account" "$hostname" "$port" >/dev/null 2>&1
  rc=$?
  case "$rc" in
    0)
      printf '%s\n' "Removed the sshgo password for $target (${account}@${hostname}:${port})." ;;
    4)
      printf '%s\n' "No sshgo password stored for $target (${account}@${hostname}:${port})." ;;
    *)
      printf '%s\n' 'sshgo: could not delete the keyring item.' >&2
      return 1 ;;
  esac
}

# Compatibility path for hosts without a streaming endpoint.
_sshgo_sftp() {
  local mode="$1" target="$2" local_path="$3" remote_path="$4" auth="$5"
  local remote_operand local_operand ch
  local -i i
  if [[ "$mode" == download ]]; then
    # scp's SFTP download expands glob characters; escape literal names.
    remote_operand=''
    for (( i=1; i<=${#remote_path}; i++ )); do
      ch="${remote_path[i]}"
      case "$ch" in
        '\'|'*'|'?'|'['|']') remote_operand+="\\$ch" ;;
        *) remote_operand+="$ch" ;;
      esac
    done
    remote_operand="${target}:${remote_operand}"
  else
    remote_operand="${target}:${remote_path}"
  fi
  # Local relative names containing ':' or starting with '-' must stay local.
  local_operand="$local_path"
  [[ "$local_operand" == /* ]] || local_operand="./$local_operand"
  local -a scp_args
  # OpenSSH 8.9 needs -s; later versions also accept it and default to SFTP.
  scp_args=(-s -r)
  if [[ "$mode" == download ]]; then
    scp_args+=("$remote_operand" "$local_operand")
  else
    scp_args+=("$local_operand" "$remote_operand")
  fi
  if [[ -n "$auth" ]]; then
    command /usr/bin/scp -S "$auth" "${scp_args[@]}"
  else
    command /usr/bin/scp "${scp_args[@]}"
  fi
}

sshgo() {
  local mode=connect target choice host ssh_config account hostname port
  local usage='' installed_version
  local root_usage='sshgo setup HOST remote-root [REMOTE_ROOT]'
  local upload_dir_usage='sshgo setup HOST upload-dir [DIR|--clear]'
  local screen_usage=$'sshgo [--manual] HOST --screen [NAME]\n       sshgo [--manual] HOST --screen <new|resume|detach> [NAME]\n       sshgo [--manual] HOST --screen list'
  local -i use_keyring=1 min_args=1 max_args=1 forget_yes=0
  local -a hosts transfer_options display
  local alias_error='' session_action=open session_name=work
  local -i alias_status=0
  if [[ "${1-}" == --manual ]]; then
    use_keyring=0
    shift
    if (( $# == 0 )) || { (( $# == 1 )) && [[ "$1" == (-h|--help) ]]; }; then
      _sshgo_command_help manual 'sshgo --manual HOST [SSH_ARGS...]'
      return 0
    fi
  fi
  local -i pick_host=$(( $# == 0 ))
  case "${1-}" in
    --speed) mode=speed; usage='sshgo [--manual] --speed HOST [MiB]'; max_args=2 ;;
    --download) mode=download; usage='sshgo [--manual] --download HOST REMOTE [LOCAL] [OPTIONS]'; min_args=2; max_args=3 ;;
    --upload) mode=upload; usage='sshgo [--manual] --upload HOST LOCAL [REMOTE] [OPTIONS]'; min_args=2; max_args=3 ;;
    show) mode=show; usage='sshgo show HOST' ;;
    doctor) mode=doctor; usage='sshgo doctor HOST' ;;
    export) mode=export; usage='sshgo export FILE.yaml' ;;
    import) mode=import; usage='sshgo import FILE.yaml' ;;
    tunnel)
      mode=tunnel
      usage='sshgo [--manual] tunnel HOST REMOTE_PORT [LOCAL_PORT] [REMOTE_HOST]'
      min_args=2 max_args=4 ;;
    session)
      mode=session
      usage=$'sshgo [--manual] session HOST [NAME]\n       sshgo [--manual] session HOST <new|resume|detach> [NAME]\n       sshgo [--manual] session HOST list'
      max_args=3 ;;
    forget)
      mode=forget
      usage='sshgo forget HOST [--yes]'
      min_args=1 max_args=2 ;;
    --screen) mode=screen; usage="$screen_usage"; min_args=0; max_args=0 ;;
    setup)
      mode=setup
      usage="sshgo [--manual] setup HOST TOOL [REMOTE_ROOT] [--dry-run]"$'\n       '"$root_usage"$'\n       '"$upload_dir_usage"
      min_args=2 max_args=4 ;;
    --list) mode=list; usage='sshgo --list'; min_args=0; max_args=0 ;;
    -h|--help) mode=help; usage='sshgo --help'; min_args=0; max_args=0 ;;
    -V|--version) mode=version; usage='sshgo --version'; min_args=0; max_args=0 ;;
  esac
  if [[ "$mode" != connect || "${1-}" == -- ]]; then
    shift
  fi
  if [[ "$mode" == (upload|download) ]]; then
    local -a operands
    local arg
    local -i literal=0
    for arg in "$@"; do
      if (( ! literal )); then
        case "$arg" in
          --) literal=1; continue ;;
          --archive|--verify|--atomic) transfer_options+=("$arg"); continue ;;
          --help) ;;
          --*) _sshgo_ui 2 error "Unknown transfer option: $arg"; return 2 ;;
        esac
      fi
      operands+=("$arg")
    done
    set -- "${operands[@]}"
  fi
  if [[ "$mode" == connect && -n "${1-}" && "$1" != -* && "${2-}" == --screen ]]; then
    mode=screen usage="$screen_usage" max_args=3
    set -- "$1" "${@[3,-1]}"
  fi
  if [[ -n "$usage" ]]; then
    if (( $# == 1 )) && [[ "$mode" != help && "$1" == (-h|--help) ]]; then
      _sshgo_command_help "$mode" "$usage"
      return 0
    fi
    if (( min_args > 0 && $# == 2 )) && [[ -n "$1" && "$1" != -* && "$2" == (-h|--help) ]]; then
      # Keep SSH passthrough and literal transfer paths intact after HOST.
      case "$mode" in
        upload|download) ;;
        *) _sshgo_command_help "$mode" "$usage"; return 0 ;;
      esac
    fi
    if [[ "$mode" == setup && $# == 3 && -n "$1" && "$1" != -* && "$3" == (-h|--help) ]]; then
      case "$2" in
        remote-root) _sshgo_command_help remote-root "$root_usage"; return 0 ;;
        upload-dir) _sshgo_command_help upload-dir "$upload_dir_usage"; return 0 ;;
        warpify|vscode-server)
          _sshgo_command_help "$2" "sshgo [--manual] setup HOST $2 [REMOTE_ROOT] [--dry-run]"
          return 0 ;;
      esac
    fi
    if [[ "$mode" == (screen|session) && $# == 3 && "$2" == (new|list|resume|detach) && "$3" == (-h|--help) ]]; then
      _sshgo_command_help "$mode" "$usage"
      return 0
    fi
    if [[ "$mode" == forget ]]; then
      local -a forget_hosts
      local forget_arg
      forget_yes=0
      for forget_arg in "$@"; do
        case "$forget_arg" in
          --yes) (( forget_yes++ )) ;;
          -*)
            _sshgo_ui 2 error 'Invalid arguments.'
            _sshgo_ui 2 hint "Usage: $usage"
            return 2 ;;
          *) forget_hosts+=("$forget_arg") ;;
        esac
      done
      if (( forget_yes > 1 || ${#forget_hosts[@]} != 1 )); then
        _sshgo_ui 2 error 'Invalid arguments.'
        _sshgo_ui 2 hint "Usage: $usage"
        return 2
      fi
      set -- "${forget_hosts[@]}"
    fi
    if (( $# < min_args || ( max_args >= 0 && $# > max_args ) )) ||
       { (( min_args > 0 )) && [[ -z "${1-}" || "$1" == -* ]]; }; then
      _sshgo_ui 2 error 'Invalid arguments.'
      _sshgo_ui 2 hint "Usage: $usage"
      return 2
    fi
  elif (( pick_host )); then
    if [[ ! -t 0 ]]; then
      _sshgo_ui 2 error 'The server picker needs an interactive terminal.'
      _sshgo_ui 2 hint 'Provide a host: sshgo HOST. List aliases: sshgo --list.'
      return 2
    fi
  elif [[ -z "${1-}" ]]; then
    _sshgo_ui 2 error 'Provide a host name or number.'
    _sshgo_ui 2 hint 'Usage: sshgo [--manual] HOST [ssh arguments...]'
    return 2
  fi
  case "$mode" in
    export|import) _sshgo_config_bundle "$mode" "$1"; return $? ;;
    screen)
      if (( min_args == 0 )); then
        _sshgo_command_help screen "$usage"
        return 0
      fi ;;
    help)
      printf '%s\n' 'Usage: sshgo [--manual] [HOST [SSH_ARGS...]]' \
        '       sshgo [--manual] COMMAND [ARGS...]'
      _sshgo_ui 1 header 'Your servers, one command.'
      _sshgo_ui 1 section 'CONNECT'
      _sshgo_ui 1 command 'sshgo' 'Choose a server'
      _sshgo_ui 1 command 'sshgo HOST' 'Connect and remember passwords'
      _sshgo_ui 1 command 'sshgo --list' 'Show saved connections'
      _sshgo_ui 1 command 'sshgo show HOST' 'Show SSH settings and default directories'
      _sshgo_ui 1 command 'sshgo doctor HOST' 'Diagnose an SSH connection'
      _sshgo_ui 1 command 'sshgo session HOST [ACTION] [NAME]' 'Open, list, or resume a tmux session'
      _sshgo_ui 1 command 'sshgo HOST --screen [ACTION] [NAME]' 'Open or manage a tmux session'
      _sshgo_ui 1 command 'sshgo forget HOST' 'Delete the saved password for an endpoint'
      _sshgo_ui 1 command 'sshgo --manual HOST' 'Connect without using the keyring'
      _sshgo_ui 1 blank
      _sshgo_ui 1 section 'PORT FORWARDING'
      _sshgo_ui 1 command 'sshgo tunnel HOST REMOTE [LOCAL] [RHOST]' 'Forward a remote port to this machine'
      _sshgo_ui 1 blank
      _sshgo_ui 1 section 'REMOTE TOOLS'
      _sshgo_ui 1 command 'sshgo setup HOST remote-root [DIR]' 'Show or save the default tool path'
      _sshgo_ui 1 command 'sshgo setup HOST TOOL [DIR]' 'Prepare a remote tool outside home'
      _sshgo_ui 1 hint 'Tools: warpify, vscode-server  ·  Preview changes with --dry-run'
      _sshgo_ui 1 blank
      _sshgo_ui 1 section 'CONFIGURATION'
      _sshgo_ui 1 command 'sshgo export FILE.yaml' 'Save SSH configuration and default directories'
      _sshgo_ui 1 command 'sshgo import FILE.yaml' 'Restore settings on this machine'
      _sshgo_ui 1 blank
      _sshgo_ui 1 section 'FILE TRANSFER'
      _sshgo_ui 1 command 'sshgo --download HOST REMOTE [LOCAL]' 'Download a file or folder'
      _sshgo_ui 1 command 'sshgo --upload HOST LOCAL [REMOTE]' 'Upload a file or folder'
      _sshgo_ui 1 command 'sshgo setup HOST upload-dir [DIR]' 'Show or set the default upload directory'
      _sshgo_ui 1 blank
      _sshgo_ui 1 section 'SPEED TEST'
      _sshgo_ui 1 command 'sshgo --speed HOST [MiB]' 'Download test · default 10 MiB'
      _sshgo_ui 1 blank
      _sshgo_ui 1 section 'OPTIONS'
      _sshgo_ui 1 command 'sshgo --help' 'Show this message and exit.'
      _sshgo_ui 1 command 'sshgo --version' 'Show the installed version'
      _sshgo_ui 1 blank
      _sshgo_ui 1 section 'EXAMPLES'
      _sshgo_ui 1 command 'sshgo example' 'Open a remote shell'
      _sshgo_ui 1 command 'sshgo example hostname' 'Run a remote command'
      _sshgo_ui 1 command 'sshgo --speed example 100' 'Test with 100 MiB'
      _sshgo_ui 1 blank
      _sshgo_ui 1 hint 'Command help: sshgo COMMAND --help'
      _sshgo_ui 1 hint 'Session actions: list, new, resume, detach. Help: sshgo session --help'
      _sshgo_ui 1 hint 'Connection options: sshgo HOST [ssh arguments...]'
      _sshgo_ui 1 hint 'Servers: ~/.ssh/config  ·  Colour: respects NO_COLOR'
      _sshgo_ui 1 blank
      return 0 ;;
    version)
      if [[ -n "${SSHGO_LIBDIR-}" && -r "$SSHGO_LIBDIR/version" ]] &&
         IFS= read -r installed_version < "$SSHGO_LIBDIR/version" &&
         [[ "$installed_version" == <->.<->.<-> ]]; then
        printf 'sshgo %s\n' "$installed_version"
        return 0
      fi
      _sshgo_ui 2 error 'Installed version metadata is missing or invalid.'
      _sshgo_ui 2 hint 'Run the executable installed by the sshgo package.'
      return 1 ;;
  esac
  target="${1-}"
  (( $# > 0 )) && shift
  _sshgo_load_aliases
  local -i aliases_required=0
  if [[ "$mode" == list ]] || (( pick_host )) || [[ "${target-}" == <-> ]]; then
    aliases_required=1
  fi
  if (( aliases_required && (alias_status != 0 || ${#hosts[@]} == 0) )); then
    _sshgo_alias_failure
    return $?
  fi
  if [[ "$mode" == list ]]; then
    if [[ -t 1 ]]; then
      _sshgo_hosts 1 1 "${hosts[@]}"
      _sshgo_ui 1 blank
      _sshgo_ui 1 hint 'Connect: sshgo HOST  ·  Test speed: sshgo --speed HOST'
      _sshgo_ui 1 blank
    else
      local listed
      for listed in "${hosts[@]}"; do printf '%s\n' "$listed"; done
    fi
    return 0
  fi
  if (( pick_host )); then
    _sshgo_screen_order
    _sshgo_hosts 2 1 "${display[@]}"
    _sshgo_ui 2 prompt 'Select a number or host · q to cancel'
    IFS= read -r choice || return 1
    case "$choice" in q|Q|'') return 0 ;; esac
    target="$choice"
  fi
  if [[ "$target" == <-> ]]; then
    if (( ${#target} > 6 )); then
      _sshgo_ui 2 error 'Invalid server number.'
      return 2
    fi
    local -a index_hosts
    if (( pick_host )); then
      index_hosts=("${display[@]}")
    else
      index_hosts=("${hosts[@]}")
    fi
    local index=$(( 10#$target ))
    if (( index < 1 || index > ${#index_hosts[@]} )); then
      _sshgo_ui 2 error "Choose a server number from 1 to ${#index_hosts[@]}."
      _sshgo_ui 2 hint 'Use sshgo --list to see your connections.'
      return 2
    fi
    target="${index_hosts[index]}"
  fi
  case "$target" in
    -*)
      _sshgo_ui 2 error "Unknown option: $target"
      _sshgo_ui 2 hint 'Run sshgo --help for available commands.'
      return 2 ;;
  esac
  if [[ "$mode" == setup ]]; then
    if [[ "$1" == (remote-root|upload-dir) ]]; then
      case "$#" in
        1)
          local saved_directory
          saved_directory=$(_sshgo_remote_directory "$target" "$1") || return $?
          printf '%s\n' "${saved_directory:-Not set}"
          return 0 ;;
        2)
          if ! _sshgo_valid_remote_dir "$2"; then
            _sshgo_remote_directory "$target" "$1" "$2"
            return $?
          fi
          if [[ "$1" == upload-dir ]]; then
            _sshgo_check_upload_dir "$target" "$2" "$use_keyring" || return $?
          fi
          _sshgo_remote_directory "$target" "$1" "$2"
          return $? ;;
        *)
          _sshgo_ui 2 error 'Provide at most one directory argument.'
          if [[ "$1" == remote-root ]]; then
            _sshgo_ui 2 hint "Usage: $root_usage"
          else
            _sshgo_ui 2 hint "Usage: $upload_dir_usage"
          fi
          return 2 ;;
      esac
    fi
    local setup_tool="$1" setup_root="${2-}" dry_run="${3-}"
    if (( $# == 2 )) && [[ "$setup_root" == --dry-run ]]; then
      setup_root='' dry_run=--dry-run
    elif { (( $# >= 2 )) && ! _sshgo_valid_remote_dir "$setup_root"; } ||
         { (( $# == 3 )) && [[ "$dry_run" != --dry-run ]]; }; then
      _sshgo_ui 2 error 'Expected an absolute remote path followed by optional --dry-run.'
      _sshgo_ui 2 hint "Usage: $usage"
      return 2
    fi
    if [[ "$setup_tool" != (warpify|vscode-server) ]]; then
      _sshgo_ui 2 error "Unknown remote tool: $setup_tool"
      _sshgo_ui 2 hint "Usage: $usage"
      return 2
    fi
    if [[ -z "$setup_root" ]]; then
      setup_root=$(_sshgo_remote_directory "$target" remote-root) || return $?
      if [[ -z "$setup_root" ]]; then
        _sshgo_ui 2 error "No default remote root saved for $target."
        _sshgo_ui 2 hint "Save one with sshgo setup ${(q)target} remote-root /remote/path, or pass a path to setup."
        return 2
      fi
    fi
    _sshgo_setup "$target" "$setup_tool" "$setup_root" "$dry_run" "$use_keyring"
    return $?
  fi
  if [[ "$mode" == tunnel ]]; then
    local remote_port="$1" local_port="${2-$1}" remote_host="${3-127.0.0.1}"
    if [[ "$remote_port" != <-> || "$local_port" != <-> ]] ||
       (( ${#remote_port} > 5 || ${#local_port} > 5 )); then
      _sshgo_ui 2 error 'Ports must be whole numbers from 1 to 65535.'
      _sshgo_ui 2 hint "Usage: $usage"
      return 2
    fi
    remote_port=$(( 10#$remote_port ))
    local_port=$(( 10#$local_port ))
    if (( remote_port < 1 || remote_port > 65535 || local_port < 1 || local_port > 65535 )); then
      _sshgo_ui 2 error 'Ports must be from 1 to 65535.'
      _sshgo_ui 2 hint "Usage: $usage"
      return 2
    fi
    if ! _sshgo_valid_forward_host "$remote_host"; then
      printf '%s\n' 'The remote host must be a hostname, an IPv4 address, or a bracketed IPv6 address.' >&2
      return 2
    fi
    _sshgo_ui 2 header 'SSH tunnel'
    _sshgo_ui 2 field 'Local' "127.0.0.1:$local_port"
    _sshgo_ui 2 field 'Remote' "$target · ${remote_host}:$remote_port"
    _sshgo_ui 2 hint 'Waiting for the forward. This command stays in the foreground.'
    _sshgo_ui 2 hint 'Press Ctrl+C to stop the tunnel.'
    local tunnel_bin=/usr/bin/ssh tunnel_auth="$(_sshgo_libdir)/sshgo-auth"
    if (( use_keyring )) && [[ -x "$tunnel_auth" ]] && command -v python3 >/dev/null 2>&1; then
      tunnel_bin="$tunnel_auth"
    elif [[ -n "${SSHGO_SSH_BIN-}" ]]; then
      tunnel_bin="$SSHGO_SSH_BIN"
    fi
    local tunnel_seconds="${SSHGO_TUNNEL_PROBE_SECONDS:-5}"
    local tunnel_child tunnel_probe tunnel_state tunnel_rc
    local -i tunnel_stop=0
    command "$tunnel_bin" -N -T \
      -o ExitOnForwardFailure=yes -o ClearAllForwardings=no \
      -o ForkAfterAuthentication=no \
      -o ControlPath=none -o RemoteCommand=none -o PermitLocalCommand=no \
      -L "127.0.0.1:${local_port}:${remote_host}:${remote_port}" \
      -- "$target" &
    tunnel_child=$!
    trap 'tunnel_stop=1; kill "$tunnel_child" ${tunnel_probe-} 2>/dev/null' INT
    command python3 -c '
import socket, sys, time
port = int(sys.argv[1])
limit = float(sys.argv[2])
deadline = time.monotonic() + limit
while time.monotonic() < deadline:
    try:
        sock = socket.create_connection(("127.0.0.1", port), 0.2)
    except OSError:
        time.sleep(0.1)
        continue
    sock.close()
    print("open")
    raise SystemExit
print("pending")
' "$local_port" "$tunnel_seconds" >/dev/null &
    tunnel_probe=$!
    while kill -0 "$tunnel_probe" 2>/dev/null; do
      if (( tunnel_stop )) || ! kill -0 "$tunnel_child" 2>/dev/null; then
        kill "$tunnel_probe" 2>/dev/null
        break
      fi
      sleep 0.05
    done
    wait "$tunnel_probe" 2>/dev/null
    if (( tunnel_stop )); then
      wait "$tunnel_child" 2>/dev/null
      trap - INT
      return 130
    fi
    if ! kill -0 "$tunnel_child" 2>/dev/null; then
      wait "$tunnel_child"
      tunnel_rc=$?
      trap - INT
      return "$tunnel_rc"
    fi
    if command python3 -c '
import socket, sys
try:
    sock = socket.create_connection(("127.0.0.1", int(sys.argv[1])), 0.2)
except OSError:
    raise SystemExit(1)
sock.close()
' "$local_port"; then
      sleep 0.2
      if kill -0 "$tunnel_child" 2>/dev/null; then
        printf '%s\n' "127.0.0.1:${local_port} -> ${remote_host}:${remote_port} is open" >&2
      else
        wait "$tunnel_child"
        tunnel_rc=$?
        trap - INT
        return "$tunnel_rc"
      fi
    else
      printf '%s\n' "sshgo: tunnel process is running, but 127.0.0.1:${local_port} is not accepting connections yet." >&2
    fi
    wait "$tunnel_child"
    tunnel_rc=$?
    trap - INT
    if (( tunnel_stop )); then
      return 130
    fi
    return "$tunnel_rc"
  fi
  if [[ "$mode" == (session|screen) ]]; then
    _sshgo_parse_session_args "$mode" "$usage" "$@" || return $?
    shift $#
    local -a session_options
    if [[ "$session_action" == (open|new|resume) ]]; then
      if [[ ! -t 0 || ! -t 1 ]]; then
        _sshgo_ui 2 error 'A remote session needs an interactive terminal.'
        return 2
      fi
      if [[ "$session_action" == new && -z "$session_name" ]]; then
        _sshgo_ui 2 info "New tmux session on $target"
      else
        _sshgo_ui 2 info "Session $session_name on $target"
      fi
      session_options=(-t -o StdinNull=no)
    else
      session_options=(-T -n -o ClearAllForwardings=yes)
    fi
    local session_command
    session_command=$(_sshgo_session_command "$session_action" "$session_name" "$target") || return $?
    set -- "${session_options[@]}" -o RemoteCommand=none -o SessionType=default \
      -o ForkAfterAuthentication=no "$session_command"
  fi
  if [[ "$mode" == speed ]]; then
    local size="${1-10}"
    if [[ "$size" != <-> ]] || (( ${#size} > 6 )); then
      _sshgo_ui 2 error 'Test size must be a whole number from 1 to 999999 MiB.'
      _sshgo_ui 2 hint 'Usage: sshgo --speed HOST [MiB]  ·  Default: 10 MiB'
      return 2
    fi
    local size_mib=$(( 10#$size ))
    if (( size_mib < 1 )); then
      _sshgo_ui 2 error 'Test size must be at least 1 MiB.'
      return 2
    fi
    if ! command -v pv >/dev/null 2>&1; then
      _sshgo_ui 2 error 'Speed tests need pv.'
      _sshgo_ui 2 hint 'Install pv with your system package manager.'
      return 1
    fi
    local -a speed_status speed_options
    local received_bytes
    local -i expected_bytes=$(( size_mib * 1048576 ))
    (( use_keyring )) || speed_options=(--manual)
    _sshgo_ui 2 header 'Download speed test'
    _sshgo_ui 2 field 'Server' "$target"
    _sshgo_ui 2 field 'Direction' 'Remote → local'
    _sshgo_ui 2 field 'Transfer' "$size_mib MiB"
    _sshgo_ui 2 blank
    # The normal connection path preserves keyring authentication. -W waits
    # for data, keeping connection/authentication time out of the progress timer.
    received_bytes=$(
      sshgo "${speed_options[@]}" -- "$target" -T -o Compression=no \
        "dd if=/dev/zero bs=1048576 count=${size_mib} 2>/dev/null" \
        | command pv -W -f -s "$expected_bytes" -F '  %p  %b  %t  %r  avg %a' \
        | command wc -c
      speed_status=( "${pipestatus[@]}" )
      if (( speed_status[1] != 0 )); then
        _sshgo_ui 2 error "Speed test failed (SSH exit ${speed_status[1]}); no valid measurement."
        exit "${speed_status[1]}"
      fi
      if (( speed_status[2] != 0 || speed_status[3] != 0 )); then
        _sshgo_ui 2 error 'Could not measure the speed test data.'
        exit 1
      fi
    ) || return $?
    received_bytes="${received_bytes//[[:space:]]/}"
    if [[ "$received_bytes" != "$expected_bytes" ]]; then
      _sshgo_ui 2 error "Received $received_bytes of $expected_bytes expected bytes; no valid measurement."
      return 1
    fi
    _sshgo_ui 2 success 'Transfer complete.'
    _sshgo_ui 2 blank
    return 0
  fi
  if [[ "$mode" == show || "$mode" == doctor ]]; then
    ssh_config=$(command "$(_sshgo_ssh_bin)" -G -o LogLevel=ERROR -- "$target" 2>/dev/null) || {
      _sshgo_ui 2 error "Could not resolve the SSH configuration for $target."
      return 2
    }
  fi
  if [[ "$mode" == forget ]]; then
    _sshgo_forget "$target" "$forget_yes"
    return $?
  fi
  if [[ "$mode" == show ]]; then
    local show_root show_upload_dir
    show_root=$(_sshgo_remote_directory "$target" remote-root) || return $?
    show_upload_dir=$(_sshgo_remote_directory "$target" upload-dir) || return $?
    _sshgo_ui 1 header 'SSH configuration'
    _sshgo_ui 1 field 'Host' "$target"
    # Only print connection metadata. Arbitrary commands and environment
    # variables in ssh -G output can contain secrets.
    local key value idpath cm='' cpersist='' cp='' pjump=''
    local -a identities
    while IFS=' ' read -r key value; do
      case "$key" in
        hostname) _sshgo_ui 1 field 'Hostname' "$value" ;;
        user) _sshgo_ui 1 field 'User' "$value" ;;
        port) _sshgo_ui 1 field 'Port' "$value" ;;
        controlmaster) cm="$value" ;;
        controlpersist) cpersist="$value" ;;
        controlpath) cp="$value" ;;
        proxyjump)
          [[ -n "$value" && "${value:l}" != none ]] && pjump="$value" ;;
        identityfile)
          idpath="$value"
          if [[ "$idpath" == '~' ]]; then
            idpath="$HOME"
          elif [[ "$idpath" == '~/'* ]]; then
            idpath="$HOME/${idpath#~/}"
          fi
          [[ -e "$idpath" && ! -d "$idpath" ]] && identities+=("$idpath") ;;
        identitiesonly) _sshgo_ui 1 field 'IdentitiesOnly' "$value" ;;
        stricthostkeychecking) _sshgo_ui 1 field 'HostKeyCheck' "$value" ;;
      esac
    done <<< "$ssh_config"
    if (( ${#identities[@]} )); then
      for idpath in "${identities[@]}"; do
        _sshgo_ui 1 field 'IdentityFile' "$idpath"
      done
    else
      _sshgo_ui 1 field 'IdentityFile' 'none on disk'
    fi
    local -i share_off=0
    case "${cm:l}" in
      no|false|'') share_off=1 ;;
    esac
    case "${cp:l}" in
      ''|none) ;;
      *) share_off=0 ;;
    esac
    if (( share_off )); then
      _sshgo_ui 1 text 'Sharing off. See the README section "Reusing connections" to turn it on.'
    else
      _sshgo_ui 1 field 'ControlMaster' "$cm"
      _sshgo_ui 1 field 'ControlPersist' "$cpersist"
      _sshgo_ui 1 field 'ControlPath' "$cp"
    fi
    [[ -n "$pjump" ]] && _sshgo_ui 1 field 'ProxyJump' "$pjump"
    _sshgo_ui 1 field 'RemoteRoot' "${show_root:-Not set}"
    _sshgo_ui 1 field 'UploadDir' "${show_upload_dir:-Not set}"
    return 0
  fi
  if [[ "$mode" == doctor ]]; then
    account=$(_sshgo_config_value "$ssh_config" user)
    hostname=$(_sshgo_config_value "$ssh_config" hostname)
    port=$(_sshgo_config_value "$ssh_config" port)
    _sshgo_doctor "$target" "${account}@${hostname}:${port}" "$ssh_config"
    return $?
  fi

  local auth="${SSHGO_LIBDIR-}/sshgo-auth"
  if [[ -z "${SSHGO_LIBDIR-}" ]]; then
    local source_file="${(%):-%x}"
    auth="${source_file:A:h}/sshgo-auth"
  fi
  local -i managed=0
  if (( use_keyring )) && [[ -x "$auth" ]] && command -v python3 >/dev/null 2>&1; then
    managed=1
  fi
  if [[ "$mode" == download || "$mode" == upload ]]; then
    if [[ -z "$1" || ( $# == 2 && -z "$2" ) ]]; then
      _sshgo_ui 2 error 'Provide a source path and optionally a destination path.'
      _sshgo_ui 2 hint "Usage: $usage"
      return 2
    fi
    local local_path remote_path upload_dest=''
    local -i rc=0
    if [[ "$mode" == download ]]; then
      remote_path="$1"
      local_path="${2-.}"
    else
      local_path="$1"
      if [[ ! -e "$local_path" ]]; then
        _sshgo_ui 2 error "Local source does not exist: $local_path"
        return 1
      fi
      if (( $# == 2 )); then
        remote_path="$2"
        upload_dest="$2"
      else
        remote_path=$(_sshgo_remote_directory "$target" upload-dir) || return $?
        if [[ -n "$remote_path" ]]; then
          upload_dest="$remote_path"
          remote_path="${remote_path%/}/"
        else
          remote_path='~'
        fi
      fi
    fi
    _sshgo_ui 2 header "${mode:u}"
    _sshgo_ui 2 field 'Server' "$target"
    if [[ "$mode" == download ]]; then
      _sshgo_ui 2 field 'From' "$remote_path"
      _sshgo_ui 2 field 'To' "$local_path"
    else
      _sshgo_ui 2 field 'From' "$local_path"
      [[ -n "$upload_dest" ]] && _sshgo_ui 2 field 'To' "$upload_dest"
    fi
    _sshgo_ui 2 blank
    local transport=/usr/bin/ssh helper="${auth:h}/sshgo-transfer.py"
    (( managed )) && transport="$auth"
    # Exit 78 is reserved for unavailable streaming support before any data
    # was sent. Never retry an interrupted or failed transfer via scp.
    if [[ -r "$helper" ]] && command -v python3 >/dev/null 2>&1; then
      command python3 -I "$helper" "$transport" "$target" "$mode" "$local_path" "$remote_path" \
        "${transfer_options[@]}" || rc=$?
    else
      rc=78
    fi
    if (( rc == 78 )); then
      if (( ${#transfer_options} )); then
        _sshgo_ui 2 error 'Transfer options require the SSHGo helper and Python 3.9+ on both ends.'
        return 1
      fi
      _sshgo_ui 2 hint 'Using SFTP without SHA-256 verification, staged delivery, or a progress total.'
      rc=0
      (( managed )) || auth=''
      _sshgo_sftp "$mode" "$target" "$local_path" "$remote_path" "$auth" || rc=$?
    fi
    if (( rc != 0 )); then
      _sshgo_ui 2 error "Transfer failed (exit $rc)."
      return "$rc"
    fi
    _sshgo_ui 2 success 'Transfer complete.'
    return 0
  fi
  if [[ -t 0 && -t 1 && $# == 0 ]]; then
    _sshgo_ui 2 info "Connecting to $target"
  fi
  local -i connect_rc=0
  if (( managed )); then
    command "$auth" "$target" "$@" || connect_rc=$?
  else
    command /usr/bin/ssh "$target" "$@" || connect_rc=$?
  fi
  if [[ "$mode" == connect && -t 0 && -t 1 && $# == 0 && connect_rc -eq 0 ]]; then
    _sshgo_remember "$target" || true
  fi
  return "$connect_rc"
}
