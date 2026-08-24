# iOS üzerinde TouchGuard — entegrasyon rehberi

*[English](ios.md)*

iOS 14+, Swift 6 dil modu, Swift Package Manager. Üçüncü taraf bağımlılığı yoktur ve **gizli API (private API) içermez** — dokunma gözlemcisi (touch observer) belgelenmiş bir `UIGestureRecognizer`dır, bir `sendEvent` swizzle'ı değildir.

```swift
// Package.swift
dependencies: [
    .package(url: "https://github.com/erdncyz/touchguard-sdk-design.git", from: "1.0.0")
],
targets: [
    .target(name: "MyApp", dependencies: [
        .product(name: "TouchGuard", package: "touchguard-sdk-design")
    ])
]
```

Xcode'da: **File ▸ Add Package Dependencies…**, URL'yi yapıştırın, `TouchGuard` ürününü ekleyin. İki ürün mevcuttur: `TouchGuard` bir uygulamanın bağladığı (link) şeydir; `TouchGuardCore` ise UIKit bağımlılığı olmayan saf motordur, kaydedilmiş hareketleri yeniden oynatmak veya çevrimdışı kalibrasyon yapmak için kendi başına faydalıdır.

## Üç satırlık entegrasyon

```swift
import TouchGuard

@main
struct MyApp: App {
    init() {
        TouchGuard.shared.initialize()   // idempotenttir; başlangıçta main thread'den çağırın
        TouchGuard.shared.start()
    }
    var body: some Scene { WindowGroup { RootView() } }
}
```

Alternatif olarak UIKit yaşam döngüsü (lifecycle):

```swift
func application(_ app: UIApplication, didFinishLaunchingWithOptions _: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
    TouchGuard.shared.initialize()
    TouchGuard.shared.start()
    return true
}
```

Hepsi bu kadar. **`UIApplication` alt sınıfı (subclass) yok, `@main` değişikliği yok, view modifier yok, iletilecek gesture yok, `Info.plist` girdisi yok, kullanım açıklaması (usage-description) dizesi yok** — SDK hiçbir izin istemez ve izne tabi hiçbir API'ye dokunmaz.

Ardından, karar verilen her yerde:

```swift
switch TouchGuard.shared.getClassification() {
case .human:      proceed()
case .automation: raiseRiskScore()   // asla tek yetkili değildir
case .unknown:    proceed()          // bilinmeyen suçlu demek değildir
}
```

**`.unknown` durumunu "kanıt yok" olarak değerlendirin, asla şüphe olarak değil.** Kısa bir oturum, basınç bildirmeyen bir cihaz veya bir VoiceOver kullanıcısı haklı olarak bunu üretecektir. `.unknown` durumunda engelleme yapmak, bu SDK'yı bir yanlış pozitif (false-positive) üretecine dönüştürür; ki bu, tasarımın tam olarak kaçınmak için var olduğu şeydir.

## Dokunmalar nasıl gözlemlenir ve neden güvenlidir?

Uygulamanın her penceresine bir `UIGestureRecognizer` alt sınıfı eklenir. Bu, belirli ve test edilebilir bir anlamda pasiftir: **asla `state` ataması yapmaz**, bu nedenle hiçbir zaman tanımaz ve hiçbir zaman başarısız olmaz, dolayısıyla hiçbir zaman eylem (action) göndermez, bir view'daki dokunmaları iptal etmez ve tanıyıcıların birbirine müdahale etmesine neden olan dışlama (exclusion) ilişkilerine asla girmez. `cancelsTouchesInView` değeri false'tur ve her iki `delaysTouches*` bayrağı kapalıdır. Kendi gesture'larınız tam olarak eskisi gibi davranır.

Alternatifler kasıtlı olarak reddedildi. Birçok SDK'nın yaptığı şey `UIWindow.sendEvent(_:)` swizzling işlemidir; bu, süreçteki diğer her SDK'nın da hiçbir tanımlı sıra olmadan değiştiriyor olabileceği bir UIKit sınıfının çalışma zamanı (runtime) değişikliğidir ve olay iletimindeki (event delivery) bir çökme bize atfedilebilir. `UIApplication` sınıfını alt sınıflandırmak, ana makineyi (host) `@main`ini değiştirmeye zorlardı. Pencereler (Windows) zayıf referans (weakly) olarak tutulur, bu nedenle kapatılan bir pencere hala bellekten serbest bırakılır (deallocates).

## API

