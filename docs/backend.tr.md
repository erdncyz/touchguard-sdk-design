# Backend

*[English](backend.md)*

İsteğe bağlı referans backend (arka uç). Yalnızca özet (aggregate) verileri depolayarak ürünün şu sorusuna yanıt verir — *hangi kullanıcı, hangi kurulumda, hangi cihazda, hangi oturumda insan gibi veya bir otomasyon gibi davrandı?*

Backend **isteğe bağlıdır**. SDK, yerel önceliklidir (local-first) ve ağ bağlantısı olmadan da tam işlevseldir.

Uygulanmış ve test edilmiştir: 168 pytest testi, SQLite üzerinde (hızlı test süiti) ve gerçek PostgreSQL 16'ya karşı (geçiş, indeks ve `jsonb` süiti) başarılı (green) durumdadır. Aşağıdaki her bir tasarım ifadesi bir niyeti değil, `backend/` dizinindeki kodu açıklar. Güvenlik özellikleri ve kanıtları [`hardening.md`](hardening.md) dosyasında ayrıntılı olarak belirtilmiştir.

## Çalıştırma

```bash
docker compose up -d api        # veritabanını başlatır, pg_isready'yi bekler, migration yapar, ardından :8000'de sunar
curl localhost:8000/healthz     # {"status":"ok"}
curl localhost:8000/readyz      # {"status":"ready"} — bu veritabanına dokunur
open localhost:8000/ui          # operatör konsolu — girilecek bir anahtar yok, URL yeterli
open localhost:8000/docs        # etkileşimli API, yalnızca production (canlı) dışı ortamlar için

docker compose run --rm api pytest -q           # → 168 passed (başarılı)

# aynı Wi-Fi üzerindeki bir telefondan erişilebilir, gerçek cihaz testi için (bkz. docs/ios.md)
docker compose -f docker-compose.yml -f docker-compose.device.yml up -d api
docker compose logs -f api
docker compose down             # veritabanı birimini de (volume) silmek için -v ekleyin
```

Sıralama ile ilgili bir tuzak: `pytest` **compose veritabanını boşaltır**. Postgres entegrasyon fikstürü, şemasını migration'ı çalıştırarak oluşturur ve `alembic downgrade base` ile geri alır; bu da onu modellerin değil, migration'ın bir testi yapar. Test süitini veritabanını doldurmadan (seed) önce çalıştırın; sonrasında çalıştırırsanız, `docker compose restart api` yeniden migration yapar.

`alembic upgrade head` ayrı bir adıma ihtiyaç duymaz: `api` konteyneri bunu trafiğe hizmet edecek olan aynı imaj içinde uvicorn'dan önce çalıştırır, bu nedenle bir isteğin karşılaştığı şema, o imajın üzerine inşa edildiği şemadır.

### Uçtan uca bir istek gönderme

Compose'un geliştirme ayarlarıyla (`TG_DEV_SHARED_INGEST_KEY=dev-shared-ingest-key`):

```bash
HDRS=$(docker compose run --rm -T -v "$PWD/shared:/shared:ro" api \
  python -m app.cli sign --secret dev-shared-ingest-key \
  --body /shared/test-vectors/payload-example.json \
  --installation-id 8f14e45f-ea16-4c2b-9c1a-5d7f0a3b6e21 | tail -1)

eval curl -X POST localhost:8000/v1/results $HDRS \
  -H "'Content-Type: application/json'" \
  --data-binary @shared/test-vectors/payload-example.json
# → 202 {"status":"accepted","receivedAt":"..."}

curl localhost:8000/v1/users/user_123      # okuma işlemleri kimlik bilgisi (credential) gerektirmez
# → kullanıcı, kurulumları ve sınıflandırma başına sayıları
```

Compose bir **geliştirme (development)** yapılandırmasıdır: `TG_REQUIRE_HTTPS=false`, `TG_ENVIRONMENT=development` ve paylaşılan bir dev (geliştirme) ingest anahtarı (ingest key) ayarlar. Bunların hiçbiri yanlışlıkla production (canlı) ortamına taşınamaz — `TG_ENVIRONMENT` varsayılan olarak `production`dır ve paylaşılan bir ingest anahtarı `environment=production` ile birlikte olduğunda, uygulamanın zayıflatılmış bir durumda başlaması yerine başlatılmayı reddetmesine neden olur.

## Operatör konsolu

`GET /ui` — aşağıdaki uç noktaların (endpoints) bir tarayıcı görünümüdür, aşağıda açıklanan iki silme (erasure) işlemi dışında yalnızca okuma yapar. Üç statik dosya (`app/static/`), derleme (build) adımı yok, bağımlılık yok, veriyi okudukları aynı uygulama tarafından sunulur.

Beş soruyu yanıtlar ve kasıtlı olarak daha fazlasını yanıtlamaz: kaç jest (gesture) vardı, ne türdüler, kaçı insan gibi görünüyordu, kaçı otomasyon gibi görünüyordu ve her biri hangi cihazdan geldi. Bu nedenle, bir filo toplamları satırı, bir cihaz listesi ve — bir cihaz üzerinde — jest dağılımı ile oturum başına bir satır bulunur. API analiz başına çok daha fazlasını taşır (beş sinyal değeri, güven (confidence), saat kayması (clock skew), gizlilik modu (privacy mode)) ve bunların tümü `/docs` adresindedir; otuz sütunlu bir konsol kimsenin okumadığı bir şeydir ve bu sayfanın önceki sürümü, hiçbir operatörün kullanmadığı bir histogram, puan çubukları, sinyal çipleri ve orantısal bir karışım çubuğu barındırıyordu.

