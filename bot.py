"""
bot.py — MemeX: биржа мемов
Telegram-бот на aiogram 3.x + aiosqlite + APScheduler.
Токен: переменная окружения BOT_TOKEN.
"""

import asyncio
import logging
import os
import re
import string
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from apscheduler.schedulers.asyncio import AsyncIOScheduler

import database as db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
if not BOT_TOKEN:
    raise RuntimeError("Переменная окружения BOT_TOKEN не задана!")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

# ─────────────────────────────────────────────
# Вспомогательные функции
# ─────────────────────────────────────────────

GROUP_TYPES = {ChatType.GROUP, ChatType.SUPERGROUP}


def only_group(func):
    """Декоратор: команда только в группах."""
    async def wrapper(message: Message, *args, **kwargs):
        if message.chat.type not in GROUP_TYPES:
            await message.answer("⚠️ Эта команда работает только в групповых чатах.")
            return
        return await func(message, *args, **kwargs)
    wrapper.__name__ = func.__name__
    return wrapper


def tokenize(text: str) -> list[str]:
    """Разбить текст на слова, убрать пунктуацию, привести к нижнему регистру."""
    translator = str.maketrans("", "", string.punctuation + "«»—…""''")
    clean = text.translate(translator)
    return [w.lower() for w in clean.split() if w]


def ascii_chart(prices: list[float], width: int = 24, height: int = 8) -> str:
    """ASCII-спарклайн из price_history."""
    bars = "▁▂▃▄▅▆▇█"
    if not prices:
        return "<i>Нет данных о ценах</i>"
    mn, mx = min(prices), max(prices)
    span = mx - mn or 1
    chars = []
    for p in prices[-width:]:
        idx = int((p - mn) / span * (len(bars) - 1))
        chars.append(bars[idx])
    return "".join(chars)


def fmt_money(v: float) -> str:
    return f"{round(v, 2):.2f}"


async def ensure_registered(message: Message) -> bool:
    """Убедиться, что пользователь зарегистрирован. Если нет — попросить /start."""
    user = await db.get_user(message.from_user.id)
    if not user:
        await message.answer("Ты ещё не зарегистрирован. Напиши /start чтобы начать.")
        return False
    # Обновляем username на случай, если он изменился
    await db.update_username(message.from_user.id, message.from_user.username or "")
    return True


# ─────────────────────────────────────────────
# /start
# ─────────────────────────────────────────────

@dp.message(Command("start"))
async def cmd_start(message: Message):
    uid = message.from_user.id
    uname = message.from_user.username or ""
    user = await db.get_user(uid)

    if not user:
        await db.register_user(uid, uname)
        text = (
            "🚀 <b>Добро пожаловать на MemeX — биржу мемов!</b>\n\n"
            "Правила игры:\n"
            "• Каждое слово в чате может стать акцией\n"
            "• Чем чаще слово упоминается, тем выше цена акции\n"
            "• Покупай акции дёшево, продавай дорого\n"
            "• Зарабатывай дивиденды на топовых мемах\n\n"
            f"💰 Стартовый баланс: <b>1000.00 монет</b>\n\n"
            "Используй /help для списка команд.\n"
            "Для IPO (листинг акции) — /ipo &lt;слово&gt; &lt;$ТИКЕР&gt;"
        )
    else:
        balance = await db.get_balance(uid)
        portfolio = await db.get_portfolio(uid)
        port_value = sum(r["quantity"] * r["current_price"] for r in portfolio)
        text = (
            f"👋 Снова привет, <b>{message.from_user.full_name}</b>!\n\n"
            f"💰 Баланс: <b>{fmt_money(balance)} монет</b>\n"
            f"📊 Стоимость портфеля: <b>{fmt_money(port_value)} монет</b>\n"
            f"🏦 Общий капитал: <b>{fmt_money(balance + port_value)} монет</b>"
        )
    await message.answer(text)


# ─────────────────────────────────────────────
# /balance
# ─────────────────────────────────────────────

