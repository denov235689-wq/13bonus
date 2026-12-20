# -*- coding: utf-8 -*-
"""
UltraCoin — Telegram bot + Mini App server (qayta tiklangan versiya)
Bitta fayl: bot.py  |  Mini App: index.html (shu papkada)
Kerakli kutubxona: aiohttp  (VPS da bor)

Sozlash:
  1) Shu papkada token.txt fayl yarating va ichiga faqat bot tokenini yozing.
  2) python3 -u bot.py
"""
import asyncio, hashlib, hmac, json, logging, os, sqlite3, time
from urllib.parse import parse_qsl

from aiohttp import web, ClientSession, ClientTimeout

# ================== SOZLAMALAR ==================
BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
DB_PATH    = os.path.join(BASE_DIR, "ultracoin.db")
TOKEN_FILE = os.path.join(BASE_DIR, "token.txt")
WEBAPP_URL = "https://id468.vps.doliyev.uz/"
PORTS      = [3006, 8000]   # subdomen shu portlardan biriga ulanadi
ADMINS     = {7928569939}

DEFAULTS = {            # admin paneldan o'zgartirsa bo'ladi
    "uc_ref_reward": "100",      # har bir do'st uchun coin
    "uc_tap_value":  "0.1",      # har bir tap uchun coin
    "uc_start_bonus": "0",       # yangi foydalanuvchiga bonus
}
MAX_TAPS_PER_SEC = 12

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ultracoin")


def read_token():
    t = os.environ.get("BOT_TOKEN", "").strip()
    if not t and os.path.exists(TOKEN_FILE):
        t = open(TOKEN_FILE, encoding="utf-8").read().strip()
    if not t or ":" not in t:
        raise SystemExit("token.txt topilmadi yoki noto'g'ri. Ichiga bot tokenini yozing.")
    return t


TOKEN = read_token()
API = f"https://api.telegram.org/bot{TOKEN}/"

# ================== BAZA (eski bazaga moslashuvchan) ==================
db = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA busy_timeout=5000")

C = {}  # users jadvalidagi haqiqiy ustun nomlari


def cols(table):
    return {r["name"]: r for r in db.execute(f"PRAGMA table_info({table})")}


def pick(have, names):
    for n in names:
        if n in have:
            return n
    return None


def setup_db():
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
    if not exists:
        db.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT, username TEXT, "
                   "balance REAL DEFAULT 0, refs INTEGER DEFAULT 0, ref_by INTEGER, "
                   "taps REAL DEFAULT 0, last_tap REAL DEFAULT 0, created REAL)")
    have = cols("users")
    log.info("users ustunlari: %s", ", ".join(have))

    C["id"]  = pick(have, ["id", "user_id", "uid", "tg_id", "chat_id"]) or "id"
    want = {
        "bal":   (["balance", "coins", "coin", "bal", "points", "score"], "balance REAL DEFAULT 0"),
        "refs":  (["refs", "ref_count", "referrals", "invited", "friends"], "refs INTEGER DEFAULT 0"),
        "refby": (["ref_by", "referrer", "inviter", "ref", "parent", "invited_by"], "ref_by INTEGER"),
        "name":  (["name", "first_name", "full_name", "fname"], "name TEXT"),
        "uname": (["username", "uname", "user_name"], "username TEXT"),
        "ltap":  (["uc_last_tap"], "uc_last_tap REAL DEFAULT 0"),
        "created": (["created", "joined", "reg_date", "created_at"], "created REAL"),
    }
    for key, (names, ddl) in want.items():
        c = pick(have, names)
        if not c:
            db.execute(f"ALTER TABLE users ADD COLUMN {ddl}")
            c = ddl.split()[0]
            log.info("users ga ustun qo'shildi: %s", c)
        C[key] = c
    log.info("Ustun xaritasi: %s", C)

    db.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    for k, v in DEFAULTS.items():
        db.execute("INSERT OR IGNORE INTO meta(k,v) VALUES(?,?)", (k, v))
    db.execute("CREATE TABLE IF NOT EXISTS uc_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "title TEXT, url TEXT, chat TEXT, reward REAL, active INTEGER DEFAULT 1)")
    db.execute("CREATE TABLE IF NOT EXISTS uc_task_done(user_id INTEGER, task_id INTEGER, ts REAL, "
               "PRIMARY KEY(user_id, task_id))")


def setting(k, cast=float):
    r = db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    try:
        return cast(r["v"] if r else DEFAULTS.get(k, 0))
    except Exception:
        return cast(DEFAULTS.get(k, 0))


def get_user(uid):
    return db.execute(f"SELECT * FROM users WHERE {C['id']}=?", (uid,)).fetchone()


