import unittest

from app.telegram_ops import (
    parse_renewal_days,
    parse_sales_reminder_hours,
    validate_sales_reminder_template,
)


class TestTelegramOpsValidation(unittest.TestCase):
    def test_renewal_days_are_unique_sorted_and_bounded(self):
        self.assertEqual(parse_renewal_days("1,7,3,3"), "7,3,1")
        with self.assertRaises(ValueError):
            parse_renewal_days("0,3")
        with self.assertRaises(ValueError):
            parse_renewal_days("")

    def test_sales_reminder_hours_are_unique_and_bounded(self):
        self.assertEqual(parse_sales_reminder_hours("24,2,24"), "2,24")
        with self.assertRaises(ValueError):
            parse_sales_reminder_hours("169")
        with self.assertRaises(ValueError):
            parse_sales_reminder_hours("")

    def test_sales_template_only_allows_documented_placeholders(self):
        self.assertEqual(
            validate_sales_reminder_template("Order {order_id}: {username} {amount}"),
            "Order {order_id}: {username} {amount}",
        )
        with self.assertRaises(ValueError):
            validate_sales_reminder_template("Hello {secret}")
        with self.assertRaises(ValueError):
            validate_sales_reminder_template("")


if __name__ == "__main__":
    unittest.main()
