import os
import re
import io
import json
import base64
import random
import asyncio
import hashlib
import urllib.parse
import httpx
import time
from aiohttp import web
from dotenv import load_dotenv
from PIL import Image, ImageOps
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

# Проверенные кулинарные секреты
CULINARY_SECRETS = {
    "velvet": (
        "🥩 Бархатирование мяса (метод velvet)",
        "Для курицы, свинины или говядины перед жаркой:\n"
        "1. На 300 г мяса — 1/2 ч. л. соды, 1 ст. л. крахмала (кукурузного), 1 ст. л. соевого соуса и 1 ст. л. воды/масла.\n"
        "2. Перемешайте и оставьте на 15–20 минут.\n"
        "3. Промойте мясо холодной водой (если соды много) или сразу обжаривайте — крахмал создаст «бархатную» плёнку, мясо останется сочным.\n"
        "Соевый соус даёт умами и соль, крахмал удерживает влагу, сода размягчает волокна. Не передерживайте соду дольше 30 минут."
    ),
    "juicy": (
        "🍗 Как сделать мясо сочным",
        "• Не солите мясо задолго до жарки — соль вытягивает сок. Солите за 10–15 минут до или уже в процессе.\n"
        "• Дайте мясу отдохнуть 5–10 минут после жарки под фольгой — соки распределятся обратно.\n"
        "• Обжаривайте на сильном огне первые 1–2 минуты, чтобы «запечатать» корочку, затем убавляйте.\n"
        "• Для маринада используйте кисломолочные продукты (кефир/йогурт) или соевый соус + крахмал."
    ),
    "dough": (
        "🥟 Пышное тесто и мягкие пирожки",
        "• Дрожжи активируйте в тёплом молоке (35–38 °C) с щепоткой сахара 10 минут до шапки.\n"
        "• Не переборщите с мукой: тесто должно быть мягким, слегка липнуть к рукам. Добавляйте муку по 1 ст. л.\n"
        "• Дайте тесту подойти дважды: первый раз 60–90 минут, после формовки — 20–30 минут.\n"
        "• Смазывайте пирожки яйцом с молоком перед выпечкой для румяной корочки, а после — сливочным маслом для мягкости."
    ),
    "crisp": (
        "🍟 Хрустящая корочка",
        "• Обсушите продукт бумажным полотенцем перед жаркой — вода мешает корочке.\n"
        "• Панировка: мука → яйцо → сухари. Для хруста добавьте в сухари 1 ст. л. крахмала.\n"
        "• Жарьте в хорошо разогретом масле (170–180 °C), не кладите сразу много кусочков.\n"
        "• После жарки выложите на решётку, а не на тарелку, чтобы пар не размягчил корочку."
    ),
    "rice": (
        "🍚 Рассыпчатый рис",
        "• Промойте рис 5–7 раз до прозрачной воды — уйдёт лишний крахмал.\n"
        "• На 1 стакан риса — 1,5–1,7 стакана воды (для длиннозёрного). Не перемешивайте во время варки.\n"
        "• После варки снимите крышку, накройте полотенцем на 5 минут — уйдёт лишний пар.\n"
        "• Для плова обжаривайте рис в масле 1–2 минуты перед добавлением воды."
    ),
    "rescue": (
        "🆘 Спасение блюда",
        "• Пересолили суп: добавьте картофелину/рис в марле на 10–15 минут или разбавьте водой/бульоном.\n"
        "• Перекислило: щепотка сахара или соды на кончике ножа.\n"
        "• Подгорело: снимите верхний слой, переложите в новую посуду, добавьте немного воды/бульона и специй.\n"
        "• Жирно: добавьте кислинку (лимон, томат) или подайте с зеленью и овощами.\n"
        "• Сухо: соус, сметана, немного бульона и 2–3 минуты под крышкой."
    ),
    "onion": (
        "🧅 Карамелизация лука",
        "Нарежьте лук полукольцами, разогрейте 1 ст. л. масла на среднем огне. Жарьте 25–35 минут, помешивая каждые 5 минут. "
        "Посолите в начале — соль помогает вытянуть влагу. В конце добавьте 1 ч. л. сахара и 1 ст. л. бальзамика/воды, чтобы получить глубокий карамельный вкус."
    ),
    "umami": (
        "🍄 Умами и глубина вкуса",
        "Соевый соус, грибы, томатная паста, пармезан, анчоусы и копчёная паприка усиливают вкус. "
        "Добавляйте соевый соус в конце — он даёт соль и умами. Для мяса используйте маринад: соевый соус + крахмал + чеснок + щепотка соды (бархатирование)."
    ),
}


