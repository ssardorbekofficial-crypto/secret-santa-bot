import asyncio
import hashlib
import logging
import os
import random
import secrets
import sqlite3
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, Update, FSInputFile
from aiohttp import web
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = os.getenv("DB_PATH", "secret_santa.sqlite3")
if not TOKEN:
    raise RuntimeError("BOT_TOKEN topilmadi. Hosting sozlamalarida BOT_TOKEN kiriting.")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("secret-santa")
bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS games (
          id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL,
          title TEXT NOT NULL, budget TEXT NOT NULL, deadline TEXT NOT NULL,
          owner_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'open',
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS participants (
          id INTEGER PRIMARY KEY AUTOINCREMENT, game_id INTEGER NOT NULL,
          user_id INTEGER NOT NULL, full_name TEXT NOT NULL, username TEXT,
          joined_at TEXT NOT NULL, UNIQUE(game_id,user_id)
        );
        CREATE TABLE IF NOT EXISTS assignments (
          game_id INTEGER NOT NULL, giver_id INTEGER NOT NULL,
          receiver_id INTEGER NOT NULL, PRIMARY KEY(game_id,giver_id)
        );
        """)
        c.commit()


class NewGame(StatesGroup):
    title = State()
    budget = State()
    deadline = State()


def menu():
    k = InlineKeyboardBuilder()
    k.button(text="🎅 Yangi o‘yin yaratish", callback_data="new")
    k.button(text="🎁 Mening sovg‘am", callback_data="gift")
    k.button(text="📘 Foydalanish yo‘riqnomasi", callback_data="rules")
    k.adjust(1)
    return k.as_markup()


def owner_menu(code):
    k = InlineKeyboardBuilder()
    k.button(text="👥 Ishtirokchilar", callback_data=f"people:{code}")
    k.button(text="🎲 Qur’a tashlash", callback_data=f"draw:{code}")
    k.button(text="⛔ O‘yinni bekor qilish", callback_data=f"cancel:{code}")
    k.adjust(1)
    return k.as_markup()


def game_by_code(code):
    with db() as c:
        return c.execute("SELECT * FROM games WHERE code=?", (code,)).fetchone()


def get_people(game_id):
    with db() as c:
        return c.execute("SELECT * FROM participants WHERE game_id=? ORDER BY joined_at",
                         (game_id,)).fetchall()


@dp.message(CommandStart())
async def start(m: Message):
    log.info("START handler entered: user_id=%s text=%r", m.from_user.id, m.text)
    parts = (m.text or "").split(maxsplit=1)
    if len(parts) == 2 and parts[1].startswith("join_"):
        code = parts[1][5:]
        game = game_by_code(code)
        if not game or game["status"] != "open":
            await m.answer("Bu o‘yin topilmadi yoki ro‘yxatdan o‘tish yopilgan.")
            return
        with db() as c:
            try:
                c.execute("""INSERT INTO participants
                    (game_id,user_id,full_name,username,joined_at) VALUES(?,?,?,?,?)""",
                    (game["id"], m.from_user.id, m.from_user.full_name,
                     m.from_user.username, datetime.now(timezone.utc).isoformat()))
                c.commit()
                msg = "🎉 Siz o‘yinga muvaffaqiyatli qo‘shildingiz!"
            except sqlite3.IntegrityError:
                msg = "Siz bu o‘yinga avval qo‘shilgansiz 😊"
        await m.answer(f"{msg}\n\n🎄 <b>{game['title']}</b>\n💰 Budjet: {game['budget']}\n"
                       f"📅 Muddat: {game['deadline']}\n\nNatija qur’adan keyin shaxsiy xabarda keladi.")
        return
    welcome_text = ("🎅 <b>Secret Santa</b>ga xush kelibsiz!\n\n"
                    "Do‘stlaringiz bilan maxfiy sovg‘a almashing. 🎁")
    animation_path = os.getenv("WELCOME_GIF_PATH", "welcome.gif")
    if os.path.isfile(animation_path):
        await m.answer_animation(
            FSInputFile(animation_path),
            caption=welcome_text,
            reply_markup=menu()
        )
    else:
        await m.answer(welcome_text, reply_markup=menu())


@dp.callback_query(F.data == "new")
async def new_game(q: CallbackQuery):
    await q.answer()
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS game_drafts (
            user_id INTEGER PRIMARY KEY, step TEXT NOT NULL,
            title TEXT, budget TEXT, updated_at TEXT NOT NULL
        )""")
        c.execute("""INSERT INTO game_drafts(user_id,step,title,budget,updated_at)
                     VALUES(?, 'title', NULL, NULL, ?)
                     ON CONFLICT(user_id) DO UPDATE SET
                     step='title', title=NULL, budget=NULL, updated_at=excluded.updated_at""",
                  (q.from_user.id, datetime.now(timezone.utc).isoformat()))
        c.commit()
    await q.message.answer("🎄 O‘yin nomini yuboring:")


