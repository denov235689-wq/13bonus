"""
ULTRACOIN — Telegram bot + mini ilova serveri (bitta fayl).

Ishga tushirish:
    pip install -r requirements.txt
    .env.example -> .env nusxalab, qiymatlarni to'ldiring
    python bot.py

Server index.html ni "/" manzilida beradi, API esa "/api/..." da ishlaydi.
Telegram mini ilova uchun WEBAPP_URL albatta HTTPS bo'lishi kerak.
"""
import asyncio
import html
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from aiogram.utils.web_app import safe_parse_webapp_init_data
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*a, **k): pass

# ============================================================
# SOZLAMALAR
# ============================================================
load_dotenv()
_TF = Path(__file__).parent / "token.txt"
BOT_TOKEN = os.getenv("BOT_TOKEN") or (_TF.read_text().strip() if _TF.exists() else "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://id468.vps.doliyev.uz/")                 # https://sizning-domen.uz/
CHANNEL = os.getenv("CHANNEL", "@ULTRACOIN")          # obuna tekshiriladigan kanal (bot u yerda admin bo'lishi kerak)
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "7928569939").replace(" ", "").split(",") if x}
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
DB_PATH = os.getenv("DB_PATH", str(Path(__file__).parent / "ultracoin.db"))

TZ = timezone(timedelta(hours=5))                     # Toshkent vaqti — hafta dushanba 00:00 da yangilanadi
BASE = Path(__file__).parent

GAME = {
    "energy_max": 1000,
    "regen": 2,               # soniyasiga energiya
    "per_tap": 1,
    "daily": [100, 200, 300, 500, 800, 1200, 2000],
    "ref_bonus": 2000,
    "prizes": [               # 1..10-o'rin
        {"ico": "🏆", "name": "Oltin kubok + 1 oy Premium"},
        {"ico": "💎", "name": "Olmos sovg'a + 50 000 UC"},
        {"ico": "🎁", "name": "Sirli quti + 30 000 UC"},
        {"ico": "⭐", "name": "20 000 UC"},
        {"ico": "⭐", "name": "15 000 UC"},
        {"ico": "⭐", "name": "10 000 UC"},
        {"ico": "✨", "name": "7 000 UC"},
        {"ico": "✨", "name": "5 000 UC"},
        {"ico": "✨", "name": "3 000 UC"},
        {"ico": "✨", "name": "2 000 UC"},
    ],
}
# type: channel | timer | taps | share | streak
TASKS = [
    {"id": "channel", "ico": "📣", "title": "Kanalga obuna bo'ling", "reward": 1000, "type": "channel",
     "url": f"https://t.me/{CHANNEL.lstrip('@')}"},
    {"id": "partner", "ico": "🔗", "title": "Hamkor sahifasini oching", "reward": 300, "type": "timer",
     "sec": 10, "limit": 10, "url": "https://t.me/ULTRACOIN"},
    {"id": "tap500", "ico": "👆", "title": "Bugun 500 marta bosing", "reward": 500, "type": "taps", "goal": 500},
    {"id": "share", "ico": "📤", "title": "Botni do'stga ulashing", "reward": 400, "type": "share"},
    {"id": "streak7", "ico": "🔥", "title": "7 kun ketma-ket kiring", "reward": 3000, "type": "streak", "goal": 7},
]
DAILY_TASKS = {"partner", "tap500"}   # har kuni yangilanadigan vazifalar
TASK_BY_ID = {t["id"]: t for t in TASKS}

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("ultracoin")

# ============================================================
# VAQT
# ============================================================
def now_local() -> datetime:
    return datetime.now(TZ)

def day_id() -> int:
    return now_local().date().toordinal()

def week_id(dt: datetime | None = None) -> int:
    d = (dt or now_local()).date()
    return (d.toordinal() - 1) // 7          # 0001-01-01 dushanba bo'lgani uchun hafta dushanbadan boshlanadi

def week_end_ms() -> int:
    d = now_local()
    monday = datetime(d.year, d.month, d.day, tzinfo=TZ) - timedelta(days=d.weekday())
    return int((monday + timedelta(days=7)).timestamp() * 1000)

