"""Haber ve makale kaynakları. Her kaynak hata verirse boş liste döner; diğerleri çalışmaya devam eder.

- Bing Haberler RSS: her dilde/ülkede haber, gerçek haber adresi ve kısa özet verir.
- Google Haberler RSS: yedek; bazı sunuculardan erişimi engelliyor.
- OpenAlex: dergi makaleleri ve ön baskılar (arXiv, ChemRxiv dahil), anahtar gerektirmez.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import html
import logging
import re
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, quote_plus, urlparse

import requests

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (compatible; konu-takip/1.0)"


def _clean(t: str | None, limit: int = 400) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", t or ""))
    t = " ".join(t.split())
    return t[:limit]


def _date(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return email.utils.parsedate_to_datetime(s).astimezone(dt.timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return None


_KONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xml(content: bytes):
    """Baştaki boşluklar ve geçersiz kontrol karakterleri yüzünden bozulan akışları da okur."""
    return ET.fromstring(_KONTROL.sub(b"", content.lstrip()))


def _bing_target(link: str) -> str:
    """Bing yönlendirme adresinden gerçek haber adresini çıkarır."""
    try:
        q = parse_qs(urlparse(link).query)
        if q.get("url"):
            return q["url"][0]
    except ValueError:
        pass
    return link


def bing_news(sess, q: str, pazar: str = "en-US") -> list[dict]:
    mkt = "zh-HK" if pazar == "zh-CN" else pazar  # Bing'in Çin pazarı ana sayfaya yönlendiriyor
    url = f"https://www.bing.com/news/search?q={quote_plus(q)}&format=rss&mkt={quote_plus(mkt)}&setlang={pazar[:2]}"
    try:
        r = sess.get(url, timeout=30, headers={"User-Agent": UA})
        r.raise_for_status()
        root = _xml(r.content)
    except (requests.RequestException, ET.ParseError) as e:
        log.warning("Bing (%s, %s) okunamadı: %s", q, pazar, type(e).__name__)
        return []
    out = []
    for it in root.iter("item"):
        src = None
        for ch in it:
            if ch.tag.endswith("}Source") or ch.tag == "Source":
                src = (ch.text or "").strip()
        link = _bing_target(it.findtext("link") or "")
        if not link.startswith("http"):
            continue
        out.append({"tur": "haber", "baslik": _clean(it.findtext("title"), 300), "url": link,
                    "ozet": _clean(it.findtext("description")), "kaynak": src or urlparse(link).netloc,
                    "tarih": _date(it.findtext("pubDate")), "dil": pazar})
    return out


def google_news(sess, q: str, pazar: str = "en-US") -> list[dict]:
    lang, _, country = pazar.partition("-")
    country = country or "US"
    ceid_lang = {"zh": "zh-Hans"}.get(lang, lang)
    url = (f"https://news.google.com/rss/search?q={quote_plus(q)}+when:7d&hl={pazar}&gl={country}"
           f"&ceid={country}:{ceid_lang}")
    try:
        r = sess.get(url, timeout=30, headers={"User-Agent": UA})
        if r.status_code != 200 or not r.content.lstrip().startswith(b"<"):
            return []
        root = _xml(r.content)
    except (requests.RequestException, ET.ParseError):
        return []
    out = []
    for it in root.iter("item"):
        title = _clean(it.findtext("title"), 300)
        src = _clean(it.findtext("source"), 80)
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        out.append({"tur": "haber", "baslik": title, "url": it.findtext("link") or "", "ozet": "",
                    "kaynak": src, "tarih": _date(it.findtext("pubDate")), "dil": pazar})
    return [o for o in out if o["url"].startswith("http")]


def _abstract(inv: dict | None, limit: int = 600) -> str:
    if not inv:
        return ""
    pos = sorted((p, w) for w, ps in inv.items() for p in ps)
    return " ".join(w for _, w in pos)[:limit]


def openalex(sess, q: str, since: str, n: int = 25) -> list[dict]:
    url = "https://api.openalex.org/works"
    params = {"search": q, "filter": f"from_publication_date:{since}", "sort": "publication_date:desc",
              "per_page": n, "select": "id,title,doi,publication_date,primary_location,abstract_inverted_index,"
                                       "cited_by_count"}
    try:
        r = sess.get(url, params=params, timeout=60, headers={"User-Agent": UA})
        r.raise_for_status()
        res = r.json().get("results") or []
    except (requests.RequestException, ValueError) as e:
        log.warning("OpenAlex (%s) okunamadı: %s", q, type(e).__name__)
        return []
    today = dt.date.today().isoformat()
    out = []
    for w in res:
        loc = w.get("primary_location") or {}
        link = w.get("doi") or loc.get("landing_page_url") or w.get("id")
        pub = w.get("publication_date")
        if not link or not w.get("title"):
            continue
        out.append({"tur": "makale", "baslik": _clean(w["title"], 300), "url": link,
                    "ozet": _abstract(w.get("abstract_inverted_index")),
                    "kaynak": ((loc.get("source") or {}).get("display_name") or "")[:80],
                    # gelecek tarihli dergi sayıları bugün sayılır
                    "tarih": min(pub, today) if pub else None, "dil": "en"})
    return out


# ---------------------------------------------------------------------------- site RSS akışları
_ATOM = "{http://www.w3.org/2005/Atom}"


def rss(sess, url: str, ad: str) -> list[dict]:
    """RSS 2.0 ya da Atom akışı. Konu süzmesi sonra anahtar kelimelerle yapılır."""
    try:
        r = sess.get(url, timeout=30, headers={"User-Agent": UA})
        r.raise_for_status()
        root = _xml(r.content)
    except (requests.RequestException, ET.ParseError) as e:
        log.warning("%s akışı okunamadı: %s", ad, type(e).__name__)
        return []
    out = []
    for it in root.iter("item"):
        link = (it.findtext("link") or "").strip()
        if link.startswith("http"):
            out.append({"tur": "haber", "baslik": _clean(it.findtext("title"), 300), "url": link,
                        "ozet": _clean(it.findtext("description")), "kaynak": ad,
                        "tarih": _date(it.findtext("pubDate")), "dil": ""})
    for it in root.iter(_ATOM + "entry"):
        link = ""
        for l in it.findall(_ATOM + "link"):
            if l.get("rel", "alternate") == "alternate":
                link = l.get("href", "")
        upd = it.findtext(_ATOM + "published") or it.findtext(_ATOM + "updated") or ""
        if link.startswith("http"):
            out.append({"tur": "haber", "baslik": _clean(it.findtext(_ATOM + "title"), 300), "url": link,
                        "ozet": _clean(it.findtext(_ATOM + "summary") or it.findtext(_ATOM + "content")),
                        "kaynak": ad, "tarih": upd[:10] or None, "dil": ""})
    return out


def eslesir(kayit: dict, kelimeler: list[str]) -> bool:
    t = f"{kayit.get('baslik', '')} {kayit.get('ozet', '')}".lower()
    return any(k.lower() in t for k in kelimeler)


# ---------------------------------------------------------------------------- arXiv ön baskılar
def arxiv(sess, q: str, since: str, n: int = 30) -> list[dict]:
    terms = " AND ".join(f'all:"{w}"' if " " in w else f"all:{w}" for w in [q])
    try:
        r = sess.get("https://export.arxiv.org/api/query", timeout=60, headers={"User-Agent": UA},
                     params={"search_query": terms, "sortBy": "submittedDate", "sortOrder": "descending",
                             "max_results": n})
        r.raise_for_status()
        root = _xml(r.content)
    except (requests.RequestException, ET.ParseError) as e:
        log.warning("arXiv (%s) okunamadı: %s", q, type(e).__name__)
        return []
    out = []
    for e in root.iter(_ATOM + "entry"):
        pub = (e.findtext(_ATOM + "published") or "")[:10]
        if pub and pub < since:
            continue
        link = (e.findtext(_ATOM + "id") or "").strip()
        if link.startswith("http"):
            out.append({"tur": "makale", "baslik": _clean(e.findtext(_ATOM + "title"), 300),
                        "url": re.sub(r"v\d+$", "", link), "ozet": _clean(e.findtext(_ATOM + "summary"), 600),
                        "kaynak": "arXiv", "tarih": pub or None, "dil": "en"})
    return out


# ---------------------------------------------------------------------------- patent ve faydalı model (EPO OPS)
OPS = "https://ops.epo.org/3.2"


def _ops_token(sess, key: str, secret: str) -> str | None:
    try:
        r = sess.post(f"{OPS}/auth/accesstoken", auth=(key, secret), timeout=30,
                      data={"grant_type": "client_credentials"})
        if r.status_code != 200:
            log.warning("EPO OPS girişi reddedildi (HTTP %s): anahtarları kontrol et", r.status_code)
            return None
        return r.json().get("access_token")
    except (requests.RequestException, ValueError) as e:
        log.warning("EPO OPS'a bağlanılamadı: %s", type(e).__name__)
        return None


def _v(x):
    """OPS JSON'unda {"$": değer} kalıbı."""
    if isinstance(x, dict):
        return x.get("$")
    return x


