# Konu takip

Seçtiğin konulardaki dünyadaki gelişmeleri her gün toplar, tekrarları ayıklar, Türkçe özetler ve e-postayla gönderir.
Hazır gelen konular **sodyum iyon piller** ve **balkon GES (tak-çalıştır güneş sistemleri)**. Konuları
`konular.yaml` dosyasından değiştirebilir, yeni konu ekleyebilirsin.

Her şey GitHub'ın sunucularında ücretsiz çalışır; bilgisayarının açık olması gerekmez.

## Neler taranır

| Kaynak | Ne verir |
|---|---|
| Bing Haberler ve Google Haberler | Her dilde ve ülkede haberler: İngilizce, Almanca, Fransızca, İtalyanca, İspanyolca, Çince, Japonca, Türkçe. Aramalarda şirket adları (CATL, BYD, HiNa...) ve mevzuat terimleri de var. |
| 41 uzman site | Pil, güneş enerjisi ve enerji haber sitelerinin RSS akışları (Energy-Storage.news, pv magazine'in 8 ülke baskısı, CnEVPost, electrive, Solarserver, heise, Yeşil Haber, Enerji Günlüğü...). Konuyla ilgili haberler anahtar kelimelerle seçilir. |
| Resmî gazeteler | Kanun, yönetmelik ve kararlar: **T.C. Resmî Gazete** (EPDK kararları dahil), **AB Resmî Gazetesi** ve Komisyon teklifleri (EUR-Lex), **Almanya Bundesgesetzblatt**, **ABD Federal Register**. Konuyla ilgili olanlar geniş bir kelime listesiyle seçilir, ilgisizleri model eler. ABD eyalet yasaları ve Çin politikaları haber aramalarıyla takip edilir. |
| OpenAlex ve arXiv | Bilimsel makaleler: dergiler, ChemRxiv ve arXiv ön baskıları. |
| Avrupa Patent Ofisi (EPO OPS) | Dünya genelinde yeni patent ve **faydalı model** yayınları (Çin, Almanya, Japonya, Kore, Türkiye dahil). İsteğe bağlı, ücretsiz kayıt gerekir. |

## Aynı haber iki kez gelmez

1. **Adres:** Gönderilen her haberin adresi 120 gün saklanır; aynı adres tekrar gelirse atlanır (`utm_` gibi izleme
   ekleri fark yaratmaz).
2. **Başlık:** Başlığı daha önce görülmüş bir haberin başlığına çok benzeyen haber (aynı haberi başka bir site
   yayınladıysa) atlanır. Aynı buluşun farklı ülkelerdeki patentleri tek kayıt sayılır.
3. **Konu:** Son 45 günde bildirilen gelişmeler modele gösterilir. Model aynı olayı yeni bilgi yoksa tekrar yazmaz;
   yeni bir rakam ya da aşama varsa "Güncelleme:" diye yazar.

E-posta gönderilemezse hiçbir haber "görüldü" sayılmaz, ertesi gün tekrar denenir.

## Kurulum (bir kez)

Bütün anahtarlar GitHub'da **Settings → Secrets and variables → Actions → New repository secret** ile eklenir.
Anahtarları sohbete, e-postaya ya da dosyalara yazma.

### 1. Gmail uygulama şifresi (zorunlu)

Normal Gmail şifren çalışmaz; Google'ın verdiği 16 haneli "uygulama şifresi" gerekir.

1. Google hesabında **2 adımlı doğrulama** açık olmalı (myaccount.google.com → Güvenlik).
2. myaccount.google.com/apppasswords sayfasına gir, bir ad yaz (ör. "konu takip"), **Oluştur**'a bas.
3. Çıkan 16 harfi kopyala.

| Secret | Değer |
|---|---|
| `SMTP_KULLANICI` | Gmail adresin |
| `SMTP_SIFRE` | 16 haneli uygulama şifresi |
| `ALICILAR` | İsteğe bağlı. E-postanın gideceği adresler, virgülle ayrılmış. Boşsa kendi adresine gelir. |

Gmail dışı bir hesap için `SMTP_SUNUCU` ve `SMTP_PORT` secret'larını da ekle (Outlook: `smtp-mail.outlook.com`, `587`).

### 2. Yapay zekâ anahtarı (önerilir)

Özetleri bir yapay zekâ modeli yazar. İki seçenek var; ikisi de eklenirse OpenCode kullanılır.

**OpenCode (önerilen):**
1. opencode.ai/console adresinde oturum aç, **Billing** bölümünden kredi yükle (en düşük tutar yeter).
2. **Account → Personal API keys → Add API key** ile anahtar oluştur (`oc_sk_...`).
3. Anahtarı `OPENCODE_API_KEY` secret'ı olarak ekle.

Varsayılan model GLM-5.3-Flash (1 milyon token için girdi 0,15 $, çıktı 0,50 $). Günde iki istek yapılır; aylık
maliyet yaklaşık 0,5 $ civarındadır. Console'daki **Budgets** ile aylık üst sınır koyabilirsin. Modeli değiştirmek
için Settings → Secrets and variables → Actions → **Variables** sekmesinde `OPENCODE_MODELLER` değişkeni oluştur
(ör. `deepseek-v4.1-flash,glm-5.3`). OpenCode'un ücretsiz modelleri yalnızca OpenCode uygulamasının içinden
çalıştığı için burada kullanılamaz.

**OpenRouter (ücretsiz):** openrouter.ai → Settings → Keys sayfasında anahtar oluştur, `OPENROUTER_API_KEY`
secret'ı olarak ekle. openrouter.ai/settings/privacy sayfasında ücretsiz modellere izin verilmiş olmalı.

Hiçbir anahtar yoksa e-posta yine gelir, ama özet yerine haber başlıkları listelenir.

### 3. Patent ve faydalı model (isteğe bağlı)

1. developers.epo.org adresinde ücretsiz hesap aç.
2. **My Apps → Add a new App** ile bir uygulama oluştur.
3. Verilen **Consumer Key** ve **Consumer Secret** değerlerini `EPO_OPS_KEY` ve `EPO_OPS_SECRET` secret'ları olarak ekle.

Bu anahtarlar yoksa patent araması atlanır, geri kalanı çalışır.

### 4. İlk çalıştırma

**Actions → "Konu takip" → Run workflow**. Birkaç dakika içinde e-posta gelir. Bundan sonra her sabah 06:41
civarında (Türkiye saati) kendiliğinden gelir. Gelen kutunda yoksa Spam klasörüne bak ve "Spam değil" de.

## Konuları değiştirmek

GitHub'da `konular.yaml` dosyasını aç, kalem simgesine bas, düzenle, **Commit changes**. Her konuda:

- `haber_aramalari`: aranacak ifadeler ve ülke/dil (`pazar`).
- `anahtar_kelimeler`: uzman sitelerden hangi haberlerin bu konuya ait olduğu.
- `makale_aramasi`, `patent_aramasi`: bilimsel makale ve patent araması.
- `mevzuat`: resmî gazetelerde aranacak kelimeler (Türkçe, İngilizce, Almanca) ve ABD Federal Register araması.
- `odak` ve `haric`: neyin önemli sayılacağı, neyin eleneceği (ör. indirim haberleri).

E-postayı haftada bir almak için en alttaki `siklik: gunluk` satırını `siklik: haftalik` yap. Haberler yine her
gün toplanır, e-posta seçtiğin günde tek seferde gelir.

## Başkasıyla paylaşmak

Bu depoyu **Settings → General → Template repository** ile şablon yap. Paylaştığın kişi **Use this template →
Create a new repository** ile kendi kopyasını oluşturur, kendi secret'larını ekler, kendi konularını yazar. Herkes
kendi anahtarını kullandığı için kimsenin sınırı bölünmez.

Kopya oluşturulduktan sonra `state/` ve `arsiv/` klasörlerini silmek, yeni kişinin temiz başlamasını sağlar.

## Klasörler

| Yer | İçerik |
|---|---|
| `konular.yaml` | Konular, uzman siteler, sıklık |
| `arsiv/` | Gönderilen her e-postanın metin hali (`GÜN.md`) |
| `state/` | Görülen haberler, bildirilen gelişmeler, haftalık modda bekleyen haberler |
| `takip/` | Kod |

## Sınırlar

- Özetler yapay zekâ modelleriyle yazılır; önemli bir karar vermeden önce bağlantıdaki asıl kaynağı oku.
- Bazı siteler zaman zaman RSS akışını kapatabilir; o site o gün atlanır, kayıtta uyarı görünür.
- Gizli (private) depoda GitHub ayda 2000 ücretsiz dakika verir; bu iş günde 2–3 dakika kullanır. Açık (public)
  depoda sınır yoktur.