@dp.message(Command("balance"))
async def cmd_balance(message: Message):
    if not await ensure_registered(message):
        return
    balance = await db.get_balance(message.from_user.id)
    await message.answer(f"💰 Твой баланс: <b>{fmt_money(balance)} монет</b>")


# ─────────────────────────────────────────────
# /market
# ─────────────────────────────────────────────

@dp.message(Command("market"))
@only_group
async def cmd_market(message: Message):
    if not await ensure_registered(message):
        return
    stocks = await db.get_top_stocks(10)
    if not stocks:
        await message.answer("📭 Акций пока нет. Создай первую через /ipo")
        return
    lines = ["📈 <b>Рынок MemeX — топ-10 акций</b>\n"]
    for s in stocks:
        lines.append(
            f"<code>${s['ticker']:<6}</code> | "
            f"<code>{s['word']:<15}</code> | "
            f"<b>{fmt_money(s['current_price'])}</b> монет | "
            f"👁 {s['mentions_24h']} за 24ч"
        )
    await message.answer("\n".join(lines))


# ─────────────────────────────────────────────
# /price $ТИКЕР
# ─────────────────────────────────────────────

@dp.message(Command("price"))
@only_group
async def cmd_price(message: Message, command: CommandObject):
    if not await ensure_registered(message):
        return
    args = (command.args or "").strip().split()
    if not args:
        await message.answer("❌ Укажи тикер: <code>/price $ТИКЕР</code>")
        return
    ticker = args[0].lstrip("$").upper()
    stock = await db.get_stock(ticker)
    if not stock:
        await message.answer(f"❌ Акция <code>${ticker}</code> не найдена.")
        return

    history = await db.get_price_history(ticker, 24)
    prices = [r["price"] for r in history]
    chart = ascii_chart(prices)

    text = (
        f"📊 <b>${stock['ticker']}</b> — <i>{stock['word']}</i>\n\n"
        f"💵 Текущая цена: <b>{fmt_money(stock['current_price'])} монет</b>\n"
        f"👁 Упоминаний за 24ч: <b>{stock['mentions_24h']}</b>\n"
        f"⚡ Упоминаний за 1ч: <b>{stock['mentions_1h']}</b>\n\n"
        f"<b>График (последние {len(prices)} точек):</b>\n"
        f"<code>{chart}</code>"
    )
    await message.answer(text)


# ─────────────────────────────────────────────
# /portfolio
# ─────────────────────────────────────────────

@dp.message(Command("portfolio"))
@only_group
async def cmd_portfolio(message: Message):
    if not await ensure_registered(message):
        return
    uid = message.from_user.id
    portfolio = await db.get_portfolio(uid)
    balance = await db.get_balance(uid)

    if not portfolio:
        await message.answer(
            f"📂 Твой портфель пуст.\n💰 Баланс: <b>{fmt_money(balance)} монет</b>"
        )
        return

    lines = ["📂 <b>Твой портфель</b>\n"]
    total_value = 0.0
    for row in portfolio:
        pos_value = row["quantity"] * row["current_price"]
        total_value += pos_value
        lines.append(
            f"<code>${row['ticker']:<6}</code> × {row['quantity']:>5} шт."
            f"  @ {fmt_money(row['current_price'])}"
            f"  = <b>{fmt_money(pos_value)}</b>"
        )

    lines.append(f"\n📊 Стоимость портфеля: <b>{fmt_money(total_value)} монет</b>")
    lines.append(f"💰 Баланс: <b>{fmt_money(balance)} монет</b>")
    lines.append(f"🏦 Общий капитал: <b>{fmt_money(balance + total_value)} монет</b>")
    await message.answer("\n".join(lines))


# ─────────────────────────────────────────────
# /top
# ─────────────────────────────────────────────