def _liste(x):
    return x if isinstance(x, list) else ([x] if x else [])


def patentler(sess, cql: str, since: str, key: str | None, secret: str | None, n: int = 50) -> list[dict]:
    """Yayın tarihi `since` sonrası patent ve faydalı modeller. Anahtar yoksa boş döner."""
    if not (key and secret and cql):
        return []
    tok = _ops_token(sess, key, secret)
    if not tok:
        return []
    d0 = since.replace("-", "")
    d1 = dt.date.today().strftime("%Y%m%d")
    q = f'({cql}) and pd within "{d0} {d1}"'
    try:
        r = sess.get(f"{OPS}/rest-services/published-data/search/biblio", timeout=60,
                     params={"q": q, "Range": f"1-{n}"},
                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/json"})
        if r.status_code == 404:  # sonuç yok
            return []
        r.raise_for_status()
        docs = (r.json().get("ops:world-patent-data", {}).get("ops:biblio-search", {})
                .get("ops:search-result", {}).get("exchange-documents"))
    except (requests.RequestException, ValueError) as e:
        log.warning("EPO OPS araması başarısız: %s", type(e).__name__)
        return []
    out = []
    for wrap in _liste(docs):
        d = wrap.get("exchange-document") if isinstance(wrap, dict) else None
        if not isinstance(d, dict):
            continue
        ulke, no, tur = d.get("@country", ""), d.get("@doc-number", ""), d.get("@kind", "")
        bib = d.get("bibliographic-data") or {}
        basliklar = _liste(bib.get("invention-title"))
        baslik = next((_v(t) for t in basliklar if isinstance(t, dict) and t.get("@lang") == "en"), None) \
            or next((_v(t) for t in basliklar), None) or f"{ulke}{no}{tur}"
        basvuranlar = _liste(((bib.get("parties") or {}).get("applicants") or {}).get("applicant"))
        sahip = next((_v((a.get("applicant-name") or {}).get("name")) for a in basvuranlar
                      if isinstance(a, dict) and a.get("@data-format") == "epodoc"), None) \
            or next((_v((a.get("applicant-name") or {}).get("name")) for a in basvuranlar if isinstance(a, dict)), "")
        tarih = None
        for di in _liste((bib.get("publication-reference") or {}).get("document-id")):
            if isinstance(di, dict) and _v(di.get("date")):
                v = str(_v(di["date"]))
                tarih = f"{v[:4]}-{v[4:6]}-{v[6:8]}"
                break
        abst = ""
        for a in _liste(d.get("abstract")):
            if isinstance(a, dict) and (a.get("@lang") == "en" or not abst):
                abst = " ".join(str(_v(p)) for p in _liste(a.get("p")) if _v(p))
        aile = d.get("@family-id")
        faydali = tur.upper().startswith("U") or (ulke == "JP" and tur.upper() in ("Y1", "Y2"))
        out.append({"tur": "faydalı model" if faydali else "patent",
                    "baslik": _clean(f"{baslik} ({sahip})" if sahip else str(baslik), 300),
                    "url": f"https://worldwide.espacenet.com/patent/search?q=pn%3D{ulke}{no}{tur}",
                    "ozet": _clean(abst, 600), "kaynak": f"{ulke}{no}{tur}", "tarih": tarih, "dil": "en",
                    "aile": str(aile) if aile else None})
    return out
