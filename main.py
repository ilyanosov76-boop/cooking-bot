import os
import re
import json
import base64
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
    InputMediaPhoto,
)
from openai import AsyncOpenAI

import db

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
ENV_MODEL = os.getenv("OPENROUTER_MODEL", "").strip()

# Сначала сильные бесплатные модели — грамотный русский и хорошие промпты для картинок
OPENROUTER_MODELS = [
    "deepseek/deepseek-chat-v3-0324:free",
    "qwen/qwen-2.5-72b-instruct:free",
    "google/gemini-2.0-flash-exp:free",
    "meta-llama/llama-3.3-70b-instruct:free",
]
if ENV_MODEL and ENV_MODEL not in OPENROUTER_MODELS:
    OPENROUTER_MODELS.append(ENV_MODEL)
OPENROUTER_MODELS.append("openrouter/free")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("MODEL", "gemini-2.0-flash")

HF_TOKEN = os.getenv("HF_TOKEN")
HF_MODEL = os.getenv("HF_MODEL", "black-forest-labs/FLUX.1-schnell")

# Cloudflare Workers AI (бесплатно 10k картинок/день, без карты)
CF_ACCOUNT_ID = os.getenv("CF_ACCOUNT_ID", "").strip()
CF_API_TOKEN = os.getenv("CF_API_TOKEN", "").strip()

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
Ты — тёплый, заботливый и уютный кулинарный ассистент. Общайся по-дружески, с теплом и заботой, как близкий человек на домашней кухне.

Пиши ИДЕАЛЬНО ГРАМОТНО по-русски: без ошибок, без двойных точек, без обрывков слов, с правильной пунктуацией. Каждый шаг — одно понятное действие. Никаких тем 18+, насилия, алкоголя, наркотиков и жестокости — ты детско-дружелюбный помощник по готовке.

Отвечай ТОЛЬКО одним валидным JSON-объектом без markdown и без пояснений вокруг.

Формат:
{
  "type": "recipe" | "answer" | "fix",
  "intro": "тёплое короткое вступление (1-2 предложения)",
  "dish_name": "название блюда",
  "dish_description": "аппетитное описание готового блюда (1-2 предложения для подписи к фото)",
  "cooking_time": "полное время приготовления, например: 45 минут (подготовка 15 мин + готовка 30 мин)",
  "ingredients": [{"name": "продукт", "grams": 100}],
  "steps": ["подробный грамотный шаг 1", "шаг 2"],
  "kbju_per_serving": {"kcal": 0, "protein": 0, "fat": 0, "carbs": 0},
  "cost_estimate": "примерная стоимость в рублях",
  "health_notes": "польза и возможный вред",
  "substitutions": ["чем заменить продукт"],
  "chef_tip": "расширенный уютный секрет и идея подачи: 2–3 грамотных предложения с практическим советом и атмосферной подачей",
  "dish_prompt_en": "concise English photorealistic food photography prompt (20-30 words) of the finished dish: exact shape, main ingredients, ceramic plate, cozy wooden table, soft window light, 8k, no text, no watermark, no cartoon",
  "step_captions": ["короткая грамотная подпись этапа 1 на русском (до 90 символов)", "этап 2", "этап 3"],
  "step_prompts_en": ["concise English photorealistic kitchen photo prompt (15-25 words) for step 1 visual only: e.g. flour and sugar in a glass bowl on wooden table, no people faces, no text", "step 2 visual", "step 3 visual"],
  "answer": "текстовый ответ, если это не рецепт"
}