def create_user(uid, name, uname, ref_by=None):
    """Eski jadvalda NOT NULL ustunlar bo'lsa ham xato bermaydigan qo'shish."""
    vals = {C["id"]: uid, C["name"]: name, C["uname"]: uname,
            C["bal"]: setting("uc_start_bonus"), C["created"]: time.time()}
    if ref_by:
        vals[C["refby"]] = ref_by
    for cname, info in cols("users").items():
        if cname not in vals and info["notnull"] and info["dflt_value"] is None and not info["pk"]:
            t = (info["type"] or "").upper()
            vals[cname] = 0 if ("INT" in t or "REAL" in t or "NUM" in t) else ""
    keys = list(vals)
    db.execute(f"INSERT OR IGNORE INTO users({','.join(keys)}) VALUES({','.join('?'*len(keys))})",
               [vals[k] for k in keys])


def add_balance(uid, amount):
    db.execute(f"UPDATE users SET {C['bal']}=COALESCE({C['bal']},0)+? WHERE {C['id']}=?", (amount, uid))


def user_json(u):
    uid = u[C["id"]]
    bal = float(u[C["bal"]] or 0)
    rank = db.execute(f"SELECT COUNT(*)+1 FROM users WHERE COALESCE({C['bal']},0) > ?", (bal,)).fetchone()[0]
    return {"id": uid, "name": u[C["name"]] or "", "username": u[C["uname"]] or "",
            "balance": round(bal, 2), "refs": int(u[C["refs"]] or 0), "rank": rank,
            "ref_link": f"https://t.me/{BOT_USERNAME}?start={uid}", "is_admin": uid in ADMINS,
            "tap_value": setting("uc_tap_value"), "ref_reward": setting("uc_ref_reward")}


# ================== TELEGRAM API ==================
session: ClientSession = None
BOT_USERNAME = ""


async def tg(method, **params):
    try:
        async with session.post(API + method, json=params) as r:
            data = await r.json()
            if not data.get("ok"):
                log.warning("%s xato: %s", method, data.get("description"))
            return data
    except Exception as e:
        log.warning("%s ulanish xatosi: %s", method, e)
        return {"ok": False, "description": str(e)}


def start_keyboard(styled=True):
    btn = {"text": "Mini Appni ochish", "web_app": {"url": WEBAPP_URL}}
    if styled:
        btn["style"] = "success"
        btn["icon_custom_emoji_id"] = "5974412071238897156"
    return {"inline_keyboard": [[btn]]}


async def send_start(chat_id, name):
    text = (f"❄️ Salom, {name}! 👋\n\n"
            "UltraCoin'ga xush kelibsiz! Coin yig'ing, do'stlaringizni taklif qiling "
            "va TOP'ga chiqing 🏆\n\nPastdagi tugmani bosing 👇")
    r = await tg("sendMessage", chat_id=chat_id, text=text, reply_markup=start_keyboard(True))
    if not r.get("ok"):
        await tg("sendMessage", chat_id=chat_id, text=text, reply_markup=start_keyboard(False))


async def handle_update(upd):
    msg = upd.get("message")
    if not msg or "text" not in msg:
        return
    frm = msg["from"]
    uid, chat_id = frm["id"], msg["chat"]["id"]
    name = (frm.get("first_name", "") + " " + frm.get("last_name", "")).strip()
    uname = frm.get("username", "")
    text = msg["text"].strip()

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        ref = None
        if len(parts) > 1 and parts[1].isdigit() and int(parts[1]) != uid:
            ref = int(parts[1])
        if not get_user(uid):
            if ref and not get_user(ref):
                ref = None
            create_user(uid, name, uname, ref)
            if ref:
                rw = setting("uc_ref_reward")
                add_balance(ref, rw)
                db.execute(f"UPDATE users SET {C['refs']}=COALESCE({C['refs']},0)+1 WHERE {C['id']}=?", (ref,))
                await tg("sendMessage", chat_id=ref,
                         text=f"🎉 Yangi do'st qo'shildi: {name}\n+{rw:g} coin!")
        else:
            db.execute(f"UPDATE users SET {C['name']}=?, {C['uname']}=? WHERE {C['id']}=?", (name, uname, uid))
        await send_start(chat_id, name or "do'stim")
    elif text == "/admin" and uid in ADMINS:
        n = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        await tg("sendMessage", chat_id=chat_id,
                 text=f"👑 Admin\nFoydalanuvchilar: {n}\nAdmin panel Mini App ichida (⚙️ bo'lim).")