def secret_kb() -> InlineKeyboardMarkup:
    items = [
        ("🥩 Бархатирование", "velvet"),
        ("🍗 Сочное мясо", "juicy"),
        ("🥟 Пышное тесто", "dough"),
        ("🍟 Хрустящая корочка", "crisp"),
        ("🍚 Рассыпчатый рис", "rice"),
        ("🆘 Спасти блюдо", "rescue"),
        ("🧅 Карамельный лук", "onion"),
        ("🍄 Умами", "umami"),
    ]
    rows = []
    for i in range(0, len(items), 2):
        row = []
        for title, key in items[i:i+2]:
            row.append(InlineKeyboardButton(text=title, callback_data=f"secret:{key}"))
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


SYSTEM_PROMPT = """
Ты — тёплый, заботливый и уютный кулинарный ассистент. Общайся по-дружески, с теплом и заботой.

Пиши ИДЕАЛЬНО ГРАМОТНО по-русски: без ошибок, без двойных точек, без обрывков слов, с правильной пунктуацией. Никаких тем 18+, насилия, алкоголя, наркотиков и жестокости.

Ты отлично знаешь КУХНЮ ВСЕГО МИРА и профессиональные техники: бархатирование мяса (сода + крахмал + соевый соус/масло), как сделать мясо сочным, как спасти пересоленное/подгоревшее блюдо, как сделать тесто пышным, как получить хрустящую корочку.

Отвечай ТОЛЬКО одним валидным JSON-объектом без markdown и без пояснений вокруг.

Формат:
{
  "type": "recipe" | "answer" | "fix",
  "cuisine": "название кухни или страны",
  "intro": "тёплое короткое вступление (1-2 предложения)",
  "dish_name": "название блюда на русском (и в скобках оригинальное, если есть)",
  "dish_description": "аппетитное описание готового блюда (1-2 предложения для подписи к фото)",
  "cooking_time": "например: 45 минут (подготовка 15 мин + готовка 30 мин)",
  "difficulty": "Легко | Средне | Сложно",
  "servings": "например: 2 порции",
  "ingredients": [{"name": "продукт", "grams": 100, "note": "по желанию"}],
  "steps": [
    {
      "title": "короткое название шага (2-4 слова)",
      "action": "подробное понятное действие с граммовками/временем/температурой",
      "visual_cue": "как понять, что шаг сделан правильно (цвет, текстура, запах, консистенция)",
      "tip": "конкретная подсказка-лайфхак именно для этого шага",
      "image_en": "literal English visual scene of ONLY this exact step: visible objects, ingredients, utensils, action. Max 15 words. Example: 'white flour and sugar in a glass mixing bowl on wooden table with whisk'. Never write negative words like 'no text' or 'no watermark'."
    }
  ],
  "kbju_per_serving": {"kcal": 0, "protein": 0, "fat": 0, "carbs": 0},
  "cost_estimate": "примерная стоимость в рублях",
  "health_notes": "польза и возможный вред",
  "substitutions": ["чем заменить продукт"],
  "chef_tip": "расширенный уютный секрет и идея подачи: 2–3 грамотных предложения",
  "dish_prompt_en": "literal English visual description of the FINAL dish: exact shape, thickness, color, texture, plating. Max 25 words. No negative words. If the dish has a special shape (cat, heart, etc.), describe it clearly: 'cat-shaped buns with two triangular ears and round face, golden crust, neat arrangement on baking tray'.",
  "answer": "текстовый ответ, если это не рецепт"
}

КРИТИЧЕСКИЕ ПРАВИЛА:
1. Если просят блюдо/продукты — type="recipe". Шагов делай достаточно для новичка (обычно 5-10). Каждый шаг ОБЯЗАТЕЛЬНО содержит title, action, visual_cue, tip, image_en.
2. Если в запросе есть форма/фигурка (котик, мишка, сердечко, звёздочка) — обязательно опиши её в dish_prompt_en и в image_en первого/финального шага: «cat-shaped buns with two triangular ears, round face, cute eyes, golden baked crust, neatly arranged on baking tray».
3. Сырники — это «thick round golden-brown fried cottage cheese patties lying flat on plate with sour cream and berry jam», НЕ «pancakes». Блины — thin folded crepes. Оладьи — small thick fluffy fritters.
4. В dish_prompt_en и image_en пиши только положительные визуальные описания, без слов «no text», «no watermark», «no cartoon» — они заставляют модель рисовать это.
5. Если спрашивают секрет/технику (бархатирование, сочное мясо и т.п.) — type="answer", дай точный проверенный ответ.
"""

