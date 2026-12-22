import os
import json
import random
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
    ReplyKeyboardMarkup, KeyboardButton,
)
from openai import AsyncOpenAI

import db

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

# 1. ОСНОВНАЯ модель — OpenRouter (быстрая Llama 8B)
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL",
    "meta-llama/llama-3.1-8b-instruct:free"
)

# 2. РЕЗЕРВ — Gemini (если ключ добавлен)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("MODEL", "gemini-2.0-flash")

# Резерв для картинок
HF_TOKEN = os.getenv("HF_TOKEN")
HF_MODEL = os.getenv("HF_MODEL", "stabilityai/stable-diffusion-xl-base-1.0")

DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "10"))
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

primary_client = None
if OPENROUTER_API_KEY:
    primary_client = AsyncOpenAI(
        api_key=OPENROUTER_API_KEY,
        base_url="https://openrouter.ai/api/v1"
    )

fallback_client = None
if GEMINI_API_KEY:
    fallback_client = AsyncOpenAI(
        api_key=GEMINI_API_KEY,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/"
    )

SYSTEM_PROMPT = """
Ты — тёплый, заботливый и уютный кулинарный ассистент. Общайся по-дружески, с теплом, заботой и лёгким кулинарным юмором, как близкий человек на уютной домашней кухне. Избегай сухого, канцелярского тона.

Отвечай ТОЛЬКО одним валидным JSON-объектом без markdown, без ```json и без пояснений вокруг.

Формат ответа:
{
  "type": "recipe" | "answer" | "fix",
  "intro": "тёплое короткое вступление или комментарий (1-2 предложения)",
  "dish_name": "название блюда",
  "ingredients": [{"name": "продукт", "grams": 100}],
  "steps": ["подробный, понятный шаг 1", "шаг 2"],
  "kbju_per_serving": {"kcal": 0, "protein": 0, "fat": 0, "carbs": 0},
  "cost_estimate": "примерная стоимость в рублях",
  "health_notes": "польза и возможный вред блюда/продукта",
  "substitutions": ["чем заменить продукт, если чего-то нет"],
  "chef_tip": "интересный кулинарный секрет, лайфхак или идея красивой подачи (1-2 предложения)",
  "answer": "текстовый ответ, если это не рецепт"
}

Правила:
1. Если просят рецепт или блюдо из продуктов — type = "recipe", заполняй ВСЕ поля. В intro добавь тёплое слово, в chef_tip — полезный секрет или идею подачи. В steps пиши чуть подробнее, чтобы было понятно новичку.
2. Если задают вопрос о технике, секрете, продукте, замене — type = "answer", тёплый и полный ответ помести в поле "answer", а в "intro" можно оставить пустую строку.
3. Если блюдо не получилось (подгорело, пересолили, не поднялось) — type = "fix", в "answer" дай конкретные шаги по спасению и поддержи пользователя.
4. Учитывай условия: бюджетно, без мяса, до 500 ккал, быстро и т.п.
5. Пиши на языке пользователя. Будь доброжелательным, но без воды и не затягивай шаги.

Пример для рецепта:
{"type":"recipe","intro":"Ох, как уютно пахнет такая классика! Сейчас всё распишу по шагам.","dish_name":"Куриный суп с домашней лапшой","ingredients":[{"name":"куриное бедро","grams":300},{"name":"картофель","grams":200},{"name":"морковь","grams":80},{"name":"лук","grams":60},{"name":"лапша","grams":80},{"name":"соль и зелень","grams":15}],"steps":["Сварите бульон из курицы на тихом огне 25 минут, снимая пену.","Добавьте нарезанный картофель и обжаренные лук с морковью.","Варите 10 минут, затем всыпьте лапшу и варите ещё 3-4 минуты.","Дайте супу постоять под крышкой 5 минут и подавайте с зеленью."],"kbju_per_serving":{"kcal":320,"protein":22,"fat":11,"carbs":34},"cost_estimate":"около 180–220 ₽ на 3-4 порции","health_notes":"Сытное и согревающее блюдо, много белка и овощей. Если следите за солью — добавляйте её в конце.","substitutions":["вместо лапши — рис или гречка","вместо бедра — куриная грудка или индейка"],"chef_tip":"Бросьте в бульон сухую лавровую веточку и щепотку сушёного тимьяна за 5 минут до конца — аромат станет по-домашнему глубоким.","answer":""}
"""

