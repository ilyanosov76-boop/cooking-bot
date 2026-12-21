import os
import json
import asyncio
import hashlib
import urllib.parse
import httpx
from aiohttp import web
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message, CallbackQuery, LabeledPrice,
    InlineKeyboardMarkup, InlineKeyboardButton,
    PreCheckoutQuery, BufferedInputFile,
)
from openai import AsyncOpenAI

import db

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
MODEL = os.getenv("MODEL", "gemini-2.0-flash")

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "google/gemini-2.0-flash-exp:free")

HF_TOKEN = os.getenv("HF_TOKEN")
HF_MODEL = os.getenv("HF_MODEL", "stabilityai/stable-diffusion-xl-base-1.0")

DAILY_LIMIT = 5

client = AsyncOpenAI(
    api_key=GEMINI_API_KEY,
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/"
)

fallback_client = None
if OPENROUTER_API_KEY:
    fallback_client = AsyncOpenAI(
        api_key=OPENROUTER_API_KEY,
        base_url="https://openrouter.ai/api/v1"
    )

SYSTEM_PROMPT = """
Ты — кулинарный ассистент. Отвечай ТОЛЬКО одним JSON-объектом без markdown и без пояснений вокруг.

Формат:
{
  "type": "recipe" | "answer" | "fix",
  "dish_name": "название блюда",
  "ingredients": [{"name": "продукт", "grams": 100}],
  "steps": ["шаг 1", "шаг 2"],
  "kbju_per_serving": {"kcal": 0, "protein": 0, "fat": 0, "carbs": 0},
  "cost_estimate": "примерная стоимость в рублях",
  "health_notes": "польза и вред блюда/продукта",
  "substitutions": ["чем заменить продукт"],
  "answer": "текстовый ответ, если это не рецепт"
}

Правила:
- Рецепт/блюдо из продуктов → type = "recipe", заполняй все поля.
- Вопрос о технике, секрете, продукте → type = "answer", основной текст в answer.
- Блюдо не получилось → type = "fix", в answer конкретные действия по исправлению.
- Учитывай условия: бюджетно, без мяса, до 500 ккал, быстро и т.п.
- Цены — примерная оценка.
- Отвечай на языке пользователя.
"""

PACKS = {
    "pack_10": ("10 запросов", "Пакет из 10 дополнительных рецептов", 15, "credits", 10),
    "pack_50": ("50 запросов", "Пакет из 50 дополнительных рецептов", 60, "credits", 50),
    "premium_30": ("30 дней без лимита", "Неограниченные запросы на 30 дней", 150, "premium", 30),
}


def extract_json(text: str):
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def format_answer(data: dict) -> str:
    if data.get("type") in ("answer", "fix") and data.get("answer"):
        return data["answer"]

    lines = [f"🍳 {data.get('dish_name', 'Блюдо')}"]

    ingredients = data.get("ingredients") or []
    if ingredients:
        lines.append("\nИнгредиенты:")
        for item in ingredients:
            lines.append(f"• {item.get('name', '?')} — {item.get('grams', '?')} г")

    steps = data.get("steps") or []
    if steps:
        lines.append("\nШаги:")
        for i, step in enumerate(steps, 1):
            lines.append(f"{i}. {step}")

    kbju = data.get("kbju_per_serving") or {}
    if kbju:
        lines.append(
            "\nБЖУ на порцию: "
            f"{kbju.get('kcal', '?')} ккал, "
            f"Б {kbju.get('protein', '?')} г, "
            f"Ж {kbju.get('fat', '?')} г, "
            f"У {kbju.get('carbs', '?')} г"
        )

    if data.get("cost_estimate"):
        lines.append(f"\nСтоимость: {data['cost_estimate']}")
    if data.get("health_notes"):
        lines.append(f"\nПольза/вред: {data['health_notes']}")

    subs = data.get("substitutions") or []
    if subs:
        lines.append("\nЗамены:")
        for sub in subs:
            lines.append(f"• {sub}")

    return "\n".join(lines)


async def ask_llm(user_id: int, text: str) -> str:
    cache_key = hashlib.sha256(f"{user_id}:{text}".encode()).hexdigest()
    cached = db.cache_get(cache_key)
    if cached:
        return cached

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(db.get_history(user_id, limit=12))
    messages.append({"role": "user", "content": text})

    try:
        response = await client.chat.completions.create(
            model=MODEL, messages=messages, temperature=0.4, timeout=45
        )
        content = response.choices[0].message.content
    except Exception:
        if fallback_client is None:
            raise
        response = await fallback_client.chat.completions.create(
            model=OPENROUTER_MODEL, messages=messages, temperature=0.4, timeout=45
        )
        content = response.choices[0].message.content

    db.save_message(user_id, "user", text)
    db.save_message(user_id, "assistant", content)
    db.cache_set(cache_key, content)
    return content


