"""OpenRouter'ın ücretsiz (":free") modelleri. Anahtar: OPENROUTER_API_KEY.

Konu başına günde bir istek yapılır; ücretsiz hesabın günlük 50 istek sınırının çok altında kalır.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time

import requests

log = logging.getLogger(__name__)
BASE = "https://openrouter.ai/api/v1"
TERCIH = ["google/gemma-4-31b-it", "nvidia/nemotron-3-ultra", "nvidia/nemotron-3.5-super", "google/gemma-4-26b",
          "deepseek/", "qwen/", "meta-llama/"]
ROUTER = "openrouter/free"


class ModelYok(RuntimeError):
    pass


def extract_json(text: str):
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    m = re.search(r"```(?:json)?\s*\n(.*?)\n?```", t, re.S)
    if m:
        t = m.group(1).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    start = t.find("{")
    if start < 0:
        raise ValueError("cevapta JSON yok")
    obj, _ = json.JSONDecoder().raw_decode(t[start:])
    return obj


class Model:
    def __init__(self, sess=None, key: str | None = None, bekle=time.sleep):
        self.key = key if key is not None else os.environ.get("OPENROUTER_API_KEY", "").strip()
        self.sess = sess or requests.Session()
        self.bekle = bekle
        self._zincir: list[str] | None = None
        self.istek = 0

    @property
    def var(self) -> bool:
        return bool(self.key)

    def _h(self) -> dict:
        return {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json", "X-Title": "konu-takip"}

    def zincir(self) -> list[str]:
        if self._zincir is None:
            models = []
            for path, h in (("/models/user", self._h()), ("/models", {})):
                try:
                    r = self.sess.get(BASE + path, headers=h, timeout=60)
                    if r.status_code == 200:
                        models = r.json().get("data") or []
                        if models:
                            break
                except (requests.RequestException, ValueError):
                    continue
            free = [m for m in models if str(m.get("id", "")).endswith(":free")
                    and int(m.get("context_length") or 0) >= 32000]
            ids = [m["id"] for m in free]
            secilen = []
            for p in TERCIH:
                secilen += [i for i in ids if i.startswith(p) and i not in secilen]
            if not secilen:
                secilen = [m["id"] for m in sorted(free, key=lambda m: -int(m.get("context_length") or 0))]
            self._zincir = secilen[:3] or [ROUTER]
        return self._zincir

    def json_sor(self, sistem: str, kullanici: str, max_tokens: int = 8000) -> dict:
        if not self.key:
            raise ModelYok("OPENROUTER_API_KEY tanımlı değil")
        zincir = self.zincir()
        denemeler = [zincir] + ([[ROUTER]] if ROUTER not in zincir else [])
        son = ""
        for models in denemeler:
            payload = {"model": models[0], "messages": [{"role": "system", "content": sistem},
                                                         {"role": "user", "content": kullanici}],
                       "max_tokens": max_tokens, "response_format": {"type": "json_object"}}
            if len(models) > 1:
                payload["models"] = models
            for wait in (0, 10, 30):
                if wait:
                    self.bekle(wait)
                try:
                    self.istek += 1
                    r = self.sess.post(BASE + "/chat/completions", headers=self._h(), data=json.dumps(payload),
                                       timeout=300)
                except requests.RequestException as e:
                    son = f"bağlantı hatası: {type(e).__name__}"
                    continue
                if r.status_code == 200:
                    try:
                        data = r.json()
                        content = data["choices"][0]["message"]["content"]
                        return extract_json(content)
                    except (ValueError, KeyError, IndexError, TypeError) as e:
                        son = f"cevap okunamadı: {type(e).__name__}"
                        break
                body = r.text[:300]
                if r.status_code == 429:
                    if "per-day" in body or r.headers.get("X-RateLimit-Remaining") == "0":
                        raise ModelYok("OpenRouter günlük ücretsiz istek sınırı doldu")
                    son = "dakikalık sınır (429)"
                    continue
                if r.status_code in (401, 402, 403):
                    raise ModelYok(f"OpenRouter isteği reddetti (HTTP {r.status_code})")
                if r.status_code == 404:
                    son = ("uygun ücretsiz model yok (HTTP 404): openrouter.ai/settings/privacy sayfasında ücretsiz "
                           "modellere izin ver")
                    break
                son = f"HTTP {r.status_code}: {body[:150]}"
                if r.status_code < 500:
                    break
        raise ModelYok(f"Model cevap vermedi: {son}")
