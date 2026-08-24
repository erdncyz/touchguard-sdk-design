# TouchGuard

*[English](README.md)*

Android ve iOS için, dokunma ve jest davranışına dayalı, cihaz üzerinde çalışan insan/otomasyon
ayrımı. Oturumu `HUMAN`, `AUTOMATION` veya `UNKNOWN` olarak sınıflandırır, tamamen çevrimdışı
çalışır ve bir kişinin parmak izini çıkarabilecek hiçbir tanımlayıcı toplamaz.

> Kararı, sunucu tarafındaki risk kararının **girdilerinden biri** olarak ele alın; asla tek yetkili
> olarak görmeyin. `UNKNOWN` "kanıt yok" demektir, şüphe değil. Ayrıntılar:
> [`docs/threat-model.md`](docs/threat-model.md) · [`docs/privacy.md`](docs/privacy.md).

---

## 1. Android entegrasyonu

```kotlin
// build.gradle.kts
implementation("com.touchguard:touchguard:1.0.0")
```

```kotlin
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        TouchGuard.initialize(this)   // idempotent
        TouchGuard.start()
    }
}
```

Bağlantının tamamı bu: View alt sınıflaması yok, ekran ekran kod yok, izin yok.

```kotlin
// giriş / çıkışta — opak bir id verin; asla e-posta, telefon veya isim değil
TouchGuard.setUserId("usr_f298ab029")
TouchGuard.clearUser()

// kararın verildiği yerde
when (TouchGuard.getClassification()) {
    TouchClassification.HUMAN      -> proceed()
    TouchClassification.AUTOMATION -> raiseRiskScore()
    TouchClassification.UNKNOWN    -> proceed()
}

// şu an karar verilen dokunuş için (senkron, ~0.35 ms)
val result = TouchGuard.evaluateAction("PAYMENT_CONFIRM")
```

İsteğe bağlı yapılandırma — varsayılanlar kalibre edilmiş değerlerdir; yalnızca yanlış pozitif test
paketi elinizin altındayken değiştirin:

```kotlin
TouchGuard.initialize(
    this,
    TouchGuardConfig(
        detection = DetectionConfig(minimumGestures = 3, humanThreshold = 0.30, automationThreshold = 0.75),
        privacyMode = PrivacyMode.STRICT,
        enableRemoteReporting = false,
        debugLogging = false,
    ),
)
```

Tam API, R8 notları ve "şunu yapmayın" listesi: [`docs/android.md`](docs/android.md).

## 2. iOS entegrasyonu

Xcode ▸ **File ▸ Add Package Dependencies…** → `https://github.com/erdncyz/touchguard-sdk-design.git`,
`TouchGuard` ürününü ekleyin. Ya da `Package.swift` içinde:

```swift
.package(url: "https://github.com/erdncyz/touchguard-sdk-design.git", from: "1.0.0")
```

```swift
import TouchGuard

@main
struct MyApp: App {
    init() {
        TouchGuard.shared.initialize()   // ana iş parçacığı, uygulama açılışında
        TouchGuard.shared.start()
    }
    var body: some Scene { WindowGroup { RootView() } }
}
```

`UIApplication` alt sınıfı yok, view modifier yok, `Info.plist` girdisi yok, izin yok.

```swift
TouchGuard.shared.setUserId("usr_f298ab029")   // opak id; çıkışta clearUser()

switch TouchGuard.shared.getClassification() {
case .human:      proceed()
case .automation: raiseRiskScore()
case .unknown:    proceed()
}

let result = TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")
```

Tam API ve keychain davranışı: [`docs/ios.md`](docs/ios.md).

## 3. Rapor gönderme (isteğe bağlı)

SDK içinde HTTP istemcisi ve uç nokta yoktur — uygulama ikilisinin içindeki bir kimlik bilgisi,
saldırganın da elindeki bir kimlik bilgisidir. Kendi kimlik doğrulamalı ağ katmanınızı enjekte edin:

```kotlin
TouchGuard.setTransport(object : TelemetryTransport {
    override suspend fun send(payload: TelemetryPayload): Boolean = myApiClient.post(payload)
})
```

```swift
TouchGuard.shared.setTransport(myTransport)
```

İki platformda da isteğe bağlı bir referans uygulaması var; imzalama, kısıtlama, anahtarın şifreli
saklanması ve 401 sonrası anahtar yenileme her entegrasyonda yeniden yazılmasın diye. Her ikisi de
ayrı bir artifact: alsanız da adres sizin belirlediğiniz adres, kimlik bilgisi de sizin backend'inizden
gelmeye devam eder:

