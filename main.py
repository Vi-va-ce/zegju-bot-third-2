import os
import uuid
import asyncio
from aiogram import Bot, Dispatcher, executor, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from supabase import create_client
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
FRONTEND_URL = os.getenv("FRONTEND_URL").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "testzgjubot")
ADMIN_IDS = list(map(int, os.getenv("ADMIN_IDS", "").split(",")))

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(bot)
supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

def generate_token():
    return str(uuid.uuid4())

def get_miniapp_url(telegram_user_id: int | None = None):
    if telegram_user_id:
        return f"{FRONTEND_URL}?telegram_user_id={telegram_user_id}"
    return FRONTEND_URL

async def register_user(user: types.User, referred_by_token: str | None = None):
    telegram_id = user.id

    res = supabase.table("students").select("*").eq("telegram_user_id", telegram_id).execute()
    if res.data:
        return res.data[0]

    referral_code = generate_token()
    data = {
        "telegram_user_id": telegram_id,
        "username": user.username,
        "referral_code": referral_code,
        "referred_by": referred_by_token,
        "referral_count": 0,
        "can_view_result": False,
        "has_taken_exam": False,
        "referral_link_sent": False,
    }

    insert_res = supabase.table("students").insert(data).execute()

    if referred_by_token:
        referrer_res = supabase.table("students").select("referral_count").eq("referral_code", referred_by_token).execute()
        if referrer_res.data:
            current_count = referrer_res.data[0]["referral_count"]
            supabase.table("students").update({"referral_count": current_count + 1}).eq("referral_code", referred_by_token).execute()

    return insert_res.data[0]

async def send_score_message(chat_id: int, telegram_user_id: int):
    score_res = supabase.table("exam_submissions") \
        .select("score") \
        .eq("telegram_user_id", telegram_user_id) \
        .order("submitted_at", desc=True) \
        .limit(1) \
        .execute()

    if score_res.data:
        score = score_res.data[0]["score"]
        await bot.send_message(chat_id, f"🎉 እንኳን ደስ አለዎት! ውጤትዎ: {score}/100 ✅")

@dp.message_handler(commands=["start"])
async def handle_start(message: types.Message):
    user = message.from_user
    args = message.get_args()
    referred_token = args if args else None

    student = await register_user(user, referred_token)
    url = get_miniapp_url(student["telegram_user_id"])
    
    keyboard = InlineKeyboardMarkup()
    keyboard.add(InlineKeyboardButton("📘 ፈተና ጀምር", web_app=WebAppInfo(url=url)))

    await message.answer(
    "👋 እንኳን በደህና መጡ!\n\n"
    "Model ፈተናውን ለመጀመር ከታች ያለውን Button ይጫኑ።\n\n"
    "📌 ፈተናውን አንዴ ካስጀመራችሁ በኋላ ሳትጨርሱ እንዳትወጡ፤ ድጋሚ መፈተን አትችሉም።\n"
    "📌 ፈተናውን ሙሉ በሙሉ በራሳችሁ ይስሩ።\n"
    "📌 ሰዓታችሁ ካለቀ ፈተናው በራሱ ይዘጋል፤ ስለዚህ ሰዓታችሁን በአግባቡ ያቀኑ።\n"
    "📌 ፈተናውን ሳትጨርሱ Submit የሚለውን Button እባክዎት አትንኩ።\n\n"
    "እንቀጥል 👇",
    reply_markup=keyboard
)

