import asyncio
import os
import re
import sqlite3
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone

import imageio_ffmpeg
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from yt_dlp import YoutubeDL

TOKEN = os.getenv("BOT_TOKEN")  # токен от @BotFather
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))  # твой Telegram ID, для команды /stats
MAX_SIZE = 50 * 1024 * 1024  # лимит Telegram для ботов: 50 МБ

# ссылки на TikTok и Instagram
URL_RE = re.compile(
    r"https?://(?:www\.|vm\.|vt\.|m\.)?(?:tiktok\.com|instagram\.com)/\S+"
)

# ffmpeg нужен, чтобы вытащить звук из видео (ставится вместе с imageio-ffmpeg)
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

# короткий ключ -> ссылка, чтобы кнопка "музыка" знала, откуда качать
links: dict[str, str] = {}

# ---------- статистика ----------
DB = sqlite3.connect("stats.db", check_same_thread=False)
DB.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, first_seen TEXT)")
DB.execute("CREATE TABLE IF NOT EXISTS events (kind TEXT, day TEXT)")
DB.commit()


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def track_user(user_id: int) -> None:
    DB.execute("INSERT OR IGNORE INTO users VALUES (?, ?)", (user_id, today()))
    DB.commit()


def track_event(kind: str) -> None:
    DB.execute("INSERT INTO events VALUES (?, ?)", (kind, today()))
    DB.commit()


def count(sql: str, *args) -> int:
    return DB.execute(sql, args).fetchone()[0]


def build_stats() -> str:
    t = today()
    return (
        "📊 Статистика (дни по UTC)\n\n"
        f"Пользователей всего: {count('SELECT COUNT(*) FROM users')}\n"
        f"Новых сегодня: {count('SELECT COUNT(*) FROM users WHERE first_seen=?', t)}\n\n"
        f"Видео всего: {count('SELECT COUNT(*) FROM events WHERE kind=?', 'video')}\n"
        f"Видео сегодня: {count('SELECT COUNT(*) FROM events WHERE kind=? AND day=?', 'video', t)}\n\n"
        f"Музыки всего: {count('SELECT COUNT(*) FROM events WHERE kind=?', 'audio')}\n"
        f"Музыки сегодня: {count('SELECT COUNT(*) FROM events WHERE kind=? AND day=?', 'audio', t)}"
    )


dp = Dispatcher()


def download_video(url: str, folder: str) -> str:
    """Скачивает видео и возвращает путь к файлу."""
    opts = {
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "format": "best[ext=mp4]/best",
        "quiet": True,
        "noplaylist": True,
        "max_filesize": MAX_SIZE,
        "ffmpeg_location": FFMPEG,
    }
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        return ydl.prepare_filename(info)


def download_audio(url: str, folder: str) -> str:
    """Скачивает ролик и достаёт из него звук в mp3."""
    opts = {
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "format": "bestaudio/best",
        "quiet": True,
        "noplaylist": True,
        "ffmpeg_location": FFMPEG,
    }
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        src = ydl.prepare_filename(info)

    out = os.path.join(folder, "music.mp3")
    subprocess.run(
        [FFMPEG, "-y", "-i", src, "-vn", "-codec:a", "libmp3lame", "-q:a", "2", out],
        check=True,
        capture_output=True,
    )
    return out


@dp.message(CommandStart())
async def start(message: Message):
    track_user(message.from_user.id)
    await message.answer(
        "Привет! Пришли ссылку на видео из TikTok или Instagram, "
        "и я отправлю его без водяного знака. Под видео будет кнопка, "
        "чтобы скачать музыку отдельно."
    )


@dp.message(Command("myid"))
async def my_id(message: Message):
    await message.answer(f"Твой Telegram ID: {message.from_user.id}")


@dp.message(Command("stats"))
async def stats(message: Message):
    # статистику видит только владелец бота
    if ADMIN_ID == 0 or message.from_user.id != ADMIN_ID:
        return
    await message.answer(build_stats())


@dp.message(F.text.regexp(URL_RE))
async def handle_link(message: Message):
    track_user(message.from_user.id)
    url = URL_RE.search(message.text).group(0)
    status = await message.answer("Скачиваю...")

    with tempfile.TemporaryDirectory() as tmp:
        try:
            path = await asyncio.to_thread(download_video, url, tmp)
            if os.path.getsize(path) > MAX_SIZE:
                await status.edit_text("Видео слишком большое для отправки (больше 50 МБ).")
                return

            key = uuid.uuid4().hex[:10]
            links[key] = url
            if len(links) > 500:  # чтобы память не росла бесконечно
                links.pop(next(iter(links)))

            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🎵 Скачать музыку", callback_data=f"audio:{key}")]
                ]
            )
            await message.answer_video(FSInputFile(path), reply_markup=kb)
            track_event("video")
            await status.delete()
        except Exception:
            await status.edit_text(
                "Не получилось скачать видео. Проверь ссылку или попробуй позже. "
                "Instagram иногда блокирует скачивание."
            )


@dp.callback_query(F.data.startswith("audio:"))
async def handle_audio(callback: CallbackQuery):
    track_user(callback.from_user.id)
    key = callback.data.split(":", 1)[1]
    url = links.get(key)
    if not url:
        await callback.answer("Ссылка устарела, отправь её заново.", show_alert=True)
        return

    await callback.answer("Достаю музыку...")

    with tempfile.TemporaryDirectory() as tmp:
        try:
            path = await asyncio.to_thread(download_audio, url, tmp)
            if os.path.getsize(path) > MAX_SIZE:
                await callback.message.answer("Аудио слишком большое для отправки.")
                return
            await callback.message.answer_audio(FSInputFile(path))
            track_event("audio")
        except Exception:
            await callback.message.answer("Не получилось достать музыку из этого видео.")


@dp.message()
async def fallback(message: Message):
    await message.answer("Пришли ссылку на видео из TikTok или Instagram.")


async def main():
    bot = Bot(TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
