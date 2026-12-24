
import os
import sqlite3
import logging
import threading
import json
import uuid
import asyncio
from datetime import datetime, timezone, timedelta
from functools import wraps
from werkzeug.utils import secure_filename

from flask import Flask, render_template, request, redirect, url_for, session, flash
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardMarkup, KeyboardButton
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

# =========================================================
# Configuration
# =========================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.getenv("DATABASE_PATH", os.path.join(BASE_DIR, "citylife.db"))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

ALLOWED_MEDIA = {
    "png", "jpg", "jpeg", "webp", "gif",
    "mp4", "mov", "m4v"
}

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
web.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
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

        upgrades = [
            ("merchants", "media_json", "TEXT DEFAULT '[]'"),
            ("posts", "media_json", "TEXT DEFAULT '[]'"),
            ("posts", "buttons_json", "TEXT DEFAULT '[]'"),
            ("posts", "send_error", "TEXT DEFAULT ''"),
        ]

        for table, column, definition in upgrades:
            existing = [
                r[1] for r in
                db.execute(f"PRAGMA table_info({table})").fetchall()
            ]
            if column not in existing:
                db.execute(
                    f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                )

        db.commit()


def setting(key, default=""):
    with conn() as db:
        row = db.execute(
            "SELECT value FROM settings WHERE key=?", (key,)
        ).fetchone()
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
# Admin login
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
            "cities": db.execute(
                "SELECT COUNT(*) FROM cities"
            ).fetchone()[0],
            "merchants": db.execute(
                "SELECT COUNT(*) FROM merchants"
            ).fetchone()[0],
            "posts": db.execute(
                "SELECT COUNT(*) FROM posts"
            ).fetchone()[0],
            "orders": db.execute(
                "SELECT COUNT(*) FROM orders"
            ).fetchone()[0],
            "pending_orders": db.execute(
                "SELECT COUNT(*) FROM orders WHERE status='待处理'"
            ).fetchone()[0],
        }

        latest_orders = db.execute(
            "SELECT * FROM orders ORDER BY id DESC LIMIT 10"
        ).fetchall()

    return render_template(
        "dashboard.html",
        counts=counts,
        stats=counts,
        latest_orders=latest_orders,
        orders=latest_orders
    )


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
                db.execute(
                    "INSERT INTO cities(name) VALUES(?)", (name,)
                )
                db.commit()
                flash("城市添加成功")

            return redirect(url_for("cities"))

        rows = db.execute(
            "SELECT * FROM cities ORDER BY id DESC"
        ).fetchall()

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
# Uploads and merchants
# =========================================================
def save_uploads(files):
    saved = []

    for f in files:
        if not f or not f.filename:
            continue

        original = secure_filename(f.filename)
        ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""

        if ext not in ALLOWED_MEDIA:
            raise ValueError("只允许上传图片或视频文件")

        name = f"{uuid.uuid4().hex}.{ext}"
        f.save(os.path.join(UPLOAD_DIR, name))
        saved.append(name)

    return saved


def media_urls(raw):
    try:
        names = json.loads(raw or "[]")
        return [
            url_for("uploaded_media", filename=n)
            for n in names
        ]
    except Exception:
        return []


@web.route("/uploads/<path:filename>")
@login_required
def uploaded_media(filename):
    from flask import send_from_directory
    return send_from_directory(UPLOAD_DIR, filename)


@web.route("/merchants", methods=["GET", "POST"])
@login_required
def merchants():
    with conn() as db:
        if request.method == "POST":
            try:
                files = save_uploads(request.files.getlist("media"))
            except ValueError as e:
                flash(str(e))
                return redirect(url_for("merchants"))

            db.execute("""
                INSERT INTO merchants(
                    city_id,name,category,phone,address,description,media_json
                )
                VALUES(?,?,?,?,?,?,?)
            """, (
                request.form.get("city_id") or None,
                request.form.get("name", "").strip(),
                request.form.get("category", "").strip(),
                request.form.get("phone", "").strip(),
                request.form.get("address", "").strip(),
                request.form.get("description", "").strip(),
                json.dumps(files)
            ))

            db.commit()
            flash("商家添加成功")
            return redirect(url_for("merchants"))

        rows = db.execute("""
            SELECT m.*, c.name AS city_name
            FROM merchants m
            LEFT JOIN cities c ON c.id=m.city_id
            ORDER BY m.id DESC
        """).fetchall()

        city_rows = db.execute(
            "SELECT * FROM cities ORDER BY name"
        ).fetchall()

    merchants_view = []

    for row in rows:
        item = dict(row)
        item["media_urls"] = media_urls(item.get("media_json"))
        merchants_view.append(item)

    return render_template(
        "merchants.html",
        merchants=merchants_view,
        rows=rows,
        cities=city_rows
    )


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
def normalize_local_datetime(value):
    value = (value or "").strip()

    if not value:
        return ""

    try:
        offset = int(request.form.get("timezone_offset", "0"))
        zone = timezone(timedelta(minutes=-offset))
        return datetime.fromisoformat(value).replace(tzinfo=zone).isoformat()
    except Exception:
        raise ValueError("发布时间格式不正确，请重新选择")


