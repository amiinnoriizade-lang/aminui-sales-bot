import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.backup_restore import (
    BackupError, atomic_install, build_archive, prepare_environment,
    read_archive, remap_inbound_ids, validate_database,
)


class TestFullBackupRestore(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "bot.sqlite3"
        self.env = self.root / ".env"
        self.env.write_text(
            "BOT_TOKEN=123:token\nAPP_ENCRYPTION_KEY=old-key\n"
            "VPNUI_BASE_URL=https://old-panel.example\nVPNUI_USERNAME=old\nVPNUI_PASSWORD=old-pass\n"
            "VPN_PUBLIC_HOST=198.51.100.10\nWEB_ADMIN_USER=admin\nWEB_ADMIN_PASSWORD=old-admin-pass\n",
            encoding="utf-8",
        )
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript("""
                CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT);
                CREATE TABLE orders(id INTEGER PRIMARY KEY, inbound_id INTEGER);
                CREATE TABLE accounts(id INTEGER PRIMARY KEY, inbound_id INTEGER);
                CREATE TABLE plans(code TEXT PRIMARY KEY, inbound_id INTEGER);
                CREATE TABLE dynamic_services(id INTEGER PRIMARY KEY, inbound_id INTEGER);
                CREATE TABLE representatives(id INTEGER PRIMARY KEY, allowed_inbounds_json TEXT);
                INSERT INTO representatives VALUES(1,'[7,9]');
                INSERT INTO users VALUES(123,'buyer');
                INSERT INTO orders VALUES(1,7);
                INSERT INTO accounts VALUES(2,7);
                INSERT INTO plans VALUES('plan',7);
                INSERT INTO dynamic_services VALUES(1,7);
            """)

    def tearDown(self):
        self.temp.cleanup()

    def sample_inbounds(self):
        return [{
            "id": 7, "remark": "vless-main", "protocol": "vless", "port": 443,
            "enable": True, "settings": {"clients": [{"id": "uuid", "email": "buyer"}]},
            "streamSettings": {},
        }]

    def test_archive_contains_database_environment_and_vpnui_inbounds(self):
        data = build_archive(self.db, self.env, self.sample_inbounds())
        bundle = read_archive(data)
        self.assertEqual(bundle["manifest"]["format"], "amin-sales-full-backup")
        self.assertIn(b"APP_ENCRYPTION_KEY=old-key", bundle["env"])
        self.assertEqual(bundle["inbounds"][0]["id"], 7)
        with sqlite3.connect(":memory:") as memory:
            memory.deserialize(bundle["database"])
            self.assertEqual(memory.execute("SELECT username FROM users").fetchone()[0], "buyer")

    def test_tampered_backup_is_rejected(self):
        data = build_archive(self.db, self.env, self.sample_inbounds())
        import io
        import zipfile
        source = zipfile.ZipFile(io.BytesIO(data))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as target:
            for name in source.namelist():
                value = source.read(name)
                if name == "database.sqlite3":
                    value += b"tampered"
                target.writestr(name, value)
        with self.assertRaises(BackupError):
            read_archive(out.getvalue())

    def test_inbound_id_mapping_updates_every_sales_table(self):
        remap_inbound_ids(self.db, {7: 27})
        with closing(sqlite3.connect(self.db)) as db, db:
            for table in ("orders", "accounts", "plans", "dynamic_services"):
                self.assertEqual(db.execute(f"SELECT inbound_id FROM {table}").fetchone()[0], 27)
            allowed = json.loads(db.execute(
                "SELECT allowed_inbounds_json FROM representatives WHERE id=1"
            ).fetchone()[0])
        self.assertEqual(allowed, [27, 9])

    def test_restore_keeps_new_server_vpnui_endpoint_but_restores_secrets(self):
        current = {
            "VPNUI_BASE_URL": "https://new-panel.example",
            "VPNUI_USERNAME": "new-admin",
            "VPNUI_PASSWORD": "new-pass",
            "VPNUI_VERIFY_TLS": "true",
            "DATABASE_PATH": "./data/bot.sqlite3",
            "VPN_PUBLIC_HOST": "",
        }
        staged = self.root / "staged.env"
        result = prepare_environment(self.env.read_bytes(), current, staged)
        text = result.decode()
        self.assertIn("BOT_TOKEN=123:token", text)
        self.assertIn("APP_ENCRYPTION_KEY=old-key", text)
        self.assertIn("VPNUI_BASE_URL='https://new-panel.example'", text)
        self.assertIn("VPNUI_PASSWORD='new-pass'", text)
        import io
        from dotenv import dotenv_values
        self.assertEqual(dotenv_values(stream=io.StringIO(text))["VPN_PUBLIC_HOST"], "")

    def test_atomic_install_keeps_safety_copy(self):
        old_db = self.db.read_bytes()
        new_db = sqlite3.connect(":memory:")
        new_db.executescript("""
            CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT);
            CREATE TABLE orders(id INTEGER PRIMARY KEY, inbound_id INTEGER);
            CREATE TABLE accounts(id INTEGER PRIMARY KEY, inbound_id INTEGER);
            CREATE TABLE plans(code TEXT PRIMARY KEY, inbound_id INTEGER);
            INSERT INTO users VALUES(456,'restored');
        """)
        db_data = new_db.serialize()
        safety = atomic_install(
            self.db, db_data, self.env, b"BOT_TOKEN=new\nAPP_ENCRYPTION_KEY=new\n",
            self.root / "safety",
        )
        self.assertTrue((safety / "database-before-restore.sqlite3").exists())
        self.assertTrue((safety / ".env-before-restore").exists())
        with closing(sqlite3.connect(self.db)) as db, db:
            self.assertEqual(db.execute("SELECT username FROM users").fetchone()[0], "restored")
        self.assertIn("BOT_TOKEN=new", self.env.read_text())


if __name__ == "__main__":
    unittest.main()