Kullanıcıları değil, **cihazları** listeler, çünkü davranışların her zaman bağlı olduğu bir kişi yoktur. Oturumu kapatılmış bir uygulama kullanıcı kimliği (user id) olmadan raporlamaya devam eder, bu nedenle bir kullanıcı listesinde hiç görünemez; yoğun bir filonun yanındaki boş bir kullanıcı listesi, kimsenin giriş yapmadığı bir uygulamanın normal görünümüdür ve "raporlama durdu" şeklinde okunur. `logged out` (oturumu kapatılmış) olarak işaretlenmiş satıra sahip tek bir kurulum (install) listesi, hem ikinci paneli hem de onu görmek için önceden gerekli olan filtreyi ortadan kaldırır.

**Gestures (Jestler) SDK'nın kendi sayımıdır ve bir toplamdan ziyade bir maksimumdur.** Her raporda iki sayı gelir ve bunları karıştırmak kolaydır. `analysis.gestureCount`, analiz penceresinin ne kadar jest tuttuğudur, `maxGestureHistory` (100) ile sınırlandırılmıştır, bu nedenle 400 dokunuşlu (tap) bir oturum sonsuza kadar 100 raporlar; `analysis.totalGesturesObserved` ise oturumun gerçek sayısıdır ve durmaz. Konsol sayacı gösterir — pencere her yoğun oturumu eksik raporlar. Bu hala oturum başına bir `MAX` değeridir ve raporlar üzerinden asla bir `SUM` (toplam) değildir: sayaç bir oturum içinde monotonik olarak artar ve her rapor bunu yeniden belirtir, bu nedenle raporları toplamak, her raporda bir dokunuşu bir kez saymak anlamına gelir. Oturumlar arası oturum başına toplamlar ise toplanır, çünkü her oturum sıfırdan saymaya başlar. Sayaç şemada boş bırakılabilir (nullable) bir alandır, bu nedenle sayaçsız bir rapor çizgi göstermek yerine pencere boyutuna geri döner. `test_gestures_are_the_sdks_own_count_not_the_size_of_its_window` bu aritmetiği doğrular.

**Jest dağılımı zıt bir durumdur: en son ulaştığı şekliyle gösterilir, asla toplanmaz.** `gestureTypeCounts` (dokunma, çift dokunma, uzun basma, kaydırma, sürükleme, kaydırma (scroll), çoklu dokunma, diğer) oturumu değil *pencereyi* sayar ve iptal edilen jestler hariç tutulur. Ardışık raporlar bu nedenle örtüşür: bunları toplamak, her raporda bir dokunuşu bir kez saymak anlamına gelir ve tür başına maksimum bir değer de daha iyi değildir, çünkü pencere kayar ve ilk dokunuşlar onu terk eder. Depolanan verilerde tür başına dürüst bir ömür boyu (lifetime) rakamı yoktur, bu nedenle cihaz görünümü, ne olduğunu söyleyen bir başlık altında (motorun mevcut penceresi) en yeni raporun karışımını yazdırır ve ömür boyu rakamı da onun üzerindeki `Gestures` sayısı olarak kalır. Biri için bir `MAX`'tır ve diğeri için ne bir maksimum ne de bir toplamdır, tam da bu yüzden sayfada ayrı dururlar. Sayfanın dayandığı en yeni-ilk (newest-first) sıralaması da dahil olmak üzere `test_the_gesture_breakdown_is_the_newest_window_and_is_never_added_up` bunu doğrular; `test_a_strict_device_says_the_breakdown_was_not_sent` ise STRICT durumunu kapsar; burada dağılım asla iletilmez ve "gönderilmedi" ifadesi "jest yok" olarak çizilmemelidir. Orada `UNKNOWN` *diğer* olarak çevrilmiştir, çünkü aynı sayfanın birkaç satır yukarısında aynı kelime *kararsız* anlamına gelmektedir.

Bu konsoldaki iki değer genellikle suçlama olarak yanlış okunur, bu nedenle detay görünümü ikisini de açıklar: `UNKNOWN` *şüpheli* değil *kararsız* anlamına gelir ve bir emülatör 0.0 ağırlık (§50) taşıyan nötr bir bağlamdır, alarm rengi yerine mavi renkli bir rozetle gösterilir. Görünüm, salt sayılar yerine kararı bir cümle içinde vererek açılır (`4 of 8 analyses looked like a real person, and none looked like automation` / `8 analizden 4'ü gerçek bir insan gibi görünüyordu ve hiçbiri otomasyon gibi görünmüyordu`). Otomasyon puanı da güven de (confidence) çizilmez — çubuk olarak birbirinin aynısı gibi okunurlar ve yüksek bir güven *rahatlatıcıdır*. Zaman damgaları "4 min ago" (4 dk. önce) şeklinde görünür ve mutlak zaman araç ipucunda (tooltip) bulunur.

Oturum başına bir satır, ziyaret başına bir satır anlamına gelir; bu SDK'nın değil, bir *sunucu (host)* kararıdır: SDK, bir soğuk başlatmada (cold start) ve `sessionTimeoutMinutes` (30) değerinden daha uzun boşta kalma süresinden sonra bir oturumu döndürür (rotate), bu nedenle "kapatmak ziyareti sonlandırır" isteyen bir uygulama, ön plana döndüğünde `resetSession()` çağırır. Bu ağaçtaki iOS entegrasyonu tam olarak bunu yapar.

```bash
# bakılacak bir şey olması için önce yerel bir veritabanını makul bir filoyla doldurun
docker compose run --rm api python tools/seed_demo.py --url http://api:8000
open localhost:8000/ui          # yazılacak bir şey yok — açılır açılmaz yüklenir
```

