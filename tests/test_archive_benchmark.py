import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import archive_benchmark as archive


class ArchiveTests(unittest.TestCase):
    def test_cloud_writes_require_absent_object(self):
        path = Path("sample.tar.gz")
        aws = archive.upload_command("s3://test-bucket", path)
        self.assertEqual(aws[-2:], ["--if-none-match", "*"])
        self.assertEqual(aws[aws.index("--key") + 1], f"{archive.PROJECT}/{path.name}")
        gcp = archive.upload_command("gs://test-bucket", path)
        self.assertIn("--if-generation-match=0", gcp)
        self.assertEqual(gcp[-1], f"gs://test-bucket/{archive.PROJECT}/{path.name}")
        for bad in ["https://example.com", "s3://bucket/path", "gs://"]:
            with self.assertRaises(ValueError):
                archive.upload_command(bad, path)

    def test_failed_run_cleans_container_and_skips_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trial.tar.gz"
            with patch.object(sys, "argv", ["archive", "img", str(path), "--bucket", "gs://bucket"]), \
                    patch.object(subprocess, "check_output", side_effect=["image", "id"]), \
                    patch.object(subprocess, "run", side_effect=[subprocess.CalledProcessError(1, "docker"), None]) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    archive.main()
                self.assertEqual(run.call_count, 2)
                run.assert_called_with(["docker", "rm", "-f", "id"], check=True)
                self.assertFalse(path.exists())

    def test_only_complete_archives_are_published_and_never_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "run.tar.gz"
            for name in archive.FILES:
                (root / name).write_text("fixture")
            with self.assertRaises(FileNotFoundError):
                archive.publish(root, target)
            self.assertFalse(target.exists())
            (root / "manifest.json").write_text("{}")
            archive.publish(root, target)
            original = target.read_bytes()
            (root / "manifest.json").write_text("changed")
            with self.assertRaises(FileExistsError):
                archive.publish(root, target)
            self.assertEqual(target.read_bytes(), original)
