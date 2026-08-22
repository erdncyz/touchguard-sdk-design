# TouchGuard Mimarisi

*[English](architecture.md)*

TouchGuard, dokunmatik etkileşimleri cihaz üzerinde `HUMAN`, `AUTOMATION` veya `UNKNOWN` olarak sınıflandırır ve bu kararı (verdict) —hiç kimsenin parmak izini çıkarmadan (fingerprinting yapmadan)— bir kullanıcıya, bir uygulama kurulumuna, bir cihaza ve bir oturuma (session) atfeder.

## Tasarım teslimatları dizini

Uygulamadan (implementation) önce istenen 22 tasarım çıktısı (artifact) ve bulundukları yerler:

| # | Teslimat | Konum |
|---|---|---|
| 1 | Genel mimari | bu belge, [Katmanlar](#katmanlar) |
| 2 | Depo (Repository) yapısı | bu belge, [Depo](#depo) |
| 3 | Android SDK API | bu belge, [Android API](#android-api) |
| 4 | iOS SDK API | bu belge, [iOS API](#ios-api) |
| 5 | Kullanıcı kimlik (identification) modeli | bu belge, [Kimlik](#kimlik) |
| 6 | Kurulum kimlik (identification) modeli | bu belge, [Kimlik](#kimlik) |
| 7 | Oturum (Session) modeli | bu belge, [Oturumlar](#oturumlar) |
| 8 | DeviceInfo modeli | `shared/schemas/result.schema.json`, `$defs/deviceInfo` |
| 9 | Device info (Cihaz bilgisi) uyumluluk matrisi | `shared/detection-spec.md` §11 |
| 10 | Touch feature (Dokunma özelliği) uyumluluk matrisi | `shared/detection-spec.md` §10 |
| 11 | Gesture (Hareket) modeli | `shared/detection-spec.md` §2.2 |
| 12 | Feature extraction (Özellik çıkarımı) modeli | `shared/detection-spec.md` §5 |
| 13 | Dahili automation score (otomasyon puanı) modeli | `shared/detection-spec.md` §6 |
| 14 | Confidence (Güven) modeli | `shared/detection-spec.md` §7 |
| 15 | Classification (Sınıflandırma) modeli | `shared/detection-spec.md` §8 |
| 16 | False-positive (Yanlış pozitif) stratejisi | `docs/detection.md`, `shared/detection-spec.md` §6.1 + App. B |
| 17 | Gizlilik (Privacy) stratejisi | `docs/privacy.md` |
| 18 | Backend veri modeli | `docs/backend.md` |
| 19 | API şeması | `shared/schemas/telemetry.schema.json`, `docs/backend.md` |
| 20 | Tehdit (Threat) modeli | `docs/threat-model.md` |
| 21 | Birim testi (Unit testing) stratejisi | bu belge, [Test etme](#test-etme) |
| 22 | V1 uygulama planı | bu belge, [Kilometre taşları](#kilometre-taşları) |

## Katmanlar

```
          ┌─────────────────────── host application ───────────────────────┐
          │  TouchGuard.initialize / setUserId / start / getClassification │
          └────────────────────────────┬───────────────────────────────────┘
                                       │  public facade (fail-safe boundary)
   ┌───────────────────────────────────┴──────────────────────────────────┐
   │ platform shell        :touchguard  /  TouchGuard                     │
   │  • touch collector      MotionEvent        UITouch                   │
   │  • installation store   EncryptedSharedPrefs  Keychain               │
   │  • session manager      lifecycle callbacks   scene notifications    │
   │  • device info          Build / WindowMetrics  UIDevice / UIScreen    │
   │  • accessibility probe  AccessibilityManager   UIAccessibility        │
   │  • analyzer             coroutine + StateFlow  actor + AsyncStream    │
   │  • transport (opt-in)   interface, no secrets, host-supplied auth     │
   └───────────────────────────────────┬──────────────────────────────────┘
                                       │  TouchSample (platform-neutral)
   ┌───────────────────────────────────┴──────────────────────────────────┐
   │ pure core   :touchguard-core  /  TouchGuardCore                      │
   │  gesture builder → feature extraction → 5 signals → fusion + gate    │
   │                  → confidence → classifier                           │
   │  no android.*, no UIKit, no I/O, no clock, no randomness             │
   └──────────────────────────────────────────────────────────────────────┘
```

### Core (Çekirdek) Neden Platformdan Bağımsız?

Core (Çekirdek), Android veya UIKit'ten hiçbir şey import etmez; saat (clock) ve rastgeleliğini (randomness) input olarak alır. Bunun önem sırasına göre üç sonucu vardır:

1. **Bir cihaz olmadan test edilebilir.** Tüm tespit (detection) motoru, geliştirici makinesinde veya CI sunucusunda `./gradlew test` ve `swift test` altında çalışır — emülatör, simülatör veya cihaz çiftliği (device farm) yoktur. Risk mantığının ~%95'i burada yaşadığından, testlerin ait olduğu yer de burasıdır.
2. **Her iki platform da aynı sayılardan sorumlu tutulabilir.** `shared/test-vectors/`, her iki port'a da aynı girdiyi sağlar ve ±0.001'e kadar uyuşmayı (agreement) zorunlu kılar.
3. **Deterministiktir.** Gerçek zamanlı saat (wall clock) yok, `Math.random()` yok, bu nedenle bugün geçen bir test vektörü bir yıl sonra da geçer.

Platform kabukları (platform shells) kasıtlı olarak ince tutulmuştur: olayları (events) dönüştürür, bir ID kalıcı hale getirir (persist), yaşam döngüsünü (lifecycle) gözlemler ve cihaz gerçeklerini raporlar. İçinde aritmetik bulunan her şey core'a aittir.

## Veri Akışı

```
MotionEvent / UITouch          UI thread: sadece yakalama (capture), aritmetik yok
        ↓  TouchSample (sınırlandırılmış ring buffer, sadece bellek)
   gesture builder             pointer-down/up bazında bölütleme, spesifikasyon §2.2'ye göre tür belirleme
        ↓  Gesture
  feature extraction           arka plan: istatistikler, benzerlik (similarity), entropi
        ↓  5 sinyal + availability (kullanılabilirlik)
   fusion + corroboration gate → automationScore
   confidence (bağımsız)       → confidence
        ↓
   classifier                  → HUMAN | AUTOMATION | UNKNOWN
        ↓
   TouchGuardResult            + userId, installationId, sessionId, deviceInfo
        ↓  (isteğe bağlı, opt-in, sadece aggregate/toplu veri)
   backend risk engine
```

Dokunma (Touch) callback'leri tek bir şey yapar: önceden ayrılmış (preallocated) bir ring buffer'a (dairesel arabellek) bir örnek (sample) eklemek. Özellik çıkarımı (Feature extraction), benzerlik (similarity) ve puanlama (scoring) UI thread dışında çalışır (`Dispatchers.Default` / Swift `actor`), çünkü 20-hareketlik bir pencerede çiftler arası (per-pair) yörünge karşılaştırması main thread için uygun bir iş değildir.

## Kimlik

Kasıtlı olarak ayrı tutulan dört farklı tanımlayıcı (identifier). Cihaz kimliği ile kurulum kimliğinin (installation identity) birbirine karıştırılması, davranışsal analitiklerin gözetime (surveillance) dönüşmesinin nedenidir.

| Kimlik | Kaynak | Ömür | Depolama |
|---|---|---|---|
| `userId` | **host uygulama sağlar** | `clearUser()` çağrılana kadar | sadece bellek — SDK bunu asla kalıcı yapmaz |
| `installationId` | SDK tarafından üretilen rastgele UUIDv4 | uygulama kaldırılana (uninstall) kadar | Android `EncryptedSharedPreferences`; iOS Keychain |
| `sessionId` | rastgele UUIDv4 | tek bir oturum | sadece bellek |
| cihaz gerçekleri (device facts) | çalışma zamanında okunur | depolanmaz | — |

### userId

Ana uygulama (host application) kullanıcılarının kim olduğunu bilir; SDK bilmez ve bunu tahmin etmeye çalışmaz.
`setUserId()`, bir e-posta, telefon numarası veya isim değil, **opak bir dahili tanımlayıcı** (opaque internal identifier) (`usr_f298ab029`) alır. SDK bunu zorlayamaz, bu yüzden entegrasyon belgelerinde ve şema yorumunda (schema comment) belirtilmiştir; SDK'nın *yapabileceği* şey asla kendi kendine bir kimlik türetmemektir.

### installationId

Tam olarak tek bir soruyu yanıtlayan rastgele bir UUIDv4: *bu aynı uygulama kurulumu mu?*

IMEI, MAC adresi, reklam kimliği (advertising id), donanım seri numarası, `Settings.Secure.ANDROID_ID` veya refleks olarak seçilen iOS `identifierForVendor`'dan **türetilmemiştir** —bunu açıkça belirtmekte fayda var—. `identifierForVendor`, yeniden yüklemelerde (reinstall) hayatta kalan *uygulamalar arası (cross-app), sağlayıcı kapsamlı (vendor-scoped) bir cihaz* tanımlayıcısıdır; bunu kullanmak SDK'yı bir cihaz-takip (device-tracking) mekanizması yapardı ve bu da gereksinimlerin kesinlikle yasakladığı bir şeydir.

iOS depolaması (storage), keychain paylaşımı ve iCloud senkronizasyonu **kapalı** olacak şekilde, `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` ayarıyla Keychain'i kullanır. Bu tercihi açıkça belirtmekte fayda vardır, çünkü iOS Keychain öğeleri normalde uygulama silindikten sonra da hayatta kalır, bu da SDK'nın uygulamayı kaldırıp/yeniden yükleme süreçlerinde bir kullanıcıyı sessizce yeniden tanımasına izin verir. Gereksinimler, yeniden yüklemeden sonra değişen bir kurulum kimliğinin kabul edilebilir ve gizlilik açısından tercih edilebilir olduğunu belirttiğinden, depolama kapsamı yeniden tanımlamanın (re-identification) varsayılan olmayacağı şekilde belirlenmiştir. (Yeniden yüklemelerde Keychain kalıcılığı işletim sistemi sürümüne bağlıdır; her iki davranışa da güvenmiyoruz ve değer "aynı kurulum" (same installation) dışında hiçbir anlam taşımaz.)

### Oturumlar

Oturum (session), kesintisiz bir etkileşim aralığıdır. Şu durumlarda yeni bir oturum başlar:

- `start()`
- uygulamanın ön plana (foreground) geçmesi
- `sessionTimeoutMinutes` (varsayılan 30) sürelik hareketsizlikten (inactivity) sonra geri dönüş
- kullanıcı değişikliği (farklı bir id ile `setUserId`, veya `clearUser`)
- açık (explicit) `resetSession()` çağrısı

```
USER
├── INSTALLATION A
│   ├── SESSION 1 → HUMAN
│   ├── SESSION 2 → HUMAN
│   └── SESSION 3 → AUTOMATION
└── INSTALLATION B
    ├── SESSION 4 → HUMAN
    └── SESSION 5 → UNKNOWN
```

`resetSession()` yeni bir `sessionId` verir, gesture geçmişini ve risk durumunu (risk state) temizler ve `installationId`'yi **tutar**.

Kullanıcı değişikliğinde, davranışsal geçmiş **taşınmaz, atılır**. A Kullanıcısı'nın gesture geçmişi, B Kullanıcısı hakkındaki bir karara (verdict) asla katkıda bulunmamalıdır — bu hem yanlış hem de adaletsiz olur.

Anonim çalışma tam olarak desteklenmektedir: `userId` sadece `null`'dur, kurulum + oturum + cihaz atfı (attribution) hala çalışır.

## Android API

```kotlin
TouchGuard.initialize(context: Context, config: TouchGuardConfig = TouchGuardConfig())
TouchGuard.setUserId(userId: String?)
TouchGuard.clearUser()
TouchGuard.start()
TouchGuard.stop()
TouchGuard.resetSession()
TouchGuard.setContext(context: TouchContext)

TouchGuard.getClassification(): TouchClassification        // HUMAN | AUTOMATION | UNKNOWN
TouchGuard.getResult(): TouchGuardResult
TouchGuard.evaluateAction(action: String): TouchGuardResult
TouchGuard.observeClassification(): Flow<TouchClassification>
TouchGuard.debugSnapshot(): DebugSnapshot?                 // release build'lerinde null
```

```kotlin
data class TouchGuardResult(
    val classification: TouchClassification,
    val userId: String?,
    val installationId: String,
    val sessionId: String,
    val deviceInfo: DeviceInfo,
    val timestamp: Long,
)

enum class TouchClassification { HUMAN, AUTOMATION, UNKNOWN }
```

İstenen tam entegrasyon sadece üç satırdır ve view-seviyesinde bir bağlantı (wiring) gerektirmez:

```kotlin
TouchGuard.initialize(applicationContext)
TouchGuard.setUserId(currentUser.id)
TouchGuard.start()
```

Koleksiyon, her Activity'nin `Window.Callback`'ini `dispatchTouchEvent`'i **gözlemlemek (observe)** için sararak (wrapping) kendini `Application.ActivityLifecycleCallbacks` üzerinden bağlar. Olaylar (Events) dokunulmadan (untouched) geçer ve asla tüketilmez (consumed) — SDK tel (wire) üzerinde bir dinleyicidir (tap), katılımcı değildir.

## iOS API

```swift
TouchGuard.shared.initialize(config: TouchGuardConfig = .init())
TouchGuard.shared.setUserId(_ userId: String?)
TouchGuard.shared.clearUser()
TouchGuard.shared.start()
TouchGuard.shared.stop()
TouchGuard.shared.resetSession()
TouchGuard.shared.setContext(_ context: TouchContext)

TouchGuard.shared.getClassification() -> TouchClassification
TouchGuard.shared.getResult() -> TouchGuardResult
TouchGuard.shared.evaluateAction(_ action: String) -> TouchGuardResult
TouchGuard.shared.classificationUpdates: AsyncStream<TouchClassification>
TouchGuard.shared.debugSnapshot() -> DebugSnapshot?
```

Saha (Field) adları, anlambilimin (semantics) eşleştiği her yerde Android modeliyle eşleşir, böylece ortak bir backend tek bir şekil (shape) görür.

Toplama (Collection), her pencereye yüklenen **pasif bir `UIGestureRecognizer`** kullanır: touch-delegate kancalarından (hooks) `true` döner, örnekleri (samples) kaydeder ve asla `.possible` durumundan ayrılmaz, bu nedenle ana uygulamanın kendi jestlerini iptal edemez, geciktiremez veya çalamaz. `UIWindow.sendEvent` swizzle **edilmez** — üçüncü taraf (third-party) bir SDK'da UIKit giriş noktasında method swizzling (metot değiştirme) yapmak, entegratörlere dayatmak istemediğimiz bir kararlılık (stability) ve diğer SDK'larla çakışma (conflict) tehlikesidir.

## Hata toleranslı davranış (Fail-safe behavior)

Her açık (public) giriş noktası (entry point), dahili bir arızanın hata fırlatmak (propagating) yerine `UNKNOWN` döndürmesi için sarılmıştır (wrapped). Davranışsal-analitik (behavioral-analytics) bir SDK asla ana uygulamanın (host app) çökme nedeni olmamalıdır; eksik bir karar (missing verdict) toparlanabilir, bir başkasının ödeme akışındaki bir çökme (crash) toparlanamaz.

Geçersiz konfigürasyon, `initialize()` adımında hata fırlatarak (throwing) değil, varsayılanlara geri dönerek ve debug (hata ayıklama) kanalı üzerinden rapor edilerek reddedilir.

## Depo

```
touchguard/
├── shared/
│   ├── detection-spec.md        normatif motor (engine) spesifikasyonu
│   ├── schemas/                 result, telemetry, test-vector JSON Şemaları
│   ├── test-vectors/            19 oluşturulmuş çapraz-platform (cross-platform) vektörü
│   └── tools/                   referans motor, oluşturucu (generator), doğrulayıcı (validator) (teslim edilmez)
├── android-sdk/
│   ├── touchguard-core/         saf Kotlin/JVM motoru + JVM testleri
│   ├── touchguard/              Android kütüphanesi
│   └── sample-app/              Compose hata ayıklama (debug) panosu
├── ios-sdk/
│   ├── Sources/TouchGuardCore/  saf Swift motoru
│   ├── Sources/TouchGuard/      UIKit toplayıcısı + facade (arayüz)
│   ├── Tests/                   swift test, parite dahil
│   └── ExampleApp/              SwiftUI örnek uygulaması
├── backend/                     FastAPI + PostgreSQL (isteğe bağlı bileşen)
├── docs/
└── docker-compose.yml  README.md  LICENSE
```

## Test etme

| Katman (Layer) | Araç (Tool) | Cihaz olmadan çalışır |
|---|---|---|
| çekirdek (core) motor | JUnit / XCTest | evet |
| çapraz-platform paritesi (parity) | her iki test paketinde ortak vektörler | evet |
| yanlış pozitif (false-positive) kapısı | 8 koruma (guard) vektörü, her iki suite + `validate.py` | evet |
| kimlik/oturum (identity/session) mantığı | JUnit (Robolectric'siz) / XCTest | evet |
| toplayıcı çevirisi (collector translation) | küçük, fixture odaklı birim testleri | evet |
| backend | pytest, SQLite + Postgres | Docker |

Kapsanan davranışsal senaryolar: insan dokunuşları ve kaydırmaları (taps and swipes), sabit aralıklı botlar (fixed-interval bots), rastgele (randomized) botlar, doğrusal kaydırmalar (linear swipes), kaydet/oynat (record/replay), aynı düğmeye art arda basma, hızlı insan kullanıcılar, metronomik insan kullanıcılar, art arda kaydırma (scrolling), basınç bilgisi yok, cihaz bilgisi yok, seyrek örnekleme (sparse sampling), iptal edilen hareketler, anonim kullanıcılar, oturum açma (login), oturum kapatma (logout), kullanıcı değişikliği, oturum sıfırlama, kurulum kalıcılığı (installation persistence).

Kimlik onaylamaları (Identity assertions): `installationId` yeniden başlatmalarda (restarts) kalıcıdır; `sessionId` sıfırlama sonrasında ve kullanıcı değişikliğinden sonra değişir; çıkış (logout) işleminden sonra `userId` `null` olurken `installationId` değişmez; anonim oturumlar çalışır; hiçbir tanımlayıcı (identifier) cihaz donanımından türetilmez.

**Yanlış pozitif (false-positive) testi bir sürüm geçididir (release gate)**: eğer bir koruma (guard) vektörü `AUTOMATION` olarak sınıflandırılırsa, değişikliğin tespiti ne kadar geliştirdiğine bakılmaksızın bu değişiklik reddedilir.

## Kilometre taşları

- **M0 — spesifikasyon (spec) ve şemalar (schemas)** *(tamamlandı)*: normatif tespit spesifikasyonu, JSON Şemaları, 19 oluşturulmuş vektör, referans oraklı (oracle), mimari/gizlilik/tehdit/tespit belgeleri.
- **M1 — Android**: `touchguard-core`, ardından Android kabuğu (shell), sonrasında örnek uygulama (sample app).
- **M2 — iOS**: Aynı vektörlere karşı doğrulanan `TouchGuardCore` portu, ardından UIKit kabuğu ve SwiftUI örneği.
- **M3 — backend**: FastAPI ingest (veri alımı) + query, SQLAlchemy modelleri, Alembic, HMAC/replay/rate limit (hız sınırı), Docker Compose, pytest.
- **M4 — sonlandırma (finishing)**: entegrasyon rehberleri, Maven/SPM yayınlama, performans ölçümü, güvenlik sıkılaştırma (hardening) geçişi.

## Açıkça hedeflenmeyenler (Explicit non-goals)

- Bir parmak izi (fingerprinting) veya kullanıcı gözetim (surveillance) sistemi değildir.
- Eksiksiz (tam) bot tespiti iddiası değildir. Değiştirilmiş bir istemci yalan söyleyebilir; gereksinimlere göre, sınıflandırma **bir backend risk kararı için yalnızca bir girdidir (input)**, asla güvenlik açısından kritik bir eylem için yegane otorite değildir.
- Her iki platformda da özel (private) API'ler yoktur.
- V1'de admin panel arayüzü yoktur (backend, ihtiyaç duyulacak salt-okunur toplu verileri sunar).
- V1'de ML modeli yoktur; puanlama istatistikseldir ve incelenebilirdir.
