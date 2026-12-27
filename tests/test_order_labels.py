import unittest

from app.order_labels import (order_display_label, protocol_display_label, volume_display_label, plan_name_without_duration, representative_contract_volume_button_label, representative_volume_plan_button_label)


class TestOrderDisplayLabel(unittest.TestCase):
    def test_dynamic_vless_order_displays_v2ray_not_internal_code(self):
        order = {"plan_code": "dyn-12-30-1", "protocol": "vless", "volume_gb": 30, "months": 1}
        self.assertEqual(order_display_label(order), "V2Ray · 30Gig · ۱ ماه")

    def test_dynamic_vmess_order_displays_v2ray(self):
        order = {"plan_code": "dyn-7-10-3", "protocol": "vmess", "volume_gb": 10, "months": 3}
        self.assertEqual(order_display_label(order), "V2Ray · 10Gig · ۳ ماه")

    def test_fixed_vless_plan_displays_v2ray(self):
        order = {"plan_code": "gold-30", "protocol": "vless", "volume_gb": 30, "months": 1}
        self.assertEqual(order_display_label(order), "V2Ray · 30Gig · ۱ ماه")

    def test_custom_plan_name_does_not_duplicate_one_month_duration(self):
        self.assertEqual(plan_name_without_duration("L2TP 5GB یک ماه"), "L2TP 5GB")
        self.assertEqual(plan_name_without_duration("V2Ray 10GB 1 ماه"), "V2Ray 10GB")

    def test_protocol_and_volume_labels_are_consistent(self):
        self.assertEqual(protocol_display_label("vless"), "V2Ray")
        self.assertEqual(protocol_display_label("vmess"), "V2Ray")
        self.assertEqual(volume_display_label(5), "5Gig")
        self.assertEqual(volume_display_label(0), "نامحدود")

    def test_representative_volume_contract_button_keeps_terms_within_telegram_limit(self):
        label = representative_contract_volume_button_label(
            "پلن حجمی سه ماهه ویژه نمایندگان با عنوان طولانی", 500, 2000, 12500, 3
        )
        self.assertLessEqual(len(label), 64)
        self.assertIn("۵۰۰–۲۰۰۰GB", label)
        self.assertIn("۱۲,۵۰۰/GB/ماه", label)
        self.assertIn("۳ماه", label)
        self.assertIn("…", label)

    def test_representative_customer_volume_button_is_compact_and_complete(self):
        label = representative_volume_plan_button_label("vless", 10, 500, 8500, 2)
        self.assertLessEqual(len(label), 64)
        self.assertEqual(label, "V2Ray · ۱۰–۵۰۰GB · ۸,۵۰۰/GB/ماه · ۲ماه")

    def test_missing_protocol_falls_back_to_plan_code(self):
        self.assertEqual(order_display_label({"plan_code": "legacy-code"}), "legacy-code")


if __name__ == "__main__":
    unittest.main()