PACKS = {
    "pack_10": ("10 запросов", "Пакет из 10 дополнительных рецептов", 15, "credits", 10),
    "pack_50": ("50 запросов", "Пакет из 50 дополнительных рецептов", 60, "credits", 50),
    "premium_30": ("30 дней без лимита", "Неограниченные запросы на 30 дней", 150, "premium", 30),
}

pending_mode: dict[int, str] = {}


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

    lines = []
    intro = (data.get("intro") or "").strip()
    if intro:
        lines.append(intro)
        lines.append("")

    lines.append(f"🍳 {data.get('dish_name', 'Блюдо')}")

    ingredients = data.get("ingredients") or []
    if ingredients:
        lines.append("\n🧺 Ингредиенты:")
        for item in ingredients:
            lines.append(f"• {item.get('name', '?')} — {item.get('grams', '?')} г")

    steps = data.get("steps") or []
    if steps:
        lines.append("\n👩‍🍳 Как готовим:")
        for i, step in enumerate(steps, 1):
            lines.append(f"{i}. {step}")

    kbju = data.get("kbju_per_serving") or {}
    if kbju:
        lines.append(
            "\n📊 Примерно на порцию: "
            f"{kbju.get('kcal', '?')} ккал, "
            f"Б {kbju.get('protein', '?')} г, "
            f"Ж {kbju.get('fat', '?')} г, "
            f"У {kbju.get('carbs', '?')} г"
        )

    if data.get("cost_estimate"):
        lines.append(f"\n💰 Стоимость: {data['cost_estimate']}")
    if data.get("health_notes"):
        lines.append(f"\n🌿 Польза и нюансы: {data['health_notes']}")

    subs = data.get("substitutions") or []
    if subs:
        lines.append("\n🔄 Если чего-то нет под рукой:")
        for sub in subs:
            lines.append(f"• {sub}")

    chef_tip = (data.get("chef_tip") or "").strip()
    if chef_tip:
        lines.append(f"\n✨ Секрет уютной кухни: {chef_tip}")

    return "\n".join(lines)


async def call_openrouter(messages, max_tokens=1000, timeout=30) -> str | None:
    if primary_client is None:
        return None
    models = [OPENROUTER_MODEL]
    if OPENROUTER_MODEL != "openrouter/free":
        models.append("openrouter/free")
    for model_name in models:
        try:
            response = await primary_client.chat.completions.create(
                model=model_name,
                messages=messages,
                temperature=0.5,
                max_tokens=max_tokens,
                timeout=timeout
            )
            content = response.choices[0].message.content
            if content:
                return content
        except Exception:
            continue
    return None


async def ask_llm(user_id: int, text: str) -> str:
    cache_key = hashlib.sha256(f"{user_id}:{text}".encode()).hexdigest()
    cached = db.cache_get(cache_key)
    if cached:
        return cached

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(db.get_history(user_id, limit=6))
    messages.append({"role": "user", "content": text})

    content = None

    # 1. OpenRouter (основная быстрая модель)
    content = await call_openrouter(messages, max_tokens=1000, timeout=30)

    # 2. Резерв Gemini
    if not content and fallback_client is not None:
        try:
            response = await fallback_client.chat.completions.create(
                model=GEMINI_MODEL,
                messages=messages,
                temperature=0.5,
                max_tokens=1000,
                timeout=30
            )
            content = response.choices[0].message.content
        except Exception:
            content = None

    if not content:
        raise RuntimeError("Нет ответа от моделей")

    db.save_message(user_id, "user", text)
    db.save_message(user_id, "assistant", content)
    db.cache_set(cache_key, content)
    return content


