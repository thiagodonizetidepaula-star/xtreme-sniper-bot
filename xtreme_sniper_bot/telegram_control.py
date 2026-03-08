import os
import subprocess
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

load_dotenv()

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = str(os.getenv("TELEGRAM_CHAT_ID", "")).strip()
BOT_SCRIPT = os.getenv("BOT_SCRIPT", "xtreme_live_entry.py").strip()

process = None

def autorizado(update: Update) -> bool:
    return str(update.effective_chat.id) == CHAT_ID

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        await update.message.reply_text("Acesso negado.")
        return

    await update.message.reply_text(
        "🤖 Controle do robô\n\n"
        "/ligar - iniciar robô\n"
        "/desligar - parar robô\n"
        "/status - ver status"
    )

async def ligar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global process
    if not autorizado(update):
        await update.message.reply_text("Acesso negado.")
        return

    if process is None or process.poll() is not None:
        process = subprocess.Popen(["python", BOT_SCRIPT])
        await update.message.reply_text("✅ Robô iniciado.")
    else:
        await update.message.reply_text("⚠️ Robô já está rodando.")

async def desligar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global process
    if not autorizado(update):
        await update.message.reply_text("Acesso negado.")
        return

    if process and process.poll() is None:
        process.terminate()
        await update.message.reply_text("🛑 Robô parado.")
        process = None
    else:
        await update.message.reply_text("⚠️ Robô não está rodando.")

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global process
    if not autorizado(update):
        await update.message.reply_text("Acesso negado.")
        return

    if process and process.poll() is None:
        await update.message.reply_text("✅ Robô em execução.")
    else:
        await update.message.reply_text("❌ Robô parado.")

def main():
    if not TOKEN:
        raise ValueError("TELEGRAM_BOT_TOKEN não configurado.")
    if not CHAT_ID:
        raise ValueError("TELEGRAM_CHAT_ID não configurado.")

    app = ApplicationBuilder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ligar", ligar))
    app.add_handler(CommandHandler("desligar", desligar))
    app.add_handler(CommandHandler("status", status))

    print("Controle Telegram iniciado...")
    app.run_polling()

if __name__ == "__main__":
    main()
