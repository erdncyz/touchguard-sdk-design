# TouchGuard Gizlilik Tasarımı

*[English](privacy.md)*

**Bu projenin amacı parmak izi almak (fingerprinting) ve kullanıcı gözetimi yapmak değildir.** Sadece tek bir
soruyu yanıtlar — *bu oturumun etkileşimi bir insan gibi mi yoksa bir otomasyon gibi mi davrandı?* — ve
telefonu tutan kişi hakkında başka hiçbir soruyu yanıtlayamayacak şekilde inşa edilmiştir.

Bu bir tasarım kısıtlamasıdır, bir politika beyanı değildir: bir insanı tanımlamak için gereken veri
asla okunmaz, bu nedenle sızdırılamaz, mahkeme kararıyla (celp) istenemez veya daha sonra başka bir amaçla kullanılamaz.

## Asla toplanmayanlar

Aşağıdakilerin hiçbiri varsayılan olarak okunmaz ve hiçbiri herhangi bir gizlilik modunda okunmaz.
Bunlardan herhangi birini açan hiçbir yapılandırma bayrağı yoktur.

| Kategori | Alanlar |
|---|---|
| Telefon | IMEI, IMSI, SIM seri numarası, telefon numarası, operatör abone kimliği |
| Ağ | MAC adresi, Wi-Fi SSID/BSSID, Bluetooth adı veya adresi, IP türevli kimlik |
| Reklamcılık | Google Reklam Kimliği (Advertising ID), IDFA, App Set ID |
| Donanım | seri numarası, `Build.getSerial()`, donanım türevli özetler (hash'ler) |
| İşletim Sistemi (OS) kimlikleri | `Settings.Secure.ANDROID_ID`, iOS `identifierForVendor` |
| Kişisel içerik | kişiler, pano (clipboard), fotoğraflar, medya, SMS, arama geçmişi, yüklü uygulama listesi, hesaplar |
| Konum | GPS koordinatları, yaklaşık konum, coğrafi kodlama (geocoding) |
| Biyometrik | parmak izi/yüz şablon verileri |

`identifierForVendor` ve `ANDROID_ID` özellikle belirtilmeyi hak ediyor çünkü bunlar
kullanışlı seçeneklerdir ve her ikisi de bir kullanıcının makul olarak bekleyebileceği bir sıfırlamadan (reset) sonra bile varlığını sürdürür. Herhangi birini
kullanmak `installationId`'yi bir cihaz kimliğine dönüştürürdü.

Bu yokluk üç farklı yerde zorunlu kılınmıştır, böylece bu dosyayı okumamış birinin gelecekteki düzenlemelerinde bile varlığını sürdürür:

1. `shared/schemas/result.schema.json` ve `telemetry.schema.json`,
   `additionalProperties: false` olarak bildirir ve yasaklanmış alanları adlandıran `$comment` blokları taşır.
2. Android modülü hiçbir ekstra izin istemez — `READ_PHONE_STATE`,
   `ACCESS_FINE_LOCATION`, `ACCESS_WIFI_STATE` manifest'te yer almaz, bu da yukarıdaki alanların çoğunu
   koddan bağımsız olarak okunamaz hale getirir.
3. Entegrasyon incelemesi: bir izin veya bir cihaz tanımlayıcısı ekleyen herhangi bir PR (çekme isteği), bunu bu tabloya
   karşı gerekçelendirmelidir.

## Toplananlar ve nedenleri

### Tanımlayıcılar

| Alan | Değer | Neden tanımlayıcı değil |
|---|---|---|
| `userId` | opak (anlaşılmaz) dize, **ana uygulama (host app) tarafından sağlanır** | SDK bunu bilmez veya türetmez; ana uygulamanın kendi sistemi dışında hiçbir anlam ifade etmez |
| `installationId` | ilk çalıştırmada oluşturulan rastgele UUIDv4 | Hiçbir cihaz bilgisi taşımaz; yeniden yüklemede değişir |
| `sessionId` | rastgele UUIDv4 | Sadece bellekte, tek bir oturum |

`userId` dahili opak bir kimlik olmalıdır (`usr_f298ab029`), bir e-posta adresi, telefon numarası veya
isim olmamalıdır. SDK bunu doğrulayamaz — bu, entegrasyon kılavuzunda ve şemada belirtilmiştir — ancak
SDK asla kendi başına bir kimlik *oluşturmaz*, bu nedenle mevcut olan tek kimlik ana uygulamanın zaten
sahip olduğu kimliktir.

### Cihaz gerçekleri

Model, üretici, OS sürümü, ekran boyutu ve yoğunluğu, ve genel emülatör/rootlu/erişilebilirlik
boolean (mantıksal) değerleri. Bunlar, kimlik belirleme (identification) yerine tespitin (detection) doğru olması için gereklidir:
"kaydırma (swipe) 0.4 ekran köşegeni uzunluğundaydı" eşiği, ekran köşegeni olmadan anlamsızdır,
ve basınç sinyalleri ancak cihazın genel olarak basıncı rapor edip etmediğine bağlı olarak yorumlanabilir.

Bu set kasıtlı olarak düşük entropilidir. "Samsung SM-G991B, Android 14, 1080×2400 @ 2.625"
on milyonlarca cihazı tanımlar. Kendi başına veya birleştirildiğinde bir kişiyi ayırmaz.

`isEmulator`, **ortam bağlamı olarak kaydedilir ve otomasyon puanına asla katkıda bulunmaz.**
Bir emülatörde çalıştırmak, bir geliştirici, bir QA mühendisi veya masaüstünde Android ürünleri kullanan
bir kişi için tamamen meşru bir durumdur.

## Ham dokunma verileri asla bellekten çıkmaz

Bu, tasarımdaki en güçlü tek garantidir.

```
UITouch / MotionEvent
   → TouchSample { t, x, y, pressure, size }     sınırlı bellek içi (in-memory) halka arabelleği (ring buffer)
   → Gesture     { duration, length, velocity stats, resampled shape }
   → 5 signals   { 0.0 – 1.0 }
   → automationScore, confidence                 ← sadece bu kısım herhangi bir sınırı geçer
```

- Ham `x`, `y`, basınç değerleri ve jest (hareket) yolları **asla diske yazılmaz** — hiçbir dosyaya,
  veritabanına, `SharedPreferences`'a, günlük (log) ifadesine veya çökme raporu (crash-report) ekine yazılmaz.
- Herhangi bir gizlilik modunda **asla bir arka uca (backend) gönderilmezler**.
- `maxGestureHistory` (varsayılan 100 jest) ile sınırlı bir halka arabelleğinde (ring buffer) yaşarlar ve
  yeni jestler geldikçe üzerine yazılırlar. Hiçbir şey birikmez.
- `stop()`, `resetSession()`, kullanıcı değişikliği ve işlem ölümü (process death) durumlarında atılırlar (discard).

Taşıma yükünü (transport payload) `"x"` için `grep` ile aradığınızda hiçbir şey dönmemesi bir testtir, bir vaat değil.

## Gizlilik modları

| Mod | İletilenler |
|---|---|
| **`STRICT`** *(varsayılan)* | `classification`, `automationScore`, `confidence`, `gestureCount`, `gestureTypes`, sinyal başına risk değerleri + uygunluk (availability), cihaz beyaz listesi, üç tanımlayıcı |
| `BALANCED` | yukarıdakiler artı tersine çevrilemeyen (non-invertible) toplu (aggregate) özellikler (örn. interval CV, path-efficiency median) |
| `OFF` | hiçbir şey; yalnızca yerel işlem |

`STRICT` üretim varsayılanıdır ve gönderilen örnek uygulamaların kullandığı şeydir. `BALANCED` yalnızca
istatistiksel özetler ekler — bir varyasyon katsayısı, bir jest yoluna dönüştürülemez (tersine çevrilemez).

`BALANCED` modunda bile, telemetri şemasının `$comment` kısmında belirtildiği gibi tasarımsal olarak tel formatında (wire format)
şunlar bulunmaz: ham veya normalize edilmiş koordinatlar, basınç örnek dizileri,
yörüngeler (trajectories) ve jest başına zaman damgaları (timestamps).

## Önce yerel (Local-first)

V1 tamamen çevrimdışı çalışır. Tespit tamamen cihaz üzerindedir; bir
sınıflandırma elde etmek için hiçbir ağ çağrısı (network call) gerekmez ve uzaktan raporlama **isteğe bağlıdır (opt-in)** (varsayılan olarak `enableRemoteReporting = false`).
Bunu hiçbir zaman etkinleştirmeyen bir entegratör, hiçbir zaman hiçbir şey iletmeyen, çalışan bir SDK'ya sahip olur.

Paketlenmiş (bundled) bir analitik uç noktası (endpoint) ve varsayılan bir ana sunucu (host) yoktur. Taşıma (transport), ana uygulamanın
kendi kimlik doğrulaması (auth) ile kendi arka ucuna karşı uyguladığı bir arayüzdür. SDK'ya hiçbir gizli anahtar (secret) gömülü değildir.

## Veri tutma (Data retention)

Cihaz üzerinde: `installationId` UUID dışında hiçbir şey kalıcı değildir. Jest geçmişi bellekle sınırlıdır
ve oturum kapsamındadır (session-scoped).

Arka uç (eğer entegratör bir tane çalıştırıyorsa): referans uygulaması (reference implementation), toplu sonuçları
yapılandırılabilir bir saklama süresi (retention window) ile depolar ve `DELETE /v1/users/{id}` işlemi kurulumlara, oturumlara
ve sonuçlara yansır (cascade) — GDPR/KVKK veri silme talepleri için bir silme ilkel işlemi (primitive). SDK yalnızca
rastgele bir UUID tuttuğundan, "verilerimi sil" talebini yerine getirmek sunucu tarafı bir işlemdir ve uygulamanın yeniden yüklenmesini gerektirir.

## Kullanıcı ne yapabilir

- **Uygulamayı yeniden yükleme** → yeni `installationId`. Önceki davranışsal geçmiş bağlantılandırılamaz (unlinkable).
- **Oturumu kapatma** → `userId` `null` olur, oturum biter, geçmiş temizlenir.
- **Hiçbir şeyi reddetmeme** → verilecek hiçbir izin yoktur, bu nedenle iptal edilecek hiçbir şey de yoktur; SDK,
  uygulamanın kendi kullanıcı arayüzü (UI) hakkında zaten görebildiği sınırlar içinde çalışır.

## Erişilebilirlik

TalkBack, Anahtar Erişimi (Switch Access), Voice Access, VoiceOver, Anahtarla Denetim (Switch Control) ve AssistiveTouch kullanıcıları,
tasarım gereği sentetik olan dokunma olayları (touch events) üretirler — yardımcı (assistive) hizmetin amacı budur.
Bunları bot olarak değerlendirmek, engelli kullanıcıları uygulamadan dışlamak anlamına gelir, ki bu da hem bir ayrımcılık
problemi hem de bir doğruluk hatasıdır.

TouchGuard, bir yardımcı hizmet aktif olduğunda sınıflandırma yapmadan önce 3 kat daha fazla jeste ihtiyaç duyar
ve `confidence`'ı (güven) 0.6 katıyla düşürür. Bu azaltma kasıtlı olarak puanın (score) üzerine değil,
*güvenin* (confidence) üzerine düşer: puanı bastırmak bu oturumları sessizce `HUMAN` olarak yeniden etiketler,
bu motorun (engine) hak etmediği bir iddiadır. Güveni düşürmek ise dürüst yanıt olan `UNKNOWN` üretir,
ve `UNKNOWN` hiçbir zaman ana uygulama tarafından bir suçluluk belirtisi olarak ele alınmamalıdır.

## Dürüst sınırlamalar

- SDK, bir entegratörün `userId` olarak bir e-posta adresi geçirmesini engelleyemez. Yalnızca
  kendisi bir tane türetmeyi reddedebilir ve bunu belgelerde belirtebilir.
- Kararlı (stable) bir kurulum başına UUID ile anahtarlanmış toplu puanlar hala *tek bir uygulama içinde bağlantılandırılabilir*.
  Bu amaçlanan işlevdir — oturumdan oturuma karşılaştırma — ve bu nedenle kimlik,
  uygulama kapsamındadır, donanım kaynaklı değildir ve yeniden yükleme ile sıfırlanır.
- Değiştirilmiş bir istemci (client) istediği her şeyi gönderebilir. Gizlilik garantileri, bir saldırganın davranışını değil,
  gönderilen SDK'nın davranışını açıklar.
