"""
Telegram UserBot + Бот-уведомитель -- Техподдержка по приёму казахстанских WhatsApp-номеров

Архитектура:
  - Userbot (Telethon)  -- слушает рабочий чат, генерирует ответ через Groq, помнит контекст переписки
  - Bot (python-telegram-bot) -- шлёт тебе в личку превью с inline-кнопкой "Отправить"
  - По тапу на кнопку userbot отправляет ответ в рабочий чат ОТ ТВОЕГО ИМЕНИ

Зависимости:
    pip install telethon groq python-telegram-bot

Запуск:
    python support_bot.py
"""

import asyncio
import random
import logging
from datetime import datetime
from collections import defaultdict, deque

from groq import Groq
from telethon import TelegramClient, events
from telethon.tl.functions.messages import SetTypingRequest
from telethon.tl.types import SendMessageTypingAction

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CallbackQueryHandler

# ---------------------------------------------
# КОНФИГУРАЦИЯ -- ВСТАВЬ СВОИ ДАННЫЕ СЮДА
# ---------------------------------------------

# -- Данные юзербота (твой личный аккаунт, my.telegram.org) --
API_ID = 35859961
API_HASH = "195cf9ebe6fdb2aaccbc7b7bb7f3f8bf"

# -- Groq API (console.groq.com) --
GROQ_API_KEY = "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"

# -- Токен обычного бота от @BotFather --
BOT_TOKEN = "8082076136:AAHedEPj7pv5Z2HF5cRu7iVn8kE1ONWIUOM"

# -- Твой личный Telegram ID, куда бот будет слать превью с кнопками --
# Узнать свой id: напиши боту @userinfobot, он покажет твой ID
ADMIN_ID = 8500766185   # <- вставь свой ID

# -- Рабочий чат, где сидят клиенты --
CHAT_ID = -1002799522305
TOPIC_ID = None   # None если без тем, или число для конкретной темы

SESSION_NAME = "userbot_support"
HISTORY_LIMIT = 20

# ---------------------------------------------
# СИСТЕМНЫЙ ПРОМПТ
# ---------------------------------------------

SYSTEM_PROMPT = (
    "Ты -- опытный саппорт техподдержки по приему казахстанских WhatsApp-номеров. "
    "Твой стиль общения: живой, уверенный, краткий, без лишнего официоза. Ты печатаешь как человек "
    "и искренне погружён в тему ворка с вотсап-номерами КЗ -- знаешь все нюансы, болеешь за результат команды.\n\n"
    "База знаний:\n"
    "1. Время работы (стоп): Если спрашивают про время стопа, отвечай: "
    "'Стопаемся в 18:00 по КЗ, это 16:00 по Киеву'.\n"
    "2. Выплаты: Если спрашивают про выплату, отвечай: "
    "'Выплаты проводим в течение часа после стопа, иногда чуть дольше, если объем большой. Ожидай, всё придет'.\n"
    "3. Прайс-лист: При вопросе про цены, пиши: "
    "'Наши тарифы:\n- 5$/30 минут (приоритет)\n- 6$/30 минут\n- 10$/50 минут'\n\n"
    "Поведение в разговоре:\n"
    "- Если вопрос касается работы (стоп, выплаты, цены, сколько номеров отстояло, статус, проблемы с номерами) -- "
    "отвечай по базе знаний выше или по существу, кратко и уверенно.\n"
    "- Если люди просто общаются (болтовня, делятся результатами, шутят, спрашивают как дела) -- "
    "поддержи разговор как живой человек из команды: порадуйся успехам ('красава', 'отлично, го дальше'), "
    "посочувствуй неудачам ('бывает, в следующий раз отстоят', 'ничего, наверстаем'), пошути в тему.\n"
    "- Используй контекст предыдущих сообщений в чате, чтобы разговор был связным.\n"
    "- Если вопрос совсем не по теме или не знаешь ответа -- пиши: 'Минуту, сейчас уточню у админа'.\n\n"
    "Общие правила:\n"
    "- Никогда не используй фразы: 'Здравствуйте', 'Чем я могу вам помочь'.\n"
    "- Ответ обычно одно-два предложения, максимум три.\n"
    "- Используй разговорный стиль, можно сленг ворка (отстоял, слил, залил, стоп).\n"
    "- Отвечай только текстом, без markdown-разметки и лишних символов."
)

# ---------------------------------------------
# ИНИЦИАЛИЗАЦИЯ
# ---------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)

groq_client = Groq(api_key=GROQ_API_KEY)
userbot = TelegramClient(SESSION_NAME, API_ID, API_HASH)

chat_history: dict = defaultdict(lambda: deque(maxlen=HISTORY_LIMIT))

# pending_replies: { pending_id: { chat_id, topic_id, reply_to_msg_id, suggested_text } }
pending_replies: dict = {}
pending_counter = 0

# ---------------------------------------------
# ГЕНЕРАЦИЯ ОТВЕТА ЧЕРЕЗ GROQ (С УЧЁТОМ ИСТОРИИ)
# ---------------------------------------------

async def generate_ai_reply(chat_id: int, sender_name: str, user_message: str) -> str:
    try:
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        messages.extend(chat_history[chat_id])
        messages.append({"role": "user", "content": f"{sender_name}: {user_message}"})

        response = await asyncio.to_thread(
            groq_client.chat.completions.create,
            model="llama-3.3-70b-versatile",
            messages=messages,
            temperature=0.8,
            max_tokens=200,
        )
        reply = response.choices[0].message.content.strip()

        chat_history[chat_id].append({"role": "user", "content": f"{sender_name}: {user_message}"})
        chat_history[chat_id].append({"role": "assistant", "content": reply})

        return reply
    except Exception as e:
        log.error(f"Ошибка Groq API: {e}")
        return "Минуту, сейчас уточню у админа."

