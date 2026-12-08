from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

MAIN_MENU_BUTTON = "📋 نمایش منوی اصلی"


def persistent_menu_kb() -> ReplyKeyboardMarkup:
    """A one-button reply keyboard that remains available in the Telegram chat."""
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=MAIN_MENU_BUTTON)]],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="برای بازکردن منوی اصلی، دکمه را بزنید",
    )
