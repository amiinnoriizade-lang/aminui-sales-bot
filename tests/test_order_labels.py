import unittest

from app.order_labels import order_display_label


class TestOrderDisplayLabel(unittest.TestCase):
    def test_dynamic_vless_order_uses_protocol_not_internal_code(self):
        order = {"plan_code": "dyn-12-30-1", "protocol": "vless", "volume_gb": 30, "months": 1}
        self.assertEqual(order_display_label(order), "VLESS · 30GB · 1 ماه")

    def test_dynamic_vmess_order_uses_protocol_not_internal_code(self):
        order = {"plan_code": "dyn-7-10-3", "protocol": "vmess", "volume_gb": 10, "months": 3}
        self.assertEqual(order_display_label(order), "VMess · 10GB · 3 ماه")

    def test_regular_plan_code_remains_unchanged(self):
        order = {"plan_code": "gold-30", "protocol": "vless", "volume_gb": 30, "months": 1}
        self.assertEqual(order_display_label(order), "gold-30")


if __name__ == "__main__":
    unittest.main()
