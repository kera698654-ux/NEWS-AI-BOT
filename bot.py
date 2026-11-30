import asyncio
import html
import logging
import os
import sqlite3
from datetime import datetime, timezone
from urllib.parse import urlencode

import feedparser
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = os.getenv("DB_PATH", "news_bot.sqlite3")
NEWS_LIMIT = 5
REFRESH_SECONDS = 60 * 60

CATEGORIES = {
    "world": ("🌍 Мир", "мировые новости"),
    "tech": ("💻 Технологии и ИИ", "технологии искусственный интеллект"),
    "business": ("💼 Бизнес и экономика", "бизнес экономика финансы"),
    "sport": ("⚽ Спорт", "спорт футбол хоккей"),
    "science": ("🔬 Наука и космос", "наука космос исследования"),
    "politics": ("🏛 Политика", "политика международные отношения"),
    "crypto": ("₿ Криптовалюты", "криптовалюты биткоин блокчейн"),
    "health": ("🧬 Медицина", "медицина здравоохранение научные открытия"),
}

def db():
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS subscriptions (
        user_id INTEGER PRIMARY KEY,
        category TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1
    )""")
    con.commit()
    return con

def menu():
    rows = []
    items = list(CATEGORIES.items())
    for i in range(0, len(items), 2):
        rows.append([
            InlineKeyboardButton(text=items[i][1][0], callback_data=f"cat:{items[i][0]}")
        ] + (
            [InlineKeyboardButton(text=items[i+1][1][0], callback_data=f"cat:{items[i+1][0]}")]
            if i + 1 < len(items) else []
        ))
    rows.append([InlineKeyboardButton(text="🔎 Найти новость", callback_data="search_help")])
    rows.append([InlineKeyboardButton(text="🔔 Уведомления: настройка", callback_data="notify_help")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def article_keyboard(category):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data=f"cat:{category}")],
        [InlineKeyboardButton(text="📚 Все темы", callback_data="menu")],
        [InlineKeyboardButton(text="🔔 Получать эту тему каждый час", callback_data=f"sub:{category}")],
        [InlineKeyboardButton(text="🔕 Выключить уведомления", callback_data="unsub")]
    ])

def fetch_news(query):
    params = urlencode({"q": query, "hl": "ru", "gl": "RU", "ceid": "RU:ru"})
    url = f"https://news.google.com/rss/search?{params}"
    feed = feedparser.parse(url)
    results = []
    for item in feed.entries[:NEWS_LIMIT]:
        link = item.get("link")
        if not link:
            continue
        results.append({
            "title": item.get("title", "Без заголовка"),
            "link": link,
            "published": item.get("published", "Дата не указана"),
        })
    return results

def render_news(category, articles):
    heading = CATEGORIES[category][0]
    lines = [f"<b>{heading}</b>", "<i>Подборка последних публикаций из Google News RSS</i>", ""]
    if not articles:
        lines.append("Не удалось найти публикации. Попробуй обновить подборку позже.")
    for i, a in enumerate(articles, 1):
        title = html.escape(a["title"])
        link = html.escape(a["link"], quote=True)
        published = html.escape(a["published"])
        lines += [f"<b>{i}. {title}</b>", f"🕒 {published}", f'<a href="{link}">Открыть источник</a>', ""]
    lines.append("<i>Заголовки и ссылки ведут к публикациям источников.</i>")
    return "\n".join(lines)

async def send_category(target, category, edit=False):
    articles = await asyncio.to_thread(fetch_news, CATEGORIES[category][1])
    text = render_news(category, articles)
    if edit:
        await target.message.edit_text(text, reply_markup=article_keyboard(category),
                                       parse_mode="HTML", disable_web_page_preview=True)
    else:
        await target.answer(text, reply_markup=article_keyboard(category),
                            parse_mode="HTML", disable_web_page_preview=True)

async def notification_worker(bot):
    while True:
        try:
            con = db()
            subscribers = con.execute(
                "SELECT user_id, category FROM subscriptions WHERE enabled=1"
            ).fetchall()
            con.close()
            for user_id, category in subscribers:
                if category not in CATEGORIES:
                    continue
                try:
                    articles = await asyncio.to_thread(fetch_news, CATEGORIES[category][1])
                    await bot.send_message(
                        user_id, render_news(category, articles),
                        parse_mode="HTML", disable_web_page_preview=True
                    )
                    await asyncio.sleep(0.05)
                except Exception:
                    logging.exception("Не удалось отправить уведомление пользователю %s", user_id)
        except Exception:
            logging.exception("Ошибка фоновой рассылки")
        await asyncio.sleep(REFRESH_SECONDS)

async def main():
    if not TOKEN:
        raise RuntimeError("Set BOT_TOKEN environment variable.")
    logging.basicConfig(level=logging.INFO)
    bot = Bot(TOKEN)
    dp = Dispatcher()

    @dp.message(CommandStart())
    async def start(message: Message):
        await message.answer(
            "👋 <b>NEWS AI BOT</b>\n\nВыбери тему — пришлю свежие публикации и ссылки на источники.",
            reply_markup=menu(), parse_mode="HTML"
        )

    @dp.message(Command("help"))
    async def help_cmd(message: Message):
        await message.answer(
            "Команды:\n/start — открыть меню\n/help — помощь\n"
            "Чтобы получать подборку каждый час, выбери тему и нажми кнопку уведомлений."
        )

    @dp.message(Command("stop"))
    async def stop_cmd(message: Message):
        con = db()
        con.execute("UPDATE subscriptions SET enabled=0 WHERE user_id=?", (message.from_user.id,))
        con.commit()
        con.close()
        await message.answer("🔕 Уведомления отключены.")

    @dp.message(F.text)
    async def text_search(message: Message):
        query = message.text.strip()
        if len(query) < 2:
            await message.answer("Напиши тему или ключевые слова для поиска.")
            return
        if query.startswith("/"):
            return
        await message.answer("🔎 Ищу свежие публикации…")
        articles = await asyncio.to_thread(fetch_news, query)
        await message.answer(
            render_news("world", articles).replace(CATEGORIES["world"][0], "🔎 Результаты поиска: " + html.escape(query), 1),
            parse_mode="HTML", disable_web_page_preview=True
        )

    @dp.callback_query(F.data == "menu")
    async def show_menu(callback: CallbackQuery):
        await callback.answer()
        await callback.message.edit_text("📚 <b>Выбери категорию новостей:</b>",
                                         reply_markup=menu(), parse_mode="HTML")

    @dp.callback_query(F.data == "search_help")
    async def search_help(callback: CallbackQuery):
        await callback.answer()
        await callback.message.answer("Отправь мне ключевые слова обычным сообщением, например: запуск новой ракеты.")

    @dp.callback_query(F.data == "notify_help")
    async def notify_help(callback: CallbackQuery):
        await callback.answer()
        await callback.message.answer("Выбери категорию и нажми «Получать эту тему каждый час». Отключить можно кнопкой или командой /stop.")

    @dp.callback_query(F.data.startswith("cat:"))
    async def choose_category(callback: CallbackQuery):
        category = callback.data.split(":", 1)[1]
        await callback.answer("Загружаю новости…")
        await send_category(callback, category, edit=True)

    @dp.callback_query(F.data.startswith("sub:"))
    async def subscribe(callback: CallbackQuery):
        category = callback.data.split(":", 1)[1]
        con = db()
        con.execute(
            "INSERT INTO subscriptions(user_id, category, enabled) VALUES(?,?,1) "
            "ON CONFLICT(user_id) DO UPDATE SET category=excluded.category, enabled=1",
            (callback.from_user.id, category)
        )
        con.commit()
        con.close()
        await callback.answer("Уведомления включены")
        await callback.message.answer(f"🔔 Готово! Буду присылать тему «{CATEGORIES[category][0]}» примерно раз в час.")

    @dp.callback_query(F.data == "unsub")
    async def unsubscribe(callback: CallbackQuery):
        con = db()
        con.execute("UPDATE subscriptions SET enabled=0 WHERE user_id=?", (callback.from_user.id,))
        con.commit()
        con.close()
        await callback.answer("Уведомления выключены")
        await callback.message.answer("🔕 Уведомления отключены. Включить снова можно в любой момент.")

    asyncio.create_task(notification_worker(bot))
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