async def polling():
    await tg("deleteWebhook", drop_pending_updates=False)
    offset = 0
    while True:
        try:
            async with session.post(API + "getUpdates", json={"offset": offset, "timeout": 30},
                                    timeout=ClientTimeout(total=40)) as r:
                data = await r.json()
            if not data.get("ok"):
                log.warning("getUpdates: %s", data.get("description"))
                await asyncio.sleep(3)
                continue
            for upd in data["result"]:
                offset = upd["update_id"] + 1
                try:
                    await handle_update(upd)
                except Exception:
                    log.exception("update xatosi")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("polling: %s", e)
            await asyncio.sleep(3)


# ================== MINI APP API ==================
def check_init_data(init_data):
    """Telegram WebApp initData ni tekshiradi, foydalanuvchini qaytaradi."""
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        h = pairs.pop("hash", None)
        if not h:
            return None
        dcs = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest(), h):
            return None
        if time.time() - int(pairs.get("auth_date", 0)) > 7 * 86400:
            return None
        return json.loads(pairs.get("user", "{}"))
    except Exception:
        return None


def ok(**kw):
    return web.json_response({"ok": True, **kw})


def err(msg, code=400):
    return web.json_response({"ok": False, "error": msg}, status=code)


async def auth(request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    tu = check_init_data(body.get("initData", ""))
    if not tu or "id" not in tu:
        return None, body, None
    uid = tu["id"]
    u = get_user(uid)
    if not u:
        name = (tu.get("first_name", "") + " " + tu.get("last_name", "")).strip()
        create_user(uid, name, tu.get("username", ""))
        u = get_user(uid)
    return uid, body, u


async def api_me(request):
    uid, body, u = await auth(request)
    if not uid:
        return err("auth", 401)
    done = {r[0] for r in db.execute("SELECT task_id FROM uc_task_done WHERE user_id=?", (uid,))}
    tasks = [{"id": t["id"], "title": t["title"], "url": t["url"], "reward": t["reward"],
              "done": t["id"] in done}
             for t in db.execute("SELECT * FROM uc_tasks WHERE active=1 ORDER BY id DESC")]
    return ok(user=user_json(u), tasks=tasks)


async def api_tap(request):
    uid, body, u = await auth(request)
    if not uid:
        return err("auth", 401)
    try:
        n = max(0, min(int(body.get("n", 0)), 500))
    except Exception:
        n = 0
    now = time.time()
    last = float(u[C["ltap"]] or 0)
    allowed = int(max(1.0, min(now - last, 60)) * MAX_TAPS_PER_SEC) if last else n
    n = min(n, allowed)
    if n:
        add_balance(uid, n * setting("uc_tap_value"))
    db.execute(f"UPDATE users SET {C['ltap']}=? WHERE {C['id']}=?", (now, uid))
    return ok(user=user_json(get_user(uid)), accepted=n)


async def api_top(request):
    uid, body, u = await auth(request)
    if not uid:
        return err("auth", 401)
    rows = db.execute(f"SELECT {C['id']} AS id, {C['name']} AS name, {C['uname']} AS uname, "
                      f"COALESCE({C['bal']},0) AS bal, COALESCE({C['refs']},0) AS refs "
                      f"FROM users ORDER BY bal DESC LIMIT 50").fetchall()
    return ok(top=[{"id": r["id"], "name": r["name"] or (("@" + r["uname"]) if r["uname"] else "Foydalanuvchi"),
                    "balance": round(float(r["bal"]), 2), "refs": r["refs"]} for r in rows])


async def api_friends(request):
    uid, body, u = await auth(request)
    if not uid:
        return err("auth", 401)
    rows = db.execute(f"SELECT {C['name']} AS name, {C['uname']} AS uname FROM users "
                      f"WHERE {C['refby']}=? ORDER BY rowid DESC LIMIT 100", (uid,)).fetchall()
    return ok(friends=[(r["name"] or ("@" + (r["uname"] or "?"))) for r in rows])


async def api_task(request):
    uid, body, u = await auth(request)
    if not uid:
        return err("auth", 401)
    t = db.execute("SELECT * FROM uc_tasks WHERE id=? AND active=1", (body.get("id"),)).fetchone()
    if not t:
        return err("Vazifa topilmadi")
    if db.execute("SELECT 1 FROM uc_task_done WHERE user_id=? AND task_id=?", (uid, t["id"])).fetchone():
        return err("Bu vazifa allaqachon bajarilgan")
    if t["chat"]:
        r = await tg("getChatMember", chat_id=t["chat"], user_id=uid)
        st = (r.get("result") or {}).get("status")
        if st not in ("member", "administrator", "creator", "restricted"):
            return err("Avval kanalga obuna bo'ling")
    db.execute("INSERT INTO uc_task_done VALUES(?,?,?)", (uid, t["id"], time.time()))
    add_balance(uid, float(t["reward"] or 0))
    return ok(user=user_json(get_user(uid)), reward=t["reward"])


async def api_admin(request):
    uid, body, u = await auth(request)
    if not uid or uid not in ADMINS:
        return err("ruxsat yo'q", 403)
    a = body.get("action")
    if a == "stats":
        n = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        tot = db.execute(f"SELECT COALESCE(SUM({C['bal']}),0) FROM users").fetchone()[0]
        settings = {k: db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()["v"] for k in DEFAULTS}
        tasks = [dict(t) for t in db.execute("SELECT * FROM uc_tasks ORDER BY id DESC")]
        return ok(users=n, total=round(float(tot), 2), settings=settings, tasks=tasks)
    if a in ("give", "take"):
        try:
            target, amount = int(body["target"]), float(body["amount"])
        except Exception:
            return err("ID va miqdorni to'g'ri kiriting")
        if not get_user(target):
            return err("Bunday ID bazada yo'q")
        add_balance(target, amount if a == "give" else -amount)
        nu = get_user(target)
        return ok(msg=f"{target}: yangi balans {round(float(nu[C['bal']] or 0), 2)}")
    if a == "find":
        try:
            t = get_user(int(body["target"]))
        except Exception:
            t = None
        return ok(found=user_json(t)) if t else err("Topilmadi")
    if a == "set":
        k, v = body.get("key"), str(body.get("value", "")).strip()
        if k not in DEFAULTS:
            return err("Noma'lum sozlama")
        try:
            float(v)
        except Exception:
            return err("Raqam kiriting")
        db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, v))
        return ok(msg="Saqlandi")
    if a == "add_task":
        title = (body.get("title") or "").strip()
        if not title:
            return err("Nomini yozing")
        try:
            reward = float(body.get("reward") or 0)
        except Exception:
            return err("Mukofot raqam bo'lsin")
        db.execute("INSERT INTO uc_tasks(title,url,chat,reward) VALUES(?,?,?,?)",
                   (title, (body.get("url") or "").strip(), (body.get("chat") or "").strip(), reward))
        return ok(msg="Vazifa qo'shildi")
    if a == "del_task":
        db.execute("UPDATE uc_tasks SET active=0 WHERE id=?", (body.get("id"),))
        return ok(msg="O'chirildi")
    if a == "broadcast":
        text = (body.get("text") or "").strip()
        if not text:
            return err("Matn bo'sh")
        ids = [r[0] for r in db.execute(f"SELECT {C['id']} FROM users")]
        asyncio.create_task(broadcast(ids, text, uid))
        return ok(msg=f"{len(ids)} ta foydalanuvchiga yuborilmoqda...")
    return err("Noma'lum amal")


