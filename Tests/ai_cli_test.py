"""Exercise a copied CLI with real process signals and local fixtures only."""

import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"
NAME = "vtilities-ai.exe" if WINDOWS else "vtilities-ai"
BINARY = ROOT / ".local" / "AiCli" / "release" / NAME


class StandaloneCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not BINARY.is_file():
            subprocess.run(
                ["pwsh", "-NoProfile", "-File", ROOT / "Build-AiCli.ps1"], check=True
            )
        if WINDOWS:
            cls.cache = tempfile.TemporaryDirectory()
            cls.addClassCleanup(cls.cache.cleanup)
            cls.fixture = Path(cls.cache.name) / "fixture.exe"
            subprocess.run(
                [
                    "rustc",
                    "--edition",
                    "2024",
                    "-C",
                    "target-feature=+crt-static",
                    ROOT / "Tests" / "ClientTransport.rs",
                    "-o",
                    cls.fixture,
                ],
                check=True,
            )

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = self.home = Path(temp.name)
        folder = home / "CLI тест"
        folder.mkdir()
        self.cli = Path(shutil.copy(BINARY, folder))
        self.bin = home / ".local" / "bin"
        self.bin.mkdir(parents=True)
        self.env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
        if WINDOWS:
            self.env.update(
                USERPROFILE=str(home),
                LOCALAPPDATA=str(home),
                SYSTEMROOT=str(home),
                PATH=str(folder),
            )
            codex = home / "Programs" / "OpenAI" / "Codex" / "bin"
            codex.mkdir(parents=True)
            shutil.copy(self.fixture, self.bin / "claude.exe")
            shutil.copy(self.fixture, codex / "codex.exe")
        else:
            for tool in ("claude", "codex"):
                script = self.bin / tool
                script.write_text(
                    """#!/bin/bash
if [[ $1 == --version ]]; then echo version >> "$0.reads"; fi
if [[ $1 == update ]]; then
    echo update >> "$0.calls"
    if [[ -f $0.verbose ]]; then
        for ((i=0;i<32;i++)); do printf '%1024s\\n' x; done
    fi
    while [[ -e $0.hold ]]; do sleep 0.1; done
    echo 1.0.1 > "$0.state"
fi
version=1.0.0
if [[ -f $0.state ]]; then read -r version < "$0.state"; fi
if [[ $0 == */codex ]]; then echo "codex-cli $version"; else echo "$version (Claude Code)"; fi
""",
                    encoding="utf-8",
                )
                script.chmod(0o700)

    def start(self, *extra, command=("update",), nohup=False):
        proc = subprocess.Popen(
            (["nohup"] if nohup else [])
            + [self.cli, *command, "--yes", "--json", "--timeout", "20", *extra],
            cwd=self.cli.parent,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pipesize=4096,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0,
            start_new_session=not WINDOWS,
        )
        self.addCleanup(self.stop, proc)
        return proc

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
        proc.stdout.close()
        proc.stderr.close()

    def hold(self, tool, *extra, **options):
        (self.bin / f"{tool}.hold").touch()
        proc = self.start(*extra, **options)
        deadline = time.monotonic() + 10
        while not (self.bin / f"{tool}.calls").exists():
            if proc.poll() is not None:
                self.fail(proc.communicate())
            if time.monotonic() > deadline:
                self.fail(f"{tool} did not start")
            time.sleep(0.02)
        return proc

    def test_interrupt_stops_next_client_and_releases_lock(self):
        proc = self.hold("claude")
        proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)
        out, err = proc.communicate(timeout=8)
        self.assertEqual(proc.returncode, 130, err)
        rows = json.loads(out)
        self.assertEqual([r["status"] for r in rows], ["Unverified", "Cancelled"])
        self.assertFalse((self.bin / "codex.calls").exists())
        self.assertEqual(
            (self.bin / "claude.calls").read_text().splitlines(), ["update"]
        )
        self.assertFalse((self.bin / "claude.state").exists())
        (self.bin / "claude.hold").unlink()
        retry = self.start()
        out, err = retry.communicate(timeout=8)
        self.assertEqual(retry.returncode, 0, (out, err))

    def test_interrupt_preserves_completed_client(self):
        proc = self.hold("codex")
        proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)
        out, err = proc.communicate(timeout=8)
        self.assertEqual(proc.returncode, 130, err)
        rows = json.loads(out)
        self.assertEqual([r["status"] for r in rows], ["Updated", "Unverified"])
        self.assertEqual(rows[0]["version"], "1.0.1")
        self.assertFalse(rows[1]["version"])

    def test_unread_diagnostics_do_not_block_cancellation_or_json(self):
        (self.bin / "claude.verbose").touch()
        proc = self.hold("codex", "--verbose")
        proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)
        self.assertEqual(proc.wait(timeout=5), 130)
        rows = json.loads(proc.stdout.read())
        self.assertEqual([r["status"] for r in rows], ["Updated", "Unverified"])

    @unittest.skipIf(WINDOWS, "Linux signal handling")
    def test_hangup_respects_nohup(self):
        proc = self.hold("claude", nohup=True)
        proc.send_signal(signal.SIGHUP)
        (self.bin / "claude.hold").unlink()
        out, err = proc.communicate(timeout=8)
        self.assertEqual(proc.returncode, 0, (out, err))
        self.assertEqual([r["status"] for r in json.loads(out)], ["Updated", "Updated"])

    @unittest.skipIf(WINDOWS, "Linux signal handling")
    def test_hangup_cancels_the_run(self):
        proc = self.hold("claude")
        proc.send_signal(signal.SIGHUP)
        out, err = proc.communicate(timeout=8)
        self.assertEqual(proc.returncode, 130, err)
        self.assertEqual(json.loads(out)[0]["status"], "Unverified")

    @unittest.skipIf(WINDOWS, "Linux installer")
    def test_termination_leaves_no_download_or_installed_client(self):
        (self.bin / "codex").unlink()
        tmp = self.home / "temp"
        tmp.mkdir()
        self.env["TMPDIR"] = str(tmp)
        curl = self.bin / "curl"
        curl.write_text(
            '#!/bin/bash\necho "exit 1"\necho download >> "$HOME/.local/bin/codex.calls"\nsleep 30\n',
            encoding="utf-8",
        )
        curl.chmod(0o700)
        proc = self.hold("codex", command=("install", "codex"))
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=8)
        self.assertEqual(proc.returncode, 130, err)
        self.assertEqual(json.loads(out)[0]["status"], "Unverified")
        self.assertFalse((self.bin / "codex").exists())
        self.assertEqual(list(tmp.iterdir()), [])
        self.assertEqual(
            (self.bin / "codex.calls").read_text().splitlines(), ["download"]
        )

    @unittest.skipUnless(WINDOWS, "Windows job object")
    def test_killing_cli_stops_active_native_writer(self):
        proc = self.hold("claude")
        try:
            proc.kill()
            proc.wait(timeout=5)
            # Windows keeps the executable mapped until the child exits.
            deadline = time.monotonic() + 5
            while True:
                try:
                    (self.bin / "claude.exe").unlink()
                    break
                except PermissionError:
                    if time.monotonic() >= deadline:
                        self.fail("Native updater outlived its Windows job")
                    time.sleep(0.02)
            self.assertFalse((self.bin / "claude.state").exists())
        finally:
            (self.bin / "claude.release").touch()

    def test_closed_output_pipe_does_not_interrupt_verification(self):
        proc = self.start()
        proc.stdout.close()
        self.assertEqual(proc.wait(timeout=10), 1)
        self.assertNotIn(b"panicked", proc.stderr.read())
        for client in ("claude", "codex"):
            self.assertEqual(
                (self.bin / f"{client}.calls").read_text().splitlines(), ["update"]
            )
            self.assertEqual(
                (self.bin / f"{client}.reads").read_text().splitlines(),
                ["version", "version"],
            )
            self.assertEqual(
                (self.bin / f"{client}.state").read_text().strip(), "1.0.1"
            )