@dp.message(F.text & ~F.text.startswith("/"))
async def game_creation_steps(m: Message):
    # SQLite draft keeps the creation flow across server restarts.
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS game_drafts (
            user_id INTEGER PRIMARY KEY, step TEXT NOT NULL,
            title TEXT, budget TEXT, updated_at TEXT NOT NULL
        )""")
        draft = c.execute("SELECT * FROM game_drafts WHERE user_id=?", (m.from_user.id,)).fetchone()
    if not draft:
        return
    v = (m.text or "").strip()
    if draft["step"] == "title":
        if not 3 <= len(v) <= 70:
            await m.answer("Nom 3–70 belgi bo‘lsin. Qayta kiriting:")
            return
        with db() as c:
            c.execute("UPDATE game_drafts SET title=?, step='budget', updated_at=? WHERE user_id=?",
                      (v, datetime.now(timezone.utc).isoformat(), m.from_user.id))
            c.commit()
        await m.answer("💰 Budjetni kiriting. Masalan: 100 000–150 000 so‘m")
        return
    if draft["step"] == "budget":
        if not 2 <= len(v) <= 50:
            await m.answer("Budjet 2–50 belgi bo‘lsin. Qayta kiriting:")
            return
        with db() as c:
            c.execute("UPDATE game_drafts SET budget=?, step='deadline', updated_at=? WHERE user_id=?",
                      (v, datetime.now(timezone.utc).isoformat(), m.from_user.id))
            c.commit()
        await m.answer("📅 Sovg‘a topshirish muddatini kiriting. Masalan: 25-dekabr, 18:00")
        return
    if draft["step"] == "deadline":
        if not 2 <= len(v) <= 60:
            await m.answer("Muddat 2–60 belgi bo‘lsin. Qayta kiriting:")
            return
        code = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:8]
        with db() as c:
            cursor = c.execute("""INSERT INTO games(code,title,budget,deadline,owner_id,created_at)
                         VALUES(?,?,?,?,?,?)""",
                      (code, draft["title"], draft["budget"], v, m.from_user.id,
                       datetime.now(timezone.utc).isoformat()))
            game_id = cursor.lastrowid
            c.execute("""INSERT INTO participants
                         (game_id,user_id,full_name,username,joined_at)
                         VALUES(?,?,?,?,?)""",
                      (game_id, m.from_user.id, m.from_user.full_name,
                       m.from_user.username, datetime.now(timezone.utc).isoformat()))
            c.execute("DELETE FROM game_drafts WHERE user_id=?", (m.from_user.id,))
            c.commit()
        me = await bot.get_me()
        link = f"https://t.me/{me.username}?start=join_{code}"
        await m.answer(f"🎉 <b>O‘yin yaratildi!</b>\\n\\n🎄 {draft['title']}\\n"
                       f"💰 {draft['budget']}\\n📅 {v}\\n\\n🔗 Taklif havolasi:\\n<code>{link}</code>\\n\\n"
                       "Siz ham avtomatik ishtirokchi sifatida qo‘shildingiz. Boshqalar botga /start bosishi kerak.",
                       reply_markup=owner_menu(code))


@dp.callback_query(F.data.startswith("people:"))
async def people(q: CallbackQuery):
    await q.answer()
    code = q.data.split(":", 1)[1]
    game = game_by_code(code)
    if not game or game["owner_id"] != q.from_user.id:
        return
    ps = get_people(game["id"])
    names = "\n".join(f"{i}. {p['full_name']}" for i, p in enumerate(ps, 1))
    await q.message.answer(f"👥 <b>Ishtirokchilar: {len(ps)}</b>\n{names or 'Hozircha hech kim yo‘q.'}")


@dp.callback_query(F.data.startswith("draw:"))
async def draw(q: CallbackQuery):
    await q.answer()
    code = q.data.split(":", 1)[1]
    game = game_by_code(code)
    if not game or game["owner_id"] != q.from_user.id:
        return
    if game["status"] != "open":
        return
    ps = get_people(game["id"])
    if len(ps) < 3:
        return
    givers = [p["user_id"] for p in ps]
    receivers = givers[:]
    for _ in range(10000):
        random.shuffle(receivers)
        if all(a != b for a, b in zip(givers, receivers)):
            break
    else:
        return
    lookup = {p["user_id"]: p for p in ps}
    with db() as c:
        c.executemany("INSERT INTO assignments(game_id,giver_id,receiver_id) VALUES(?,?,?)",
                      [(game["id"], a, b) for a, b in zip(givers, receivers)])
        c.execute("UPDATE games SET status='drawn' WHERE id=?", (game["id"],))
        c.commit()
    sent = failed = 0
    for giver, receiver in zip(givers, receivers):
        target = lookup[receiver]
        try:
            await bot.send_message(giver, f"🎅 <b>Secret Santa natijasi!</b>\n\n"
                f"Siz sovg‘ani 🎁 <a href=\"tg://user?id={target['user_id']}\">{target['full_name']}</a> uchun tayyorlaysiz.\n\n"
                f"💰 Budjet: {game['budget']}\n📅 Muddat: {game['deadline']}\n\n🤫 Sir saqlang!")
            sent += 1
        except Exception:
            failed += 1
            log.exception("DM yuborilmadi: %s", giver)
    await q.message.answer(f"🎉 Qur’a yakunlandi!\n📨 Xabar yuborildi: {sent}/{len(ps)}"
        + (f"\n⚠️ Yuborilmagan: {failed}. Ishtirokchilar avval botga /start bosganini tekshiring." if failed else "")
        + "\n\nJuftliklar ro‘yxati tashkilotchiga ko‘rsatilmaydi.")


@dp.callback_query(F.data.startswith("cancel:"))
async def cancel(q: CallbackQuery):
    await q.answer()
    code = q.data.split(":", 1)[1]
    game = game_by_code(code)
    if not game or game["owner_id"] != q.from_user.id:
        return
    with db() as c:
        c.execute("UPDATE games SET status='cancelled' WHERE id=?", (game["id"],))
        c.commit()
    await q.message.answer("⛔ O‘yin bekor qilindi.")


@dp.callback_query(F.data == "gift")
async def my_gift(q: CallbackQuery):
    await q.answer()
    with db() as c:
        row = c.execute("""SELECT g.title,g.budget,g.deadline,p.full_name
            FROM assignments a JOIN games g ON g.id=a.game_id
            JOIN participants p ON p.game_id=a.game_id AND p.user_id=a.receiver_id
            WHERE a.giver_id=? ORDER BY g.id DESC LIMIT 1""", (q.from_user.id,)).fetchone()
    if row:
        with db() as c:
            assignment = c.execute("""SELECT a.receiver_id FROM assignments a
                WHERE a.giver_id=? ORDER BY a.game_id DESC LIMIT 1""",
                (q.from_user.id,)).fetchone()
        receiver_id = assignment["receiver_id"] if assignment else None
        recipient = (f'<a href="tg://user?id={receiver_id}">{row["full_name"]}</a>'
                     if receiver_id else f'<b>{row["full_name"]}</b>')
        await q.message.answer(f"🎁 <b>Sizning natijangiz</b>\n\nO‘yin: {row['title']}\n"
            f"Sovg‘a oladigan inson: {recipient}\nBudjet: {row['budget']}\nMuddat: {row['deadline']}")
    else:
        await q.message.answer("Hozircha siz uchun qur’a natijasi yo‘q.")


@dp.callback_query(F.data == "rules")
async def rules(q: CallbackQuery):
    await q.answer()
    await q.message.answer(
        "📘 <b>SECRET SANTA — BATAFSIL FOYDALANISH YO‘RIQNOMASI</b>\n\n"
        "🎅 <b>Secret Santa nima?</b>\n"
        "Secret Santa — do‘stlar yoki hamkasblar o‘rtasida yashirin sovg‘a almashish o‘yini. Har bir ishtirokchiga qur’a orqali bitta odam biriktiriladi. Siz aynan o‘sha inson uchun sovg‘a tayyorlaysiz, lekin kimga sovg‘a berishingizni sir saqlaysiz.\n\n"
        "🧑‍💼 <b>1. Tashkilotchi o‘yinni qanday yaratadi?</b>\n"
        "• Asosiy menyudagi «🎅 Yangi o‘yin yaratish» tugmasini bosing.\n"
        "• Avval o‘yin nomini kiriting. Masalan: «Kursdoshlar bilan Secret Santa».\n"
        "• Keyin sovg‘a uchun budjetni yozing. Masalan: «100 000–150 000 so‘m». Bu ishtirokchilarga sovg‘a qiymati bo‘yicha umumiy mezon beradi.\n"
        "• So‘ng sovg‘alarni topshirish muddatini kiriting. Masalan: «25-dekabr, soat 18:00».\n"
        "• Ma’lumotlar yuborilgach, o‘yin yaratiladi va taklif havolasi beriladi. Tashkilotchi ham avtomatik ravishda ishtirokchilar ro‘yxatiga qo‘shiladi.\n\n"
        "🔗 <b>2. Ishtirokchilarni o‘yinga taklif qilish</b>\n"
        "• O‘yin yaratilgandan keyin bot bergan taklif havolasini nusxalang.\n"
        "• Havolani qatnashmoqchi bo‘lgan do‘stlaringiz yoki guruhingizga yuboring.\n"
        "• Har bir kishi havolani ochib, botdagi «Start» tugmasini bosishi kerak. Shunda u ro‘yxatga qo‘shiladi.\n"
        "• Havolani ochib, «Start» bosmagan odam ishtirokchi hisoblanmaydi. Bot qur’a natijasini shaxsiy xabarda yuborishi uchun foydalanuvchi botni avval ishga tushirgan bo‘lishi shart.\n\n"
        "👥 <b>3. Ishtirokchilar ro‘yxatini tekshirish</b>\n"
        "• O‘yin yaratilgach, «👥 Ishtirokchilar» tugmasini bosing.\n"
        "• Bot hozirgacha qo‘shilgan odamlar ro‘yxati va umumiy sonini ko‘rsatadi.\n"
        "• Qur’a tashlashdan oldin barcha qatnashchilar havola orqali qo‘shilganini tekshiring.\n"
        "• Qur’a tashlash uchun kamida 3 nafar ishtirokchi bo‘lishi kerak. Tashkilotchi ham shu hisobga kiradi.\n\n"
        "🎲 <b>4. Qur’a qanday tashlanadi?</b>\n"
        "• Ishtirokchilar yetarli bo‘lgach, tashkilotchi «🎲 Qur’a tashlash» tugmasini bosadi.\n"
        "• Bot har bir kishiga boshqa bir ishtirokchini tasodifiy tarzda biriktiradi.\n"
        "• Hech kim o‘ziga o‘zi biriktirilmaydi.\n"
        "• Qur’a bir marta tashlanadi. Qur’a yakunlangach, o‘yin yopiladi va qayta qur’a tashlash mumkin bo‘lmaydi.\n"
        "• Tashkilotchiga juftliklarning to‘liq ro‘yxati ko‘rsatilmaydi — sovg‘a sir saqlanishi uchun natijalar shaxsiy yuboriladi.\n\n"
        "🎁 <b>5. O‘zingizga kim tushganini bilish</b>\n"
        "• Qur’a tugagach, bot sizga shaxsiy xabar yuboradi.\n"
        "• Xabarda sovg‘a tayyorlashingiz kerak bo‘lgan insonning ismi, budjet va topshirish muddati ko‘rsatiladi.\n"
        "• Ism ustiga bossangiz, uning Telegram profilini ochishingiz mumkin. Bu imkoniyat Telegram maxfiylik sozlamalariga bog‘liq.\n"
        "• Natijani keyinroq ko‘rish uchun bot menyusidagi «🎁 Mening sovg‘am» tugmasidan foydalaning.\n\n"
        "🤫 <b>6. Sovg‘a almashish odobi</b>\n"
        "• Sizga biriktirilgan inson kimligini boshqalarga aytmang.\n"
        "• Belgilangan budjetga mos, e’tibor bilan tanlangan sovg‘a tayyorlang.\n"
        "• Sovg‘ani kelishilgan muddatda topshiring.\n"
        "• O‘yin qiziqarli va adolatli o‘tishi uchun qur’a natijasini o‘zgartirishga yoki sirni oshkor qilishga urinmang.\n\n"
        "⛔ <b>7. O‘yinni bekor qilish</b>\n"
        "Agar o‘yinni davom ettirish imkoni bo‘lmasa, tashkilotchi «⛔ O‘yinni bekor qilish» tugmasini bosishi mumkin. Bekor qilingan o‘yinga yangi ishtirokchilar qo‘shila olmaydi.\n\n"
        "⚠️ <b>MUHIM ESLATMALAR</b>\n"
        "• Har bir ishtirokchi botga shaxsiy chatda kamida bir marta /start bosishi kerak.\n"
        "• Qur’a tashlashdan oldin ishtirokchilar soni va ro‘yxatini tekshiring.\n"
        "• Qur’a tugagach, natijalar shaxsiy xabarlarga yuboriladi. Xabar kelmasa, botni ochib /start yuboring.\n"
        "• Botdan foydalanishda muammo bo‘lsa, tashkilotchiga murojaat qiling.\n\n"
        "🎄 <b>Yaxshi kayfiyat, samimiy sovg‘alar va unutilmas bayram tilaymiz!</b>"
    )


@dp.message(Command("admin"))
async def admin_stats(m: Message):
    # Set ADMIN_ID in Render environment variables to your Telegram numeric user ID.
    admin_id = os.getenv("ADMIN_ID", "").strip()
    if not admin_id or not admin_id.isdigit() or str(m.from_user.id) != admin_id:
        await m.answer("⛔ Bu buyruq faqat bot administratori uchun.")
        return

    today = datetime.now(timezone.utc).date().isoformat()
    with db() as c:
        games_total = c.execute("SELECT COUNT(*) FROM games").fetchone()[0]
        games_open = c.execute("SELECT COUNT(*) FROM games WHERE status='open'").fetchone()[0]
        games_drawn = c.execute("SELECT COUNT(*) FROM games WHERE status='drawn'").fetchone()[0]
        games_today = c.execute(
            "SELECT COUNT(*) FROM games WHERE substr(created_at,1,10)=?", (today,)
        ).fetchone()[0]
        users_total = c.execute("SELECT COUNT(DISTINCT user_id) FROM participants").fetchone()[0]
        participants_total = c.execute("SELECT COUNT(*) FROM participants").fetchone()[0]
        assignments_total = c.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]

    await m.answer(
        "📊 <b>SECRET SANTA — ADMIN STATISTIKA</b>\\n\\n"
        f"👤 Foydalanuvchilar: <b>{users_total}</b>\\n"
        f"👥 Jami qatnashishlar: <b>{participants_total}</b>\\n"
        f"🎄 Jami o‘yinlar: <b>{games_total}</b>\\n"
        f"🟢 Faol o‘yinlar: <b>{games_open}</b>\\n"
        f"🎲 Qur’a tashlangan: <b>{games_drawn}</b>\\n"
        f"📅 Bugun yaratilgan o‘yinlar: <b>{games_today}</b>\\n"
        f"🎁 Biriktirilgan sovg‘alar: <b>{assignments_total}</b>"
    )


@dp.message(Command("help"))
async def help_cmd(m: Message):
    await m.answer("/start — asosiy menyu\n/help — yordam")


async def telegram_webhook(request: web.Request):
    # Derive a stable webhook secret from the bot token to avoid Render env mismatches.
    expected = hashlib.sha256(TOKEN.encode("utf-8")).hexdigest()
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    log.info("Webhook HTTP request received; secret_header_present=%s", bool(supplied))
    if supplied != expected:
        log.error("Webhook rejected: Telegram secret header mismatch")
        raise web.HTTPForbidden(text="Invalid webhook secret")
    try:
        payload = await request.json()
        log.info("Webhook update received; update_id=%s keys=%s",
                 payload.get("update_id"), list(payload.keys()))

        # Handle the plain /start command directly at the webhook edge.
        # This keeps the essential welcome response independent from FSM/middleware.
        message = payload.get("message") or payload.get("edited_message")
        message_text = (message or {}).get("text", "")
        if message and message_text.split(maxsplit=1)[0].split("@", 1)[0] == "/start" and len(message_text.split(maxsplit=1)) == 1:
            chat_id = message["chat"]["id"]
            log.info("Webhook received plain /start; replying directly chat_id=%s", chat_id)
            await bot.send_message(
                chat_id,
                "🎅 <b>Secret Santa</b>ga xush kelibsiz!\n\nDo‘stlaringiz bilan maxfiy sovg‘a almashing. 🎁",
                reply_markup=menu(),
            )
            return web.Response(text="OK")

        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        log.exception(
            "Webhook update qayta ishlanmadi: update_id=%s message_text=%r callback_data=%r",
            getattr(locals().get("update"), "update_id", None),
            getattr(getattr(locals().get("update"), "message", None), "text", None),
            getattr(getattr(locals().get("update"), "callback_query", None), "data", None),
        )
    return web.Response(text="OK")


async def health(request: web.Request):
    return web.json_response({"status": "ok", "service": "secret-santa-bot"})


async def on_startup(app: web.Application):
    init_db()
    base_url = os.getenv("RENDER_EXTERNAL_URL") or os.getenv("WEBHOOK_BASE_URL")
    if not base_url:
        raise RuntimeError("RENDER_EXTERNAL_URL yoki WEBHOOK_BASE_URL sozlanmagan.")
    secret = hashlib.sha256(TOKEN.encode("utf-8")).hexdigest()
    webhook_url = f"{base_url.rstrip('/')}/webhook"
    await bot.set_webhook(
        url=webhook_url,
        secret_token=secret,
        allowed_updates=["message", "callback_query"]
    )
    info = await bot.get_webhook_info()
    log.info(
        "Telegram webhook configured: expected_url=%s actual_url=%s pending=%s last_error=%s",
        webhook_url, info.url, info.pending_update_count, info.last_error_message
    )


async def on_cleanup(app: web.Application):
    # Do not delete the Telegram webhook during Render restarts/deploys.
    # An old instance can shut down after the new instance has configured
    # the same webhook, accidentally removing the new instance's webhook.
    await bot.session.close()


def create_app():
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    app.router.add_post("/webhook", telegram_webhook)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    port = int(os.getenv("PORT", "10000"))
    web.run_app(create_app(), host="0.0.0.0", port=port)