@dp.message(Command("top"))
@only_group
async def cmd_top(message: Message):
    if not await ensure_registered(message):
        return
    users = await db.get_all_users()
    leaderboard = []
    for user in users:
        portfolio = await db.get_portfolio(user["user_id"])
        port_value = sum(r["quantity"] * r["current_price"] for r in portfolio)
        capital = round(user["balance"] + port_value, 2)
        leaderboard.append((user["username"] or str(user["user_id"]), capital))

    leaderboard.sort(key=lambda x: x[1], reverse=True)
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Лидерборд MemeX</b>\n"]
    for i, (uname, capital) in enumerate(leaderboard[:10], 1):
        medal = medals[i - 1] if i <= 3 else f"{i}."
        lines.append(f"{medal} <b>@{uname}</b> — {fmt_money(capital)} монет")
    await message.answer("\n".join(lines))


# ─────────────────────────────────────────────
# /ipo <слово> <$ТИКЕР>
# ─────────────────────────────────────────────

IPO_COST = 200
FOUNDER_SHARES = 100

@dp.message(Command("ipo"))
@only_group
async def cmd_ipo(message: Message, command: CommandObject):
    if not await ensure_registered(message):
        return
    uid = message.from_user.id
    args = (command.args or "").strip().split()
    if len(args) < 2:
        await message.answer(
            "❌ Формат: <code>/ipo &lt;слово&gt; &lt;$ТИКЕР&gt;</code>\n"
            "Пример: <code>/ipo котик $CAT</code>"
        )
        return

    word, raw_ticker = args[0], args[1].lstrip("$")

    # Валидация слова
    if not re.fullmatch(r"[a-zA-Zа-яёА-ЯЁ]{2,20}", word):
        await message.answer(
            "❌ Слово должно содержать только буквы (2–20 символов), без цифр и пробелов."
        )
        return

    # Валидация тикера
    if not re.fullmatch(r"[A-Za-z]{2,5}", raw_ticker):
        await message.answer(
            "❌ Тикер — 2–5 латинских букв без цифр и символов."
        )
        return

    ticker = raw_ticker.upper()
    word = word.lower()

    # Проверка уникальности
    if await db.get_stock(ticker):
        await message.answer(f"❌ Тикер <code>${ticker}</code> уже существует.")
        return
    if await db.get_stock_by_word(word):
        await message.answer(f"❌ Слово «{word}» уже торгуется на бирже.")
        return

    # Проверка баланса
    balance = await db.get_balance(uid)
    if balance < IPO_COST:
        await message.answer(
            f"❌ Недостаточно монет. IPO стоит <b>{IPO_COST} монет</b>. "
            f"Твой баланс: <b>{fmt_money(balance)}</b>."
        )
        return

    # Создаём акцию
    await db.adjust_balance(uid, -IPO_COST)
    await db.create_stock(ticker, word, uid)
    await db.upsert_position(uid, ticker, FOUNDER_SHARES)

    await message.answer(
        f"🎉 <b>IPO успешно!</b>\n\n"
        f"📌 Слово: <b>{word}</b>\n"
        f"🏷 Тикер: <code>${ticker}</code>\n"
        f"💸 Стоимость IPO: <b>{IPO_COST} монет</b>\n"
        f"🎁 Тебе зачислено <b>{FOUNDER_SHARES} акций</b> основателя.\n\n"
        f"Теперь каждое упоминание слова «{word}» в чате поднимает цену акции!"
    )


# ─────────────────────────────────────────────
# /buy $ТИКЕР <количество>
# ─────────────────────────────────────────────

COMMISSION = 0.05  # 5%
MAX_OWNERSHIP = 0.30  # 30%