# ============================================================
# BAZA
# ============================================================
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT, username TEXT, photo TEXT,
  bal INTEGER DEFAULT 0, taps INTEGER DEFAULT 0,
  energy REAL DEFAULT 0, energy_ts REAL DEFAULT 0,
  streak INTEGER DEFAULT 0, last_daily INTEGER DEFAULT 0,
  today_taps INTEGER DEFAULT 0, tap_day INTEGER DEFAULT 0,
  ref_by INTEGER, refs INTEGER DEFAULT 0, best INTEGER,
  created REAL
);
CREATE TABLE IF NOT EXISTS weekly(user_id INTEGER, week INTEGER, pts INTEGER DEFAULT 0, PRIMARY KEY(user_id, week));
CREATE INDEX IF NOT EXISTS weekly_rank ON weekly(week, pts DESC);
CREATE TABLE IF NOT EXISTS tasks(user_id INTEGER, task TEXT, day INTEGER, count INTEGER DEFAULT 0, started REAL DEFAULT 0,
  PRIMARY KEY(user_id, task, day));
CREATE TABLE IF NOT EXISTS winners(week INTEGER, pos INTEGER, user_id INTEGER, pts INTEGER, prize TEXT, PRIMARY KEY(week, pos));
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
""")
db.commit()

def get_user(uid: int):
    return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

def ensure_user(uid: int, name: str, username: str | None, photo: str | None = None, ref_by: int | None = None) -> bool:
    """Foydalanuvchini yaratadi yoki yangilaydi. Yangi bo'lsa True qaytaradi."""
    if get_user(uid):
        db.execute("UPDATE users SET name=?, username=?, photo=COALESCE(?, photo) WHERE id=?", (name, username, photo, uid))
        db.commit()
        return False
    db.execute("INSERT INTO users(id,name,username,photo,energy,energy_ts,ref_by,created) VALUES(?,?,?,?,?,?,?,?)",
               (uid, name, username, photo, GAME["energy_max"], time.time(), ref_by, time.time()))
    db.commit()
    return True

def earn(uid: int, n: int):
    db.execute("UPDATE users SET bal=bal+? WHERE id=?", (n, uid))
    db.execute("INSERT INTO weekly(user_id,week,pts) VALUES(?,?,?) "
               "ON CONFLICT(user_id,week) DO UPDATE SET pts=pts+excluded.pts", (uid, week_id(), n))
    db.commit()

def current_energy(u) -> float:
    return min(GAME["energy_max"], u["energy"] + (time.time() - u["energy_ts"]) * GAME["regen"])

def week_pts(uid: int, week: int) -> int:
    r = db.execute("SELECT pts FROM weekly WHERE user_id=? AND week=?", (uid, week)).fetchone()
    return r["pts"] if r else 0

def rank_of(uid: int, week: int) -> int:
    pts = week_pts(uid, week)
    return db.execute("SELECT COUNT(*) c FROM weekly WHERE week=? AND pts>?", (week, pts)).fetchone()["c"] + 1

def task_row(uid: int, tid: str):
    day = day_id() if tid in DAILY_TASKS else 0
    r = db.execute("SELECT * FROM tasks WHERE user_id=? AND task=? AND day=?", (uid, tid, day)).fetchone()
    return day, r

def streak_info(u):
    today = day_id()
    claimed = u["last_daily"] == today
    alive = claimed or u["last_daily"] == today - 1
    streak = u["streak"] if alive else 0
    filled = (streak - 1) % 7 + 1 if claimed else streak % 7
    return streak, claimed, filled

# ============================================================
# HOLAT (frontendga yuboriladi)
# ============================================================
BOT_USERNAME = ""

def state(uid: int) -> dict:
    u = get_user(uid)
    streak, claimed, filled = streak_info(u)
    today_taps = u["today_taps"] if u["tap_day"] == day_id() else 0
    tasks = []
    for t in TASKS:
        _, r = task_row(uid, t["id"])
        count = r["count"] if r else 0
        if t["type"] == "timer":
            prog, goal, done = count, t["limit"], count >= t["limit"]
        elif t["type"] == "taps":
            prog, goal, done = min(today_taps, t["goal"]), t["goal"], count > 0
        elif t["type"] == "streak":
            prog, goal, done = min(streak, t["goal"]), t["goal"], count > 0
        else:
            prog, goal, done = min(count, 1), 1, count > 0
        tasks.append({**t, "prog": prog, "goal": goal, "done": done})
    w = week_id()
    return {
        "user": {"id": uid, "name": u["name"], "username": u["username"], "photo": u["photo"]},
        "bal": u["bal"], "taps": u["taps"], "energy": current_energy(u),
        "week_pts": week_pts(uid, w), "rank": rank_of(uid, w), "best": u["best"],
        "week_ends": week_end_ms(),
        "streak": streak, "daily_claimed": claimed, "daily_filled": filled,
        "today_taps": today_taps, "refs": u["refs"],
        "ref_link": f"https://t.me/{BOT_USERNAME}?start=ref_{uid}",
        "tasks": tasks, "game": GAME,
    }