| Çağrı (Call) | Ne işe yarar |
|---|---|
| `initialize(_ config: TouchGuardConfig = .init())` | idempotenttir; bir keychain okuması yapar. Başlangıçta main thread'de |
| `start()` / `stop()` | gözlemi başlatır/bitirir. `stop()` bellek içi geçmişi (history) temizler |
| `setUserId("usr_f298ab029")` | opak id'nizi (opaque id) ekler; kullanıcı değiştiyse oturumu döndürür (rotates) ve değişikliği hemen raporlar |
| `clearUser()` | çıkış yapma: `userId = nil`, yeni oturum, geçmiş atılır — raporlama anonim olarak devam eder |
| `resetSession()` | yeni `sessionId`, geçmiş temizlenir, `installationId` korunur |
| `setContext(.payment)` | kullanıcının ne yaptığını etiketler. Raporlanır; kararı (verdict) asla değiştirmez |
| `getClassification()` | `.human` / `.automation` / `.unknown` |
| `getResult()` | karar artı puan (score), güven (confidence), hareket sayısı (gesture count) ve kimlikler |
| `evaluateAction("PAYMENT_CONFIRM")` | **senkron** olarak değerlendirir, böylece cevap 250 ms önceki dokunmayı değil, üzerine karar verilen o anki dokunmayı tanımlar. Release modunda 0.19 ms / debug modunda 4.45 ms olarak ölçülmüştür |
| `classificationUpdates` | mevcut değerle başlayan `AsyncStream<TouchClassification>` |
| `installationId()` / `sessionId()` | kendi günlüklerinizle (logs) ilişkilendirmek için |
| `debugSnapshot()` | her bir sinyal, alt özellik (sub-feature) ve ağırlık (weight) — sadece `debugLogging` true olduğunda |
| `setTransport(_:)` | raporların gönderilmesini istiyorsanız, ağ (network) katmanınız |

```swift
Task {
    for await verdict in TouchGuard.shared.classificationUpdates {
        await MainActor.run { badge.isHidden = (verdict != .automation) }
    }
}
```

Analiz, seri bir `.utility` kuyruğunda çalışır: ana makinenin (host) oluşturduğu (rendering) karelerle (frames) rekabet etmemelidir ve seri sıralama, iki örtüşen gesture tamamlanmasının taze bir karardan sonra eski (stale) bir karar iletemeyeceği anlamına gelir.

### `userId` size aittir ve opak olmalıdır

Kendi sistemlerinizin dışında anlamsız olan bir şey iletin — e-posta adresi, telefon numarası veya ad değil, `"usr_f298ab029"` gibi bir şey. Bu sadece bellekte tutulur, asla kalıcı hale getirilmez (persisted) ve asla türetilmez: SDK'nın bir hesap tanımlayıcısını okumasının bir yolu yoktur ve bunu denemez.

Bunu oturum açma (login) durumunuzdan alın ve bu durumun okunduğu ekranlardan ziyade *yazıldığı* yere bağlayın — genellikle tek bir property setter'ı veya bir store — böylece oturum açma ve kapatma işlemleri tek bir çağrı noktasıyla eşzamanlı kalır:

```swift
if let account = session.currentAccount {
    TouchGuard.shared.setUserId("acct_\(account.numericId)")   // opak anahtar, başka bir şey değil
} else {
    TouchGuard.shared.clearUser()          // oturum açmamış olmak gerçek bir durumdur, doldurulacak bir boşluk değildir
}
```

Burada iki tuzak var. Oturum açmış bir kullanıcı modeli (user model), genellikle uygulamada e-postayı, görünen adı (display name) *ve* erişim belirtecini (access token) taşıyan tek tiptir ve bunların hepsi istediğiniz alandan sadece birkaç karakter uzaklıktadır — bilinçli olarak opak sayısal anahtarı seçin. Ve çıkışta `clearUser()` çağrısı kozmetik değildir: yeni bir oturum başlatır, böylece paylaşılan bir telefondaki (handset) bir sonraki kişi öncekinin gesture geçmişini devralmaz (§82). Anonim raporlama tam olarak desteklenir ve durmaz: `clearUser()` oturumu döndürür (rotates), `stop()` çağrısı yapmaz, bu nedenle SDK analiz etmeye ve `userId` olmadan raporlamaya devam eder. Arka uç (backend), bu trafik için hiçbir kullanıcı satırı oluşturmaz; bu nedenle, konsolda (`GET /v1/installations?identity=anonymous`) Kullanıcılar altında değil Kurulumlar (Installations) altında görünür — çıkış yaptıktan sonra boş bir kullanıcı listesi "kimsenin oturum açmadığı" anlamına gelir, "raporlamanın durduğu" anlamına gelmez.

