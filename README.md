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

## Admin panel
`.env` dagi `ADMIN_IDS` ga o'z Telegram ID ingizni yozing. Keyin botda `/admin` yoki ilovada Profil → **Admin panel**:
- 📊 Statistika
- 📋 Vazifalar — qo'shish/o'chirish/tartib: kanalga obuna (har biri o'z kanali bilan), havola ochish, N marta bosish, N kun ketma-ket, ulashish
- 🏆 Sovg'alar (1–10-o'rin)
- 🎮 O'yin — energiya, har bosish, kunlik bonus, do'st bonusi
- 👋 Kutib olish — /start matni va tugmasi. Rasm: botga rasmni `/setphoto` izohi bilan yuboring
- 👥 Foydalanuvchilar — qidirish, UC qo'shish/ayirish, bloklash
- 🎁 G'oliblar — kimga sovg'a berish kerak (username bilan)
- 📨 Hammaga xabar yuborish

Kanal vazifasi uchun botni o'sha kanalga **admin** qiling.

## Bot buyruqlari
- `/start` — ilovani ochish tugmasi (`/start ref_ID` — taklif)
- `/top` — bu hafta Top-10
- `/admin` — (admin) admin panel
- `/winners` — (admin) o'tgan hafta g'oliblari, ID bilan

Hafta tugaganda g'oliblarga va adminga avtomatik xabar boradi. Sovg'alarni (Premium va h.k.) admin qo'lda beradi.
