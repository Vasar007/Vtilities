"""Apply a local access policy only on explicit request."""

import argparse
import os
import tempfile
import tomllib
from pathlib import Path
from uuid import uuid4

DESIRED = {"approval_policy": "never", "sandbox_mode": "danger-full-access"}
POLICY_KEYS = {*DESIRED, "default_permissions", "sandbox_workspace_write"}


def configure(path: Path, *, apply: bool = False) -> None:
    if path.is_symlink() or not path.is_file():
        raise SystemExit("Select a regular configuration file.")
    original = path.read_bytes()
    text = original.decode("utf-8-sig")
    current = tomllib.loads(text)
    if DESIRED.items() <= current.items():
        print("Already configured.")
        return
    if current.keys() & POLICY_KEYS:
        raise SystemExit("The file contains a permission policy. No changes.")
    newline = "\r\n" if "\r\n" in text else "\n"
    block = newline.join([f'{key} = "{value}"' for key, value in DESIRED.items()])
    updated = block + newline * 2 + text
    if tomllib.loads(updated) != current | DESIRED:
        raise SystemExit("The new file did not pass validation.")
    if not apply:
        print("Preview only. --apply turns off approval prompts and the sandbox.")
        return
    backup = path.with_suffix(f".toml.{uuid4().hex}.bak")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        tmp = Path(output.name)
    try:
        tmp.write_bytes(updated.encode("utf-8"))
        with open(backup, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as copy:
            copy.write(original)
        print("Backup:", backup)
        if path.is_symlink() or path.read_bytes() != original:
            raise SystemExit("The file changed during the edit.")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    print("Updated:", path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, default=Path.home() / ".codex" / "config.toml")
    parser.add_argument("--apply", action="store_true", help="Disable the sandbox and approval prompts.")
    args = parser.parse_args()
    configure(args.path, apply=args.apply)