# ============================================================
# API
# ============================================================
class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code

def auth(request: web.Request) -> int:
    init_data = request.headers.get("X-Init-Data", "")
    try:
        data = safe_parse_webapp_init_data(token=BOT_TOKEN, init_data=init_data)
    except ValueError:
        raise ApiError("Ilovani Telegram ichida oching", 401)
    u = data.user
    name = " ".join(x for x in (u.first_name, u.last_name) if x)
    ensure_user(u.id, name, u.username, u.photo_url)
    return u.id

@web.middleware
async def mw(request, handler):
    if request.method == "OPTIONS":
        resp = web.Response()
    else:
        try:
            resp = await handler(request)
        except ApiError as e:
            resp = web.json_response({"error": str(e)}, status=e.code)
        except web.HTTPException:
            raise
        except Exception:
            log.exception("API xato")
            resp = web.json_response({"error": "Server xatosi"}, status=500)
    # index.html boshqa domenda (masalan GitHub Pages) tursa ham ishlashi uchun
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Init-Data"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp

async def body(request) -> dict:
    try:
        return await request.json()
    except json.JSONDecodeError:
        return {}

async def api_me(request):
    return web.json_response(state(auth(request)))

async def api_tap(request):
    uid = auth(request)
    n = int((await body(request)).get("n", 0))
    n = max(0, min(n, 100))                                   # bitta so'rovda ko'pi bilan 100 ta
    u = get_user(uid)
    energy = current_energy(u)
    n = min(n, int(energy // GAME["per_tap"]))                # energiya — asosiy cheklov (cheat'ga qarshi)
    today = day_id()
    today_taps = (u["today_taps"] if u["tap_day"] == today else 0) + n
    db.execute("UPDATE users SET taps=taps+?, energy=?, energy_ts=?, today_taps=?, tap_day=? WHERE id=?",
               (n, energy - n * GAME["per_tap"], time.time(), today_taps, today, uid))
    if n:
        earn(uid, n * GAME["per_tap"])
    else:
        db.commit()
    return web.json_response({"accepted": n, "state": state(uid)})

async def api_daily(request):
    uid = auth(request)
    u = get_user(uid)
    streak, claimed, filled = streak_info(u)
    if claimed:
        raise ApiError("Bugungi bonus olingan")
    amount = GAME["daily"][filled]
    db.execute("UPDATE users SET streak=?, last_daily=? WHERE id=?", (streak + 1, day_id(), uid))
    earn(uid, amount)
    return web.json_response({"reward": amount, "state": state(uid)})

async def api_task(request):
    uid = auth(request)
    b = await body(request)
    t = TASK_BY_ID.get(b.get("id"))
    if not t:
        raise ApiError("Vazifa topilmadi")
    day, r = task_row(uid, t["id"])
    count = r["count"] if r else 0
    st = state(uid)
    ts = next(x for x in st["tasks"] if x["id"] == t["id"])
    if ts["done"]:
        raise ApiError("Bajarilgan")

    if t["type"] == "timer" and b.get("action") == "start":
        db.execute("INSERT INTO tasks(user_id,task,day,started) VALUES(?,?,?,?) "
                   "ON CONFLICT(user_id,task,day) DO UPDATE SET started=excluded.started", (uid, t["id"], day, time.time()))
        db.commit()
        return web.json_response({"ok": True})

    if t["type"] == "channel":
        try:
            m = await bot.get_chat_member(CHANNEL, uid)
            ok = m.status in ("member", "administrator", "creator")
        except Exception:
            log.exception("Obunani tekshirib bo'lmadi (bot kanalda adminmi?)")
            ok = False
        if not ok:
            raise ApiError("Avval kanalga obuna bo'ling")
    elif t["type"] == "timer":
        if not r or not r["started"] or time.time() - r["started"] < t["sec"]:
            raise ApiError(f"Kamida {t['sec']} soniya qoling")
    elif t["type"] in ("taps", "streak"):
        if ts["prog"] < ts["goal"]:
            raise ApiError("Hali bajarilmagan")
    # share — tekshirib bo'lmaydi, bosganda beriladi

    db.execute("INSERT INTO tasks(user_id,task,day,count,started) VALUES(?,?,?,1,0) "
               "ON CONFLICT(user_id,task,day) DO UPDATE SET count=?, started=0", (uid, t["id"], day, count + 1))
    earn(uid, t["reward"])
    return web.json_response({"reward": t["reward"], "state": state(uid)})

async def api_top(request):
    uid = auth(request)
    which = request.query.get("w", "now")
    w = week_id() - (1 if which == "prev" else 0)
    rows = db.execute("SELECT w.user_id, w.pts, u.name, u.photo FROM weekly w JOIN users u ON u.id=w.user_id "
                      "WHERE w.week=? AND w.pts>0 ORDER BY w.pts DESC, w.user_id LIMIT 10", (w,)).fetchall()
    top = [{"pos": i + 1, "id": r["user_id"], "name": r["name"], "photo": r["photo"], "pts": r["pts"],
            "me": r["user_id"] == uid} for i, r in enumerate(rows)]
    total = db.execute("SELECT COUNT(*) c FROM weekly WHERE week=? AND pts>0", (w,)).fetchone()["c"]
    my_pts = week_pts(uid, w)
    my_pos = rank_of(uid, w)
    gap = max(0, top[9]["pts"] - my_pts + 1) if len(top) == 10 and my_pos > 10 else 0
    return web.json_response({"top": top, "total": total, "me": {"pos": my_pos, "pts": my_pts, "gap": gap}})

async def index(request):
    return web.FileResponse(BASE / "index.html")

def make_app() -> web.Application:
    app = web.Application(middlewares=[mw])
    app.router.add_get("/", index)
    app.router.add_get("/api/me", api_me)
    app.router.add_post("/api/tap", api_tap)
    app.router.add_post("/api/daily", api_daily)
    app.router.add_post("/api/task", api_task)
    app.router.add_get("/api/top", api_top)
    app.router.add_route("OPTIONS", "/api/{tail:.*}", lambda r: web.Response())
    assets = BASE / "assets"            # rasmlar va .tgs fayllar shu papkaga
    assets.mkdir(exist_ok=True)
    app.router.add_static("/assets", assets)
    return app

# ============================================================
# BOT
# ============================================================
bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
router = Router()

def open_kb(text="🚀 ULTRACOIN ni ochish"):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, web_app=WebAppInfo(url=WEBAPP_URL))]])

