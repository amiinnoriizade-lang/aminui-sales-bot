import unittest

from app.telegram_menu import MAIN_MENU_BUTTON, persistent_menu_kb


class TestPersistentTelegramMenu(unittest.TestCase):
    def test_menu_button_is_persistent_and_visible(self):
        keyboard = persistent_menu_kb()
        self.assertTrue(keyboard.is_persistent)
        self.assertTrue(keyboard.resize_keyboard)
        self.assertEqual(len(keyboard.keyboard), 1)
        self.assertEqual(len(keyboard.keyboard[0]), 1)
        self.assertEqual(keyboard.keyboard[0][0].text, MAIN_MENU_BUTTON)


if __name__ == "__main__":
    unittest.main()