PACKS = {
    "pack_10": ("10 запросов", "Пакет из 10 дополнительных рецептов", 15, "credits", 10),
    "pack_50": ("50 запросов", "Пакет из 50 дополнительных рецептов", 60, "credits", 50),
    "premium_30": ("30 дней без лимита", "Неограниченные запросы на 30 дней", 150, "premium", 30),
}

pending_mode: dict[int, str] = {}
step_img_cache: dict[str, bytes] = {}
POLLINATIONS_LOCK = asyncio.Lock()
LAST_POLLINATIONS_TS = 0.0

UNSAFE_RE = re.compile(
    r"(секс|порн|эрот|интим|18\+|nsfw|porn|nude|naked|sex|erotic|генитал|вагин|пенис|"
    r"расчлен|кровь|убий|суицид|наркот|оружи|пистолет|взрывчат|изнасил)",
    re.IGNORECASE
)

DISH_VISUAL_HINTS = {
    "сырник": "three thick round golden-brown fried cottage cheese patties, neatly shaped, smooth surface, evenly sized, lying flat on white ceramic plate with small bowl of sour cream and berry jam, professional food styling, rustic wooden table, natural light, food photography",
    "оладь": "small thick fluffy golden fritters piled in a low neat mound on ceramic plate with sour cream and honey, professional food styling, natural light, food photography",
    "блин": "thin golden crepes folded into neat triangles on ceramic plate with melting butter, bowl of sour cream nearby, professional food styling, natural light, food photography",
    "винегрет": "glass bowl of colorful diced beetroot, potato, carrot, green peas and pickles salad, neatly mixed, garnished with dill, professional food styling, natural light, food photography",
    "оливье": "glass bowl of neatly diced potato, carrot, green peas, pickles, boiled eggs and sausage salad with mayonnaise, garnished with dill, professional food styling, natural light, food photography",
    "борщ": "white ceramic bowl of deep red beet soup with white sour cream swirl and fresh dill, rye bread slice beside, professional food styling, natural light, food photography",
    "пельмен": "white ceramic plate of small neat boiled dumplings glazed with butter, bowl of sour cream and fresh dill, professional food styling, natural light, food photography",
    "хинкали": "ceramic plate of large neat Georgian pleated dumplings with twisted tops, dusted with black pepper, professional food styling, natural light, food photography",
    "хачапури": "golden boat-shaped bread filled with melted white cheese, raw egg yolk and butter pat in center, neat professional food styling, natural light, food photography",
    "котлет": "three oval golden-brown pan-fried meat patties, neat and evenly shaped, on white plate with mashed potatoes and dill, professional food styling, natural light, food photography",
    "карбонара": "white ceramic plate of long spaghetti coated in creamy yellow egg sauce with crispy pancetta pieces, grated cheese and black pepper, neat professional food styling, natural light, food photography",
    "пицц": "round Neapolitan pizza with thin crispy crust, charred puffy edges, melted mozzarella, red tomato sauce and fresh basil leaves on wooden board, professional food styling, natural light, food photography",
    "суши": "dark ceramic plate of neatly arranged sliced maki rolls with rice, nori, salmon, avocado, pickled ginger and wasabi, professional food styling, natural light, food photography",
    "рамен": "dark ceramic bowl of ramen noodle soup with rich broth, soft-boiled egg halves, sliced pork, green onion and nori sheet, steam rising, professional food styling, natural light, food photography",
    "тако": "three folded corn tortillas filled with grilled meat, diced onion, cilantro and lime wedges on wooden board, neat professional food styling, natural light, food photography",
    "шакшук": "cast-iron skillet with rich red tomato pepper sauce and neat poached eggs, sprinkled with parsley and feta, crusty bread beside, professional food styling, natural light, food photography",
    "карри": "deep ceramic bowl of golden-orange creamy curry with chicken pieces, cilantro garnish, side of white basmati rice, neat professional food styling, natural light, food photography",
    "паэль": "wide shallow pan of yellow saffron rice with shrimp, mussels, calamari rings and lemon wedges, neat professional food styling, rustic table, natural light, food photography",
    "круассан": "flaky golden crescent-shaped croissants on ceramic plate dusted with powdered sugar, cup of coffee beside, professional food styling, natural light, food photography",
    "фо-бо": "ceramic bowl of Vietnamese pho with clear beef broth, flat rice noodles, thin beef slices, bean sprouts, basil and lime, steam rising, neat professional food styling, natural light, food photography",
}

