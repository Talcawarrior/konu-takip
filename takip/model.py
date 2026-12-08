"""Özetleri yazan model. İki sağlayıcıdan biri kullanılır:

- OpenCode (OPENCODE_API_KEY varsa): ücretli ama çok ucuz modeller (varsayılan GLM-5.3-Flash). OpenCode'un ücretsiz
  modelleri yalnızca OpenCode uygulamasının içinden çalışır, dışarıdan 403 verir; bu yüzden burada ücretli modeller
  kullanılır. Modeller OPENCODE_MODELLER ile değiştirilebilir (virgülle, sırayla denenir).
- OpenRouter (OPENROUTER_API_KEY): ücretsiz (":free") modeller.

Konu başına günde bir istek yapılır.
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
OPENCODE = "https://opencode.ai/inference/openai/v1/chat/completions"
OPENCODE_MODELLER = ["glm-5.3-flash", "deepseek-v4.1-flash", "glm-5.3"]
UA = "konu-takip/1.0"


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
    def __init__(self, sess=None, key: str | None = None, bekle=time.sleep, opencode_key: str | None = None):
        self.oc_key = (opencode_key if opencode_key is not None else os.environ.get("OPENCODE_API_KEY", "")).strip()
        self.key = (key if key is not None else os.environ.get("OPENROUTER_API_KEY", "")).strip()
        self.sess = sess or requests.Session()
        self.bekle = bekle
        self._zincir: list[str] | None = None
        self.istek = 0

    @property
    def saglayici(self) -> str:
        return "opencode" if self.oc_key else ("openrouter" if self.key else "")

    @property
    def var(self) -> bool:
        return bool(self.saglayici)

    def _h(self) -> dict:
        if self.saglayici == "opencode":
            return {"Authorization": f"Bearer {self.oc_key}", "Content-Type": "application/json", "User-Agent": UA}
        return {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json", "X-Title": "konu-takip",
                "User-Agent": UA}

    def zincir(self) -> list[str]:
        if self._zincir is None:
            if self.saglayici == "opencode":
                env = [m.strip() for m in os.environ.get("OPENCODE_MODELLER", "").split(",") if m.strip()]
                self._zincir = env or list(OPENCODE_MODELLER)
                return self._zincir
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

    def _denemeler(self) -> tuple[str, list[list[str]]]:
        if self.saglayici == "opencode":
            return OPENCODE, [[m] for m in self.zincir()]  # OpenCode'da modeller tek tek denenir
        zincir = self.zincir()
        return BASE + "/chat/completions", [zincir] + ([[ROUTER]] if ROUTER not in zincir else [])

    def json_sor(self, sistem: str, kullanici: str, max_tokens: int = 8000) -> dict:
        if not self.var:
            raise ModelYok("OPENCODE_API_KEY ya da OPENROUTER_API_KEY tanımlı değil")
        url, denemeler = self._denemeler()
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
                    r = self.sess.post(url, headers=self._h(), data=json.dumps(payload), timeout=300)
                except requests.RequestException as e:
                    son = f"bağlantı hatası: {type(e).__name__}"
                    continue
                if r.status_code == 200:
                    try:
                        data = r.json()
                        content = data["choices"][0]["message"]["content"]
                        return extract_json(content)
                    except (ValueError, KeyError, IndexError, TypeError) as e:
                        son = f"{models[0]}: cevap okunamadı ({type(e).__name__})"
                        break
                body = r.text[:300]
                if r.status_code == 400 and "response_format" in body and "response_format" in payload:
                    payload.pop("response_format")
                    continue
                if r.status_code == 429:
                    if self.saglayici == "openrouter" and ("per-day" in body
                                                           or r.headers.get("X-RateLimit-Remaining") == "0"):
                        raise ModelYok("OpenRouter günlük ücretsiz istek sınırı doldu")
                    son = "istek sınırı (429)"
                    continue
                if r.status_code == 401:
                    raise ModelYok(f"{self.saglayici} anahtarı geçersiz (HTTP 401)")
                if r.status_code == 402:
                    raise ModelYok(f"{self.saglayici} hesabında kredi yok (HTTP 402)")
                if r.status_code in (403, 404):
                    son = (f"{models[0]}: erişim yok (HTTP {r.status_code}). OpenCode'da Settings > Privacy, "
                           "OpenRouter'da openrouter.ai/settings/privacy ayarlarına bak")
                    break  # sıradaki modeli dene
                son = f"{models[0]}: HTTP {r.status_code}: {body[:150]}"
                if r.status_code < 500:
                    break
        raise ModelYok(f"Model cevap vermedi: {son}")
