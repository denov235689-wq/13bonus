# ULTRACOIN

Telegram bot + mini ilova: UC yig'ish (tap), vazifalar, kunlik bonus va **haftalik Top-10** (har dushanba 00:00, Toshkent vaqti).

## Fayllar
- `bot.py` — bot + API server (aiogram 3, aiohttp, SQLite)
- `index.html` — mini ilova
- `assets/` — rasmlar va `.tgs` stikerlar uchun (`/assets/...` manzilida ochiladi)
- `.env.example` — sozlamalar namunasi

## Ishga tushirish
```bash
pip install -r requirements.txt
cp .env.example .env      # qiymatlarni to'ldiring
python bot.py
```
Server 8080-portda ishlaydi. Telegram uchun HTTPS kerak: domen + nginx (yoki test uchun `ngrok http 8080`) va olingan manzilni `WEBAPP_URL` ga yozing.
BotFather'da ham: `/mybots → Bot Settings → Menu Button` ga shu URL ni qo'ying.

## Sozlash
- Sovg'alar, vazifalar, kunlik bonus, energiya — `bot.py` dagi `GAME` va `TASKS`.
- Kanal obunasi tekshirilishi uchun botni kanalga **admin** qiling.

## Bot buyruqlari
- `/start` — ilovani ochish tugmasi (`/start ref_ID` — taklif)
- `/top` — bu hafta Top-10
- `/winners` — (admin) o'tgan hafta g'oliblari, ID bilan
- `/stats` — (admin) statistika

Hafta tugaganda g'oliblarga va adminga avtomatik xabar boradi. Sovg'alarni (Premium va h.k.) admin qo'lda beradi.