@dp.message_handler(commands=["broadcast"])
async def handle_broadcast(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.reply("🚫 ይህንን ትእዛዝ ማስገባት አይችሉም።")
        return

    command_and_message = message.text.split(" ", 1)
    caption = command_and_message[1].strip() if len(command_and_message) > 1 else ""

    res = supabase.table("students").select("telegram_user_id").execute()
    user_ids = [row["telegram_user_id"] for row in res.data if "telegram_user_id" in row]

    success_count = 0
    fail_count = 0

    if message.reply_to_message:
        media_msg = message.reply_to_message

        for user_id in user_ids:
            try:
                if media_msg.photo:
                    photo = media_msg.photo[-1].file_id
                    await bot.send_photo(chat_id=user_id, photo=photo, caption=caption)
                elif media_msg.document:
                    doc = media_msg.document.file_id
                    await bot.send_document(chat_id=user_id, document=doc, caption=caption)
                else:
                    fail_count += 1
                    continue

                success_count += 1
                await asyncio.sleep(0.05)
            except Exception:
                fail_count += 1

        await message.reply(f"📤 መልእክቱ ለ {success_count} ተጠቃሚዎች ተልኳል።\n❌ {fail_count} አልተላከላቸውም።")
        return

    if not caption:
        await message.reply("⚠️ የሚልኩትን መልእክት ያካትቱ።\n\nአብራሪ: `/broadcast መልእክትዎ እዚህ`", parse_mode="Markdown")
        return

    for user_id in user_ids:
        try:
            await bot.send_message(chat_id=user_id, text=caption)
            success_count += 1
            await asyncio.sleep(0.05)
        except Exception:
            fail_count += 1

    await message.reply(f"📤 መልእክቱ ለ {success_count} ተጠቃሚዎች ተልኳል።\n❌ {fail_count} አልተላከላቸውም።")

# Polling loop to send referral link after exam submission
async def poll_exam_submissions():
    while True:
        try:
            res = supabase.table("students") \
                .select("*") \
                .eq("has_taken_exam", True) \
                .eq("referral_link_sent", False) \
                .execute()

            if res.data:
                for student in res.data:
                    telegram_id = student["telegram_user_id"]
                    referral_code = student.get("referral_code", str(student["telegram_user_id"]))
                    referral_link = f"https://t.me/{BOT_USERNAME}?start={referral_code}"

                    await bot.send_message(
    telegram_id,
    "🔑🎉 እንኳን ደስ አላችሁ ሞዴል ፈተናውን አጠናቃቹሃል!\n\n"
    "🚀 ውጤታቹ ተቆልፏል። ውጤታችሁን ለማየት ከስር ያለውን ሊንክ ለሶስት የ12ተኛ ክፍል ጓደኞቻችሁ ላኩ።\n"
    "ሊንኩን ሲነኩት ውጤታችሁን እዚው ቦት ላይ ለናንተ ብቻ ይላካል!"
               )
                    
                    await bot.send_message(
    telegram_id,
    f"ሰላም ጓድ ፣ የ አዲስ አበባ ዩንቨርሲቲ መግቢያ ፈተና (UAT) ሞዴል ይህን ሊንክ በመንካት አብረከኝ ተፈተን:\n\n{referral_link}"
)

                    # Mark referral link as sent
                    supabase.table("students").update({"referral_link_sent": True}).eq("telegram_user_id", telegram_id).execute()

        except Exception as e:
            print("Error in poll_exam_submissions:", e)

        await asyncio.sleep(10)  # poll every 10 seconds

# Listen for referral counts >= 3 to unlock score & send score message
async def listen_score_changes():
    while True:
        try:
            res = supabase.table("students") \
                .select("telegram_user_id, referral_code, referral_count, can_view_result") \
                .gte("referral_count", 3) \
                .eq("can_view_result", False) \
                .execute()

            if res.data:
                for student in res.data:
                    user_id = student["telegram_user_id"]
                    supabase.table("students") \
                        .update({"can_view_result": True}) \
                        .eq("telegram_user_id", user_id) \
                        .execute()

                    await send_score_message(user_id, user_id)

        except Exception as e:
            print("Error in listen_score_changes:", e)

        await asyncio.sleep(15)

if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.create_task(poll_exam_submissions())  # Task for sending referral link on exam submit
    loop.create_task(listen_score_changes())   # Task for unlocking and sending scores after referrals
    executor.start_polling(dp, skip_updates=True)
