"""
ULTRACOIN — Telegram bot + mini ilova serveri (bitta fayl).

Ishga tushirish:
    pip install -r requirements.txt
    .env.example -> .env nusxalab, qiymatlarni to'ldiring
    python bot.py

Server index.html ni "/" manzilida beradi, API esa "/api/..." da ishlaydi.
Telegram mini ilova uchun WEBAPP_URL albatta HTTPS bo'lishi kerak.

Vazifalar, kanallar, sovg'alar, bonuslar va kutib olish xabari — ADMIN PANEL dan
o'zgartiriladi (botda /admin yoki mini ilova → Profil → Admin panel).
"""
import asyncio
import html
import json
import logging
import os
import sqlite3
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from aiogram.utils.web_app import safe_parse_webapp_init_data
from dotenv import load_dotenv

# ============================================================
# .env SOZLAMALARI
# ============================================================
load_dotenv(Path(__file__).parent / ".env")
BOT_TOKEN = os.environ["BOT_TOKEN"]
WEBAPP_URL = os.environ["WEBAPP_URL"]                 # https://sizning-domen.uz/
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x}
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8080"))
DB_PATH = os.getenv("DB_PATH", "ultracoin.db")

TZ = timezone(timedelta(hours=5))                     # Toshkent vaqti — hafta dushanba 00:00 da yangilanadi
BASE = Path(__file__).parent

# ============================================================
# BOSHLANG'ICH SOZLAMALAR (admin paneldan o'zgartirilgach bazada saqlanadi)
# ============================================================
DEFAULT_CONFIG = {
    "energy_max": 1000,
    "regen": 2,               # soniyasiga energiya
    "per_tap": 1,
    "daily": [100, 200, 300, 500, 800, 1200, 2000],
    "ref_bonus": 2000,
    "prizes": [               # 1..10-o'rin
        {"ico": "🏆", "name": "Oltin kubok + 1 oy Premium"},
        {"ico": "💎", "name": "Olmos sovg'a + 50 000 UltraCoin"},
        {"ico": "🎁", "name": "Sirli quti + 30 000 UltraCoin"},
        {"ico": "⭐", "name": "20 000 UltraCoin"},
        {"ico": "⭐", "name": "15 000 UltraCoin"},
        {"ico": "⭐", "name": "10 000 UltraCoin"},
        {"ico": "✨", "name": "7 000 UltraCoin"},
        {"ico": "✨", "name": "5 000 UltraCoin"},
        {"ico": "✨", "name": "3 000 UltraCoin"},
        {"ico": "✨", "name": "2 000 UltraCoin"},
    ],
    # Vazifa turlari:
    #   channel — kanalga obuna (bot kanalda admin bo'lishi kerak), maydon: channel="@kanal"
    #   timer   — havolani ochib N soniya qolish, kuniga limit marta; maydonlar: url, sec, limit
    #   taps    — bugun N marta bosish; maydon: goal
    #   share   — botni ulashish (tekshirib bo'lmaydi)
    #   streak  — N kun ketma-ket kirish; maydon: goal
    "tasks": [
        {"id": "streak7", "ico": "🔥", "title": "7 kun ketma-ket kiring", "reward": 3000, "type": "streak", "goal": 7},
        {"id": "tap500", "ico": "👆", "title": "Bugun 500 marta bosing", "reward": 500, "type": "taps", "goal": 500},
        {"id": "share", "ico": "📤", "title": "Botni do'stga ulashing", "reward": 400, "type": "share"},
    ],
    "welcome_text": (
        '<tg-emoji emoji-id="5449857802593901902">🎄</tg-emoji> <b>UltraCoin — Hammasi tekin!</b>\n\n'
        '<tg-emoji emoji-id="5393265462370932787">🎁</tg-emoji> Vazifalarni bajaring, <b>UltraCoin</b> yig\'ing va haftalik '
        '<b>Top-10</b> ga kirib sovg\'alarni yutib oling.\n\n'
        '<tg-emoji emoji-id="4918086107695940770">🪙</tg-emoji> Har kuni tanga\n'
        '<tg-emoji emoji-id="6005639597332110711">📦</tg-emoji> Kunlik bonus\n'
        '<tg-emoji emoji-id="5469691948681961086">🏆</tg-emoji> Har dushanba — yangi g\'oliblar\n\n'
        '<tg-emoji emoji-id="5278263456707942882">👇</tg-emoji> Boshlash uchun tugmani bosing'
    ),
    "welcome_button": "UltraCoin'ni ochish",
    "button_style": "success",           # primary (ko'k) | success (yashil) | danger (qizil) | "" (oddiy)
    "button_emoji_id": "5449857802593901902",  # tugmadagi custom emoji ID (bo'sh = yo'q)
    "welcome_photo": "",      # Telegram file_id (botga /setphoto izohli rasm yuborib o'rnatiladi)
}
TASK_TYPES = {"channel", "timer", "taps", "share", "streak"}
DAILY_TYPES = {"timer", "taps"}                       # har kuni yangilanadigan vazifalar
WELCOME_IMAGE = BASE / "assets" / "welcome.jpg"       # welcome_photo bo'lmasa shu fayl yuboriladi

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
  created REAL, banned INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS weekly(user_id INTEGER, week INTEGER, pts INTEGER DEFAULT 0, PRIMARY KEY(user_id, week));
