"""Create the private GitHub App on the PC and connect selected machines."""

import argparse
import hashlib
import html
import http.client
import json
import os
import re
import secrets
import shlex
import subprocess as sp
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bot
from bot import github, signed

OWNER = bot.PROFILE["owner"]
APP = bot.ROOT / "app.json"
RIGHTS = {
    "contents": "write" if bot.PROFILE.get("merge_repos") or bot.PROFILE.get("release_repos") else "read",
    "actions": "read",
    "checks": "read",
    "statuses": "read",
    "issues": "write",
    "pull_requests": "write",
}
HOSTS = bot.PROFILE.get("hosts", {})
SYSTEM = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
ASSIGNMENTS = bot.ROOT / "host-keys.json"


def register():
    state = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

        def do_GET(self):
            request = urlsplit(self.path)
            params = parse_qs(request.query)
            if self.headers.get("Host") != address:
                return self.send_error(403)
            if request.path == "/" + state:
                body = (
                    '<form method="post" action="https://github.com/settings/apps/new?state=' + state + '">'
                    '<input type="hidden" name="manifest" value="'
                    + html.escape(json.dumps(manifest))
                    + '">'
                    f"<p>Sign in as {html.escape(OWNER)}. Create a private GitHub App for the local agents.</p>"
                    "<p>The app can write issues and pull requests. It can read Actions, checks and statuses.</p>"
                    f"<p>Repository contents permission: {RIGHTS['contents']}.</p>"
                    "<button>Continue to GitHub</button></form>"
                )
            elif (
                request.path == "/callback"
                and params.get("state") == [state]
                and len(params.get("code", [])) == 1
            ):
                code = params["code"][0]
                if not re.fullmatch("[a-zA-Z0-9_-]{1,256}", code):
                    return self.send_error(400)
                server.code = code
                body = "Return to the setup window to install the app."
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; form-action https://github.com; frame-ancestors 'none'",
            )
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body.encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 1
        address = "127.0.0.1:" + str(server.server_port)
        base = "http://" + address
        manifest = {
            "name": bot.PROFILE["app_name"],
            "url": "https://github.com/" + OWNER,
            "public": False,
            "redirect_url": base + "/callback",
            "default_permissions": RIGHTS,
            "hook_attributes": {"active": False, "url": "https://github.com/" + OWNER},
            "default_events": [],
        }
        bot.require(webbrowser.open(base + "/" + state), "Open the default browser and try again.")
        deadline = time.monotonic() + 900
        while not hasattr(server, "code") and time.monotonic() < deadline:
            server.handle_request()
        bot.require(
            hasattr(server, "code"),
            "The setup link expired. Check Developer settings before another attempt.",
        )
        marker = APP.with_suffix(".pending")
        bot.atomic(
            marker, b"Check the registration at https://github.com/settings/apps before you retry.\n"
        )
        result = github("/app-manifests/" + server.code + "/conversions", post=True)
    bot.require(
        result["owner"]["login"] == OWNER and result["slug"] == bot.PROFILE["slug"],
        "Check the app name and owner in Developer settings.",
    )
    app = {"app": result["id"], "slug": result["slug"]}
    pem = result["pem"].encode("ascii")
    bot.secret(app["app"], pem)
    bot.require(bot.secret(app["app"]) == pem, "Cannot read the app key.")
    bot.atomic(APP, json.dumps(app).encode())
    marker.unlink()
    return app


