"""Run the offline benchmark in Docker and optionally archive it in S3 or GCS."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

PROJECT = "trace"
COMMAND = ["-m", "traceproof", "benchmark", "--seed", "2027", "--per-kind", "20", "--out", "/tmp/report.json"]
FILES = ["report.json"]


def upload_command(bucket, archive):
    match = re.fullmatch(r"(s3|gs)://([a-z0-9][a-z0-9.-]+)", bucket)
    if not match:
        raise ValueError("expected s3://bucket or gs://bucket without a path")
    key = f"{PROJECT}/{archive.name}"
    if match[1] == "s3":
        return ["aws", "s3api", "put-object", "--bucket", match[2], "--key", key,
                "--body", str(archive), "--if-none-match", "*"]
    return ["gcloud", "storage", "cp", "--if-generation-match=0", str(archive),
            f"{bucket}/{key}"]


def publish(root, archive):
    # Link only a completed file. A concurrent writer cannot replace a previous run.
    with tempfile.TemporaryDirectory(dir=archive.parent) as staging:
        pending = Path(staging) / "pending.tar.gz"
        with tarfile.open(pending, "x:gz") as tar:
            for name in [*FILES, "manifest.json"]:
                tar.add(root / name, arcname=name, recursive=False)
        os.link(pending, archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="locally built Docker image")
    parser.add_argument("archive", type=Path, help="new .tar.gz file")
    parser.add_argument("--bucket", help="optional s3://bucket or gs://bucket")
    args = parser.parse_args()
    archive = args.archive.absolute()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.tar\.gz", archive.name) or archive.exists():
        parser.error("choose a new archive with a simple .tar.gz filename")
    try:
        upload = upload_command(args.bucket, archive) if args.bucket else None
    except ValueError as exc:
        parser.error(str(exc))
    image = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "--", args.image], text=True
    ).strip()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        container = subprocess.check_output(
            ["docker", "create", "--network=none", "--entrypoint", "python", image, *COMMAND],
            text=True,
        ).strip()
        try:
            subprocess.run(["docker", "start", "-a", container], check=True)
            for name in FILES:
                subprocess.run(["docker", "cp", f"{container}:/tmp/{name}", tmp], check=True)
        finally:
            subprocess.run(["docker", "rm", "-f", container], check=True)
        hashes = {}
        for name in FILES:
            path = root / name
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                raise ValueError(f"missing or invalid benchmark output: {name}")
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        metadata = {"image_id": image, "python_args": COMMAND, "sha256": hashes}
        (root / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")
        publish(root, archive)
    print(f"Local archive: {archive}", flush=True)
    if upload:
        subprocess.run(upload, check=True)


if __name__ == "__main__":
    main()