TERM_FIXES = {
    "сырник": [("stack of pancakes", "flat round cottage cheese patties"), ("pancakes", "flat round cottage cheese patties"), ("pancake", "flat round cottage cheese patty")],
    "блин": [("pancakes", "thin folded crepes"), ("pancake", "thin folded crepe")],
    "оладь": [("pancakes", "small thick fluffy fritters"), ("pancake", "small thick fluffy fritter")],
    "пельмен": [("ravioli", "small boiled dumplings")],
}


def get_dish_hint(dish_name: str):
    low = (dish_name or "").lower()
    for key, val in DISH_VISUAL_HINTS.items():
        if key in low:
            return val
    return None


def fix_culinary_terms(prompt_en: str, dish_name: str) -> str:
    low = (dish_name or "").lower()
    res = prompt_en or ""
    for key, rules in TERM_FIXES.items():
        if key in low:
            for old, new in rules:
                res = re.sub(re.escape(old), new, res, flags=re.IGNORECASE)
            break
    return res


def shape_boost(prompt_en: str, dish_name: str) -> str:
    low = (dish_name or "").lower()
    shape_words = ["котик", "кот", "мишка", "медвед", "сердечк", "сердце", "звезд", "фигурк", "в виде", "форме"]
    extra = ""
    if any(w in low for w in shape_words):
        if "котик" in low or "кот" in low:
            extra = "cat-shaped buns with two triangular ears, round face, cute eyes, golden baked crust, neatly arranged on baking tray"
        elif "мишка" in low or "медвед" in low:
            extra = "bear-shaped buns with two round ears, cute face, golden baked crust, neatly arranged on baking tray"
        elif "серд" in low:
            extra = "heart-shaped buns with neat smooth edges, golden baked crust, neatly arranged on baking tray"
        else:
            extra = "shaped buns with clear recognizable silhouette, neat professional bakery styling"
    if extra:
        return f"{prompt_en}, {extra}, neat arrangement, professional food styling"
    return prompt_en


