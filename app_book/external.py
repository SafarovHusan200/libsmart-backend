"""Tashqi kitoblar API (api.miku.uz) — natija keshlanadi.

Avval har bir `all-books` va `stats` so'rovi tashqi API'ni sinxron kutardi (10 soniyagacha).
Endi javob EXTERNAL_CACHE_SECONDS davomida keshda saqlanadi; API ishlamasa,
qisqa muddatga bo'sh natija keshlanadi, shunda har so'rov qayta-qayta kutib qolmaydi.
"""
import logging

import requests
from django.core.cache import cache

logger = logging.getLogger(__name__)

EXTERNAL_BOOKS_URL = "https://api.miku.uz/convert/all"
EXTERNAL_CACHE_KEY = "external_books_payload"
EXTERNAL_CACHE_SECONDS = 10 * 60
EXTERNAL_FAILURE_CACHE_SECONDS = 60
EXTERNAL_TIMEOUT = 5


def get_external_payload():
    """Tashqi API javobini (dict) qaytaradi. Xato bo'lsa — {}."""
    payload = cache.get(EXTERNAL_CACHE_KEY)
    if payload is not None:
        return payload

    payload, ttl = {}, EXTERNAL_FAILURE_CACHE_SECONDS
    try:
        response = requests.get(EXTERNAL_BOOKS_URL, timeout=EXTERNAL_TIMEOUT)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict):
                payload, ttl = data, EXTERNAL_CACHE_SECONDS
        else:
            logger.warning("Tashqi API status: %s", response.status_code)
    except (requests.RequestException, ValueError) as e:
        logger.warning("Tashqi API xatolik: %s", e)

    cache.set(EXTERNAL_CACHE_KEY, payload, ttl)
    return payload


def get_external_books():
    data = get_external_payload().get("data", [])
    return data if isinstance(data, list) else []


def get_external_books_count():
    payload = get_external_payload()
    try:
        return int(payload.get("count") or len(get_external_books()))
    except (TypeError, ValueError):
        return len(get_external_books())