async def broadcast(ids, text, admin):
    sent = 0
    for i in ids:
        r = await tg("sendMessage", chat_id=i, text=text, reply_markup=start_keyboard(False))
        sent += 1 if r.get("ok") else 0
        await asyncio.sleep(0.05)
    await tg("sendMessage", chat_id=admin, text=f"✅ Xabar yuborildi: {sent}/{len(ids)}")


async def index(request):
    path = os.path.join(BASE_DIR, "index.html")
    if not os.path.exists(path):
        return web.Response(text="index.html topilmadi", status=500)
    return web.FileResponse(path, headers={"Cache-Control": "no-cache"})


async def static_file(request):
    name = os.path.basename(request.match_info["name"])
    path = os.path.join(BASE_DIR, "static", name)
    if os.path.isfile(path):
        return web.FileResponse(path)
    return web.Response(status=404)


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception:
        log.exception("API xatosi: %s", request.path)
        return err("Server xatosi", 500)


async def main():
    global session, BOT_USERNAME
    setup_db()
    session = ClientSession(timeout=ClientTimeout(total=20))
    me = await tg("getMe")
    if not me.get("ok"):
        raise SystemExit("Token noto'g'ri: " + str(me.get("description")))
    BOT_USERNAME = me["result"]["username"]
    log.info("Bot: @%s", BOT_USERNAME)

    app = web.Application(middlewares=[errors])
    app.router.add_get("/", index)
    app.router.add_get("/static/{name}", static_file)
    for path, h in [("/api/me", api_me), ("/api/tap", api_tap), ("/api/top", api_top),
                    ("/api/friends", api_friends), ("/api/task", api_task), ("/api/admin", api_admin)]:
        app.router.add_post(path, h)
    runner = web.AppRunner(app)
    await runner.setup()
    for port in PORTS:
        try:
            await web.TCPSite(runner, "0.0.0.0", port).start()
            log.info("Running on http://0.0.0.0:%s", port)
        except OSError as e:
            log.warning("Port %s band: %s", port, e)
    open(os.path.join(BASE_DIR, "bot.pid"), "w").write(str(os.getpid()))
    await polling()


if __name__ == "__main__":
    asyncio.run(main())