def clean_flux_prompt(text: str, max_len: int = 420) -> str:
    t = text or ""
    t = re.sub(r"[\r\n\t]+", " ", t)
    bad = [
        r"\bno\s+text\b", r"\bno\s+watermark\b", r"\bno\s+cartoon\b",
        r"\bno\s+anime\b", r"\bno\s+people\s+faces\b", r"\bno\s+faces\b",
        r"\bno\s+people\b", r"\bwithout\s+text\b", r"\bwithout\s+watermark\b",
        r"\bnegative\s+prompt\b", r"\bblurry\b", r"\bdeformed\b",
        r"\blow\s+quality\b", r"\bugly\b", r"\bnsfw\b", r"\bnude\b", r"\bnaked\b",
    ]
    for pat in bad:
        t = re.sub(pat, "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s*,\s*,+", ", ", t)
    t = re.sub(r"^\s*,\s*|\s*,\s*$", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t[:max_len]


def is_unsafe_text(text: str) -> bool:
    return bool(UNSAFE_RE.search(text or ""))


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
            "visual_cue": "Готовое блюдо выглядит аппетитно и подано на стол.",
            "tip": "Пробуйте по вкусу в процессе готовки.",
            "image_en": "homemade food cooking in kitchen, ceramic bowl and wooden table, natural light, food photography"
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


def save_recipe_context(user_id: int, data: dict, steps: list):
    dish_name = str(data.get("dish_name") or "").strip()
    hint = get_dish_hint(dish_name)
    dish_prompt = clean_flux_prompt(data.get("dish_prompt_en") or "", 300)
    if hint:
        dish_prompt = hint
    dish_prompt = fix_culinary_terms(dish_prompt, dish_name)
    dish_prompt = shape_boost(dish_prompt, dish_name)
    if not dish_prompt:
        dish_prompt = f"appetizing homemade {dish_name}, ceramic plate, wooden table, natural light, professional food styling"
    ctx = {
        "dish_name": dish_name,
        "cuisine": data.get("cuisine", ""),
        "dish_description": (data.get("dish_description") or "").strip(),
        "dish_prompt_en": dish_prompt,
        "steps": steps,
        "substitutions": data.get("substitutions") or [],
        "health_notes": data.get("health_notes") or "",
        "chef_tip": data.get("chef_tip") or "",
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


async def call_openrouter(messages, max_tokens=2400, timeout=40) -> str | None:
    if primary_client is None:
        return None
    for model_name in OPENROUTER_MODELS:
        try:
            response = await primary_client.chat.completions.create(
                model=model_name,
                messages=messages,
                temperature=0.2,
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


async def translate_ru_to_en_literal(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    if not re.search(r"[А-Яа-яЁё]", text):
        return clean_flux_prompt(text, 220)
    messages = [
        {
            "role": "system",
            "content": (
                "Translate the Russian cooking text literally into simple, concrete English for an image generator. "
                "Keep ONLY exact visible objects, ingredients and actions. Do not add vague words. "
                "Return ONLY the English phrase, max 18 words."
            )
        },
        {"role": "user", "content": text[:450]}
    ]
    try:
        en = await call_openrouter(messages, max_tokens=80, timeout=12)
        if en and re.search(r"[A-Za-z]", en):
            return clean_flux_prompt(en, 220)
    except Exception:
        pass
    return clean_flux_prompt(text, 220)


async def make_general_image_prompt(user_text: str, style: str = "general"):
    if style == "food":
        hint = get_dish_hint(user_text)
        if hint:
            hint = shape_boost(fix_culinary_terms(hint, user_text), user_text)
            return hint, user_text
    messages = [
        {
            "role": "system",
            "content": (
                "You write short literal English prompts for FLUX image generation. "
                "Describe ONLY exact visible subject, shape, materials, colors, setting. "
                "If the user asks for a shaped food (cat-shaped bun, heart cookie), clearly describe: 'cat-shaped buns with two triangular ears, round face, cute eyes, golden crust, neat arrangement on baking tray'. "
                "Do NOT use negative words like 'no text' or 'no watermark'. "
                + ("Make it appetizing homemade food photography with natural light and professional food styling. " if style == "food" else "Photorealistic, natural light, sharp focus. ")
                + "If request is 18+, violent, drugs or gore, return BLOCKED. "
                + "Return JSON ONLY: {\"prompt_en\":\"...\",\"caption_ru\":\"короткая грамотная подпись на русском\"}"
            )
        },
        {"role": "user", "content": user_text}
    ]
    try:
        raw = await call_openrouter(messages, max_tokens=180, timeout=15)
        data = extract_json(raw or "")
        if data and data.get("prompt_en"):
            p = clean_flux_prompt(data["prompt_en"], 300)
            if "BLOCKED" in p.upper():
                return "BLOCKED", ""
            p = shape_boost(p, user_text)
            cap = str(data.get("caption_ru") or user_text).strip()
            return p, cap
    except Exception:
        pass
    en = await translate_ru_to_en_literal(user_text)
    if style == "food":
        en = f"{en}, appetizing homemade food photography, ceramic plate, wooden table, natural light, professional food styling"
    return shape_boost(clean_flux_prompt(en, 300), user_text), user_text


def is_cf_ready() -> bool:
    return bool(CF_ACCOUNT_ID and CF_API_TOKEN)


def is_hf_ready() -> bool:
    return bool(HF_TOKEN)


async def generate_image_cf(prompt_en: str) -> bytes:
    if not is_cf_ready():
        raise RuntimeError("CF не настроен")
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    headers = {"Authorization": f"Bearer {CF_API_TOKEN}", "Content-Type": "application/json"}
    payload = {"prompt": clean_flux_prompt(prompt_en, 600), "steps": 4}
    async with httpx.AsyncClient(timeout=60) as client_http:
        r = await client_http.post(url, headers=headers, json=payload)
        r.raise_for_status()
        data = r.json()
    img_b64 = (data.get("result") or {}).get("image") or ""
    if img_b64.startswith("data:image"):
        img_b64 = img_b64.split(",", 1)[-1]
    if img_b64:
        return base64.b64decode(img_b64)
    raise RuntimeError("CF пустой ответ")


async def generate_image_hf(prompt_en: str) -> bytes:
    if not is_hf_ready():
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
                r = await client_http.post(url, headers=headers, json={"inputs": clean_flux_prompt(prompt_en, 500)})
                r.raise_for_status()
                return r.content
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("HF не ответил")


async def generate_image_pollinations(prompt_en: str, width: int = 1024, height: int = 1024, model: str = "flux") -> bytes:
    global LAST_POLLINATIONS_TS
    async with POLLINATIONS_LOCK:
        now = time.time()
        wait = 15 - (now - LAST_POLLINATIONS_TS)
        if wait > 0:
            await asyncio.sleep(wait)
        encoded = urllib.parse.quote(clean_flux_prompt(prompt_en, 450))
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
            LAST_POLLINATIONS_TS = time.time()
            r.raise_for_status()
            return r.content


async def generate_image_smart(prompt_en: str, width: int = 1024, height: int = 1024) -> bytes:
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
    raise last_err or RuntimeError("Не удалось сгенерировать картинку")


def make_gif(images: list[bytes], duration: int = 800, size=(480, 480)) -> bytes | None:
    frames = []
    for b in images:
        try:
            im = Image.open(io.BytesIO(b)).convert("RGB")
            im = ImageOps.fit(im, size, method=Image.LANCZOS)
            frames.append(im)
        except Exception:
            continue
    if not frames:
        return None
    out = io.BytesIO()
    frames[0].save(out, format="GIF", save_all=True, append_images=frames[1:], duration=duration, loop=0)
    return out.getvalue()


def build_step_prompt(ctx: dict, idx: int) -> str:
    dish = ctx.get("dish_name") or ""
    steps = ctx.get("steps") or []
    st = steps[idx] if idx < len(steps) else {}
    img_en = clean_flux_prompt(st.get("image_en") or "", 220)
    if not img_en:
        img_en = clean_flux_prompt(st.get("action") or dish, 220)
    img_en = fix_culinary_terms(img_en, dish)
    img_en = shape_boost(img_en, dish)
    if not img_en:
        img_en = f"preparing homemade {dish} in kitchen"
    return clean_flux_prompt(
        f"{img_en}, homemade cooking photo, neat professional food styling, close-up kitchen scene, wooden table, soft natural light, sharp focus",
        400
    )


async def get_step_image(user_id: int, ctx: dict, step_idx: int) -> bytes | None:
    prompt = build_step_prompt(ctx, step_idx)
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


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🍳 Рецепт / Блюдо"), KeyboardButton(text="🌍 Кухни мира"), KeyboardButton(text="🧪 Секреты")],
            [KeyboardButton(text="🍳 Мои шаги"), KeyboardButton(text="🖼 Нарисовать фото"), KeyboardButton(text="📊 БЖУ продукта")],
            [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="💎 Купить"), KeyboardButton(text="🔗 Друзья")],
            [KeyboardButton(text="❓ Помощь")],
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
            InlineKeyboardButton(text="🎞 Гиф этапов", callback_data="steps:gif"),
            InlineKeyboardButton(text="🖼 Фото блюда", callback_data="draw:dish"),
        ],
        [
            InlineKeyboardButton(text="🔄 Перерисовать", callback_data="draw:redraw"),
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
            InlineKeyboardButton(text="📋 Весь рецепт", callback_data="step:recipe"),
            InlineKeyboardButton(text="❌ Завершить", callback_data="step:exit"),
        ],
    ])


