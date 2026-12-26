import unittest

from app.order_labels import volume_service_button_label


class VolumeServiceButtonLabelTests(unittest.TestCase):
    def test_discount_tier_is_shown_as_two_clear_ranges(self):
        label = volume_service_button_label({
            "protocol": "l2tp", "min_gb": 1, "max_gb": 500,
            "rate": 10000, "discount_from_gb": 50, "discount_rate": 7500,
            "months": 1,
        })
        self.assertEqual(label, "L2TP | ۱–۴۹GB: ۱۰,۰۰۰ | ۵۰–۵۰۰GB: ۷,۵۰۰ تومان/GB")
        self.assertNotIn("ماه", label)
        self.assertNotIn("+:", label)

    def test_without_discount_shows_single_range_and_price(self):
        label = volume_service_button_label({
            "protocol": "openvpn", "min_gb": 1, "max_gb": 500,
            "rate": 10000, "discount_from_gb": 0, "discount_rate": 0,
        })
        self.assertEqual(label, "OpenVPN | ۱–۵۰۰GB | هر گیگ ۱۰,۰۰۰ تومان")

    def test_unlimited_upper_bound_is_clear(self):
        label = volume_service_button_label({
            "protocol": "vless", "min_gb": 5, "max_gb": 0,
            "rate": 7000, "discount_from_gb": 50, "discount_rate": 5000,
        })
        self.assertEqual(label, "V2Ray | ۵–۴۹GB: ۷,۰۰۰ | ۵۰GB+: ۵,۰۰۰ تومان/GB")

    def test_invalid_discount_falls_back_to_base_rate(self):
        label = volume_service_button_label({
            "protocol": "l2tp", "min_gb": 1, "max_gb": 100,
            "rate": 7000, "discount_from_gb": 50, "discount_rate": 8000,
        })
        self.assertEqual(label, "L2TP | ۱–۱۰۰GB | هر گیگ ۷,۰۰۰ تومان")


if __name__ == "__main__":
    unittest.main()
