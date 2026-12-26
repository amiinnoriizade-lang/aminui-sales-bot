import os
import sqlite3
import tempfile
import unittest

from app.representative_quota import options, ensure_schema


class TestRepresentativeQuotaOptions(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        with sqlite3.connect(self.path) as conn:
            conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            conn.executemany("INSERT INTO settings(key,value) VALUES(?,?)", [
                ("representative_quota_price_per_gb", "2000"),
                ("representative_quota_min_gb", "5"),
                ("representative_quota_max_gb", "800"),
            ])
            ensure_schema(conn)
            conn.execute(
                "INSERT INTO representative_quota_packages(name,volume_gb,price_toman) VALUES(?,?,?)",
                ("بسته ۵۰۰ گیگ", 500, 1000000),
            )
            conn.commit()

    def tearDown(self):
        os.unlink(self.path)

    def test_manager_price_limits_and_fixed_packages(self):
        result = options(self.path)
        self.assertEqual(
            (result["price_per_gb"], result["min_gb"], result["max_gb"]),
            (2000, 5, 800),
        )
        self.assertTrue(result["custom_enabled"])
        self.assertEqual(result["packages"][0]["volume_gb"], 500)
        self.assertEqual(result["packages"][0]["price_toman"], 1000000)

    def test_unconfigured_custom_price_is_disabled_but_fixed_package_remains(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE settings SET value='0' WHERE key='representative_quota_price_per_gb'")
            conn.commit()
        result = options(self.path)
        self.assertFalse(result["custom_enabled"])
        self.assertEqual(len(result["packages"]), 1)

    def test_invalid_range_fails_closed(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE settings SET value='900' WHERE key='representative_quota_min_gb'")
            conn.commit()
        with self.assertRaises(ValueError):
            options(self.path)


if __name__ == "__main__":
    unittest.main()