def read_post_form():
    texts = request.form.getlist("button_text[]")
    targets = request.form.getlist("button_target[]")
    kinds = request.form.getlist("button_kind[]")

    buttons = []

    for idx, label in enumerate(texts):
        label = label.strip()
        target = targets[idx].strip() if idx < len(targets) else ""
        kind = kinds[idx] if idx < len(kinds) else "url"

        if not label or not target:
            continue

        if kind == "username":
            target = target.lstrip("@")
            target = "https://t.me/" + target
        elif not target.startswith(("https://", "http://", "tg://")):
            target = "https://" + target

        buttons.append({"text": label, "url": target})

    return buttons


def post_record(row):
    item = dict(row)

    try:
        item["buttons"] = json.loads(item.get("buttons_json") or "[]")
    except Exception:
        item["buttons"] = []

    try:
        item["media"] = json.loads(item.get("media_json") or "[]")
    except Exception:
        item["media"] = []

    return item


@web.route("/posts", methods=["GET", "POST"])
@login_required
def posts():
    with conn() as db:
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            content = request.form.get("content", "").strip()

            if not title and not content:
                flash("请填写帖子标题或文案")
                return redirect(url_for("posts"))

            try:
                files = save_uploads(request.files.getlist("media"))
            except ValueError as e:
                flash(str(e))
                return redirect(url_for("posts"))

            buttons = read_post_form()
            scheduled = normalize_local_datetime(
                request.form.get("scheduled_at", "")
            )

            status = "scheduled" if scheduled else "draft"

            db.execute("""
                INSERT INTO posts(
                    title,content,button_text,button_url,
                    scheduled_at,status,pinned,media_json,buttons_json
                )
                VALUES(?,?,?,?,?,?,?,?,?)
            """, (
                title,
                content,
                "",
                "",
                scheduled,
                status,
                1 if request.form.get("pin") else 0,
                json.dumps(files),
                json.dumps(buttons)
            ))

            post_id = db.execute(
                "SELECT last_insert_rowid()"
            ).fetchone()[0]

            db.commit()

            if request.form.get("publish_now") == "1":
                with conn() as d:
                    d.execute(
                        "UPDATE posts SET status='pending' WHERE id=?",
                        (post_id,)
                    )
                    d.commit()

                flash("帖子已加入发送队列")
            else:
                flash(
                    "定时帖子已保存" if scheduled else "草稿已保存"
                )

            return redirect(url_for("posts"))

        rows = db.execute(
            "SELECT * FROM posts ORDER BY id DESC"
        ).fetchall()

    return render_template(
        "posts.html",
        posts=[post_record(r) for r in rows],
        rows=rows
    )


@web.route("/posts/delete/<int:i>", methods=["POST"])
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
            old = db.execute(
                "SELECT * FROM posts WHERE id=?", (i,)
            ).fetchone()

            if not old:
                return redirect(url_for("posts"))

            files = json.loads(old["media_json"] or "[]")

            try:
                files += save_uploads(request.files.getlist("media"))
            except ValueError as e:
                flash(str(e))
                return redirect(url_for("edit_post", i=i))

            buttons = read_post_form()
            scheduled = normalize_local_datetime(
                request.form.get("scheduled_at", "")
            )

            status = (
                "scheduled" if scheduled
                else request.form.get("status", "draft")
            )

            db.execute("""
                UPDATE posts
                SET title=?,content=?,scheduled_at=?,status=?,
                    pinned=?,media_json=?,buttons_json=?
                WHERE id=?
            """, (
                request.form.get("title", "").strip(),
                request.form.get("content", "").strip(),
                scheduled,
                status,
                1 if request.form.get("pin") else 0,
                json.dumps(files),
                json.dumps(buttons),
                i
            ))

            db.commit()
            flash("帖子修改成功")
            return redirect(url_for("posts"))

        post = db.execute(
            "SELECT * FROM posts WHERE id=?", (i,)
        ).fetchone()

    if not post:
        return redirect(url_for("posts"))

    return render_template(
        "post_edit.html",
        post=post_record(post)
    )


