# config.py

import os


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

_admin_ids_text = os.getenv("ADMIN_IDS", "").strip()

ADMIN_IDS = []

if _admin_ids_text:
    for value in _admin_ids_text.split(","):
        value = value.strip()

        if value:
            try:
                ADMIN_IDS.append(int(value))
            except ValueError:
                raise RuntimeError(
                    "ADMIN_IDS должен содержать числовые Telegram ID "
                    "через запятую."
                )

TIMEZONE = os.getenv("TIMEZONE", "Europe/Moscow")
