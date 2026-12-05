# Secret Santa Telegram Bot

O‘zbek tilidagi Telegram boti (Python + aiogram 3 + SQLite).

## Ishga tushirish
1. Python 3.11+ o‘rnating.
2. `pip install -r requirements.txt`
3. `.env.example` nusxasini `.env` deb nomlang.
4. `.env` ichida `BOT_TOKEN` qiymatini kiriting.
5. `python main.py` buyrug‘ini bajaring.

## Render
Fayllarni GitHub repository ildiziga yuklang. Render'da New → Blueprint orqali repository'ni ulang va `BOT_TOKEN` environment variable kiriting.

**Eslatma:** bepul hosting shartlari o‘zgarishi mumkin. `/tmp` ichidagi SQLite ma’lumotlari restart/redeploy paytida yo‘qolishi mumkin. Muhim tadbirlar uchun doimiy disk yoki PostgreSQL tavsiya qilinadi.

## Xavfsizlik
Bot tokenini GitHub'ga yuklamang. Tokenni faqat hosting Environment Variables qismida saqlang. Har bir ishtirokchi natijani olishdan oldin botga `/start` bosishi kerak.
