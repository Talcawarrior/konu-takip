import datetime as dt
import json
import smtplib
from pathlib import Path

import pytest

from takip import eposta, kaynaklar
from takip.__main__ import calistir, gonderme_gunu, sirala
from takip.durum import Durum, benzer, kelimeler, url_anahtar
from takip.model import ModelYok, extract_json
from takip.ozet import ozetle

BUGUN = dt.date.today()
D = lambda n=0: (BUGUN - dt.timedelta(days=n)).isoformat()  # noqa: E731
RFC = lambda n=0: (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=n)).strftime("%a, %d %b %Y %H:%M:%S GMT")  # noqa: E731


class R:
    def __init__(self, status=200, content=b"", data=None):
        self.status_code = status
        self.content = content
        self._data = data
        self.text = content.decode("utf-8", "replace") if content else json.dumps(data or {})

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(str(self.status_code))


def bing_xml(items):
    body = "".join(
        f"<item><title>{t}</title><link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;url={u}&amp;c=1</link>"
        f"<description>{d}</description><pubDate>{RFC()}</pubDate><News:Source>Kaynak</News:Source></item>"
        for t, u, d in items)
    return ('<?xml version="1.0" encoding="utf-8" ?><rss version="2.0" xmlns:News="https://www.bing.com/news">'
            f"<channel>{body}</channel></rss>").encode()