@router.message(CommandStart())
async def cmd_start(m: Message, command: CommandObject):
    uid = m.from_user.id
    ref = None
    if command.args and command.args.startswith("ref_"):
        try:
            ref = int(command.args[4:])
        except ValueError:
            pass
        if ref == uid or not get_user(ref or 0):
            ref = None
    is_new = ensure_user(uid, m.from_user.full_name, m.from_user.username, ref_by=ref)
    if is_new and ref:
        b = GAME["ref_bonus"]
        earn(ref, b)
        earn(uid, b)
        db.execute("UPDATE users SET refs=refs+1 WHERE id=?", (ref,))
        db.commit()
        try:
            await bot.send_message(ref, f"🎉 <b>{html.escape(m.from_user.full_name)}</b> sizning havolangiz orqali qo'shildi! +{b:,} UC".replace(",", " "))
        except Exception:
            pass
    await send_welcome(m)

# /start da chiqadigan rasm, matn va tugma — shu yerdan o'zgartiring
WELCOME_IMAGE = BASE / "assets" / "welcome.jpg"
WELCOME_TEXT = (
    "🎄 <b>UltraCoin — Hammasi tekin!</b>\n\n"
    "🎁 Vazifalarni bajaring, <b>UC tanga</b> yig'ing va haftalik "
    "<b>Top-10</b> ga kirib sovg'alarni yutib oling.\n\n"
    "🪙 Har kuni tanga\n"
    "📦 Kunlik bonus\n"
    "🏆 Har dushanba — yangi g'oliblar\n\n"
    "👇 Boshlash uchun tugmani bosing"
)
WELCOME_BUTTON = "🚀 UltraCoin'ni ochish"
_welcome_file_id = None   # rasm bir marta yuklanadi, keyin Telegram file_id bilan tez yuboriladi

async def send_welcome(m: Message):
    global _welcome_file_id
    kb = open_kb(WELCOME_BUTTON)
    if not WELCOME_IMAGE.exists():
        return await m.answer(WELCOME_TEXT, reply_markup=kb)
    msg = await m.answer_photo(_welcome_file_id or FSInputFile(WELCOME_IMAGE), caption=WELCOME_TEXT, reply_markup=kb)
    _welcome_file_id = msg.photo[-1].file_id

