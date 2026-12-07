import unittest

from app.branding import (
    validate_brand_name,
    validate_brand_tagline,
    validate_hex_color,
    validate_public_url,
    encode_brand_logo,
)


class TestBrandingValidation(unittest.TestCase):
    def test_brand_name_is_normalized_and_bounded(self):
        self.assertEqual(validate_brand_name("  AMIN   SALES  "), "AMIN SALES")
        for value in ("", "A", "x" * 41):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_brand_name(value)

    def test_tagline_and_color_validation(self):
        self.assertEqual(validate_brand_tagline("  Sales Panel  "), "Sales Panel")
        self.assertEqual(validate_hex_color("#37e8ef"), "#37E8EF")
        with self.assertRaises(ValueError):
            validate_brand_tagline("x" * 121)
        for value in ("red", "#fff", "#GGGGGG"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_hex_color(value)

    def test_public_url_requires_https_and_no_credentials_or_query(self):
        self.assertEqual(validate_public_url("https://sales.example.com/"), "https://sales.example.com")
        for value in ("http://sales.example.com", "https://user:pass@example.com",
                      "https://example.com?x=1", "javascript:alert(1)"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_public_url(value)

    def test_logo_only_accepts_small_png_jpeg_or_webp(self):
        mime, encoded = encode_brand_logo(b"\x89PNG\r\n\x1a\n" + b"x" * 20)
        self.assertEqual(mime, "image/png")
        self.assertTrue(encoded)
        with self.assertRaises(ValueError):
            encode_brand_logo(b"<svg></svg>")
        with self.assertRaises(ValueError):
            encode_brand_logo(b"\x89PNG\r\n\x1a\n" + b"x" * (251 * 1024))


if __name__ == "__main__":
    unittest.main()
