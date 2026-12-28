#!/usr/bin/env bash
# The CLI sends one request at a time. Only the client can produce data lines.
set -u
cd "$HOME" || exit 1
export PATH="$HOME/.local/bin:$PATH"
export CODEX_NON_INTERACTIVE=1
if (( EUID == 0 )) || [[ $1 != - && $(id -un) != "$1" ]]; then
    echo "The target has the wrong user." >&2
    exit 1
fi

install_codex() (
    umask 077
    installer=$(mktemp) || exit 1
    trap 'rm -f -- "$installer"' EXIT
    # Keep separate read and write offsets and leave no download behind on cancellation.
    exec 7<"$installer" || exit 1
    exec 8>"$installer" || exit 1
    rm -f -- "$installer" || exit 1
    trap - EXIT
    curl -fsSL --proto "=https" --proto-redir "=https" --max-time 90 \
        https://chatgpt.com/codex/install.sh >&8 || exit 1
    exec 8>&-
    CODEX_INSTALL_DIR="$HOME/.local/bin" sh /dev/fd/7
)

has_other_copy() {
    local path
    path=$(command -v "$client") || return 1
    # WSL also forwards the Windows PATH. Look past drive mounts for a native copy.
    [[ $1 == wsl && $path == /mnt/[a-zA-Z]/* ]] || return 0
    while IFS= read -r path; do
        [[ $path == /mnt/[a-zA-Z]/* ]] || return 0
    done < <(type -aP "$client")
    return 1
}

run_client() {
    local bin="${2}/$client"
    case "$client" in claude|codex) ;; *) return 2 ;; esac
    if [[ ! -e $bin && ! -L $bin ]]; then
        if has_other_copy "$3"; then
            echo "Another copy exists on PATH."
            return 1
        fi
        if [[ $1 == install && $client == codex ]]; then
            install_codex
            return $?
        fi
        echo "MISSING"
        return 0
    fi
    case "$1" in
        version) "$bin" --version ;;
        update) "$bin" update ;;
        *) return 2 ;;
    esac
}

forward_output() {
    local LC_ALL=C line tail=''
    while true; do
        # Count bytes. A short read ends at LF or EOF, a full read may split a CR progress line.
        if ! IFS= read -r -n "$((MAX_LINE_BYTES + 1 - ${#tail}))" line && [[ -z $line && -z $tail ]]; then
            return
        fi
        line=$tail$line
        tail=''
        if (( ${#line} > MAX_LINE_BYTES )) && [[ $line == *$'\r'* ]]; then
            tail=${line##*$'\r'}
            line=${line%$'\r'*}
        fi
        printf 'L:%s\n' "${line//$'\r'/$'\nL:'}" || return
    done
}

# Keep the lock across both clients. A reconnect can still read versions.
exec 9<"$HOME" || exit 1
locked=false
while read -r client op; do
    if [[ $op != version && $locked == false ]]; then
        if ! command -v flock >/dev/null; then
            printf 'L:Updates require flock on the target.\nE:1\n'
            continue
        fi
        if ! flock -n 9; then
            printf 'L:Could not lock the target for updates.\nE:1\n'
            continue
        fi
        locked=true
    fi
    run_client "$op" "${2:-$HOME/.local/bin}" "${3:-}" </dev/null 2>&1 | forward_output
    printf 'E:%s\n' "${PIPESTATUS[0]}"
done