Kimlik değişikliği, siz yaptığınız anda raporlanır ve taşıma katmanının (transport) hız sınırlayıcısının düşürmesine izin verilmeyen tek rapordur. Arka uç, bir kurulumu en yeni raporun adını verdiği kişiye bağlar ve SDK'nın gönderdiği başka hiçbir şey bu bilgiyi taşımaz: oturum açıp ardından ekrana dokunmadan okuyan bir kişi yeni bir analiz üretmez, dolayısıyla bir sonraki gesture'ı beklemeye bırakılan bir girişte cihaz konsolda çıkış yapmış olarak kalırdı. Aynı nedenle, bir rapor yoldayken kullanıcı değiştiyse o rapor gönderilmez, atılır — artık doğru olmayan bir durumu anlatır.

### Neler kalıcı hale getirilir (persisted)

`com.touchguard.identity` servisi altında, keychain'de rastgele bir UUID olan `installationId`:

- `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` — ilk kilit açıldıktan (unlock) sonra arka planda okunabilir ve yedek geri yükleme ile asla yeni bir cihaza taşınmaz (migrated).
- `kSecAttrSynchronizable: false` — iCloud Keychain'in açıkça dışındadır, bu nedenle bir kurulum kimliği (installation id) kazara cihazlar arası bir tanımlayıcı (cross-device identifier) haline gelemez.
- Herhangi bir keychain paylaşım grubu (sharing group) yoktur, bu nedenle başka hiçbir uygulama bunu okuyamaz.

Bu, herhangi bir donanım değerinden türetilmez: `identifierForVendor`'dan, reklam kimliğinden (advertising identifier), seri numarasından veya MAC adresinden türetilmez. Uygulamayı silmek bunun kaybolmasına neden olur ve yeniden yükleme (reinstall) yeni bir kurulumdur (installation). Bu amaçlanan bir durumdur, etrafından dolaşılması (work around) gereken bir sınırlama değildir.

## Yapılandırma (Configuration)

Eşikler (Thresholds) yapılandırmadır, asla koddaki sabitler (constants) değildir. Varsayılanlar, [`shared/detection-spec.md`](../shared/detection-spec.md) dosyasındaki kalibre edilmiş değerlerdir; bunları yalnızca önünüzde yanlış pozitif (false-positive) test seti varken değiştirin.

```swift
var config = TouchGuardConfig()
config.detection.minimumGestures = 3         // asla tek bir dokunmada karar vermeyin
config.detection.automationThreshold = 0.75
config.detection.minimumConfidence = 0.50
config.detection.maxGestureHistory = 100     // RAM sınırı ve gizlilik sınırı
config.privacyMode = .strict                 // üretim varsayılanı
config.sessionTimeoutMinutes = 30
config.enableRemoteReporting = false         // isteğe bağlı; varsayılan endpoint yok
config.analysisMinIntervalMillis = 250
TouchGuard.shared.initialize(config)
```

Aralık dışı (out-of-range) değerler hata vermek (trapping) yerine varsayılana kenetlenir (clamped) ve her bir değişiklik `debugSnapshot()?.configViolations` içine kaydedilir. Yeni bir yapılandırmayla `initialize`ı tekrar çağırmak, kurulum kimliğini veya mevcut oturumu kaybetmeden bunu uygular.

Hiçbir eşik (threshold) değişikliği `.automation` durumunu tek bir sinyalden ulaşılabilir kılamaz: iki bağımsız sinyalin her birinin önce 0.70'i aşması gerekir ve bu kapı (gate) yapılandırılarak devre dışı bırakılamaz.

## Gizlilik modları

`.strict` (varsayılan), kararı (verdict), puanı, güveni, hareket sayısını ve cihaz beyaz listesini (whitelist) iletir. `.balanced`, beş sinyal değerini ve hareket türü sayılarını ekler — tersine çevrilemez toplamlardır (irreversible aggregates) ("yörünge = 0.31" hiçbir şeyi yeniden oluşturmaz), ancak davranışsal (behavioral) olduğundan katılım (opt-in) gerektirir.

Hiçbir mod bir koordinatı, bir basınç (pressure) okumasını, bir zaman damgası (timestamp) serisini veya bir hareket yolunu (gesture path) iletmez veya diske yazmaz. `TelemetryPayload` bunları ifade edebilecek hiçbir alana sahip değildir.

## Raporları gönderme

Paketlenmiş bir ağ iletişimi (networking) yoktur, derlenmiş bir uç nokta (endpoint) yoktur. Kendi kimliği doğrulanmış aktarımını (authenticated transport) gönderen bir SDK bir kimlik bilgisi (credential) göndermelidir ve bir uygulama paketindeki kimlik bilgisi, bir saldırganın sahip olduğu bir kimlik bilgisidir (§95). Zaten sahip olduğunuz ağı enjekte edin (inject):