async def generate_image_pollinations(prompt: str) -> bytes:
    encoded = urllib.parse.quote(prompt)
    url = f"https://image.pollinations.ai/prompt/{encoded}?width=768&height=768&nologo=true"
    async with httpx.AsyncClient(timeout=60) as client_http:
        r = await client_http.get(url)
        r.raise_for_status()
        return r.content


async def generate_image_hf(prompt: str) -> bytes:
    if not HF_TOKEN:
        raise RuntimeError("HF_TOKEN не задан")
    url = f"https://api-inference.huggingface.co/models/{HF_MODEL}"
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    async with httpx.AsyncClient(timeout=90) as client_http:
        r = await client_http.post(url, headers=headers, json={"inputs": prompt})
        r.raise_for_status()
        return r.content


async def generate_image(prompt: str) -> bytes:
    try:
        return await generate_image_pollinations(prompt)
    except Exception:
        return await generate_image_hf(prompt)


async def lookup_openfoodfacts(query: str):
    url = "https://world.openfoodfacts.org/cgi/search.pl"
    params = {
        "search_terms": query,
        "search_simple": 1,
        "action": "process",
        "json": 1,
        "page_size": 1,
    }
    async with httpx.AsyncClient(timeout=20) as client_http:
        r = await client_http.get(url, params=params)
        r.raise_for_status()
        data = r.json()

    products = data.get("products") or []
    if not products:
        return None
    p = products[0]
    n = p.get("nutriments") or {}
    kbju = {
        "kcal": n.get("energy-kcal_100g"),
        "protein": n.get("proteins_100g"),
        "fat": n.get("fat_100g"),
        "carbs": n.get("carbohydrates_100g"),
    }
    return p.get("product_name") or query, kbju


def payment_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="10 запросов — 15 ⭐", callback_data="buy:pack_10")],
        [InlineKeyboardButton(text="50 запросов — 60 ⭐", callback_data="buy:pack_50")],
        [InlineKeyboardButton(text="30 дней без лимита — 150 ⭐", callback_data="buy:premium_30")],
    ])


dp = Dispatcher()


@dp.message(F.text.startswith("/start"))
async def cmd_start(message: Message):
    parts = message.text.split(maxsplit=1)
    if len(parts) > 1 and parts[1].startswith("ref_"):
        try:
            referrer_id = int(parts[1][4:])
            if db.add_referral(message.from_user.id, referrer_id):
                try:
                    await message.bot.send_message(
                        referrer_id,
                        "🎉 По твоей ссылке пришёл новый пользователь! +5 запросов."
                    )
                except Exception:
                    pass
        except ValueError:
            pass

    await message.answer(
        "Привет! Я кулинарный бот.\n\n"
        "Пиши, что приготовить, какие продукты есть, или задавай вопросы о готовке.\n\n"
        "Команды:\n"
        "/image <описание> — сгенерировать картинку\n"
        "/info <продукт> — точные БЖУ из Open Food Facts\n"
        "/ref — реферальная ссылка (+5 запросов за друга)\n"
        "/status — остаток лимита\n"
        "/buy — купить пакет\n\n"
        f"Бесплатно: {DAILY_LIMIT} запросов в день."
    )


@dp.message(F.text == "/status")
async def cmd_status(message: Message):
    st = db.get_user_status(message.from_user.id, DAILY_LIMIT)
    if st["type"] == "premium":
        await message.answer(
            f"👑 Premium: осталось {st['days_left']} дн.\n"
            f"Кредитов: {st['credits']}"
        )
    else:
        left_today = max(0, st["daily_limit"] - st["daily_used"])
        await message.answer(
            f"Сегодня осталось: {left_today} из {st['daily_limit']}.\n"
            f"Кредитов: {st['credits']}"
        )


@dp.message(F.text == "/buy")
async def cmd_buy(message: Message):
    await message.answer(
        "Выбери пакет. Оплата — Telegram Stars.",
        reply_markup=payment_keyboard()
    )


@dp.message(F.text == "/ref")
async def cmd_ref(message: Message):
    me = await message.bot.me()
    link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    count = db.get_referral_count(message.from_user.id)
    await message.answer(
        f"🔗 Твоя реферальная ссылка:\n{link}\n\n"
        f"Приглашено: {count}\n"
        f"За каждого друга — +5 запросов."
    )


