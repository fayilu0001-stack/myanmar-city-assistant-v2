import os
import sqlite3
import logging
import threading
import asyncio
from datetime import datetime
from functools import wraps

from flask import Flask, render_template, request, redirect, url_for, session, flash
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

# =========================================================
# Configuration
# =========================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.getenv("DATABASE_PATH", os.path.join(BASE_DIR, "citylife.db"))
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "change-this-password")
SECRET_KEY = os.getenv("SECRET_KEY", "please-change-this-secret-key")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger(__name__)

web = Flask(__name__)
web.secret_key = SECRET_KEY


# =========================================================
# Database
# =========================================================
def conn():
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS cities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS merchants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            city_id INTEGER,
            name TEXT NOT NULL,
            category TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            address TEXT DEFAULT '',
            description TEXT DEFAULT '',
            FOREIGN KEY(city_id) REFERENCES cities(id)
        );

        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            button_text TEXT DEFAULT '',
            button_url TEXT DEFAULT '',
            scheduled_at TEXT DEFAULT '',
            status TEXT DEFAULT 'draft',
            pinned INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            customer TEXT DEFAULT '',
            pickup TEXT DEFAULT '',
            destination TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            status TEXT DEFAULT '待处理',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS drivers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER UNIQUE,
            name TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            status TEXT DEFAULT 'offline',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            lang TEXT DEFAULT 'zh',
            username TEXT DEFAULT '',
            full_name TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """)
        db.commit()


def setting(key, default=""):
    with conn() as db:
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def save_setting(key, value):
    with conn() as db:
        db.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value)
        )
        db.commit()


init_db()


# =========================================================
# Admin login and dashboard
# =========================================================
def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("admin_logged_in"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped


@web.route("/health")
def health():
    return {"status": "ok", "service": "citylife-assistant"}


@web.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session["admin_logged_in"] = True
            return redirect(url_for("dashboard"))
        flash("账号或密码错误")
    return render_template("login.html")


@web.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@web.route("/")
@login_required
def dashboard():
    with conn() as db:
        counts = {
            "cities": db.execute("SELECT COUNT(*) FROM cities").fetchone()[0],
            "merchants": db.execute("SELECT COUNT(*) FROM merchants").fetchone()[0],
            "posts": db.execute("SELECT COUNT(*) FROM posts").fetchone()[0],
            "orders": db.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
            "pending_orders": db.execute(
                "SELECT COUNT(*) FROM orders WHERE status='待处理'"
            ).fetchone()[0],
        }
        latest_orders = db.execute(
            "SELECT * FROM orders ORDER BY id DESC LIMIT 10"
        ).fetchall()
    return render_template("dashboard.html", counts=counts, stats=counts,
                           latest_orders=latest_orders, orders=latest_orders)


# =========================================================
# Cities
# =========================================================
@web.route("/cities", methods=["GET", "POST"])
@login_required
def cities():
    with conn() as db:
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            if name:
                db.execute("INSERT INTO cities(name) VALUES(?)", (name,))
                db.commit()
                flash("城市添加成功")
            return redirect(url_for("cities"))
        rows = db.execute("SELECT * FROM cities ORDER BY id DESC").fetchall()
    return render_template("cities.html", cities=rows, rows=rows)


@web.route("/cities/delete/<int:i>", methods=["POST", "GET"])
@login_required
def delete_city(i):
    with conn() as db:
        db.execute("DELETE FROM merchants WHERE city_id=?", (i,))
        db.execute("DELETE FROM cities WHERE id=?", (i,))
        db.commit()
    return redirect(url_for("cities"))


# =========================================================
# Merchants
# =========================================================
@web.route("/merchants", methods=["GET", "POST"])
@login_required
def merchants():
    with conn() as db:
        if request.method == "POST":
            db.execute("""
                INSERT INTO merchants(city_id,name,category,phone,address,description)
                VALUES(?,?,?,?,?,?)
            """, (
                request.form.get("city_id") or None,
                request.form.get("name", "").strip(),
                request.form.get("category", "").strip(),
                request.form.get("phone", "").strip(),
                request.form.get("address", "").strip(),
                request.form.get("description", "").strip()
            ))
            db.commit()
            return redirect(url_for("merchants"))

        rows = db.execute("""
            SELECT m.*, c.name AS city_name
            FROM merchants m
            LEFT JOIN cities c ON c.id=m.city_id
            ORDER BY m.id DESC
        """).fetchall()
        city_rows = db.execute("SELECT * FROM cities ORDER BY name").fetchall()
    return render_template("merchants.html", merchants=rows, rows=rows,
                           cities=city_rows)


@web.route("/merchants/delete/<int:i>", methods=["POST", "GET"])
@login_required
def delete_merchant(i):
    with conn() as db:
        db.execute("DELETE FROM merchants WHERE id=?", (i,))
        db.commit()
    return redirect(url_for("merchants"))


# =========================================================
# Posts
# =========================================================
@web.route("/posts", methods=["GET", "POST"])
@login_required
def posts():
    with conn() as db:
        if request.method == "POST":
            db.execute("""
                INSERT INTO posts(title,content,button_text,button_url,
                                  scheduled_at,status,pinned)
                VALUES(?,?,?,?,?,?,?)
            """, (
                request.form.get("title", "").strip(),
                request.form.get("content", "").strip(),
                request.form.get("button_text", "").strip(),
                request.form.get("button_url", "").strip(),
                request.form.get("scheduled_at", "").strip(),
                request.form.get("status", "draft").strip(),
                1 if request.form.get("pin") or request.form.get("pinned") else 0
            ))
            db.commit()
            return redirect(url_for("posts"))
        rows = db.execute("SELECT * FROM posts ORDER BY id DESC").fetchall()
    return render_template("posts.html", posts=rows, rows=rows)


@web.route("/posts/delete/<int:i>", methods=["POST", "GET"])
@login_required
def delete_post(i):
    with conn() as db:
        db.execute("DELETE FROM posts WHERE id=?", (i,))
        db.commit()
    return redirect(url_for("posts"))


@web.route("/posts/edit/<int:i>", methods=["GET", "POST"])
@login_required
def edit_post(i):
    with conn() as db:
        if request.method == "POST":
            db.execute("""
                UPDATE posts SET title=?,content=?,button_text=?,button_url=?,
                scheduled_at=?,status=?,pinned=? WHERE id=?
            """, (
                request.form.get("title", "").strip(),
                request.form.get("content", "").strip(),
                request.form.get("button_text", "").strip(),
                request.form.get("button_url", "").strip(),
                request.form.get("scheduled_at", "").strip(),
                request.form.get("status", "draft").strip(),
                1 if request.form.get("pin") or request.form.get("pinned") else 0,
                i
            ))
            db.commit()
            return redirect(url_for("posts"))
        post = db.execute("SELECT * FROM posts WHERE id=?", (i,)).fetchone()
    if not post:
        return redirect(url_for("posts"))
    return render_template("post_edit.html", post=post)


# =========================================================
# Taxi orders and settings
# =========================================================
@web.route("/taxi")
@login_required
def taxi():
    with conn() as db:
        rows = db.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
    return render_template("taxi.html", orders=rows, rows=rows)


@web.route("/taxi/status/<int:i>", methods=["POST", "GET"])
@login_required
def taxi_status(i):
    status = request.values.get("status", "处理中")
    with conn() as db:
        db.execute("UPDATE orders SET status=? WHERE id=?", (status, i))
        db.commit()
    return redirect(url_for("taxi"))


@web.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        for key in ("bot_name", "support_username", "channel_username",
                    "admin_chat_id", "driver_group_id"):
            save_setting(key, request.form.get(key, "").strip())
        flash("设置已保存")
        return redirect(url_for("settings"))
    values = {
        key: setting(key) for key in (
            "bot_name", "support_username", "channel_username",
            "admin_chat_id", "driver_group_id"
        )
    }
    return render_template("settings.html", settings=values, values=values)


# =========================================================
# Telegram bot: Chinese / Myanmar menus and taxi requests
# =========================================================
TEXTS = {
    "zh": {
        "welcome": "欢迎使用同城便民小助手！请选择需要的服务：",
        "taxi": "🚕 打车",
        "shopping": "🛍 购物",
        "hotel": "🏨 酒店",
        "fun": "🎮 娱乐",
        "exchange": "💱 换汇",
        "medical": "💊 医药",
        "car": "🚗 车行",
        "support": "👩‍💻 客服",
        "language": "🌐 切换语言",
        "ask_taxi": "请发送上车地点、目的地和联系电话（可一起发送）。",
        "received": "已收到打车需求，客服会尽快联系你。",
        "other": "该服务正在整理资料，请稍后再试。"
    },
    "my": {
        "welcome": "မြို့တွင်းဝန်ဆောင်မှု အကူအညီမှ ကြိုဆိုပါတယ်။ ဝန်ဆောင်မှုကို ရွေးချယ်ပါ။",
        "taxi": "🚕 တက္ကစီ",
        "shopping": "🛍 ဈေးဝယ်",
        "hotel": "🏨 ဟိုတယ်",
        "fun": "🎮 ဖျော်ဖြေရေး",
        "exchange": "💱 ငွေလဲ",
        "medical": "💊 ဆေးဝါး",
        "car": "🚗 ကား",
        "support": "👩‍💻 ဝန်ဆောင်မှု",
        "language": "🌐 ဘာသာစကားပြောင်းရန်",
        "ask_taxi": "တက်မည့်နေရာ၊ သွားမည့်နေရာနှင့် ဖုန်းနံပါတ်ကို ပို့ပေးပါ။",
        "received": "တက္ကစီတောင်းဆိုမှုကို လက်ခံရရှိပါပြီ။ ဝန်ထမ်းမှ ဆက်သွယ်ပါမည်။",
        "other": "ဤဝန်ဆောင်မှုအချက်အလက်ကို ပြင်ဆင်နေပါသည်။"
    }
}


def user_lang(user_id):
    with conn() as db:
        row = db.execute("SELECT lang FROM users WHERE user_id=?", (user_id,)).fetchone()
    return row["lang"] if row else "zh"


def save_user(update):
    user = update.effective_user
    if not user:
        return
    with conn() as db:
        db.execute("""
            INSERT INTO users(user_id,lang,username,full_name)
            VALUES(?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
            username=excluded.username, full_name=excluded.full_name
        """, (
            user.id, "zh", user.username or "",
            user.full_name or ""
        ))
        db.commit()


def main_keyboard(lang):
    t = TEXTS[lang]
    keyboard = [
        [InlineKeyboardButton(t["shopping"], callback_data="category:shopping"),
         InlineKeyboardButton(t["hotel"], callback_data="category:hotel")],
        [InlineKeyboardButton(t["fun"], callback_data="category:fun"),
         InlineKeyboardButton(t["exchange"], callback_data="category:exchange")],
        [InlineKeyboardButton(t["taxi"], callback_data="taxi")],
        [InlineKeyboardButton(t["medical"], callback_data="category:medical"),
         InlineKeyboardButton(t["car"], callback_data="category:car")],
        [InlineKeyboardButton(t["support"], callback_data="support"),
         InlineKeyboardButton(t["language"], callback_data="language")]
    ]
    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    save_user(update)
    lang = user_lang(update.effective_user.id)
    await update.message.reply_text(
        TEXTS[lang]["welcome"], reply_markup=main_keyboard(lang)
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    lang = user_lang(user_id)
    t = TEXTS[lang]
    data = query.data

    if data == "language":
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("中文", callback_data="lang:zh"),
             InlineKeyboardButton("မြန်မာ", callback_data="lang:my")]
        ])
        await query.edit_message_text("请选择语言 / ဘာသာစကားရွေးပါ", reply_markup=keyboard)
    elif data.startswith("lang:"):
        new_lang = data.split(":", 1)[1]
        if new_lang not in TEXTS:
            new_lang = "zh"
        with conn() as db:
            db.execute("UPDATE users SET lang=? WHERE user_id=?", (new_lang, user_id))
            db.commit()
        await query.edit_message_text(
            TEXTS[new_lang]["welcome"], reply_markup=main_keyboard(new_lang)
        )
    elif data == "taxi":
        context.user_data["waiting_taxi"] = True
        await query.message.reply_text(t["ask_taxi"])
    elif data == "support":
        support = setting("support_username")
        if support:
            await query.message.reply_text("客服：" + support)
        else:
            await query.message.reply_text(t["other"])
    elif data.startswith("category:"):
        await query.message.reply_text(t["other"])


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    if not context.user_data.get("waiting_taxi"):
        return

    user = update.effective_user
    message = update.message.text or ""
    # Save the complete request so that no address or phone detail is lost.
    with conn() as db:
        db.execute("""
            INSERT INTO orders(user_id,customer,pickup,destination,phone,status)
            VALUES(?,?,?,?,?,?)
        """, (
            user.id, user.full_name or "", message, "", "", "待处理"
        ))
        order_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        db.commit()

    context.user_data["waiting_taxi"] = False
    lang = user_lang(user.id)
    await update.message.reply_text(TEXTS[lang]["received"])

    admin_chat_id = setting("admin_chat_id")
    if admin_chat_id:
        try:
            await context.bot.send_message(
                chat_id=int(admin_chat_id),
                text=f"新打车订单 #{order_id}\n用户：{user.full_name}\n"
                     f"用户ID：{user.id}\n需求：{message}"
            )
        except Exception:
            logger.exception("Failed to notify admin about taxi order")


def run_bot():
    if not BOT_TOKEN:
        logger.warning("BOT_TOKEN is empty; Telegram bot will not start.")
        return

    async def runner():
        application = Application.builder().token(BOT_TOKEN).build()
        application.add_handler(CommandHandler("start", start))
        application.add_handler(CallbackQueryHandler(button_handler))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
        await application.initialize()
        await application.start()
        await application.updater.start_polling(drop_pending_updates=True)
        logger.info("Telegram bot polling started")
        # Keep the bot task alive in this background thread.
        await asyncio.Event().wait()

    try:
        asyncio.run(runner())
    except Exception:
        logger.exception("Telegram bot stopped unexpectedly")


def start_bot_thread():
    if BOT_TOKEN:
        thread = threading.Thread(target=run_bot, daemon=True, name="telegram-bot")
        thread.start()


# Start bot once when the web process imports this module.
start_bot_thread()


if __name__ == "__main__":
    web.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")))
