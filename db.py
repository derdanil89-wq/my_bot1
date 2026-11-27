# db.py

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).with_name("bot.db")


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db() -> None:
    with get_connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT NOT NULL DEFAULT '',
                balance INTEGER NOT NULL DEFAULT 0,
                streak INTEGER NOT NULL DEFAULT 0,
                last_bonus_date TEXT,
                spins_date TEXT,
                spins_used INTEGER NOT NULL DEFAULT 0,
                is_banned INTEGER NOT NULL DEFAULT 0,
                ban_reason TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel TEXT NOT NULL,
                reward INTEGER NOT NULL CHECK (reward > 0),
                mode TEXT NOT NULL CHECK (mode IN ('once', 'daily')),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS task_completions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                task_id INTEGER NOT NULL,
                completion_date TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE,
                UNIQUE(user_id, task_id, completion_date)
            );

            CREATE TABLE IF NOT EXISTS promocodes (
                code TEXT PRIMARY KEY,
                reward INTEGER NOT NULL CHECK (reward > 0),
                activations_left INTEGER NOT NULL CHECK (activations_left >= 0),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS promo_uses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                used_at TEXT NOT NULL,
                FOREIGN KEY (code) REFERENCES promocodes(code) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                UNIQUE(code, user_id)
            );

            CREATE INDEX IF NOT EXISTS idx_task_completions_user_task
            ON task_completions(user_id, task_id);

            CREATE INDEX IF NOT EXISTS idx_promo_uses_code_user
            ON promo_uses(code, user_id);
            """
        )


def register_user(
    user_id: int,
    username: Optional[str],
    first_name: Optional[str],
) -> None:
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO users (
                user_id,
                username,
                first_name,
                created_at
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name
            """,
            (
                user_id,
                username,
                first_name or "",
                now,
            ),
        )


def get_user(user_id: int) -> Optional[sqlite3.Row]:
    with get_connection() as connection:
        return connection.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()


def get_user_balance(user_id: int) -> int:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT balance FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()

    return int(row["balance"]) if row else 0


def add_points(user_id: int, amount: int) -> bool:
    if amount == 0:
        return True

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE users
            SET balance = balance + ?
            WHERE user_id = ?
            """,
            (amount, user_id),
        )

    return cursor.rowcount > 0


def claim_daily_bonus(user_id: int, today: str, yesterday: str) -> dict:
    reward_by_streak = {
        1: 1,
        2: 2,
        3: 5,
        7: 10,
    }

    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            """
            SELECT balance, streak, last_bonus_date
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()

        if row is None:
            connection.rollback()
            return {
                "ok": False,
                "reason": "user_not_found",
            }

        if row["last_bonus_date"] == today:
            connection.rollback()
            return {
                "ok": False,
                "reason": "already_claimed",
                "balance": row["balance"],
                "streak": row["streak"],
            }

        if row["last_bonus_date"] == yesterday:
            new_streak = int(row["streak"]) + 1
        else:
            new_streak = 1

        if new_streak >= 7:
            reward = 10
        else:
            reward = reward_by_streak.get(new_streak, 1)

        new_balance = int(row["balance"]) + reward

        connection.execute(
            """
            UPDATE users
            SET balance = ?,
                streak = ?,
                last_bonus_date = ?
            WHERE user_id = ?
            """,
            (
                new_balance,
                new_streak,
                today,
                user_id,
            ),
        )

        return {
            "ok": True,
            "reward": reward,
            "balance": new_balance,
            "streak": new_streak,
        }


def get_spins_today(user_id: int, today: str) -> int:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT spins_date, spins_used
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()

    if row is None:
        return 0

    if row["spins_date"] != today:
        return 0

    return int(row["spins_used"])


