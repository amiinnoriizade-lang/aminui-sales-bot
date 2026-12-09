import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path

from app.backup_restore import build_archive
from app.verify_backup import main


class VerifyBackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def invoke(self, path):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main([str(path)])
        return status, out.getvalue(), err.getvalue()

    def test_valid_archive_reports_only_counts_and_is_unchanged(self):
        db_path = self.root / "fixture.db"
        with closing(sqlite3.connect(db_path)) as connection:
            for table in ("users", "orders", "accounts", "plans"):
                connection.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY)")
            connection.commit()
        env_path = self.root / "fixture.env"
        env_path.write_text("FIXTURE=never-print-this-value\n", encoding="utf-8")
        payload = build_archive(db_path, env_path, [{"id": 7, "remark": "do-not-print"}])
        archive = self.root / "backup.zip"
        archive.write_bytes(payload)
        code, out, err = self.invoke(archive)
        self.assertEqual((code, err), (0, ""))
        report = json.loads(out)
        self.assertEqual(set(report), {"ok", "format_version", "archive_bytes", "database_bytes", "inbound_count"})
        self.assertTrue(report["ok"])
        self.assertEqual(report["archive_bytes"], len(payload))
        self.assertEqual(report["inbound_count"], 1)
        self.assertGreater(report["database_bytes"], 0)
        self.assertEqual(archive.read_bytes(), payload)

    def test_missing_and_invalid_archives_fail_without_outputting_their_contents(self):
        path = self.root / "missing.zip"
        self.assertEqual(self.invoke(path)[0], 1)
        self.assertFalse(path.exists())
        path.write_bytes(b"not a zip: never-print-this-value")
        status, out, err = self.invoke(path)
        self.assertEqual((status, out), (1, ""))
        self.assertNotIn("never-print-this-value", err)