CREATE INDEX IF NOT EXISTS weekly_rank ON weekly(week, pts DESC);
CREATE TABLE IF NOT EXISTS tasks(user_id INTEGER, task TEXT, day INTEGER, count INTEGER DEFAULT 0, started REAL DEFAULT 0,
  PRIMARY KEY(user_id, task, day));
CREATE TABLE IF NOT EXISTS winners(week INTEGER, pos INTEGER, user_id INTEGER, pts INTEGER, prize TEXT, PRIMARY KEY(week, pos));
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
""")
try:                                                   # eski bazalar uchun
    db.execute("ALTER TABLE users ADD COLUMN banned INTEGER DEFAULT 0")
except sqlite3.OperationalError:
    pass
db.commit()

def meta_get(k, default=None):
    r = db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default

def meta_set(k, v):
    db.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
    db.commit()

# ---------- Sozlamalar (bazada) ----------
_cfg_cache = None

def cfg() -> dict:
    global _cfg_cache
    if _cfg_cache is None:
        saved = json.loads(meta_get("config", "{}"))
        _cfg_cache = {**deepcopy(DEFAULT_CONFIG), **saved}
    return _cfg_cache

def save_cfg(c: dict):
    global _cfg_cache
    meta_set("config", json.dumps(c, ensure_ascii=False))
    _cfg_cache = None

def task_by_id(tid):
    return next((t for t in cfg()["tasks"] if t["id"] == tid), None)

def task_url(t) -> str:
    if t["type"] == "channel":
        return f"https://t.me/{t.get('channel', '').lstrip('@')}"
    return t.get("url", "")

# ---------- Foydalanuvchilar ----------
def get_user(uid: int):
    return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

def ensure_user(uid: int, name: str, username: str | None, photo: str | None = None, ref_by: int | None = None) -> bool:
    """Foydalanuvchini yaratadi yoki yangilaydi. Yangi bo'lsa True qaytaradi."""
    if get_user(uid):
        db.execute("UPDATE users SET name=?, username=?, photo=COALESCE(?, photo) WHERE id=?", (name, username, photo, uid))
        db.commit()
        return False
    db.execute("INSERT INTO users(id,name,username,photo,energy,energy_ts,ref_by,created) VALUES(?,?,?,?,?,?,?,?)",
               (uid, name, username, photo, cfg()["energy_max"], time.time(), ref_by, time.time()))
    db.commit()
    return True

def earn(uid: int, n: int):
    db.execute("UPDATE users SET bal=bal+? WHERE id=?", (n, uid))
    db.execute("INSERT INTO weekly(user_id,week,pts) VALUES(?,?,?) "
               "ON CONFLICT(user_id,week) DO UPDATE SET pts=pts+excluded.pts", (uid, week_id(), n))
    db.commit()

def current_energy(u) -> float:
    c = cfg()
    return min(c["energy_max"], u["energy"] + (time.time() - u["energy_ts"]) * c["regen"])

def week_pts(uid: int, week: int) -> int:
    r = db.execute("SELECT pts FROM weekly WHERE user_id=? AND week=?", (uid, week)).fetchone()
    return r["pts"] if r else 0

TOP_SQL = ("SELECT w.user_id, w.pts, u.name, u.username, u.photo FROM weekly w JOIN users u ON u.id=w.user_id "
           "WHERE w.week=? AND w.pts>0 AND u.banned=0 ORDER BY w.pts DESC, w.user_id LIMIT ?")

