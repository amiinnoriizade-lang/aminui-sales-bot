import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.system_health import (
    create_automatic_backup,
    database_integrity,
    latest_backup,
    collect_system_health,
)


class TestSystemHealth(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "bot.sqlite3"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO sample(value) VALUES('preserve me')")

    def tearDown(self):
        self.temp.cleanup()

    def test_database_integrity_and_backup_snapshot(self):
        self.assertEqual(database_integrity(self.db_path), "ok")
        backup = create_automatic_backup(self.db_path)
        self.assertTrue(backup.is_file())
        self.assertEqual(database_integrity(backup), "ok")
        with sqlite3.connect(backup) as conn:
            self.assertEqual(conn.execute("SELECT value FROM sample").fetchone()[0], "preserve me")
        self.assertEqual(latest_backup(self.db_path)["path"], str(backup))

    def test_backup_is_idempotent_for_same_day(self):
        first = create_automatic_backup(self.db_path)
        first.write_bytes(first.read_bytes() + b"")
        second = create_automatic_backup(self.db_path)
        self.assertEqual(first, second)
        self.assertEqual(len(list(first.parent.glob("amin-sales-*.sqlite3"))), 1)

    def test_missing_database_is_reported(self):
        self.assertEqual(database_integrity(Path(self.temp.name) / "missing.sqlite3"), "missing")
        self.assertIsNone(latest_backup(Path(self.temp.name) / "missing.sqlite3")["age_hours"])

    @patch("app.system_health.get_host_metrics")
    @patch("app.system_health.service_status")
    def test_health_report_flags_down_services_and_unavailable_panel(self, service_mock, metrics_mock):
        service_mock.return_value = "inactive"
        metrics_mock.return_value = {
            "hostname": "test", "public_ip": "127.0.0.1", "cpu_percent": 1,
            "cpu_cores": 2, "load_average": [0.1],
            "ram": {"total": 100, "used": 10, "available": 90, "percent": 10},
            "disk": {"total": 100, "used": 10, "free": 90, "percent": 10},
            "uptime_seconds": 100, "platform": "test", "updated_at": 1,
        }
        report = collect_system_health(self.db_path, panel_ok=False)
        self.assertFalse(report["ok"])
        self.assertTrue(any("فعال نیست" in issue for issue in report["issues"]))
        self.assertIn("اتصال VPN-UI ناموفق است", report["issues"])

    @patch("app.system_health.get_host_metrics")
    @patch("app.system_health.service_status")
    def test_health_report_flags_high_resource_use(self, service_mock, metrics_mock):
        service_mock.return_value = "active"
        metrics_mock.return_value = {
            "hostname": "test", "public_ip": "127.0.0.1", "cpu_percent": 99,
            "cpu_cores": 2, "load_average": [2.0],
            "ram": {"total": 100, "used": 96, "available": 4, "percent": 96},
            "disk": {"total": 100, "used": 95, "free": 5, "percent": 95},
            "uptime_seconds": 100, "platform": "test", "updated_at": 1,
        }
        create_automatic_backup(self.db_path)
        report = collect_system_health(self.db_path)
        self.assertFalse(report["ok"])
        self.assertTrue(any("دیسک" in issue for issue in report["issues"]))
        self.assertTrue(any("RAM" in issue for issue in report["issues"]))
        self.assertTrue(any("CPU" in issue for issue in report["issues"]))


if __name__ == "__main__":
    unittest.main()