```kotlin
// implementation("com.touchguard:touchguard-transport:1.0.0")
import com.touchguard.transport.*

val keys = CachingIngestKeyProvider(this) { installationId ->
    myApi.provisionTouchGuardKey(installationId)                          // sizin oturumunuz, sizin sunucunuz
}
TouchGuard.setTransport(
    HttpTelemetryTransport(
        HttpTelemetryTransport.Configuration(baseUrl = "https://tg.example.com"),
        keyProvider = keys,
    ),
)
```

Soracak bir backend'iniz yoksa o lambda anahtarı doğrudan toplayıcıdan da alabilir —
`SelfEnrollment.fetch(baseUrl)` tam olarak bunu yapar; o zaman uygulama hiçbir kimlik bilgisi taşımaz.
Neyi feda ettiğini [§4](#uygulama-ingest-anahtarını-nasıl-alır) anlatıyor. Transport artifact'ini
almayan bir entegrasyonun içinde ne HTTP istemcisi ne de bir adres bulunur.

Yalnızca toplu skorlar iletilebilir. Koordinatlar, basınç ve jest yolları hiçbir modda cihazdan
çıkmaz ve diske yazılmaz.

## 4. Backend'i ayağa kaldırma (isteğe bağlı)

```bash
cp backend/.env.example backend/.env     # geliştirme varsayılanları; dağıtmadan önce yorumları okuyun
docker compose up -d api                 # Postgres'i başlatır, migrate eder, :8000'de servis eder

curl localhost:8000/healthz              # {"status":"ok"}
open localhost:8000/docs                 # etkileşimli API (yalnızca production dışı)
open localhost:8000/ui                   # operatör konsolu — anahtar yok, URL yeterli
```

### Uygulamanın hangi adresi göstermesi gerekir

Compose API'yi `127.0.0.1:8000` üzerinde yayınlar; dolayısıyla transport'unuzun ihtiyaç duyduğu temel
adres, istemcinin nerede çalıştığına bağlıdır. api container'ı bu listeyi açılışta da yazar
(`docker compose logs api`):

| İstemci | Temel adres |
|---|---|
| bu makine — `curl`, tarayıcı, `/ui` | `http://localhost:8000` |
| Android emülatörü | `http://10.0.2.2:8000` — emülatörün host için sabit takma adı; oradaki `localhost` emüle edilen cihazın kendisidir |
| iOS simülatörü | `http://localhost:8000` — host'un ağını paylaşır |
| aynı Wi-Fi'daki gerçek telefon | `http://<bu-makinenin-ip'si>:8000` — IP için `ipconfig getifaddr en0`; portun loopback'e bağlı kalmaması için `-f docker-compose.yml -f docker-compose.device.yml` ile başlatın |

Şifresiz HTTP yalnızca bu yerel test düzeni için: Android'de buna izin vermek için debug
manifest'inde `android:usesCleartextTraffic="true"` gerekir, gerçek bir dağıtım ise
`TG_REQUIRE_HTTPS=true` kullanır.

Konsolda görecek bir şey olsun diye:

```bash
docker compose run --rm api python tools/seed_demo.py --url http://api:8000
```

Testler: `docker compose run --rm api pytest -q` → 165 passed.
Bu komut compose veritabanını **boşaltır**; sonrasında `docker compose restart api` yeniden migrate eder.

Durdurmak için `docker compose down` (veri hacmini de silmek için `-v` ekleyin).

### Uygulama ingest anahtarını nasıl alır

Her kurulum raporlarını **kendi** HMAC anahtarıyla imzalar. Bu anahtarı sizin backend'iniz üretir —
uygulamayla arasındaki kendi kimlik doğrulamalı oturumu üzerinden. Mobil uygulama provisioning
kimlik bilgisini asla taşımaz:

```bash
curl -X POST localhost:8000/v1/installations/<installation-uuid>/key \
     -H 'X-TG-Provisioning-Key: dev-provisioning-key'
# → 201 {"installationId":"…","secret":"…","issuedAt":"…","rotated":false}
```

Gizli değer yalnızca bir kez gösterilir; onu yalnızca ilgili kuruluma iletin. Kurulum bunu
Keychain / EncryptedSharedPreferences içinde saklar ve `POST /v1/results` isteklerini bununla
imzalar. Rotasyon anında olur ve geçiş süresi yoktur; bu yüzden bu çağrıyı her açılışta değil,
kurulumun anahtarı yokken ya da ingest 401 döndüğünde yapın. Aynı yola `DELETE` iptal eder.
CLI'dan aynı işi `python -m app.cli issue-key <uuid>` yapar.

**Bunu yapacak bir backend'iniz yoksa**, `TG_SELF_ENROLLMENT_ENABLED=true` verin (compose zaten
veriyor); uygulama kendi anahtarını doğrudan toplayıcıdan alır, böylece istemci tarafındaki tüm
yapılandırma tek bir URL olur:

```bash
curl -X POST localhost:8000/v1/installations/<installation-uuid>/enroll   # kimlik bilgisi yok
# → 201 {"installationId":"…","secret":"…","issuedAt":"…"}   ·   sonraki her denemede 409
```

Kurulum başına yalnızca bir kez, ki bir anahtarı iptal etmek o istemciyi gerçekten durdurabilsin.
Bedeli açık: kimlik doğrulaması olmayan bir uç nokta sizin uygulamanızı o adrese erişebilen herhangi
biriyle ayırt edemez, dolayısıyla imza artık "bu raporu anahtarını bizim verdiğimiz bir istemci
gönderdi" demeyi bırakır. Açmadan önce okuyun:
[`docs/backend.md`](docs/backend.md#self-enrollment-when-the-base-url-has-to-be-enough).

İmza şeması, uç noktalar, veri modeli ve saklama süresi: [`docs/backend.md`](docs/backend.md).

## Gereksinimler

- **Android**: minSdk 24, compileSdk 36, JVM 17. Sıfır izin.
- **iOS**: 14+, SPM, Swift 6. Yalnızca genel UIKit API'si.
- **Backend** (isteğe bağlı): Docker. `TG_ENVIRONMENT=production`, `TG_REQUIRE_HTTPS=true`, gerçek
  bir `TG_PROVISIONING_API_KEYS` verin ve paylaşılan ingest anahtarını kaldırın — production'da
  paylaşılan anahtarla uygulama başlamayı reddeder. Okuma uçları ve `/ui` hiçbir kimlik bilgisi
  istemez: adrese ulaşan herkes tüm davranış geçmişini okur, bir kullanıcıyı ya da bir cihazı
  silebilir; dolayısıyla güvendiğiniz bir ağa bağlayın ya da önüne bir proxy koyun.

## Maliyet

UI iş parçacığında dokunma örneği başına: **0.036 µs** (Android) / **0.041 µs** (iOS). Tam analiz:
**p50 0.5 ms**, UI iş parçacığı dışında, 4 Hz'e kısılmış. Tutulan toplam RAM: **104 KiB**.

## Dokümantasyon

| Doküman | İçerik |
|---|---|
| [`docs/android.md`](docs/android.md) · [`docs/ios.md`](docs/ios.md) | tam entegrasyon kılavuzları |
| [`docs/backend.md`](docs/backend.md) | veri modeli, API, HMAC/replay/rate-limit tasarımı |
| [`docs/detection.md`](docs/detection.md) · [`shared/detection-spec.md`](shared/detection-spec.md) | beş sinyal nasıl çalışır · her formül ve eşik |
| [`docs/privacy.md`](docs/privacy.md) · [`docs/threat-model.md`](docs/threat-model.md) | asla toplanmayanlar · 13 tehdit ve sınırları |
| [`docs/architecture.md`](docs/architecture.md) · [`docs/performance.md`](docs/performance.md) · [`docs/hardening.md`](docs/hardening.md) | katmanlar ve veri akışı · ölçülen maliyet · güvenlik incelemesi |
| [`docs/measurement-harness.tr.md`](docs/measurement-harness.tr.md) | gerçek bir iPhone'u enjekte dokunuşlarla sürmek ve UIKit'in ne bildirdiğini okumak |

Bu deponun kaynaktan derlenmesi ve test edilmesi:
[`docs/android.md`](docs/android.md#building-and-testing-this-repository) ve
[`docs/ios.md`](docs/ios.md).

## Lisans

Apache-2.0. Bkz. [`LICENSE`](LICENSE). `threathunterX/gesture-fingerprint` projesi yalnızca
kavramsal referans olarak incelendi — hiçbir kod kopyalanmadı; ayrıntılar
`shared/detection-spec.md` Ek C'de.