def rank_of(uid: int, week: int) -> int:
    pts = week_pts(uid, week)
    return db.execute("SELECT COUNT(*) c FROM weekly w JOIN users u ON u.id=w.user_id "
                      "WHERE w.week=? AND w.pts>? AND u.banned=0", (week, pts)).fetchone()["c"] + 1

def task_row(uid: int, t: dict):
    day = day_id() if t["type"] in DAILY_TYPES else 0
    r = db.execute("SELECT * FROM tasks WHERE user_id=? AND task=? AND day=?", (uid, t["id"], day)).fetchone()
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

def public_game() -> dict:
    c = cfg()
    return {k: c[k] for k in ("energy_max", "regen", "per_tap", "daily", "ref_bonus", "prizes")}

def state(uid: int) -> dict:
    u = get_user(uid)
    streak, claimed, filled = streak_info(u)
    today_taps = u["today_taps"] if u["tap_day"] == day_id() else 0
    tasks = []
    for t in cfg()["tasks"]:
        _, r = task_row(uid, t)
        count = r["count"] if r else 0
        if t["type"] == "timer":
            prog, goal, done = count, int(t.get("limit", 1)), count >= int(t.get("limit", 1))
        elif t["type"] == "taps":
            prog, goal, done = min(today_taps, int(t["goal"])), int(t["goal"]), count > 0
        elif t["type"] == "streak":
            prog, goal, done = min(streak, int(t["goal"])), int(t["goal"]), count > 0
        else:
            prog, goal, done = min(count, 1), 1, count > 0
        tasks.append({**t, "url": task_url(t), "prog": prog, "goal": goal, "done": done})
    w = week_id()
    return {
        "user": {"id": uid, "name": u["name"], "username": u["username"], "photo": u["photo"]},
        "is_admin": uid in ADMIN_IDS,
        "bal": u["bal"], "taps": u["taps"], "energy": current_energy(u),
        "week_pts": week_pts(uid, w), "rank": rank_of(uid, w), "best": u["best"],
        "week_ends": week_end_ms(),
        "streak": streak, "daily_claimed": claimed, "daily_filled": filled,
        "today_taps": today_taps, "refs": u["refs"],
        "ref_link": f"https://t.me/{BOT_USERNAME}?start=ref_{uid}",
        "tasks": tasks, "game": public_game(),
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
    if get_user(u.id)["banned"]:
        raise ApiError("Hisobingiz bloklangan", 403)
    return u.id

def admin_auth(request) -> int:
    uid = auth(request)
    if uid not in ADMIN_IDS:
        raise ApiError("Ruxsat yo'q", 403)
    return uid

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
    c = cfg()
    n = int((await body(request)).get("n", 0))
    n = max(0, min(n, 100))                                   # bitta so'rovda ko'pi bilan 100 ta
    u = get_user(uid)
    energy = current_energy(u)
    n = min(n, int(energy // c["per_tap"]))                   # energiya — asosiy cheklov (cheat'ga qarshi)
    today = day_id()
    today_taps = (u["today_taps"] if u["tap_day"] == today else 0) + n
    db.execute("UPDATE users SET taps=taps+?, energy=?, energy_ts=?, today_taps=?, tap_day=? WHERE id=?",
               (n, energy - n * c["per_tap"], time.time(), today_taps, today, uid))
    if n:
        earn(uid, n * c["per_tap"])
    else:
        db.commit()
    return web.json_response({"accepted": n, "state": state(uid)})

async def api_daily(request):
    uid = auth(request)
    u = get_user(uid)
    streak, claimed, filled = streak_info(u)
    if claimed:
        raise ApiError("Bugungi bonus olingan")
    amount = cfg()["daily"][filled]
    db.execute("UPDATE users SET streak=?, last_daily=? WHERE id=?", (streak + 1, day_id(), uid))
    earn(uid, amount)
    return web.json_response({"reward": amount, "state": state(uid)})

async def api_task(request):
    uid = auth(request)
    b = await body(request)
    t = task_by_id(b.get("id"))
    if not t:
        raise ApiError("Vazifa topilmadi")
    day, r = task_row(uid, t)
    count = r["count"] if r else 0
    ts = next(x for x in state(uid)["tasks"] if x["id"] == t["id"])
    if ts["done"]:
        raise ApiError("Bajarilgan")

    if t["type"] == "timer" and b.get("action") == "start":
        db.execute("INSERT INTO tasks(user_id,task,day,started) VALUES(?,?,?,?) "
                   "ON CONFLICT(user_id,task,day) DO UPDATE SET started=excluded.started", (uid, t["id"], day, time.time()))
        db.commit()
        return web.json_response({"ok": True})

    if t["type"] == "channel":
        try:
            m = await bot.get_chat_member(t.get("channel", ""), uid)
            ok = m.status in ("member", "administrator", "creator")
        except Exception:
            log.exception("Obunani tekshirib bo'lmadi: %s (bot kanalda adminmi?)", t.get("channel"))
            ok = False
        if not ok:
            raise ApiError("Avval kanalga obuna bo'ling")
    elif t["type"] == "timer":
        sec = int(t.get("sec", 10))
        if not r or not r["started"] or time.time() - r["started"] < sec:
            raise ApiError(f"Kamida {sec} soniya qoling")
    elif t["type"] in ("taps", "streak"):
        if ts["prog"] < ts["goal"]:
            raise ApiError("Hali bajarilmagan")
    # share — tekshirib bo'lmaydi, bosganda beriladi

    reward = int(t["reward"])
    db.execute("INSERT INTO tasks(user_id,task,day,count,started) VALUES(?,?,?,1,0) "
               "ON CONFLICT(user_id,task,day) DO UPDATE SET count=?, started=0", (uid, t["id"], day, count + 1))
    earn(uid, reward)
    return web.json_response({"reward": reward, "state": state(uid)})

async def api_top(request):
    uid = auth(request)
    which = request.query.get("w", "now")
    w = week_id() - (1 if which == "prev" else 0)
    rows = db.execute(TOP_SQL, (w, 10)).fetchall()
    top = [{"pos": i + 1, "id": r["user_id"], "name": r["name"], "photo": r["photo"], "pts": r["pts"],
            "me": r["user_id"] == uid} for i, r in enumerate(rows)]
    total = db.execute("SELECT COUNT(*) c FROM weekly w JOIN users u ON u.id=w.user_id "
                       "WHERE w.week=? AND w.pts>0 AND u.banned=0", (w,)).fetchone()["c"]
    my_pts = week_pts(uid, w)
    my_pos = rank_of(uid, w)
    gap = max(0, top[9]["pts"] - my_pts + 1) if len(top) == 10 and my_pos > 10 else 0
    return web.json_response({"top": top, "total": total, "me": {"pos": my_pos, "pts": my_pts, "gap": gap}})

# ============================================================
# ADMIN API
# ============================================================
def stats() -> dict:
    one = lambda q, *a: db.execute(q, a).fetchone()[0]
    day_ago = time.time() - 86400
    return {
        "users": one("SELECT COUNT(*) FROM users"),
        "new_today": one("SELECT COUNT(*) FROM users WHERE created>?", day_ago),
        "active_week": one("SELECT COUNT(*) FROM weekly WHERE week=? AND pts>0", week_id()),
        "banned": one("SELECT COUNT(*) FROM users WHERE banned=1"),
        "total_uc": one("SELECT COALESCE(SUM(bal),0) FROM users"),
        "refs": one("SELECT COUNT(*) FROM users WHERE ref_by IS NOT NULL"),
    }

def user_row(r) -> dict:
    return {"id": r["id"], "name": r["name"], "username": r["username"], "bal": r["bal"],
            "taps": r["taps"], "refs": r["refs"], "banned": bool(r["banned"]),
            "week_pts": week_pts(r["id"], week_id())}

async def api_admin_get(request):
    admin_auth(request)
    c = cfg()
    return web.json_response({"config": {**c, "has_custom_photo": bool(c.get("welcome_photo"))},
                              "stats": stats(), "bot": BOT_USERNAME})

def _int(v, lo=0, hi=10**9):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        raise ApiError(f"Noto'g'ri son: {v}")

async def api_admin_save(request):
    admin_auth(request)
    b = (await body(request)).get("config") or {}
    c = deepcopy(cfg())
    for k in ("energy_max", "per_tap", "ref_bonus"):
        if k in b:
            c[k] = _int(b[k], 1 if k != "ref_bonus" else 0)
    if "regen" in b:
        try:
            c["regen"] = max(0.0, min(1000.0, float(b["regen"])))
        except (TypeError, ValueError):
            raise ApiError("Noto'g'ri son: regen")
    if "daily" in b:
        if not isinstance(b["daily"], list) or len(b["daily"]) != 7:
            raise ApiError("Kunlik bonus 7 ta bo'lishi kerak")
        c["daily"] = [_int(x) for x in b["daily"]]
    if "prizes" in b:
        if not isinstance(b["prizes"], list) or len(b["prizes"]) != 10:
            raise ApiError("Sovg'alar 10 ta bo'lishi kerak")
        c["prizes"] = [{"ico": str(p.get("ico", ""))[:8], "name": str(p.get("name", ""))[:120]} for p in b["prizes"]]
    if "tasks" in b:
        tasks, seen = [], set()
        for i, t in enumerate(b["tasks"]):
            typ = t.get("type")
            if typ not in TASK_TYPES:
                raise ApiError(f"Noto'g'ri vazifa turi: {typ}")
            tid = str(t.get("id") or f"t{int(time.time())}{i}")[:40]
            if tid in seen:
                tid = f"{tid}_{i}"
            seen.add(tid)
            title = str(t.get("title", "")).strip()[:100]
            if not title:
                raise ApiError("Vazifa nomi bo'sh bo'lmasin")
            nt = {"id": tid, "ico": str(t.get("ico", "⭐"))[:8], "title": title, "type": typ,
                  "reward": _int(t.get("reward", 0))}
            if typ == "channel":
                ch = str(t.get("channel", "")).strip()
                if ch.startswith("https://t.me/"):
                    ch = "@" + ch.split("/")[-1]
                if not ch.startswith("@") and not ch.lstrip("-").isdigit():
                    ch = "@" + ch
                if len(ch) < 2:
                    raise ApiError(f"'{title}' uchun kanal yozilmagan")
                nt["channel"] = ch
            elif typ == "timer":
                url = str(t.get("url", "")).strip()
                if not url.startswith(("https://", "http://")):
                    raise ApiError(f"'{title}' uchun havola https:// bilan boshlansin")
                nt.update(url=url, sec=_int(t.get("sec", 10), 1, 3600), limit=_int(t.get("limit", 1), 1, 1000))
            elif typ in ("taps", "streak"):
                nt["goal"] = _int(t.get("goal", 1), 1)
            tasks.append(nt)
        c["tasks"] = tasks
    if "welcome_text" in b:
        c["welcome_text"] = str(b["welcome_text"])[:1000]
    if "button_style" in b:
        c["button_style"] = b["button_style"] if b["button_style"] in ("primary", "success", "danger") else ""
    if "button_emoji_id" in b:
        c["button_emoji_id"] = "".join(ch for ch in str(b["button_emoji_id"]) if ch.isdigit())[:32]
    if "welcome_button" in b:
        c["welcome_button"] = str(b["welcome_button"])[:60] or "Ochish"
    if b.get("reset_photo"):
        c["welcome_photo"] = ""
    save_cfg(c)
    return web.json_response({"ok": True})

async def api_admin_check_channel(request):
    """Bot kanalda adminmi — tekshiradi."""
    admin_auth(request)
    ch = (await body(request)).get("channel", "")
    try:
        me = await bot.get_chat_member(ch, (await bot.get_me()).id)
        ok = me.status in ("administrator", "creator")
        return web.json_response({"ok": ok, "msg": "Bot kanalda admin ✓" if ok else "Bot kanalda admin emas!"})
    except Exception as e:
        return web.json_response({"ok": False, "msg": f"Kanal topilmadi yoki bot qo'shilmagan ({e.__class__.__name__})"})

async def api_admin_users(request):
    admin_auth(request)
    q = request.query.get("q", "").strip().lstrip("@")
    if q.isdigit():
        rows = db.execute("SELECT * FROM users WHERE id=?", (int(q),)).fetchall()
    elif q:
        like = f"%{q}%"
        rows = db.execute("SELECT * FROM users WHERE username LIKE ? OR name LIKE ? ORDER BY bal DESC LIMIT 30",
                          (like, like)).fetchall()
    else:
        rows = db.execute("SELECT * FROM users ORDER BY bal DESC LIMIT 30").fetchall()
    return web.json_response({"users": [user_row(r) for r in rows]})

async def api_admin_user(request):
    admin_auth(request)
    b = await body(request)
    uid = _int(b.get("id"), 1, 10**15)
    if not get_user(uid):
        raise ApiError("Foydalanuvchi topilmadi")
    if "add" in b:
        n = int(b["add"])
        if n:
            earn(uid, n) if n > 0 else db.execute("UPDATE users SET bal=MAX(0, bal+?) WHERE id=?", (n, uid))
            db.commit()
    if "banned" in b:
        db.execute("UPDATE users SET banned=? WHERE id=?", (1 if b["banned"] else 0, uid))
        db.commit()
    return web.json_response({"user": user_row(get_user(uid))})

async def api_admin_winners(request):
    admin_auth(request)
    w = week_id() - 1
    rows = db.execute("SELECT w.*, u.name, u.username FROM winners w JOIN users u ON u.id=w.user_id "
                      "WHERE w.week=? ORDER BY pos", (w,)).fetchall()
    cur = db.execute(TOP_SQL, (week_id(), 10)).fetchall()
    return web.json_response({
        "prev": [{"pos": r["pos"], "id": r["user_id"], "name": r["name"], "username": r["username"],
                  "pts": r["pts"], "prize": r["prize"]} for r in rows],
        "now": [{"pos": i + 1, "id": r["user_id"], "name": r["name"], "username": r["username"], "pts": r["pts"]}
                for i, r in enumerate(cur)],
    })

BROADCAST = {"running": False, "sent": 0, "failed": 0, "total": 0}

async def run_broadcast(text: str, with_button: bool):
    ids = [r["id"] for r in db.execute("SELECT id FROM users WHERE banned=0").fetchall()]
    BROADCAST.update(running=True, sent=0, failed=0, total=len(ids))
    kb = open_kb(cfg()["welcome_button"]) if with_button else None
    for uid in ids:
        try:
            await bot.send_message(uid, text, reply_markup=kb)
            BROADCAST["sent"] += 1
        except Exception:
            BROADCAST["failed"] += 1
        await asyncio.sleep(0.05)              # Telegram limiti: ~20 xabar/soniya
    BROADCAST["running"] = False

async def api_admin_broadcast(request):
    admin_auth(request)
    b = await body(request)
    if b.get("status"):
        return web.json_response(BROADCAST)
    text = str(b.get("text", "")).strip()
    if not text:
        raise ApiError("Xabar bo'sh")
    if BROADCAST["running"]:
        raise ApiError("Oldingi xabar hali yuborilmoqda")
    asyncio.create_task(run_broadcast(text, bool(b.get("button"))))
    return web.json_response({"ok": True})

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
    app.router.add_get("/api/admin", api_admin_get)
    app.router.add_post("/api/admin/config", api_admin_save)
    app.router.add_post("/api/admin/check-channel", api_admin_check_channel)
    app.router.add_get("/api/admin/users", api_admin_users)
    app.router.add_post("/api/admin/user", api_admin_user)
    app.router.add_get("/api/admin/winners", api_admin_winners)
    app.router.add_post("/api/admin/broadcast", api_admin_broadcast)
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

def open_kb(text="UltraCoin'ni ochish", page=""):
    c = cfg()
    url = WEBAPP_URL + (f"#{page}" if page else "")
    btn = InlineKeyboardButton(text=text, web_app=WebAppInfo(url=url),
                               style=c.get("button_style") or None,
                               icon_custom_emoji_id=c.get("button_emoji_id") or None)
    return InlineKeyboardMarkup(inline_keyboard=[[btn]])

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
        b = cfg()["ref_bonus"]
        earn(ref, b)
        earn(uid, b)
        db.execute("UPDATE users SET refs=refs+1 WHERE id=?", (ref,))
        db.commit()
        try:
            await bot.send_message(ref, f"🎉 <b>{html.escape(m.from_user.full_name)}</b> sizning havolangiz orqali qo'shildi! "
                                        f"+{b:,} UltraCoin".replace(",", " "))
        except Exception:
            pass
    await send_welcome(m)

async def send_welcome(m: Message):
    c = cfg()
    kb = open_kb(c["welcome_button"])
    photo = c.get("welcome_photo") or (FSInputFile(WELCOME_IMAGE) if WELCOME_IMAGE.exists() else None)
    if not photo:
        return await m.answer(c["welcome_text"], reply_markup=kb)
    try:
        msg = await m.answer_photo(photo, caption=c["welcome_text"], reply_markup=kb)
    except Exception:
        log.exception("Kutib olish rasmini yuborib bo'lmadi")
        return await m.answer(c["welcome_text"], reply_markup=kb)
    if not c.get("welcome_photo"):           # fayl bir marta yuklanadi, keyin file_id bilan tez yuboriladi
        c2 = deepcopy(c)
        c2["welcome_photo"] = msg.photo[-1].file_id
        save_cfg(c2)

def top_text(w: int, title: str) -> str:
    rows = db.execute(TOP_SQL, (w, 10)).fetchall()
    if not rows:
        return f"{title}\n\nHali hech kim yo'q."
    prizes = cfg()["prizes"]
    lines = [f"{i + 1}. {prizes[i]['ico']} {html.escape(r['name'] or '')} — {r['pts']:,} UltraCoin".replace(",", " ")
             for i, r in enumerate(rows)]
    return f"{title}\n\n" + "\n".join(lines)

@router.message(Command("top"))
async def cmd_top(m: Message):
    await m.answer(top_text(week_id(), "🏆 <b>Bu haftaning Top-10</b>"), reply_markup=open_kb("Reytingni ochish", "top"))

@router.message(Command("admin"))
async def cmd_admin(m: Message):
    if m.from_user.id not in ADMIN_IDS:
        return
    s = stats()
    await m.answer(
        f"⚙️ <b>Admin panel</b>\n\n👥 Foydalanuvchilar: {s['users']} (bugun +{s['new_today']})\n"
        f"🔥 Bu hafta faol: {s['active_week']}\n\n"
        "Kutib olish rasmini almashtirish: rasmni <code>/setphoto</code> izohi bilan yuboring.",
        reply_markup=open_kb("⚙️ Admin panelni ochish", "admin"))

@router.message(F.photo, F.caption.startswith("/setphoto"))
async def cmd_setphoto(m: Message):
    if m.from_user.id not in ADMIN_IDS:
        return
    c = deepcopy(cfg())
    c["welcome_photo"] = m.photo[-1].file_id
    save_cfg(c)
    await m.answer("✅ Kutib olish rasmi yangilandi. Tekshirish: /start")

@router.message(Command("winners"))
async def cmd_winners(m: Message):
    if m.from_user.id not in ADMIN_IDS:
        return
    rows = db.execute("SELECT * FROM winners WHERE week=? ORDER BY pos", (week_id() - 1,)).fetchall()
    if not rows:
        return await m.answer("O'tgan hafta g'oliblari yo'q.")
    lines = []
    for r in rows:
        u = get_user(r["user_id"])
        uname = f"@{u['username']}" if u["username"] else f"<a href='tg://user?id={u['id']}'>{html.escape(u['name'] or '')}</a>"
        lines.append(f"{r['pos']}. {uname} (<code>{u['id']}</code>) — {r['pts']} UltraCoin → {html.escape(r['prize'])}")
    await m.answer("🎁 <b>O'tgan hafta g'oliblari</b>\n\n" + "\n".join(lines))

# ============================================================
# HAFTALIK YANGILANISH
# ============================================================
async def close_week(w: int):
    rows = db.execute(TOP_SQL, (w, 10)).fetchall()
    prizes = cfg()["prizes"]
    for i, r in enumerate(rows):
        db.execute("INSERT OR IGNORE INTO winners(week,pos,user_id,pts,prize) VALUES(?,?,?,?,?)",
                   (w, i + 1, r["user_id"], r["pts"], prizes[i]["name"]))
        db.execute("UPDATE users SET best=? WHERE id=? AND (best IS NULL OR best>?)", (i + 1, r["user_id"], i + 1))
    db.commit()
    for i, r in enumerate(rows):
        try:
            await bot.send_message(r["user_id"],
                f"🎉 Tabriklaymiz! O'tgan haftada <b>{i + 1}-o'rin</b>ni egalladingiz.\n"
                f"Sovg'angiz: {prizes[i]['ico']} <b>{html.escape(prizes[i]['name'])}</b>\nTez orada siz bilan bog'lanamiz.")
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
    log.info("Server: http://%s:%s  |  Bot: @%s  |  Adminlar: %s", HOST, PORT, BOT_USERNAME, ADMIN_IDS or "yo'q!")
    asyncio.create_task(weekly_loop())
    dp = Dispatcher()
    dp.include_router(router)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