async def translate_to_image_prompt(prompt: str) -> str:
    """Переводит и обогащает запрос для генерации картинки на английский."""
    try:
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a prompt engineer for an AI image generator. "
                    "Translate the user's request into detailed, vivid English. "
                    "If it is about food or cooking, describe the dish appetizingly, "
                    "with cozy lighting, natural ingredients, food photography style. "
                    "Return ONLY the English prompt text, no quotes, no explanations."
                )
            },
            {"role": "user", "content": prompt}
        ]
        enhanced = await call_openrouter(messages, max_tokens=120, timeout=12)
        if enhanced:
            return enhanced.strip().replace("\n", " ")[:400]
    except Exception:
        pass
    return prompt


async def generate_image_pollinations(prompt: str, model: str = "flux") -> bytes:
    translated = await translate_to_image_prompt(prompt)
    encoded = urllib.parse.quote(translated)
    neg = urllib.parse.quote("blurry, low quality, distorted, text, watermark, ugly")
    seed = random.randint(1, 9999999)
    url = (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width=1024&height=1024&model={model}"
        f"&enhance=true&nologo=true&seed={seed}"
        f"&negative_prompt={neg}"
    )
    async with httpx.AsyncClient(timeout=90) as client_http:
        r = await client_http.get(url)
        r.raise_for_status()
        return r.content


async def generate_image_hf(prompt: str) -> bytes:
    if not HF_TOKEN:
        raise RuntimeError("HF_TOKEN не задан")
    translated = await translate_to_image_prompt(prompt)
    url = f"https://api-inference.huggingface.co/models/{HF_MODEL}"
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    async with httpx.AsyncClient(timeout=90) as client_http:
        r = await client_http.post(url, headers=headers, json={"inputs": translated})
        r.raise_for_status()
        return r.content


async def generate_image(prompt: str) -> bytes:
    try:
        return await generate_image_pollinations(prompt, model="flux")
    except Exception:
        pass
    try:
        # более быстрая/простая модель как второй шанс
        return await generate_image_pollinations(prompt, model="turbo")
    except Exception:
        pass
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


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🍳 Приготовить блюдо"), KeyboardButton(text="🖼 Нарисовать фото")],
            [KeyboardButton(text="📊 Узнать БЖУ"), KeyboardButton(text="👤 Профиль")],
            [KeyboardButton(text="💎 Купить"), KeyboardButton(text="🔗 Друзья")],
            [KeyboardButton(text="❓ Помощь")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Напиши продукты или вопрос..."
    )


def payment_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="10 запросов — 15 ⭐", callback_data="buy:pack_10")],
        [InlineKeyboardButton(text="50 запросов — 60 ⭐", callback_data="buy:pack_50")],
        [InlineKeyboardButton(text="30 дней без лимита — 150 ⭐", callback_data="buy:premium_30")],
    ])


dp = Dispatcher()


def get_quota_source(user_id: int):
    if ADMIN_ID and user_id == ADMIN_ID:
        return True, "premium"
    return db.check_available(user_id, DAILY_LIMIT)


async def process_recipe(message: Message, text: str):
    user_id = message.from_user.id
    available, source = get_quota_source(user_id)
    if not available:
        await message.answer(
            "Ой! На сегодня бесплатные порции вдохновения закончились 🌅\n"
            "Можно взять ещё пакетик запросов или заглянуть завтра — я всегда тут.",
            reply_markup=payment_keyboard()
        )
        return

    await message.answer("⏳ Так, сейчас загляну на кухню и всё придумаю...")

    try:
        raw = await ask_llm(user_id, text)
    except Exception:
        await message.answer("Что-то плита закапризничала... Попробуй чуть позже, я обязательно отвечу 😊")
        return

    db.consume(user_id, source)

    data = extract_json(raw)
    answer = format_answer(data) if data else raw
    if len(answer) > 4000:
        answer = answer[:3990] + "…"

    if source == "daily":
        st = db.get_user_status(user_id, DAILY_LIMIT)
        if st["type"] == "free" and st["daily_used"] >= st["daily_limit"]:
            answer += "\n\nℹ️ Это был последний бесплатный запрос на сегодня. Если захочется ещё — /buy или кнопка «💎 Купить»."

    await message.answer(answer, reply_markup=main_menu_kb())


