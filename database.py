"""
database.py — MemeX биржа мемов
Вся работа с SQLite (aiosqlite).
"""

import aiosqlite
import logging
from datetime import datetime, timezone

DB_PATH = "memex.db"
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# Инициализация
# ─────────────────────────────────────────────

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript("""
            PRAGMA journal_mode=WAL;

            CREATE TABLE IF NOT EXISTS users (
                user_id     INTEGER PRIMARY KEY,
                username    TEXT,
                balance     REAL    DEFAULT 1000,
                registered_at TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS stocks (
                ticker      TEXT    PRIMARY KEY,
                word        TEXT    UNIQUE,
                founder_id  INTEGER,
                created_at  TIMESTAMP,
                total_supply INTEGER DEFAULT 1000,
                current_price REAL   DEFAULT 10,
                mentions_24h  INTEGER DEFAULT 0,
                mentions_1h   INTEGER DEFAULT 0,
                last_decay  TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS portfolios (
                user_id  INTEGER,
                ticker   TEXT,
                quantity INTEGER,
                PRIMARY KEY (user_id, ticker)
            );

            CREATE TABLE IF NOT EXISTS mentions_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker      TEXT,
                mentioned_at TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS price_history (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker      TEXT,
                price       REAL,
                recorded_at TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS activity_log (
                user_id       INTEGER,
                chat_id       INTEGER,
                date          DATE,
                message_count INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, chat_id, date)
            );

            CREATE INDEX IF NOT EXISTS idx_mentions_ticker   ON mentions_log(ticker);
            CREATE INDEX IF NOT EXISTS idx_price_hist_ticker ON price_history(ticker);
            CREATE INDEX IF NOT EXISTS idx_activity_date     ON activity_log(date);
        """)
        await db.commit()
    logger.info("БД инициализирована.")


# ─────────────────────────────────────────────
# Users
# ─────────────────────────────────────────────

async def get_user(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ) as cur:
            return await cur.fetchone()


async def register_user(user_id: int, username: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (user_id, username, balance, registered_at) "
            "VALUES (?, ?, 1000, ?)",
            (user_id, username, datetime.now(timezone.utc)),
        )
        await db.commit()


async def update_username(user_id: int, username: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET username = ? WHERE user_id = ?",
            (username, user_id),
        )
        await db.commit()


async def get_balance(user_id: int) -> float:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT balance FROM users WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0.0


async def adjust_balance(user_id: int, delta: float):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET balance = ROUND(balance + ?, 2) WHERE user_id = ?",
            (delta, user_id),
        )
        await db.commit()


async def get_user_by_username(username: str):
    uname = username.lstrip("@")
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM users WHERE username = ?", (uname,)
        ) as cur:
            return await cur.fetchone()


async def get_all_users():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users") as cur:
            return await cur.fetchall()


# ─────────────────────────────────────────────
# Stocks
# ─────────────────────────────────────────────

async def get_stock(ticker: str):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM stocks WHERE ticker = ?", (ticker.upper(),)
        ) as cur:
            return await cur.fetchone()


async def get_stock_by_word(word: str):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM stocks WHERE word = ?", (word.lower(),)
        ) as cur:
            return await cur.fetchone()


async def get_all_stocks():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM stocks") as cur:
            return await cur.fetchall()


async def get_top_stocks(limit: int = 10):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM stocks ORDER BY current_price DESC LIMIT ?", (limit,)
        ) as cur:
            return await cur.fetchall()


async def create_stock(ticker: str, word: str, founder_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO stocks (ticker, word, founder_id, created_at, total_supply, "
            "current_price, mentions_24h, mentions_1h, last_decay) "
            "VALUES (?, ?, ?, ?, 1000, 10, 0, 0, ?)",
            (
                ticker.upper(),
                word.lower(),
                founder_id,
                datetime.now(timezone.utc),
                datetime.now(timezone.utc),
            ),
        )
        await db.commit()


async def delete_stock(ticker: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM stocks WHERE ticker = ?", (ticker.upper(),))
        await db.execute("DELETE FROM portfolios WHERE ticker = ?", (ticker.upper(),))
        await db.commit()


async def increment_mentions(ticker: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE stocks SET mentions_24h = mentions_24h + 1, "
            "mentions_1h = mentions_1h + 1 WHERE ticker = ?",
            (ticker.upper(),),
        )
        await db.execute(
            "INSERT INTO mentions_log (ticker, mentioned_at) VALUES (?, ?)",
            (ticker.upper(), datetime.now(timezone.utc)),
        )
        await db.commit()


async def recalc_prices():
    """Пересчёт цен по формуле + запись в price_history."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT ticker, mentions_24h, mentions_1h FROM stocks") as cur:
            rows = await cur.fetchall()
        now = datetime.now(timezone.utc)
        for row in rows:
            new_price = max(5.0, 10 + row["mentions_24h"] * 2 + row["mentions_1h"] * 10)
            new_price = round(new_price, 2)
            await db.execute(
                "UPDATE stocks SET current_price = ? WHERE ticker = ?",
                (new_price, row["ticker"]),
            )
            await db.execute(
                "INSERT INTO price_history (ticker, price, recorded_at) VALUES (?, ?, ?)",
                (row["ticker"], new_price, now),
            )
        await db.commit()


async def decay_mentions():
    """Каждые 6 часов: mentions_24h *= 0.85, mentions_1h = 0."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE stocks SET "
            "mentions_24h = CAST(ROUND(mentions_24h * 0.85) AS INTEGER), "
            "mentions_1h = 0, "
            "last_decay = ?",
            (datetime.now(timezone.utc),),
        )
        await db.commit()


async def get_price_history(ticker: str, limit: int = 24):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT price, recorded_at FROM price_history "
            "WHERE ticker = ? ORDER BY recorded_at DESC LIMIT ?",
            (ticker.upper(), limit),
        ) as cur:
            rows = await cur.fetchall()
    return list(reversed(rows))