`seed_demo.py`, `app` paketinin dışında bir geliştirme aracıdır: 6 kullanıcı arasında 8 kurulum; yanlış yapılması kolay olan durumlar da dahil olmak üzere — 0.55–0.74 arası puan alan ve asla `AUTOMATION` olmayıp `UNKNOWN` çıkan bir erişilebilirlik kullanıcısı (§49), `HUMAN` olarak sınıflandırılan bir emülatör (§50), eşiğin hemen altında olan hızlı bir insan ve anonim olarak rapor veren bir kurulum. Production'da var olamayacak olan paylaşılan dev ingest anahtarıyla imzalar ve localhost dışı bir hedefi reddeder.

Konsolun kasıtlı olarak olmadığı şeyler:

- **İkinci bir giriş yolu değil.** Sunucu tarafında (server-side) bir oturum tutmaz, çerez ayarlamaz ve herhangi bir kimlik bilgisi istemez — çünkü arkasındaki uç noktaların (endpoints) da hiçbiri yoktur. URL'yi açmak tüm etkileşimdir ve sayfa, aynı adrese karşı bir `curl` komutunun yapabildiği şeyi tam olarak yapabilir, daha fazlasını değil. **Açıkça belirtilmesi gereken maruz kalma riski budur: bu porta ulaşabilen herkes, her kullanıcının davranış geçmişini okuyabilir, kullanıcıları silebilir ve cihazları silebilir.** Burada erişim kontrolü ulaşılabilirliktir, tıpkı kendi kendine kaydolmanın (self-enrollment) yaptığı takas gibi; onu güvendiğiniz bir ağa bağlayın veya önüne bir proxy koyun.
- **Silmek dışında yazma yeteneğine sahip değil.** İki GET dışı işlem, ikisi de silme (delete), ikisi de bir cihazın kendi sayfasında ve asla bir liste satırında değil: `DELETE /v1/installations/{id}` bir kurulumun geçmişini ve cihaz satırını temizler; ve `DELETE /v1/users/{id}` bir konu-erişim (subject-access) isteği (GDPR) için basamaklı (cascading) bir silme işlemidir ve o kişinin giriş yaptığı her cihaza ulaşır. Her biri önce bir onay iletişim kutusu açan bir düğmedir ve iletişim kutusu hedefi adlandırır ve "emin misiniz?" diye sormak yerine kapsamı belirtir — silme işlemi geri alınamaz, bu nedenle neye mal olacağı kabul edildiği anda okunabilir olmalıdır; `python -m app.cli` yine aynı işi yapar. İkisi ayrı ayrı mevcuttur çünkü farklı işlemlerdir: oturumu kapatılmış bir kurulumun silineceği bir kullanıcı kimliği (user id) yoktur, bu nedenle cihaz silme işlemi olmadan bir test cihazını veya eski bir demo satırını bir veritabanı oturumu olmadan temizlemenin bir yolu yoktu. Başka hiçbir şey yazılabilir değildir: yapılandırma yok, eşik (threshold) yok, yeniden sınıflandırma yok, ingest yok. Önlerinde herhangi bir kimlik bilgisi olmadığı için, o iletişim kutusu hatalı bir tıklama ile bir silme işlemi arasındaki tek şeydir — portun sayfadan daha önemli olmasının başka bir nedeni.
- **Bir cihazı silmek kaydını (enrollment) yeniden açmaz.** `installation_keys` tablosunun `installations` tablosuna yabancı anahtarı (foreign key) yoktur, bu nedenle ingest anahtarı silme işleminden kurtulur ve aynı kimlik için ikinci bir `POST /v1/installations/{id}/enroll` yine `409` yanıtını verir. Veri silme, iptal (revocation) işlemini atlatmanın bir yolu olmamalıdır. Formun açıkça belirttiği görünür sonuç: hala yüklü olan bir uygulama saniyeler içinde tekrar rapor verir ve geçmişi olmayan bir cihaz olarak geri gelir.
- **Her şeyi temizlemek bir operatör komutudur, bir düğme değil.** `python -m app.cli purge --retention-days 0` tutma (retention) penceresini penceresiz uygular; bu, bir demo veritabanını boşaltmanın dürüst yoludur. Kimlik bilgisi olmayan bir sayfada "hepsini sil" kontrolü bir özellik değildir.
- **Her ortamda sunulur.** Artık bunun için bir bayrak (flag) yok: saklanacak bir kimlik bilgisi olmadığından, sayfayı saklamak bir erişimi değil, bir görünümü gizler. Önemli olan karar, porta kimin ulaşabileceğidir.

Hiçbir koordinat, basınç örneği ve jest yolu (path) göstermez, çünkü gösterilecek hiçbir şey yoktur — ingest şemasının bunları taşıyabilecek bir alanı yoktur.

## İşletim

```bash
# Bir kurulumun ingest anahtarını sağlayın (provision) — bu, host uygulamasının kendi kimliği doğrulanmış
# backend'inin SDK'nın transport'una çalışma zamanında verdiği değerdir. Asla artifact (çıktı) içinde gönderilmez (§95).
python -m app.cli issue-key <installation-uuid>     # anahtarı bir kez yazdırır
python -m app.cli revoke-key <installation-uuid>

# tutma penceresini (retention window) bir kez uygulayın (bunun için önerilen yer cron'dur, uygulama süreci değil)
python -m app.cli purge [--retention-days N]

# curl ile bir uç noktayı test etmek için bir isteği elle imzalayın. Veritabanına ihtiyaç duymaz.
HDRS=$(python -m app.cli sign --secret <hex> --body payload.json --installation-id <uuid>)
eval curl -X POST localhost:8000/v1/results $HDRS -H 'Content-Type: application/json' \
     --data-binary @payload.json
```