```swift
struct MyTransport: TelemetryTransport {
    func send(_ payload: TelemetryPayload) async -> Bool {
        await MyAPI.post(payload)   // sizin kimlik doğrulamanız, sizin yeniden deneme politikanız
    }
}
TouchGuard.shared.setTransport(MyTransport())
```

Uygulamalar (Implementations) bloklamamalı (block) ve hata fırlatmamalıdır (throw); herhangi bir başarısızlık "raporlanmadı" olarak değerlendirilir. Referans alıcı için [`docs/backend.md`](backend.md) dosyasına bakın.

### Veya referans aktarımı (transport) bağlayın (link)

Bu aktarımı (transport) elle yazmak; HMAC imzalama dizesini (signing string), özetli gövde (body-by-hash) bağlamasını, gönderme kısıtlayıcısını (send throttle), anahtar önbelleğe almayı (key caching) ve 401 güdümlü anahtar yenilemeyi (key refresh) yazmak anlamına gelir — yaklaşık 150 satır ve ince (subtly) bir şekilde yanlış yapılması kolay olan kısımlar, sessizce başarısız olan kısımlardır. `TouchGuardTransport`, aynı paketin tüm bunları yapan **isteğe bağlı üçüncü bir ürünüdür**:

```swift
import TouchGuard
import TouchGuardTransport

var configuration = HTTPTelemetryTransport.Configuration(
    baseURL: URL(string: "https://tg.example.com")!   // sizin dağıtımınız; SDK varsayılan belirlemez
)
configuration.minimumReportInterval = 5               // 20:1 karşı 250 ms analiz aralığı

// Sağladığınız tek şey: zaten kimliğini doğruladığı oturum üzerinden *kendi* arka ucunuza (backend) bir çağrı. SDK'daki hiçbir şey bir anahtar üretemez (mint) — arayanın gerçek olduğunu yalnızca sunucunuz bilir.
let keys = KeychainIngestKeyProvider { installationId in
    try await MyAPI.provisionTouchGuardKey(installationId: installationId)
}

TouchGuard.shared.setTransport(HTTPTelemetryTransport(configuration, keyProvider: keys))
```