async def get_stale_stocks(hours: int = 48):
    """Акции с mentions_24h == 0 и возрастом > hours часов."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM stocks WHERE mentions_24h = 0 "
            "AND created_at <= datetime('now', ?)",
            (f"-{hours} hours",),
        ) as cur:
            return await cur.fetchall()


# ─────────────────────────────────────────────
# Portfolios
# ─────────────────────────────────────────────

async def get_portfolio(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT p.ticker, p.quantity, s.current_price "
            "FROM portfolios p JOIN stocks s ON p.ticker = s.ticker "
            "WHERE p.user_id = ?",
            (user_id,),
        ) as cur:
            return await cur.fetchall()


async def get_position(user_id: int, ticker: str):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT quantity FROM portfolios WHERE user_id = ? AND ticker = ?",
            (user_id, ticker.upper()),
        ) as cur:
            return await cur.fetchone()


async def upsert_position(user_id: int, ticker: str, delta: int):
    """Добавить/убрать акции из портфеля. delta может быть отрицательным."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT quantity FROM portfolios WHERE user_id = ? AND ticker = ?",
            (user_id, ticker.upper()),
        ) as cur:
            row = await cur.fetchone()
        if row:
            new_qty = row[0] + delta
            if new_qty <= 0:
                await db.execute(
                    "DELETE FROM portfolios WHERE user_id = ? AND ticker = ?",
                    (user_id, ticker.upper()),
                )
            else:
                await db.execute(
                    "UPDATE portfolios SET quantity = ? WHERE user_id = ? AND ticker = ?",
                    (new_qty, user_id, ticker.upper()),
                )
        else:
            if delta > 0:
                await db.execute(
                    "INSERT INTO portfolios (user_id, ticker, quantity) VALUES (?, ?, ?)",
                    (user_id, ticker.upper(), delta),
                )
        await db.commit()


async def get_holders(ticker: str):
    """Все владельцы тикера (user_id, quantity)."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT user_id, quantity FROM portfolios WHERE ticker = ?",
            (ticker.upper(),),
        ) as cur:
            return await cur.fetchall()


async def total_owned(ticker: str) -> int:
    """Сколько акций тикера суммарно на руках у всех пользователей."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT COALESCE(SUM(quantity), 0) FROM portfolios WHERE ticker = ?",
            (ticker.upper(),),
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


# ─────────────────────────────────────────────
# Activity log
# ─────────────────────────────────────────────

async def increment_activity(user_id: int, chat_id: int):
    today = datetime.now(timezone.utc).date().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO activity_log (user_id, chat_id, date, message_count) "
            "VALUES (?, ?, ?, 1) "
            "ON CONFLICT(user_id, chat_id, date) DO UPDATE SET message_count = message_count + 1",
            (user_id, chat_id, today),
        )
        await db.commit()


async def get_active_users(min_messages: int = 10):
    """Пользователи с 10+ сообщениями за сегодня."""
    today = datetime.now(timezone.utc).date().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT DISTINCT user_id FROM activity_log "
            "WHERE date = ? AND message_count >= ?",
            (today, min_messages),
        ) as cur:
            return await cur.fetchall()


# ─────────────────────────────────────────────
# Дивиденды и делистинг (вспомогательные запросы)
# ─────────────────────────────────────────────

async def get_top3_by_mentions():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT ticker, current_price FROM stocks "
            "ORDER BY mentions_24h DESC LIMIT 3"
        ) as cur:
            return await cur.fetchall()
