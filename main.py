import asyncio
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
async def start(m: Message, state: FSMContext):
    await state.clear()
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
async def new_game(q: CallbackQuery, state: FSMContext):
    await state.set_state(NewGame.title)
    await q.message.answer("🎄 O‘yin nomini yuboring:")
    await q.answer()


@dp.message(NewGame.title)
async def set_title(m: Message, state: FSMContext):
    v = (m.text or "").strip()
    if not 3 <= len(v) <= 70:
        await m.answer("Nom 3–70 belgi bo‘lsin. Qayta kiriting:")
        return
    await state.update_data(title=v)
    await state.set_state(NewGame.budget)
    await m.answer("💰 Budjetni kiriting. Masalan: 100 000–150 000 so‘m")


@dp.message(NewGame.budget)
async def set_budget(m: Message, state: FSMContext):
    v = (m.text or "").strip()
    if not 2 <= len(v) <= 50:
        await m.answer("Budjet 2–50 belgi bo‘lsin. Qayta kiriting:")
        return
    await state.update_data(budget=v)
    await state.set_state(NewGame.deadline)
    await m.answer("📅 Sovg‘a topshirish muddatini kiriting. Masalan: 25-dekabr, 18:00")


@dp.message(NewGame.deadline)
async def set_deadline(m: Message, state: FSMContext):
    v = (m.text or "").strip()
    if not 2 <= len(v) <= 60:
        await m.answer("Muddat 2–60 belgi bo‘lsin. Qayta kiriting:")
        return
    data = await state.get_data()
    code = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:8]
    with db() as c:
        cursor = c.execute("""INSERT INTO games(code,title,budget,deadline,owner_id,created_at)
                     VALUES(?,?,?,?,?,?)""",
                  (code, data["title"], data["budget"], v, m.from_user.id,
                   datetime.now(timezone.utc).isoformat()))
        game_id = cursor.lastrowid
        c.execute("""INSERT INTO participants
                     (game_id,user_id,full_name,username,joined_at)
                     VALUES(?,?,?,?,?)""",
                  (game_id, m.from_user.id, m.from_user.full_name,
                   m.from_user.username, datetime.now(timezone.utc).isoformat()))
        c.commit()
    await state.clear()
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=join_{code}"
    await m.answer(f"🎉 <b>O‘yin yaratildi!</b>\n\n🎄 {data['title']}\n"
                   f"💰 {data['budget']}\n📅 {v}\n\n🔗 Taklif havolasi:\n<code>{link}</code>\n\n"
                   "Siz ham avtomatik ishtirokchi sifatida qo‘shildingiz. Boshqalar botga /start bosishi kerak.",
                   reply_markup=owner_menu(code))


@dp.callback_query(F.data.startswith("people:"))
async def people(q: CallbackQuery):
    code = q.data.split(":", 1)[1]
    game = game_by_code(code)
    if not game or game["owner_id"] != q.from_user.id:
        await q.answer("Faqat tashkilotchi uchun.", show_alert=True)
        return
    ps = get_people(game["id"])
    names = "\n".join(f"{i}. {p['full_name']}" for i, p in enumerate(ps, 1))
    await q.message.answer(f"👥 <b>Ishtirokchilar: {len(ps)}</b>\n{names or 'Hozircha hech kim yo‘q.'}")
    await q.answer()


@dp.callback_query(F.data.startswith("draw:"))
async def draw(q: CallbackQuery):
    code = q.data.split(":", 1)[1]
    game = game_by_code(code)
    if not game or game["owner_id"] != q.from_user.id:
        await q.answer("Faqat tashkilotchi qur’a tashlay oladi.", show_alert=True)
        return
    if game["status"] != "open":
        await q.answer("Qur’a allaqachon tashlangan yoki o‘yin yopilgan.", show_alert=True)
        return
    ps = get_people(game["id"])
    if len(ps) < 3:
        await q.answer("Kamida 3 ishtirokchi kerak.", show_alert=True)
        return
    givers = [p["user_id"] for p in ps]
    receivers = givers[:]
    for _ in range(10000):
        random.shuffle(receivers)
        if all(a != b for a, b in zip(givers, receivers)):
            break
    else:
        await q.answer("Qur’a yaratilmadi. Qayta urinib ko‘ring.", show_alert=True)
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
    await q.answer("Qur’a tashlandi!")


