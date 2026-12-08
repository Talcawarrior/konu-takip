"""Konu takip: haber, makale ve patentleri topla, tekrarları ayıkla, Türkçe özetle, e-postayla gönder.

    python -m takip              # topla; gönderme günü ise özetle ve gönder
    python -m takip --simdi      # bugün gönderme günü olmasa da gönder
    python -m takip --deneme     # e-posta göndermeden onizleme.html yaz, hiçbir şeyi "görüldü" sayma
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
import yaml

from . import eposta, kaynaklar
from .durum import Durum, bugun
from .model import Model
from .ozet import ozetle

log = logging.getLogger("takip")
KOK = Path(__file__).resolve().parents[1]
GUNLER = ["pazartesi", "salı", "çarşamba", "perşembe", "cuma", "cumartesi", "pazar"]


def ayar_oku(kok: Path = KOK) -> dict:
    with open(kok / "konular.yaml", encoding="utf-8") as f:
        a = yaml.safe_load(f) or {}
    a.setdefault("ayar", {})
    a.setdefault("siteler", [])
    a.setdefault("konular", [])
    return a


def resmi_oku(sess, ayar: dict, since: str) -> list[dict]:
    """Resmî gazeteler (her çalışmada bir kez); konulara mevzuat kelimeleriyle dağıtılır."""
    rk = ayar.get("resmi_kaynaklar") or {}
    isler = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        if rk.get("resmi_gazete", True):
            isler.append(ex.submit(kaynaklar.resmi_gazete, sess, since))
        if rk.get("eurlex", True):
            isler.append(ex.submit(kaynaklar.eurlex, sess))
        if rk.get("bgbl", True):
            isler.append(ex.submit(kaynaklar.bgbl, sess))
        return [k for f in isler for k in f.result()]


def topla(sess, ayar: dict, since: str, site_kayitlari: list[dict],
          resmi: list[dict] | None = None) -> dict[str, list[dict]]:
    """Konu adı -> ham kayıtlar."""
    ops = (os.environ.get("EPO_OPS_KEY", "").strip(), os.environ.get("EPO_OPS_SECRET", "").strip())
    out = {}
    for konu in ayar["konular"]:
        isler = []
        with ThreadPoolExecutor(max_workers=8) as ex:
            for a in konu.get("haber_aramalari") or []:
                isler.append(ex.submit(kaynaklar.bing_news, sess, a["q"], a.get("pazar", "en-US")))
                isler.append(ex.submit(kaynaklar.google_news, sess, a["q"], a.get("pazar", "en-US")))
            if konu.get("makale_aramasi"):
                isler.append(ex.submit(kaynaklar.openalex, sess, konu["makale_aramasi"], since))
                isler.append(ex.submit(kaynaklar.arxiv, sess, konu["makale_aramasi"], since))
            mev = konu.get("mevzuat") or {}
            if mev.get("federal_register") and (ayar.get("resmi_kaynaklar") or {}).get("federal_register", True):
                isler.append(ex.submit(kaynaklar.federal_register, sess, mev["federal_register"], since))
            if konu.get("patent_aramasi"):
                isler.append(ex.submit(kaynaklar.patentler, sess, konu["patent_aramasi"], since, *ops))
            ham = [k for f in isler for k in f.result()]
        kel = konu.get("anahtar_kelimeler") or []
        ham += [dict(k) for k in site_kayitlari if kel and kaynaklar.eslesir(k, kel)]
        mkel = (konu.get("mevzuat") or {}).get("kelimeler") or []
        ham += [dict(k) for k in resmi or [] if mkel and kaynaklar.eslesir(k, mkel)]
        out[konu["ad"]] = [k for k in ham if not k.get("tarih") or k["tarih"] >= since]
    return out


def siteleri_oku(sess, ayar: dict) -> list[dict]:
    siteler = [s for s in ayar["siteler"] if s.get("rss")]
    with ThreadPoolExecutor(max_workers=10) as ex:
        sonuc = list(ex.map(lambda s: kaynaklar.rss(sess, s["rss"], s.get("ad") or s["rss"]), siteler))
    return [k for ks in sonuc for k in ks]


def sirala(kayitlar: list[dict], kelimeler: list[str]) -> list[dict]:
    """Önce mevzuat, sonra anahtar kelimeyi içerenler, sonra diğerleri; her grupta en yeni önce."""
    yeni = sorted(kayitlar, key=lambda k: k.get("tarih") or "", reverse=True)
    return sorted(yeni, key=lambda k: (k.get("tur") != "mevzuat",
                                       bool(kelimeler) and not kaynaklar.eslesir(k, kelimeler)))


def gonderme_gunu(ayar: dict, bugun_: dt.date) -> bool:
    a = ayar["ayar"]
    if str(a.get("siklik", "gunluk")).lower().startswith("haf"):
        gun = str(a.get("haftalik_gun", "pazartesi")).lower()
        return GUNLER[bugun_.weekday()] == gun
    return True


def calistir(argv: list[str] | None = None, kok: Path = KOK, sess=None, model: Model | None = None,
             gonder=eposta.gonder) -> int:
    ap = argparse.ArgumentParser(prog="takip")
    ap.add_argument("--simdi", action="store_true")
    ap.add_argument("--deneme", action="store_true")
    a = ap.parse_args(argv)
    ayar = ayar_oku(kok)
    sess = sess or requests.Session()
    model = model or Model()
    durum = Durum(kok)
    gun = bugun()
    eski = int(ayar["ayar"].get("en_eski_gun", 7))
    since = (dt.date.today() - dt.timedelta(days=eski)).isoformat()

    site = siteleri_oku(sess, ayar)
    log.info("Site akışları: %d kayıt", len(site))
    resmi = resmi_oku(sess, ayar, since)
    log.info("Resmî gazeteler: %d kayıt", len(resmi))
    ham = topla(sess, ayar, since, site, resmi)
    for ad, ks in ham.items():
        havuz = [k for k in durum.bekleyen.get(ad, []) if (k.get("tarih") or gun) >= (
            dt.date.today() - dt.timedelta(days=max(eski, 14))).isoformat()]
        # Aynı haber birden çok kaynaktan gelirse gerçek adresli kayıt kalsın (Google Haberler yönlendirme verir)
        ks = sorted(ks, key=lambda k: "news.google.com" in k["url"])
        yeni = durum.ayikla(havuz + ks)
        log.info("%s: %d ham kayıt, %d yeni", ad, len(ks), len(yeni))
        durum.bekleyen[ad] = yeni

    if not (a.simdi or a.deneme or gonderme_gunu(ayar, dt.date.today())):
        durum.kaydet()
        print("Bugün gönderme günü değil; haberler biriktirildi:",
              {k: len(v) for k, v in durum.bekleyen.items()})
        return 0

    en_fazla = int(ayar["ayar"].get("konu_basina_en_fazla", 12))
    bolumler = []
    for konu in ayar["konular"]:
        ks = sirala(durum.bekleyen.get(konu["ad"], []), konu.get("anahtar_kelimeler") or [])
        sonuc = ozetle(model, konu, ks, en_fazla, durum.gecmis(konu["ad"])) if ks else \
            {"genel": "", "onemli": [], "diger": [], "girdi": [], "not": ""}
        say = {"haber": sum(k["tur"] == "haber" for k in ks), "makale": sum(k["tur"] == "makale" for k in ks),
               "mevzuat": sum(k["tur"] == "mevzuat" for k in ks),
               "patent": sum(k["tur"] in ("patent", "faydalı model") for k in ks)}
        bolumler.append({"konu": konu["ad"], "konu_ayar": konu, "sonuc": sonuc, "sayilar": say})

    siklik = "Haftalık" if str(ayar["ayar"].get("siklik", "")).startswith("haf") else "Günlük"
    baslik = f"{siklik} gelişmeler: " + ", ".join(k["ad"] for k in ayar["konular"]) + f" ({gun})"
    alt = ("Bu e-posta otomatik hazırlandı. Özetler yapay zekâ modelleriyle yazıldı; önemli bir karar vermeden önce "
           "bağlantıdaki asıl kaynağı oku. Konuları değiştirmek için depodaki konular.yaml dosyasını düzenle. "
           f"Model: {getattr(model, 'saglayici', '') or 'yok'}, {model.istek} istek.")
    h, m = eposta.html_govde(baslik, bolumler, alt), eposta.metin_govde(baslik, bolumler, alt)
    arsiv = kok / "arsiv"
    arsiv.mkdir(exist_ok=True)
    if a.deneme:
        (arsiv / "onizleme.html").write_text(h, encoding="utf-8")
        print(m)
        print(f"\nÖnizleme: {arsiv / 'onizleme.html'} (e-posta gönderilmedi)")
        return 0
    try:
        gonder(baslik, h, m)
    except Exception as e:  # e-posta gitmezse hiçbir şey "görüldü" sayılmaz, yarın tekrar denenir
        log.error("E-posta gönderilemedi: %s", e)
        durum.kaydet()
        return 1
    for b in bolumler:
        ad = b["konu"]
        durum.isaretle(durum.bekleyen.get(ad, []), gun)
        durum.bildirildi(ad, [g["baslik"] for g in b["sonuc"].get("onemli") or []], gun)
        durum.bekleyen[ad] = []
    (arsiv / f"{gun}.md").write_text(m + "\n", encoding="utf-8")
    durum.kaydet()
    print("Gönderildi:", baslik)
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stdout)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return calistir()


if __name__ == "__main__":
    sys.exit(main())