def spin_wheel(
    user_id: int,
    bet: int,
    multiplier: int,
    today: str,
) -> dict:
    reward = bet * multiplier

    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            """
            SELECT balance, spins_date, spins_used
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()

        if row is None:
            connection.rollback()
            return {
                "ok": False,
                "reason": "user_not_found",
            }

        balance = int(row["balance"])

        if bet <= 0:
            connection.rollback()
            return {
                "ok": False,
                "reason": "invalid_bet",
            }

        if balance < bet:
            connection.rollback()
            return {
                "ok": False,
                "reason": "not_enough_points",
                "balance": balance,
            }

        if row["spins_date"] == today:
            spins_used = int(row["spins_used"])
        else:
            spins_used = 0

        if spins_used >= 3:
            connection.rollback()
            return {
                "ok": False,
                "reason": "limit_reached",
                "balance": balance,
                "spins_used": spins_used,
            }

        new_spins_used = spins_used + 1
        new_balance = balance - bet + reward

        connection.execute(
            """
            UPDATE users
            SET balance = ?,
                spins_date = ?,
                spins_used = ?
            WHERE user_id = ?
            """,
            (
                new_balance,
                today,
                new_spins_used,
                user_id,
            ),
        )

        return {
            "ok": True,
            "multiplier": multiplier,
            "bet": bet,
            "reward": reward,
            "balance": new_balance,
            "spins_used": new_spins_used,
        }


def get_tasks() -> list[sqlite3.Row]:
    with get_connection() as connection:
        return connection.execute(
            """
            SELECT id, channel, reward, mode
            FROM tasks
            WHERE is_active = 1
            ORDER BY id DESC
            """
        ).fetchall()


def get_task(task_id: int) -> Optional[sqlite3.Row]:
    with get_connection() as connection:
        return connection.execute(
            """
            SELECT id, channel, reward, mode, is_active
            FROM tasks
            WHERE id = ?
            """,
            (task_id,),
        ).fetchone()


def create_task(channel: str, reward: int, mode: str) -> int:
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO tasks (
                channel,
                reward,
                mode,
                created_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                channel,
                reward,
                mode,
                now,
            ),
        )

    return int(cursor.lastrowid)


def claim_task(
    user_id: int,
    task_id: int,
    mode: str,
    today: str,
    reward: int,
) -> dict:
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")

        if mode == "once":
            previous = connection.execute(
                """
                SELECT id
                FROM task_completions
                WHERE user_id = ?
                  AND task_id = ?
                LIMIT 1
                """,
                (
                    user_id,
                    task_id,
                ),
            ).fetchone()
        else:
            previous = connection.execute(
                """
                SELECT id
                FROM task_completions
                WHERE user_id = ?
                  AND task_id = ?
                  AND completion_date = ?
                LIMIT 1
                """,
                (
                    user_id,
                    task_id,
                    today,
                ),
            ).fetchone()

        if previous is not None:
            connection.rollback()
            return {
                "ok": False,
                "reason": "already_completed",
            }

        connection.execute(
            """
            INSERT INTO task_completions (
                user_id,
                task_id,
                completion_date,
                completed_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                user_id,
                task_id,
                today,
                now,
            ),
        )

        connection.execute(
            """
            UPDATE users
            SET balance = balance + ?
            WHERE user_id = ?
            """,
            (
                reward,
                user_id,
            ),
        )

        row = connection.execute(
            """
            SELECT balance
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()

        return {
            "ok": True,
            "reward": reward,
            "balance": int(row["balance"]),
        }


def create_promocode(
    code: str,
    reward: int,
    activations: int,
) -> bool:
    now = datetime.now().isoformat(timespec="seconds")

    try:
        with get_connection() as connection:
            connection.execute(
                """
                INSERT INTO promocodes (
                    code,
                    reward,
                    activations_left,
                    created_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    code,
                    reward,
                    activations,
                    now,
                ),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def redeem_promocode(user_id: int, code: str) -> dict:
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")

        promo = connection.execute(
            """
            SELECT code, reward, activations_left
            FROM promocodes
            WHERE code = ?
            """,
            (code,),
        ).fetchone()

        if promo is None:
            connection.rollback()
            return {
                "ok": False,
                "reason": "not_found",
            }

        if int(promo["activations_left"]) <= 0:
            connection.rollback()
            return {
                "ok": False,
                "reason": "no_activations",
            }

        previous = connection.execute(
            """
            SELECT id
            FROM promo_uses
            WHERE code = ?
              AND user_id = ?
            LIMIT 1
            """,
            (
                code,
                user_id,
            ),
        ).fetchone()

        if previous is not None:
            connection.rollback()
            return {
                "ok": False,
                "reason": "already_used",
            }

        now = datetime.now().isoformat(timespec="seconds")

        connection.execute(
            """
            INSERT INTO promo_uses (
                code,
                user_id,
                used_at
            )
            VALUES (?, ?, ?)
            """,
            (
                code,
                user_id,
                now,
            ),
        )

        connection.execute(
            """
            UPDATE promocodes
            SET activations_left = activations_left - 1
            WHERE code = ?
            """,
            (code,),
        )

        connection.execute(
            """
            UPDATE users
            SET balance = balance + ?
            WHERE user_id = ?
            """,
            (
                int(promo["reward"]),
                user_id,
            ),
        )

        user = connection.execute(
            """
            SELECT balance
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()

        return {
            "ok": True,
            "reward": int(promo["reward"]),
            "balance": int(user["balance"]),
        }


def ban_user(user_id: int, reason: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE users
            SET is_banned = 1,
                ban_reason = ?
            WHERE user_id = ?
            """,
            (
                reason,
                user_id,
            ),
        )

    return cursor.rowcount > 0


def unban_user(user_id: int) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE users
            SET is_banned = 0,
                ban_reason = NULL
            WHERE user_id = ?
            """,
            (user_id,),
        )

    return cursor.rowcount > 0


def get_banned_users() -> list[sqlite3.Row]:
    with get_connection() as connection:
        return connection.execute(
            """
            SELECT user_id, username, first_name, ban_reason
            FROM users
            WHERE is_banned = 1
            ORDER BY user_id
            """
        ).fetchall()


def reset_rating(user_id: int) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE users
            SET balance = 0,
                streak = 0,
                last_bonus_date = NULL
            WHERE user_id = ?
            """,
            (user_id,),
        )

    return cursor.rowcount > 0


