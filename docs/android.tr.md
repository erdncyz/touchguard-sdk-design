# Android'de TouchGuard — entegrasyon kılavuzu

*[English](android.md)*

`minSdk 24`, `compileSdk 36`, JVM hedefi 17, Kotlin 2.4. İki artifact, her ikisi de Apache-2.0:

```kotlin
dependencies {
    implementation("com.touchguard:touchguard:1.0.0")
}
```

İhtiyacınız olan tek satır budur. `com.touchguard:touchguard-core` geçişli olarak (transitively) gelir — ayrı olarak yayınlanmasının nedeni tek başına kullanışlı olmasıdır (çevrimdışı kalibrasyon, kaydedilmiş jestlerin bir JVM'de yeniden oynatılması), adını belirtmeniz gerektiği için değil.

## Üç satırlık entegrasyon

```kotlin
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        TouchGuard.initialize(this)   // eşdeğerli (idempotent); tekrar çağrılması güvenlidir
        TouchGuard.start()
    }
}
```

Hepsi bu kadar. **Görünüm alt sınıflandırması (view subclassing), ekran başına kablolama (per-screen wiring), yönlendirilecek dokunma delegesi (touch delegate) ve izin (permission) yoktur**. `initialize`, `Application.ActivityLifecycleCallbacks` kaydeder ve her Activity'nin pencere geri çağrısını sarmalayarak `dispatchTouchEvent` olayını *gözlemleyebilmesini* sağlar; olay dokunulmadan geçirilir ve asla tüketilmez. Uygulamanız zaten pencere geri çağrısını sarmalıyorsa, TouchGuard onu değiştirmek yerine sizinkine zincirleme bağlanır.

Sonra, kararın verildiği her yerde:

```kotlin
when (TouchGuard.getClassification()) {
    TouchClassification.HUMAN      -> proceed()
    TouchClassification.AUTOMATION -> raiseRiskScore()   // asla tek yetkili değildir
    TouchClassification.UNKNOWN    -> proceed()          // UNKNOWN (BİLİNMEYEN) suç değildir
}
```

**`UNKNOWN` durumunu "kanıt yok" olarak değerlendirin, asla şüphe olarak değil.** Kısa bir oturumun, basınç bildirmeyen bir cihazın veya bir erişilebilirlik (accessibility) kullanıcısının meşru olarak ürettiği şey budur. `UNKNOWN` durumunda engelleme yapmak, bu SDK'yı bir risk sinyalinden ziyade yanlış pozitif (false-positive) üreten bir araca dönüştürür ki tüm tasarımın kaçınmaya çalıştığı tek sonuç budur.

## API

| Çağrı | Ne işe yarar |
|---|---|
| `initialize(context, config = TouchGuardConfig())` | eşdeğerli (idempotent); kurulum kimliğini (installation id) okur veya oluşturur, toplayıcıyı kurar |
| `start()` / `stop()` | gözlemi başlatır/bitirir. `stop()` bellek içi geçmişi temizler |
| `setUserId("usr_f298ab029")` | opak kimliğinizi ekler. Kullanıcı değiştiyse yeni bir oturum başlatır ve değişikliği hemen raporlar |
| `clearUser()` | çıkış (logout): `userId = null`, yeni oturum, geçmiş düşürülür — raporlama anonim olarak devam eder |
| `resetSession()` | yeni `sessionId`, geçmiş temizlenir, `installationId` korunur |
| `setContext(TouchContext.PAYMENT)` | kullanıcının ne yaptığını etiketler. Raporlanır; kararı asla değiştirmez |
| `getClassification()` | `HUMAN` / `AUTOMATION` / `UNKNOWN` |
| `getResult()` | karar artı puan (score), güven (confidence), jest sayısı ve kimlikler (identities) |
| `evaluateAction("PAYMENT_CONFIRM")` | **senkron** olarak değerlendirir, böylece cevap 250 ms önceki değil, şu anki dokunmayı tanımlar. 0.35 ms olarak ölçülmüştür |
| `observeClassification()` | `StateFlow<TouchClassification>`, birleştirilmiş (conflated), mevcut değerle başlar |
| `installationId()` / `sessionId()` | kendi loglarınızla ilişkilendirmek için |
| `debugSnapshot()` | her sinyal, alt özellik ve ağırlık — yalnızca `debugLogging = true` olduğunda |
| `setTransport(transport)` | raporların gönderilmesini istiyorsanız ağ katmanınız |

### `userId` size aittir ve opak olmalıdır

Kendi sistemleriniz dışında hiçbir anlam ifade etmeyen bir kimlik iletin: E-posta adresi, telefon numarası veya ad değil, `"usr_f298ab029"` gibi bir şey olmalı. TouchGuard bunu yalnızca RAM'de saklar, asla kalıcı hale getirmez ve asla türetmez veya tahmin etmez — SDK'nın bir hesap tanımlayıcısını okuma yolu yoktur ve denemez.

Çıkış yaparken, oturumu döndüren `clearUser()` işlevini çağırın, böylece paylaşılan bir ahizedeki bir sonraki kişi öncekinin jest geçmişini devralmaz (§82). Bu hiçbir şeyi durdurmaz: yalnızca `stop()` bunu yapar, bu nedenle SDK analiz etmeye ve zarftan çıkarılmış `userId` ile rapor vermeye devam eder. Bu trafiğin arka uçta (backend) bir kullanıcı satırı yoktur, bu nedenle konsolda Kurulumlar (Installations) altında gösterilir (`GET /v1/installations?identity=anonymous`) ve asla bir kullanıcı altında gösterilmez — çıkış işleminden sonra boş bir kullanıcı listesi "raporlama durduruldu" anlamına değil, "kimse oturum açmadı" anlamına gelir.

Kimlik değişikliği, siz yaptığınız anda raporlanır ve taşıma katmanının (transport) hız sınırlayıcısının düşürmesine izin verilmeyen tek rapordur. Arka uç, bir kurulumu en yeni raporun adını verdiği kişiye bağlar ve SDK'nın gönderdiği başka hiçbir şey bu bilgiyi taşımaz: oturum açıp ardından ekrana dokunmadan okuyan bir kişi yeni bir analiz üretmez, dolayısıyla bir sonraki jesti beklemeye bırakılan bir girişte cihaz konsolda çıkış yapmış olarak kalırdı. Aynı nedenle, bir rapor yoldayken kullanıcı değiştiyse o rapor gönderilmez, atılır — artık doğru olmayan bir durumu anlatır.

### Neler kalıcı hale getirilir (persisted)

Yalnızca bir rastgele UUID, `installationId`, uygulama kapsamlı `EncryptedSharedPreferences` içinde. Başka hiçbir şey yok — `userId`, oturum, dokunma verisi, puanlar (scores) yok. Herhangi bir donanım değerinden türetilmez: `ANDROID_ID`, IMEI, MAC adresi, reklam kimliği (advertising id) veya seri numarası değil. Uygulamayı kaldırmak bunu kaybettirir ve yeniden yükleme yeni bir kurulumdur (installation). Etrafından dolaşılması gereken bir kısıtlama değil, hedeflenen davranış budur.

## Yapılandırma (Configuration)

Eşikler (Thresholds) yapılandırmadır, asla kodda sabit değildir. Varsayılanlar, [`shared/detection-spec.md`](../shared/detection-spec.md) dosyasındaki kalibre edilmiş olanlardır; bunları yalnızca yanlış pozitif (false-positive) test paketi önünüzdeyken değiştirin.

```kotlin
TouchGuard.initialize(
    this,
    TouchGuardConfig(
        detection = DetectionConfig(
            minimumGestures = 3,         // asla tek bir dokunuşla karar vermeyin
            humanThreshold = 0.30,
            automationThreshold = 0.75,
            minimumConfidence = 0.50,
            maxGestureHistory = 100,     // RAM sınırı ve gizlilik sınırı
        ),
        privacyMode = PrivacyMode.STRICT,        // üretim varsayılanı (production default)
        sessionTimeoutMinutes = 30,
        enableRemoteReporting = false,           // isteğe bağlı (opt-in), varsayılan bir uç nokta (endpoint) yok
        analysisMinIntervalMillis = 250,
        debugLogging = false,
    ),
)
```

Aralık dışı bir değer fırlatmak (throwing) yerine varsayılana kenetlenir (clamped) ve değiştirme işlemi `debugSnapshot().configViolations` içine kaydedilir. Hatalı bir yapılandırma nedeniyle barındıran uygulamayı çökerten bir SDK, asıl görevinde başarısız olmuştur (§85).

`automationThreshold` değerini yükseltmek `AUTOMATION` sonucunu daha nadir hale getirir; onu düşürmek algılamayı **sadece** daha iyi hale getirmez, yanlış pozitiflerle geri çağırma (recall) satın alır. Ayrıca, hiçbir eşik değişikliğinin `AUTOMATION` sonucunu tek bir sinyalden ulaşılabilir kılamayacağını unutmayın: En az iki bağımsız sinyalin her biri önce 0.70'i aşmalıdır ve bu geçit yapılandırma ile kaldırılamaz.

## Gizlilik modları (Privacy modes)

`STRICT` (varsayılan) kararı, puanı, güveni, jest sayısını ve cihaz beyaz listesini (whitelist) iletir.
`BALANCED` beş sinyal değerini ve jest türü sayılarını ekler — tersine çevrilemez toplamlardır ("yörünge = 0.31" hiçbir şeyi yeniden oluşturmaz), ancak davranışsaldır, bu nedenle isteğe bağlıdır (opt-in).

Her iki mod da bir koordinatı, bir basınç okumasını, bir zaman damgası (timestamp) serisini veya bir jest yolunu iletmez veya diske yazmaz. `TelemetryPayload`, bunları ifade edebilecek kapasitede bir alana sahip değildir ve JSON Schema `additionalProperties: false` olarak ayarlıdır, bu nedenle gelecekteki bir düzenleme sessizce bir tane ekleyemez.

## Raporları gönderme

SDK'nın içine derlenmiş paket bir HTTP istemcisi veya uç noktası (endpoint) yoktur. Bu bir güvenlik duruşudur: Kendi kimlik doğrulamalı aktarımını sunan bir SDK, bir kimlik belgesi (credential) de sunmalıdır ve bir APK'daki kimlik belgesi, saldırganın sahip olduğu bir kimlik belgesidir (§95). Uygulamanızın zaten kimlik doğrulamalı ağ iletişimi var — onu enjekte edin:

```kotlin
TouchGuard.setTransport(object : TelemetryTransport {
    override suspend fun send(payload: TelemetryPayload): Boolean =
        myApiClient.postTouchGuard(payload)   // sizin kimlik doğrulamanız, sizin yeniden deneme politikanız
})
```

Uygulamalar (Implementations) engellememeli (block) ve hata fırlatmamalıdır (throw); SDK herhangi bir hatayı "raporlanmadı" olarak değerlendirir ve devam eder. HMAC şeması ve tekrar (replay) penceresi dahil olmak üzere referans alıcı için [`docs/backend.md`](backend.md) dosyasına bakın.

### Veya referans aktarımını (transport) alın

Bu aktarımı elle yazmak, HMAC imzalama dizesini, hash'e dayalı gövde bağlamasını (body-by-hash binding), bir gönderim kısıtlamasını (send throttle), anahtar önbelleğe almayı ve 401 ile yönlendirilen anahtar yenilemeyi yazmak anlamına gelir — ve ince bir şekilde yanlış yapması kolay olan kısımlar, sessizce başarısız olan kısımlardır. `touchguard-transport`, tüm bunları yapan **isteğe bağlı ikinci bir artifact'tir**:

```kotlin
// build.gradle.kts
implementation("com.touchguard:touchguard:1.0.0")
implementation("com.touchguard:touchguard-transport:1.0.0")
```

```kotlin
import com.touchguard.transport.CachingIngestKeyProvider
import com.touchguard.transport.HttpTelemetryTransport

// Sağladığınız tek şey: Halihazırda kimlik doğrulaması yaptığı oturum üzerinden *kendi* arka ucunuza bir çağrı. SDK'daki hiçbir şey bir anahtar basamaz (mint) — arayanın gerçek olduğunu yalnızca sizin sunucunuz bilir.
val keys = CachingIngestKeyProvider(this) { installationId ->
    myApi.provisionTouchGuardKey(installationId)
}

TouchGuard.initialize(this, TouchGuardConfig(enableRemoteReporting = true))
TouchGuard.setTransport(
    HttpTelemetryTransport(
        HttpTelemetryTransport.Configuration(
            baseUrl = "https://tg.example.com",       // dağıtımınız; SDK varsayılan bir isim belirtmez
            minimumReportIntervalMillis = 5_000,      // 250 ms'lik analiz aralığına karşı 20:1
        ),
        keyProvider = keys,
    ),
)
TouchGuard.start()
```

Kendi tarafınızda, bu tek çağrı, sunucudan sunucuya kimlik belgesiyle sağlama (provisioning) uç noktasına yönlendirir — [`docs/backend.md`](backend.md#provisioning-a-key-at-runtime) içinde "Çalışma zamanında bir anahtar sağlama (Provisioning a key at runtime)" bölümüne bakın. Sağlama anahtarı sunucunuzda kalır; uygulama yalnızca kendi kurulumu (installation) için basılmış olan alım anahtarını (ingest key) görür.

Modül `android.permission.INTERNET` iznine ihtiyaç duyar ve kasıtlı olarak bunu **bildirmez**: Bir kütüphane manifestosu ana uygulamanınkine birleşir, bu yüzden onu bildirmek, hiç olmamasını seçen uygulamalara ağ erişimi ekler. Uygulamanızda bu satır henüz yoksa, ekleyin.

#### …veya yalnızca taban URL (base URL) ile

Soru soracak size ait bir arka uç (backend) yoksa ve dağıtımda `TG_SELF_ENROLLMENT_ENABLED=true` ayarlanmışsa, uygulama kendi anahtarını doğrudan toplayıcıdan talep edebilir. Bu durumda hiçbir kimlik belgesi tutmaz ve tüm istemci tarafı yapılandırması tek bir URL'den ibaret olur:

```kotlin
val baseUrl = "https://tg.example.com"
TouchGuard.setTransport(
    HttpTelemetryTransport(
        HttpTelemetryTransport.Configuration(baseUrl = baseUrl),
        keyProvider = CachingIngestKeyProvider(this, SelfEnrollment.fetch(baseUrl)),
    ),
)
```

`SelfEnrollment`, kimlik belgesi ve gövde (body) olmadan `/v1/installations/{id}/enroll` adresine POST yapar ve bir `409` (bu kurulum zaten kaydedilmiş) veya bir `503` (dağıtımda kendi kendine kayıt kapalı) aldıktan sonra kendini kapatır — her iki cevap da değişmez ve bu kilit (latch) olmasaydı SDK, işlemin ömrü boyunca rapor aralığı başına bir istek harcardı. Bir `429` veya `5xx` ise *yeniden denenir*.

Bunu seçmeden önce [`docs/backend.md`](backend.md#self-enrollment-when-the-base-url-has-to-be-enough) içinde "Kendi kendine kayıt (Self-enrollment), taban URL yeterli olması gerektiğinde" bölümünü okuyun. Kısa versiyon: Anahtar APK'nın dışında kalır, ancak açık bir uç nokta (endpoint) uygulamanızı ona ulaşabilen herhangi bir kimseden ayırt edemez, bu nedenle bir imza artık göndericinin uygulamanın gerçek bir kopyası olduğunu kanıtlamaz. Kayıt (enrollment) kurulum başına bir kez yapılır, bu nedenle iptal edilmiş bir kurulum kendini yeniden kabul etmek yerine raporlamayı temelli durdurur.

Bir entegrasyonun uğraşmak zorunda kalmaması için modülün hallettiği şeyler:

| Endişe | Davranış |
|---|---|
| İmzalama | `HMAC-SHA256(key, "ts.nonce.sha256(body)")`, POST edilen tam baytlar üzerinden imzalanır |
| Gövde kararlılığı | anahtarlar 150 satırlık bir JSON yazıcısı (writer) tarafından sıralı düzenle yazılır, böylece imzalanan baytlar her cihazda gönderilen baytlardır |
| Kısıtlama (Throttling) | `minimumReportIntervalMillis` başına bir rapor, bir kesintinin (outage) 4 Hz'de yeniden denenememesi için *girişim (attempt)* üzerine harcanır. Giriş veya çıkış bunun dışındadır: yuvayı (slot) yine harcar ama asla düşürülmez |
| Anahtar depolama | Kendi dosyasında `EncryptedSharedPreferences`, kurulum (installation) başına — ve eğer keystore kullanılamıyorsa asla düz metin (plaintext) değil, sadece bellekte |
| Anahtar yenileme | bir `401` önbelleğe alınan anahtarı atar, yeniden getirir ve yeni bir nonce ile **bir kez** yeniden dener |
| Soğuk başlangıç yarışları | tek-uçuş (single-flight), böylece iki eşzamanlı rapor bir sağlama (provisioning) çağrısına neden olur |
| `429` | tekrar denemeden önce `Retry-After` başlığını onurlandırır |
| Düz metin HTTP | `allowsInsecureHttp = true` olmadıkça reddedilir ve asla sessizce alt sürüme geçirilmez |
| Hatalar | günlüğe (log) kaydedilir, asla fırlatılmaz (thrown), asla diske sıraya alınmaz (queued) — bayat bir karar bir sonrakinden daha az değerlidir |

Bu, `:touchguard`'ın halihazırda kullandığı `androidx.security-crypto` bağımlılığını ekler. HTTP çağrısı paketlenmiş bir istemci yerine `HttpURLConnection` ile yapılır: Zaten OkHttp'yi ayarlayan (tunes) ve sabitleyen (pins) bir uygulama bunun yerine kendi `HttpSender`'ını geçmelidir ve bunun gerektirdiği ~15 satır, o arayüzün (interface) KDoc'unda bulunmaktadır.

`:touchguard`'ın kendi içinde hala uç nokta (endpoint), kimlik belgesi ve HTTP istemcisi yoktur: `touchguard-transport`'a bağımlı olmayan bir uygulama bunların hiçbirini içermez, bir bayrak (flag) yerine ayrı bir artifact olmasının nedeni budur.

Bağlantısını kurarken yapılandırmada `debugLogging = true` olarak ayarlayın. Reddedilen bir rapor, durumu ve sunucunun mesajını günlüğe kaydeder (logs) — beş dakika ile bir öğleden sonra arasındaki farktır bu, çünkü bir alan adındaki sessiz bir `400` tam olarak "SDK çalışmıyor" gibi görünür.

## R8 / ProGuard

Eklenecek hiçbir şey yok. `consumer-rules.pro` AAR ile birlikte gelir: Genel giriş noktalarını (public entry points) tutar (böylece bir Java çağıranı veya dinamik-özellik sınırı bunların adını değiştiremez) ve aksi takdirde Tink'in `androidx.security-crypto` aracılığıyla *sizin* sürüm derlemenizde (release build) hatalara dönüştüreceği, yalnızca derleme sırasındaki notasyon (annotation) uyarılarını bastırır. SDK'nın kendisi yansıma (reflection) ve serileştirme (serialization) çerçevesi kullanmaz.

## Erişilebilirlik (Accessibility)

TalkBack, Switch Access ve jestli gezinme yardımı (gesture-navigation assistance) gerçek bir kişi adına sentetik görünümlü olaylar üretir. Bir erişilebilirlik hizmeti girişi (input) yönlendirdiğinde, TouchGuard 3 kat daha fazla jest gerektirir ve güveni (confidence) azaltır, böylece bu tür oturumlar bir suçlama yerine `UNKNOWN` olarak çözümlenir.
`TouchGuardResult.accessibilityActive` size bunun gerçekleştiğini söyler. Bu bayrağı (flag) risk olarak değerlendirmeyin.

## Beklenmeyen bir kararın hata ayıklaması (Debugging)

```kotlin
TouchGuard.initialize(this, TouchGuardConfig(debugLogging = true))
val snapshot = TouchGuard.debugSnapshot() ?: return
Log.d("TG", "score=${snapshot.rawScore} → ${snapshot.result.automationScore}")
snapshot.signals.forEach { (name, s) -> Log.d("TG", "$name = ${s.value} (${s.availability})") }
snapshot.details["timing"]?.forEach { (k, v) -> Log.d("TG", "  timing.$k = $v") }
```

`rawScore`, doğrulama (corroboration) geçidinden *önceki* birleştirilmiş puandır; `result.automationScore` ise sonrasıdır. İkisi arasındaki büyük bir boşluk, tek bir sinyalin yalnız başına tetiklendiği ve geçidin onu yükseltmeyi (escalate) doğru bir şekilde reddettiği anlamına gelir.
`debugSnapshot()`, `debugLogging` açık olmadığı sürece `null` döndürür — davranışsal detay bir geliştirme olanağıdır (development affordance), gönderilen bir uygulamada (shipped app) erişilebilir bırakılacak bir şey değildir.

Örnek uygulama (`android-sdk/sample-app`), tüm bunların canlı bir kontrol panelidir: Karar, puan, güven, her bir sinyalin kullanılabilirliği (availability) ile birlikte, ve ekrana dokundukça güncellenen jest-türü sayıları. Kendi jestlerinizin nasıl puanlandığını görmenin en hızlı yoludur.

En üstteki kart ölçüm koşumudur: bir dokunuş hedefi, bir `Reset (finger)` düğmesi ve kararın arkasındaki ham `MotionEvent` değerlerinin canlı dökümü — basma süreleri, dokunuş başına örnek sayısı, `touchMajor` ve panelin bunu gerçekten bildirdiği adım büyüklüğü. `tools/measure_android_touches.sh` aynı dokunuşları UIAutomator üzerinden (Appium'un Android sürücüsünün kullandığı mekanizma) enjekte eder ve karşılaştırma için aynı bloğu yazdırır. Bkz. [`docs/measurement-harness.tr.md`](measurement-harness.tr.md); Android bacağı henüz donanımda koşulmadı ve o koşulana kadar `areaResolved`'ın adım eşiği bir iPhone'a göre kalibre edilmiş durumda.

## Bu depoyu derleme (Building) ve test etme

Referans makinesinde bağımsız bir JDK yoktur, bu nedenle derleme Android Studio'nun birlikte gelen JetBrains Çalışma Zamanını (JetBrains Runtime) kullanır. `gradle.properties` dosyası `org.gradle.java.home`'u sabitler (pins), ancak bu yalnızca Gradle **arka plan programını (daemon)** yapılandırır — başlatıcı komut dosyasının hala `JAVA_HOME`'a ihtiyacı vardır, bu nedenle her çağırma için onu dışa aktarın (export):

```bash
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
cd android-sdk

./gradlew :touchguard-core:test :touchguard:testDebugUnitTest   # motor + parite + platform katmanı
./gradlew :touchguard-transport:testDebugUnitTest                # imzalama vektörü, anahtar yaşam döngüsü, zarf
./gradlew :sample-app:assembleDebug
./gradlew :touchguard-core:test --tests '*PerformanceTest*'      # docs/performance.md'deki bütçe
```

`:touchguard-core` saf Kotlin/JVM'dir — içinde hiçbir `android.*` ithalatı (import) yer alamaz. Bu, tüm algılama motorunun (detection engine) emülatör olmadan bir dizüstü bilgisayarda test edilebilmesini ve Swift bağlantı noktasının (port) `shared/test-vectors`'a karşı aynı sayılarda (±0.001) tutulabilmesini sağlayan şeydir. Her iki modül de `explicitApi()` ve `allWarningsAsErrors` ile derlenir.

## Sürüm Yayınlama (Releasing)

Yayınlanan üç modülün tamamı koordinatlarını ve sürümlerini kök derleme (root build) dosyasından alır, bu nedenle birbirlerine karşı uyumsuz sürümlerde yayınlanamazlar — bir motor ABI'sini paylaşırlar ve uyumsuzluk bir derleme hatasından çok çalışma zamanı hatasıdır.

```bash
# android-sdk/gradle.properties'de touchguard.version'ı artırın (bump), ardından:
./gradlew :touchguard-core:publishToMavenLocal :touchguard:publishToMavenLocal \
          :touchguard-transport:publishToMavenLocal
find ~/.m2/repository/com/touchguard -type f      # AAR/JAR + kaynaklar + POM + Gradle meta verileri
```

Gerçek bir depoda (repository) yayınlamak isteğe bağlıdır ve bekleme durumunda kimlik belgesi içermez (credential-free at rest): CI ortamında (`ORG_GRADLE_PROJECT_…`) `touchguard.publish.url`, `touchguard.publish.user` ve `touchguard.publish.password` tanımlayın ve bir `release` deposu ortaya çıkar. Bu depodaki (repository) bir dosyaya hiçbir kimlik belgesi (credential) ait değildir — gizli bilgileri SDK'nın dışında tutan kural, yayınlama işlem hattı (release pipeline) için de geçerlidir. Maven Central ayrıca GPG imzalama ve javadoc jar'ları gerektirir; anahtarın bulunduğu CI'da `signing` eklentisini ekleyin.

## Bunları yapmayın

- **Bir kullanıcıyı yalnızca `AUTOMATION` üzerinde engellemeyin.** İstemci (client), bir saldırganın kontrol ettiği ve yama yapılabilecek donanımlar üzerinde çalışır. Bunu sunucu tarafı kanıtlarla birleştirin —
  [`docs/threat-model.md`](threat-model.md), T12 ve T13'e bakın.
- **Bunu % 100 bot tespiti olarak tanımlamayın.** Değildir ve
  [`docs/threat-model.md`](threat-model.md), hangi tehditlerin dürüstçe iddia edilemeyeceğini belirtir.
- **`UNKNOWN` veya `accessibilityActive`'i risk olarak değerlendirmeyin.**
- **Sağlama anahtarını (provisioning key) APK'ya koymayın.** *Herhangi bir* kurulum (installation) kimliği için bir alım anahtarı (ingest key) basar, bu nedenle APK'daki bir anahtar tüm filonun (fleet) anahtarıdır — ve ayıklanmış (extracted) bir `classes.dex` üzerindeki `strings`, onu bulur.
  Uygulama arka ucunuzu (backend) çağırır; arka ucunuz o anahtarı tutar. `SelfEnrollment`, bir uygulamanın anahtarı olmadan anahtar almasının desteklenen yoludur: Yalnızca kendi yolundaki (path) kimlik (id) için ve sadece bir kez anahtar basan bir uç nokta (endpoint), herhangi bir kimlik için basan bir kimlik belgesinden farklı bir şeydir.
- **Paylaşılan (shared) geliştirme alım anahtarını göndermeyin.** Herhangi bir kurulumdan (installation) kabul edilir ki bu kurulum başına (per-installation) bir kimlik belgesinin tam tersidir. Arka uç, `TG_ENVIRONMENT=production` altındayken onu reddeder, ancak bir sürüm derlemesi (release build) ilk etapta bunu içermemelidir.
- **`allowsInsecureHttp = true` göndermeyin.** Düz metin telemetrisi uçuş sırasında (in flight) yeniden yazılabilir ve her `AUTOMATION`'ı `HUMAN`'a dönüştüren bir saldırgan bu özelliği tamamen alt eder. Hata ayıklama manifestosunda (ana manifestoda değil) `android:usesCleartextTraffic="true"` gerektiren bir LAN test düzeneği (rig) için mevcuttur.
- **Bir e-posta, telefon numarası veya adı `userId` olarak iletmeyin.**
- **Yeni analiz beklentisiyle `getResult()` işlevini sıkı bir döngüde (tight loop) çağırmayın.** Hesaplanan son kararı döndürür; analiz, tasarım gereği 250 ms'de bir kereye kısıtlanmıştır (throttled). Şu anda gerçekleşen dokunuş hakkında bir cevaba ihtiyacınız olduğunda `evaluateAction()` işlevini kullanın.
