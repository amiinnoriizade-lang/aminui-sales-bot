import unittest

from app.order_labels import order_display_label, protocol_display_label, volume_display_label


class TestOrderDisplayLabel(unittest.TestCase):
    def test_dynamic_vless_order_displays_v2ray_not_internal_code(self):
        order = {"plan_code": "dyn-12-30-1", "protocol": "vless", "volume_gb": 30, "months": 1}
        self.assertEqual(order_display_label(order), "V2Ray · ۳۰ گیگابایت · ۱ ماه")

    def test_dynamic_vmess_order_displays_v2ray(self):
        order = {"plan_code": "dyn-7-10-3", "protocol": "vmess", "volume_gb": 10, "months": 3}
        self.assertEqual(order_display_label(order), "V2Ray · ۱۰ گیگابایت · ۳ ماه")

    def test_fixed_vless_plan_displays_v2ray(self):
        order = {"plan_code": "gold-30", "protocol": "vless", "volume_gb": 30, "months": 1}
        self.assertEqual(order_display_label(order), "V2Ray · ۳۰ گیگابایت · ۱ ماه")

    def test_protocol_and_volume_labels_are_consistent(self):
        self.assertEqual(protocol_display_label("vless"), "V2Ray")
        self.assertEqual(protocol_display_label("vmess"), "V2Ray")
        self.assertEqual(volume_display_label(5), "۵ گیگابایت")
        self.assertEqual(volume_display_label(0), "نامحدود")

    def test_missing_protocol_falls_back_to_plan_code(self):
        self.assertEqual(order_display_label({"plan_code": "legacy-code"}), "legacy-code")


if __name__ == "__main__":
    unittest.main()
