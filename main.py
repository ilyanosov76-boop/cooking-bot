import os
import re
import io
import json
import base64
import random
import textwrap
import asyncio
import hashlib
import urllib.parse
import httpx
import time
from aiohttp import web
from dotenv import load_dotenv
from PIL import Image, ImageOps, ImageDraw, ImageFont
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

BOT_VERSION = "2026-12-26-v6"

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
ENV_MODEL = os.getenv("OPENROUTER_MODEL", "").strip()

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

WORLD_CUISINES = {
    "italian": ("🇮🇹", "Италия", "паста, пицца, ризотто, равиоли, тирамису"),
    "japanese": ("🇯🇵", "Япония", "суши, роллы, рамен, терияки, мисо-суп, онигири"),
    "georgian": ("🇬🇪", "Грузия", "хинкали, хачапури, лобио, чахохбили, сациви"),
    "mexican": ("🇲🇽", "Мексика", "тако, буррито, кесадилья, гуакамоле, чили кон карне"),
    "french": ("🇫🇷", "Франция", "круассаны, рататуй, киш, луковый суп, крем-брюле"),
    "indian": ("🇮🇳", "Индия", "карри, butter chicken, палак панир, бирьяни, самосы"),
    "chinese": ("🇨🇳", "Китай", "лапша вок, дим-самы, курица гунбао, жареный рис"),
    "thai": ("🇹🇭", "Таиланд", "пад-тай, том-кха, зелёный карри, сом-там, стики-рис"),
    "mediterranean": ("🫒", "Средиземноморье", "хумус, шаурма, греческий салат, паэлья, табуле"),
    "asian": ("🥢", "Паназия", "корейский бибимбап, вьетнамский фо-бо, наси-горенг"),
    "american": ("🍔", "Америка и BBQ", "бургеры, ребрышки BBQ, мак-н-чиз, кобб-салат"),
    "russian": ("🇷🇺", "Россия и СНГ", "борщ, пельмени, сырники, блины, оливье, бефстроганов"),
}

CULINARY_SECRETS = {
    "velvet": (
        "🥩 Бархатирование мяса (метод velvet)",
        "На 300 г мяса (курица/свинина/говядина): 1/2 ч. л. соды, 1 ст. л. крахмала, 1 ст. л. соевого соуса, 1 ст. л. воды или масла.\n"
        "1. Перемешайте и оставьте на 15–20 минут.\n"
        "2. Промойте холодной водой или сразу обжаривайте.\n"
        "Крахмал создаёт «бархатную» плёнку и удерживает сок, сода размягчает волокна, соевый соус даёт умами. Не держите соду дольше 30 минут."
    ),
    "juicy": (
        "🍗 Сочное мясо",
        "• Не солите задолго до жарки — соль тянет сок. Солите за 10–15 минут до или в процессе.\n"
        "• После жарки дайте отдохнуть 5–10 минут под фольгой.\n"
        "• Первые 1–2 минуты — сильный огонь для корочки, потом средний.\n"
        "• Маринад: кефир/йогурт или соевый соус + крахмал (бархатирование)."
    ),
    "dough": (
        "🥟 Пышное тесто и мягкие пирожки",
        "• Дрожжи активируйте в тёплом молоке (35–38 °C) с щепоткой сахара 10 минут.\n"
        "• Тесто должно быть мягким и слегка липнуть к рукам — не забивайте мукой.\n"
        "• Два подъёма: 60–90 минут и 20–30 минут после формовки.\n"
        "• Смажьте яйцом с молоком перед выпечкой, а после — сливочным маслом."
    ),
    "crisp": (
        "🍟 Хрустящая корочка",
        "• Обсушите продукт бумажным полотенцем перед жаркой.\n"
        "• Панировка: мука → яйцо → сухари + 1 ст. л. крахмала для хруста.\n"
        "• Масло 170–180 °C, не кладите много кусочков сразу.\n"
        "• После жарки — на решётку, чтобы пар не размягчил корочку."
    ),
    "rice": (
        "🍚 Рассыпчатый рис",
        "• Промойте рис 5–7 раз до прозрачной воды.\n"
        "• На 1 стакан риса — 1,5–1,7 стакана воды. Не мешайте во время варки.\n"
        "• После варки — полотенце под крышку на 5 минут.\n"
        "• Для плова обжарьте рис в масле 1–2 минуты перед водой."
    ),
    "rescue": (
        "🆘 Спасение блюда",
        "• Пересолили суп: картофелина/рис в марле на 10–15 минут или разбавьте бульоном.\n"
        "• Перекислило: щепотка сахара или соды на кончике ножа.\n"
        "• Подгорело: снимите верхний слой, переложите в новую посуду, добавьте немного воды/бульона.\n"
        "• Жирно: кислинка (лимон/томат) или больше зелени и овощей.\n"
        "• Сухо: соус, сметана, бульон и 2–3 минуты под крышкой."
    ),
    "onion": (
        "🧅 Карамельный лук",
        "Полукольца лука + 1 ст. л. масла, средний огонь, 25–35 минут, помешивать каждые 5 минут. Посолите в начале, в конце — 1 ч. л. сахара и 1 ст. л. бальзамика/воды."
    ),
    "umami": (
        "🍄 Умами и глубина вкуса",
        "Соевый соус, грибы, томатная паста, пармезан, копчёная паприка усиливают вкус. Соевый соус добавляйте в конце. Для мяса: соевый соус + крахмал + чеснок + щепотка соды (бархатирование)."
    ),
}

# Базовые английские названия блюд (для точной генерации)
BASE_DISH_EN = [
    (("сырник",), "fried cottage cheese patties (syrniki)"),
    (("пирож",), "golden baked stuffed yeast buns (pirozhki)"),
    (("блин",), "thin golden crepes (blini)"),
    (("оладь",), "small thick fluffy fritters (oladyi)"),
    (("печен", "cookie"), "homemade cookies"),
    (("пряник",), "glazed gingerbread cookies"),
    (("хлеб", "бухан"), "artisan bread loaf"),
    (("кекс", "маффин"), "muffins"),
    (("капкейк",), "cupcakes"),
    (("вафл",), "crispy waffles"),
    (("торт",), "layered cake slice"),
    (("чизкейк",), "cheesecake slice"),
    (("тирамису",), "tiramisu dessert"),
    (("пельмен",), "small boiled meat dumplings (pelmeni)"),
    (("вареник",), "boiled dumplings (vareniki)"),
    (("хинкали",), "large pleated Georgian dumplings (khinkali)"),
    (("хачапури",), "boat-shaped Georgian cheese bread (khachapuri)"),
    (("чебурек",), "fried meat turnovers (chebureki)"),
    (("беляш",), "fried round meat pies (belyashi)"),
    (("котлет",), "golden pan-fried meat patties (cutlets)"),
    (("драник",), "golden potato pancakes (draniki)"),
    (("картош", "картофел"), "roasted potatoes"),
    (("фри",), "french fries"),
    (("наггетс",), "crispy chicken nuggets"),
    (("бургер",), "juicy beef burger"),
    (("пицц",), "Neapolitan pizza"),
    (("паст", "спагетт"), "pasta"),
    (("лазань",), "baked lasagna"),
    (("равиол",), "ravioli"),
    (("ризотто",), "creamy risotto"),
    (("суши", "ролл"), "sushi maki rolls"),
    (("рамен",), "ramen noodle soup"),
    (("тако",), "mexican tacos"),
    (("буррито",), "burrito wrap"),
    (("шаурм", "шаверм"), "shawarma wrap"),
    (("салат",), "fresh salad"),
    (("борщ",), "red borscht soup"),
    (("суп",), "homemade soup"),
    (("оливье",), "diced Olivier salad"),
    (("винегрет",), "diced vinaigrette beet salad"),
    (("каша", "овсянк"), "porridge bowl"),
    (("плов",), "rice pilaf"),
    (("шашлык",), "grilled meat skewers"),
    (("голубц",), "cabbage rolls in tomato sauce"),
    (("рыб",), "cooked fish dish"),
    (("куриц", "курин"), "chicken dish"),
    (("мяс", "говядин", "свинин"), "meat dish"),
]

# Базовые переводы форм (поддерживается бесконечное расширение через LLM)
SHAPES = [
    (("котик", "кот", "cat"), "cat head", "with two small triangular cat ears, round cat face and tiny cute eyes"),
    (("мишк", "медвед", "bear"), "teddy bear", "with two round bear ears and cute bear face"),
    (("сердечк", "сердц", "heart"), "heart", "with a neat smooth heart outline"),
    (("звезд", "star"), "star", "with a neat five-pointed star silhouette"),
    (("зайчик", "зайц", "кролик", "bunny", "rabbit"), "bunny", "with two long rabbit ears and cute face"),
    (("ежик", "ёжик", "hedgehog"), "hedgehog", "with small pointed spines and cute hedgehog face"),
    (("динозавр", "dino"), "dinosaur", "with recognizable cute dinosaur silhouette"),
    (("машин", "car"), "car", "with recognizable neat car silhouette"),
    (("робот", "robot"), "robot", "with recognizable neat robot silhouette"),
    (("цвет", "flower"), "flower", "with neat flower petals silhouette"),
    (("гриб", "mushroom"), "mushroom", "with neat mushroom silhouette"),
    (("рыбк", "рыба", "fish"), "fish", "with neat fish silhouette and tail"),
    (("лягушк", "frog"), "frog", "with cute frog face silhouette"),
    (("панд", "panda"), "panda", "with cute panda face silhouette"),
    (("лис", "fox"), "fox", "with cute fox face and pointed ears"),
    (("сов", "owl"), "owl", "with round owl eyes and small ears"),
    (("черепах", "turtle"), "turtle", "with neat turtle shell silhouette"),
    (("снеговик", "snowman"), "snowman", "with two round snow balls and tiny hat"),
    (("елочк", "ёлк", "ёлочк", "christmas tree"), "Christmas tree", "with neat Christmas tree silhouette"),
    (("тыкв", "pumpkin"), "pumpkin", "with neat pumpkin ribs and stem"),
    (("серд", "сердечк"), "heart", "with neat smooth heart outline"),
    (("смайл", "улыбк"), "smiley face", "with two round eyes and a smile"),
]