`sign`, her iki kullanımın da çalışması için tam olarak dört başlığı tek bir satıra yazdırır: bir curl komutuna yapıştırmak ve onu her gömülü yeni satırın ayrı bir kelime olarak okunacağı bir kabuk değişkeninde (shell variable) yakalamak.

### Çalışma zamanında (runtime) bir anahtar sağlama (provisioning)

CLI bir test cihazı için iyidir, ancak bir filo için kullanışsızdır: yüz bin kişi tarafından yüklenen bir uygulama için bir operatörün her kurulum için bir komut yazması mümkün değildir. Bu nedenle, aynı işlem aynı zamanda yalnızca bunun için var olan **üçüncü bir kimlik bilgisi** tarafından korunan bir uç noktadır (endpoint):

```bash
# host'un backend'i, sunucudan sunucuya, kullanıcının oturumunun kimliğini bizzat doğruladıktan sonra
curl -X POST https://tg.example.com/v1/installations/<installation-uuid>/key \
     -H "X-TG-Provisioning-Key: $TG_PROVISIONING_API_KEYS"
# → 201 {"installationId":"…","secret":"…","issuedAt":"…","rotated":false}

curl -X DELETE https://tg.example.com/v1/installations/<installation-uuid>/key \
     -H "X-TG-Provisioning-Key: $TG_PROVISIONING_API_KEYS"
# → 200 {"installationId":"…","revokedAt":"…"}
```

Tamamladığı akış:

```
app  ──"işte benim installationId'm ve oturum çerezim"──▶  entegratörün kendi backend'i
                                                                    │  (kullanıcının kimliğini doğrular;
                                                                    │   bu, yalnızca onun yapabileceği
                                                                    │   bir adımdır)
                                                                    ▼
                                          POST /v1/installations/{id}/key + provisioning anahtarı
                                                                    │
app  ◀──────────────── bu tek kurulum için üretilen gizli anahtar ────┘
```

Kodun belgelendirmek yerine uyguladığı üç kural:

- **Provisioning anahtarı asla bir mobil uygulamaya girmez.** Onu elinde tutan kişi, tüm filo olan *herhangi* bir kurulum kimliği (installation id) için bir anahtar üretebilir (mint). Yalnızca entegratörün sunucu ortamına aittir. `TG_PROVISIONING_API_KEYS` ve `TG_DEV_SHARED_INGEST_KEY` farklı değerler olmalıdır; birini yeniden kullanmak ayrıcalık ayrımını (privilege separation) çökertir ve uygulama başlatılmayı reddeder.
- **Geri okuma (read-back) yoktur.** Hiçbir `GET` rotası depolanan bir anahtarı döndürmez — bir test bunu canlı rota tablosuna karşı doğrular. Kayıp bir anahtardan kurtarma, geri alma değil döndürmedir (rotation), bu nedenle ne sızdırılmış bir provisioning kimlik bilgisi ne de okuma erişimi, başkasının imzalama anahtarına dönüştürülemez.
- **Her çağrı yeni bir gizli anahtar (secret) üretir ve öncekini geçersiz kılar** (`rotated: true` bunu söyler). Cihaz, sonraki raporundaki bir `401` aracılığıyla bunu fark eder ve yeniden alır; bir hoşgörü penceresi (grace window) yoktur, çünkü bir kurulum için iki canlı anahtar tam olarak çalınmış bir anahtarın içinde olmak isteyeceği durumdur.

`TG_PROVISIONING_API_KEYS` değerini boş bırakırsanız, uç noktalar CLI'yi işaret eden bir `503` ile yanıt verir. Doğru varsayılan budur: elle anahtar sağlayan bir dağıtım (deployment) rotayı hiç ifşa etmemelidir.

### Kendi kendine kayıt (Self-enrollment), yalnızca temel URL'nin yeterli olması gerektiğinde

Her entegrasyonun kefil olacak bir backend'i yoktur ve yukarıdaki yöntem onsuz çalışamaz. `TG_SELF_ENROLLMENT_ENABLED=true`, uygulamanın doğrudan toplayıcıya sorduğu ikinci bir kapı açar:

```bash
# herhangi bir kimlik bilgisine sahip olmayan uygulamanın kendisi
curl -X POST https://tg.example.com/v1/installations/<installation-uuid>/enroll
# → 201 {"installationId":"…","secret":"…","issuedAt":"…"}
# → aynı kimlik (id) için ikinci denemede sonsuza dek 409
# → TG_SELF_ENROLLMENT_ENABLED ayarlanmadığında 503
```

Bunun ardından istemci tarafı (client-side) yapılandırması sadece tek bir URL'dir ve başka bir şey değildir — bundle (uygulama paketi) içinde bir gizli anahtar yok, döndürülecek (rotate) bir kimlik bilgisi yok, önce dağıtılacak kendi uç noktanız yok.

**Vazgeçtiği şeyler, bir kez ve açıkça ifade edilmiştir:** kimliği doğrulanmamış bir uç nokta, uygulamanızı adrese ulaşabilen başka herhangi birinden ayırt edemez. Bir ingest imzası bu nedenle "bu rapor bir anahtar verdiğimiz bir istemciden geldi" kanıtı olmaktan çıkar ve yalnızca "bu kaydolan bir şeyden geldi" kanıtını sağlar. Birisi kurulum kimlikleri (installation ids) uydurabilir, bunları kaydedebilir ve IP başına oran sınırı (rate limit) ile sınırlandırılmış, makul (plausible) telemetri gönderebilir. Geriye kalanlar saklamaya değerdir: gövdelere (bodies) iletim sırasında (in flight) müdahale edilemez, istekler tekrar oynatılamaz (replayed), her kurulum ayrı ayrı iptal edilebilir (revocable) bir kimliktir ve sınıflandırma zaten en başından beri bir karar için tek otorite değildi. Eğer bir backend'iniz varsa, bunun yerine provisioning (anahtar sağlama) uç noktasını kullanın — bu ikisi katman değil, alternatiftir.

