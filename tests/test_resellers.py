import sqlite3
import unittest

from app.resellers import (
    authenticate_representative,
    attribute_customer,
    create_representative,
    ensure_schema,
    hash_password,
    scoped_clause,
    transfer_customer,
    verify_password,
)


class TestRepresentativeCore(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT);
            CREATE TABLE orders(id INTEGER PRIMARY KEY, telegram_id INTEGER);
            CREATE TABLE accounts(id INTEGER PRIMARY KEY, telegram_id INTEGER);
        """)
        ensure_schema(self.conn)
        self.conn.execute("INSERT INTO users(telegram_id,username) VALUES(1001,'buyer')")
        self.conn.execute("INSERT INTO orders(id,telegram_id) VALUES(1,1001)")
        self.conn.execute("INSERT INTO accounts(id,telegram_id) VALUES(1,1001)")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_password_hash_is_salted_and_verified(self):
        first = hash_password("correct-horse-battery")
        second = hash_password("correct-horse-battery")
        self.assertNotEqual(first, second)
        self.assertTrue(verify_password("correct-horse-battery", first))
        self.assertFalse(verify_password("wrong-password", first))

    def test_referral_is_first_touch_and_cannot_be_overwritten(self):
        rep_a = create_representative(
            self.conn, "rep_a", "first-secure-password", "Representative A",
            referral_code="REF_A",
        )
        rep_b = create_representative(
            self.conn, "rep_b", "second-secure-password", "Representative B",
            referral_code="REF_B",
        )
        self.assertEqual(attribute_customer(self.conn, 1001, "REF_A"), rep_a)
        self.assertEqual(attribute_customer(self.conn, 1001, "REF_B"), rep_a)
        self.assertIsNone(attribute_customer(self.conn, 1001, "UNKNOWN"))
        self.assertNotEqual(rep_a, rep_b)

    def test_admin_transfer_updates_customer_orders_and_accounts(self):
        rep = create_representative(
            self.conn, "rep_c", "third-secure-password", "Representative C",
            referral_code="REF_C",
        )
        transfer_customer(self.conn, 1001, rep)
        for table in ("users", "orders", "accounts"):
            row = self.conn.execute(
                f"SELECT representative_id FROM {table} WHERE "
                + ("telegram_id=1001" if table == "users" else "id=1")
            ).fetchone()
            self.assertEqual(row["representative_id"], rep)

    def test_inactive_representative_cannot_authenticate_or_receive_referrals(self):
        rep = create_representative(
            self.conn, "rep_d", "fourth-secure-password", "Representative D",
            referral_code="REF_D",
        )
        self.conn.execute("UPDATE representatives SET active=0 WHERE id=?", (rep,))
        self.conn.commit()
        self.assertIsNone(authenticate_representative(
            self.conn, "rep_d", "fourth-secure-password"
        ))
        self.assertIsNone(attribute_customer(self.conn, 1001, "REF_D"))

    def test_scope_clause_is_parameterized_and_admin_scope_is_unrestricted(self):
        self.assertEqual(scoped_clause(None), ("1=1", ()))
        self.assertEqual(scoped_clause(7), ("representative_id=?", (7,)))
        with self.assertRaises(ValueError):
            scoped_clause(7, "telegram_id")


if __name__ == "__main__":
    unittest.main()
