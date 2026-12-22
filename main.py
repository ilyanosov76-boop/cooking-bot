ort os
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

# Кухни мира
WORLD_CUISINES = {
    "italian": ("🇮🇹", "Италия", "паста, пицца, ризотто, равиоли, тирамису"),
    "japanese": ("🇯🇵", "Япония", "суши, роллы, рамен, терияки, мисо-суп, онигири"),
    "georgian": ("🇬🇪", "Грузия", "хинкали, хачапури, лобио, 