@web.route("/posts/publish/<int:i>", methods=["POST"])
@login_required
def publish_post(i):
    with conn() as db:
        db.execute(
            "UPDATE posts SET status='pending',send_error='' WHERE id=?",
            (i,)
        )
        db.commit()

    flash("已加入机器人发送队列")
    return redirect(url_for("posts"))


# =========================================================
# Taxi orders
# =========================================================
@web.route("/taxi")
@login_required
def taxi():
    with conn() as db:
        rows = db.execute(
            "SELECT * FROM orders ORDER BY id DESC"
        ).fetchall()

    return render_template("taxi.html", orders=rows, rows=rows)


@web.route("/taxi/status/<int:i>", methods=["POST", "GET"])
@login_required
def taxi_status(i):
    status = request.values.get("status", "处理中")

    with conn() as db:
        db.execute(
            "UPDATE orders SET status=? WHERE id=?",
            (status, i)
        )
        db.commit()

    return redirect(url_for("taxi"))


# =========================================================
# Settings
# =========================================================
@web.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        for key in (
            "bot_name",
            "support_username",
            "channel_username",
            "admin_chat_id",
            "driver_group_id"
        ):
            save_setting(key, request.form.get(key, "").strip())

        flash("设置已保存")
        return redirect(url_for("settings"))

    values = {
        key: setting(key)
        for key in (
            "bot_name",
            "support_username",
            "channel_username",
            "admin_chat_id",
            "driver_group_id"
        )
    }

    return render_template(
        "settings.html",
        settings=values,
        values=values
    )


# =========================================================
# Telegram bot: Chinese / Myanmar
# =========================================================
TEXTS = {
    "zh": {
        "welcome": "欢迎使用同城便民小助手！请选择需要的服务：",
        "taxi": "🚕 打车",
        "shopping": "🛍 购物",
        "supermarket": "🛒 超市",
        "hotel": "🏨 酒店",
        "fun": "🎮 娱乐",
        "exchange": "💱 换汇",
        "medical": "💊 医药",
        "car": "🚗 车行",
        "support": "👩‍💻 客服",
        "language": "🌐 切换语言",
        "ask_taxi": "请发送上车地点、目的地和联系电话（可一起发送）。",
        "received": "已收到打车需求，客服会尽快联系你。",
        "other": "该服务正在整理资料，请稍后再试。",
        "no_merchants": "这个分类暂时还没有商家资料。",
        "merchant_title": "以下是已入驻商家：",
        "category": "分类",
        "next_page": "下一页",
        "prev_page": "上一页",
        "back_menu": "返回主菜单",
        "choose_category": "请选择要查看的分类：",
        "merchant_detail": "商家详情"
    },
    "my": {
        "welcome": "မြို့တွင်းဝန်ဆောင်မှု အကူအညီမှ ကြိုဆိုပါတယ်။ ဝန်ဆောင်မှုကို ရွေးချယ်ပါ။",
        "taxi": "🚕 တက္ကစီ",
        "shopping": "🛍 ဈေးဝယ်",
        "supermarket": "🛒 စူပါမားကတ်",
        "hotel": "🏨 ဟိုတယ်",
        "fun": "🎮 ဖျော်ဖြေရေး",
        "exchange": "💱 ငွေလဲ",
        "medical": "💊 ဆေးဝါး",
        "car": "🚗 ကား",
        "support": "👩‍💻 ဝန်ဆောင်မှု",
        "language": "🌐 ဘာသာစကားပြောင်းရန်",
        "ask_taxi": "တက်မည့်နေရာ၊ သွားမည့်နေရာနှင့် ဖုန်းနံပါတ်ကို ပို့ပေးပါ။",
        "received": "တက္ကစီတောင်းဆိုမှုကို လက်ခံရရှိပါပြီ။ ဝန်ထမ်းမှ ဆက်သွယ်ပါမည်။",
        "other": "ဤဝန်ဆောင်မှုအချက်အလက်ကို ပြင်ဆင်နေပါသည်။",
        "no_merchants": "ဤအမျိုးအစားတွင် ဆိုင်အချက်အလက် မရှိသေးပါ။",
        "merchant_title": "စာရင်းသွင်းထားသော ဆိုင်များ：",
        "category": "အမျိုးအစား",
        "next_page": "နောက်စာမျက်နှာ",
        "prev_page": "ယခင်စာမျက်နှာ",
        "back_menu": "ပင်မမီနူးသို့ ပြန်ရန်",
        "choose_category": "ကြည့်ရှုမည့် အမျိုးအစားကို ရွေးပါ：",
        "merchant_detail": "ဆိုင်အသေးစိတ်"
    }
}


