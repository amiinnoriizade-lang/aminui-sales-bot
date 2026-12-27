import sqlite3
import unittest

from app.catalog_order import move_catalog_item, set_catalog_item_order


class CatalogOrderTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE plans(code TEXT PRIMARY KEY, sort_order INTEGER NOT NULL DEFAULT 0, catalog_owner_representative_id INTEGER);
            CREATE TABLE dynamic_services(code TEXT PRIMARY KEY, sort_order INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE orders(plan_code TEXT, representative_id INTEGER, representative_plan_id INTEGER, telegram_id INTEGER, id INTEGER);
            CREATE TABLE users(telegram_id INTEGER, representative_id INTEGER);
            CREATE TABLE accounts(order_id INTEGER, representative_id INTEGER);
            CREATE TABLE representative_plans(
                id INTEGER PRIMARY KEY, representative_id INTEGER NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO plans VALUES('a',1,NULL),('b',2,NULL),('c',3,NULL);
            INSERT INTO dynamic_services VALUES('v1',1),('v2',2);
            INSERT INTO representative_plans VALUES(1,10,1),(2,10,2),(3,20,1),(4,20,2);
        """)

    def tearDown(self):
        self.db.close()

    def test_manager_fixed_plan_order_moves_up(self):
        self.assertTrue(move_catalog_item(self.db, "plans", "c", "up"))
        rows = self.db.execute("SELECT code FROM plans ORDER BY sort_order").fetchall()
        self.assertEqual([r[0] for r in rows], ["a", "c", "b"])

    def test_volume_services_have_independent_order(self):
        self.assertTrue(move_catalog_item(self.db, "dynamic_services", "v2", "up"))
        rows = self.db.execute("SELECT code FROM dynamic_services ORDER BY sort_order").fetchall()
        self.assertEqual([r[0] for r in rows], ["v2", "v1"])

    def test_representative_order_is_tenant_scoped(self):
        self.assertTrue(move_catalog_item(self.db, "representative_plans", 2, "up", 10))
        rows = self.db.execute(
            "SELECT id,representative_id FROM representative_plans ORDER BY representative_id,sort_order"
        ).fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [(2,10),(1,10),(3,20),(4,20)])

    def test_representative_cannot_move_another_tenant_plan(self):
        self.assertFalse(move_catalog_item(self.db, "representative_plans", 3, "up", 10))
        rows = self.db.execute(
            "SELECT id FROM representative_plans WHERE representative_id=20 ORDER BY sort_order"
        ).fetchall()
        self.assertEqual([r[0] for r in rows], [3,4])


    def test_numeric_position_moves_item_and_shifts_others(self):
        self.assertTrue(set_catalog_item_order(self.db, "plans", "c", 1))
        rows = self.db.execute("SELECT code,sort_order FROM plans ORDER BY sort_order").fetchall()
        self.assertEqual([(r[0],r[1]) for r in rows], [("c",1),("a",2),("b",3)])

    def test_numeric_position_can_move_item_down(self):
        self.assertTrue(set_catalog_item_order(self.db, "dynamic_services", "v1", 2))
        rows = self.db.execute("SELECT code FROM dynamic_services ORDER BY sort_order").fetchall()
        self.assertEqual([r[0] for r in rows], ["v2","v1"])

    def test_numeric_position_is_representative_scoped(self):
        self.assertTrue(set_catalog_item_order(self.db, "representative_plans", 2, 1, 10))
        rows = self.db.execute(
            "SELECT id,representative_id FROM representative_plans ORDER BY representative_id,sort_order"
        ).fetchall()
        self.assertEqual([(r[0],r[1]) for r in rows], [(2,10),(1,10),(3,20),(4,20)])

    def test_numeric_position_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            set_catalog_item_order(self.db, "plans", "a", 4)

    def test_numeric_position_rejects_other_representative_item(self):
        self.assertFalse(set_catalog_item_order(self.db, "representative_plans", 3, 1, 10))

    def test_invalid_table_is_rejected(self):
        with self.assertRaises(ValueError):
            move_catalog_item(self.db, "orders", 1, "up")


if __name__ == "__main__":
    unittest.main()
