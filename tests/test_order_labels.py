import unittest

from app.order_labels import order_display_label


class TestOrderDisplayLabel(unittest.TestCase):
    def test_dynamic_vless_order_uses_protocol_not_internal_code(self):
        order = {"plan_code": "dyn-12-30-1", "protocol": "vless", "volume_gb": 30, "months": 1}
        self.assertEqual(order_display_label(order), "VLESS · 30GB · 1 ماه")

    def test_dynamic_vmess_order_uses_protocol_not_internal_code(self):
        order = {"plan_code": "dyn-7-10-3", "protocol": "vmess", "volume_gb": 10, "months": 3}
        self.assertEqual(order_display_label(order), "VMess · 10GB · 3 ماه")

    def test_fixed_plan_also_shows_protocol_name(self):
        order = {"plan_code": "gold-30", "protocol": "vless", "volume_gb": 30, "months": 1}
        self.assertEqual(order_display_label(order), "VLESS · 30GB · 1 ماه")


    def test_missing_protocol_falls_back_to_plan_code(self):
        self.assertEqual(order_display_label({"plan_code": "legacy-code"}), "legacy-code")


if __name__ == "__main__":
    unittest.main()