def user_lang(user_id):
    with conn() as db:
        row = db.execute(
            "SELECT lang FROM users WHERE user_id=?", (user_id,)
        ).fetchone()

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
            username=excluded.username,
            full_name=excluded.full_name
        """, (
            user.id,
            "zh",
            user.username or "",
            user.full_name or ""
        ))

        db.commit()


def main_keyboard(lang):
    """Persistent service menu shown below Telegram's message input."""
    t = TEXTS[lang]
    keyboard = [
        [KeyboardButton(t["shopping"]), KeyboardButton(t["supermarket"])],
        [KeyboardButton(t["hotel"]), KeyboardButton(t["fun"])],
        [KeyboardButton(t["exchange"]), KeyboardButton(t["medical"])],
        [KeyboardButton(t["car"]), KeyboardButton(t["taxi"])],
        [KeyboardButton(t["support"]), KeyboardButton(t["language"])],
    ]
    return ReplyKeyboardMarkup(
        keyboard,
        resize_keyboard=True,
        is_persistent=True,
        one_time_keyboard=False
    )


def language_keyboard():
    return ReplyKeyboardMarkup(
        [[KeyboardButton("中文"), KeyboardButton("မြန်မာ")],
         [KeyboardButton("⬅️ 返回菜单")]],
        resize_keyboard=True,
        is_persistent=True,
        one_time_keyboard=False
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    save_user(update)
    lang = user_lang(update.effective_user.id)

    await update.message.reply_text(
        TEXTS[lang]["welcome"],
        reply_markup=main_keyboard(lang)
    )


async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    lang = user_lang(user_id)
    t = TEXTS[lang]
    data = query.data

    if data == "language":
        await query.message.reply_text(
            "请选择语言 / ဘာသာစကားရွေးပါ",
            reply_markup=language_keyboard()
        )

    elif data.startswith("lang:"):
        new_lang = data.split(":", 1)[1]
        if new_lang not in TEXTS:
            new_lang = "zh"
        with conn() as db:
            db.execute(
                "UPDATE users SET lang=? WHERE user_id=?",
                (new_lang, user_id)
            )
            db.commit()
        await query.message.reply_text(
            TEXTS[new_lang]["welcome"],
            reply_markup=main_keyboard(new_lang)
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


def normalize_category(value):
    """Normalize admin-entered category labels for reliable matching."""
    value = (value or "").strip().lower()
    for char in "🛍🛒🏨🎮💱💊🚗🚕️️":
        value = value.replace(char, "")
    for char in " 	-_／/、,，。:：()（）【】[]":
        value = value.replace(char, "")
    return value


CATEGORY_ALIASES = {
    "shopping": {"购物", "购物店", "商店", "零售", "ဈေးဝယ်"},
    "supermarket": {"超市", "超市便利店", "便利店", "စူပါမားကတ်"},
    "hotel": {"酒店", "宾馆", "旅馆", "住宿", "ဟိုတယ်"},
    "fun": {"娱乐", "休闲娱乐", "ktv", "游戏", "ဖျော်ဖြေရေး"},
    "exchange": {"换汇", "换钱", "兑换", "ငွေလဲ"},
    "medical": {"医药", "药店", "医院", "诊所", "ဆေးဝါး"},
    "car": {"车行", "汽车", "租车", "修车", "ကား"},
}


def merchant_matches_category(category, key):
    normalized = normalize_category(category)
    aliases = {normalize_category(x) for x in CATEGORY_ALIASES[key]}
    aliases.add(normalize_category(TEXTS["zh"][key]))
    aliases.add(normalize_category(TEXTS["my"][key]))
    return normalized in aliases


def merchant_page_keyboard(lang, page, total):
    """Number pad and page controls, matching the requested Telegram layout."""
    t = TEXTS[lang]
    keyboard = []
    for first in range(1, 21, 7):
        keyboard.append([
            KeyboardButton(str(n))
            for n in range(first, min(first + 7, 21))
        ])

    navigation = [KeyboardButton(t["category"])]
    if page > 0:
        navigation.append(KeyboardButton(t["prev_page"]))
    if (page + 1) * 20 < total:
        navigation.append(KeyboardButton(t["next_page"]))
    keyboard.append(navigation)
    keyboard.append([KeyboardButton(t["back_menu"])])
    return ReplyKeyboardMarkup(
        keyboard, resize_keyboard=True, is_persistent=True,
        one_time_keyboard=False
    )


def get_category_merchants(category_key):
    with conn() as db:
        rows = db.execute("""
            SELECT m.*, c.name AS city_name
            FROM merchants m
            LEFT JOIN cities c ON c.id=m.city_id
            ORDER BY m.id DESC
        """).fetchall()
    return [r for r in rows if merchant_matches_category(r["category"], category_key)]


async def show_merchant_page(update, context, lang, page=0):
    category_key = context.user_data.get("merchant_category")
    if not category_key:
        return
    merchants = get_category_merchants(category_key)
    if not merchants:
        await update.message.reply_text(
            TEXTS[lang]["no_merchants"], reply_markup=main_keyboard(lang)
        )
        context.user_data.pop("merchant_ids", None)
        return

    page_size = 20
    total_pages = (len(merchants) + page_size - 1) // page_size
    page = max(0, min(page, total_pages - 1))
    selected = merchants[page * page_size:(page + 1) * page_size]
    context.user_data["merchant_ids"] = [int(row["id"]) for row in selected]
    context.user_data["merchant_page"] = page

    category_name = TEXTS[lang][category_key]
    lines = [f"{category_name}｜{len(merchants)} 家商家｜第 {page + 1}/{total_pages} 页", ""]
    for index, merchant in enumerate(selected, 1):
        city = f"（{merchant['city_name']}）" if merchant["city_name"] else ""
        lines.append(f"{index}. {merchant['name']}{city}")
    lines.extend(["", "提示：点击下面的数字查看商家详情。"])
    await update.message.reply_text(
        "\n".join(lines),
        reply_markup=merchant_page_keyboard(lang, page, len(merchants))
    )


async def send_merchant_detail(update, context, merchant_id, lang):
    with conn() as db:
        merchant = db.execute("""
            SELECT m.*, c.name AS city_name
            FROM merchants m
            LEFT JOIN cities c ON c.id=m.city_id
            WHERE m.id=?
        """, (merchant_id,)).fetchone()
    if not merchant:
        await update.message.reply_text("该商家资料已不存在。")
        return

    lines = [f"🏪 {merchant['name']}"]
    if merchant["city_name"]:
        lines.append(f"📍 城市：{merchant['city_name']}")
    if merchant["address"]:
        lines.append(f"📌 地址：{merchant['address']}")
    if merchant["phone"]:
        lines.append(f"☎️ 电话：{merchant['phone']}")
    if merchant["description"]:
        lines.append(f"📝 介绍：{merchant['description']}")
    await update.message.reply_text("\n".join(lines))

    try:
        media_names = json.loads(merchant["media_json"] or "[]")
    except (TypeError, ValueError):
        media_names = []
    for filename in media_names[:5]:
        path = os.path.join(UPLOAD_DIR, os.path.basename(filename))
        if not os.path.isfile(path):
            continue
        ext = path.rsplit(".", 1)[-1].lower()
        try:
            with open(path, "rb") as media_file:
                if ext in {"mp4", "mov", "m4v"}:
                    await context.bot.send_video(
                        chat_id=update.effective_chat.id, video=media_file
                    )
                else:
                    await context.bot.send_photo(
                        chat_id=update.effective_chat.id, photo=media_file
                    )
        except Exception:
            logger.exception("Failed to send merchant media: %s", filename)


async def send_category_merchants(update, context, category_key, lang):
    context.user_data["merchant_category"] = category_key
    await show_merchant_page(update, context, lang, page=0)


async def text_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not update.message or not update.effective_user:
        return

    user = update.effective_user
    message = (update.message.text or "").strip()
    lang = user_lang(user.id)
    t = TEXTS[lang]

    # Number-pad selection opens the matching merchant detail from this page.
    merchant_ids = context.user_data.get("merchant_ids", [])
    if message.isdigit() and merchant_ids:
        choice = int(message)
        if 1 <= choice <= len(merchant_ids):
            await send_merchant_detail(update, context, merchant_ids[choice - 1], lang)
            return

    if message == t["next_page"] and context.user_data.get("merchant_category"):
        await show_merchant_page(
            update, context, lang,
            page=context.user_data.get("merchant_page", 0) + 1
        )
        return

    if message == t["prev_page"] and context.user_data.get("merchant_category"):
        await show_merchant_page(
            update, context, lang,
            page=context.user_data.get("merchant_page", 0) - 1
        )
        return

    if message == t["category"]:
        await update.message.reply_text(
            t["choose_category"], reply_markup=main_keyboard(lang)
        )
        return

    if message == t["back_menu"]:
        context.user_data.pop("merchant_ids", None)
        context.user_data.pop("merchant_category", None)
        await update.message.reply_text(
            t["welcome"], reply_markup=main_keyboard(lang)
        )
        return

    # Persistent bottom-menu buttons are ordinary text messages.
    if message == t["language"]:
        context.user_data["waiting_taxi"] = False
        await update.message.reply_text(
            "请选择语言 / ဘာသာစကားရွေးပါ",
            reply_markup=language_keyboard()
        )
        return

    if message in ("中文", "မြန်မာ"):
        new_lang = "zh" if message == "中文" else "my"
        with conn() as db:
            db.execute(
                "UPDATE users SET lang=? WHERE user_id=?",
                (new_lang, user.id)
            )
            db.commit()
        context.user_data["waiting_taxi"] = False
        await update.message.reply_text(
            TEXTS[new_lang]["welcome"],
            reply_markup=main_keyboard(new_lang)
        )
        return

    if message == "⬅️ 返回菜单":
        context.user_data["waiting_taxi"] = False
        await update.message.reply_text(
            TEXTS[lang]["welcome"],
            reply_markup=main_keyboard(lang)
        )
        return

    if message == t["taxi"]:
        context.user_data["waiting_taxi"] = True
        await update.message.reply_text(t["ask_taxi"])
        return

    if message == t["support"]:
        context.user_data["waiting_taxi"] = False
        support = setting("support_username")
        await update.message.reply_text(
            "客服：" + support if support else t["other"],
            reply_markup=main_keyboard(lang)
        )
        return

    category_keys = (
        "shopping", "supermarket", "hotel", "fun",
        "exchange", "medical", "car"
    )
    selected_category = next(
        (key for key in category_keys if message == t[key]),
        None
    )
    if selected_category:
        context.user_data["waiting_taxi"] = False
        await send_category_merchants(
            update, context, selected_category, lang
        )
        return

    if not context.user_data.get("waiting_taxi"):
        return

    with conn() as db:
        db.execute("""
            INSERT INTO orders(
                user_id,customer,pickup,destination,phone,status
            )
            VALUES(?,?,?,?,?,?)
        """, (
            user.id,
            user.full_name or "",
            message,
            "",
            "",
            "待处理"
        ))

        order_id = db.execute(
            "SELECT last_insert_rowid()"
        ).fetchone()[0]

        db.commit()

    context.user_data["waiting_taxi"] = False
    lang = user_lang(user.id)

    await update.message.reply_text(TEXTS[lang]["received"])

    admin_chat_id = setting("admin_chat_id")

    if admin_chat_id:
        try:
            await context.bot.send_message(
                chat_id=int(admin_chat_id),
                text=(
                    f"新打车订单 #{order_id}\n"
                    f"用户：{user.full_name}\n"
                    f"用户ID：{user.id}\n"
                    f"需求：{message}"
                )
            )
        except Exception:
            logger.exception("Failed to notify admin about taxi order")


# =========================================================
# Scheduled post publisher
# =========================================================
async def publish_due_posts(bot):
    while True:
        try:
            with conn() as db:
                due = db.execute("""
                    SELECT *
                    FROM posts
                    WHERE status IN ('pending','scheduled')
                    AND (
                        status='pending'
                        OR (
                            scheduled_at<>''
                            AND datetime(scheduled_at)<=datetime('now')
                        )
                    )
                    ORDER BY id
                    LIMIT 10
                """).fetchall()

                for post in due:
                    db.execute(
                        "UPDATE posts SET status='sending' WHERE id=?",
                        (post["id"],)
                    )

                db.commit()

            for post in due:
                try:
                    buttons = json.loads(
                        post["buttons_json"] or "[]"
                    )

                    markup = None

                    if buttons:
                        keyboard = [
                            [
                                InlineKeyboardButton(
                                    b["text"], url=b["url"]
                                )
                                for b in buttons[i:i + 2]
                            ]
                            for i in range(0, len(buttons), 2)
                        ]
                        markup = InlineKeyboardMarkup(keyboard)

                    with conn() as db:
                        recipients = [
                            r[0] for r in db.execute(
                                "SELECT user_id FROM users"
                            ).fetchall()
                        ]

                    media = json.loads(post["media_json"] or "[]")
                    sent = 0

                    for uid in recipients:
                        try:
                            if media:
                                first = True

                                for filename in media:
                                    path = os.path.join(
                                        UPLOAD_DIR, filename
                                    )

                                    if not os.path.isfile(path):
                                        continue

                                    ext = filename.rsplit(".", 1)[-1].lower()

                                    caption = None

                                    if first:
                                        caption = (
                                            post["title"] + "\n" +
                                            (post["content"] or "")
                                        ).strip()

                                    with open(path, "rb") as media_file:
                                        if ext in {"mp4", "mov", "m4v"}:
                                            await bot.send_video(
                                                chat_id=uid,
                                                video=media_file,
                                                caption=caption,
                                                reply_markup=(
                                                    markup if first else None
                                                )
                                            )
                                        else:
                                            await bot.send_photo(
                                                chat_id=uid,
                                                photo=media_file,
                                                caption=caption,
                                                reply_markup=(
                                                    markup if first else None
                                                )
                                            )

                                    first = False

                                if first and (
                                    post["title"] or post["content"]
                                ):
                                    await bot.send_message(
                                        chat_id=uid,
                                        text=(
                                            post["title"] + "\n" +
                                            (post["content"] or "")
                                        ).strip(),
                                        reply_markup=markup
                                    )

                            else:
                                await bot.send_message(
                                    chat_id=uid,
                                    text=(
                                        post["title"] + "\n" +
                                        (post["content"] or "")
                                    ).strip(),
                                    reply_markup=markup
                                )

                            sent += 1

                        except Exception as e:
                            logger.warning(
                                "Post %s failed for user %s: %s",
                                post["id"], uid, e
                            )

                    with conn() as db:
                        db.execute(
                            "UPDATE posts SET status='published',"
                            "send_error=? WHERE id=?",
                            (
                                f"成功发送 {sent}/{len(recipients)} 人",
                                post["id"]
                            )
                        )
                        db.commit()

                except Exception as e:
                    logger.exception("Post publish failed")

                    with conn() as db:
                        db.execute(
                            "UPDATE posts SET status='failed',"
                            "send_error=? WHERE id=?",
                            (str(e)[:500], post["id"])
                        )
                        db.commit()

        except Exception:
            logger.exception("Scheduler loop error")

        await asyncio.sleep(20)


# =========================================================
# Bot startup
# =========================================================
def run_bot():
    if not BOT_TOKEN:
        logger.warning(
            "BOT_TOKEN is empty; Telegram bot will not start."
        )
        return

    async def runner():
        application = (
            Application.builder()
            .token(BOT_TOKEN)
            .build()
        )

        application.add_handler(
            CommandHandler("start", start)
        )

        application.add_handler(
            CallbackQueryHandler(button_handler)
        )

        application.add_handler(
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                text_handler
            )
        )

        await application.initialize()
        await application.start()
        await application.updater.start_polling(
            drop_pending_updates=True
        )

        asyncio.create_task(
            publish_due_posts(application.bot)
        )

        logger.info("Telegram bot polling started")

        await asyncio.Event().wait()

    try:
        asyncio.run(runner())
    except Exception:
        logger.exception("Telegram bot stopped unexpectedly")


def start_bot_thread():
    if BOT_TOKEN:
        thread = threading.Thread(
            target=run_bot,
            daemon=True,
            name="telegram-bot"
        )
        thread.start()


start_bot_thread()


if __name__ == "__main__":
    web.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000"))
    )