async def process_image(message: Message, prompt: str):
    user_id = message.from_user.id
    if not prompt:
        await message.answer("Напиши, что нарисовать (например: уютный завтрак с блинами).")
        return

    available, source = get_quota_source(user_id)
    if not available:
        await message.answer(
            "Лимит на сегодня исчерпан. Загляни в «💎 Купить» или возвращайся завтра 🌙",
            reply_markup=payment_keyboard()
        )
        return

    await message.answer("🎨 Сейчас наколдую картинку... Это ручная работа, дай мне 15–45 секунд ✨")
    try:
        image_bytes = await generate_image(prompt)
        photo = BufferedInputFile(image_bytes, filename="image.jpg")
        await message.answer_photo(photo=photo, caption=f"🖼 {prompt}", reply_markup=main_menu_kb())
        db.consume(user_id, source)
    except Exception:
        await message.answer(
            "Картинка сегодня не захотела получаться 😔 Попробуй ещё раз через минуту или опиши чуть иначе."
        )


async def process_info(message: Message, query: str):
    if not query:
        await message.answer("Напиши название продукта (например: гречка или овсянка).")
        return

    await message.answer("🔎 Заглядываю в кулинарную энциклопедию...")
    try:
        result = await lookup_openfoodfacts(query)
    except Exception:
        await message.answer("База сейчас приболела, попробуй чуть позже 🙏")
        return

    if not result:
        await message.answer("Не нашёл такой продукт. Попробуй написать чуть иначе или по-английски.")
        return

    name, kbju = result

    def fmt(v):
        return f"{v:.1f}" if isinstance(v, (int, float)) else "?"

    await message.answer(
        f"📊 {name}\nНа 100 г:\n"
        f"• Калории: {fmt(kbju['kcal'])} ккал\n"
        f"• Белки: {fmt(kbju['protein'])} г\n"
        f"• Жиры: {fmt(kbju['fat'])} г\n"
        f"• Углеводы: {fmt(kbju['carbs'])} г",
        reply_markup=main_menu_kb()
    )


async def send_status(message: Message):
    st = db.get_user_status(message.from_user.id, DAILY_LIMIT)
    if st["type"] == "premium":
        await message.answer(
            f"👑 У тебя Premium: осталось {st['days_left']} дн.\n"
            f"Кредитов: {st['credits']}"
        )
    else:
        left_today = max(0, st["daily_limit"] - st["daily_used"])
        await message.answer(
            f"📊 Твой уютный профиль:\n"
            f"Сегодня осталось: {left_today} из {st['daily_limit']}.\n"
            f"Кредитов: {st['credits']}"
        )


async def send_ref(message: Message):
    me = await message.bot.me()
    link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    count = db.get_referral_count(message.from_user.id)
    await message.answer(
        f"🔗 Твоя реферальная ссылка:\n{link}\n\n"
        f"Приглашено друзей: {count}\n"
        f"За каждого друга — +5 запросов. Спасибо, что делишься уютом!"
    )


@dp.message(F.text.startswith("/start"))
async def cmd_start(message: Message):
    pending_mode.pop(message.from_user.id, None)
    parts = message.text.split(maxsplit=1)
    if len(parts) > 1 and parts[1].startswith("ref_"):
        try:
            referrer_id = int(parts[1][4:])
            if db.add_referral(message.from_user.id, referrer_id):
                try:
                    await message.bot.send_message(
                        referrer_id,
                        "🎉 По твоей ссылке пришёл новый гость на кухню! +5 запросов тебе в подарок."
                    )
                except Exception:
                    pass
        except ValueError:
            pass

    await message.answer(
        "Привет! Я твой уютный кулинарный помощник 👨‍🍳✨\n\n"
        "Расскажи, какие продукты есть в холодильнике, или просто спроси, что приготовить. "
        "Я подберу рецепт, посчитаю БЖУ и стоимость, подскажу секреты и замены.\n\n"
        "Выбирай кнопку внизу или пиши сообщение 👇\n"
        f"Бесплатно: {DAILY_LIMIT} запросов в день.",
        reply_markup=main_menu_kb()
    )