def after_photo_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🍳 Готовить по шагам", callback_data="steps:start"),
            InlineKeyboardButton(text="📸 Все этапы по пунктам", callback_data="steps:album"),
        ],
        [
            InlineKeyboardButton(text="🎞 Гиф этапов", callback_data="steps:gif"),
            InlineKeyboardButton(text="🔄 Перерисовать", callback_data="draw:redraw"),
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


async def send_dish_photo_for_ctx(target_message: Message, ctx: dict, force_new_seed: bool = False):
    dish = ctx.get("dish_name") or "Блюдо"
    prompt_en = ctx.get("dish_prompt_en") or ""
    hint = get_dish_hint(dish)
    if hint:
        prompt_en = hint
    prompt_en = fix_culinary_terms(prompt_en, dish)
    prompt_en = shape_boost(prompt_en, dish)
    if force_new_seed:
        prompt_en = f"{prompt_en}, variation {random.randint(1, 9999)}"
    if not prompt_en:
        prompt_en = f"appetizing homemade {dish}, ceramic plate, wooden table, natural light, professional food styling"

    status_text = "🎨 Рисую реалистичное фото блюда..."
    status_msg = await target_message.answer(status_text)
    anim_task = asyncio.create_task(animate_progress(status_msg, status_text))
    try:
        image_bytes = await generate_image_smart(prompt_en)
        desc = (ctx.get("dish_description") or "").strip()
        caption = f"🖼 {dish}"
        if desc:
            caption += f"\n\n{desc}"
        if len(caption) > 1000:
            caption = caption[:990] + "…"
        photo = BufferedInputFile(image_bytes, filename="dish.jpg")
        await target_message.answer_photo(photo=photo, caption=caption, reply_markup=after_photo_kb())
    except Exception:
        await target_message.answer(
            "Фото блюда сегодня не получилось 😔 Но рецепт готов — можно готовить по шагам.",
            reply_markup=recipe_kb()
        )
    finally:
        anim_task.cancel()
        try:
            await status_msg.delete()
        except Exception:
            pass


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
        save_recipe_context(user_id, data, steps)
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
        save_recipe_context(user_id, data, steps)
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
            prompt = build_step_prompt(ctx, i)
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
        f"📸 Готово! Показал {len(media_items)} из {n} этапов по пунктам.\n"
        f"Нажми «🍳 Готовить по шагам», чтобы идти по рецепту с подсказками.",
        reply_markup=after_photo_kb()
    )