@dp.message(Command("buy"))
@only_group
async def cmd_buy(message: Message, command: CommandObject):
    if not await ensure_registered(message):
        return
    uid = message.from_user.id
    args = (command.args or "").strip().split()
    if len(args) < 2:
        await message.answer("❌ Формат: <code>/buy $ТИКЕР &lt;количество&gt;</code>")
        return

    ticker = args[0].lstrip("$").upper()
    try:
        qty = int(args[1])
        assert qty > 0
    except (ValueError, AssertionError):
        await message.answer("❌ Количество должно быть целым положительным числом.")
        return

    stock = await db.get_stock(ticker)
    if not stock:
        await message.answer(f"❌ Акция <code>${ticker}</code> не найдена.")
        return

    # Проверка лимита 30%
    current_owned = (await db.get_position(uid, ticker) or {"quantity": 0})["quantity"]
    if (current_owned + qty) > stock["total_supply"] * MAX_OWNERSHIP:
        max_can_buy = int(stock["total_supply"] * MAX_OWNERSHIP) - current_owned
        await message.answer(
            f"❌ Нельзя владеть более 30% акций одного тикера ({int(stock['total_supply'] * MAX_OWNERSHIP)} шт.).\n"
            f"Ты можешь купить ещё максимум <b>{max(0, max_can_buy)}</b> шт."
        )
        return

    cost = round(stock["current_price"] * qty * (1 + COMMISSION), 2)
    balance = await db.get_balance(uid)
    if balance < cost:
        await message.answer(
            f"❌ Недостаточно монет.\n"
            f"Нужно: <b>{fmt_money(cost)}</b> (с комиссией 5%)\n"
            f"Твой баланс: <b>{fmt_money(balance)}</b>"
        )
        return

    await db.adjust_balance(uid, -cost)
    await db.upsert_position(uid, ticker, qty)
    await message.answer(
        f"✅ Куплено <b>{qty}</b> акций <code>${ticker}</code>\n"
        f"💸 Списано: <b>{fmt_money(cost)} монет</b> (с комиссией 5%)\n"
        f"💰 Остаток: <b>{fmt_money(balance - cost)} монет</b>"
    )


# ─────────────────────────────────────────────
# /sell $ТИКЕР <количество>
# ─────────────────────────────────────────────

@dp.message(Command("sell"))
@only_group
async def cmd_sell(message: Message, command: CommandObject):
    if not await ensure_registered(message):
        return
    uid = message.from_user.id
    args = (command.args or "").strip().split()
    if len(args) < 2:
        await message.answer("❌ Формат: <code>/sell $ТИКЕР &lt;количество&gt;</code>")
        return

    ticker = args[0].lstrip("$").upper()
    try:
        qty = int(args[1])
        assert qty > 0
    except (ValueError, AssertionError):
        await message.answer("❌ Количество должно быть целым положительным числом.")
        return

    stock = await db.get_stock(ticker)
    if not stock:
        await message.answer(f"❌ Акция <code>${ticker}</code> не найдена.")
        return

    pos = await db.get_position(uid, ticker)
    owned = pos["quantity"] if pos else 0
    if owned < qty:
        await message.answer(
            f"❌ У тебя только <b>{owned}</b> акций <code>${ticker}</code>."
        )
        return

    proceeds = round(stock["current_price"] * qty * (1 - COMMISSION), 2)
    await db.upsert_position(uid, ticker, -qty)
    await db.adjust_balance(uid, proceeds)
    balance = await db.get_balance(uid)
    await message.answer(
        f"✅ Продано <b>{qty}</b> акций <code>${ticker}</code>\n"
        f"💰 Получено: <b>{fmt_money(proceeds)} монет</b> (минус комиссия 5%)\n"
        f"💰 Баланс: <b>{fmt_money(balance)} монет</b>"
    )


# ─────────────────────────────────────────────
# /insider @username
# ─────────────────────────────────────────────

INSIDER_COST = 150