Sizin tarafınızda, bu tek çağrı sunucudan sunucuya (server-to-server) kimlik bilgisiyle sağlama (provisioning) uç noktasına iletilir — bkz. [`docs/backend.md`](backend.md#provisioning-a-key-at-runtime) içindeki "Çalışma zamanında bir anahtar sağlama (Provisioning a key at runtime)".
Sağlama anahtarı sunucunuzda kalır; uygulama yalnızca kendi kurulumu için üretilmiş veri alma (ingest) anahtarını görür.

#### …veya temel (base) URL dışında hiçbir şey olmadan

Soracak bir arka ucunuz (backend) yoksa ve dağıtımda `TG_SELF_ENROLLMENT_ENABLED=true` ise, getirme closure'ı (fetch closure) doğrudan toplayıcıyı (collector) çağırabilir. Bu durumda uygulama hiçbir kimlik bilgisi (credential) tutmaz ve tüm istemci tarafı yapılandırması tek bir URL'dir:

```swift
let keys = KeychainIngestKeyProvider { installationId in
    var request = URLRequest(url: baseURL
        .appendingPathComponent("v1/installations/\(installationId)/enroll"))
    request.httpMethod = "POST"
    let (data, response) = try await URLSession.shared.data(for: request)
    // 201 → {"secret": "…"}. 409 bu kurulumun zaten kaydedildiği anlamına gelir (iptal edilmiş veya döndürülmüş (rotated) olabilir) ve 503 dağıtımda kendi kendine kaydın (self-enrollment) kapalı olduğu anlamına gelir; her ikisi de tekrar denemeye değmez, bu nedenle rapor aralığı başına bir istek harcamak yerine bunu kilitleyin (latch) ve sormayı bırakın.
    guard (response as? HTTPURLResponse)?.statusCode == 201,
          let secret = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["secret"]
              as? String
    else { throw EnrollmentError.refused }
    return secret
}
```

Uygulamanızın API istemcisi yerine doğrudan `URLSession` kullanın: kullanıcı arayüzüne (UI) bağlı bir istemci bir bakım penceresi (maintenance modal) veya oturum süresi dolmuş bir giriş ekranı (login sheet) açabilir ve arka plandaki bir telemetri anahtarı getirme işlemi asla kullanıcının istemediği bir iletişim kutusuna (dialog) neden olmamalıdır.

Bunu seçmeden önce [`docs/backend.md`](backend.md#self-enrollment-when-the-base-url-has-to-be-enough) içindeki "Kendi kendine kayıt (Self-enrollment), temel URL'nin (base URL) yeterli olması gerektiğinde" bölümünü okuyun. Kısa versiyon: anahtar paketin (bundle) dışında kalır, ancak açık bir uç nokta (endpoint) uygulamanızı ona ulaşabilen herkesten ayırt edemez, bu nedenle bir imza artık göndericinin uygulamanın gerçek bir kopyası olduğunu kanıtlamaz. Kayıt (Enrollment) kurulum başına bir kezdir, bu nedenle iptal edilmiş bir kurulum (revoked install), kendini yeniden kabul etmek yerine tamamen raporlamayı durdurur.

Bir entegrasyonun uğraşmak zorunda kalmaması için modülün hallettikleri:

| Konu (Concern) | Davranış (Behaviour) |
|---|---|
| İmzalama (Signing) | `HMAC-SHA256(key, "ts.nonce.sha256(body))")`, tam olarak POST edilen byte'lar üzerinden imzalanır |
| Kısıtlama (Throttling) | Her `minimumReportInterval` başına bir rapor, *deneme (attempt)* üzerine harcanır, böylece bir kesinti 4 Hz'de tekrar denenemez. Giriş veya çıkış bunun dışındadır: yuvayı (slot) yine harcar ama asla düşürülmez |
| Anahtar depolama (Key storage) | keychain, `AfterFirstUnlockThisDeviceOnly`, senkronize edilemez (non-synchronizable), kurulum başına |
| Anahtar yenileme (Key refresh) | Bir `401` önbelleğe alınan anahtarı atar, yeniden getirir ve yeni bir nonce ile **bir kez** tekrar dener |
| Soğuk başlangıç yarışları (Cold-start races) | single-flight (tek uçuş), bu nedenle eşzamanlı iki rapor tek bir sağlama (provisioning) çağrısına neden olur |
| `429` | tekrar denemeden önce `Retry-After` (Sonra Dene) başlığına uyar (honours) |
| Düz metin (Plaintext) HTTP | `allowsInsecureHTTP = true` olmadığı sürece reddedilir ve asla sessizce sürümsüzleştirilmez (downgraded) |
| Hatalar (Failures) | günlüğe kaydedilir, asla fırlatılmaz (thrown), asla diske kuyruklanmaz — eski (stale) bir karar sonrakinden daha değersizdir |

Hala `TouchGuard`'ın kendisinde uç nokta (endpoint), kimlik bilgisi (credential) ve HTTP istemcisi (client) yoktur: `TouchGuardTransport`u bağlamayan bir entegrasyon bunların hiçbirini içermez, bu yüzden bir bayrak (flag) yerine ayrı bir üründür.

Bağlantıyı yaparken `configuration.debugLogging = true` olarak ayarlayın. Reddedilen bir rapor, durumu ve sunucunun mesajını günlüğe kaydeder (logs) — beş dakika ile bir öğleden sonra arasındaki farktır, çünkü bir alan adındaki sessiz bir `400` hatası tam olarak "SDK çalışmıyor" gibi görünür.

## Erişilebilirlik (Accessibility)

VoiceOver, Switch Control ve AssistiveTouch, gerçek bir kişi adına sentetik görünümlü olaylar (events) üretir. Biri aktif olduğunda, TouchGuard 3 kat daha fazla hareket (gesture) gerektirir ve güveni azaltır, böylece bu oturumlar bir suçlama yerine `.unknown` durumuna çözümlenir (resolve). `TouchGuardResult.accessibilityActive` bunu raporlar. **Bu bayrağı bir risk olarak değerlendirmeyin.**

## Beklenmedik bir kararı hata ayıklama (Debugging)

```swift
var config = TouchGuardConfig()
config.debugLogging = true
TouchGuard.shared.initialize(config)

guard let s = TouchGuard.shared.debugSnapshot() else { return }
print("raw \(s.rawScore) → gated \(s.result.automationScore)")
for (name, signal) in s.signals { print("\(name) = \(signal.value as Any) (\(signal.availability))") }
```

`rawScore`, doğrulama (corroboration) kapısından *önceki* birleştirilmiş puandır; `result.automationScore` ise sonrasıdır. Büyük bir fark, bir sinyalin tek başına ateşlendiği (fired) ve kapının onu doğru bir şekilde yükseltmeyi (escalate) reddettiği anlamına gelir. `debugSnapshot()`, `debugLogging` açık olmadığı sürece `nil` döndürür.

`ios-sdk/ExampleApp`, tüm bunları canlı olarak gösteren bir SwiftUI panosudur (dashboard) — karar, puan, güven, her bir sinyal ve kullanılabilirliği (availability), hareket türü sayıları — ve kendi hareketlerinizin (gestures) nasıl puanlandığını görmenin en hızlı yoludur.

Bir otomasyon koşumunu (harness) o panoya yönlendirip ürettiği ham `UITouch` değerlerini okumak için — basma süreleri, dokunuş-içi örnek sayıları, temas yarıçapı, kuvvet yeteneği — `tools/measure_ios_touches.sh` betiğini çalıştırın. Betik, bağlı bir cihazdaki uygulamayı XCUITest üzerinden enjekte dokunuşlarla sürer (Appium'un iOS sürücüsünün kullandığı mekanizmanın aynısı) ve elle dokunulmuş bir referansa karşı karşılaştırmayı yazdırır. Bkz. [`docs/measurement-harness.tr.md`](measurement-harness.tr.md).

## Yerel arka uca (backend) karşı gerçek bir cihazda test etme

Motor bir dizüstü bilgisayarda (aşağıda) tam olarak doğrulanmıştır (verified), ancak *toplayıcı (collector)* doğrulanmamıştır: gerçek bir telefon (handset); gerçek parmak basıncının, temas alanının (contact area), yenileme hızının (refresh rate) ve dokunma ritminin (touch cadence) var olduğu tek yerdir. Bu, bunun için olan döngüdür.

**1. Paketi ekleyin.** Xcode'da, *File → Add Package Dependencies… → Add Local…* yolunu izleyin ve `ios-sdk/` dizinini seçin, ardından uygulama hedefine (target) hem `TouchGuard` hem de `TouchGuardCore`u ekleyin. `project.pbxproj` dosyasında bu; bir `relativePath` (göreceli yol) içeren bir `XCLocalSwiftPackageReference`, ona işaret eden iki `XCSwiftPackageProductDependency` girdisi ve Frameworks aşamasında iki `PBXBuildFile`dır. `xcodebuild -list`, çözümlendiğinde (resolved) `TouchGuard: … @ local` yazdırır.

**2. Arka ucu (backend) LAN'da yayınlayın.** `docker-compose.yml` API'yi `127.0.0.1`'e bağlar, bu nedenle bir telefon ona ulaşamaz. Overlay (Kaplama) yalnızca şunu değiştirir:

```bash
docker compose -f docker-compose.yml -f docker-compose.device.yml up -d --build api
ipconfig getifaddr en0        # uygulamaya konulacak adres
```

Test bittiğinde onu kapatın (`docker compose down`) — çalışırken (up), o ağdaki her şey düz (plain) HTTP konuşan ve `/ui` sunan bir API'ye ulaşabilir.

**3. Ana uygulamaya (host app) imzalı bir aktarım (signed transport) verin.** Tasarım gereği SDK'nın hiçbiri yoktur (§95). Kısa yol, `TouchGuardTransport` ürününü de eklemek ve `allowsInsecureHTTP = true` ile onu LAN adresine yönlendirmektir, böylece ona `TG_DEV_SHARED_INGEST_KEY` değerini döndüren bir fetch closure verilir — bu, arka ucun (backend) herhangi bir kurulumdan (installation) kabul ettiği ve `TG_ENVIRONMENT=production` olduğunda doğrudan reddettiği paylaşılan geliştirme anahtarıdır:

```swift
#if DEBUG
var configuration = HTTPTelemetryTransport.Configuration(baseURL: URL(string: "http://<mac-ip>:8000")!)
configuration.allowsInsecureHTTP = true      // sadece LAN test düzeneği (rig)
configuration.debugLogging = true
let keys = KeychainIngestKeyProvider.inMemory { _ in "dev-shared-ingest-key" }
TouchGuard.shared.setTransport(HTTPTelemetryTransport(configuration, keyProvider: keys))
#endif
```

Paylaşılan anahtar (shared key) en kısa yoldur ve burada sizi üretime (production) takip edemeyecek tek şeydir. Eğer düzeneği (rig) gönderilen (shipped) uygulamanın bağlanacağı gibi bağlamayı tercih ederseniz, `#if DEBUG` kısmını atın (drop) ve bunun yerine ["…veya temel URL dışında hiçbir şey olmadan"](#or-with-nothing-but-the-base-url) bölümündeki kendi kendine kayıt (self-enrollment) closure'ını kullanın — compose zaten `TG_SELF_ENROLLMENT_ENABLED=true` olarak ayarlanmıştır, bu nedenle bu düzeneğe karşı değiştirilmeden çalışır ve o zaman silinmesi unutulabilecek sadece geliştirmeye özel bir dal (branch) kalmaz.

Bunun yerine kendi çözümünüzü (Rolling your own) yazmak, ana uygulamada sadece hata ayıklamaya özel (debug-only) ~60 satırdır: yükü (payload) `shared/schemas/telemetry.schema.json` içindeki şekle serileştirin (serialize), ardından

```swift
let signing = "\(timestampMillis).\(nonce).\(sha256Hex(body))"
let signature = hmacSHA256Hex(key: ingestKey, message: signing)   // CryptoKit
// başlıklar: X-TG-Installation, X-TG-Timestamp, X-TG-Nonce, X-TG-Signature
```

Gövde **hash yoluyla (by hash)** bağlanır, böylece imzalanan byte'lar gönderilen byte'lardır — aynı nesnenin yeniden serileştirilmiş halini asla değil, POST etmek üzere olduğunuz `Data`yı imzalayın.

Burada üç şey sorun çıkarır (bite):

- **Hız sınırları (Rate limits).** SDK her `analysisMinIntervalMillis` (varsayılan olarak 250 ms) sürede yeniden analiz yapar ve her seferinde raporlar. Arka uç (backend), kurulum başına dakikada 60 isteğe izin verir. Aktarımda kısıtlama (Throttle) yapın — her 5 saniyede bir rapor yeterlidir ve her 250 ms'de bir konsol satırı zaten okunamaz.
- **ATS.** Düz bir HTTP (plain-HTTP) LAN adresi, ana uygulamanın `Info.plist` dosyasında `NSAllowsArbitraryLoads` (veya o adres için bir `NSExceptionDomains` girdisi) gerektirir. Sadece hata ayıklama (Debug) yapıları (builds) için.
- **Bunu `#if DEBUG` arkasında tutun.** Veri alma (ingest) anahtarı dahil: bir sürüm (release) yapısı hiçbir TouchGuard uç noktası (endpoint) ve kimlik bilgisi (credential) içermemelidir. Üretimde (production), aktarım (transport), ana uygulamanın kendi kimliği doğrulanmış arka ucundan (backend) çalışma zamanında (runtime) kurulum başına (per-installation) bir anahtar alır.

**4. İzleyin.** `open http://<mac-ip>:8000/ui` — girilecek bir anahtar yoktur — ve kurulum (installation), hareket sayısı (gesture count), insan/otomasyon/kararsız (undecided) çeteleleri (tallies) ve oturum başına bir satır (uygulamaya her ziyaret için bir tane, çünkü uygulama ön plana (foreground) döndüğünde entegrasyon oturumu döndürür) içeren bir cihaz satırı olarak görünür. Uygulama `.balanced` modunda raporlama yaptığında satırı açmak, türüne göre bu hareketlerin ne olduğunu da gösterir; `.strict` modunda sayfa sıfır göstermek yerine dökümün (breakdown) gönderilmediğini söyler. İlk üç hareket (gesture) için `UNKNOWN`, yaklaşık dördüncüden itibaren bir karar bekleyin — bu, güven (confidence) tabanının işini yapmasıdır, bir hata (failure) değildir (§27).

**Veya tüm düzeneği (rig) tek bir komutta kontrol edin.** `tools/verify_ios_integration.py` Mac'te çalışır ve arka ucun (backend) dışında bozulan (break) parçaları test eder — geri döngüye (loopback) bağlı, bu yüzden hiçbir cihazın ulaşamayacağı API, DHCP tarafından geride bırakılan bir temel (base) URL, ATS, eski (stale) bir anahtar:

```bash
python3 tools/verify_ios_integration.py            # uçuş öncesi (preflight): yapılandırma → ulaşılabilirlik (reachability) → imzalı gidiş dönüş
python3 tools/verify_ios_integration.py --watch     # sonra uygulamaya dokunun; inen (lands) her yeni rapor yazdırılır
```

Uygulamanın `TouchGuardManager.swift` dosyasını kendi bulur (veya `--app-config` iletin) ve içinden temel URL'yi, anahtarı, aralığı (interval) ve gizlilik modunu okur, böylece kontrol elle tekrarlanan bir değere karşı değil, uygulamanın gerçekte ne yapmaya yapılandırıldığına karşı çalışır. Her başarısızlık (failure) bir `fix:` satırı yazdırır. Kendi kendine kayıt olan (self-enrolls) bir uygulama, gerçekte çağırdığı uç nokta (endpoint) üzerinden kontrol edilir: gidiş dönüş, paylaşılan (shared) anahtar yerine yeni kaydedilmiş (enrolled) bir anahtarla imzalar ve kaydın kapalı olduğu bir dağıtım (deployment), hiçbir şeyin gelmemesinin nedeni olarak adlandırılır.

Ayrıca **negatif kontroller** çalıştırır — tahrif edilmiş (tampered) bir gövde, tekrarlanan (replayed) bir nonce, eski bir zaman damgası (timestamp), beyan edilmemiş (undeclared) bir alan, imzasız bir istek her biri reddedilmelidir ve döndürülmüş (rotated) bir anahtar öncekinin geçerliliğini yitirmesine (invalidate) neden olmalıdır. Bunlar olmadan yeşil bir çalıştırma yalnızca arka ucun (backend) bir şeyleri kabul ettiğini kanıtlar, ki bu imzaları doğrulamakla aynı şey değildir. Yazdığı prob (probe) satırlarını siler (onları tutmak için `--skip-cleanup` kullanın).

## Bu depoyu (repository) oluşturma (Building) ve test etme

```bash
cd ios-sdk
swift test                                   # 129 test: motor, platform kabuğu (shell), paylaşılan eşlik (parity), aktarım (transport)
swift test --filter TouchGuardTransportTests # imzalama vektörü, anahtar yaşam döngüsü, zarf vs. şema
swift test --filter VectorParityTests        # ±0.001 platformlar arası (cross-platform) sözleşme
swift test --filter PerformanceTests         # docs/performance.md içindeki bütçe (budget)
swift test -c release --filter PerformanceTests   # bir uygulamanın gerçekte bağladığı yapılandırma
xcodebuild -scheme TouchGuard -destination 'generic/platform=iOS Simulator' build
```

`swift test`, macOS'te hiçbir simülatör olmadan çalışır, çünkü `TouchGuardCore` standart kütüphaneden başka bir şeyi içe aktarmaz (import) ve `TouchGuard` içindeki UIKit dosyaları `#if canImport(UIKit)` arkasında yer alır. macOS'te platform kabuğu (platform shell), enjekte edilebilir bağlantı noktalarına (injectable seams) indirgenir (degrades) ve ön yüz (facade) hala oluşturulur ve test edilir — ki tüm motorun dizüstü bilgisayarda doğrulanabilir (verifiable) olmasının ve aynı `shared/test-vectors`'ün bu portu ve Kotlin portunu aynı sayılarla tutabilmesinin nedeni budur.

Her şey tam eşzamanlılık (concurrency) denetimiyle Swift 6 dil modunda (language mode) derlenir (builds). Dokunma gözlemcisi (touch observer) üzerinde, değişmezi (invariant) beyanında belirtilen bir tane `@unchecked Sendable` vardır: her depolanan özellik (stored property) yalnızca bir `@MainActor` metodunun içinde dokunulur.

## Bunları yapmayın

- **Bir kullanıcıyı tek başına `.automation` nedeniyle engellemeyin.** İstemci (client), bir saldırganın kontrol ettiği bir donanım üzerinde çalışır ve yamalanabilir (patched). Bunu sunucu tarafı kanıtlarla birleştirin — [`docs/threat-model.md`](threat-model.md), T12 ve T13.
- **Bunu %100 bot algılama olarak tanımlamayın.** Değildir; tehdit modeli (threat model) hangi tehditlerin dürüstçe iddia edilemeyeceğini söyler.
- **`.unknown` veya `accessibilityActive`i bir risk olarak değerlendirmeyin.**
- **`userId` olarak bir e-posta, telefon numarası veya ad iletmeyin.**
- **Sağlama (provisioning) anahtarını uygulamaya koymayın.** *Herhangi bir* kurulum kimliği için bir veri alma (ingest) anahtarı üretir (mints), bu nedenle bir paket (bundle) içinde o tüm filonun (fleet) anahtarıdır. Uygulama arka ucunuzu (backend) çağırır; arka ucunuz o anahtarı tutar. Kendi kendine kayıt (Self-enrollment), uygulamanın onsuz bir anahtar alması için desteklenen yoldur — kendi yolundaki (path) id için yalnızca bir kez üreten bir uç nokta (endpoint), herhangi bir id için üreten bir kimlik bilgisinden (credential) farklı bir şeydir.
- **Paylaşılan geliştirme veri alma (ingest) anahtarını göndermeyin (ship).** Herhangi bir kurulumdan kabul edilir, ki bu kurulum başına bir kimlik bilgisinin tam tersidir. Arka uç bunu `TG_ENVIRONMENT=production` altında reddeder, ancak bir sürüm yapısı (release build) bunu en başta içermemelidir.
- **Taze (fresh) bir analiz bekleyerek `getResult()` metodunu bir döngü içinde çağırmayın.** Son hesaplanan kararı (verdict) döndürür; analiz tasarım gereği 4 Hz'e kısıtlanmıştır (throttled). Şu anda gerçekleşen dokunmayla ilgili bir yanıt için `evaluateAction()` metodunu kullanın.