async def process_steps_gif(target_message: Message, ctx: dict):
    dish = ctx.get("dish_name") or "Блюдо"
    steps = ctx.get("steps") or []
    n = len(steps)
    if n == 0:
        await target_message.answer("Нет шагов для гиф.")
        return
    idxs = [0, n // 2, n - 1] if n >= 3 else list(range(n))
    status_text = f"🎞 Собираю гиф из {len(idxs)} ключевых этапов..."
    status_msg = await target_message.answer(status_text)
    images = []
    for idx in idxs:
        img = await get_step_image(target_message.from_user.id, ctx, idx)
        if img:
            images.append(img)
    try:
        await status_msg.delete()
    except Exception:
        pass
    if len(images) < 2:
        await target_message.answer("Не удалось собрать гиф (мало картинок). Попробуй позже.", reply_markup=after_photo_kb())
        return
    gif = make_gif(images, duration=900, size=(480, 480))
    if not gif:
        await target_message.answer("Не удалось склеить гиф 😔", reply_markup=after_photo_kb())
        return
    await target_message.answer_animation(
        animation=BufferedInputFile(gif, filename="steps.gif"),
        caption=f"🎞 Короткая гиф-инструкция: {dish}\nКлючевые этапы: подготовка → готовка → подача",
        reply_markup=after_photo_kb()
    )


async def process_image(message: Message, user_text: str):
    if not user_text:
        await message.answer("Напиши, что нарисовать (например: «сырники» или «кот в космосе»).")
        return
    if is_unsafe_text(user_text):
        await message.answer("Такие картинки я не рисую 🙈 Давай выберем что-то безопасное 🍳")
        return
    available, source = get_quota_source(message.from_user.id)
    if not available:
        await message.answer("Лимит на сегодня исчерпан. Загляни в «💎 Купить» или возвращайся завтра 🌙", reply_markup=payment_keyboard())
        return
    is_food = bool(get_dish_hint(user_text)) or any(
        w in user_text.lower() for w in ("салат", "суп", "пицца", "паста", "торт", "блин", "сырник", "борщ", "бургер", "суши", "рамен", "карри", "пирож")
    )
    style = "food" if is_food else "general"
    prompt_en, caption_ru = await make_general_image_prompt(user_text, style=style)
    if prompt_en == "BLOCKED":
        await message.answer("Такие картинки я не рисую 🙈 Давай выберем что-то из кулинарии 🍳")
        return
    status_text = "🎨 Рисую картинку..."
    status_msg = await message.answer(status_text)
    anim_task = asyncio.create_task(animate_progress(status_msg, status_text))
    try:
        image_bytes = await generate_image_smart(prompt_en)
        photo = BufferedInputFile(image_bytes, filename="image.jpg")
        await message.answer_photo(photo=photo, caption=f"🖼 {caption_ru or user_text}", reply_markup=main_menu_kb())
        db.consume(message.from_user.id, source)
    except Exception:
        await message.answer("Картинка сегодня не захотела получаться 😔 Попробуй ещё раз через минуту.")
    finally:
        anim_task.cancel()
        try:
            await status_msg.delete()
        except Exception:
            pass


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
    kbju = {"kcal": n.get("energy-kcal_100g"), "protein": n.get("proteins_100g"), "fat": n.get("fat_100g"), "carbs": n.get("carbohydrates_100g")}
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
        await message.answer(f"📊 Твой уютный профиль:\nСегодня осталось: {left_today} из {st['daily_limit']}.\nКредитов: {st['credits']}")


async def send_ref(message: Message):
    me = await message.bot.me()
    link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    count = db.get_referral_count(message.from_user.id)
    await message.answer(f"🔗 Твоя реферальная ссылка:\n{link}\n\nПриглашено друзей: {count}\nЗа каждого друга — +5 запросов.")


@dp.message(F.text == "🍳 Рецепт / Блюдо")
async def btn_recipe(message: Message):
    pending_mode[message.from_user.id] = "recipe"
    await message.answer(
        "Напиши название любого блюда («сырники», «пирожки в виде котиков», «борщ») "
        "или перечисли продукты («курица, рис, морковь»).\n"
        "Я дам подробный рецепт по пунктам, фото блюда и пошаговые картинки с подсказками!"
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


@dp.message(F.text == "🖼 Нарисовать фото")
async def btn_image(message: Message):
    pending_mode[message.from_user.id] = "image"
    await message.answer("Опиши, что нарисовать 👇\nНапример: «пирожки в виде котиков» или «сырники со сметаной».")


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
        "🍳 Рецепт / Блюдо — напиши блюдо или продукты. Придёт рецепт по пунктам, фото и кнопки:\n"
        "  • «🍳 Готовить по шагам» — ведёт по каждому шагу с подсказками и фото.\n"
        "  • «📸 Все этапы по пунктам» — картинки и подписи ко всем шагам.\n"
        "  • «🎞 Гиф этапов» — короткая гиф-инструкция из ключевых стадий.\n"
        "  • «🔄 Перерисовать» — новый вариант фото.\n"
        "🧪 Секреты — проверенные техники: бархатирование мяса, сочное мясо, пышное тесто, хрустящая корочка, спасение блюда и др.\n"
        "🌍 Кухни мира — 12 кухонь и «Удиви меня».\n"
        "🍳 Мои шаги — продолжить последнюю готовку.\n"
        "🖼 Нарисовать фото — любая безопасная картинка.\n"
        "📊 БЖУ продукта — данные из Open Food Facts.\n"
        "👤 Профиль / 💎 Купить / 🔗 Друзья — лимит, пакеты и бонусы."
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
                    await message.bot.send_message(referrer_id, "🎉 По твоей ссылке пришёл новый гость на кухню! +5 запросов тебе в подарок.")
                except Exception:
                    pass
        except ValueError:
            pass
    await message.answer(
        "Привет! Я твой уютный кулинарный помощник 👨‍🍳✨\n\n"
        "Просто напиши блюдо («сырники», «пирожки в виде котиков») или продукты — "
        "я пришлю рецепт по пунктам с подсказками, фото и пошаговые картинки.\n\n"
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
        await process_recipe(query.message, f"Придумай одно популярное классическое блюдо кухни {title} ({examples}) с подробным пошаговым рецептом.", cuisine_title=title)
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
        await query.message.answer("Сначала попроси рецепт, потом соберу гиф 😊")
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
    await send_dish_photo_for_ctx(query.message, ctx, force_new_seed=True)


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
    await query.message.answer("Напиши название другого блюда или продукты, которые есть 👇")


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
            await query.message.answer(f"🎉 Готово! Ты прошёл все {n} шагов блюда «{dish}». Приятного аппетита!", reply_markup=after_photo_kb())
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
                await query.message.answer_photo(photo=BufferedInputFile(img, filename=f"step{cur + 1}.jpg"), caption=text, reply_markup=step_kb())
            else:
                await query.message.answer_photo(photo=BufferedInputFile(img, filename=f"step{cur + 1}.jpg"), caption=f"Шаг {cur + 1} из {n}: {steps[cur]['title']}", reply_markup=step_kb())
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
        db.add_credits(message.from_user.id, grant_amount)
        await message.answer(f"✅ Спасибо за поддержку! Начислено {grant_amount} запросов.")
    elif grant_type == "premium":
        db.add_premium_days(message.from_user.id, grant_amount)
        await message.answer(f"✅ Спасибо! Premium на {grant_amount} дней активирован.")


@dp.message(F.text)
async def handle_text(message: Message):
    user_id = message.from_user.id
    mode = pending_mode.pop(user_id, None)
    text = message.text.strip()
    if text in ("/cancel", "Отмена", "❌ Отмена"):
        await message.answer("Хорошо, вернулись в меню 👇", reply_markup=main_menu_kb())
        return
    if mode and mode.startswith("cuisine:"):
        key = mode.split(":", 1)[1]
        cuisine = WORLD_CUISINES.get(key)
        if cuisine:
            flag, title, examples = cuisine
            if text.lower() in ("удиви меня", "сюрприз", "рандом", "🎲"):
                prompt = f"Придумай одно популярное классическое блюдо кухни {title} ({examples}) и дай подробный пошаговый рецепт."
            else:
                prompt = text
            await process_recipe(message, prompt, cuisine_title=title)
            return
    if mode == "image":
        if text.endswith("?") or any(w in text.lower() for w in ("приготов", "рецепт", "что сделать")):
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