def get_all_user_ids() -> list[int]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT user_id
            FROM users
            WHERE is_banned = 0
            ORDER BY user_id
            """
        ).fetchall()

    return [int(row["user_id"]) for row in rows]


def get_statistics(today: str) -> dict:
    with get_connection() as connection:
        players = connection.execute(
            """
            SELECT COUNT(*) AS value
            FROM users
            """
        ).fetchone()["value"]

        bonuses_today = connection.execute(
            """
            SELECT COUNT(*) AS value
            FROM users
            WHERE last_bonus_date = ?
            """,
            (today,),
        ).fetchone()["value"]

        spins_today = connection.execute(
            """
            SELECT COALESCE(SUM(spins_used), 0) AS value
            FROM users
            WHERE spins_date = ?
            """,
            (today,),
        ).fetchone()["value"]

        total_points = connection.execute(
            """
            SELECT COALESCE(SUM(balance), 0) AS value
            FROM users
            """
        ).fetchone()["value"]

        tasks = connection.execute(
            """
            SELECT COUNT(*) AS value
            FROM tasks
            WHERE is_active = 1
            """
        ).fetchone()["value"]

        promocodes = connection.execute(
            """
            SELECT COUNT(*) AS value
            FROM promocodes
            """
        ).fetchone()["value"]

        banned = connection.execute(
            """
            SELECT COUNT(*) AS value
            FROM users
            WHERE is_banned = 1
            """
        ).fetchone()["value"]

    return {
        "players": int(players),
        "bonuses_today": int(bonuses_today),
        "spins_today": int(spins_today),
        "total_points": int(total_points),
        "tasks": int(tasks),
        "promocodes": int(promocodes),
        "banned": int(banned),
    }
