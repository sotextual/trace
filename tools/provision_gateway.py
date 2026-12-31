"""Generate a private single-workflow credential bundle; never prints tokens."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import re


def provision(path, workflow):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", workflow):
        raise ValueError("Invalid workflow ID")
    # Refuse to overwrite previously provisioned credentials, even on a rerun.
    path.mkdir(mode=0o700, parents=False, exist_ok=False)
    principals = []
    for role in ("registrar", "approver", "agent", "operator"):
        token = secrets.token_urlsafe(32)
        with open(path / (role + ".token"), "x", opener=private_open) as f:
            f.write(token + "\n")
        principals.append({"name": role, "role": role,
                           "token_sha256": hashlib.sha256(token.encode("ascii")).hexdigest(),
                           "workflows": [workflow]})
    with open(path / "credentials.json", "x", opener=private_open) as f:
        json.dump({"principals": principals}, f, indent=2)
        f.write("\n")


def private_open(path, flags):
    return os.open(path, flags, 0o600)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New private directory outside the repository")
    parser.add_argument("workflow")
    args = parser.parse_args()
    provision(args.directory, args.workflow)
    print("Created separate role tokens and hashed credentials; do not commit or share the token files.")
