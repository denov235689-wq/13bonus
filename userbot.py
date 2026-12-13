"""
USERBOT — shaxsiy Telegram hisobingiz guruhlarda AI bilan javob beradi.

Guruhda kimdir sizni @username bilan belgilasa yoki xabaringizga javob (reply) yozsa,
Claude siz nomingizdan qisqa javob yozadi.

.env ga qo'shing (bot.py bilan bitta .env):
    TG_API_ID=1234567              # my.telegram.org → API development tools
    TG_API_HASH=abcdef...          # o'sha joydan
    ANTHROPIC_API_KEY=sk-ant-...   # console.anthropic.com → API keys
    # ixtiyoriy:
    AI_STYLE=Qisqa, do'stona, oddiy so'zlashuv tilida yoz.
    AI_MODEL=claude-opus-5-5

Birinchi marta terminalda ishga tushiring (telefon raqam va Telegram kodi so'raladi):
    python userbot.py
Keyin "userbot.session" fayli paydo bo'ladi — uni HECH KIMGA bermang (hisobingiz kaliti).

Boshqarish (istalgan chatda o'zingiz yozasiz, xabar darhol o'chadi):
    .ai off   — to'xtatish      .ai on — yoqish      .ai — holat
"""
import asyncio
import logging
import os
import time
from collections import deque
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from telethon import TelegramClient, events

BASE = Path(__file__).parent
load_dotenv(BASE / ".env")
API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
MODEL = os.getenv("AI_MODEL", "claude-opus-5-5")
STYLE = os.getenv("AI_STYLE", "Qisqa (1-3 gap), do'stona, oddiy so'zlashuv tilida yoz.")
CHAT_COOLDOWN = 30      # bitta guruhda javoblar orasida kamida (soniya)
USER_COOLDOWN = 60      # bitta odamga javoblar orasida kamida (soniya)
PER_HOUR = 30           # soatiga ko'pi bilan javob — hisob bloklanmasligi uchun
CONTEXT = 8             # AI ko'radigan oxirgi xabarlar soni

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("userbot")

tg = TelegramClient(str(BASE / "userbot"), API_ID, API_HASH)
ai = anthropic.AsyncAnthropic()
state = {"on": True}
last_chat: dict[int, float] = {}
last_user: dict[int, float] = {}
sent = deque()          # oxirgi bir soatdagi javob vaqtlari


def system_prompt(me):
    name = " ".join(x for x in (me.first_name, me.last_name) if x)
    return (f"Sen Telegram guruhida {name} (@{me.username or '-'}) nomidan yozasan — u sening egang. "
            f"Seni belgilashdi yoki xabaringga javob berishdi. Oxirgi xabarga {name} sifatida javob yoz.\n"
            f"- Xabar qaysi tilda bo'lsa, o'sha tilda yoz (o'zbek, rus, ingliz...).\n- {STYLE}\n"
            "- O'zingni AI yoki bot deb tanishtirma, lekin to'g'ridan-to'g'ri so'rashsa, yolg'on gapirma.\n"
            "- Va'da berma, pul, uchrashuv, shaxsiy ma'lumot, parol kabi narsalarga rozilik bildirma — "
            "'keyinroq o'zim yozaman' de.\n"
            "- Faqat javob matnini yoz: izoh, qo'shtirnoq, imzo kerak emas.")


def allowed(chat_id, user_id):
    now = time.time()
    while sent and now - sent[0] > 3600:
        sent.popleft()
    return (state["on"] and len(sent) < PER_HOUR
            and now - last_chat.get(chat_id, 0) > CHAT_COOLDOWN
            and now - last_user.get(user_id, 0) > USER_COOLDOWN)


async def history(event, me):
    """Oxirgi xabarlar — AI suhbatni tushunishi uchun"""
    lines = []
    async for m in tg.iter_messages(event.chat_id, limit=CONTEXT, max_id=event.id + 1):
        if not m.raw_text:
            continue
        s = await m.get_sender()
        who = "MEN" if m.sender_id == me.id else (getattr(s, "first_name", None) or getattr(s, "title", None) or "?")
        lines.append(f"{who}: {m.raw_text[:500]}")
    return "\n".join(reversed(lines))


@tg.on(events.NewMessage(outgoing=True, pattern=r"^\.ai(?:\s+(on|off))?$"))
async def toggle(event):
    if event.pattern_match.group(1):
        state["on"] = event.pattern_match.group(1) == "on"
    await event.edit(f"🤖 AI javob: {'YOQIQ ✅' if state['on'] else 'O‘CHIQ ⛔'} · soatlik: {len(sent)}/{PER_HOUR}")
    await asyncio.sleep(3)
    await event.delete()


@tg.on(events.NewMessage(incoming=True))
async def on_mention(event):
    if not (event.is_group and event.mentioned and event.raw_text):
        return
    sender = await event.get_sender()
    if getattr(sender, "bot", False) or not allowed(event.chat_id, event.sender_id):
        return
    me = await tg.get_me()
    last_chat[event.chat_id] = last_user[event.sender_id] = time.time()
    try:
        async with tg.action(event.chat_id, "typing"):
            r = await ai.beta.messages.create(
                model=MODEL,
                max_tokens=1024,
                output_config={"effort": "low"},       # qisqa chat javobi — tez va arzon
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",                   # model rad etsa, boshqa model davom ettiradi
                system=system_prompt(me),
                messages=[{"role": "user", "content": "Guruhdagi oxirgi xabarlar:\n" + await history(event, me)}],
            )
        if r.stop_reason == "refusal":
            return
        text = "".join(b.text for b in r.content if b.type == "text").strip()
        if text:
            await event.reply(text[:4000])
            sent.append(time.time())
            log.info("Javob berildi: chat=%s", event.chat_id)
    except anthropic.AuthenticationError:
        log.error("ANTHROPIC_API_KEY noto'g'ri")
    except anthropic.RateLimitError:
        log.warning("Claude limiti — keyinroq")
    except anthropic.APIStatusError as e:
        log.warning("Claude xatosi %s: %s", e.status_code, e.message)
    except anthropic.APIConnectionError:
        log.warning("Claude bilan aloqa yo'q")
    except Exception:
        log.exception("Javob berib bo'lmadi")


async def main():
    await tg.start()        # birinchi marta: telefon raqam va kod so'raladi
    me = await tg.get_me()
    log.info("Userbot ishga tushdi: @%s · model %s", me.username, MODEL)
    await tg.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