class Sess:
    """URL'ye göre sahte cevap."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None, **kw):
        self.calls.append(url)
        for key, resp in self.routes.items():
            if key in url:
                return resp() if callable(resp) else resp
        return R(404, b"yok")

    def post(self, url, **kw):
        return R(404, b"yok")


# ---------------------------------------------------------------------------- durum / tekrarlar
def test_url_key_strips_tracking():
    assert url_anahtar("https://www.Electrek.co/a/b/?utm_source=x&id=3") == "electrek.co/a/b?id=3"
    assert url_anahtar("https://electrek.co/a/b") == url_anahtar("http://m.electrek.co/a/b/amp/")


def test_title_similarity():
    a = set(kelimeler("CATL begins mass production of sodium-ion batteries"))
    b = set(kelimeler("CATL Begins Mass Production Of Sodium-Ion Batteries - Reuters"))
    c = set(kelimeler("BYD sodium-ion storage system passes UL fire test"))
    assert benzer(a, b) and not benzer(a, c)
    assert benzer(set(kelimeler("宁德时代钠离子电池量产")), set(kelimeler("宁德时代钠离子电池量产 新闻")))


def test_dedup_within_and_across_runs(tmp_path):
    st = Durum(tmp_path)
    ks = [{"url": "https://a.com/x?utm_source=1", "baslik": "CATL begins mass production of sodium-ion cells"},
          {"url": "https://a.com/x", "baslik": "farklı başlık ama aynı adres"},
          {"url": "https://b.com/y", "baslik": "CATL Begins Mass Production of Sodium-Ion Cells"},
          {"url": "https://c.com/z", "baslik": "Patent", "aile": "77"},
          {"url": "https://d.com/z", "baslik": "Patent başka ülke", "aile": "77"},
          {"url": "https://e.com/q", "baslik": "Germany raises balcony solar limit to 800 watts"}]
    yeni = st.ayikla(ks)
    assert [k["url"] for k in yeni] == ["https://a.com/x?utm_source=1", "https://c.com/z", "https://e.com/q"]
    st.isaretle(yeni)
    st.kaydet()
    st2 = Durum(tmp_path)
    tekrar = [{"url": "https://f.com/1", "baslik": "CATL begins mass production of sodium ion cells"},
              {"url": "https://e.com/q?utm_medium=mail", "baslik": "yeni başlık"},
              {"url": "https://g.com/2", "baslik": "x", "aile": "77"},
              {"url": "https://h.com/3", "baslik": "Netherlands approves plug-in solar for renters"}]
    assert [k["url"] for k in st2.ayikla(tekrar)] == ["https://h.com/3"]


def test_old_state_pruned(tmp_path):
    st = Durum(tmp_path)
    st.isaretle([{"url": "https://a.com/1", "baslik": "eski haber başlığı burada"}], gun="2000-01-01")
    st.bildirildi("K", ["eski"], gun="2000-01-01")
    st.kaydet()
    st2 = Durum(tmp_path)
    assert st2.gorulen["url"] == {} and st2.gorulen["baslik"] == [] and st2.bildirilen == {"K": []}


# ---------------------------------------------------------------------------- kaynaklar
def test_bing_parses_real_url():
    s = Sess({"bing.com": R(200, bing_xml([("Başlık &amp; test", "https%3a%2f%2fnews.example.com%2fa%3fb%3d1",
                                             "özet &lt;b&gt;kalın&lt;/b&gt;")]))})
    ks = kaynaklar.bing_news(s, "sodium-ion", "zh-CN")
    assert ks[0]["url"] == "https://news.example.com/a?b=1" and ks[0]["baslik"] == "Başlık & test"
    assert ks[0]["ozet"] == "özet kalın" and ks[0]["kaynak"] == "Kaynak" and ks[0]["tarih"] == D()
    assert "mkt=zh-HK" in s.calls[0]


def test_rss_and_atom_with_leading_space():
    rss = b"\n  <?xml version='1.0'?><rss><channel><item><title>T1</title><link>https://x.com/1</link>" \
          b"<pubDate>" + RFC().encode() + b"</pubDate><description>d</description></item></channel></rss>"
    atom = (b"<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom'><entry><title>T2</title>"
            b"<link rel='alternate' href='https://y.com/2'/><updated>" + D().encode() + b"T10:00:00Z</updated>"
            b"<summary>s</summary></entry></feed>")
    assert kaynaklar.rss(Sess({"x": R(200, rss)}), "https://x/feed", "X")[0]["url"] == "https://x.com/1"
    a = kaynaklar.rss(Sess({"y": R(200, atom)}), "https://y/feed", "Y")[0]
    assert a["url"] == "https://y.com/2" and a["tarih"] == D()
    assert kaynaklar.rss(Sess({}), "https://z/feed", "Z") == []


def test_keyword_match():
    assert kaynaklar.eslesir({"baslik": "Neues BALKONKRAFTWERK Gesetz", "ozet": ""}, ["balkonkraftwerk"])
    assert not kaynaklar.eslesir({"baslik": "Lithium prices", "ozet": "nothing"}, ["sodium-ion"])


OPS_JSON = {"ops:world-patent-data": {"ops:biblio-search": {"ops:search-result": {"exchange-documents": [
    {"exchange-document": {
        "@country": "CN", "@doc-number": "223456789", "@kind": "U", "@family-id": "900",
        "bibliographic-data": {
            "invention-title": [{"@lang": "en", "$": "Sodium ion battery pack"}, {"@lang": "zh", "$": "钠离子电池包"}],
            "parties": {"applicants": {"applicant": [
                {"@data-format": "epodoc", "applicant-name": {"name": {"$": "CATL"}}}]}},
            "publication-reference": {"document-id": [{"@document-id-type": "docdb", "date": {"$": "20261201"}}]}},
        "abstract": {"@lang": "en", "p": {"$": "A pack with sodium cells."}}}},
    {"exchange-document": {
        "@country": "US", "@doc-number": "2026123", "@kind": "A1",
        "bibliographic-data": {"invention-title": {"@lang": "en", "$": "Balcony solar mount"},
                               "publication-reference": {"document-id": {"date": {"$": "20261202"}}}}}}]}}}}


def test_epo_patents_parsed():
    class S(Sess):
        def post(self, url, **kw):
            return R(200, data={"access_token": "t"})

    s = S({"published-data/search": R(200, b"{}", OPS_JSON)})
    ps = kaynaklar.patentler(s, 'ta="sodium ion"', D(7), "k", "s")
    assert ps[0]["tur"] == "faydalı model" and ps[0]["baslik"] == "Sodium ion battery pack (CATL)"
    assert ps[0]["tarih"] == "2026-12-01" and ps[0]["aile"] == "900" and "CN223456789U" in ps[0]["url"]
    assert ps[1]["tur"] == "patent" and ps[1]["aile"] is None
    assert kaynaklar.patentler(s, 'ta="x"', D(7), None, None) == []


# ---------------------------------------------------------------------------- özet
class FakeModel:
    def __init__(self, cevap=None, hata=None):
        self.cevap, self.hata, self.istek, self.son = cevap, hata, 0, None

    def json_sor(self, sistem, kullanici, max_tokens=8000):
        self.istek += 1
        self.son = kullanici
        if self.hata:
            raise self.hata
        return self.cevap(kullanici) if callable(self.cevap) else self.cevap


KS = [{"tur": "haber", "baslik": f"Haber {i}", "url": f"https://n.com/{i}", "kaynak": "N", "tarih": D()}
      for i in range(1, 6)]


def test_ozet_maps_ids_and_ignores_bad():
    m = FakeModel({"genel": "Genel", "onemli": [{"ids": [2, 3, 99], "baslik": "B", "ozet": "Ö", "kategori": "Pazar",
                                                 "onem": "4"}, {"ids": ["x"]}, "bozuk"],
                   "diger": [3, {"id": 5, "baslik": "Türkçe başlık"}, "7", {"id": 4}]})
    s = ozetle(m, {"ad": "K"}, KS, gecmis=["2026-12-01: Eski gelişme"])
    assert [k["url"] for k in s["onemli"][0]["kayitlar"]] == ["https://n.com/2", "https://n.com/3"]
    assert s["onemli"][0]["onem"] == 4 and len(s["onemli"]) == 1
    assert [k["url"] for k in s["diger"]] == ["https://n.com/5", "https://n.com/4"]
    assert s["diger"][0]["baslik_tr"] == "Türkçe başlık" and "baslik_tr" not in s["diger"][1]
    h = eposta.html_govde("B", [{"konu": "K", "sonuc": s}])
    assert ">Türkçe başlık</a>" in h and 'title="Haber 5"' in h
    assert "Eski gelişme" in m.son and "<kayitlar>" in m.son


def test_ozet_fallback_without_model():
    s = ozetle(FakeModel(hata=ModelYok("anahtar yok")), {"ad": "K"}, KS)
    assert not s["model"] and len(s["diger"]) == 5 and "anahtar yok" in s["not"]


def test_extract_json():
    assert extract_json('<think>..</think>```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sonuç: {"a": {"b": 2}} bitti') == {"a": {"b": 2}}


# ---------------------------------------------------------------------------- e-posta
def test_html_escapes_and_blocks_bad_links():
    k = {"tur": "haber", "baslik": "<script>x</script>", "url": "javascript:alert(1)", "kaynak": "K", "tarih": D()}
    s = {"genel": "<b>g</b>", "onemli": [{"baslik": "<i>b</i>", "ozet": "ö", "kategori": "Türkiye", "onem": 5,
                                          "kayitlar": [k]}], "diger": []}
    h = eposta.html_govde("Başlık", [{"konu": "K", "sonuc": s}])
    assert "<script>" not in h and "javascript:" not in h and "&lt;b&gt;g&lt;/b&gt;" in h


def test_send_uses_smtp(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, context=None, timeout=None):
            sent["host"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, u, p):
            sent["login"] = (u, p)

        def send_message(self, m):
            sent["to"] = m["To"]

    monkeypatch.setenv("SMTP_KULLANICI", "ben@example.com")
    monkeypatch.setenv("SMTP_SIFRE", "abcd efgh ijkl mnop")
    monkeypatch.setenv("ALICILAR", "a@example.com; b@example.com")
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    eposta.gonder("Konu", "<p>h</p>", "m")
    assert sent == {"host": ("smtp.gmail.com", 465), "login": ("ben@example.com", "abcdefghijklmnop"),
                    "to": "a@example.com, b@example.com"}
    monkeypatch.delenv("SMTP_SIFRE")
    with pytest.raises(RuntimeError):
        eposta.gonder("Konu", "h", "m")


# ---------------------------------------------------------------------------- uçtan uca
YAML = """
konular:
  - ad: Sodyum
    haber_aramalari: [{ q: "sodium-ion", pazar: en-US }]
    anahtar_kelimeler: ["sodium-ion"]
    makale_aramasi: ""