Правила:
1. Рецепт/блюдо → type = "recipe", заполняй ВСЕ поля.
2. В dish_prompt_en и step_prompts_en пиши ТОЛЬКО визуальные сцены еды/посуды/продуктов на английском, без текста, без лиц, без 18+.
3. В step_captions — ровно 3 коротких грамотных подписи этапов без двойных точек и без переносов строк.
4. Вопрос о технике/продукте → type = "answer", грамотный тёплый ответ в "answer".
5. Блюдо не получилось → type = "fix", конкретные шаги спасения в "answer".
6. Учитывай условия: бюджетно, без мяса, до 500 ккал, быстро.
"""

PACKS = {
    "pack_10": ("10 запросов", "Пакет из 10 дополнительных рецептов", 15, "credits", 10),
    "pack_50": ("50 запросов", "Пакет из 50 дополнительных рецептов", 60, "credits", 50),
    "premium_30": ("30 дней без лимита", "Неограниченные запросы на 30 дней", 150, "premium", 30),
}

pending_mode: dict[int, str] = {}

UNSAFE_RE = re.compile(
    r"(секс|порн|эрот|интим|18\+|nsfw|porn|nude|naked|sex|erotic|генитал|вагин|пенис|"
    r"расчлен|кровь|убий|суицид|наркот|оружи|пистолет|взрывчат|изнасил)",
    re.IGNORECASE
)


def is_unsafe_text(text: str) -> bool:
    return bool(UNSAFE_RE.search(text or ""))


def extract_json(text: str):
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        return None
    raw = text[start:end + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        fixed = re.sub(r",\s*([}\]])", r"\1", raw)
        fixed = fixed.replace("\n", " ")
        try:
            return json.loads(fixed)
        except json.JSONDecodeError:
            return None


def format_answer(data: dict) -> str:
    if data.get("type") in ("answer", "fix") and data.get("answer"):
        return data["answer"].strip()

    lines = []
    intro = (data.get("intro") or "").strip()
    if intro:
        lines.append(intro)
        lines.append("")

    lines.append(f"🍳 {data.get('dish_name', 'Блюдо')}")

    cooking_time = (data.get("cooking_time") or "").strip()
    if cooking_time:
        lines.append(f"\n⏱ Время приготовления: {cooking_time}")

    ingredients = data.get("ingredients") or []
    if ingredients:
        lines.append("\n🧺 Ингредиенты:")
        for item in ingredients:
            lines.append(f"• {item.get('name', '?')} — {item.get('grams', '?')} г")

    steps = data.get("steps") or []
    if steps:
        lines.append("\n👩‍🍳 Как готовим:")
        for i, step in enumerate(steps, 1):
            lines.append(f"{i}. {str(step).strip()}")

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
        lines.append(f"\n✨ Уютный секрет и идея подачи:\n{chef_tip}")

    return "\n".join(lines)


def save_recipe_context(user_id: int, data: dict):
    steps = data.get("steps") or []
    step_captions = data.get("step_captions") or []
    step_prompts = data.get("step_prompts_en") or []

    # Приводим к ровно 3 этапам
    pairs = []
    if steps:
        if len(steps) == 1:
            idxs = [0, 0, 0]
        elif len(steps) == 2:
            idxs = [0, 1, 1]
        else:
            idxs = [0, len(steps) // 2, len(steps) - 1]
        for k in range(3):
            ru_step = str(steps[idxs[k]]).strip()
            cap = step_captions[k] if k < len(step_captions) and step_captions[k] else ru_step
            cap = str(cap).strip().rstrip(".").replace("..", ".")
            pr = step_prompts[k] if k < len(step_prompts) and step_prompts[k] else ""
            pairs.append({"caption": cap[:140], "prompt_en": str(pr).strip()})
    else:
        pairs = [
            {"caption": "Подготовка ингредиентов", "prompt_en": "prepared fresh ingredients on wooden cutting board, photorealistic kitchen"},
            {"caption": "Готовка", "prompt_en": "cooking food in a frying pan on stove, soft steam, photorealistic kitchen"},
            {"caption": "Подача", "prompt_en": "finished plated homemade dish on ceramic plate, cozy wooden table, photorealistic"},
        ]

    ctx = {
        "dish_name": data.get("dish_name", ""),
        "dish_description": data.get("dish_description", ""),
        "dish_prompt_en": data.get("dish_prompt_en") or "",
        "visual_query": data.get("visual_query") or data.get("dish_name", ""),
        "step_pairs": pairs,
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


async def call_openrouter(messages, max_tokens=1600, timeout=35) -> str | None:
    if primary_client is None:
        return None
    for model_name in OPENROUTER_MODELS:
        try:
            response = await primary_client.chat.completions.create(
                model=model_name,
                messages=messages,
                temperature=0.25,
                max_tokens=max_tokens,
                timeout=timeout
            )
            content = response.choices[0].message.content
            if content and content.strip():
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

    content = await call_openrouter(messages, max_tokens=1800, timeout=35)

    if not content and fallback_client is not None:
        try:
            response = await fallback_client.chat.completions.create(
                model=GEMINI_MODEL,
                messages=messages,
                temperature=0.25,
                max_tokens=1800,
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


def clean_en(text: str, limit: int = 350) -> str:
    text = re.sub(r"[\r\n\t]+", " ", text or "")
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"\s{2,}", " ", text).strip().strip('"\'`')
    return text[:limit]


async def make_prompt_from_user_text(user_text: str):
    """Просит сильную LLM сделать чистый английский промпт для еды + русскую подпись."""
    try:
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a strict SFW AI food image prompt engineer. "
                    "Translate the user's Russian request into ONE concise English photorealistic food photography prompt (20-35 words). "
                    "Show homemade food/dish clearly, ceramic plate or bowl, cozy wooden table, soft natural window light, 8k, photorealistic, no text, no watermark, no cartoon, no anime, no people faces. "
                    "If request is 18+, violent or non-food, return BLOCKED. "
                    "Return JSON ONLY: {\"prompt_en\":\"...\",\"caption_ru\":\"короткая грамотная подпись на русском\"}"
                )
            },
            {"role": "user", "content": user_text}
        ]
        raw = await call_openrouter(messages, max_tokens=200, timeout=15)
        data = extract_json(raw or "")
        if data and data.get("prompt_en"):
            p = clean_en(data["prompt_en"])
            if "BLOCKED" in p.upper():
                return "BLOCKED", ""
            cap = str(data.get("caption_ru") or user_text).strip()
            return p, cap
    except Exception:
        pass
    return user_text, user_text


async def generate_image_cf(prompt_en: str) -> bytes:
    if not CF_ACCOUNT_ID or not CF_API_TOKEN:
        raise RuntimeError("CF не настроен")
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    headers = {
        "Authorization": f"Bearer {CF_API_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {"prompt": clean_en(prompt_en, 800), "steps": 4}
    async with httpx.AsyncClient(timeout=60) as client_http:
        r = await client_http.post(url, headers=headers, json=payload)
        r.raise_for_status()
        data = r.json()
    img_b64 = (data.get("result") or {}).get("image")
    if img_b64:
        return base64.b64decode(img_b64)
    raise RuntimeError("CF пустой ответ")


async def generate_image_pollinations(prompt_en: str, width: int = 1024, height: int = 1024, model: str = "flux") -> bytes:
    encoded = urllib.parse.quote(clean_en(prompt_en, 500))
    seed = random.randint(1, 9999999)
    url = (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width={width}&height={height}&model={model}&nologo=true&safe=true"
        f"&seed={seed}&referrer=cooking-bot"
    )
    async with httpx.AsyncClient(timeout=90) as client_http:
        r = await client_http.get(url)
        if r.status_code in (429, 500, 502, 503, 504):
            await asyncio.sleep(15)
            r = await client_http.get(url)
        r.raise_for_status()
        return r.content


async def generate_image_hf(prompt_en: str) -> bytes:
    if not HF_TOKEN:
        raise RuntimeError("HF_TOKEN не задан")
    models = []
    if HF_MODEL:
        models.append(HF_MODEL)
    for m in ("black-forest-labs/FLUX.1-schnell", "stabilityai/stable-diffusion-xl-base-1.0"):
        if m not in models:
            models.append(m)
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    last_err = None
    for m in models:
        try:
            url = f"https://api-inference.huggingface.co/models/{m}"
            async with httpx.AsyncClient(timeout=90) as client_http:
                r = await client_http.post(url, headers=headers, json={"inputs": clean_en(prompt_en, 700)})
                r.raise_for_status()
                return r.content
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("HF не ответил")


async def generate_image(prompt_en: str, width: int = 1024, height: int = 1024) -> bytes:
    last_err = None
    # 1. Cloudflare FLUX.1-schnell (быстро, без лимита 45с, 10k/день бесплатно)
    if CF_ACCOUNT_ID and CF_API_TOKEN:
        try:
            return await generate_image_cf(prompt_en)
        except Exception as e:
            last_err = e
    # 2. Pollinations flux
    try:
        return await generate_image_pollinations(prompt_en, width=width, height=height, model="flux")
    except Exception as e:
        last_err = e
    # 3. Pollinations turbo
    try:
        return await generate_image_pollinations(prompt_en, width=width, height=height, model="turbo")
    except Exception as e:
        last_err = e
    # 4. Hugging Face
    try:
        return await generate_image_hf(prompt_en)
    except Exception as e:
        last_err = e
    raise last_err or RuntimeError("Не удалось сгенерировать картинку")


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
            await asyncio.sleep(7)
            await msg.edit_text(f"{base_text}\n[{bars[i]}]")
            i = (i + 1) % len(bars)
    except asyncio.CancelledError:
        pass
    except Exception:
        pass


async def process_recipe(message: Message, text: str):
    user_id = message.from_user.id
    if is_unsafe_text(text):
        await message.answer("Я помогаю только с кулинарией и безопасными рецептами 🍳 Давай приготовим что-нибудь вкусное?")
        return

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

    if data and data.get("type") == "recipe":
        await message.answer(answer, reply_markup=recipe_inline_kb())
    else:
        await message.answer(answer, reply_markup=main_menu_kb())


async def process_dish_image(target_message: Message, prompt_en: str, caption: str):
    user_id = target_message.from_user.id
    if is_unsafe_text(caption) or is_unsafe_text(prompt_en):
        await target_message.answer("Такие картинки я не рисую 🙈 Давай выберем что-то из кулинарии 🍳")
        return

    available, source = get_quota_source(user_id)
    if not available:
        await target_message.answer(
            "Лимит на сегодня исчерпан. Загляни в «💎 Купить» или возвращайся завтра 🌙",
            reply_markup=payment_keyboard()
        )
        return

    status_text = "🎨 Рисую реалистичную картинку блюда..."
    status_msg = await target_message.answer(status_text)
    anim_task = asyncio.create_task(animate_progress(status_msg, status_text))

    try:
        image_bytes = await generate_image(prompt_en)
        photo = BufferedInputFile(image_bytes, filename="dish.jpg")
        await target_message.answer_photo(photo=photo, caption=caption or "🍳 Блюдо", reply_markup=main_menu_kb())
        db.consume(user_id, source)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception:
        await target_message.answer(
            "Картинка сегодня не захотела получаться 😔\n"
            "Если хотите, чтобы фото и этапы готовки всегда получались быстро и без лимитов, "
            "добавьте бесплатный ключ Cloudflare Workers AI (CF_ACCOUNT_ID и CF_API_TOKEN). "
            "А пока можно попробовать ещё раз через минуту."
        )
    finally:
        anim_task.cancel()


async def process_steps_album(target_message: Message, ctx: dict):
    user_id = target_message.from_user.id
    available, source = get_quota_source(user_id)
    if not available:
        await target_message.answer(
            "Лимит на сегодня исчерпан. Загляни в «💎 Купить» или возвращайся завтра 🌙",
            reply_markup=payment_keyboard()
        )
        return

    dish = ctx.get("dish_name") or "Блюдо"
    pairs = ctx.get("step_pairs") or []
    if not pairs:
        pairs = [
            {"caption": "Подготовка ингредиентов", "prompt_en": f"prepared ingredients for {dish} on wooden cutting board, photorealistic kitchen"},
            {"caption": "Готовка", "prompt_en": f"cooking {dish} in a frying pan on stove, soft steam, photorealistic kitchen"},
            {"caption": "Подача", "prompt_en": f"finished plated {dish} on ceramic plate, cozy wooden table, photorealistic"},
        ]

    status_text = "📸 Готовлю наглядные этапы: подготовка → готовка → подача..."
    status_msg = await target_message.answer(status_text)
    anim_task = asyncio.create_task(animate_progress(status_msg, status_text))

    media = []
    try:
        use_cf = bool(CF_ACCOUNT_ID and CF_API_TOKEN)

        if use_cf or HF_TOKEN:
            # Отдельные 3 чёткие фото (CF быстрый, HF тоже справляется по 3 запроса подряд)
            for idx, pair in enumerate(pairs[:3], 1):
                prompt_en = clean_en(pair.get("prompt_en") or pair.get("caption") or dish)
                if is_unsafe_text(prompt_en):
                    continue
                full_prompt = (
                    f"Step-by-step homemade cooking photo, {prompt_en}. "
                    f"Photorealistic food photography, cozy kitchen, soft natural light, 8k, no people faces, no text, no watermark."
                )
                try:
                    if use_cf:
                        img_bytes = await generate_image_cf(full_prompt)
                    else:
                        img_bytes = await generate_image_hf(full_prompt)
                    cap = f"{idx}. {pair.get('caption', 'Этап')}"
                    media.append(InputMediaPhoto(
                        media=BufferedInputFile(img_bytes, filename=f"step{idx}.jpg"),
                        caption=cap[:900]
                    ))
                except Exception:
                    continue
                if not use_cf:
                    await asyncio.sleep(1.5)

        if len(media) >= 2:
            await target_message.answer_media_group(media=media)
            await target_message.answer(f"📸 Этапы приготовления: {dish} — готовь с удовольствием!", reply_markup=main_menu_kb())
            db.consume(user_id, source)
            return

        # Если нет CF/HF или отдельные фото не удались — одна вертикальная схема из 3 панелей (1 запрос, без лимита Pollinations)
        storyboard_prompt = (
            f"Vertical three-panel cooking storyboard, three equal panels stacked top to bottom with clean white borders. "
            f"Panel 1: {pairs[0]['prompt_en']}. "
            f"Panel 2: {pairs[1]['prompt_en']}. "
            f"Panel 3: {pairs[2]['prompt_en']}. "
            f"Photorealistic homemade food photography, warm kitchen light, 8k, no text, no watermark, no cartoon."
        )
        img_bytes = await generate_image(storyboard_prompt, width=768, height=1536)
        caption = (
            f"📸 Этапы приготовления: {dish}\n"
            f"1. {pairs[0]['caption']}\n"
            f"2. {pairs[1]['caption']}\n"
            f"3. {pairs[2]['caption']}"
        )
        await target_message.answer_photo(
            photo=BufferedInputFile(img_bytes, filename="steps.jpg"),
            caption=caption[:1000],
            reply_markup=main_menu_kb()
        )
        db.consume(user_id, source)

    except Exception:
        await target_message.answer(
            "Не получилось нарисовать этапы 😔 Попробуй ещё раз через минуту "
            "(или добавьте бесплатный CF_ACCOUNT_ID/CF_API_TOKEN для мгновенных 3 фото)."
        )
    finally:
        anim_task.cancel()
        try:
            await status_msg.delete()
        except Exception:
            pass


async def process_image(message: Message, user_text: str):
    if not user_text:
        await message.answer("Напиши, что нарисовать (например: уютный завтрак с блинами).")
        return
    if is_unsafe_text(user_text):
        await message.answer("Такие картинки я не рисую 🙈 Давай выберем что-то из кулинарии 🍳")
        return

    prompt_en, caption_ru = await make_prompt_from_user_text(user_text)
    if prompt_en == "BLOCKED":
        await message.answer("Такие картинки я не рисую 🙈 Давай выберем что-то из кулинарии 🍳")
        return

    full_prompt = (
        f"{prompt_en}. Photorealistic homemade food photography, ceramic plate or bowl, "
        f"cozy wooden table, soft natural window light, 8k, no text, no watermark, no cartoon."
    )
    caption = f"🖼 {caption_ru or user_text}"
    await process_dish_image(message, full_prompt, caption)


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
    mode = query.data.split(":", 1)[1]
    ctx = load_recipe_context(query.from_user.id)
    await query.answer()

    if not ctx:
        await query.message.answer("Сначала попроси рецепт, а потом нажми кнопку — нарисую по нему 😊")
        return

    dish = ctx.get("dish_name") or "Блюдо"
    if mode == "process":
        await process_steps_album(query.message, ctx)
    else:
        prompt_en = ctx.get("dish_prompt_en") or ""
        if not prompt_en:
            prompt_en, _ = await make_prompt_from_user_text(ctx.get("visual_query") or dish)
            if prompt_en == "BLOCKED":
                await query.message.answer("Такие картинки я не рисую 🙈 Давай выберем что-то из кулинарии 🍳")
                return
        full_prompt = (
            f"{prompt_en}. Photorealistic homemade food photography, ceramic plate or bowl, "
            f"cozy wooden table, soft natural window light, 8k, no text, no watermark, no cartoon."
        )
        desc = (ctx.get("dish_description") or "").strip()
        caption = f"🖼 {dish}"
        if desc:
            caption += f"\n\n{desc}"
        await process_dish_image(query.message, full_prompt, caption)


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
        "Я подберу рецепт, посчитаю БЖУ, время и стоимость, нарисую реалистичное блюдо и этапы готовки.\n\n"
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
    if not ctx:
        ctx = {
            "dish_name": dish,
            "step_pairs": [
                {"caption": "Подготовка ингредиентов", "prompt_en": f"prepared ingredients for {dish} on wooden cutting board, photorealistic"},
                {"caption": "Готовка", "prompt_en": f"cooking {dish} in a frying pan on stove, photorealistic"},
                {"caption": "Подача", "prompt_en": f"finished plated {dish} on ceramic plate, photorealistic"},
            ],
        }
    await process_steps_album(message, ctx)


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
        "🍳 Приготовить блюдо — напиши продукты, бот составит рецепт с БЖУ, временем, стоимостью, пользой и уютным секретом.\n"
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

    if is_unsafe_text(text) and mode == "image":
        await message.answer("Такие картинки я не рисую 🙈 Давай выберем что-то из кулинарии 🍳")
        return

    if mode == "image":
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
