"""Kalıcı durum (state/ klasörü, her çalışmadan sonra depoya kaydedilir).

Aynı haberin tekrar gönderilmemesi için üç katman:
1. Adres: izleme parametreleri atılmış haber adresi daha önce görüldüyse atlanır.
2. Başlık: başlığın kelimeleri son 120 günde görülmüş bir başlığa çok benziyorsa (farklı sitede aynı haber) atlanır.
   Patentlerde aynı buluşun farklı ülkelerdeki yayınları (patent ailesi) tek kayıt sayılır.
3. Model: son 45 günde e-postayla bildirilen gelişmelerin başlıkları modele verilir; aynı olayı yeni bilgi yoksa
   tekrar yazmaz, yeni bilgi varsa "Güncelleme" olarak yazar.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse

GOR_GUN = 120
BILDIRILEN_GUN = 45
BENZERLIK = 0.75
_IZ = re.compile(r"^(utm_|fbclid|gclid|mc_|ref$|ocid|cmpid|src$|source$|guccounter)", re.I)
_DUR = {"the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "with", "by", "at", "is", "are", "as", "from",
        "der", "die", "das", "und", "mit", "für", "von", "ein", "eine", "im", "zu", "auf", "ist",
        "ve", "ile", "bir", "bu", "için", "de", "da", "ne", "mi", "le", "la", "les", "des", "et", "du"}


def bugun() -> str:
    return dt.date.today().isoformat()


def url_anahtar(url: str) -> str:
    u = urlparse(url.strip())
    host = u.netloc.lower().removeprefix("www.").removeprefix("m.").removeprefix("amp.")
    path = re.sub(r"/(amp|amp\.html)/?$", "", u.path).rstrip("/")
    q = urlencode(sorted((k, v) for k, v in parse_qsl(u.query) if not _IZ.match(k)))
    return f"{host}{path}" + (f"?{q}" if q else "")


def kelimeler(baslik: str) -> list[str]:
    t = unicodedata.normalize("NFKC", baslik or "").lower()
    ws = re.findall(r"\w+", t)
    if any("一" <= ch <= "鿿" for ch in t):  # Çince: karakter ikilileri
        ch = [c for c in t if "一" <= c <= "鿿"]
        ws += ["".join(ch[i:i + 2]) for i in range(len(ch) - 1)]
    return [w for w in ws if w not in _DUR and len(w) > 1]


def benzer(a: set, b: set) -> bool:
    if not a or not b:
        return False
    ortak = len(a & b)
    return ortak / len(a | b) >= BENZERLIK or (min(len(a), len(b)) >= 5 and ortak / min(len(a), len(b)) >= 0.9)


def _yaz(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=0)
        f.write("\n")
    os.replace(tmp, path)


def _oku(path: Path, varsayilan):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return varsayilan


class Durum:
    def __init__(self, kok: Path | str):
        self.dir = Path(kok) / "state"
        self.gorulen = _oku(self.dir / "gorulen.json", {"url": {}, "baslik": [], "aile": {}})
        for k, v in (("url", {}), ("baslik", []), ("aile", {})):
            self.gorulen.setdefault(k, v)
        self.bildirilen = _oku(self.dir / "bildirilen.json", {})
        self.bekleyen = _oku(self.dir / "bekleyen.json", {})
        self._basliklar = [(set(b), t) for b, t in self.gorulen["baslik"]]

    # ---- tekrar kontrolü -------------------------------------------------
    def yeni_mi(self, k: dict) -> bool:
        if url_anahtar(k["url"]) in self.gorulen["url"]:
            return False
        if k.get("aile") and str(k["aile"]) in self.gorulen["aile"]:
            return False
        ws = set(kelimeler(k["baslik"]))
        return not any(benzer(ws, b) for b, _ in self._basliklar)

    def ayikla(self, kayitlar: list[dict]) -> list[dict]:
        """Daha önce görülmemiş ve kendi içinde tekrar etmeyen kayıtlar (ilk gelen kalır)."""
        out, urls, aileler, basliklar = [], set(), set(), []
        for k in kayitlar:
            if not k.get("url") or not k.get("baslik") or not self.yeni_mi(k):
                continue
            u = url_anahtar(k["url"])
            ws = set(kelimeler(k["baslik"]))
            if u in urls or (k.get("aile") and k["aile"] in aileler) or any(benzer(ws, b) for b in basliklar):
                continue
            urls.add(u)
            if k.get("aile"):
                aileler.add(k["aile"])
            basliklar.append(ws)
            out.append(k)
        return out

    def isaretle(self, kayitlar: list[dict], gun: str | None = None) -> None:
        gun = gun or bugun()
        for k in kayitlar:
            self.gorulen["url"][url_anahtar(k["url"])] = gun
            if k.get("aile"):
                self.gorulen["aile"][str(k["aile"])] = gun
            ws = sorted(set(kelimeler(k["baslik"])))
            if ws:
                self._basliklar.append((set(ws), gun))
                self.gorulen["baslik"].append([ws, gun])

    # ---- bildirilen gelişmeler ------------------------------------------
    def gecmis(self, konu: str) -> list[str]:
        return [f"{x['tarih']}: {x['baslik']}" for x in self.bildirilen.get(konu, [])][-60:]

    def bildirildi(self, konu: str, basliklar: list[str], gun: str | None = None) -> None:
        gun = gun or bugun()
        self.bildirilen.setdefault(konu, []).extend({"tarih": gun, "baslik": b} for b in basliklar)

    # ---- kaydet -----------------------------------------------------------
    def kaydet(self) -> None:
        bugun_ = dt.date.today()
        sinir = (bugun_ - dt.timedelta(days=GOR_GUN)).isoformat()
        g = self.gorulen
        g["url"] = {k: v for k, v in g["url"].items() if v >= sinir}
        g["aile"] = {k: v for k, v in g["aile"].items() if v >= sinir}
        g["baslik"] = [x for x in g["baslik"] if x[1] >= sinir]
        sinir2 = (bugun_ - dt.timedelta(days=BILDIRILEN_GUN)).isoformat()
        self.bildirilen = {k: [x for x in v if x["tarih"] >= sinir2] for k, v in self.bildirilen.items()}
        _yaz(self.dir / "gorulen.json", g)
        _yaz(self.dir / "bildirilen.json", self.bildirilen)
        _yaz(self.dir / "bekleyen.json", self.bekleyen)
