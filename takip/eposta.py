"""E-posta: HTML ve düz metin gövde, SMTP ile gönderim.

Gmail için: SMTP_KULLANICI = Gmail adresin, SMTP_SIFRE = Google hesabında oluşturulan 16 haneli "uygulama şifresi"
(normal Gmail şifren değil). ALICILAR boşsa e-posta SMTP_KULLANICI adresine gider.
"""
from __future__ import annotations

import html
import logging
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

log = logging.getLogger(__name__)
TUR_TR = {"haber": "Haber", "makale": "Makale", "patent": "Patent", "faydalı model": "Faydalı model",
          "mevzuat": "Mevzuat"}
RENK = {"Teknoloji": "#2563eb", "Üretim": "#7c3aed", "Pazar": "#059669", "Politika": "#d97706", "Türkiye": "#dc2626", "Mevzuat": "#be123c",
        "Araştırma": "#0891b2", "Patent": "#4b5563", "Diğer": "#6b7280"}


def _e(t) -> str:
    return html.escape(str(t or ""), quote=True)


def _link(k: dict, tr: bool = False) -> str:
    """tr=True: modelin yazdığı Türkçe başlık gösterilir, asıl başlık fareyle üzerine gelince görünür."""
    metin = (k.get("baslik_tr") if tr else None) or k["baslik"]
    u = k["url"]
    if not u.startswith(("https://", "http://")):
        return _e(metin)
    return (f'<a href="{_e(u)}" title="{_e(k["baslik"])}" style="color:#1d4ed8;text-decoration:none">'
            f'{_e(metin)}</a>')


def _kaynak_link(k: dict) -> str:
    """Önemli gelişmelerin altında: bağlantı metni kaynağın adı, asıl (yabancı dildeki) başlık fareyle görünür."""
    ad = k.get("kaynak") or k["url"].split("/")[2] if k["url"].startswith("http") else k.get("kaynak") or "kaynak"
    tur = TUR_TR.get(k.get("tur"), "") if k.get("tur") != "haber" else ""
    ek = ", ".join(x for x in (tur, k.get("tarih") or "") if x)
    if k["url"].startswith(("https://", "http://")):
        a = (f'<a href="{_e(k["url"])}" title="{_e(k["baslik"])}" style="color:#1d4ed8;text-decoration:none">'
             f'{_e(ad)}</a>')
    else:
        a = _e(ad)
    return a + (f' <span style="color:#6b7280">({_e(ek)})</span>' if ek else "")


def _kaynak(k: dict) -> str:
    parca = [TUR_TR.get(k.get("tur"), "")] if k.get("tur") != "haber" else []
    parca += [k.get("kaynak") or "", k.get("tarih") or ""]
    return " · ".join(p for p in parca if p)


def html_govde(baslik: str, bolumler: list[dict], alt_not: str = "") -> str:
    """bolumler: [{"konu": ad, "sonuc": ozet.ozetle çıktısı, "sayilar": {...}}]"""
    H = ['<div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:720px;margin:auto;'
         'color:#111827;line-height:1.5">', f'<h1 style="font-size:22px;margin:16px 0">{_e(baslik)}</h1>']
    for b in bolumler:
        s, say = b["sonuc"], b.get("sayilar") or {}
        H.append(f'<h2 style="font-size:19px;border-bottom:2px solid #e5e7eb;padding-bottom:4px;margin-top:28px">'
                 f'{_e(b["konu"])}</h2>')
        if say:
            H.append('<div style="color:#6b7280;font-size:13px">' + _e(
                f"{say.get('haber', 0)} haber · {say.get('makale', 0)} makale · "
                f"{say.get('patent', 0)} patent/faydalı model · {say.get('mevzuat', 0)} mevzuat kaydı tarandı")
                     + "</div>")
        if not s.get("onemli") and not s.get("diger"):
            H.append('<p style="color:#6b7280">Bu dönemde yeni bir gelişme bulunamadı.</p>')
            continue
        if s.get("genel"):
            H.append(f'<p style="background:#f3f4f6;padding:10px 12px;border-radius:6px">{_e(s["genel"])}</p>')
        if s.get("not"):
            H.append(f'<p style="color:#b45309;font-size:13px">{_e(s["not"])}</p>')
        for g in s.get("onemli") or []:
            renk = RENK.get(g["kategori"], "#6b7280")
            yildiz = "★" * int(g.get("onem") or 0)
            H.append('<div style="margin:14px 0;padding-left:10px;border-left:3px solid ' + renk + '">')
            H.append(f'<div style="font-size:12px;color:{renk};font-weight:600">{_e(g["kategori"])} '
                     f'<span style="color:#f59e0b">{yildiz}</span></div>')
            H.append(f'<div style="font-weight:600;font-size:16px">{_e(g["baslik"])}</div>')
            if g.get("ozet"):
                H.append(f'<div>{_e(g["ozet"])}</div>')
            H.append('<div style="font-size:13px;margin-top:4px">Kaynak: ' + " · ".join(
                _kaynak_link(k) for k in g["kayitlar"]) + "</div>")
            H.append("</div>")
        diger = s.get("diger") or []
        if diger:
            gruplar = [("mevzuat", "Diğer mevzuat"), ("haber", "Diğer haberler"),
                       ("makale", "Yeni bilimsel makaleler"), ("patent", "Yeni patentler ve faydalı modeller")]
            for tur, ad in gruplar:
                ks = [k for k in diger if (k["tur"] if k["tur"] != "faydalı model" else "patent") == tur]
                if not ks:
                    continue
                H.append(f'<h3 style="font-size:15px;margin:18px 0 6px">{ad}</h3><ul style="padding-left:18px;'
                         'margin:0">')
                for k in ks:
                    H.append(f'<li style="margin:3px 0;font-size:14px">{_link(k, tr=True)} <span style="color:#6b7280">'
                             f'({_e(_kaynak(k))})</span></li>')
                H.append("</ul>")
    if alt_not:
        H.append(f'<p style="color:#9ca3af;font-size:12px;margin-top:32px">{_e(alt_not)}</p>')
    H.append("</div>")
    return "\n".join(H)