@dp.callback_query(F.data.startswith("buy:"))
async def handle_buy(query: CallbackQuery):
    pack_key = query.data.split(":", 1)[1]
    pack = PACKS.get(pack_key)
    if not pack:
        await query.answer("Неизвестный пакет")
        return

    title, description, amount, _, _ = pack
    await query.bot.send_invoice(
        chat_id=query.message.chat.id,
        title=title,
        description=description,
        payload=pack_key,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=amount)],
    )
    await query.answer()


@dp.pre_checkout_query()
async def handle_pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)


@dp.message(F.successful_payment)
async def handle_payment(message: Message):
    payload = message.successful_payment.invoice_payload
    pack = PACKS.get(payload)
    if not pack:
        return

    _, _, _, grant_type, grant_amount = pack
    if grant_type == "credits":
        db.add_credits(message.from_user.id, grant_amount)
        await message.answer(
            f"✅ Оплата получена. Начислено {grant_amount} запросов."
        )
    elif grant_type == "premium":
        db.add_premium_days(message.from_user.id, grant_amount)
        await message.answer(
            f"✅ Оплата получена. Premium на {grant_amount} дней активирован."
        )


@dp.message(F.text.startswith("/image"))
async def handle_image(message: Message):
    prompt = message.text.replace("/image", "", 1).strip()
    if not prompt:
        await message.answer("Напиши, что нарисовать: `/image кот в космосе`")
        return

    user_id = message.from_user.id
    available, source = db.check_available(user_id, DAILY_LIMIT)
    if not available:
        await message.answer(
            "Лимит исчерпан. /buy — пополнить.",
            reply_markup=payment_keyboard()
        )
        return

    await message.answer("🎨 Рисую...")
    try:
        image_bytes = await generate_image(prompt)
        photo = BufferedInputFile(image_bytes, filename="image.jpg")
        await message.answer_photo(photo=photo, caption=f"🖼 {prompt}")
        db.consume(user_id, source)
    except Exception:
        await message.answer(
            "Не получилось сгенерировать картинку. Попробуй ещё раз через минуту."
        )


@dp.message(F.text.startswith("/info"))
async def handle_info(message: Message):
    query = message.text.replace("/info", "", 1).strip()
    if not query:
        await message.answer("Напиши продукт: `/info гречка`")
        return

    await message.answer("🔎 Ищу в базе...")
    try:
        result = await lookup_openfoodfacts(query)
    except Exception:
        await message.answer("База временно недоступна. Попробуй позже.")
        return

    if not result:
        await message.answer("Не нашёл такой продукт. Попробуй другое название.")
        return

    name, kbju = result
    def fmt(v):
        return f"{v:.1f}" if isinstance(v, (int, float)) else "?"

    await message.answer(
        f"📊 {name}\nНа 100 г:\n"
        f"• Калории: {fmt(kbju['kcal'])} ккал\n"
        f"• Белки: {fmt(kbju['protein'])} г\n"
        f"• Жиры: {fmt(kbju['fat'])} г\n"
        f"• Углеводы: {fmt(kbju['carbs'])} г"
    )


@dp.message(F.text)
async def handle_text(message: Message):
    user_id = message.from_user.id

    available, source = db.check_available(user_id, DAILY_LIMIT)
    if not available:
        await message.answer(
            "Лимит бесплатных запросов на сегодня исчерпан.\n"
            "Купи пакет или Premium — или возвращайся завтра.",
            reply_markup=payment_keyboard()
        )
        return

    await message.answer("⏳ Думаю над рецептом...")

    try:
        raw = await ask_llm(user_id, message.text)
    except Exception:
        await message.answer(
            "Не смог получить ответ от модели. Попробуй чуть позже."
        )
        return

    db.consume(user_id, source)

    data = extract_json(raw)
    answer = format_answer(data) if data else raw
    if len(answer) > 4000:
        answer = answer[:3990] + "…"

    if source == "daily":
        st = db.get_user_status(user_id, DAILY_LIMIT)
        if st["type"] == "free" and st["daily_used"] >= st["daily_limit"]:
            answer += "\n\nℹ️ Это был последний бесплатный запрос на сегодня. /buy — пополнить."

    await message.answer(answer)


async def start_health_server():
    port = int(os.getenv("PORT", "8080"))
    app = web.Application()
    app.router.add_get("/", lambda request: web.Response(text="Bot is running"))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()


async def main():
    db.init_db()
    asyncio.create_task(start_health_server())
    bot = Bot(token=TELEGRAM_TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
