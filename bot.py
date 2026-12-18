import asyncio
import os
import re
import tempfile

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import FSInputFile, Message
from yt_dlp import YoutubeDL

TOKEN = os.getenv("BOT_TOKEN")  # токен от @BotFather
MAX_SIZE = 50 * 1024 * 1024  # лимит Telegram для ботов: 50 МБ

TIKTOK_RE = re.compile(r"https?://(?:www\.|vm\.|vt\.|m\.)?tiktok\.com/\S+")

dp = Dispatcher()


def download_video(url: str, folder: str) -> str:
    """Скачивает видео через yt-dlp и возвращает путь к файлу."""
    opts = {
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "format": "best[ext=mp4]/best",
        "quiet": True,
        "noplaylist": True,
        "max_filesize": MAX_SIZE,
    }
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        return ydl.prepare_filename(info)


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer("Привет! Пришли ссылку на TikTok, и я отправлю видео без водяного знака.")


@dp.message(F.text.regexp(TIKTOK_RE))
async def handle_link(message: Message):
    url = TIKTOK_RE.search(message.text).group(0)
    status = await message.answer("Скачиваю...")

    with tempfile.TemporaryDirectory() as tmp:
        try:
            # yt-dlp синхронный, поэтому запускаем в отдельном потоке
            path = await asyncio.to_thread(download_video, url, tmp)
            if os.path.getsize(path) > MAX_SIZE:
                await status.edit_text("Видео слишком большое для отправки (больше 50 МБ).")
                return
            await message.answer_video(FSInputFile(path))
            await status.delete()
        except Exception:
            await status.edit_text("Не получилось скачать видео. Проверь ссылку или попробуй позже.")


@dp.message()
async def fallback(message: Message):
    await message.answer("Пришли ссылку на видео из TikTok.")


async def main():
    bot = Bot(TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
