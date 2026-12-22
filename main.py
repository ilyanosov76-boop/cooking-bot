import os
import re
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
    InputMediaPhoto,
)
from openai import AsyncOpenAI

import db

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
# Сильные бесплатные модели в приоритете, чтобы не было безграмотности и странных промптов
ENV_MODEL = os.getenv("OPENROUTER_MODEL", "").strip()

# Порядок: сначала сильные модели, потом пользовательская/8B, потом openrouter/free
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
Ты — тёплый, заботливый и уютный кулинарный ассистент. Общайся по-дружески, с теплом и заботой, как близкий человек на домашней кухне. Пиши ИДЕАЛЬНО ГРАМОТНО по-русски: без ошибок, без обрывков слов, без странных сокращений. Никаких тем 18+, насилия, алкоголя, наркотиков и жестокости — ты детско-дружелюбный помощник по готовке.

Отвечай ТОЛЬКО одним валидным JSON-объектом без markdown и без пояснений вокруг.

Формат:
{
  "type": "recipe" | "answer" | "fix",
  "intro": "тёплое короткое вступление (1-2 предложения)",
  "dish_name": "название блюда",
  "dish_description": "аппетитное описание готового блюда (1-2 предложения, для подписи к фото)",
  "cooking_time": "полное время приготовления, например: 45 минут (подготовка 15 мин + готовка 30 мин)",
  "ingredients": [{"name": "продукт", "grams": 100}],
  "steps": ["подробный понятный шаг 1", "шаг 2"],
  "kbju_per_serving": {"kcal": 0, "protein": 0, "fat": 0, "carbs": 0},
  "cost_estimate": "примерная стоимость в рублях",
  "health_notes": "польза и возможный вред",
  "substitutions": ["чем заменить продукт"],
  "chef_tip": "расширенный уютный секрет и идея подачи: 2–3 грамотных предложения с практическим советом и атмосферной подачей",
  "visual_query": "краткое описание на русском, что именно должно быть на фото готового блюда: форма, посуда, ключевые продукты, украшение",
  "step_captions": ["краткое описание этапа 1 на русском", "краткое описание этапа 2", "краткое описание этапа 3"],
  "answer": "текстовый ответ, если это не рецепт"
}

Правила:
1. Рецепт/блюдо из продуктов → type = "recipe", заполняй ВСЕ поля. В visual_query опиши именно готовое блюдо так, чтобы художник понял: например, «румяные дрожжевые пирожки в форме котиков с творожно-яблочной начинкой на керамической тарелке». В step_captions дай 3 коротких описания реальных этапов из steps (подготовка, готовка, подача).
2. Вопрос о технике, продукте, замене → type = "answer", тёплый грамотный ответ в "answer".
3. Блюдо не получилось → type = "fix", в "answer" конкретные шаги спасения.
4. Учитывай условия: бюджетно, без мяса, до 500 ккал, быстро.
5. Пиши на языке пользователя. Если просят что-то не про еду/готовку или 18+ — вежливо откажись и предложи кулинарную тему.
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
        return data["answer"]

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
        lines.append(f"\n✨ Уютный секрет и идея подачи:\n{chef_tip}")

    return "\n".join(lines)