SHAPE_WORDS_RE = re.compile(
    r"(в\s+виде|в\s+форме|форме|как|в\s+виде\s+[а-яa-zё]+|[-–]\s*[а-яa-zё]+)",
    re.IGNORECASE
)

UNSAFE_RE = re.compile(
    r"(секс|порн|эрот|интим|18\+|nsfw|porn|nude|naked|sex|erotic|генитал|вагин|пенис|"
    r"расчлен|кровь|убий|суицид|наркот|оружи|пистолет|взрывчат|изнасил)",
    re.IGNORECASE
)

pending_mode: dict[int, str] = {}
step_img_cache: dict[str, bytes] = {}
POLLINATIONS_LOCK = asyncio.Lock()
LAST_POLLINATIONS_TS = 0.0
LAST_IMAGE_ERROR = ""
LAST_IMAGE_PROMPT = ""


def is_unsafe_text(text: str) -> bool:
    return bool(UNSAFE_RE.search(text or ""))


def get_base_dish_en(text: str) -> str:
    low = (text or "").lower()
    for keys, en in BASE_DISH_EN:
        if any(k in low for k in keys):
            return en
    return ""


def detect_shape_ru(text: str):
    """Ищет форму в запросе: 'сырники в виде котиков', 'пирожки-мишки'."""
    raw = (text or "").strip()
    low = raw.lower()

    m = re.search(r"(.+?)\s+в\s+(?:виде|форме)\s+(.+)", raw, re.IGNORECASE)
    if m:
        return m.group(1).strip(), m.group(2).strip()

    m = re.search(r"(.+?)\s+как\s+(.+)", raw, re.IGNORECASE)
    if m:
        # Только если вторая часть короткая (похожа на фигуру)
        if len(m.group(2).split()) <= 3:
            return m.group(1).strip(), m.group(2).strip()

    for sep in ("-", "–", "—"):
        if sep in raw:
            left, right = raw.split(sep, 1)
            if right.strip() and len(right.strip().split()) <= 3 and get_base_dish_en(left):
                return left.strip(), right.strip()

    return raw, ""


def translate_shape(shape_ru: str):
    if not shape_ru:
        return "", ""
    low = shape_ru.lower()
    for keys, en, details in SHAPES:
        if any(k in low for k in keys):
            return en, details
    return "", ""


