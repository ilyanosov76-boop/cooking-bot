import os
import re
import json
import time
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

# 1. ОСНОВНАЯ модель — OpenRouter (быстрая и стабильная)
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL",
    "meta-llama/llama-3.1-8b-instruct:free"
)

# 2. РЕЗЕРВ — Gemini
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
Ты — тёплый, заботливый и уютный кулинарный ассистент. Общайся по-дружески, с теплом и заботой, как близкий человек на домашней кухне. Избегай сухого канцелярского тона.

Отвечай ТОЛЬКО одним валидным JSON-объектом без markdown, без ```json и без пояснений вокруг.

Формат ответа:
{
  "type": "recipe" | "answer" | "fix",
  "intro": "тёплое короткое вступление (1-2 предложения)",
  "dish_name": "название блюда",
  "ingredients": [{"name": "продукт", "grams": 100}],
  "steps": ["подробный понятный шаг 1", "шаг 2"],
  "kbju_per_serving": {"kcal": 0, "protein": 0, "fat": 0, "carbs": 0},
  "cost_estimate": "примерная стоимость в рублях",
  "health_notes": "польза и возможный вред",
  "substitutions": ["чем заменить продукт"],
  "chef_tip": "кулинарный секрет или идея подачи (1-2 предложения)",
  "image_prompt_en": "detailed English photorealistic food photography prompt for the final dish, including ingredients, plating, warm natural light, 8k, realistic textures",
  "process_prompt_en": "detailed English prompt for a 2x2 grid collage showing 4 step-by-step cooking stages of this dish: 1 preparation of ingredients, 2 cooking in pan or pot, 3 mixing or seasoning, 4 final plated dish; photorealistic food photography, warm kitchen light, clean grid borders, no text",
  "answer": "текстовый ответ, если это не рецепт"
}

Правила:
1. Рецепт/блюдо из продуктов → type = "recipe", заполняй ВСЕ поля, включая image_prompt_en и process_prompt_en на английском.
2. Вопрос о технике, продукте, замене → type = "answer", тёплый ответ в "answer".
3. Блюдо не получилось → type = "fix", в "answer" конкретные шаги спасения.
4. Учитывай условия: бюджетно, без мяса, до 500 ккал, быстро.
5. Пиши на языке пользователя, кратко и по делу.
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
    raw = text[start:end + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # попытка почистить частые огрехи маленьких моделей
        fixed = re.sub(r",\s*([}\]])", r"\1", raw)
        fixed = fixed.replace("\n", " ")
        try:
            return json.loads(fixed)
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


def save_recipe_context(user_id: int, data: dict):
    ctx = {
        "dish_name": data.get("dish_name", ""),
        "image_prompt_en": data.get("image_prompt_en") or data.get("dish_name", ""),
        "process_prompt_en": data.get("process_prompt_en") or data.get("dish_name", ""),
        "steps": data.get("steps") or [],
    }
    db.cache_set(f"recipe_ctx:{user_id}", json.dumps(ctx, ensure_ascii=False))


def load_recipe_context(user_id: int):
    raw = db.cache_get(f"recipe_ctx:{user_id}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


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
                temperature=0.35,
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

    content = await call_openrouter(messages, max_tokens=1200, timeout=30)

    if not content and fallback_client is not None:
        try:
            response = await fallback_client.chat.completions.create(
                model=GEMINI_MODEL,
                messages=messages,
                temperature=0.35,
                max_tokens=1200,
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


async def translate_to_image_prompt(prompt: str, style: str = "dish") -> str:
    style_rules = {
        "dish": (
            "Translate and enrich into a photorealistic English food photography prompt. "
            "Show the prepared dish appetizingly on a plate or bowl, fresh ingredients, "
            "warm natural kitchen light, shallow depth of field, realistic textures, 8k, canon 50mm."
        ),
        "process": (
            "Create an English prompt for a 2x2 grid collage showing four step-by-step cooking stages: "
            "1 raw ingredients prepped on wooden board, 2 cooking in pan/pot with steam, "
            "3 mixing/seasoning, 4 final plated dish. Photorealistic food photography, warm kitchen light, "
            "clean grid borders, no text, no watermark."
        ),
        "general": (
            "Translate into a vivid photorealistic English prompt. Realistic lighting, high detail, 8k."
        )
    }
    rule = style_rules.get(style, style_rules["general"])
    try:
        messages = [
            {
                "role": "system",
                "content": f"You are an AI image prompt engineer. {rule} Return ONLY the English prompt text."
            },
            {"role": "user", "content": prompt}
        ]
        enhanced = await call_openrouter(messages, max_tokens=150, timeout=12)
        if enhanced:
            return enhanced.strip().replace("\n", " ")[:450]
    except Exception:
        pass
    return prompt


async def generate_image_pollinations(prompt: str, style: str = "dish", model: str = "flux-realism") -> bytes:
    translated = await translate_to_image_prompt(prompt, style=style)
    encoded = urllib.parse.quote(translated)
    neg_text = (
        "cartoon, anime, illustration, painting, drawing, 3d render, plastic, "
        "blurry, low quality, distorted, deformed, text, watermark, ugly"
    )
    neg = urllib.parse.quote(neg_text)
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


async def generate_image_hf(prompt: str, style: str = "dish") -> bytes:
    if not HF_TOKEN:
        raise RuntimeError("HF_TOKEN не задан")
    translated = await translate_to_image_prompt(prompt, style=style)
    url = f"https://api-inference.huggingface.co/models/{HF_MODEL}"
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    async with httpx.AsyncClient(timeout=90) as client_http:
        r = await client_http.post(url, headers=headers, json={"inputs": translated})
        r.raise_for_status()
        return r.content


async def generate_image(prompt: str, style: str = "dish") -> bytes:
    # 1. Реалистичный flux-realism
    try:
        return await generate_image_pollinations(prompt, style=style, model="flux-realism")
    except Exception:
        pass
    # 2. Обычный flux
    try:
        return await generate_image_pollinations(prompt, style=style, model="flux")
    except Exception:
        pass
    # 3. turbo
    try:
        return await generate_image_pollinations(prompt, style=style, model="turbo")
    except Exception:
        pass
    # 4. Hugging Face
    return await generate_image_hf(prompt, style=style)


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


def recipe_inline_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🖼 Фото блюда", callback_data="draw:dish"),
            InlineKeyboardButton(text="📸 Этапы готовки", callback_data="draw:process"),
        ]
    ])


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


async def animate_progress(msg: Message, base_text: str):
    bars = ["▓░░░░ 20%", "▓▓░░░ 40%", "▓▓▓░░ 60%", "▓▓▓▓░ 80%", "▓▓▓▓▓ 95%"]
    i = 0
    try:
        while True:
            await asyncio.sleep(6)
            await msg.edit_text(f"{base_text}\n[{bars[i]}]")
            i = (i + 1) % len(bars)
    except asyncio.CancelledError:
        pass
    except Exception:
        pass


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
        await message.answer("Что-то плита закапризничала... Попробуй чуть позже 😊")
        return

    db.consume(user_id, source)

    data = extract_json(raw)
    if data:
        answer = format_answer(data)
        if data.get("type") == "recipe":
            save_recipe_context(user_id, data)
    else:
        answer = raw

    if len(answer) > 4000:
        answer = answer[:3990] + "…"

    if source == "daily":
        st = db.get_user_status(user_id, DAILY_LIMIT)
        if st["type"] == "free" and st["daily_used"] >= st["daily_limit"]:
            answer += "\n\nℹ️ Это был последний бесплатный запрос на сегодня. /buy — пополнить."

    # Если это рецепт — добавляем кнопки «Фото блюда» и «Этапы готовки»
    if data and data.get("type") == "recipe":
        await message.answer(answer, reply_markup=recipe_inline_kb())
    else:
        await message.answer(answer, reply_markup=main_menu_kb())


async def process_image_generation(target_message: Message, prompt: str, style: str, caption: str):
    user_id = target_message.from_user.id
    available, source = get_quota_source(user_id)
    if not available:
        await target_message.answer(
            "Лимит на сегодня исчерпан. Загляни в «💎 Купить» или возвращайся завтра 🌙",
            reply_markup=payment_keyboard()
        )
        return

    if style == "process":
        status_text = "📸 Собираю наглядные этапы готовки..."
        default_caption = f"📸 Этапы приготовления: {prompt}\n1) Подготовка → 2) Готовка → 3) Смешивание → 4) Подача"
    else:
        status_text = "🎨 Рисую реалистичную картинку..."
        default_caption = f"🖼 {prompt}"

    status_msg = await target_message.answer(status_text)
    anim_task = asyncio.create_task(animate_progress(status_msg, status_text))

    try:
        image_bytes = await generate_image(prompt, style=style)
        photo = BufferedInputFile(image_bytes, filename="image.jpg")
        await target_message.answer_photo(
            photo=photo,
            caption=caption or default_caption,
            reply_markup=main_menu_kb()
        )
        db.consume(user_id, source)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception:
        await target_message.answer(
            "Картинка сегодня не захотела получаться 😔 Попробуй ещё раз через минуту или опиши чуть иначе."
        )
    finally:
        anim_task.cancel()


async def process_image(message: Message, prompt: str):
    if not prompt:
        await message.answer("Напиши, что нарисовать (например: уютный завтрак с блинами).")
        return
    await process_image_generation(message, prompt, style="dish", caption=f"🖼 {prompt}")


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


@dp.callback_query(F.data.startswith("draw:"))
async def handle_draw_callback(query: CallbackQuery):
    mode = query.data.split(":", 1)[1]  # dish / process
    ctx = load_recipe_context(query.from_user.id)
    await query.answer()

    if not ctx:
        await query.message.answer("Сначала попроси рецепт, а потом нажми кнопку — нарисую по нему 😊")
        return

    dish = ctx.get("dish_name") or "блюдо"
    if mode == "process":
        prompt = ctx.get("process_prompt_en") or dish
        caption = (
            f"📸 Этапы приготовления: {dish}\n"
            "1) Подготовка ингредиентов → 2) Термообработка → 3) Смешивание/специи → 4) Подача"
        )
        await process_image_generation(query.message, prompt, style="process", caption=caption)
    else:
        prompt = ctx.get("image_prompt_en") or dish
        await process_image_generation(query.message, prompt, style="dish", caption=f"🖼 {dish}")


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
        "Я подберу рецепт, посчитаю БЖУ и стоимость, нарисую блюдо и этапы готовки.\n\n"
        "Выбирай кнопку внизу или пиши сообщение 👇\n"
        f"Бесплатно: {DAILY_LIMIT} запросов в день.",
        reply_markup=main_menu_kb()
    )


@dp.message(F.text == "/menu")
async def cmd_menu(message: Message):
    pending_mode.pop(message.from_user.id, None)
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


@dp.message(F.text.startswith("/progress"))
async def handle_progress_cmd(message: Message):
    pending_mode.pop(message.from_user.id, None)
    dish = message.text.replace("/progress", "", 1).strip()
    ctx = load_recipe_context(message.from_user.id)
    if not ctx and not dish:
        await message.answer("Сначала получи рецепт, потом нажми «📸 Этапы готовки» или напиши `/progress название блюда`.")
        return
    prompt = (ctx or {}).get("process_prompt_en") if not dish else dish
    display = (ctx or {}).get("dish_name") if not dish else dish
    caption = (
        f"📸 Этапы приготовления: {display or 'блюдо'}\n"
        "1) Подготовка → 2) Готовка → 3) Смешивание → 4) Подача"
    )
    await process_image_generation(message, prompt or dish, style="process", caption=caption)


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
        "Например: «Курица, рис, морковь — что приготовить?»"
    )


@dp.message(F.text == "🖼 Нарисовать фото")
async def btn_image(message: Message):
    pending_mode[message.from_user.id] = "image"
    await message.answer("Опиши, какую картинку хочешь увидеть 👇 (или нажми /menu для отмены)")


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
        "После рецепта появятся кнопки «🖼 Фото блюда» и «📸 Этапы готовки».\n"
        "🖼 Нарисовать фото — сгенерирует реалистичную картинку по описанию.\n"
        "📊 Узнать БЖУ — точные данные из Open Food Facts.\n"
        "👤 Профиль — остаток лимита и кредитов.\n"
        "💎 Купить — дополнительные запросы или Premium.\n"
        "🔗 Друзья — приглашай друзей и получай +5 запросов."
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
        await message.answer(f"✅ Спасибо за поддержку! Начислено {grant_amount} запросов.")
    elif grant_type == "premium":
        db.add_premium_days(message.from_user.id, grant_amount)
        await message.answer(f"✅ Спасибо! Premium на {grant_amount} дней активирован.")


def looks_like_recipe_request(text: str) -> bool:
    t = text.lower()
    triggers = ["приготов", "рецепт", "сварить", "пожарить", "запечь", "что сделать", "ужин", "обед", "завтрак"]
    return any(w in t for w in triggers)


@dp.message(F.text)
async def handle_text(message: Message):
    user_id = message.from_user.id
    mode = pending_mode.pop(user_id, None)
    text = message.text.strip()

    if text in ("/cancel", "Отмена", "❌ Отмена"):
        await message.answer("Хорошо, вернулись в меню 👇", reply_markup=main_menu_kb())
        return

    if mode == "image":
        # Если вдруг пользователь передумал и написал вопрос про готовку — не рисуем, а отвечаем рецептом
        if text.endswith("?") or looks_like_recipe_request(text):
            await process_recipe(message, text)
        else:
            await process_image(message, text)
    elif mode == "info":
        await process_info(message, text)
    else:
        await process_recipe(message, text)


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
