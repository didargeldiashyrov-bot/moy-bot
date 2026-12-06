import logging
import sqlite3
import os
import threading
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    filters, ContextTypes, ConversationHandler
)

# === НАСТРОЙКИ (берутся из Render) ===
TOKEN = os.environ.get("TELEGRAM_TOKEN")
ADMIN_ID = int(os.environ.get("ADMIN_ID", 0))

# Состояния диалога
WAITING_SUM, WAITING_COMMENT = range(2)

logging.basicConfig(level=logging.INFO)

# --- Инициализация базы данных ---
def init_db():
    conn = sqlite3.connect('blacklist.db')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS scammers
                 (username TEXT PRIMARY KEY, added_by INTEGER, date_added TEXT)''')
    conn.commit()
    conn.close()

def is_scammer(username: str) -> bool:
    if not username:
        return False
    conn = sqlite3.connect('blacklist.db')
    c = conn.cursor()
    c.execute("SELECT 1 FROM scammers WHERE LOWER(username) = LOWER(?)", (username.lstrip('@'),))
    result = c.fetchone()
    conn.close()
    return result is not None

def add_scammer(username: str, admin_id: int):
    conn = sqlite3.connect('blacklist.db')
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO scammers (username, added_by, date_added) VALUES (?, ?, datetime('now'))",
              (username.lstrip('@'), admin_id))
    conn.commit()
    conn.close()

def remove_scammer(username: str):
    conn = sqlite3.connect('blacklist.db')
    c = conn.cursor()
    c.execute("DELETE FROM scammers WHERE LOWER(username) = LOWER(?)", (username.lstrip('@'),))
    conn.commit()
    conn.close()

# --- Команды управления списком ---
async def add_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    if not context.args:
        await update.message.reply_text("Использование: /add @username")
        return
    username = context.args[0]
    add_scammer(username, ADMIN_ID)
    await update.message.reply_text(f"✅ @{username.lstrip('@')} добавлен в чёрный список.")

async def remove_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    if not context.args:
        await update.message.reply_text("Использование: /remove @username")
        return
    username = context.args[0]
    remove_scammer(username)
    await update.message.reply_text(f"🗑 @{username.lstrip('@')} удалён из чёрного списка.")

async def list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    conn = sqlite3.connect('blacklist.db')
    c = conn.cursor()
    c.execute("SELECT username FROM scammers ORDER BY date_added DESC")
    rows = c.fetchall()
    conn.close()
    if not rows:
        await update.message.reply_text("Чёрный список пуст.")
        return
    text = "📋 Чёрный список:\n" + "\n".join([f"• @{r[0]}" for r in rows])
    await update.message.reply_text(text)

async def check_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    if not context.args:
        await update.message.reply_text("Использование: /check @username")
        return
    username = context.args[0].lstrip('@')
    if is_scammer(username):
        await update.message.reply_text(f"⚠️ @{username} НАЙДЕН в чёрном списке!")
    else:
        await update.message.reply_text(f"✅ @{username} чист.")

# --- Логика бота ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("📝 Отправить предложение", callback_data="new_offer")]]
    await update.message.reply_text(
        "Привет! Нажми кнопку ниже, чтобы отправить сумму.",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def new_offer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text("Введите сумму (только число):")
    return WAITING_SUM

async def get_sum(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if not text.replace('.', '', 1).isdigit():
        await update.message.reply_text("Пожалуйста, введите число (например, 5000).")
        return WAITING_SUM
    context.user_data['sum'] = text
    await update.message.reply_text("Отлично! Теперь напишите комментарий (или отправьте «-», чтобы пропустить):")
    return WAITING_COMMENT

async def get_comment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    comment = update.message.text
    if comment == "-": comment = "Без комментария"
    total_sum = context.user_data.get('sum', '?')
    username = user.username or user.full_name

    scam_flag = is_scammer(user.username)
    warning = "\n\n⚠️ **ВНИМАНИЕ: ЭТОТ ЧЕЛОВЕК В ЧЁРНОМ СПИСКЕ!**" if scam_flag else ""

    keyboard = [[
        InlineKeyboardButton("✅ Принять", callback_data=f"accept_{user.id}"),
        InlineKeyboardButton("❌ Отклонить", callback_data=f"reject_{user.id}")
    ]]
    await context.bot.send_message(
        chat_id=ADMIN_ID,
        text=(
            f"🔔 Новая заявка\n\n"
            f"💰 Сумма: {total_sum}\n"
            f"💬 Комментарий: {comment}\n"
            f"👤 Пользователь: @{username}"
            f"{warning}"
        ),
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown"
    )
    await update.message.reply_text("✅ Ваше предложение отправлено! Ожидайте решения.")
    context.user_data.clear()
    return ConversationHandler.END

async def handle_decision(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.from_user.id != ADMIN_ID: return
    action, user_id = query.data.split("_")
    user_id = int(user_id)
    if action == "accept":
        decision_text = "✅ Ваше предложение принято! Спасибо."
        admin_text = query.message.text + "\n\n✅ ВЫ ПРИНЯЛИ"
    else:
        decision_text = "❌ Ваше предложение отклонено."
        admin_text = query.message.text + "\n\n❌ ВЫ ОТКЛОНИЛИ"
    try:
        await context.bot.send_message(chat_id=user_id, text=decision_text)
    except Exception as e:
        logging.error(f"Не удалось отправить: {e}")
    await query.edit_message_text(text=admin_text, parse_mode="Markdown")

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Действие отменено.")
    return ConversationHandler.END

# --- Настройка запуска ---
def run_bot():
    if not TOKEN:
        print("ОШИБКА: Токен не найден. Добавь TELEGRAM_TOKEN в настройки Render.")
        return
    if not ADMIN_ID:
        print("ОШИБКА: ADMIN_ID не найден. Добавь ADMIN_ID в настройки Render.")
        return
        
    init_db()
    application = Application.builder().token(TOKEN).build()

    conv_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(new_offer, pattern="^new_offer$")],
        states={
            WAITING_SUM: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_sum)],
            WAITING_COMMENT: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_comment)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(conv_handler)
    application.add_handler(CallbackQueryHandler(handle_decision, pattern="^(accept|reject)_"))
    application.add_handler(CommandHandler("add", add_cmd))
    application.add_handler(CommandHandler("remove", remove_cmd))
    application.add_handler(CommandHandler("list", list_cmd))
    application.add_handler(CommandHandler("check", check_cmd))

    print("Бот запущен...")
    application.run_polling()

# --- Веб-сервер для Render ---
app = Flask(__name__)

@app.route('/')
def health():
    return "Bot is running"

if __name__ == "__main__":
    # Запускаем бота в фоне
    threading.Thread(target=run_bot).start()
    # Запускаем Flask, чтобы Render видел, что сервис работает
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