def clean_flux_prompt(text: str, max_len: int = 450) -> str:
    t = text or ""
    t = re.sub(r"[\r\n\t]+", " ", t)
    bad = [
        r"\bno\s+text\b", r"\bno\s+watermark\b", r"\bno\s+cartoon\b",
        r"\bno\s+anime\b", r"\bno\s+people\s+faces\b", r"\bno\s+faces\b",
        r"\bno\s+people\b", r"\bwithout\s+text\b", r"\bwithout\s+watermark\b",
        r"\bnegative\s+prompt\b", r"\bblurry\b", r"\bdeformed\b",
        r"\blow\s+quality\b", r"\bugly\b", r"\bnsfw\b", r"\bnude\b", r"\bnaked\b",
        r"\btext,\s*watermark\b", r"\bwatermark\b",
    ]
    for pat in bad:
        t = re.sub(pat, "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s*,\s*,+", ", ", t)
    t = re.sub(r"^\s*,\s*|\s*,\s*$", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t[:max_len]


def extract_json(text: str):
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        return None
    raw = text[start:end + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        fixed = re.sub(r",\s*([}\]])", r"\1", raw)
        fixed = re.sub(r"[\r\n]+", " ", fixed)
        try:
            return json.loads(fixed)
        except json.JSONDecodeError:
            return None


async def call_openrouter(messages, max_tokens=2200, timeout=40) -> str | None:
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


async def translate_ru_to_en(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    if not re.search(r"[А-Яа-яЁё]", text):
        return clean_flux_prompt(text, 220)

    messages = [
        {
            "role": "system",
            "content": (
                "Translate Russian into concise concrete English for an image generator. "
                "Keep exact visible objects, food, shape, utensils, action. "
                "Never use words 'text', 'watermark', 'cartoon', 'anime'. "
                "Return ONLY English phrase up to 20 words."
            )
        },
        {"role": "user", "content": text[:450]}
    ]
    try:
        en = await call_openrouter(messages, max_tokens=90, timeout=14)
        if en and re.search(r"[A-Za-z]", en):
            return clean_flux_prompt(en, 240)
    except Exception:
        pass
    return clean_flux_prompt(text, 240)


async def resolve_shape(shape_ru: str) -> tuple[str, str]:
    en, details = translate_shape(shape_ru)
    if en:
        return en, details
    if not shape_ru:
        return "", ""
    # Любая нестандартная форма: просим LLM перевести и описать
    messages = [
        {
            "role": "system",
            "content": (
                "Translate the Russian shape/figure into short English shape noun and a 10-word visual description. "
                "Return JSON ONLY: {\"shape_en\":\"...\",\"details_en\":\"...\"}"
            )
        },
        {"role": "user", "content": shape_ru[:100]}
    ]
    try:
        raw = await call_openrouter(messages, max_tokens=120, timeout=12)
        data = extract_json(raw or "")
        if data and data.get("shape_en"):
            return str(data["shape_en"]).strip(), str(data.get("details_en") or "").strip()
    except Exception:
        pass
    return clean_flux_prompt(shape_ru, 40), ""


async def build_dish_prompt(user_query: str, dish_name: str = "") -> str:
    global LAST_IMAGE_PROMPT
    combined = f"{dish_name} {user_query}".strip()
    dish_part, shape_ru = detect_shape_ru(combined)
    shape_en, shape_details = await resolve_shape(shape_ru)
    base_en = get_base_dish_en(combined)

    if shape_en:
        if not base_en:
            base_en = await translate_ru_to_en(dish_part or dish_name or user_query)
        extra = f", {shape_details}" if shape_details else ""
        prompt = (
            f"A plate of {shape_en}-shaped {base_en}{extra}, "
            f"clearly recognizable {shape_en} silhouette made of food, neat homemade presentation, "
            f"white ceramic plate, small sour cream bowl, rustic wooden table, soft natural light, "
            f"appetizing realistic food photography"
        )
        LAST_IMAGE_PROMPT = clean_flux_prompt(prompt, 420)
        return LAST_IMAGE_PROMPT

    # Если формы нет — просим LLM сделать точный визуальный промпт
    messages = [
        {
            "role": "system",
            "content": (
                "Create ONE concise English photorealistic food photography prompt (20-35 words) for FLUX. "
                "Describe exact dish shape, thickness, crust/color, texture, plating, ceramic plate, wooden table, natural light. "
                "If dish is syrniki, describe thick flat round golden cottage cheese patties, never stacked pancakes. "
                "Do NOT mention 'text', 'watermark', 'cartoon'. "
                "Return ONLY the prompt text."
            )
        },
        {"role": "user", "content": combined[:400]}
    ]
    try:
        p = await call_openrouter(messages, max_tokens=140, timeout=14)
        if p:
            LAST_IMAGE_PROMPT = clean_flux_prompt(p, 420)
            return LAST_IMAGE_PROMPT
    except Exception:
        pass

    en = await translate_ru_to_en(combined)
    LAST_IMAGE_PROMPT = clean_flux_prompt(
        f"appetizing homemade {en}, neat plating on white ceramic plate, wooden table, soft natural light, realistic food photography",
        420
    )
    return LAST_IMAGE_PROMPT


# ---------- Генерация картинок ----------

def is_cf_ready() -> bool:
    return bool(CF_ACCOUNT_ID and CF_API_TOKEN)


def is_hf_ready() -> bool:
    return bool(HF_TOKEN)


async def generate_image_cf(prompt_en: str) -> bytes:
    global LAST_IMAGE_ERROR
    if not is_cf_ready():
        raise RuntimeError("CF не настроен")
    prompt = clean_flux_prompt(prompt_en, 600)
    headers = {"Authorization": f"Bearer {CF_API_TOKEN}"}

    # 1. FLUX.1-schnell (JSON base64)
    try:
        url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/@cf/black-forest-labs/flux-1-schnell"
        async with httpx.AsyncClient(timeout=60) as client_http:
            r = await client_http.post(url, headers={**headers, "Content-Type": "application/json"}, json={"prompt": prompt, "steps": 4})
        if r.status_code == 200:
            ct = r.headers.get("content-type", "")
            if "application/json" in ct:
                data = r.json()
                img_b64 = (data.get("result") or {}).get("image") or ""
                if img_b64.startswith("data:image"):
                    img_b64 = img_b64.split(",", 1)[-1]
                if img_b64:
                    return base64.b64decode(img_b64)
            else:
                if r.content:
                    return r.content
        else:
            LAST_IMAGE_ERROR = f"CF flux {r.status_code}: {r.text[:200]}"
    except Exception as e:
        LAST_IMAGE_ERROR = f"CF flux err: {e}"

    # 2. SDXL Lightning / SDXL base (binary)
    for model in ("@cf/bytedance/stable-diffusion-xl-lightning", "@cf/stabilityai/stable-diffusion-xl-base-1.0"):
        try:
            url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/{model}"
            async with httpx.AsyncClient(timeout=60) as client_http:
                r = await client_http.post(url, headers={**headers, "Content-Type": "application/json"}, json={"prompt": prompt})
            if r.status_code == 200 and r.content:
                return r.content
            LAST_IMAGE_ERROR = f"CF {model} {r.status_code}: {r.text[:200]}"
        except Exception as e:
            LAST_IMAGE_ERROR = f"CF {model} err: {e}"
    raise RuntimeError(LAST_IMAGE_ERROR or "CF не ответил")


async def generate_image_hf(prompt_en: str) -> bytes:
    global LAST_IMAGE_ERROR
    if not is_hf_ready():
        raise RuntimeError("HF_TOKEN не задан")
    prompt = clean_flux_prompt(prompt_en, 500)
    models = []
    if HF_MODEL:
        models.append(HF_MODEL)
    for m in ("black-forest-labs/FLUX.1-schnell", "stabilityai/stable-diffusion-xl-base-1.0"):
        if m not in models:
            models.append(m)
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    last_err = ""
    for m in models:
        for base in (f"https://router.huggingface.co/hf-inference/models/{m}", f"https://api-inference.huggingface.co/models/{m}"):
            try:
                async with httpx.AsyncClient(timeout=90) as client_http:
                    r = await client_http.post(base, headers=headers, json={"inputs": prompt})
                if r.status_code == 200 and r.content:
                    return r.content
                last_err = f"HF {m} {r.status_code}: {r.text[:180]}"
            except Exception as e:
                last_err = f"HF {m} err: {e}"
    LAST_IMAGE_ERROR = last_err
    raise RuntimeError(last_err or "HF не ответил")


async def generate_image_pollinations(prompt_en: str, width: int = 1024, height: int = 1024, model: str = "flux") -> bytes:
    global LAST_POLLINATIONS_TS, LAST_IMAGE_ERROR
    prompt = clean_flux_prompt(prompt_en, 450)
    async with POLLINATIONS_LOCK:
        now = time.time()
        wait = 8 - (now - LAST_POLLINATIONS_TS)
        if wait > 0:
            await asyncio.sleep(wait)
        encoded = urllib.parse.quote(prompt)
        seed = random.randint(1, 9999999)
        url = (
            f"https://image.pollinations.ai/prompt/{encoded}"
            f"?width={width}&height={height}&model={model}&nologo=true&seed={seed}&referrer=cooking-bot"
        )
        try:
            async with httpx.AsyncClient(timeout=90) as client_http:
                r = await client_http.get(url)
                if r.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(8)
                    r = await client_http.get(url)
            LAST_POLLINATIONS_TS = time.time()
            if r.status_code == 200 and r.content:
                return r.content
            LAST_IMAGE_ERROR = f"Pollinations {r.status_code}: {r.text[:150]}"
            raise RuntimeError(LAST_IMAGE_ERROR)
        except Exception as e:
            LAST_IMAGE_ERROR = f"Pollinations err: {e}"
            raise


async def generate_image_smart(prompt_en: str, width: int = 1024, height: int = 1024) -> bytes:
    global LAST_IMAGE_ERROR
    clean = clean_flux_prompt(prompt_en, 500)
    last_err = None
    if is_cf_ready():
        try:
            return await generate_image_cf(clean)
        except Exception as e:
            last_err = e
    if is_hf_ready():
        try:
            return await generate_image_hf(clean)
        except Exception as e:
            last_err = e
    for model in ("flux", "turbo"):
        try:
            return await generate_image_pollinations(clean, width=width, height=height, model=model)
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError(LAST_IMAGE_ERROR or "Не удалось сгенерировать картинку")


# ---------- Шрифты и анимированная GIF-инструкция ----------

_FONT_CACHE = {}


def _get_font(size: int, bold: bool = True):
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    filenames = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/tmp/DejaVuSans-Bold.ttf" if bold else "/tmp/DejaVuSans.ttf",
    ]
    for p in filenames:
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, size)
                _FONT_CACHE[key] = f
                return f
            except Exception:
                pass
    # Скачиваем шрифт при первом запуске (нужен для русских букв)
    try:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        url = f"https://raw.githubusercontent.com/matplotlib/matplotlib/main/lib/matplotlib/mpl-data/fonts/ttf/{name}"
        r = httpx.get(url, timeout=15)
        if r.status_code == 200:
            local = f"/tmp/{name}"
            with open(local, "wb") as f:
                f.write(r.content)
            font = ImageFont.truetype(local, size)
            _FONT_CACHE[key] = font
            return font
    except Exception:
        pass
    font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def wrap_text(draw, text: str, font, max_width: int, max_lines: int = 3) -> list[str]:
    words = str(text or "").split()
    lines = []
    cur = ""
    for w in words:
        test = (cur + " " + w).strip()
        try:
            bbox = draw.textbbox((0, 0), test, font=font)
            width = bbox[2] - bbox[0]
        except Exception:
            width = len(test) * (font.size * 0.6 if hasattr(font, "size") else 8)
        if width <= max_width or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and words:
        # обрезаем последнюю строку с многоточием при необходимости
        lines[-1] = lines[-1][: max(1, len(lines[-1]) - 1)].rstrip() + "…"
    return lines


def draw_step_frame(img_bytes: bytes, idx: int, total: int, title: str, action: str, cue: str, zoom: float = 1.0, size=(512, 640)) -> Image.Image | None:
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        w, h = im.size
        zw = int(w / zoom)
        zh = int(h / zoom)
        x0 = (w - zw) // 2
        y0 = (h - zh) // 2
        im = im.crop((x0, y0, x0 + zw, y0 + zh))
        im = im.resize(size, Image.LANCZOS)
    except Exception:
        return None

    overlay = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    W, H = size

    # Верхний прогресс-бар
    bar_h = 12
    draw.rectangle([0, 0, W, bar_h], fill=(0, 0, 0, 140))
    fill_w = int(W * (idx + 1) / max(1, total))
    draw.rectangle([0, 0, fill_w, bar_h], fill=(255, 170, 60, 255))

    # Бейдж ШАГ X/N
    font_badge = _get_font(24, bold=True)
    badge_text = f"ШАГ {idx + 1}/{total}"
    bbox = draw.textbbox((0, 0), badge_text, font=font_badge)
    bw = bbox[2] - bbox[0] + 26
    bh = bbox[3] - bbox[1] + 16
    draw.rounded_rectangle([14, 26, 14 + bw, 26 + bh], radius=14, fill=(255, 145, 40, 235))
    draw.text((27, 31), badge_text, font=font_badge, fill=(255, 255, 255, 255))

    # Нижняя плашка с текстом
    panel_top = int(H * 0.58)
    draw.rectangle([0, panel_top, W, H], fill=(0, 0, 0, 195))

    font_title = _get_font(28, bold=True)
    font_text = _get_font(20, bold=False)
    font_tip = _get_font(17, bold=False)

    y = panel_top + 14
    title_lines = wrap_text(draw, title, font_title, W - 32, max_lines=1)
    for line in title_lines:
        draw.text((16, y), line, font=font_title, fill=(255, 225, 170, 255))
        y += 34

    action_lines = wrap_text(draw, action, font_text, W - 32, max_lines=3)
    for line in action_lines:
        draw.text((16, y), line, font=font_text, fill=(255, 255, 255, 255))
        y += 26

    if cue:
        y += 4
        cue_lines = wrap_text(draw, "👀 " + cue, font_tip, W - 32, max_lines=2)
        for line in cue_lines:
            draw.text((16, y), line, font=font_tip, fill=(180, 235, 190, 255))
            y += 22

    return Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB")


def make_title_frame(dish: str, cooking_time: str, difficulty: str, servings: str, size=(512, 640)) -> Image.Image:
    W, H = size
    im = Image.new("RGB", size, (32, 24, 20))
    draw = ImageDraw.Draw(im)
    # Декоративный градиент/круги
    for r, col in ((420, (48, 36, 30)), (320, (64, 46, 38)), (220, (82, 58, 44))):
        draw.ellipse([W // 2 - r // 2, H // 2 - r // 2, W // 2 + r // 2, H // 2 + r // 2], fill=col)

    font_h = _get_font(34, bold=True)
    font_m = _get_font(22, bold=False)
    font_s = _get_font(19, bold=False)

    y = 90
    draw.text((36, y), "🎬 ГИФ-ИНСТРУКЦИЯ", font=font_m, fill=(255, 180, 90))
    y += 60
    for line in wrap_text(draw, dish, font_h, W - 72, max_lines=3):
        draw.text((36, y), line, font=font_h, fill=(255, 255, 255))
        y += 44
    y += 30
    if cooking_time:
        draw.text((36, y), f"⏱ {cooking_time}", font=font_s, fill=(230, 230, 230))
        y += 30
    if difficulty:
        draw.text((36, y), f"🎯 Сложность: {difficulty}", font=font_s, fill=(230, 230, 230))
        y += 30
    if servings:
        draw.text((36, y), f"🥣 {servings}", font=font_s, fill=(230, 230, 230))
        y += 30
    draw.text((36, H - 60), "Смотрим этапы приготовления 👉", font=font_m, fill=(255, 190, 100))
    return im


def make_final_frame(dish_img_bytes: bytes, dish: str, size=(512, 640)) -> Image.Image:
    im = draw_step_frame(dish_img_bytes, 0, 1, dish, "Готово! Приятного аппетита 🎉", "", zoom=1.0, size=size)
    if im is None:
        im = Image.new("RGB", size, (32, 24, 20))
    draw = ImageDraw.Draw(im)
    font_h = _get_font(32, bold=True)
    text = "Готово! Приятного аппетита"
    bbox = draw.textbbox((0, 0), text, font=font_h)
    tw = bbox[2] - bbox[0]
    draw.rectangle([0, size[1] // 2 - 40, size[0], size[1] // 2 + 40], fill=(0, 0, 0))
    draw.text(((size[0] - tw) // 2, size[1] // 2 - 20), text, font=font_h, fill=(255, 220, 120))
    return im


def save_animated_gif(frames: list[Image.Image], duration: int = 350) -> bytes | None:
    if not frames:
        return None
    # Адаптивная палитра для компактного размера
    pal_frames = []
    for fr in frames:
        pal_frames.append(fr.convert("P", palette=Image.ADAPTIVE, colors=128))
    out = io.BytesIO()
    pal_frames[0].save(
        out,
        format="GIF",
        save_all=True,
        append_images=pal_frames[1:],
        duration=duration,
        loop=0,
        optimize=False,
        disposal=2,
    )
    return out.getvalue()


# ---------- Парсинг/сохранение шагов ----------

def normalize_steps(data: dict):
    raw_steps = data.get("steps") or []
    old_tips = data.get("step_tips") or []
    old_prompts = data.get("step_prompts_en") or []
    out = []
    for i, s in enumerate(raw_steps):
        if isinstance(s, dict):
            title = str(s.get("title") or f"Шаг {i + 1}").strip()
            action = str(s.get("action") or "").strip()
            visual_cue = str(s.get("visual_cue") or "").strip()
            tip = str(s.get("tip") or "").strip()
            image_en = str(s.get("image_en") or "").strip()
        else:
            action = str(s).strip()
            title = f"Шаг {i + 1}"
            visual_cue = ""
            tip = str(old_tips[i]).strip() if i < len(old_tips) else ""
            image_en = str(old_prompts[i]).strip() if i < len(old_prompts) else ""
        if not action:
            continue
        out.append({
            "title": title[:60],
            "action": action,
            "visual_cue": visual_cue,
            "tip": tip,
            "image_en": clean_flux_prompt(image_en, 220) if image_en else "",
        })
    if not out:
        out = [{
            "title": "Приготовление",
            "action": "Приготовьте блюдо по инструкции.",
            "visual_cue": "Готовое блюдо аппетитно подано на стол.",
            "tip": "Пробуйте по вкусу в процессе готовки.",
            "image_en": "homemade food cooking in kitchen, ceramic bowl and wooden table, natural light"
        }]
    return out


def format_recipe_messages(data: dict, steps: list):
    dish = str(data.get("dish_name") or "Блюдо").strip()
    lines = []
    intro = (data.get("intro") or "").strip()
    if intro:
        lines.append(intro)
        lines.append("")
    cuisine = (data.get("cuisine") or "").strip()
    if cuisine:
        lines.append(f"🌍 Кухня: {cuisine}")
    lines.append(f"🍳 {dish}")

    meta = []
    if data.get("cooking_time"):
        meta.append(f"⏱ {data['cooking_time']}")
    if data.get("difficulty"):
        meta.append(f"🎯 Сложность: {data['difficulty']}")
    if data.get("servings"):
        meta.append(f"🥣 {data['servings']}")
    if meta:
        lines.append("\n" + " • ".join(meta))

    ingredients = data.get("ingredients") or []
    if ingredients:
        lines.append("\n🧺 Ингредиенты:")
        for item in ingredients:
            if isinstance(item, dict):
                note = f" ({item.get('note')})" if item.get("note") else ""
                lines.append(f"• {item.get('name', '?')} — {item.get('grams', '?')} г{note}")
            else:
                lines.append(f"• {item}")

    kbju = data.get("kbju_per_serving") or {}
    if kbju:
        lines.append(
            "\n📊 На порцию: "
            f"{kbju.get('kcal', '?')} ккал • Б {kbju.get('protein', '?')} г • "
            f"Ж {kbju.get('fat', '?')} г • У {kbju.get('carbs', '?')} г"
        )
    if data.get("cost_estimate"):
        lines.append(f"💰 Стоимость: {data['cost_estimate']}")
    if data.get("health_notes"):
        lines.append(f"🌿 Польза и нюансы: {data['health_notes']}")

    subs = data.get("substitutions") or []
    if subs:
        lines.append("\n🔄 Замены:")
        for sub in subs:
            lines.append(f"• {sub}")

    chef_tip = (data.get("chef_tip") or "").strip()
    if chef_tip:
        lines.append(f"\n✨ Уютный секрет:\n{chef_tip}")

    part1 = "\n".join(lines).strip()

    step_lines = ["👩‍🍳 Пошаговый план:"]
    for i, st in enumerate(steps, 1):
        step_lines.append(f"\n{i}. {st['title']}")
        step_lines.append(f"👉 {st['action']}")
        if st.get("visual_cue"):
            step_lines.append(f"👀 Должно получиться: {st['visual_cue']}")
        if st.get("tip"):
            step_lines.append(f"💡 {st['tip']}")
    part2 = "\n".join(step_lines).strip()

    if len(part1) + len(part2) + 40 <= 4000:
        return ["\n\n".join([part1, part2])]
    msgs = []
    if len(part1) > 3900:
        part1 = part1[:3890] + "…"
    msgs.append(part1)
    if len(part2) > 3900:
        part2 = part2[:3890] + "…"
    msgs.append(part2)
    return msgs


def save_recipe_context(user_id: int, data: dict, steps: list, query_text: str):
    dish_name = str(data.get("dish_name") or "Блюдо").strip()
    dish_part, shape_ru = detect_shape_ru(query_text or dish_name)
    ctx = {
        "dish_name": dish_name,
        "user_query": query_text or dish_name,
        "dish_part_ru": dish_part,
        "shape_ru": shape_ru,
        "cuisine": data.get("cuisine", ""),
        "dish_description": (data.get("dish_description") or "").strip(),
        "cooking_time": data.get("cooking_time", ""),
        "difficulty": data.get("difficulty", ""),
        "servings": data.get("servings", ""),
        "steps": steps,
        "substitutions": data.get("substitutions") or [],
        "health_notes": data.get("health_notes") or "",
        "chef_tip": data.get("chef_tip") or "",
        "dish_prompt_en": "",
    }
    db.cache_set(f"recipe_ctx:{user_id}", json.dumps(ctx, ensure_ascii=False))


def load_recipe_context(user_id: int):
    raw = db.cache_get(f"recipe_ctx:{user_id}")
    if not raw:
        return None
    try:
        ctx = json.loads(raw)
        if ctx.get("steps") and isinstance(ctx["steps"][0], str):
            ctx["steps"] = normalize_steps({"steps": ctx["steps"]})
        return ctx
    except Exception:
        return None


def save_step_session(user_id: int, session: dict):
    db.cache_set(f"step_session:{user_id}", json.dumps(session, ensure_ascii=False))


def load_step_session(user_id: int):
    raw = db.cache_get(f"step_session:{user_id}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


# ---------- Построение промптов для шагов ----------

def step_stage(st: dict, idx: int, total: int) -> str:
    txt = f"{st.get('title', '')} {st.get('action', '')} {st.get('image_en', '')}".lower()
    if idx == total - 1 or any(w in txt for w in ("подач", "сервир", "украс", "готово")):
        return "serve"
    if any(w in txt for w in ("форм", "леп", "ската", "вырез", "сделай форм", "придай форм", "сформир")):
        return "shape"
    if any(w in txt for w in ("жар", "обжар", "вари", "пек", "выпек", "туш", "фритюр", "сковород")):
        return "cook"
    if any(w in txt for w in ("смеш", "взбей", "замес", "тесто", "соедин", "добав")):
        return "mix"
    if idx == 0 or any(w in txt for w in ("подготов", "нареж", "почист", "разогр", "активир")):
        return "prep"
    return "middle"


async def build_step_prompt_async(ctx: dict, idx: int) -> str:
    global LAST_IMAGE_PROMPT
    dish = ctx.get("dish_name") or "Блюдо"
    query = ctx.get("user_query") or dish
    steps = ctx.get("steps") or []
    st = steps[idx] if idx < len(steps) else {}
    total = len(steps) or 1

    dish_part, shape_ru = detect_shape_ru(query or dish)
    shape_en, shape_details = await resolve_shape(shape_ru)
    base_en = get_base_dish_en(query or dish) or await translate_ru_to_en(dish_part or dish)
    stage = step_stage(st, idx, total)

    # Сначала пробуем literal-перевод конкретного действия шага
    raw_visual = st.get("image_en") or st.get("action") or st.get("title") or dish
    en_action = await translate_ru_to_en(raw_visual)

    if shape_en:
        if stage == "shape":
            prompt = (
                f"Step-by-step cooking photo: shaping white dough into {shape_en}-shaped {base_en} "
                f"({shape_details}), on floured wooden cutting board, neat shaped pieces, kitchen close-up, "
                f"photorealistic food photography, soft natural light"
            )
        elif stage == "serve":
            prompt = (
                f"Finished {shape_en}-shaped {base_en} ({shape_details}) neatly arranged on white ceramic plate, "
                f"sour cream bowl and berries beside, cozy wooden table, soft natural light, realistic food photography"
            )
        elif stage == "cook":
            prompt = (
                f"Cooking {shape_en}-shaped {base_en} ({shape_details}) in a frying pan on stove, "
                f"golden crust, kitchen close-up, realistic food photography, natural light"
            )
        else:
            prompt = (
                f"Preparing ingredients for {shape_en}-shaped {base_en}: {en_action}, "
                f"white cottage cheese dough and flour on wooden cutting board, kitchen close-up, realistic food photography"
            )
    else:
        if stage == "prep":
            prompt = f"Preparing ingredients for {base_en}: {en_action}, wooden cutting board, bowls with ingredients, kitchen close-up, realistic food photography"
        elif stage == "cook":
            prompt = f"Cooking {base_en}: {en_action}, frying pan or pot on stove, steam, kitchen close-up, realistic food photography"
        elif stage == "serve":
            prompt = f"Finished plated {base_en}: {en_action}, white ceramic plate, wooden table, soft natural light, realistic food photography"
        else:
            prompt = f"Cooking step for {base_en}: {en_action}, kitchen close-up, wooden table, realistic food photography"

    LAST_IMAGE_PROMPT = clean_flux_prompt(prompt, 420)
    return LAST_IMAGE_PROMPT


async def get_step_image(user_id: int, ctx: dict, step_idx: int) -> bytes | None:
    prompt = await build_step_prompt_async(ctx, step_idx)
    if not prompt:
        return None
    key = hashlib.sha256(f"{user_id}:{ctx.get('dish_name')}:{step_idx}:{prompt}".encode()).hexdigest()
    if key in step_img_cache:
        return step_img_cache[key]
    try:
        img = await generate_image_smart(prompt)
        if len(step_img_cache) < 80:
            step_img_cache[key] = img
        return img
    except Exception:
        return None


# ---------- Меню и клавиатуры ----------

def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🍳 Рецепт / Блюдо"), KeyboardButton(text="🌍 Кухни мира"), KeyboardButton(text="🧪 Секреты")],
            [KeyboardButton(text="🍳 Мои шаги"), KeyboardButton(text="🎞 Гиф готовки"), KeyboardButton(text="🖼 Нарисовать фото")],
            [KeyboardButton(text="📊 БЖУ продукта"), KeyboardButton(text="👤 Профиль"), KeyboardButton(text="💎 Купить")],
            [KeyboardButton(text="🔗 Друзья"), KeyboardButton(text="❓ Помощь")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Напиши блюдо, продукты или вопрос..."
    )


def cuisines_kb() -> InlineKeyboardMarkup:
    rows = []
    keys = list(WORLD_CUISINES.keys())
    for i in range(0, len(keys), 2):
        row = []
        for k in keys[i:i+2]:
            flag, title, _ = WORLD_CUISINES[k]
            row.append(InlineKeyboardButton(text=f"{flag} {title}", callback_data=f"cuisine:{k}"))
        rows.append(row)
    rows.append([InlineKeyboardButton(text="🎲 Удиви меня любой кухней", callback_data="cuisine:random")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def recipe_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🍳 Готовить по шагам", callback_data="steps:start"),
            InlineKeyboardButton(text="📸 Все этапы по пунктам", callback_data="steps:album"),
        ],
        [
            InlineKeyboardButton(text="🎞 Гиф-инструкция", callback_data="steps:gif"),
            InlineKeyboardButton(text="🖼 Фото блюда", callback_data="draw:dish"),
        ],
        [
            InlineKeyboardButton(text="🎲 Другой вариант", callback_data="draw:redraw"),
            InlineKeyboardButton(text="💡 Секреты и замены", callback_data="tip:show"),
        ],
        [
            InlineKeyboardButton(text="🔄 Другое блюдо", callback_data="new:dish"),
        ],
    ])


def step_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data="step:prev"),
            InlineKeyboardButton(text="✅ Далее", callback_data="step:next"),
        ],
        [
            InlineKeyboardButton(text="🖼 Фото шага", callback_data="step:photo"),
            InlineKeyboardButton(text="📸 Все этапы", callback_data="step:all"),
        ],
        [
            InlineKeyboardButton(text="🎞 Гиф-инструкция", callback_data="steps:gif"),
            InlineKeyboardButton(text="❌ Завершить", callback_data="step:exit"),
        ],
    ])


def after_photo_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🍳 Готовить по шагам", callback_data="steps:start"),
            InlineKeyboardButton(text="📸 Все этапы", callback_data="steps:album"),
        ],
        [
            InlineKeyboardButton(text="🎞 Гиф-инструкция", callback_data="steps:gif"),
            InlineKeyboardButton(text="🎲 Другой вариант", callback_data="draw:redraw"),
        ],
        [
            InlineKeyboardButton(text="💡 Секреты", callback_data="tip:show"),
            InlineKeyboardButton(text="🔄 Другое блюдо", callback_data="new:dish"),
        ],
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


async def send_dish_photo_for_ctx(target_message: Message, ctx: dict, force_new: bool = False):
    dish = ctx.get("dish_name") or "Блюдо"
    query = ctx.get("user_query") or dish
    status_text = "🎨 Рисую реалистичное фото блюда..."
    status_msg = await target_message.answer(status_text)
    anim_task = asyncio.create_task(animate_progress(status_msg, status_text))
    try:
        prompt = await build_dish_prompt(query, dish)
        if force_new:
            prompt = clean_flux_prompt(f"{prompt}, variation {random.randint(1, 9999)}, different angle", 420)
        img_bytes = await generate_image_smart(prompt)
        desc = (ctx.get("dish_description") or "").strip()
        caption = f"🖼 {dish}"
        if desc:
            caption += f"\n\n{desc}"
        if len(caption) > 1000:
            caption = caption[:990] + "…"
        await target_message.answer_photo(
            photo=BufferedInputFile(img_bytes, filename="dish.jpg"),
            caption=caption,
            reply_markup=after_photo_kb()
        )
    except Exception as e:
        await target_message.answer(
            f"Фото блюда не получилось 😔 Причина: {str(e)[:200]}\n"
            "Проверь /diag — там видно, какой сервис картинок активен.",
            reply_markup=recipe_kb()
        )
    finally:
        anim_task.cancel()
        try:
            await status_msg.delete()
        except Exception:
            pass


# ---------- Рецепт ----------

SYSTEM_PROMPT = """
Ты — тёплый, заботливый кулинарный ассистент. Пиши ИДЕАЛЬНО ГРАМОТНО по-русски, без ошибок, без двойных точек и обрывков. Никаких тем 18+, насилия, алкоголя, наркотиков и жестокости.

Ты знаешь КУХНЮ ВСЕГО МИРА и профессиональные техники: бархатирование мяса (сода + крахмал + соевый соус), сочное мясо, спасение блюда, пышное тесто, хрустящая корочка.

Отвечай ТОЛЬКО одним валидным JSON-объектом без markdown.

Формат:
{
  "type": "recipe" | "answer" | "fix",
  "cuisine": "кухня/страна",
  "intro": "тёплое вступление (1-2 предложения)",
  "dish_name": "название блюда на русском (оригинал в скобках)",
  "dish_description": "аппетитное описание готового блюда (1-2 предложения для подписи к фото)",
  "cooking_time": "например: 45 минут (подготовка 15 мин + готовка 30 мин)",
  "difficulty": "Легко | Средне | Сложно",
  "servings": "например: 2 порции",
  "ingredients": [{"name": "продукт", "grams": 100, "note": "по желанию"}],
  "steps": [
    {
      "title": "короткое название шага",
      "action": "подробное понятное действие с граммовками/временем/температурой",
      "visual_cue": "как понять, что шаг сделан правильно",
      "tip": "конкретная подсказка-лайфхак",
      "image_en": "literal English visual scene of ONLY this step: visible objects, ingredients, utensils, action. Max 15 words."
    }
  ],
  "kbju_per_serving": {"kcal": 0, "protein": 0, "fat": 0, "carbs": 0},
  "cost_estimate": "примерная стоимость в рублях",
  "health_notes": "польза и возможный вред",
  "substitutions": ["чем заменить продукт"],
  "chef_tip": "2–3 грамотных предложения: уютный секрет и идея подачи",
  "answer": "текстовый ответ, если это не рецепт"
}

КРИТИЧЕСКИЕ ПРАВИЛА:
1. Блюдо/продукты → type="recipe". Каждый шаг обязан иметь title, action, visual_cue, tip, image_en.
2. Если пользователь просит форму (котики, мишки, сердечки, дракон, машинка и т.п.) — обязательно добавь в steps отдельный шаг(и) формовки этой формы и опиши её в dish_name/actions.
3. Сырники — это «жареные творожные шайбочки/котлетки», НЕ «pancakes». Блины — thin folded crepes. Оладьи — small fluffy fritters.
4. В image_en пиши только конкретные видимые объекты и действия, без слов «no text», «no watermark», «no cartoon».
5. Вопрос о технике/секрете → type="answer".
"""


async def ask_llm(user_id: int, text: str) -> str:
    cache_key = hashlib.sha256(f"{user_id}:{text}".encode()).hexdigest()
    cached = db.cache_get(cache_key)
    if cached:
        return cached
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(db.get_history(user_id, limit=6))
    messages.append({"role": "user", "content": text})
    content = await call_openrouter(messages, max_tokens=2400, timeout=40)
    if not content and fallback_client is not None:
        try:
            response = await fallback_client.chat.completions.create(
                model=GEMINI_MODEL,
                messages=messages,
                temperature=0.2,
                max_tokens=2400,
                timeout=35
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


async def process_recipe(message: Message, text: str, cuisine_title: str | None = None):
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
    effective_text = text
    if cuisine_title:
        effective_text = f"[Кухня: {cuisine_title}] {text}"
    try:
        raw = await ask_llm(user_id, effective_text)
    except Exception:
        await message.answer("Что-то плита закапризничала... Попробуй чуть позже 😊")
        return
    db.consume(user_id, source)
    data = extract_json(raw)
    if data and data.get("type") == "recipe":
        if cuisine_title and not data.get("cuisine"):
            data["cuisine"] = cuisine_title
        steps = normalize_steps(data)
        save_recipe_context(user_id, data, steps, query_text=text)
        messages = format_recipe_messages(data, steps)
        for idx, msg_text in enumerate(messages):
            if idx == len(messages) - 1:
                await message.answer(msg_text, reply_markup=recipe_kb())
            else:
                await message.answer(msg_text)
        ctx = load_recipe_context(user_id)
        if ctx:
            await send_dish_photo_for_ctx(message, ctx)
        return
    if data and data.get("answer"):
        answer = str(data["answer"]).strip()
    elif data:
        steps = normalize_steps(data)
        save_recipe_context(user_id, data, steps, query_text=text)
        msgs = format_recipe_messages(data, steps)
        for msg_text in msgs:
            await message.answer(msg_text, reply_markup=recipe_kb())
        return
    else:
        answer = raw
    if len(answer) > 3900:
        answer = answer[:3890] + "…"
    if source == "daily":
        st = db.get_user_status(user_id, DAILY_LIMIT)
        if st["type"] == "free" and st["daily_used"] >= st["daily_limit"]:
            answer += "\n\nℹ️ Это был последний бесплатный запрос на сегодня. /buy — пополнить."
    await message.answer(answer, reply_markup=main_menu_kb())


# ---------- Пошаговый режим, альбом и GIF ----------

def format_step_text(dish: str, steps: list, idx: int) -> str:
    n = len(steps)
    st = steps[idx]
    lines = [
        f"🍳 {dish}",
        f"Шаг {idx + 1} из {n}",
        "━━━━━━━━━━━━",
        f"📌 {st['title']}",
        f"👉 {st['action']}",
    ]
    if st.get("visual_cue"):
        lines.append(f"👀 Должно получиться: {st['visual_cue']}")
    if st.get("tip"):
        lines.append(f"💡 Совет: {st['tip']}")
    return "\n".join(lines)[:4000]


async def send_step_view(message: Message, session: dict, idx: int | None = None, auto_image: bool = True):
    user_id = message.from_user.id
    steps = session.get("steps") or []
    if not steps:
        await message.answer("Не нашёл шаги рецепта. Попроси рецепт заново 🍳", reply_markup=main_menu_kb())
        return
    n = len(steps)
    if idx is None:
        idx = int(session.get("current", 0))
    idx = max(0, min(idx, n - 1))
    session["current"] = idx
    save_step_session(user_id, session)
    ctx = load_recipe_context(user_id) or session
    dish = session.get("dish_name") or ctx.get("dish_name") or "Блюдо"
    text = format_step_text(dish, steps, idx)
    can_auto_img = auto_image and (is_cf_ready() or is_hf_ready())
    if can_auto_img:
        status = await message.answer(f"📸 Готовлю фото шага {idx + 1}...")
        img = await get_step_image(user_id, ctx, idx)
        try:
            await status.delete()
        except Exception:
            pass
        if img:
            if len(text) <= 950:
                await message.answer_photo(
                    photo=BufferedInputFile(img, filename=f"step{idx + 1}.jpg"),
                    caption=text,
                    reply_markup=step_kb()
                )
            else:
                await message.answer(text, reply_markup=step_kb())
                await message.answer_photo(
                    photo=BufferedInputFile(img, filename=f"step{idx + 1}.jpg"),
                    caption=f"Шаг {idx + 1} из {n}: {steps[idx]['title']}",
                    reply_markup=step_kb()
                )
            return
    await message.answer(text, reply_markup=step_kb())


async def start_steps_for_message(message: Message):
    user_id = message.from_user.id
    ctx = load_recipe_context(user_id)
    if not ctx or not ctx.get("steps"):
        await message.answer(
            "Пока нет активного рецепта. Напиши название блюда или продукты — я составлю рецепт, а потом запустим пошаговую готовку 🍳",
            reply_markup=main_menu_kb()
        )
        return
    session = {
        "dish_name": ctx.get("dish_name", ""),
        "steps": ctx.get("steps") or [],
        "current": 0,
    }
    save_step_session(user_id, session)
    await send_step_view(message, session, idx=0, auto_image=True)


async def process_all_steps_album(target_message: Message, ctx: dict):
    dish = ctx.get("dish_name") or "Блюдо"
    steps = ctx.get("steps") or []
    n = len(steps)
    if n == 0:
        await target_message.answer("Нет шагов для отображения.")
        return
    use_cf = is_cf_ready()
    use_hf = is_hf_ready()
    status_text = f"📸 Рисую все этапы (0/{n})..."
    status_msg = await target_message.answer(status_text)
    sem = asyncio.Semaphore(3 if use_cf else 1)
    done_count = 0

    async def render_one(i: int):
        nonlocal done_count
        async with sem:
            prompt = await build_step_prompt_async(ctx, i)
            try:
                if use_cf:
                    img = await generate_image_cf(prompt)
                elif use_hf:
                    img = await generate_image_hf(prompt)
                else:
                    img = await generate_image_smart(prompt)
            except Exception:
                img = None
            done_count += 1
            try:
                await status_msg.edit_text(f"📸 Рисую все этапы ({done_count}/{n})...")
            except Exception:
                pass
            return i, img

    tasks = [asyncio.create_task(render_one(i)) for i in range(n)]
    results = await asyncio.gather(*tasks)
    results.sort(key=lambda x: x[0])
    try:
        await status_msg.delete()
    except Exception:
        pass
    media_items = []
    for i, img in results:
        if not img:
            continue
        st = steps[i]
        cap_lines = [f"Шаг {i + 1}/{n}. {st['title']}"]
        if st.get("action"):
            cap_lines.append(f"👉 {st['action']}")
        if st.get("visual_cue"):
            cap_lines.append(f"👀 {st['visual_cue']}")
        if st.get("tip"):
            cap_lines.append(f"💡 {st['tip']}")
        cap = "\n".join(cap_lines)
        if len(cap) > 900:
            cap = cap[:890] + "…"
        media_items.append(InputMediaPhoto(
            media=BufferedInputFile(img, filename=f"step{i + 1}.jpg"),
            caption=cap
        ))
    if not media_items:
        await target_message.answer(
            "Не получилось нарисовать этапы 😔 Попробуй нажать «📸 Все этапы» ещё раз через минуту.",
            reply_markup=after_photo_kb()
        )
        return
    for start in range(0, len(media_items), 10):
        chunk = media_items[start:start + 10]
        if len(chunk) == 1:
            await target_message.answer_photo(
                photo=chunk[0].media,
                caption=chunk[0].caption,
                reply_markup=after_photo_kb()
            )
        else:
            await target_message.answer_media_group(media=chunk)
    await target_message.answer(
        f"📸 Готово! Показал {len(media_items)} из {n} этапов.\n"
        f"Нажми «🎞 Гиф-инструкция», чтобы получить анимированную памятку.",
        reply_markup=after_photo_kb()
    )


async def process_steps_gif(target_message: Message, ctx: dict | None = None):
    user_id = target_message.from_user.id
    if ctx is None:
        ctx = load_recipe_context(user_id)
    if not ctx or not ctx.get("steps"):
        await target_message.answer(
            "Сначала попроси рецепт (например: «сырники в виде котиков»), "
            "а потом нажми «🎞 Гиф-инструкция» 🎬",
            reply_markup=main_menu_kb()
        )
        return

    dish = ctx.get("dish_name") or "Блюдо"
    steps = ctx.get("steps") or []
    n = len(steps)

    # Для гиф берём до 5 ключевых шагов (если много шагов)
    if n <= 5:
        idxs = list(range(n))
    else:
        idxs = [0, n // 4, n // 2, (3 * n) // 4, n - 1]
        idxs = sorted(set(idxs))

    status_text = f"🎬 Собираю анимированную GIF-инструкцию (0/{len(idxs)})..."
    status_msg = await target_message.answer(status_text)

    frames = []
    try:
        # Титульный кадр
        title_img = make_title_frame(
            dish,
            ctx.get("cooking_time", ""),
            ctx.get("difficulty", ""),
            ctx.get("servings", "")
        )
        # Дублируем титульный кадр для плавности
        frames.append(title_img)
        frames.append(title_img)

        for pos, idx in enumerate(idxs):
            try:
                await status_msg.edit_text(f"🎬 Рисую кадр {pos + 1}/{len(idxs)}...")
            except Exception:
                pass
            img_bytes = await get_step_image(user_id, ctx, idx)
            if not img_bytes:
                continue
            st = steps[idx]
            title = st.get("title") or f"Этап {pos + 1}"
            action = st.get("action") or ""
            cue = st.get("visual_cue") or ""
            # 2 подкадра с лёгким зумом (эффект движения)
            for zoom in (1.0, 1.05):
                fr = draw_step_frame(img_bytes, idx, n, title, action, cue, zoom=zoom, size=(512, 640))
                if fr:
                    frames.append(fr)

        # Финальный кадр с блюдом
        try:
            dish_prompt = await build_dish_prompt(ctx.get("user_query") or dish, dish)
            dish_img = await generate_image_smart(dish_prompt)
            frames.append(make_final_frame(dish_img, dish, size=(512, 640)))
            frames.append(make_final_frame(dish_img, dish, size=(512, 640)))
        except Exception:
            pass

        try:
            await status_msg.delete()
        except Exception:
            pass

        if len(frames) < 3:
            await target_message.answer(
                "Не удалось собрать достаточно кадров для GIF 😔 Попробуй ещё раз.",
                reply_markup=after_photo_kb()
            )
            return

        gif_bytes = await asyncio.to_thread(save_animated_gif, frames, 380)
        if not gif_bytes:
            await target_message.answer("Не удалось склеить GIF 😔", reply_markup=after_photo_kb())
            return

        await target_message.answer_animation(
            animation=BufferedInputFile(gif_bytes, filename="cooking_steps.gif"),
            caption=(
                f"🎬 Гиф-инструкция: {dish}\n"
                f"Этапы: {len(idxs)} ключевых шагов с подписями и прогресс-баром."
            ),
            reply_markup=after_photo_kb()
        )
    except Exception as e:
        try:
            await status_msg.delete()
        except Exception:
            pass
        await target_message.answer(
            f"Гиф не собралась 😔 Причина: {str(e)[:200]}\n"
            "Проверь, что в requirements.txt есть Pillow>=10.0 и деплой прошёл без ошибок (/diag).",
            reply_markup=after_photo_kb()
        )


# ---------- Свободная картинка ----------

async def process_image(message: Message, user_text: str):
    if not user_text:
        await message.answer("Напиши, что нарисовать (например: «сырники в виде котиков» или «кот в космосе»).")
        return
    if is_unsafe_text(user_text):
        await message.answer("Такие картинки я не рисую 🙈 Давай выберем что-то безопасное 🍳")
        return
    available, source = get_quota_source(message.from_user.id)
    if not available:
        await message.answer("Лимит на сегодня исчерпан. Загляни в «💎 Купить» или возвращайся завтра 🌙", reply_markup=payment_keyboard())
        return

    is_food = bool(get_base_dish_en(user_text)) or bool(detect_shape_ru(user_text)[1]) or any(
        w in user_text.lower() for w in ("еда", "блюдо", "сырник", "пирож", "торт", "печен", "салат", "суп", "пицц", "бургер", "блин", "котлет", "паст")
    )

    status_text = "🎨 Рисую картинку..."
    status_msg = await message.answer(status_text)
    anim_task = asyncio.create_task(animate_progress(status_msg, status_text))
    try:
        if is_food:
            prompt = await build_dish_prompt(user_text)
        else:
            prompt = await translate_ru_to_en(user_text)
            prompt = clean_flux_prompt(
                f"{prompt}, photorealistic, natural light, high detail, sharp focus",
                350
            )
        img_bytes = await generate_image_smart(prompt)
        await message.answer_photo(
            photo=BufferedInputFile(img_bytes, filename="image.jpg"),
            caption=f"🖼 {user_text}",
            reply_markup=main_menu_kb()
        )
        db.consume(message.from_user.id, source)
    except Exception as e:
        await message.answer(
            f"Картинка не получилась 😔 Причина: {str(e)[:200]}\nПроверь /diag.",
            reply_markup=main_menu_kb()
        )
    finally:
        anim_task.cancel()
        try:
            await status_msg.delete()
        except Exception:
            pass


# ---------- OFF / профиль / рефералы ----------

async def lookup_openfoodfacts(query: str):
    url = "https://world.openfoodfacts.org/cgi/search.pl"
    params = {"search_terms": query, "search_simple": 1, "action": "process", "json": 1, "page_size": 1}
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
        await message.answer(f"👑 У тебя Premium: осталось {st['days_left']} дн.\nКредитов: {st['credits']}")
    else:
        left_today = max(0, st["daily_limit"] - st["daily_used"])
        await message.answer(f"📊 Твой профиль:\nСегодня осталось: {left_today} из {st['daily_limit']}.\nКредитов: {st['credits']}")


async def send_ref(message: Message):
    me = await message.bot.me()
    link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    count = db.get_referral_count(message.from_user.id)
    await message.answer(f"🔗 Твоя реферальная ссылка:\n{link}\n\nПриглашено друзей: {count}\nЗа каждого друга — +5 запросов.")


# ---------- Хендлеры кнопок ----------

@dp.message(F.text == "🍳 Рецепт / Блюдо")
async def btn_recipe(message: Message):
    pending_mode[message.from_user.id] = "recipe"
    await message.answer(
        "Напиши любое блюдо или его форму:\n"
        "• «сырники»\n"
        "• «сырники в виде котиков»\n"
        "• «пирожки-мишки»\n"
        "• «пицца в форме сердечка»\n"
        "• или продукты: «курица, рис, морковь»\n\n"
        "Я дам рецепт по пунктам, фото и гиф-инструкцию."
    )


@dp.message(F.text == "🌍 Кухни мира")
async def btn_world_cuisines(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await message.answer("Выбери кухню мира, и я подберу аутентичный рецепт 👇", reply_markup=cuisines_kb())


@dp.message(F.text == "🧪 Секреты")
async def btn_secrets(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await message.answer("Выбери кулинарный секрет 👇", reply_markup=secret_kb())


@dp.message(F.text == "🍳 Мои шаги")
async def btn_my_steps(message: Message):
    pending_mode.pop(message.from_user.id, None)
    session = load_step_session(message.from_user.id)
    if session and session.get("steps"):
        await send_step_view(message, session, auto_image=True)
    else:
        await start_steps_for_message(message)


@dp.message(F.text == "🎞 Гиф готовки")
async def btn_gif_cook(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await process_steps_gif(message)


@dp.message(F.text == "🖼 Нарисовать фото")
async def btn_image(message: Message):
    pending_mode[message.from_user.id] = "image"
    await message.answer(
        "Опиши, что нарисовать 👇\n"
        "Например: «сырники в виде котиков» или «кот в космосе»."
    )


@dp.message(F.text == "📊 БЖУ продукта")
async def btn_info(message: Message):
    pending_mode[message.from_user.id] = "info"
    await message.answer("Напиши название продукта 👇 (например: гречка)")


@dp.message(F.text == "👤 Профиль")
async def btn_status(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await send_status(message)


@dp.message(F.text == "💎 Купить")
async def btn_buy(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await message.answer("Выбери пакет — и готовь с удовольствием! Оплата в звёздах Telegram ⭐", reply_markup=payment_keyboard())


@dp.message(F.text == "🔗 Друзья")
async def btn_ref(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await send_ref(message)


@dp.message(F.text == "❓ Помощь")
async def btn_help(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await message.answer(
        "Как пользоваться ботом:\n\n"
        "🍳 Рецепт / Блюдо — напиши блюдо или форму («сырники в виде котиков»). Придёт рецепт, фото и кнопки.\n"
        "🎞 Гиф-инструкция — анимированная памятка по шагам с русскими подписями.\n"
        "📸 Все этапы — отдельные картинки по пунктам.\n"
        "🍳 Готовить по шагам — пошаговый режим с подсказками.\n"
        "🧪 Секреты — бархатирование мяса, сочное мясо, пышное тесто, хрустящая корочка, спасение блюда.\n"
        "🌍 Кухни мира — 12 кухонь.\n"
        "🖼 Нарисовать фото — любая безопасная картинка.\n"
        "/diag — диагностика: видно ли Pillow, Cloudflare, HF, последняя ошибка."
    )


# ---------- Команды ----------

@dp.message(F.text.startswith("/start"))
async def cmd_start(message: Message):
    pending_mode.pop(message.from_user.id, None)
    parts = message.text.split(maxsplit=1)
    if len(parts) > 1 and parts[1].startswith("ref_"):
        try:
            referrer_id = int(parts[1][4:])
            if db.add_referral(message.from_user.id, referrer_id):
                try:
                    await message.bot.send_message(referrer_id, "🎉 По твоей ссылке пришёл новый гость на кухню! +5 запросов тебе в подарок.")
                except Exception:
                    pass
        except ValueError:
            pass
    await message.answer(
        "Привет! Я твой уютный кулинарный помощник 👨‍🍳✨\n\n"
        "Просто напиши блюдо («сырники в виде котиков», «борщ») или продукты — "
        "я пришлю рецепт по пунктам, фото и гиф-инструкцию.\n\n"
        "Выбирай кнопку внизу или пиши сообщение 👇\n"
        f"Бесплатно: {DAILY_LIMIT} запросов в день.\n"
        f"Версия: {BOT_VERSION}",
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


@dp.message(F.text == "/diag")
async def cmd_diag(message: Message):
    try:
        import PIL
        pil_ver = getattr(PIL, "__version__", "?")
    except Exception:
        pil_ver = "НЕ УСТАНОВЛЕН"
    lines = [
        f"🧪 Диагностика бота",
        f"Версия кода: {BOT_VERSION}",
        f"Pillow: {pil_ver}",
        f"Cloudflare: {'✅ настроен' if is_cf_ready() else '❌ нет CF_ACCOUNT_ID/CF_API_TOKEN'}",
        f"HuggingFace: {'✅ настроен' if is_hf_ready() else '❌ нет HF_TOKEN'}",
        f"Pollinations: используется как резерв",
        f"LLM OpenRouter: {len(OPENROUTER_MODELS)} моделей",
        f"Последняя ошибка картинки: {LAST_IMAGE_ERROR or 'нет'}",
        f"Последний промпт картинки:\n{LAST_IMAGE_PROMPT[:300] or 'пока не было'}",
    ]
    await message.answer("\n".join(lines))


@dp.message(F.text.startswith("/testimg"))
async def cmd_testimg(message: Message):
    q = message.text.replace("/testimg", "", 1).strip() or "сырники в виде котиков"
    prompt = await build_dish_prompt(q, q)
    await message.answer(f"🧪 Тестовый промпт:\n{prompt}")
    try:
        img = await generate_image_smart(prompt)
        await message.answer_photo(
            photo=BufferedInputFile(img, filename="test.jpg"),
            caption=f"🖼 Тест: {q}"
        )
    except Exception as e:
        await message.answer(f"❌ Ошибка генерации: {e}")


@dp.message(F.text.startswith("/image"))
async def handle_image_cmd(message: Message):
    pending_mode.pop(message.from_user.id, None)
    prompt = message.text.replace("/image", "", 1).strip()
    if not prompt:
        pending_mode[message.from_user.id] = "image"
        await message.answer("Напиши, что нарисовать 👇")
        return
    await process_image(message, prompt)


@dp.message(F.text.startswith("/gif") | F.text.startswith("/video"))
async def handle_gif_cmd(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await process_steps_gif(message)


@dp.message(F.text.startswith("/steps"))
async def handle_steps_cmd(message: Message):
    pending_mode.pop(message.from_user.id, None)
    await start_steps_for_message(message)


@dp.message(F.text.startswith("/info"))
async def handle_info_cmd(message: Message):
    pending_mode.pop(message.from_user.id, None)
    query = message.text.replace("/info", "", 1).strip()
    if not query:
        pending_mode[message.from_user.id] = "info"
        await message.answer("Напиши название продукта 👇")
        return
    await process_info(message, query)


# ---------- Инлайн-кнопки ----------

@dp.callback_query(F.data.startswith("secret:"))
async def handle_secret(query: CallbackQuery):
    key = query.data.split(":", 1)[1]
    await query.answer()
    item = CULINARY_SECRETS.get(key)
    if not item:
        await query.message.answer("Секрет не найден.")
        return
    title, text = item
    await query.message.answer(f"{title}\n\n{text}", reply_markup=secret_kb())


@dp.callback_query(F.data.startswith("cuisine:"))
async def handle_cuisine_choice(query: CallbackQuery):
    key = query.data.split(":", 1)[1]
    await query.answer()
    user_id = query.from_user.id
    if key == "random":
        random_key = random.choice(list(WORLD_CUISINES.keys()))
        flag, title, examples = WORLD_CUISINES[random_key]
        pending_mode.pop(user_id, None)
        await query.message.answer(f"🎲 Сегодня у нас {flag} {title}! Придумываю классическое блюдо...")
        await process_recipe(
            query.message,
            f"Придумай одно популярное классическое блюдо кухни {title} ({examples}) с подробным пошаговым рецептом.",
            cuisine_title=title
        )
        return
    if key not in WORLD_CUISINES:
        await query.message.answer("Не знаю такую кухню, попробуй ещё раз.")
        return
    flag, title, examples = WORLD_CUISINES[key]
    pending_mode[user_id] = f"cuisine:{key}"
    await query.message.answer(f"{flag} Отличный выбор — кухня {title}!\nНапример: {examples}.\n\nНапиши продукты, которые есть под рукой, или отправь «удиви меня».")


@dp.callback_query(F.data == "steps:start")
async def cb_steps_start(query: CallbackQuery):
    await query.answer()
    await start_steps_for_message(query.message)


@dp.callback_query(F.data == "steps:album")
async def cb_steps_album(query: CallbackQuery):
    await query.answer()
    ctx = load_recipe_context(query.from_user.id)
    if not ctx:
        await query.message.answer("Сначала попроси рецепт, потом нажму кнопку этапов 😊")
        return
    await process_all_steps_album(query.message, ctx)


@dp.callback_query(F.data == "steps:gif")
async def cb_steps_gif(query: CallbackQuery):
    await query.answer()
    ctx = load_recipe_context(query.from_user.id)
    if not ctx:
        await query.message.answer("Сначала попроси рецепт, потом соберу GIF 😊")
        return
    await process_steps_gif(query.message, ctx)


@dp.callback_query(F.data == "draw:dish")
async def cb_draw_dish(query: CallbackQuery):
    await query.answer()
    ctx = load_recipe_context(query.from_user.id)
    if not ctx:
        await query.message.answer("Сначала попроси рецепт, потом нарисую блюдо 😊")
        return
    await send_dish_photo_for_ctx(query.message, ctx)


@dp.callback_query(F.data == "draw:redraw")
async def cb_draw_redraw(query: CallbackQuery):
    await query.answer()
    ctx = load_recipe_context(query.from_user.id)
    if not ctx:
        await query.message.answer("Сначала попроси рецепт, потом перерисую 😊")
        return
    await send_dish_photo_for_ctx(query.message, ctx, force_new=True)


@dp.callback_query(F.data == "tip:show")
async def cb_tip_show(query: CallbackQuery):
    await query.answer()
    ctx = load_recipe_context(query.from_user.id)
    if not ctx:
        await query.message.answer("Сначала попроси рецепт, и я расскажу секреты и замены 😊")
        return
    lines = []
    chef_tip = (ctx.get("chef_tip") or "").strip()
    if chef_tip:
        lines.append(f"✨ Уютный секрет и идея подачи:\n{chef_tip}")
    subs = ctx.get("substitutions") or []
    if subs:
        lines.append("\n🔄 Замены продуктов:")
        for s in subs:
            lines.append(f"• {s}")
    health = (ctx.get("health_notes") or "").strip()
    if health:
        lines.append(f"\n🌿 Польза и нюансы:\n{health}")
    if not lines:
        lines.append("Пока нет дополнительных заметок к этому рецепту.")
    await query.message.answer("\n".join(lines), reply_markup=after_photo_kb())


@dp.callback_query(F.data == "new:dish")
async def cb_new_dish(query: CallbackQuery):
    await query.answer()
    pending_mode[query.from_user.id] = "recipe"
    await query.message.answer("Напиши название другого блюда или форму (например: «сырники в виде котиков») 👇")


@dp.callback_query(F.data.startswith("step:"))
async def cb_step_actions(query: CallbackQuery):
    action = query.data.split(":", 1)[1]
    await query.answer()
    user_id = query.from_user.id
    session = load_step_session(user_id)
    if not session or not session.get("steps"):
        await query.message.answer("Активная готовка не найдена. Напиши блюдо, чтобы начать рецепт.")
        return
    steps = session.get("steps") or []
    n = len(steps)
    cur = int(session.get("current", 0))
    if action == "next":
        if cur + 1 >= n:
            dish = session.get("dish_name") or "Блюдо"
            session["current"] = n - 1
            save_step_session(user_id, session)
            await query.message.answer(
                f"🎉 Готово! Ты прошёл все {n} шагов блюда «{dish}». Приятного аппетита!",
                reply_markup=after_photo_kb()
            )
            ctx = load_recipe_context(user_id)
            if ctx:
                await send_dish_photo_for_ctx(query.message, ctx)
        else:
            await send_step_view(query.message, session, idx=cur + 1, auto_image=True)
    elif action == "prev":
        await send_step_view(query.message, session, idx=max(0, cur - 1), auto_image=True)
    elif action == "exit":
        await query.message.answer("Хорошо! Если захочешь продолжить — нажми «🍳 Мои шаги» в меню 👇", reply_markup=main_menu_kb())
    elif action == "photo":
        ctx = load_recipe_context(user_id) or session
        status = await query.message.answer(f"📸 Готовлю фото шага {cur + 1}...")
        img = await get_step_image(user_id, ctx, cur)
        try:
            await status.delete()
        except Exception:
            pass
        if img:
            text = format_step_text(session.get("dish_name") or "Блюдо", steps, cur)
            if len(text) <= 950:
                await query.message.answer_photo(
                    photo=BufferedInputFile(img, filename=f"step{cur + 1}.jpg"),
                    caption=text,
                    reply_markup=step_kb()
                )
            else:
                await query.message.answer_photo(
                    photo=BufferedInputFile(img, filename=f"step{cur + 1}.jpg"),
                    caption=f"Шаг {cur + 1} из {n}: {steps[cur]['title']}",
                    reply_markup=step_kb()
                )
        else:
            await query.message.answer("Фото шага не получилось 😔 Попробуй позже.")
    elif action == "all":
        ctx = load_recipe_context(user_id)
        if ctx:
            await process_all_steps_album(query.message, ctx)
        else:
            await query.message.answer("Не нашёл рецепт для этапов.")
    elif action == "recipe":
        ctx = load_recipe_context(user_id)
        if ctx:
            msgs = format_recipe_messages(ctx, steps)
            for msg_text in msgs:
                await query.message.answer(msg_text, reply_markup=recipe_kb())
        else:
            await query.message.answer("Рецепт не найден.")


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
        db.add_credits(message.from_user.id, grant_amount