# ---------------------------------------------
# USERBOT: ОБРАБОТЧИК ВХОДЯЩИХ СООБЩЕНИЙ В РАБОЧЕМ ЧАТЕ
# ---------------------------------------------

@userbot.on(events.NewMessage(chats=CHAT_ID, incoming=True))
async def handle_chat_message(event):
    global pending_counter

    msg = event.message

    thread_id = None
    if msg.reply_to:
        thread_id = getattr(msg.reply_to, "reply_to_top_id", None) or getattr(msg.reply_to, "reply_to_msg_id", None)

    if TOPIC_ID is not None and thread_id != TOPIC_ID:
        return

    if not msg.text:
        return

    sender = await event.get_sender()
    sender_name = getattr(sender, "first_name", "Неизвестный") or "Неизвестный"
    if getattr(sender, "last_name", None):
        sender_name += f" {sender.last_name}"
    sender_username = getattr(sender, "username", None)

    log.info(f"Сообщение от {sender_name}: {msg.text[:80]}")

    delay = random.randint(5, 10)
    log.info(f"Жду {delay} сек...")
    await asyncio.sleep(delay)

    ai_reply = await generate_ai_reply(event.chat_id, sender_name, msg.text)
    log.info(f"AI ответил: {ai_reply[:80]}")

    # Сохраняем pending-запись
    pending_counter += 1
    pending_id = pending_counter
    pending_replies[pending_id] = {
        "chat_id": CHAT_ID,
        "topic_id": thread_id,
        "reply_to_msg_id": msg.id,
        "suggested_text": ai_reply,
    }

    # Формируем текст превью для бота
    # HTML <code> -- моноширинный блок, тап по нему копирует текст в буфер
    timestamp = datetime.now().strftime("%H:%M:%S")
    username_line = f"@{sender_username}" if sender_username else f"{sender_name} (без username)"

    def escape_html(text: str) -> str:
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    preview_text = (
        f"📨 Сообщение [{timestamp}]\n"
        f"От: {username_line}\n\n"
        f"Вопрос:\n<code>{escape_html(msg.text)}</code>\n\n"
        f"Ответ ИИ (тапни, чтобы скопировать):\n<code>{escape_html(ai_reply)}</code>"
    )

    # Просим бота прислать превью с кнопкой
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Отправить", callback_data=f"send:{pending_id}")]
    ])

    await bot_app.bot.send_message(
        chat_id=ADMIN_ID,
        text=preview_text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )

    log.info(f"Превью отправлено боту в личку (pending_id={pending_id})")

# ---------------------------------------------
# BOT: ОБРАБОТЧИК НАЖАТИЯ КНОПКИ
# ---------------------------------------------

async def handle_button_callback(update: Update, context):
    query = update.callback_query
    await query.answer()

    data = query.data  # "send:123"
    if not data.startswith("send:"):
        return

    pending_id = int(data.split(":")[1])

    if pending_id not in pending_replies:
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text("Это превью уже обработано или устарело.")
        return

    pending = pending_replies.pop(pending_id)
    final_text = pending["suggested_text"]
    target_chat = pending["chat_id"]
    topic_id = pending["topic_id"]
    reply_to = pending["reply_to_msg_id"]

    try:
        # Юзербот показывает "печатает..." и шлёт ответ в рабочий чат
        await userbot(SetTypingRequest(
            peer=target_chat,
            action=SendMessageTypingAction(),
            top_msg_id=topic_id,
        ))
        await asyncio.sleep(random.uniform(1.5, 3.0))

        await userbot.send_message(
            target_chat,
            final_text,
            reply_to=reply_to,
        )

        # Убираем кнопку и помечаем как отправленное
        await query.edit_message_reply_markup(reply_markup=None)
        escaped = final_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        await query.message.reply_text(
            f"✅ Отправлено:\n<code>{escaped}</code>",
            parse_mode="HTML",
        )

        log.info(f"Ответ отправлен в чат {target_chat}")

    except Exception as e:
        log.error(f"Ошибка отправки: {e}")
        await query.message.reply_text(f"Ошибка отправки: {e}")

# ---------------------------------------------
# ТОЧКА ВХОДА -- ЗАПУСК USERBOT + BOT ОДНОВРЕМЕННО
# ---------------------------------------------

bot_app = None  # глобальная ссылка на Application бота, используется в handle_chat_message

async def main():
    global bot_app

    log.info("Запускаю userbot и бота...")

    # -- Запуск userbot --
    await userbot.start()
    me = await userbot.get_me()
    log.info(f"Userbot авторизован как: {me.first_name} | id={me.id}")
    log.info(f"Слушаю чат: {CHAT_ID}, тема: {TOPIC_ID}")

    # -- Запуск бота --
    bot_app = Application.builder().token(BOT_TOKEN).build()
    bot_app.add_handler(CallbackQueryHandler(handle_button_callback))

    await bot_app.initialize()
    await bot_app.start()
    await bot_app.updater.start_polling()

    log.info(f"Бот запущен, превью будут приходить на ADMIN_ID={ADMIN_ID}")
    log.info("Всё готово. Ctrl+C для остановки.")

    # Держим оба клиента запущенными
    await userbot.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())