@dp.message(Command("insider"))
@only_group
async def cmd_insider(message: Message, command: CommandObject):
    if not await ensure_registered(message):
        return
    uid = message.from_user.id
    args = (command.args or "").strip().split()
    if not args:
        await message.answer("❌ Формат: <code>/insider @username</code>")
        return

    target_username = args[0].lstrip("@")
    target = await db.get_user_by_username(target_username)
    if not target:
        await message.answer(
            f"❌ Пользователь <b>@{target_username}</b> не зарегистрирован на бирже."
        )
        return

    if target["user_id"] == uid:
        await message.answer("🤔 Зачем платить за просмотр своего же портфеля? Используй /portfolio")
        return

    balance = await db.get_balance(uid)
    if balance < INSIDER_COST:
        await message.answer(
            f"❌ Недостаточно монет. Инсайд стоит <b>{INSIDER_COST} монет</b>.\n"
            f"Твой баланс: <b>{fmt_money(balance)}</b>."
        )
        return

    await db.adjust_balance(uid, -INSIDER_COST)

    portfolio = await db.get_portfolio(target["user_id"])
    if not portfolio:
        portfolio_text = "<i>Портфель пуст</i>"
    else:
        lines = []
        for row in portfolio:
            lines.append(f"<code>${row['ticker']:<6}</code> × <b>{row['quantity']}</b> шт.")
        portfolio_text = "\n".join(lines)

    await message.answer(
        f"🕵️ <b>Инсайд по @{target_username}</b>\n\n"
        f"{portfolio_text}\n\n"
        f"💸 Списано <b>{INSIDER_COST} монет</b> за инсайд."
    )

    # Уведомляем «жертву»
    try:
        await bot.send_message(
            target["user_id"],
            "👀 <b>Кто-то изучил твой инвестиционный портфель</b>"
        )
    except Exception as e:
        logger.warning("Не удалось отправить уведомление инсайда: %s", e)


# ─────────────────────────────────────────────
# /help
# ─────────────────────────────────────────────

@dp.message(Command("help"))
async def cmd_help(message: Message):
    text = (
        "📖 <b>Команды MemeX</b>\n\n"
        "🌐 <i>Везде:</i>\n"
        "/start — регистрация / статус аккаунта\n"
        "/balance — твой баланс монет\n"
        "/help — этот список\n\n"
        "📊 <i>Только в группах:</i>\n"
        "/market — топ-10 акций рынка\n"
        "/price $ТИКЕР — цена и график акции\n"
        "/portfolio — твой инвестиционный портфель\n"
        "/top — лидерборд по капиталу\n\n"
        "💼 <i>Торговля:</i>\n"
        "/ipo &lt;слово&gt; &lt;$ТИКЕР&gt; — листинг акции (200 монет)\n"
        "/buy $ТИКЕР &lt;кол-во&gt; — покупка (комиссия +5%)\n"
        "/sell $ТИКЕР &lt;кол-во&gt; — продажа (комиссия -5%)\n"
        "/insider @username — посмотреть чужой портфель (150 монет)\n\n"
        "⚙️ <i>Механики:</i>\n"
        "• Чем чаще слово упоминается в чате — тем дороже акция\n"
        "• Топ-3 акции по упоминаниям платят дивиденды каждые 24ч\n"
        "• Активные участники (10+ сообщений в день) получают +50 монет\n"
        "• Акции без упоминаний 48ч автоматически делистируются"
    )
    await message.answer(text)


# ─────────────────────────────────────────────
# Обработчик обычных сообщений — слежка за словами
# ─────────────────────────────────────────────

# Кэш слов для избежания постоянных запросов к БД
_word_cache: dict[str, str] = {}   # word -> ticker
_cache_dirty = True


async def _refresh_word_cache():
    global _word_cache, _cache_dirty
    stocks = await db.get_all_stocks()
    _word_cache = {s["word"]: s["ticker"] for s in stocks}
    _cache_dirty = False


@dp.message(F.text & F.chat.type.in_({"group", "supergroup"}))
async def on_group_message(message: Message):
    global _cache_dirty

    # Игнорируем команды
    if message.text and message.text.startswith("/"):
        return

    uid = message.from_user.id
    chat_id = message.chat.id

    # Активность пользователя (регистрируем только зарег. юзеров)
    user = await db.get_user(uid)
    if user:
        await db.increment_activity(uid, chat_id)

    # Обновляем кэш слов если нужно
    if _cache_dirty:
        await _refresh_word_cache()

    if not _word_cache:
        return

    words = tokenize(message.text or "")
    triggered = set()
    for word in words:
        if word in _word_cache and word not in triggered:
            ticker = _word_cache[word]
            await db.increment_mentions(ticker)
            triggered.add(word)


