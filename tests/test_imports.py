import os
import unittest

os.environ.setdefault("WEB_ADMIN_PASSWORD", "test-only-password")
os.environ.setdefault("WEB_ADMIN_USER", "test")
os.environ.setdefault("DATABASE_PATH", "/tmp/amin-sales-web-tests.sqlite3")


class TestApplicationImports(unittest.TestCase):
    def test_main_module_imports(self):
        import app.main  # noqa: F401

    def test_web_admin_imports(self):
        import app.web  # noqa: F401
        import app.web_ops  # noqa: F401


if __name__ == "__main__":
    unittest.main()
