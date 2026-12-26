import unittest

from app.order_labels import volume_service_button_label


class VolumeServiceButtonLabelTests(unittest.TestCase):
    def test_discount_settings_do_not_change_catalog_label(self):
        label = volume_service_button_label({
            "protocol": "l2tp", "min_gb": 1, "max_gb": 500,
            "rate": 10000, "discount_from_gb": 50, "discount_rate": 7500,
            "months": 1,
        })
        self.assertEqual(label, "L2TP | از ۱ تا ۵۰۰ گیگ | هر گیگ ۱۰,۰۰۰ تومان")
        self.assertNotIn("۷,۵۰۰", label)
        self.assertNotIn("ماه", label)

    def test_without_discount_has_same_simple_format(self):
        label = volume_service_button_label({
            "protocol": "openvpn", "min_gb": 1, "max_gb": 500,
            "rate": 10000, "discount_from_gb": 0, "discount_rate": 0,
        })
        self.assertEqual(label, "OpenVPN | از ۱ تا ۵۰۰ گیگ | هر گیگ ۱۰,۰۰۰ تومان")

    def test_unlimited_upper_bound_is_clear(self):
        label = volume_service_button_label({
            "protocol": "vless", "min_gb": 5, "max_gb": 0,
            "rate": 7000, "discount_from_gb": 50, "discount_rate": 5000,
        })
        self.assertEqual(label, "V2Ray | از ۵ گیگ به بالا | هر گیگ ۷,۰۰۰ تومان")


if __name__ == "__main__":
    unittest.main()