# ─────────────────────────────────────────────
# APScheduler — фоновые задачи
# ─────────────────────────────────────────────

async def task_recalc_prices():
    """Каждые 30 минут: пересчёт цен."""
    try:
        await db.recalc_prices()
        logger.info("Цены пересчитаны.")
    except Exception as e:
        logger.error("Ошибка пересчёта цен: %s", e)


async def task_decay():
    """Каждые 6 часов: затухание упоминаний."""
    try:
        await db.decay_mentions()
        logger.info("Decay выполнен.")
    except Exception as e:
        logger.error("Ошибка decay: %s", e)


async def task_dividends():
    """Каждые 24 часа: дивиденды топ-3 акций."""
    try:
        top3 = await db.get_top3_by_mentions()
        for stock in top3:
            holders = await db.get_holders(stock["ticker"])
            for holder in holders:
                dividend = round(holder["quantity"] * 0.5, 2)
                if dividend > 0:
                    await db.adjust_balance(holder["user_id"], dividend)
                    try:
                        await bot.send_message(
                            holder["user_id"],
                            f"💰 <b>Дивиденды!</b>\n"
                            f"По акции <code>${stock['ticker']}</code> "
                            f"начислено <b>{fmt_money(dividend)} монет</b> "
                            f"({holder['quantity']} шт. × 0.5)"
                        )
                    except Exception:
                        pass
        logger.info("Дивиденды выплачены.")
    except Exception as e:
        logger.error("Ошибка выплаты дивидендов: %s", e)


async def task_delist():
    """Каждые 48 часов: делистинг мёртвых акций."""
    global _cache_dirty
    try:
        stale = await db.get_stale_stocks(48)
        for stock in stale:
            await db.delete_stock(stock["ticker"])
            _cache_dirty = True
            try:
                await bot.send_message(
                    stock["founder_id"],
                    f"📉 <b>Делистинг!</b>\n"
                    f"Акция <code>${stock['ticker']}</code> ({stock['word']}) "
                    f"была удалена с биржи из-за отсутствия упоминаний более 48 часов."
                )
            except Exception:
                pass
        if stale:
            logger.info("Делистинг: удалено %d акций.", len(stale))
    except Exception as e:
        logger.error("Ошибка делистинга: %s", e)


async def task_activity_bonus():
    """Каждые 24 часа: бонус активным пользователям."""
    try:
        active = await db.get_active_users(10)
        for row in active:
            await db.adjust_balance(row["user_id"], 50)
            try:
                await bot.send_message(
                    row["user_id"],
                    "🎁 <b>Бонус активности!</b>\nТы написал 10+ сообщений за день "
                    "— получи <b>50 монет</b>!"
                )
            except Exception:
                pass
        logger.info("Бонус активности выдан %d пользователям.", len(active))
    except Exception as e:
        logger.error("Ошибка бонуса активности: %s", e)


def setup_scheduler() -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(task_recalc_prices,   "interval", minutes=30,  id="recalc")
    scheduler.add_job(task_decay,           "interval", hours=6,     id="decay")
    scheduler.add_job(task_dividends,       "interval", hours=24,    id="dividends")
    scheduler.add_job(task_delist,          "interval", hours=48,    id="delist")
    scheduler.add_job(task_activity_bonus,  "interval", hours=24,    id="activity")
    return scheduler


# ─────────────────────────────────────────────
# Точка входа
# ─────────────────────────────────────────────

async def main():
    await db.init_db()
    # Первичный прогрев кэша слов
    await _refresh_word_cache()

    scheduler = setup_scheduler()
    scheduler.start()
    logger.info("APScheduler запущен.")

    logger.info("Бот запускается...")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        scheduler.shutdown()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