def top_text(w: int, title: str) -> str:
    rows = db.execute("SELECT w.pts, u.name FROM weekly w JOIN users u ON u.id=w.user_id "
                      "WHERE w.week=? AND w.pts>0 ORDER BY w.pts DESC, w.user_id LIMIT 10", (w,)).fetchall()
    if not rows:
        return f"{title}\n\nHali hech kim yo'q."
    lines = [f"{i + 1}. {GAME['prizes'][i]['ico']} {r['name']} — {r['pts']:,} UC".replace(",", " ") for i, r in enumerate(rows)]
    return f"{title}\n\n" + "\n".join(lines)

@router.message(Command("top"))
async def cmd_top(m: Message):
    await m.answer(top_text(week_id(), "🏆 <b>Bu haftaning Top-10</b>"), reply_markup=open_kb("Reytingni ochish"))

@router.message(Command("winners"))
async def cmd_winners(m: Message):
    if m.from_user.id not in ADMIN_IDS:
        return
    w = week_id() - 1
    rows = db.execute("SELECT * FROM winners WHERE week=? ORDER BY pos", (w,)).fetchall()
    if not rows:
        return await m.answer("O'tgan hafta g'oliblari yo'q.")
    lines = []
    for r in rows:
        u = get_user(r["user_id"])
        uname = f"@{u['username']}" if u["username"] else f"<a href='tg://user?id={u['id']}'>{u['name']}</a>"
        lines.append(f"{r['pos']}. {uname} (<code>{u['id']}</code>) — {r['pts']} UC → {r['prize']}")
    await m.answer("🎁 <b>O'tgan hafta g'oliblari</b>\n\n" + "\n".join(lines))

@router.message(Command("stats"))
async def cmd_stats(m: Message):
    if m.from_user.id not in ADMIN_IDS:
        return
    users = db.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    active = db.execute("SELECT COUNT(*) c FROM weekly WHERE week=? AND pts>0", (week_id(),)).fetchone()["c"]
    await m.answer(f"👥 Foydalanuvchilar: {users}\n🔥 Bu hafta faol: {active}")

# ============================================================
# HAFTALIK YANGILANISH
# ============================================================
def meta_get(k, default=None):
    r = db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default

def meta_set(k, v):
    db.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
    db.commit()

async def close_week(w: int):
    rows = db.execute("SELECT user_id, pts FROM weekly WHERE week=? AND pts>0 ORDER BY pts DESC, user_id LIMIT 10",
                      (w,)).fetchall()
    for i, r in enumerate(rows):
        prize = GAME["prizes"][i]
        db.execute("INSERT OR IGNORE INTO winners(week,pos,user_id,pts,prize) VALUES(?,?,?,?,?)",
                   (w, i + 1, r["user_id"], r["pts"], prize["name"]))
        db.execute("UPDATE users SET best=? WHERE id=? AND (best IS NULL OR best>?)", (i + 1, r["user_id"], i + 1))
    db.commit()
    for i, r in enumerate(rows):
        prize = GAME["prizes"][i]
        try:
            await bot.send_message(r["user_id"],
                f"🎉 Tabriklaymiz! O'tgan haftada <b>{i + 1}-o'rin</b>ni egalladingiz.\n"
                f"Sovg'angiz: {prize['ico']} <b>{prize['name']}</b>\nTez orada siz bilan bog'lanamiz.")
        except Exception:
            pass
        await asyncio.sleep(0.05)
    for a in ADMIN_IDS:
        try:
            await bot.send_message(a, top_text(w, "📋 <b>Hafta yopildi. G'oliblar:</b>") + "\n\n/winners — batafsil")
        except Exception:
            pass

async def weekly_loop():
    if meta_get("last_week") is None:
        meta_set("last_week", week_id())
    while True:
        try:
            last, cur = int(meta_get("last_week")), week_id()
            for w in range(last, cur):
                log.info("Hafta yopilmoqda: %s", w)
                await close_week(w)
            if cur > last:
                meta_set("last_week", cur)
        except Exception:
            log.exception("Haftalik yangilanishda xato")
        await asyncio.sleep(60)

# ============================================================
async def main():
    global BOT_USERNAME
    BOT_USERNAME = (await bot.get_me()).username
    runner = web.AppRunner(make_app())
    await runner.setup()
    await web.TCPSite(runner, HOST, PORT).start()
    log.info("Server: http://%s:%s  |  Bot: @%s", HOST, PORT, BOT_USERNAME)
    asyncio.create_task(weekly_loop())
    dp = Dispatcher()
    dp.include_router(router)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