def save_recipe_context(user_id: int, data: dict):
    steps = data.get("steps") or []
    step_captions = data.get("step_captions") or []
    ctx = {
        "dish_name": data.get("dish_name", ""),
        "dish_description": data.get("dish_description", ""),
        "visual_query": data.get("visual_query") or data.get("dish_name", ""),
        "steps": steps,
        "step_captions": step_captions,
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


async def call_openrouter(messages, max_tokens=1400, timeout=30) -> str | None:
    if primary_client is None:
        return None
    for model_name in OPENROUTER_MODELS:
        try:
            response = await primary_client.chat.completions.create(
                model=model_name,
                messages=messages,
                temperature=0.3,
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

    content = await call_openrouter(messages, max_tokens=1600, timeout=35)

    if not content and fallback_client is not None:
        try:
            response = await fallback_client.chat.completions.create(
                model=GEMINI_MODEL,
                messages=messages,
                temperature=0.3,
                max_tokens=1600,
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


def clean_en_text(text: str) -> str:
    text = re.sub(r"[\r\n\t]+", " ", text or "").strip()
    text = re.sub(r"^[\"'`]+|[\"'`]+$", "", text).strip()
    # Убираем возможные пояснения после двоеточия/переноса
    text = re.sub(r"\s{2,}", " ", text)
    return text[:400]


async def translate_ru_to_en(text: str) -> str:
    """Переводит русскую фразу на английский: сначала MyMemory, потом LLM."""
    text = (text or "").strip()
    if not text:
        return ""
    if not re.search(r"[А-Яа-яЁё]", text):
        return clean_en_text(text)

    # 1. Бесплатный MyMemory (без ключа)
    try:
        url = "https://api.mymemory.translated.net/get"
        params = {"q": text[:450], "langpair": "ru|en"}
        async with httpx.AsyncClient(timeout=12) as client_http:
            r = await client_http.get(url, params=params)
            data = r.json()
        translated = (
            (data.get("responseData") or {}).get("translatedText") or ""
        ).strip()
        if translated and "MYMEMORY WARNING" not in translated.upper() and re.search(r"[A-Za-z]", translated):
            return clean_en_text(translated)
    except Exception:
        pass

    # 2. Резерв — быстрый вызов LLM только на перевод
    try:
        messages = [
            {
                "role": "system",
                "content": (
                    "Translate the Russian text into simple, concrete English for an image generator. "
                    "Keep only nouns and actions that describe objects/food. "
                    "Do NOT invent unrelated things. Return ONLY the English translation, no quotes."
                )
            },
            {"role": "user", "content": text}
        ]
        en = await call_openrouter(messages, max_tokens=100, timeout=12)
        if en:
            return clean_en_text(en)
    except Exception:
        pass
    return text


def build_dish_prompt(en_query: str) -> str:
    base = en_query or "homemade food dish"
    return (
        f"{base}. Realistic homemade food photography, appetizing dish on a ceramic plate or bowl, "
        f"cozy wooden kitchen table, soft natural window light, shallow depth of field, "
        f"photorealistic, ultra detailed, 8k, Canon EOS R5 50mm f/2.8, no text, no watermark"
    )


def build_step_prompt(en_action: str) -> str:
    base = en_action or "preparing ingredients in a kitchen bowl"
    return (
        f"Step-by-step cooking photo: {base}. Close-up of ingredients and kitchen utensils on a wooden table, "
        f"realistic homemade cooking, soft natural light, photorealistic, ultra detailed, no people faces, no text, no watermark"
    )


async def generate_image_pollinations(prompt_en: str, model: str = "flux") -> bytes:
    encoded = urllib.parse.quote(prompt_en[:900])
    neg = urllib.parse.quote("nsfw,nude,blood,weapon,cartoon,anime,illustration,3d,render,text,watermark,blurry,deformed")
    seed = random.randint(1, 9999999)
    url = (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width=1024&height=1024&model={model}&nologo=true&seed={seed}"
        f"&negative_prompt={neg}"
    )
    async with httpx.AsyncClient(timeout=90) as client_http:
        r = await client_http.get(url)
        r.raise_for_status()
        return r.content


async def generate_image_hf(prompt_en: str) -> bytes:
    if not HF_TOKEN:
        raise RuntimeError("HF_TOKEN не задан")
    url = f"https://api-inference.huggingface.co/models/{HF_MODEL}"
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    async with httpx.AsyncClient(timeout=90) as client_http:
        r = await client_http.post(url, headers=headers, json={"inputs": prompt_en[:800]})
        r.raise_for_status()
        return r.content


async def generate_image(prompt_en: str) -> bytes:
    last_err = None
    for model in ("flux", "flux-realism"):
        try:
            return await generate_image_pollinations(prompt_en, model=model)
        except Exception as e:
            last_err = e
    try:
        return await generate_image_hf(prompt_en)
    except Exception as e:
        raise last_err or e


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


async def process_dish_image(target_message: Message, ru_visual: str, caption: str):
    user_id = target_message.from_user.id
    if is_unsafe_text(ru_visual):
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
        en_core = await translate_ru_to_en(ru_visual)
        prompt_en = build_dish_prompt(en_core)
        image_bytes = await generate_image(prompt_en)
        photo = BufferedInputFile(image_bytes, filename="dish.jpg")
        await target_message.answer_photo(photo=photo, caption=caption or "🍳 Блюдо", reply_markup=main_menu_kb())
        db.consume(user_id, source)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception:
        await target_message.answer("Картинка сегодня не захотела получаться 😔 Попробуй ещё раз через минуту.")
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
    steps = ctx.get("steps") or []
    step_captions = ctx.get("step_captions") or []

    # Формируем 3 этапа: подготовка, середина, подача
    stage_pairs = []
    if steps:
        if len(steps) == 1:
            stage_pairs = [("Подготовка и готовка", steps[0])]
        elif len(steps) == 2:
            stage_pairs = [("Подготовка", steps[0]), ("Готовка и подача", steps[1])]
        else:
            mid = len(steps) // 2
            stage_pairs = [
                ("Подготовка", steps[0]),
                ("Готовка", steps[mid]),
                ("Подача", steps[-1]),
            ]
    else:
        stage_pairs = [
            ("Подготовка", f"подготовка ингредиентов для блюда {dish}"),
            ("Готовка", f"приготовление блюда {dish} на плите"),
            ("Подача", f"готовое блюдо {dish} на керамической тарелке"),
        ]

    if len(step_captions) >= len(stage_pairs):
        for i in range(len(stage_pairs)):
            if step_captions[i]:
                stage_pairs[i] = (stage_pairs[i][0], step_captions[i] + ". " + stage_pairs[i][1])

    status_text = "📸 Готовлю наглядные этапы: подготовка → готовка → подача..."
    status_msg = await target_message.answer(status_text)
    anim_task = asyncio.create_task(animate_progress(status_msg, status_text))

    media = []
    try:
        for idx, (title, ru_text) in enumerate(stage_pairs[:3], 1):
            if is_unsafe_text(ru_text):
                continue
            en_action = await translate_ru_to_en(ru_text[:350])
            prompt_en = build_step_prompt(en_action)
            cap = f"{idx}. {title} — {ru_text}"
            if len(cap) > 900:
                cap = cap[:900] + "…"
            try:
                img_bytes = await generate_image(prompt_en)
                media.append(InputMediaPhoto(media=BufferedInputFile(img_bytes, filename=f"step{idx}.jpg"), caption=cap))
            except Exception:
                continue
            await asyncio.sleep(2)

        if not media:
            await target_message.answer("Не получилось нарисовать этапы 😔 Попробуй ещё раз через минуту.")
            return

        if len(media) == 1:
            await target_message.answer_photo(photo=media[0].media, caption=media[0].caption, reply_markup=main_menu_kb())
        else:
            await target_message.answer_media_group(media=media)
            await target_message.answer(f"📸 Этапы приготовления: {dish} — готовь с удовольствием!", reply_markup=main_menu_kb())

        db.consume(user_id, source)
        try:
            await status_msg.delete()
        except Exception:
            pass
    finally:
        anim_task.cancel()


async def process_image(message: Message, prompt_ru: str):
    if not prompt_ru:
        await message.answer("Напиши, что нарисовать (например: уютный завтрак с блинами).")
        return
    await process_dish_image(message, prompt_ru, caption=f"🖼 {prompt_ru}")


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
        ru_visual = ctx.get("visual_query") or dish
        desc = (ctx.get("dish_description") or "").strip()
        caption = f"🖼 {dish}"
        if desc:
            caption += f"\n\n{desc}"
        await process_dish_image(query.message, ru_visual, caption=caption)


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
            "steps": [
                f"Подготовка ингредиентов для блюда {dish}",
                f"Приготовление блюда {dish}",
                f"Подача блюда {dish} на керамической тарелке",
            ],
            "step_captions": [],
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
        "После рецепта появятся кнопки «🖼 Фото блюда» и «📸 Этапы готовки» (3 реалистичные картинки с подписями).\n"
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
