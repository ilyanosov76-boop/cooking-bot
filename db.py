import os
import sqlite3
import time
from datetime import datetime, timezone

DB_PATH = os.getenv("DB_PATH", "bot.db")


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            daily_date TEXT,
            daily_count INTEGER DEFAULT 0,
            credits INTEGER DEFAULT 0,
            premium_until INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            role TEXT,
            content TEXT,
            created_at INTEGER
        );
        CREATE TABLE IF NOT EXISTS cache (
            key TEXT PRIMARY KEY,
            content TEXT,
            created_at INTEGER
        );
        CREATE TABLE IF NOT EXISTS referrals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER UNIQUE,
            referrer_id INTEGER,
            created_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_history_user ON history(user_id, id);
        """)


def today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _ensure_user(conn, user_id: int):
    conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))


def check_available(user_id: int, daily_limit: int = 5):
    now = int(time.time())
    today = today_utc()
    with connect() as conn:
        _ensure_user(conn, user_id)
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()

        if row["premium_until"] and row["premium_until"] > now:
            return True, "premium"

        if row["daily_date"] != today:
            return True, "daily"

        if row["daily_count"] < daily_limit:
            return True, "daily"

        if row["credits"] > 0:
            return True, "credit"

        return False, "limit"


def consume(user_id: int, source: str):
    today = today_utc()
    with connect() as conn:
        _ensure_user(conn, user_id)
        if source == "premium":
            return
        if source == "daily":
            row = conn.execute(
                "SELECT daily_date FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
            if row["daily_date"] != today:
                conn.execute(
                    "UPDATE users SET daily_date = ?, daily_count = 1 WHERE user_id = ?",
                    (today, user_id)
                )
            else:
                conn.execute(
                    "UPDATE users SET daily_count = daily_count + 1 WHERE user_id = ?",
                    (user_id,)
                )
        elif source == "credit":
            conn.execute(
                "UPDATE users SET credits = credits - 1 WHERE user_id = ?",
                (user_id,)
            )


def add_credits(user_id: int, amount: int):
    with connect() as conn:
        _ensure_user(conn, user_id)
        conn.execute(
            "UPDATE users SET credits = credits + ? WHERE user_id = ?",
            (amount, user_id)
        )


def add_premium_days(user_id: int, days: int):
    now = int(time.time())
    with connect() as conn:
        _ensure_user(conn, user_id)
        row = conn.execute(
            "SELECT premium_until FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        current = row["premium_until"] or 0
        new_until = max(current, now) + days * 86400
        conn.execute(
            "UPDATE users SET premium_until = ? WHERE user_id = ?",
            (new_until, user_id)
        )


def get_user_status(user_id: int, daily_limit: int = 5):
    now = int(time.time())
    today = today_utc()
    with connect() as conn:
        _ensure_user(conn, user_id)
        user = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()

    if user["premium_until"] and user["premium_until"] > now:
        days_left = (user["premium_until"] - now) // 86400 + 1
        return {"type": "premium", "days_left": days_left, "credits": user["credits"]}

    daily_used = user["daily_count"] if user["daily_date"] == today else 0
    return {
        "type": "free",
        "daily_used": daily_used,
        "daily_limit": daily_limit,
        "credits": user["credits"]
    }


def get_history(user_id: int, limit: int = 12):
    with connect() as conn:
        rows = conn.execute(
            "SELECT role, content FROM history WHERE user_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def save_message(user_id: int, role: str, content: str):
    with connect() as conn:
        conn.execute(
            "INSERT INTO history (user_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (user_id, role, content, int(time.time()))
        )
        conn.execute("""
            DELETE FROM history WHERE user_id = ? AND id NOT IN (
                SELECT id FROM history WHERE user_id = ? ORDER BY id DESC LIMIT 24
            )
        """, (user_id, user_id))


def cache_get(key: str):
    with connect() as conn:
        row = conn.execute("SELECT content FROM cache WHERE key = ?", (key,)).fetchone()
        return row["content"] if row else None


def cache_set(key: str, content: str):
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO cache (key, content, created_at) VALUES (?, ?, ?)",
            (key, content, int(time.time()))
        )


def add_referral(new_user_id: int, referrer_id: int, bonus: int = 5) -> bool:
    if new_user_id == referrer_id:
        return False
    with connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM referrals WHERE user_id = ?", (new_user_id,)
        ).fetchone()
        if exists:
            return False
        conn.execute(
            "INSERT INTO referrals (user_id, referrer_id, created_at) VALUES (?, ?, ?)",
            (new_user_id, referrer_id, int(time.time()))
        )
        _ensure_user(conn, referrer_id)
        conn.execute(
            "UPDATE users SET credits = credits + ? WHERE user_id = ?",
            (bonus, referrer_id)
        )
    return True


def get_referral_count(user_id: int) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM referrals WHERE referrer_id = ?",
            (user_id,)
        ).fetchone()
        return row["cnt"] if row else 0