Kaydolma (enrollment) **kurulum başına bir kezdir**, anahtarı iptal edilmiş bir kimlik (id) de dahildir. Bu kasıtlıdır: iptal edilmiş bir kurulum yeniden kaydolabilseydi, `DELETE …/key` işlemi operatöre saniyeler kazandırırdı ve sahip oldukları tek kaldıraç iptal (revocation) işlemidir. Yalnızca URL kullanan bir uygulama için sonuç, iptal edilen (revoked) veya döndürülen (rotated) bir kurulumun sessizce yeniden kabul edilmek yerine tamamen raporlamayı bırakmasıdır; yeniden yüklendiğinde yeni bir kurulum olarak geri döner. Reddetme (refusal) işlemi asla canlı anahtarı döndürmez — hala hiçbir yerde geri okuma (read-back) yoktur.

Bu özellik açıkken her başlatma (boot), takası (trade-off) belirten bir uyarı kaydeder, çünkü aksi takdirde birisi kimsenin göndermediği kurulumları fark edene kadar dışarıdan görünmezdir.

## Sorumluluklar

1. Özet (aggregate) sınıflandırma sonuçlarını aynı etkiyi (idempotent) sağlayacak şekilde almak (ingest).
2. Kullanıcı → kurulum → oturum → sonuç (user → installation → session → result) hiyerarşisini korumak.
3. Bir risk motoru veya bir analist için salt okunur (read-only) özetler sunmak.
4. Sahte, tekrarlanan (replayed) ve kötüye kullanılan trafiği reddetmek.

Açıkça bir risk motoru **değildir**. Bir risk motorunun tükettiği özetleri sağlar; iş kararı (business decision) entegratörde kalır, çünkü `0.73` puanının neye mal olması gerektiğini sadece onlar bilir.

Bir yönetici paneli (admin panel) de değildir. V1, "salt okunur uç noktalar, UI yok" olarak sınırlandırılmıştı; `/ui` adresindeki konsol sonradan eklendi ve kasıtlı olarak o kapsama yakın kaldı — bu uç noktaları ve tek bir silme çağrısını okur ve hiçbir şeyi yapılandıramaz veya karar veremez. Burada bir tarayıcıda bir operatörün yapabileceği hiçbir şey, uç noktaların zaten bir `curl` ve aynı anahtarla yapamayacağı bir şey değildir.

## Yığın (Stack)