@dp.callback_query(F.data.startswith("cancel:"))
async def cancel(q: CallbackQuery):
    code = q.data.split(":", 1)[1]
    game = game_by_code(code)
    if not game or game["owner_id"] != q.from_user.id:
        await q.answer("Faqat tashkilotchi uchun.", show_alert=True)
        return
    with db() as c:
        c.execute("UPDATE games SET status='cancelled' WHERE id=?", (game["id"],))
        c.commit()
    await q.message.answer("⛔ O‘yin bekor qilindi.")
    await q.answer()


@dp.callback_query(F.data == "gift")
async def my_gift(q: CallbackQuery):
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
    await q.answer()


@dp.callback_query(F.data == "rules")
async def rules(q: CallbackQuery):
    await q.message.answer("📘 <b>Secret Santa — foydalanish yo‘riqnomasi</b>\n\n"
        "🎅 <b>1. O‘yin yaratish</b>\n"
        "Asosiy menyudan «Yangi o‘yin yaratish» tugmasini bosing. O‘yin nomi, sovg‘a budjeti va topshirish muddatini kiriting. Tashkilotchi avtomatik ravishda ishtirokchilar safiga qo‘shiladi.\n\n"
        "🔗 <b>2. Do‘stlarni taklif qilish</b>\n"
        "Bot bergan taklif havolasini do‘stlaringizga yuboring. Har bir ishtirokchi havolani ochib, botga /start bosishi kerak.\n\n"
        "👥 <b>3. Ishtirokchilarni tekshirish</b>\n"
        "«Ishtirokchilar» tugmasi orqali ro‘yxatni ko‘ring. Qur’a tashlash uchun kamida 3 kishi qatnashishi kerak.\n\n"
        "🎲 <b>4. Qur’a tashlash</b>\n"
        "Tashkilotchi «Qur’a tashlash» tugmasini bosadi. Bot har bir ishtirokchiga boshqa bir ishtirokchini maxfiy biriktiradi. Hech kim o‘ziga o‘zi tushmaydi.\n\n"
        "🎁 <b>5. Natijani olish</b>\n"
        "Natija har bir ishtirokchiga bot orqali shaxsiy xabarda yuboriladi. «Mening sovg‘am» tugmasi orqali ham natijani ko‘rish mumkin. Ismni bosib, ishtirokchining Telegram profiliga o‘tish mumkin.\n\n"
        "🤫 <b>6. Sir saqlang!</b>\n"
        "Kimga sovg‘a tayyorlayotganingizni boshqalarga aytmang. Botdan xabar olish uchun barcha ishtirokchilar avval /start bosgan bo‘lishi shart.")
    await q.answer()


@dp.message(Command("help"))
async def help_cmd(m: Message):
    await m.answer("/start — asosiy menyu\n/help — yordam")


async def telegram_webhook(request: web.Request):
    expected = os.getenv("WEBHOOK_SECRET", "").strip()
    if expected and request.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != expected:
        raise web.HTTPForbidden(text="Invalid webhook secret")
    try:
        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        log.exception("Webhook update qayta ishlanmadi")
        raise web.HTTPBadRequest(text="Invalid update")
    return web.Response(text="OK")


async def health(request: web.Request):
    return web.json_response({"status": "ok", "service": "secret-santa-bot"})


async def on_startup(app: web.Application):
    init_db()
    base_url = os.getenv("RENDER_EXTERNAL_URL") or os.getenv("WEBHOOK_BASE_URL")
    if not base_url:
        raise RuntimeError("RENDER_EXTERNAL_URL yoki WEBHOOK_BASE_URL sozlanmagan.")
    secret = os.getenv("WEBHOOK_SECRET", "").strip()
    await bot.set_webhook(
        url=f"{base_url.rstrip('/')}/webhook",
        secret_token=secret or None,
        allowed_updates=dp.resolve_used_update_types()
    )
    log.info("Telegram webhook sozlandi")


async def on_cleanup(app: web.Application):
    try:
        await bot.delete_webhook()
    finally:
        await bot.session.close()


def create_app():
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_post("/webhook", telegram_webhook)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    port = int(os.getenv("PORT", "10000"))
    web.run_app(create_app(), host="0.0.0.0", port=port)