siteler:
  - { ad: Site, rss: "https://site.example/feed" }
ayar: { siklik: SIKLIK, haftalik_gun: GUN }
"""


def kur(tmp_path, siklik="gunluk", gun="pazartesi"):
    (tmp_path / "konular.yaml").write_text(YAML.replace("SIKLIK", siklik).replace("GUN", gun), encoding="utf-8")
    site = (b"<rss><channel>"
            b"<item><title>CATL sodium-ion plant opens</title><link>https://site.example/1</link><pubDate>"
            + RFC().encode() + b"</pubDate></item>"
            b"<item><title>Lithium news</title><link>https://site.example/2</link></item></channel></rss>")
    bing = bing_xml([("CATL Sodium-Ion Plant Opens", "https%3a%2f%2fother.example%2f9", "aynı haber"),
                     ("BYD sodium-ion fire test", "https%3a%2f%2fother.example%2f10", "d")])
    return Sess({"site.example": R(200, site), "bing.com": R(200, bing), "news.google.com": R(200, b"<rss/>")})


def cevap(kullanici):
    satirlar = [json.loads(l) for l in kullanici.split("<kayitlar>\n")[1].split("\n</kayitlar>")[0].splitlines()]
    return {"genel": "g", "onemli": [{"ids": [satirlar[0]["id"]], "baslik": satirlar[0]["baslik"], "ozet": "ö",
                                      "kategori": "Üretim", "onem": 4}],
            "diger": [s["id"] for s in satirlar[1:]]}


def test_end_to_end_no_repeats(tmp_path):
    sess, giden = kur(tmp_path), []
    m = FakeModel(cevap)
    assert calistir([], kok=tmp_path, sess=sess, model=m, gonder=lambda *a: giden.append(a)) == 0
    metin = giden[0][2]
    assert "catl sodium-ion plant opens" in metin.lower() and "BYD sodium-ion fire test" in metin
    # site ve Bing'deki aynı haber tek kayıt
    assert "Lithium news" not in metin and metin.count("site.example/1") + metin.count("other.example/9") == 1
    assert (tmp_path / "arsiv" / f"{D()}.md").exists()
    bil = json.loads((tmp_path / "state" / "bildirilen.json").read_text())
    assert bil["Sodyum"][0]["baslik"].lower() == "catl sodium-ion plant opens"
    # ikinci gün aynı haberler: e-postada tekrar yok, model çağrılmaz
    giden.clear()
    assert calistir([], kok=tmp_path, sess=kur(tmp_path), model=m, gonder=lambda *a: giden.append(a)) == 0
    assert m.istek == 1 and "yeni bir gelişme bulunamadı" in giden[0][2]


def test_send_failure_keeps_items(tmp_path):
    def patla(*a):
        raise OSError("smtp kapalı")

    assert calistir([], kok=tmp_path, sess=kur(tmp_path), model=FakeModel(cevap), gonder=patla) == 1
    st = Durum(tmp_path)
    assert st.gorulen["url"] == {} and len(st.bekleyen["Sodyum"]) == 2
    giden = []
    assert calistir([], kok=tmp_path, sess=kur(tmp_path), model=FakeModel(cevap),
                    gonder=lambda *a: giden.append(a)) == 0
    assert "CATL" in giden[0][2]


def test_weekly_collects_then_sends(tmp_path):
    gunler = ["pazartesi", "salı", "çarşamba", "perşembe", "cuma", "cumartesi", "pazar"]
    baska = gunler[(BUGUN.weekday() + 1) % 7]
    giden = []
    assert calistir([], kok=tmp_path, sess=kur(tmp_path, "haftalik", baska), model=FakeModel(cevap),
                    gonder=lambda *a: giden.append(a)) == 0
    assert giden == [] and len(Durum(tmp_path).bekleyen["Sodyum"]) == 2
    assert calistir(["--simdi"], kok=tmp_path, sess=kur(tmp_path, "haftalik", baska), model=FakeModel(cevap),
                    gonder=lambda *a: giden.append(a)) == 0
    assert "Haftalık" in giden[0][0] and Durum(tmp_path).bekleyen["Sodyum"] == []
    assert gonderme_gunu({"ayar": {"siklik": "haftalik", "haftalik_gun": baska}}, BUGUN) is False


def test_dry_run_changes_nothing(tmp_path):
    assert calistir(["--deneme"], kok=tmp_path, sess=kur(tmp_path), model=FakeModel(cevap),
                    gonder=lambda *a: pytest.fail("gönderilmemeli")) == 0
    assert (tmp_path / "arsiv" / "onizleme.html").exists() and not (tmp_path / "state").exists()


def test_sort_keyword_first():
    ks = [{"baslik": "x", "ozet": "", "tarih": D()}, {"baslik": "sodium-ion y", "ozet": "", "tarih": D(3)}]
    assert sirala(ks, ["sodium-ion"])[0]["baslik"] == "sodium-ion y"


def test_real_config_is_valid():
    import yaml
    a = yaml.safe_load((Path(__file__).resolve().parents[1] / "konular.yaml").read_text(encoding="utf-8"))
    assert len(a["konular"]) >= 2 and all(s["rss"].startswith("https://") for s in a["siteler"])
    for k in a["konular"]:
        assert k["ad"] and k["anahtar_kelimeler"] and all(h["q"] and h["pazar"] for h in k["haber_aramalari"])


# ---------------------------------------------------------------------------- mevzuat
def test_resmi_gazete_index_parsed():
    sayfa = ('<html><body><a href="20261205.pdf"></a>'
             '<a href="20261205-10.htm">–– Elektrik Piyasası Dengeleme ve Uzlaştırma Yönetmeliğinde Değişiklik</a>'
             '<a href="http://www.resmigazete.gov.tr/main.aspx?home=x">a - Yargı İlânları</a>'
             '<a href="20261205-12.pdf">–– Enerji Piyasası Düzenleme Kurulunun Kararları</a></body></html>')
    bugun = BUGUN.strftime("%Y%m%d")
    s = Sess({f"{bugun}.htm": R(200, sayfa.encode("cp1254"))})
    ks = kaynaklar.resmi_gazete(s, D())
    assert [k["baslik"] for k in ks] == ["Elektrik Piyasası Dengeleme ve Uzlaştırma Yönetmeliğinde Değişiklik",
                                         "Enerji Piyasası Düzenleme Kurulunun Kararları"]
    assert ks[0]["url"].endswith(f"/{BUGUN:%Y}/{BUGUN:%m}/20261205-10.htm") and ks[0]["tur"] == "mevzuat"
    assert ks[0]["tarih"] == D()
    assert len(kaynaklar.resmi_gazete(Sess({}), D(2))) == 0  # yayımlanmamış gün: hata değil


def test_federal_register_parsed():
    data = {"results": [{"title": "Hazardous Materials", "type": "Proposed Rule", "publication_date": D(),
                         "html_url": "https://www.federalregister.gov/documents/x", "abstract": "a",
                         "agencies": [{"name": "PHMSA"}]}]}
    ks = kaynaklar.federal_register(Sess({"federalregister": R(200, b"{}", data)}), '"sodium-ion"', D(7))
    assert ks[0]["baslik"] == "Hazardous Materials (Proposed Rule)" and "PHMSA" in ks[0]["kaynak"]
    assert kaynaklar.federal_register(Sess({}), "", D(7)) == []


def test_feed_dates_iso_and_dc():
    from takip.kaynaklar import _date
    assert _date("2026-12-07") == "2026-12-07" and _date("2026-12-07T10:00:00Z") == "2026-12-07"
    assert _date("Mon, 07 Dec 2026 00:00:00 +0100") == "2026-12-06" and _date("bozuk") is None


def test_mevzuat_first_and_old_items_dropped(tmp_path):
    ks = [{"baslik": "sodium-ion x", "ozet": "", "tarih": D(), "tur": "haber"},
          {"baslik": "Yönetmelik", "ozet": "", "tarih": D(2), "tur": "mevzuat"}]
    assert sirala(ks, ["sodium-ion"])[0]["tur"] == "mevzuat"


# ---------------------------------------------------------------------------- model sağlayıcıları
class MSess:
    def __init__(self, cevaplar):
        self.cevaplar, self.posts = list(cevaplar), []

    def get(self, *a, **k):
        return R(404, b"")

    def post(self, url, headers=None, data=None, timeout=None):
        self.posts.append((url, headers, json.loads(data)))
        return self.cevaplar.pop(0)


def ok(icerik):
    return R(200, b"x", {"choices": [{"message": {"content": icerik}}]})


def test_openrouter_model():
    from takip.model import Model
    s = MSess([R(400, b"response_format not supported"), ok('{"b": 2}')])
    m = Model(sess=s, key="or-key", bekle=lambda x: None)
    assert m.saglayici == "openrouter" and m.json_sor("s", "u") == {"b": 2}
    assert s.posts[0][0] == "https://openrouter.ai/api/v1/chat/completions"
    assert "response_format" not in s.posts[1][2]
    assert not Model(sess=s, key="").var


def test_json_in_reasoning_field_and_empty_content():
    from takip.model import Model
    bos = R(200, b"x", {"model": "m:free", "choices": [{"finish_reason": "length", "message": {"content": ""}}]})
    dus = R(200, b"x", {"choices": [{"message": {"content": None, "reasoning": 'tamam {"c": 3}'}}]})
    s = MSess([bos, dus])
    m = Model(sess=s, key="k", bekle=lambda x: None)
    m._zincir = ["a:free", "b:free"]
    assert m.json_sor("s", "u") == {"c": 3}
    assert s.posts[1][2]["model"] == "openrouter/free" and s.posts[0][2]["reasoning"] == {"effort": "low"}


def test_secretlardaki_satir_sonlari_basligi_bozmaz(monkeypatch):
    from takip import eposta
    monkeypatch.setenv("SMTP_KULLANICI", " ben@gmail.com\r\n")
    monkeypatch.setenv("SMTP_SIFRE", "abcd efgh\nijkl mnop")
    monkeypatch.setenv("ALICILAR", "x@a.com\ny@b.com; z@c.com")
    a = eposta.ayarlar()
    assert a["kullanici"] == "ben@gmail.com" and a["sifre"] == "abcdefghijklmnop"
    assert a["alicilar"] == ["x@a.com", "y@b.com", "z@c.com"]
    giden = []

    class F:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def send_message(self, m): giden.append(m)

    eposta.gonder("Günlük  gelişmeler\n(2026-12-09)", "<p>x</p>", "x", a, smtp_sinifi=F)
    assert giden[0]["Subject"] == "Günlük gelişmeler (2026-12-09)"


def test_smtp_kullanicida_fazladan_satir(monkeypatch):
    from takip import eposta
    monkeypatch.setenv("SMTP_KULLANICI", "Fatih\nfatih.d@gmail.com\nabcd efgh ijkl mnop")
    monkeypatch.delenv("ALICILAR", raising=False)
    a = eposta.ayarlar()
    assert a["kullanici"] == "fatih.d@gmail.com" and a["alicilar"] == ["fatih.d@gmail.com"]
