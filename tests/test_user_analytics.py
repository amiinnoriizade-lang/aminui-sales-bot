import asyncio
import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace

import aiosqlite

from app.user_analytics import ensure_user_analytics_schema, record_user_activity, user_activity_stats


class TestUserAnalytics(unittest.TestCase):
    def test_existing_users_are_preserved_and_activity_is_recorded(self):
        path = tempfile.mktemp(suffix=".sqlite3")
        try:
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT, first_seen TEXT, representative_id INTEGER)")
                conn.execute("INSERT INTO users(telegram_id,username,first_seen) VALUES(?,?,?)",
                             (101, "old_name", "2020-01-02 03:04:05"))

            async def run():
                async with aiosqlite.connect(path) as db:
                    db.row_factory = aiosqlite.Row
                    await ensure_user_analytics_schema(db)
                    await db.commit()
                    before = await (await db.execute("SELECT last_seen FROM users WHERE telegram_id=101")).fetchone()
                    self.assertIsNone(before["last_seen"])
                await record_user_activity(path, SimpleNamespace(id=101, username="updated_name", first_name="Amin", last_name="N"))
                await record_user_activity(path, SimpleNamespace(id=202, username=None, first_name="New", last_name=""))
                stats = await user_activity_stats(path)
                self.assertEqual(stats["total"], 2)
                self.assertEqual(stats["active_24h"], 2)
                self.assertEqual(stats["active_30d"], 2)
                async with aiosqlite.connect(path) as db:
                    db.row_factory = aiosqlite.Row
                    old = await (await db.execute("SELECT * FROM users WHERE telegram_id=101")).fetchone()
                    new = await (await db.execute("SELECT * FROM users WHERE telegram_id=202")).fetchone()
                self.assertEqual(old["first_seen"], "2020-01-02 03:04:05")
                self.assertEqual(old["username"], "updated_name")
                self.assertEqual(old["first_name"], "Amin")
                self.assertTrue(old["last_seen"])
                self.assertEqual(new["first_name"], "New")
                self.assertTrue(new["first_seen"])
                self.assertTrue(new["last_seen"])

            asyncio.run(run())
        finally:
            if os.path.exists(path):
                os.unlink(path)


if __name__ == "__main__":
    unittest.main()