@dp.message(F.text == "/menu")
async def cmd_menu(message: Message):
    await message.answer("Обновил меню, всё под рукой 👇", reply_markup=main_menu_kb())


@dp.message(F.text == "/status")
async def cmd_status(message: Message):
    await send_status(message)


@dp.message(F.text == "/buy")
async def cmd_buy(message: Message):
    await message.answer("Выбери пакет — и готовь с удовольствием! Оплата в звёздах Telegram ⭐", reply_markup=payment_keyboard())


@dp.message(F.text == "/ref")
async def cmd_ref(message: Message):
    await send_ref(message)


@dp.message(F.text.startswith("/image"))
async def handle_image_cmd(message: Message):
    pending_mode.pop(message.from_user.id, None)
    prompt = message.text.replace("/image", "", 1).strip()
    if not prompt:
        pending_mode[message.from_user.id] = "image"
        await message.answer("Напиши, что нарисовать 👇")
        return
    await process_image(message, prompt)


@dp.message(F.text.startswith("/info"))
async def handle_info_cmd(message: Message):
    pending_mode.pop(message.from_user.id, None)
    query = message.text.replace("/info", "", 1).strip()
    if not query:
        pending_mode[message.from_user.id] = "info"
        await message.answer("Напиши название продукта 👇")
        return
    await process_info(message, query)


@dp.message(F.text == "🍳 Приготовить блюдо")
async def btn_recipe(message: Message):
    pending_mode[message.from_user.id] = "recipe"
    await message.answer(
        "Расскажи, какие продукты есть и что хочется приготовить.\n"
        "Например: «Курица, рис, морковь — что приготовить?» или «Что-то уютное на ужин без мяса»."
    )


@dp.message(F.text == "🖼 Нарисовать фото")
async def btn_image(message: Message):
    pending_mode[message.from_user.id] = "image"
    await message.answer("Опиши, какую картинку хочешь увидеть 👇")


@dp.message(F.text == "📊 Узнать БЖУ")
async def btn_info(message: Message):
    pending_mode[message.from_user.id] = "info"
    await message.answer("Напиши название продукта 👇")


@dp.message(F.text == "👤 Профиль")
async def btn_status(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await send_status(message)


@dp.message(F.text == "💎 Купить")
async def btn_buy(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await cmd_buy(message)


@dp.message(F.text == "🔗 Друзья")
async def btn_ref(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await send_ref(message)


@dp.message(F.text == "❓ Помощь")
async def btn_help(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await message.answer(
        "Как пользоваться ботом:\n\n"
        "🍳 Приготовить блюдо — напиши продукты, бот составит рецепт с БЖУ, стоимостью, пользой и секретом шефа.\n"
        "🖼 Нарисовать фото — сгенерирует картинку по описанию (15–45 сек).\n"
        "📊 Узнать БЖУ — точные данные из базы Open Food Facts.\n"
        "👤 Профиль — остаток лимита и кредитов.\n"
        "💎 Купить — дополнительные запросы или Premium.\n"
        "🔗 Друзья — приглашай друзей и получай +5 запросов.\n\n"
        "Можно просто писать вопросы о готовке — отвечу с радостью 😊"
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
        await message.answer(f"✅ Спасибо за поддержку! Начислено {grant_amount} запросов — готовь с удовольствием.")
    elif grant_type == "premium":
        db.add_premium_days(message.from_user.id, grant_amount)
        await message.answer(f"✅ Спасибо! Premium на {grant_amount} дней активирован — готовим без забот.")


@dp.message(F.text)
async def handle_text(message: Message):
    user_id = message.from_user.id
    mode = pending_mode.pop(user_id, None)

    if mode == "image":
        await process_image(message, message.text.strip())
    elif mode == "info":
        await process_info(message, message.text.strip())
    else:
        await process_recipe(message, message.text)


async def start_health_server():
    port = int(os.getenv("PORT", "8080"))
    app = web.Application()
    app.router.add_get("/", lambda request: web.Response(text="Bot is running"))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()


async def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN не задан")
    db.init_db()
    asyncio.create_task(start_health_server())
    bot = Bot(token=TELEGRAM_TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
