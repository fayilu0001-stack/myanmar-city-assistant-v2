import os, sqlite3, threading, asyncio, logging
from datetime import datetime
from functools import wraps
from flask import Flask, request, redirect, url_for, session, flash, render_template
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

logging.basicConfig(level=logging.INFO)
TOKEN=os.getenv("BOT_TOKEN","").strip()
PASSWORD=os.getenv("ADMIN_PASSWORD","")
SECRET=os.getenv("FLASK_SECRET","replace-this-secret")
DB=os.getenv("DATABASE_PATH","citylife.db")
web=Flask(__name__); web.secret_key=SECRET

def conn():
    os.makedirs(os.path.dirname(DB) or ".",exist_ok=True)
    x=sqlite3.connect(DB,timeout=30); x.row_factory=sqlite3.Row; return x
def init():
    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS cities(id INTEGER PRIMARY KEY,name TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS merchants(id INTEGER PRIMARY KEY,city_id INTEGER,name TEXT,category TEXT,phone TEXT,address TEXT,description TEXT);
        CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY,title TEXT,content TEXT,button_text TEXT,button_url TEXT,scheduled_at TEXT,status TEXT DEFAULT 'draft',pinned INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY,user_id INTEGER,customer TEXT,pickup TEXT,destination TEXT,phone TEXT,status TEXT DEFAULT '待接单',created_at TEXT);
        CREATE TABLE IF NOT EXISTS drivers(user_id INTEGER PRIMARY KEY,name TEXT,team TEXT,active INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY,lang TEXT DEFAULT 'zh');
        """)
        for k,v in {"bot_name":"同城便民小助手","support_username":"","channel_username":""}.items():
            c.execute("INSERT OR IGNORE INTO settings VALUES(?,?)",(k,v))
def getset(k):
    with conn() as c:
        r=c.execute("SELECT value FROM settings WHERE key=?",(k,)).fetchone()
        return r["value"] if r else ""
def protected(f):
    @wraps(f)
    def w(*a,**kw):
        if not session.get("admin"): return redirect("/login")
        return f(*a,**kw)
    return w

@web.get("/health")
def health(): return {"status":"ok"}
@web.route("/login",methods=["GET","POST"])
def login():
    if request.method=="POST":
        if PASSWORD and request.form.get("password")==PASSWORD:
            session["admin"]=True; return redirect("/")
        flash("密码错误，或尚未设置 ADMIN_PASSWORD")
    return render_template("login.html")
@web.get("/logout")
def logout(): session.clear(); return redirect("/login")
@web.get("/")
@protected
def home():
    with conn() as c:
        stats=[c.execute("SELECT COUNT(*) FROM "+t).fetchone()[0] for t in ("cities","merchants","posts","orders")]
    return render_template("dashboard.html",stats=stats)
@web.route("/cities",methods=["GET","POST"])
@protected
def cities():
    with conn() as c:
        if request.method=="POST":
            try: c.execute("INSERT INTO cities(name) VALUES(?)",(request.form["name"].strip(),)); c.commit(); flash("城市已添加")
            except sqlite3.IntegrityError: flash("城市已存在")
        rows=c.execute("SELECT * FROM cities ORDER BY id DESC").fetchall()
    return render_template("cities.html",cities=rows)
@web.post("/cities/delete/<int:i>")
@protected
def delcity(i):
    with conn() as c: c.execute("DELETE FROM cities WHERE id=?",(i,)); c.commit()
    return redirect("/cities")
@web.route("/merchants",methods=["GET","POST"])
@protected
def merchants():
    with conn() as c:
        if request.method=="POST":
            c.execute("INSERT INTO merchants(city_id,name,category,phone,address,description) VALUES(?,?,?,?,?,?)",
            (request.form["city_id"],request.form["name"],request.form["category"],request.form.get("phone",""),request.form.get("address",""),request.form.get("description",""))); c.commit(); flash("商家已添加")
        rows=c.execute("SELECT m.*,c.name city_name FROM merchants m LEFT JOIN cities c ON c.id=m.city_id ORDER BY m.id DESC").fetchall()
        cs=c.execute("SELECT * FROM cities ORDER BY name").fetchall()
    return render_template("merchants.html",merchants=rows,cities=cs)
@web.post("/merchants/delete/<int:i>")
@protected
def delmerchant(i):
    with conn() as c: c.execute("DELETE FROM merchants WHERE id=?",(i,)); c.commit()
    return redirect("/merchants")
@web.route("/posts",methods=["GET","POST"])
@protected
def posts():
    with conn() as c:
        if request.method=="POST":
            c.execute("INSERT INTO posts(title,content,button_text,button_url,scheduled_at,status,pinned) VALUES(?,?,?,?,?,?,?)",
            (request.form["title"],request.form["content"],request.form.get("button_text",""),request.form.get("button_url",""),request.form.get("scheduled_at",""),"draft",int(bool(request.form.get("pin"))))); c.commit(); flash("帖子记录已保存")
        rows=c.execute("SELECT * FROM posts ORDER BY id DESC").fetchall()
    return render_template("posts.html",posts=rows)
@web.post("/posts/delete/<int:i>")
@protected
def delpost(i):
    with conn() as c: c.execute("DELETE FROM posts WHERE id=?",(i,)); c.commit()
    return redirect("/posts")
@web.route("/posts/edit/<int:i>",methods=["GET","POST"])
@protected
def editpost(i):
    with conn() as c:
        if request.method=="POST":
            c.execute("UPDATE posts SET title=?,content=?,button_text=?,button_url=? WHERE id=?",(request.form["title"],request.form["content"],request.form.get("button_text",""),request.form.get("button_url",""),i)); c.commit(); return redirect("/posts")
        p=c.execute("SELECT * FROM posts WHERE id=?",(i,)).fetchone()
    return render_template("post_edit.html",post=p)
@web.get("/taxi")
@protected
def taxi():
    with conn() as c: rows=c.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
    return render_template("taxi.html",orders=rows)
@web.route("/settings",methods=["GET","POST"])
@protected
def settings():
    if request.method=="POST":
        with conn() as c:
            for k in ("bot_name","support_username","channel_username"):
                c.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(k,request.form.get(k,"")))
            c.commit()
        flash("设置已保存")
    return render_template("settings.html",settings={k:getset(k) for k in ("bot_name","support_username","channel_username")})

async def start(update:Update,context:ContextTypes.DEFAULT_TYPE):
    with conn() as c: c.execute("INSERT OR IGNORE INTO users(user_id,lang) VALUES(?,'zh')",(update.effective_user.id,)); c.commit()
    keys=[["购物","购物"],["酒店","酒店"],["娱乐","娱乐"],["换汇","换汇"],["打车","打车"],["医药","医药"],["车行","车行"],["客服","客服"]]
    kb=[[InlineKeyboardButton(a,callback_data="cat:"+b)] for a,b in keys]
    kb.append([InlineKeyboardButton("中文 / မြန်မာ",callback_data="language")])
    await update.message.reply_text("欢迎使用同城便民小助手，请选择服务：",reply_markup=InlineKeyboardMarkup(kb))
async def driver(update,context):
    with conn() as c: d=c.execute("SELECT * FROM drivers WHERE user_id=?",(update.effective_user.id,)).fetchone()
    if not d: await update.message.reply_text("司机账号尚未登记，请联系管理员。"); return
    with conn() as c: c.execute("UPDATE drivers SET active=1 WHERE user_id=?",(update.effective_user.id,)); c.commit()
    await update.message.reply_text("已上线接单。")
async def textmsg(update,context):
    state=context.user_data.get("state"); msg=update.message.text.strip()
    if state=="pickup": context.user_data["pickup"]=msg; context.user_data["state"]="dest"; await update.message.reply_text("请发送目的地："); return
    if state=="dest": context.user_data["dest"]=msg; context.user_data["state"]="phone"; await update.message.reply_text("请发送联系电话："); return
    if state=="phone":
        with conn() as c:
            cur=c.execute("INSERT INTO orders(user_id,customer,pickup,destination,phone,created_at) VALUES(?,?,?,?,?,?)",(update.effective_user.id,update.effective_user.full_name,context.user_data["pickup"],context.user_data["dest"],msg,datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            oid=cur.lastrowid; ds=c.execute("SELECT user_id FROM drivers WHERE active=1").fetchall(); c.commit()
        await update.message.reply_text(f"已收到订单 No.{oid:09d}，客服会尽快联系你。")
        for d in ds:
            try: await context.bot.send_message(d["user_id"],f"新订单 No.{oid:09d}\n上车：{context.user_data['pickup']}\n目的地：{context.user_data['dest']}\n电话：{msg}",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("抢单",callback_data=f"take:{oid}")]]))
            except Exception: pass
        context.user_data.clear(); return
    await update.message.reply_text("请发送 /start 打开菜单，司机请发送 /driver。")
async def callback(update,context):
    q=update.callback_query; await q.answer(); data=q.data; uid=q.from_user.id
    if data=="language":
        with conn() as c:
            r=c.execute("SELECT lang FROM users WHERE user_id=?",(uid,)).fetchone(); lang="my" if r and r["lang"]=="zh" else "zh"
            c.execute("INSERT INTO users VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET lang=excluded.lang",(uid,lang)); c.commit()
        await q.edit_message_text("ဘာသာစကား ပြောင်းပြီးပါပြီ။ /start ကိုနှိပ်ပါ။" if lang=="my" else "已切换中文，请发送 /start。")
    elif data=="cat:打车": context.user_data["state"]="pickup"; await q.message.reply_text("请发送上车地点：")
    elif data=="cat:客服": await q.message.reply_text("客服："+(getset("support_username") or "暂未设置"))
    elif data.startswith("cat:"):
        cat=data.split(":",1)[1]
        with conn() as c: rows=c.execute("SELECT m.*,c.name city FROM merchants m LEFT JOIN cities c ON c.id=m.city_id WHERE category=?",(cat,)).fetchall()
        if not rows: await q.message.reply_text("该分类暂无商家。")
        for m in rows: await q.message.reply_text(f"【{m['city'] or '城市'}】{m['name']}\n电话：{m['phone'] or '未提供'}\n地址：{m['address'] or '未提供'}\n{m['description'] or ''}")
    elif data.startswith("take:"):
        oid=int(data.split(":")[1])
        with conn() as c:
            d=c.execute("SELECT * FROM drivers WHERE user_id=? AND active=1",(uid,)).fetchone()
            o=c.execute("SELECT * FROM orders WHERE id=? AND status='待接单'",(oid,)).fetchone()
            if not d or not o: await q.message.reply_text("订单已被接走或你未上线。"); return
            c.execute("UPDATE orders SET status='已接单' WHERE id=?",(oid,)); c.commit()
        await q.message.reply_text("抢单成功！")
        await context.bot.send_message(o["user_id"],f"订单 No.{oid:09d} 已有司机接单，请保持电话畅通。")
def runbot():
    async def main():
        a=Application.builder().token(TOKEN).build()
        a.add_handler(CommandHandler("start",start)); a.add_handler(CommandHandler("driver",driver))
        a.add_handler(CallbackQueryHandler(callback)); a.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,textmsg))
        await a.initialize(); await a.start(); await a.updater.start_polling(drop_pending_updates=True)
        while True: await asyncio.sleep(3600)
    asyncio.run(main())
init()
if TOKEN: threading.Thread(target=runbot,daemon=True).start()
if __name__=="__main__": web.run(host="0.0.0.0",port=int(os.getenv("PORT","10000")))