def installation(app, pem):
    bot.require(app["slug"] == bot.PROFILE["slug"], "Check the registered app name.")

    def lookup():
        return github("/users/" + OWNER + "/installation", signed(app, pem), missing=True)

    target = lookup()
    if not target:
        url = "https://github.com/apps/" + app["slug"] + "/installations/new"
        print(f"Choose the repositories for {OWNER}.")
        print(url)
        webbrowser.open(url)
        input("After you click Install on GitHub, press Enter here. ")
        target = lookup()
    bot.require(
        target
        and target["account"]["login"] == OWNER
        and target["app_id"] == app["app"]
        and target["app_slug"] == app["slug"]
        and not target.get("suspended_at"),
        "Check the app installation.",
    )
    scope = target.get("repository_selection")
    bot.require(scope in {"all", "selected"}, "GitHub returned an unknown repository selection.")
    print(f"GitHub installation {target['id']} on {OWNER}: {scope} repositories.")
    perms = target["permissions"]
    approved = bot.PROFILE.get("approved_permissions", {})
    bot.require(
        all(
            perms.get(k) == v
            or (k == "contents" and perms.get(k) == "read")
            or (v == "read" and perms.get(k) == "write" and approved.get(k) == "write")
            for k, v in RIGHTS.items()
        )
        and all(
            k in RIGHTS or (k == "metadata" and v == "read") or approved.get(k) == v
            for k, v in perms.items()
        ),
        "Check the app permissions. The setup stops if the permissions differ.",
    )
    if any(k != "metadata" and RIGHTS.get(k) != v and approved.get(k) == v for k, v in perms.items()):
        print("The installation has extra permissions. Check the key holders before deployment.")
    if RIGHTS["contents"] == "write" and perms["contents"] == "read":
        print("The installation has read access to Contents. Merges and releases need write access.")
    with bot.installation_token(app, target["id"], pem) as token:
        response = github("/graphql", token, query="query { viewer { login databaseId } }")
        viewer = (response.get("data") or {}).get("viewer") or {}
        bot.require(
            not response.get("errors") and viewer.get("login") == app["slug"] + "[bot]",
            "GitHub did not confirm the expected bot. Check the app installation before you retry.",
        )
        print("GitHub confirmed the installation identity:", viewer["login"])
        bot_id = viewer.get("databaseId")
        bot.require(type(bot_id) is int and bot_id > 0, "GitHub did not return the bot ID.")
        bot.require(
            bot.PROFILE.get("bot_id") == bot_id,
            f"Set bot_id to {bot_id} in the local GitHubBot.json profile and run setup again.",
        )
        page = 1
        while True:
            result = github(f"/installation/repositories?per_page=100&page={page}", token)
            repos = result["repositories"]
            for repo in repos:
                if (
                    repo["owner"]["login"] == OWNER
                    and not repo.get("archived")
                    and not repo.get("disabled")
                ):
                    return dict(**app, installation=target["id"], repo=repo["name"])
            if not repos or page * 100 >= result["total_count"]:
                break
            page += 1
    raise RuntimeError("The branch check needs an active repository on the owner account.")