FastAPI · Pydantic v2 (katı - strict) · SQLAlchemy 2.0 · Alembic · PostgreSQL · pytest · Docker Compose.
Konteyner içindeki Python 3.12 (host'un sistem Python'u 3.9'dur, bu nedenle desteklenen çalışma zamanı konteynerdir).

## Veri modeli (Data model)

```
users ──1:N── installations ──1:N── sessions ──1:N── analysis_results
```

### `users`

| Sütun | Tip | Notlar |
|---|---|---|
| `id` | `bigint` PK | dahili (internal) vekil (surrogate) |
| `external_user_id` | `text` UNIQUE | host'un opak (opaque) `userId`'si; asla bir e-posta/telefon/isim değil |
| `first_seen_at` | `timestamptz` | sunucu saati |
| `last_seen_at` | `timestamptz` | sunucu saati |

Null (boş) olmayan bir `userId` taşıyan ilk ingest (alma) işleminde oluşturulur. Anonim trafik satır oluşturmaz.

### `installations`

| Sütun | Tip | Notlar |
|---|---|---|
| `id` | `uuid` PK | SDK'nın `installationId`'si, doğrudan anahtar olarak kullanılır |
| `user_id` | `bigint` FK NULL | anonimken boş (null) |
| `device_model` | `text` | |
| `device_manufacturer` | `text` | |
| `os_name`, `os_version` | `text` | |
| `screen_width`, `screen_height`, `screen_density` | `int` / `numeric` NULL | |
| `is_emulator` | `boolean` NULL | bağlam (context), asla risk değil |
| `sdk_version` | `text` | |
| `first_seen_at`, `last_seen_at` | `timestamptz` | |

Cihaz sütunları, ingest işleminde son-yazılan-kazanır (last-write-wins) şeklindedir — bir OS (işletim sistemi) yükseltmesi (upgrade) satırı çatallamak (fork) yerine güncellemelidir (update). İzin verilen küme, `result.schema.json` dosyasındaki `deviceInfo` beyaz listesiyle (whitelist) eşleşir; `docs/privacy.md` dosyasındaki yasaklı listeden (forbidden list) herhangi bir tanımlayıcı (identifier) için hiçbir sütun yoktur, bu nedenle iyi niyetli bir gelecekteki `ALTER TABLE` bilinçli bir eylem olmalıdır.

### `sessions`

| Sütun | Tip | Notlar |
|---|---|---|
| `id` | `uuid` PK | SDK'nın `sessionId`'si |
| `installation_id` | `uuid` FK | |
| `user_id` | `bigint` FK NULL | ingest işleminde çözümlenir (resolved) |
| `started_at_client` | `timestamptz` NULL | güvenilmeyen (untrusted) |
| `first_received_at`, `last_received_at` | `timestamptz` | sunucu saati |
| `latest_classification` | `enum` | ucuz listeleme (cheap listing) için denormalize edilmiştir |
| `latest_automation_score` | `numeric(4,3)` | |
| `latest_confidence` | `numeric(4,3)` | |
| `result_count` | `int` | |
| `context` | `text` NULL | |

### `analysis_results`

| Sütun | Tip | Notlar |
|---|---|---|
| `id` | `bigint` PK | |
| `session_id` | `uuid` FK | |
| `installation_id` | `uuid` FK | oturumları atlayan sorgu yolları için denormalize edilmiştir |
| `user_id` | `bigint` FK NULL | |
| `classification` | `enum('HUMAN','AUTOMATION','UNKNOWN')` | |
| `classification_reason` | `text` | |
| `automation_score` | `numeric(4,3)` | |
| `confidence` | `numeric(4,3)` | |
| `gesture_count` | `int` | |
| `signals` | `jsonb` NULL | Sadece `BALANCED` (DENGELİ) mod; beş risk değeri + kullanılabilirlik |
| `gesture_type_counts` | `jsonb` NULL | Sadece `BALANCED` modu |
| `context_flags` | `jsonb` NULL | `isEmulator`, `accessibilityActive`, yetenek (capability) bayrakları |
| `privacy_mode` | `text` | |
| `spec_version`, `model_version` | `int` / `text` | böylece bir yeniden kalibrasyon (recalibration) atfedilebilir (attributable) |
| `action` | `text` NULL | ör. `PAYMENT_CONFIRM` |
| `client_timestamp` | `timestamptz` | güvenilmeyen, rapor edildiği gibi saklanır |
| `received_at` | `timestamptz NOT NULL` | **sunucu saati, her zaman ayrı olarak saklanır** |
| `idempotency_key` | `text` UNIQUE NULL | |
| `body_sha256` | `text` NULL | Kabul edilen gövdenin (body) SHA-256'sı, böylece *farklı* bir payload taşıyan bir idempotency (eş etkili) anahtarının tekrarı, sessizce yutulmak yerine 409 ile yanıtlanabilir |

`client_timestamp` ve `received_at` farklı sütunlar olarak tutulur ve asla uzlaştırılmaz (reconciled). İstemci saatleri yanlıştır — kazayla (zaman dilimi, sapma) veya bilerek (tekrar oynatma (replay) penceresinin dışına düşmek için olayları geriye dönük tarihleyen bir saldırgan). Tüm analitikler `received_at` değerini kullanır; `client_timestamp` sadece büyük bir sapmanın kendisinin de bir sinyal olarak görülebilmesi için tutulur.

İndeksler (Indexes): `analysis_results(installation_id, received_at DESC)`, `analysis_results(user_id, received_at DESC)`, `sessions(installation_id, last_received_at DESC)`, `analysis_results(classification, received_at DESC)`.

### Anonim → kimliği belirlenmiş bağlantı (Anonymous → identified linking)

Bir kurulum anonim olarak rapor edebilir, ardından giriş yaptıktan sonra bir `userId` ile rapor edebilir. Bir `userId` taşıyan ilk ingest'te, `installations.user_id` ayarlanır ve **gelecekteki** oturumlar o kullanıcıya atfedilir. Geçmiş anonim satırlar varsayılan olarak geriye dönük (retroactively) yeniden etiketlenmez (relabelled).

Bu, sessizce yapılmak yerine yapılandırma olarak (varsayılan kapalı olan `RETROACTIVE_USER_LINKING`) sunulan bir ilke kararıdır — giriş öncesi (pre-login) davranışı geriye dönük olarak adlandırılmış bir kullanıcıya atfetmek, bir veritabanı kolaylığı değil, entegratörün bilinçli olarak yapması gereken bir gizlilik yargısıdır.

**Kimin oturum açtığına en yeni rapor karar verir, en son ulaşan rapor değil.** Bir giriş veya çıkış, o dokunuşun kendisinin ürettiği jest raporuyla aynı anda yolda olur; bunlar iki ayrı istektir ve iki ayrı thread tarafından yazılır — hiçbir şey sıralarını garanti etmez. Eskiden ikinci ulaşan kazanıyordu, dolayısıyla çıkış yapmış bir cihaz zamanın yarısında onu bırakan kişinin altında listelenmeye geri dönüyor ve daha sonraki bir rapor durumu düzeltene kadar öyle kalıyordu. Bu nedenle, o kurulum için kayıtlı en yeni rapordan daha eski olan bir rapor (ikisinin de oluşturulduğunu gören tek saat olan `clientTimestamp`'a göre) yine saklanır ve yine adını verdiği kullanıcıya atfedilir, ancak `installations.user_id` alanını değiştirmez. İstemci saatine başka hiçbir şey için güvenilmez ve atfı süresiz olarak kilitleyemez: cihaz beş dakikadan uzun süre sessiz kaldığında, saatinin ne iddia ettiğine bakılmaksızın bir sonraki rapor kazanır.

## API

Temel yol (Base path) `/v1`. Sadece HTTPS; uygulama, `REQUIRE_HTTPS=true` (varsayılan) olduğunda `http`'yi reddeder.

### `POST /v1/results`

Gövde (Body): `shared/schemas/telemetry.schema.json`. Sadece özet (Aggregate).

Başlıklar (Headers):

| Başlık | Gerekli mi | Amaç |
|---|---|---|
| `X-TG-Installation` | evet | gövdenin `installationId`'si ile aynı olmalıdır |
| `X-TG-Timestamp` | evet | epoch ms (milisaniye); sunucu zamanından itibaren `REPLAY_WINDOW_SECONDS` (varsayılan 300) içinde olmalıdır |
| `X-TG-Nonce` | evet | rastgele (random); daha önce görülmüşse reddedilir |
| `X-TG-Signature` | evet | `HMAC-SHA256(key, timestamp + "." + nonce + "." + sha256(body))`, hex |
| `Idempotency-Key` | hayır | ağ arızasında (network failure) güvenli yeniden deneme |

Yanıtlar: `202` kabul edildi (accepted) · `400` şema ihlali (schema violation) · `401` hatalı imza · `409` yinelenen nonce (duplicate nonce) veya farklı bir gövdeye sahip idempotency anahtarı · `413` aşırı boyut (oversize) · `429` oran sınırlandı (rate limited).

Yanıt gövdesi (response body) istemciye hiçbir risk değerlendirmesi taşımaz. Bir istemciye "tespit edildin" demek, saldırgana karşı ayarlama yapması için ücretsiz bir kâhin (oracle) vermektir.

### Okuma uç noktaları (Read endpoints)

| Uç nokta | Döndürür |
|---|---|
| `GET /v1/users?classification=&since=&limit=&cursor=` | sınıflandırma başına sayılarla sayfalandırılmış kullanıcılar |
| `GET /v1/users/{external_user_id}` | kullanıcı özeti + kurulumlar (görüldüğü her cihaz; çıkış yapılmış olanlar dahil, onlar `userId: null` olarak döner) + son oturumlar |
| `GET /v1/installations?identity=&classification=&since=&limit=&cursor=` | sayılarla sayfalandırılmış kurulumlar; `identity=anonymous` oturumu kapatılmış kurulumları (logged-out installs) izole eder |
| `GET /v1/installations/{installation_id}` | cihaz beyaz listesi, oturumlar, puan geçmişi |
| `GET /v1/sessions/{session_id}` | oturum detayı + sonuçları |
| `GET /v1/stats/summary?since=` | sınıflandırma dağılımı, otomasyon oranı, puan histogramı |
| `DELETE /v1/users/{external_user_id}` | basamaklı silme (GDPR/KVKK): sonuçlar ve oturumlar silinir, kurulumlar ayrılır (detached) |
| `DELETE /v1/installations/{installation_id}` | bir kurulumun geçmişini ve cihaz satırını siler; ingest anahtarı **tutulur**, böylece kayıt (enrollment) yeniden açılmaz |
| `GET /healthz`, `GET /readyz` | canlılık (liveness) / hazırlık (readiness) |
| `GET /ui` | yukarıdaki operatör konsolu — onlardan biri değil, bu uç noktaların bir istemcisi |

Oturumu kapatılmış (logged-out) bir uygulama yalnızca kurulum (installation) listesinde görülebilir. `clearUser()` oturumu döndürür ve kullanıcı kimliğini düşürür; SDK analiz etmeye ve raporlamaya devam eder, bu nedenle sonuçlar `userId: null` ile kuruluma (installation) ulaşır ve herhangi bir kullanıcının altında görünemez. `GET /v1/users` uç noktasının boş olması bu nedenle "hiçbir şey gelmiyor" anlamına gelmez, "kimse giriş yapmamış" anlamına gelir — trafiğin göründüğü yer `GET /v1/installations`'dır ve konsolun çizdiği tek liste budur.

Okuma uç noktaları — her iki silme (delete) işlemi de dahil olmak üzere — **hiçbir kimlik bilgisi (credential) almaz**. Adrese ulaşabilen herhangi bir şey, her kullanıcının davranış geçmişini okuyabilir ve bir kullanıcı veya bir cihazı silebilir; nedenini ve bunun hakkında ne yapılacağını (portu bağlayın veya önüne bir proxy koyun) görmek için yukarıdaki konsol bölümüne bakın.

### Anahtar sağlama uç noktaları (Provisioning endpoints)

| Uç nokta | Döndürür |
|---|---|
| `POST /v1/installations/{installation_id}/key` | `201` yeni üretilmiş bir ingest sırrı (secret), bir kez gösterilir |
| `DELETE /v1/installations/{installation_id}/key` | `200` iptal (revocation) zaman damgası; aynı etkiye sahip (idempotent) |
| `POST /v1/installations/{installation_id}/enroll` | `201` aynı şey, kurulum başına bir kez, hiçbir kimlik bilgisi olmadan |

İlk ikisi, ingest kimlik bilgisi olmayan `X-TG-Provisioning-Key`'i gerektirir: çıkarılmış (extracted) bir istemci anahtarı başkasının kurulumu için bir imzalama (signing) anahtarı üretemez. Akış ve kurallar için yukarıdaki "Çalışma zamanında bir anahtar sağlama" bölümüne bakın.

`/enroll` hiçbir kimlik bilgisi almaz ve `TG_SELF_ENROLLMENT_ENABLED=true` olmadığı sürece kapalıdır, olmadığında `503` yanıtını verir. Yalnızca yapılandırması bir temel URL olan entegrasyonlar içindir — bunu açmadan önce yukarıdaki "Kendi kendine kayıt, yalnızca temel URL'nin yeterli olması gerektiğinde" bölümünü okuyun, çünkü bir ingest imzasının kanıtladığı şeyi değiştirir.

## Güvenlik

Gereksinim uyarınca, **SDK'da hiçbir sunucu sırrı (server secret) sabit kodlanmamıştır (hardcoded)** ve istemci tarafı (client-side) sırların çıkarılabilir (extractable) olduğu varsayılır. Bu yüzden:

- HMAC anahtarı **kurulum başınadır (per-installation)** ve SDK'nın transport'una çalışma zamanında (runtime) verilir — bu ya host uygulamasının kendi kimliği doğrulanmış backend oturumu tarafından ya da dağıtım (deployment) bunu seçtiyse uygulamanın kendi kendini kaydetmesiyle (enrolling itself) yapılır. Her iki durumda da artifact (çıktı) içinde değildir, `strings` içinde değildir, APK/IPA içinde değildir. Kendi kendine kayıt (Self-enrollment), anahtarı bundle'ın (paketin) dışında tutar ancak istemcinin kimliğini doğrulamaz; yukarıdaki bölüm bunun neye mal olduğunu tam olarak anlatır.
- Ele geçirilmiş (compromised) bir anahtar bu nedenle filonun değil, yalnızca tek bir kurulumun telemetrisini taklit eder (forges) — ve yalnızca o kurulum için iptal edilebilir (revoked).
- İki kimlik bilgisi (credential), iki ayrıcalık (privilege) ve hiçbir örtüşme yok: **ingest** bir kurulumun raporlarını imzalar, **provisioning** ingest anahtarları üretir (mints). `Settings`, aynı değeri paylaşıyorlarsa başlamayı reddeder, çünkü tek bir paylaşılan dize (string), çıkarılan (extracted) bir istemci anahtarına filo için anahtarlar üretme gücünü sessizce verirdi. Okuma işlemlerinin hiçbir kimlik bilgisi yoktur — yukarıda tam olarak belirtilen kasıtlı bir seçim.
- Tekrar oynatma koruması (Replay protection): `timestamp` penceresi + TTL tahliyesi (eviction) ile `nonce` benzersizlik tablosu (uniqueness table).
- Kurulum ve IP başına, ani artış (burst) payına sahip oran sınırlaması (Rate limiting); `Retry-After` ile birlikte `429`.
- `additionalProperties: false` ayarını yansıtan `extra="forbid"` ile katı (strict) Pydantic modelleri. Bilinmeyen alanlar bir hatadır, sessiz bir geçiş (silent pass) değil — aksi takdirde şemanın gizlilik garantileri yalnızca tavsiye niteliğindedir.
- İstek gövdesi boyutu (Request body size) sınırı; `signals`/`jsonb` alanları serbest biçimli JSON olarak kabul edilmek yerine enum-kısıtlı şekle karşı doğrulanır.
- Yapılandırılmış (Structured) loglar asla istek gövdesini içermez.

### Tehdit: Sahte `HUMAN` (İNSAN) raporları

Yamalı (patched) bir istemci sonsuza kadar `HUMAN` gönderebilir ve tek bir payload (yük) üzerindeki hiçbir sunucu tarafı kontrolü aksini kanıtlayamaz. Sunucunun yapabileceği şey, istemcinin ikna edici bir şekilde taklit edemeyeceği, zaman içindeki dağılımlara bakmaktır:

- akla yatkın olmayan (implausibly) tekdüze `confidence` (güven) ile sadece `HUMAN` raporlayan bir kurulum
- normal şekilde rapor verip sonra duran bir kurulum (yokluk bir sinyaldir)
- kuyruğu (tail) olmayan `gestureCount` (jest sayısı) dağılımları
- meşru hiçbir sürümün (release) yaymadığı bir `spec_version`/`sdk_version`

Bunlar, entegratörün risk motoruna girdi olarak okuma (read) uç noktaları tarafından yüzeye çıkarılır. Backend bunlara kendi başına (itself) tepki vermez.

## Tutma (Retention)

`RETENTION_DAYS` (varsayılan 90), `analysis_results` ve yetim kalmış (orphaned) oturumların periyodik olarak temizlenmesiyle birlikte.
Kullanıcılar ve kurulumlar rastgele bir UUID ve opak bir host-sağlanmış (host-supplied) kimlik (id) olduğu için, açıkça silinene kadar tutulurlar.

## Test Etme

Gereksinimlerin 93. maddesine göre pytest ile: birçok kuruluma (installations) sahip bir kullanıcı; birçok oturuma (sessions) sahip bir kurulum; anonim kurulum, ardından giriş (login); karışık otomasyon/insan geçmişi; kullanıcı yeniden ilişkilendirmesi (re-association); tekrar oynatmanın (replay) reddedilmesi (eski zaman damgası, yeniden kullanılan nonce); oran sınırının (rate limit) uygulanması; şema ihlalinin (schema violation) reddedilmesi; aynı etkiye sahip (idempotent) yeniden POST; basamaklı silme (cascading delete). SQLite üzerinde hızlı süit (fast suite), Compose aracılığıyla Postgres üzerinde entegrasyon süiti.

```bash
docker compose up -d db
docker compose run --rm api pytest -q
```

`tests/test_postgres.py` dosyasındaki sadece Postgres'e özgü testler (migration uygulanır, `alembic check` bir sapma bulmaz, `jsonb` gidiş-dönüş yapar (round-trips), DESC indeksleri ve CHECK kısıtlamaları (constraints) gerçek SQL'dir) `TG_TEST_DATABASE_URL` Compose'un ayarladığı erişilebilir bir Postgres'e işaret etmedikçe kendilerini atlar (skip). Docker olmadan, sahip olduğunuz herhangi bir Postgres'e yönlendirin; kendi kendine yeten (self-contained) bir seçenek pip-sağlanan sunucudur:

```bash
pip install pgserver psycopg2-binary          # cp312'ye kadar wheels desteği var, bu nedenle 3.12 yorumlayıcısı kullanın
python - <<'EOF'
import os, pgserver, pytest
server = pgserver.get_server("/tmp/tg-pgdata")          # binari dosyalar (binaries) dahil, yüklenecek servis yok
if "touchguard" not in server.psql("select datname from pg_database"):
    server.psql("create database touchguard")
os.environ["TG_TEST_DATABASE_URL"] = os.environ["TG_DATABASE_URL"] = server.get_uri("touchguard")
raise SystemExit(pytest.main(["-q"]))                   # süreç içinde (in-process): sunucu onunla birlikte ölür
EOF
```