def metin_govde(baslik: str, bolumler: list[dict], alt_not: str = "") -> str:
    L = [baslik, "=" * len(baslik)]
    for b in bolumler:
        s = b["sonuc"]
        L += ["", f"## {b['konu']}"]
        if not s.get("onemli") and not s.get("diger"):
            L.append("Bu dönemde yeni bir gelişme bulunamadı.")
            continue
        if s.get("genel"):
            L += [s["genel"]]
        if s.get("not"):
            L += [s["not"]]
        for g in s.get("onemli") or []:
            L += ["", f"[{g['kategori']}] {g['baslik']}", g.get("ozet") or ""]
            L += [f"  - {k.get('kaynak') or 'kaynak'} ({k.get('tarih') or ''}): {k['url']}" for k in g["kayitlar"]]
        if s.get("diger"):
            L += ["", "Diğer:"] + [f"  - {k.get('baslik_tr') or k['baslik']} ({_kaynak(k)}): {k['url']}"
                                   for k in s["diger"]]
    if alt_not:
        L += ["", alt_not]
    return "\n".join(L)


def _tek_satir(t: str) -> str:
    """Secret'lara kopyalarken araya giren satır sonu, sekme ve görünmez boşlukları temizler."""
    return " ".join(str(t or "").replace("\ufeff", "").replace("\u200b", "").split())


_ADRES = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")


def _adres(t: str) -> str:
    """SMTP_KULLANICI'ya adresle birlikte başka bir şey (ad, şifre, ikinci satır) yapıştırıldıysa yalnızca adresi alır."""
    ham = _tek_satir(t)
    bulunan = _ADRES.findall(ham)
    if bulunan and bulunan[0] != ham:
        log.warning("SMTP_KULLANICI secret'ında adresten başka metin var (%d parça); yalnızca adres kullanılıyor. "
                    "Secret'ı yalnızca e-posta adresi olacak şekilde düzeltmen iyi olur.", len(ham.split()))
    return bulunan[0] if bulunan else ham


def ayarlar() -> dict:
    kul = _adres(os.environ.get("SMTP_KULLANICI", ""))
    ham = os.environ.get("ALICILAR", "")
    for ayrac in (";", "\r", "\n", " ", "\t"):
        ham = ham.replace(ayrac, ",")
    alicilar = [_tek_satir(a) for a in ham.split(",") if _tek_satir(a)]
    return {"sunucu": os.environ.get("SMTP_SUNUCU", "").strip() or "smtp.gmail.com",
            "port": int(os.environ.get("SMTP_PORT", "").strip() or 465),
            "kullanici": kul, "sifre": "".join(os.environ.get("SMTP_SIFRE", "").split()),
            "alicilar": alicilar or ([kul] if kul else [])}


def gonder(konu: str, html_: str, metin: str, a: dict | None = None, smtp_sinifi=None) -> None:
    a = a or ayarlar()
    if not (a["kullanici"] and a["sifre"]):
        raise RuntimeError("SMTP_KULLANICI ve SMTP_SIFRE secret'ları eklenmemiş")
    m = EmailMessage()
    basliklar = {"Subject": _tek_satir(konu), "From": _tek_satir(a["kullanici"]),
                 "To": ", ".join(_tek_satir(x) for x in a["alicilar"]),
                 "Date": formatdate(localtime=False), "Message-ID": make_msgid(domain="konu-takip")}
    for ad, deger in basliklar.items():
        try:
            m[ad] = deger
        except ValueError as e:  # hangi başlığın bozuk olduğunu, değeri göstermeden yaz
            raise ValueError(f"{ad} başlığı geçersiz ({len(deger)} karakter, {len(deger.splitlines())} satır): {e}")
    m.set_content(metin)
    m.add_alternative(html_, subtype="html")
    ctx = ssl.create_default_context()
    if smtp_sinifi is None:
        smtp_sinifi = smtplib.SMTP_SSL if a["port"] == 465 else smtplib.SMTP
    kul = a["kullanici"]
    log.info("SMTP: %s:%s, kullanıcı ...@%s, şifre %d karakter", a["sunucu"], a["port"],
             kul.split("@")[-1] if "@" in kul else "(@ yok)", len(a["sifre"]))
    asama = "bağlanma"
    try:
        if smtp_sinifi is smtplib.SMTP_SSL:
            conn = smtp_sinifi(a["sunucu"], a["port"], context=ctx, timeout=60)
        else:
            conn = smtp_sinifi(a["sunucu"], a["port"], timeout=60)
            if a["port"] != 465:
                asama = "STARTTLS"
                conn.starttls(context=ctx)
        with conn:
            asama = "giriş (kullanıcı adı/uygulama şifresi)"
            conn.login(a["kullanici"], a["sifre"])
            asama = "gönderim"
            conn.send_message(m)
    except Exception as e:
        raise RuntimeError(f"{asama} aşamasında: {type(e).__name__}: {e}") from e
    log.info("E-posta gönderildi (%d alıcı)", len(a["alicilar"]))