def ssh_command(alias, command):
    bot.require(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", alias), "Check the SSH alias.")
    return [
        str(SYSTEM / "OpenSSH/ssh.exe"),
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=8",
        alias,
        command,
    ]


def remote(host, action="check", packet=None, *, read_key=False):
    target = HOSTS[host]
    bot.require(
        action in {"check", "receive", "fingerprint", "status", "configure"}, "Unknown host action."
    )
    # Check every imported module before the launcher reads a key from the pipe.
    checks = []
    for name in ("bot.py", "merge_gate.py", "release_gate.py", "profile_config.py"):
        digest = hashlib.sha256((bot.ROOT / name).read_bytes()).hexdigest()
        checks.append(f"echo '{digest}  {name}' | sha256sum --check --status")
    cmd = (
        f'test "$(hostname)" = {shlex.quote(target["hostname"])} && '
        f'test "$(id -un)" = {shlex.quote(target["user"])} && '
        f"cd {shlex.quote('./' + bot.PROFILE['install_dir'])} && "
        + " && ".join(checks)
        + f" && /usr/bin/python3 -I -B bot.py {action}"
    )
    if read_key:
        cmd += " && /usr/bin/python3 -I -B bot.py fingerprint"
    if "distribution" in target:
        argv = [
            str(SYSTEM / "wsl.exe"),
            "--distribution",
            target["distribution"],
            "--cd",
            "~",
            "--",
            "sh",
            "-c",
            cmd,
        ]
    else:
        argv = ssh_command(host, cmd)
    result = sp.run(argv, input=packet or b"", timeout=180, capture_output=True, check=False)
    bot.require(
        result.returncode == 0,
        f"{host} failed the {action} step (exit {result.returncode}). Check the host before you retry.",
    )
    output = result.stdout.decode("utf-8").strip()
    if read_key:
        fp = output.rpartition("\n")[2].strip()
        bot.require(re.fullmatch(r"[a-zA-Z0-9+/]{43}=", fp), "Missing public fingerprint.")
        return fp
    return output


def recovery(host, action, pem=None, expected=None):
    target = HOSTS[host]
    config = target.get("recovery")
    bot.require(config and "distribution" not in target, "This host has no system recovery service.")
    bot.require(re.fullmatch(r"[\w-][\w.-]*\.cred", config["credential"]), "Invalid credential name.")
    bot.require(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", config["service"]), "Invalid service name.")
    user = shlex.quote(target["user"])
    guard = (
        f'set -eu; test "$(hostname)" = {shlex.quote(target["hostname"])}; test "$(id -u)" = 0; '
        f'test "$(id -u -- {user})" = {int(config["uid"])}; '
        f"service={shlex.quote(config['service'] + '.service')}; "
        f"cred={shlex.quote('/etc/credstore.encrypted/' + config['credential'])}; "
        f'test "$(systemctl show -p User --value "$service")" = {user}; '
    )
    if action == "prepare":
        bot.require(pem, "Choose a PEM file for this host.")
        command = """
            test -d /etc/credstore.encrypted
            umask 077
            tmp=$(mktemp /etc/credstore.encrypted/.app-key.XXXXXXXX)
            trap 'rm -f -- "$tmp"' EXIT
            systemd-creds encrypt --with-key=host --name=github-app-key - - >"$tmp"
            systemd-creds decrypt --name=github-app-key "$tmp" - >/dev/null
            mv -fT -- "$tmp" "$cred.next"
        """
    elif action == "restore":
        bot.require(re.fullmatch(r"[a-zA-Z0-9+/]{43}=", expected or ""), "Invalid public fingerprint.")
        guard += f"expected='{expected}'; "
        command = """
            fingerprint() {
                systemd-creds decrypt --name=github-app-key "$1" - |
                openssl rsa -pubout -outform DER -passin pass: 2>/dev/null |
                openssl dgst -sha256 -binary | openssl base64 -A
            }
            if test -f "$cred.next" && test "$(fingerprint "$cred.next")" = "$expected"; then
                mv -fT -- "$cred.next" "$cred"
            fi
            test -f "$cred" && test "$(fingerprint "$cred")" = "$expected" || exit 42
            systemctl enable "$service"
            systemctl restart "$service"
        """
    else:
        raise RuntimeError("Unknown recovery action.")
    result = sp.run(
        ssh_command(config["admin"], guard + command),
        input=pem or b"",
        capture_output=True,
        timeout=60,
        check=False,
    )
    bot.require(result.returncode != 42, "No encrypted copy matches the key. Repeat the key import.")
    bot.require(
        result.returncode == 0,
        f"{host} failed the {action} step (exit {result.returncode}). Keep the PEM and retry before reboot.",
    )


def plan_keys(app, windows, imports):
    saved = json.loads(ASSIGNMENTS.read_bytes()) if ASSIGNMENTS.exists() else {}
    planned = dict(saved)
    planned["windows"] = bot.fingerprint(windows)
    current = {**saved, "windows": planned["windows"]}
    bot.require(
        "windows" not in saved
        or saved["windows"] == planned["windows"]
        or any(host == "windows" for host, _ in imports),
        "Check the Windows key assignment.",
    )
    keys = {}
    for host, filename in imports:
        bot.require(host in HOSTS or host == "windows", "Unknown key destination.")
        bot.require(host not in keys, "Choose one key per host.")
        path = Path(filename).expanduser()
        bot.require(
            path.is_file() and not path.is_symlink() and path.stat().st_size <= 8192,
            "Choose a regular PEM file.",
        )
        key = path.read_bytes()
        fp = bot.fingerprint(key)
        bot.require(
            not any(k != host and v == fp for k, v in current.items()),
            "This key already belongs to another host.",
        )
        planned[host] = fp
        keys[host] = key
    bot.require(len(set(planned.values())) == len(planned), "Use different GitHub keys on each host.")
    for key in keys.values():
        identity = github("/app", signed(app, key))
        bot.require(
            identity["id"] == app["app"]
            and identity["slug"] == app["slug"]
            and identity["owner"]["login"] == OWNER,
            "This key belongs to a different app.",
        )
    return keys, planned


def remember(host, fp):
    original = ASSIGNMENTS.read_bytes() if ASSIGNMENTS.exists() else None
    state = json.loads(original) if original else {}
    state[host] = fp
    bot.atomic(ASSIGNMENTS, (json.dumps(state, indent=2) + "\n").encode(), original)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check the files without registration.")
    parser.add_argument("--hosts", nargs="*", choices=list(HOSTS), default=[])
    parser.add_argument(
        "--key",
        nargs=2,
        action="append",
        default=[],
        metavar=("HOST", "PEM"),
        help="Assign a separate key to windows or a configured host.",
    )
    parser.add_argument(
        "--restore", metavar="HOST", choices=list(HOSTS), help="Reload an encrypted system credential."
    )
    args = parser.parse_args()
    if args.restore:
        host = args.restore
        if args.hosts or args.check or args.key:
            parser.error("Use --restore HOST alone.")
        expected = json.loads(ASSIGNMENTS.read_bytes())[host]
        recovery(host, "restore", expected=expected)
        bot.require(
            remote(host, "status", read_key=True) == expected,
            "The restored key differs from the host assignment.",
        )
        print(host, "restored its own key. CLI and MCP checks passed.")
        return
    for host, _ in args.key:
        if host not in HOSTS and host != "windows":
            parser.error("Choose windows or a configured host.")
        if host in HOSTS and host not in args.hosts:
            args.hosts.append(host)
    bot.verify_server()
    bot.node_path()
    bot.require(bot.gh_path().is_file(), "GitHub CLI is missing on the PC.")
    bot.changes()
    importing = {host for host, _ in args.key}
    live = {}
    for host in args.hosts:
        live[host] = remote(host, read_key=host not in importing)
        print(host, "ready")
    bot.require(
        APP.exists() or not APP.with_suffix(".pending").exists(),
        "Registration stopped. Check https://github.com/settings/apps before you retry.",
    )
    if not APP.exists():
        bot.require(
            not args.check and not args.key and not args.hosts, "Register the app on Windows first."
        )
        if input("Type YES to register the app on Windows: ") != "YES":
            return
        register()
    app = json.loads(APP.read_bytes())
    windows = bot.secret(app["app"])
    keys, planned = plan_keys(app, windows, args.key)
    for host in args.hosts:
        if host not in keys:
            bot.require(
                host in planned and live[host] == planned[host],
                f"Check the assigned key for {host}. Use --key for a new key.",
            )
    for name in ["windows", *args.hosts]:
        print(name, "import" if name in keys else "keep", planned[name][:12])
    if args.check:
        print("Ready. No changes.")
        return
    if input("Type YES to apply these assignments: ") != "YES":
        return
    pc = keys.get("windows", windows)
    info = installation(app, pc)
    bot.activate(dict(info, fingerprint=planned["windows"]), pc)
    remember("windows", planned["windows"])
    for host in args.hosts:
        if host in keys:
            key = keys[host]
            if "recovery" in HOSTS[host]:
                recovery(host, "prepare", key)
            packet = json.dumps(
                {
                    "info": dict(info, fingerprint=planned[host]),
                    "host": HOSTS[host]["hostname"],
                    "pem": key.decode("ascii"),
                }
            ).encode()
            remote(host, "receive", packet)
            remember(host, planned[host])
            if "recovery" in HOSTS[host]:
                recovery(host, "restore", expected=planned[host])
        else:
            remote(host, "configure")
        bot.require(remote(host, "status", read_key=True) == planned[host], f"Key mismatch on {host}.")
        print(host, "active")
    print("Start new Claude Code and Codex sessions after a key change.")


if __name__ == "__main__":
    try:
        main()
    except (
        RuntimeError,
        ValueError,
        OSError,
        sp.SubprocessError,
        KeyError,
        TypeError,
        EOFError,
        http.client.HTTPException,
    ) as exc:
        if APP.with_suffix(".pending").exists():
            print(
                "Check the new app in GitHub Developer settings before another registration.",
                file=sys.stderr,
            )
        print(
            str(exc)
            if type(exc) is RuntimeError
            else type(exc).__name__ + ": Setup stopped. Check the app and host configuration.",
            file=sys.stderr,
        )
        sys.exit(1)
