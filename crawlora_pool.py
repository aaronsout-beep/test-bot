"""Пул ключей Crawlora: несколько ключей вместо одного, автоматическое переключение.

Ключи берутся из переменных окружения (значения в лог не попадают):
  CRAWLORA_API_KEYS — список через запятую, пробел или перевод строки;
  CRAWLORA_API_KEY  — одиночный ключ (остаётся рабочим, добавляется в пул).

Как работает:
  * запросы распределяются по ключам по кругу (старт с случайного ключа);
  * если ключ вернул 429 (лимит) — он «отдыхает» 45 секунд, запрос сразу
    повторяется на следующем ключе;
  * если ключ вернул 401/402/403 (недействителен или кончились кредиты) —
    он исключается на 1 час (на время запуска, пока работает процесс);
  * если отказали все ключи — возвращается последний ответ, а дальше всё
    как раньше: вызывающий код сам делает raise_for_status().
"""
from __future__ import annotations

import random
import re
import os
import time

import requests

# HTTP-статусы, при которых ключ временно выводится из ротации.
HTTP_COOLDOWNS = {429: 45, 401: 3600, 402: 3600, 403: 3600}
# Crawlora может вернуть ошибку и в теле при HTTP 200 ({"code": 429, ...}).
# 403 здесь не учитываем: так может отвечать и сам SofaScore, это не вина ключа.
BODY_COOLDOWNS = {429: 45, 401: 3600, 402: 3600}


def load_keys_from_env() -> list[str]:
    parts: list[str] = []
    for name in ("CRAWLORA_API_KEYS", "CRAWLORA_API_KEY"):
        parts.extend(re.split(r"[\s,;]+", os.environ.get(name) or ""))
    keys: list[str] = []
    for part in parts:
        part = part.strip()
        if part and part not in keys:
            keys.append(part)
    return keys


class CrawloraPool:
    def __init__(self, keys=None, on_attempt=None, clock=time.monotonic, verbose=True):
        self.keys = list(keys) if keys is not None else load_keys_from_env()
        self._until = [0.0] * len(self.keys)
        self._next = random.randrange(len(self.keys)) if self.keys else 0
        self._on_attempt = on_attempt  # вызывается перед каждой повторной попыткой
        self._clock = clock
        if verbose and self.keys:
            print(f"Crawlora: ключей в пуле {len(self.keys)}.")

    def __len__(self):
        return len(self.keys)

    def __bool__(self):
        return bool(self.keys)

    def _pick(self, tried: set[int]) -> int:
        now = self._clock()
        n = len(self.keys)
        order = [(self._next + i) % n for i in range(n)]
        free = [i for i in order if i not in tried and self._until[i] <= now]
        if free:
            return free[0]
        # Все свободные ключи исчерпаны — берём тот, у кого пауза закончится раньше.
        rest = [i for i in order if i not in tried]
        return min(rest, key=lambda i: self._until[i])

    @staticmethod
    def _failure_status(response):
        """Статус, по которому ключ нужно сменить, либо None, если ответ годится."""
        if response.status_code != 200:
            return response.status_code if response.status_code in HTTP_COOLDOWNS else None
        try:
            payload = response.json()
            code = int(payload.get("code")) if isinstance(payload, dict) and payload.get("code") is not None else None
        except (ValueError, TypeError):
            return None
        return code if code in BODY_COOLDOWNS else None

    def get(self, session, url, params=None, timeout=30):
        if not self.keys:
            raise RuntimeError("В пуле Crawlora нет ключей (CRAWLORA_API_KEYS / CRAWLORA_API_KEY)")
        n = len(self.keys)
        tried: set[int] = set()
        last = None
        for attempt in range(n):
            idx = self._pick(tried)
            tried.add(idx)
            if attempt and self._on_attempt:
                self._on_attempt()
            response = session.get(
                url, params=params, timeout=timeout,
                headers={"x-api-key": self.keys[idx], "Accept": "application/json"},
            )
            status = self._failure_status(response)
            if status is None:
                self._next = (idx + 1) % n
                return response
            cooldown = (HTTP_COOLDOWNS if response.status_code != 200 else BODY_COOLDOWNS)[status]
            self._until[idx] = self._clock() + cooldown
            last = response
            if n > 1:
                more = attempt + 1 < n
                print(f"  Crawlora ключ #{idx + 1}/{n}: отказ {status}, пауза {cooldown} с"
                      + ("; пробую следующий ключ." if more else "; ключи закончились."))
        self._next = (self._next + 1) % n
        return last
