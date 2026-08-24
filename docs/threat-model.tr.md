# TouchGuard Threat Model

*[English](threat-model.md)*

Kapsam: bir mobil uygulamanın dokunmatik arayüzünü yönlendiren otomasyon. Kapsam dışı: ağ düzeyindeki botlar
hiçbir zaman kullanıcı arayüzüne dokunmayan, sunucu tarafı suistimali ve gerçek bir insan tarafından hesap ele geçirme.

Aşağıdaki her şeyi yöneten iki temel ilke vardır.

1. **İstemciye güvenilmez.** Saldırganın kontrol ettiği donanım üzerinde çalışır. SDK'nın hesapladığı herhangi bir şey
   gözlemlenebilir, değiştirilebilir veya değiştirilebilir. Bu nedenle bir sınıflandırma, *bir arka uç risk motoru için yalnızca bir sinyaldir*
   — hiçbir zaman güvenlik açısından kritik bir karar için tek otorite değildir.
2. **Yanlış pozitifler, en yüksek öncelikli hatadır.** Gerçek bir kullanıcıyı `AUTOMATION` (OTOMASYON) olarak yanlış sınıflandırmak
   bir botu kaçırmaktan daha kötüdür. İkisinin çatıştığı durumlarda, bu belge yanlış pozitifle değiş tokuş yapmak yerine 
   bir kaçırma kaydeder.

Aşağıdaki ölçülen sayılar, referans motoru aracılığıyla `shared/test-vectors/` dizininden gelmektedir
(`shared/tools/probe.py`); varsayılan eşikler `humanThreshold 0.30`,
`automationThreshold 0.75`, `minimumConfidence 0.50`'dir.

## Algılama duruşu özeti

| Tehdit | Algılanma | Birincil sinyal |
|---|---|---|
| T1 temel otomatik tıklayıcı | **güçlü** | zamanlama + koordinat + tekrarlama |
| T2 `adb shell input` | **güçlü** | zamanlama kuantizasyonu + sıfır temas alanı |
| T3 UIAutomator | **güçlü** | tam koordinat tekrarı + zamanlama |
| T4 Appium / WebDriverAgent | **güçlü** | yörünge + zamanlama |
| T5 Espresso | **güçlü** | yörünge (anlık/doğrusal) |
| T6 XCUITest | **güçlü** | yörünge + zamanlama |
| T7 erişilebilirlik-hizmeti otomasyonu | **kasıtlı olarak hayır** | — (tasarım gereği bastırıldı) |
| T8 kaydet / oynat | **orta** | tekrarlama (kesin geçersiz kılma) |
| T9 emülatör botu | emülatör olarak değil, otomasyonu olarak algılanır | ortam yalnızca bağlamdır |
| T10 betikli hareketler | **güçlü** | yol verimliliği + hız CV'si |
| T11 insana benzeyen rastgele otomasyon | **orta** | zamanlama kuantizasyonu, tekdüze basma süresi (§6.3) |
| T12 çalışma zamanı kancalama (Frida/Xposed) | **algılanmadı** | V1 için kapsam dışı |
| T13 yamalı SDK | **istemci tarafında algılanamaz** | arka uç sorumluluğu |

---

## T1 — Temel otomatik tıklayıcı (auto clicker) uygulaması

Sabit bir zamanlayıcıda sabit bir ekran konumuna dokunur.

**Algılama.** Tüm boyutlar aynı anda çöker: dokunmalar arası aralık CV ≈ 0, basma süresi CV
≈ 0, aralıklar tam olarak bir kuantizasyon ızgarasına (grid) düşer, normalize edilmiş koordinatlar 0.0005 
du içinde tekrarlanır, uzamsal entropi ≈ 0. Ölçülen: `bot-fixed-taps` → **AUTOMATION, skor 1.000, güvenilirlik
0.908**.

**Sınırlamalar.** Oturum başına dörtten az hareket tetikleyen bir otomatik tıklayıcı hiçbir zaman
sınıflandırılmaz — `UNKNOWN`. Dört, ilk davranışsal sinyalin yeterli girdiye kavuştuğu yerdir
(spesifikasyon §5); `minimumGestures` (3) bunun altındadır ve kararı geciktiren şey o değildir. Gerçek bir tıklama başına rastgelelik ekleyen bir tıklayıcı 
T1 olmaktan çıkar ve T11 olur.

## T2 — `adb shell input tap` / `input swipe`

Genellikle bir ana makine betiğinden döngü halinde kabuk enjekte edilen olaylar.

**Algılama.** Enjekte edilen olaylar hiçbir basınç veya temas alanı varyasyonu taşımaz ve kabuk döngü 
gecikmesi uyku hassasiyetine göre kuantize olur. Ortam sinyali yalnızca cihaz 
basıncı/alanı değiştirebildiğini *oturum içinde kanıtladıktan* sonra katkıda bulunur (belirtim §5.5) — bu nedenle
basınç sensörü olmayan bir cihaz suçlanmaz. `input swipe` ayrıca tam olarak doğrusal yollar üretir, 
bu da yörüngeyi yönlendirir.

**Sınırlamalar.** `adb`, USB hata ayıklaması veya ağ-adb eşleştirmesi gerektirir; bu kitlesel ölçekli 
bir saldırı vektörü değildir. Basıncın tüm dokunuşlar için OS tarafından sabit bir 1.0 olarak bildirildiği cihazlarda,
yetenek kapısı ortam sinyalini doğru bir şekilde alıkoyar ve 0.10'luk ağırlığı kaldırır — bu da 
algılamanın yalnızca zamanlama ve yörüngeden gelmesi gerektiği anlamına gelir. İki sinyalli doğrulama hala geçerlidir.

## T3 — UIAutomator / `UiDevice.click()`

Android enstrümantasyon (instrumentation) çerçevesi aracılığıyla koordinat adresli otomasyon.

**Algılama.** UIAutomator, eleman merkezlerine tıklayarak tam koordinat tekrarları ve neredeyse sıfır
uzamsal entropi ile çerçeve-tekdüze basma süreleri üretir.

**Sınırlamalar.** UIAutomator bir enstrümantasyon bağlamı gerektirir, bu nedenle standart 
bir cihazdaki bir üretim uygulamasına uygulanmaz. Davranışı olay düzeyinde T7 (erişilebilirlik 
otomasyonu) ile neredeyse aynıdır; ikisinin belirsiz olduğu yerlerde, erişilebilirlik-güvenliği kuralı kazanır 
ve sonuç `UNKNOWN` olur. Bu kasıtlı bir asimetridir: engelli 
bir kullanıcıyı yanlış değerlendirmenin maliyeti, enstrümante edilmiş bir test donanımını kaçırmanın maliyetini aşar.

## T4 — Appium / WebDriverAgent

Çapraz platform otomasyonu, her iki platformu da `TouchAction` / W3C eylemleri aracılığıyla yönlendirir.

**Algılama.** Sentezlenen kaydırmalar geometrik olarak idealdir — yol verimliliği, insan kaydırmalarının
altında kaldığı 0.97–1.00 risk rampasını doyurur — ve hız, yavaş başlama/yavaş bitme (ease-in/ease-out) yerine sabittir.
Sürücünün protokol gidiş-dönüşlerinden kaynaklanan ızgara-kuantize eylemler arası gecikmelerle birleştirilir.

**Sınırlamalar.** Appium, kaydedilmiş bir insan yolunu nokta nokta interpole edebilir, bu noktada
T8 olur. Nokta başına duraklamalı `pointerMove` dizileri de, eğer betik yazarı bu işi yaparsa,
insan için akla yatkın hız profilleri üretebilir; algılama bu durumda hareketler arasındaki tekrarlamaya dayanır.

## T5 — Espresso

İşlem içi Android kullanıcı arayüzü (UI) testleri.

**Algılama.** `ViewActions.click()`, MOVE örnekleri olmayan ve sabit 
bir süreye sahip bir aşağı/yukarı (down/up) çifti üretir; `swipeLeft()` sabit hızda düz bir çizgi üretir. Hem yörünge hem de zamanlama 
doyuma ulaşır.

**Sınırlamalar.** Espresso, bir enstrümantasyon çalıştırıcısı (instrumentation runner) ile bir test APK'sında çalışır. Bu bir 
üretim saldırısı değil, bir geliştirme aşaması endişesidir. Listelenmesinin nedeni, bir dolandırıcılık test uzmanının ilk olarak 
buna başvuracak olması ve SDK'nın bunu sessizce geçmesine izin vermemesi gerektiğidir.

## T6 — XCUITest

Apple'ın UI test çerçevesi.

**Algılama.** `XCUIElement.tap()`, eleman merkezlerinde sabit süreli dokunuşlar verir;
`press(forDuration:thenDragTo:)` doğrusal interpolasyon verir. T5 ile aynı imza.

**Sınırlamalar.** XCUITest, geliştiricinin imza kimliği olmadan jailbreak yapılmamış bir cihazdaki bir App Store 
derlemesine bağlanamaz, bu nedenle gerçek dünyadaki erişimi geliştiricinin kendi 
derlemeleriyle sınırlıdır.

## T7 — Erişilebilirlik-hizmeti otomasyonu

TalkBack, Switch Access, Voice Access, VoiceOver, Switch Control, AssistiveTouch — ve, Android'de,
erişilebilirlik API'sini kullanan üçüncü taraf otomasyon uygulamaları.

**Algılama: kasıtlı olarak bastırıldı.** Bir yardımcı hizmet aktif olduğunda, TouchGuard 
`effectiveMinimumGestures` değerini 3 kat artırır ve güvenilirliği 0.5 ile çarpar. Ölçülen:
`fp-accessibility-user` → **UNKNOWN, skor 0.305, güvenilirlik 0.376** —
`minimumConfidence`'ın altında olduğu için sınıflandırıcı karar vermeyi reddeder. Çarpan bilinçli
olarak `minimumConfidence` değerine eşit ya da onun altında tutulur; böylece girdi ne kadar temiz
görünürse görünsün sönümlenmiş güven tabanı geçemez.

Bastırma (suppression) yalnızca güvenilirlikten ibaret değildir. §6.3 sabit-basma geçersiz kılması,
bir yardımcı teknoloji servisi etkinken açıkça devre dışı bırakılır; çünkü o kuralın dayanağı —
hiçbir *elin* bir dokunuşu bu kadar tekdüze tutmadığı — burada ölçülebilir biçimde yanlıştır:
`fp-accessibility-user` `durationCv = 0.0000` okur, kuralın karşılaştığı en zor tek girdi.
Yalnızca güveni sönümlemek, bir VoiceOver kullanıcısı için ana uygulamaya hâlâ 0.90'lık bir
`automationScore` verirdi ve ana uygulamalar bu sayıyı doğrudan okur. Bu yüzden koruma artık üç
katmanlıdır: yükseltilmiş hareket tabanı, yarıya indirilmiş güvenilirlik ve hiç tetiklenmeyen bir
geçersiz kılma.

**Sınırlamalar, açıkça ifade edildiğinde.** Bu gerçek ve bilerek kabul edilen bir boşluktur. `AccessibilityService` 
üzerine inşa edilmiş bir Android otomasyon 
uygulaması, olay düzeyinde, Switch Access kullanıcısının ürettiği olaylarla aynı olayları üretir — çünkü 
aynı OS mekanizmasını kullanırlar. Bunları birbirinden ayıran 
hiçbir davranışsal özellik yoktur ve bir tane icat etmek, engelli 
kullanıcıların aleyhine karar vermek anlamına gelir. Erişilebilirlik kullanıcılarına asla bot muamelesi yapılmaması şartı tartışılamaz, bu nedenle
boşluk kalır. Buna göre hareket etmesi gereken ana makineler (host), dokunma davranışından değil, sunucu tarafı sinyallerden 
(iş eylemlerinin hızı, hesap yaşı, cihaz onayı (attestation)) bunu yapmalıdır.

## T8 — Kaydet ve oynat (Record and replay)

Gerçekten insana ait bir hareketi bir kez kaydedin, isteğe bağlı olarak küçük titreşimlerle (jitter) defalarca oynatın.

**Algılama.** Bu ilginç bir durumdur, çünkü zamanlama ve yörünge *dürüstçe insan* olarak okunur —
yol gerçekten bir insan tarafından üretilmiştir. `bot-record-replay` için ölçülen: zamanlama 0.297,
yörünge 0.128, tekrarlama 1.000. Bunlar üzerindeki ağırlıklı ortalama 0.470'tir, yani `UNKNOWN`: ağırlıklı
ortalama yapısı "bir boyut kesindir" ifadesini ifade edemez.

Düzeltme, dar bir şekilde korunan kesin kanıt geçersiz kılmadır (belirtim §6.2): tekrarlama ≥ 0.95 **ve**
hareketlerin ≥ %60'ının neredeyse kopya bir ortağı (partner) olduğunda **ve** ≥ 12 karşılaştırılabilir çift ve ≥ 8
hareket olduğunda, skor tabanı 0.90'da kalır. Ölçülen sonuç: **AUTOMATION, skor 0.900, güvenilirlik 0.811**.

Kopya (duplicate) durumu, yalnızca dört bağımsız boyutun (şekil 
0.40, konum 0.25, süre 0.20, hız 0.15) hepsinin kabul etmesi gereken *yol* hareketleri için talep edilir. İki kabul eden boyut — bir 
dokunma çiftinin sunabileceği tüm şey — bir kanıt değil, tesadüftür; bir insanı aynı düğmeye 
32 kez basmaktan alıkoyan da budur.

**Sınırlamalar.**
- 100 hareket penceresi içinde hiçbir hareketin tekrarlanmadığı kadar büyük bir oynatma kitaplığı bunu yener.
  Kabaca, bir pencere içinde yeniden kullanım olmayan ≥ 100 farklı kayıt.
- Eşik, en zor meşru benzerlik durumuna karşı kalibre edilir: bir insanın bir akışı (feed) tekrar tekrar
  kaydırması. Ölçülen `fp-repeated-scrolling` kopya hareket oranı, oynatmanın (replay) 1.00'ına karşı
  0.10'dur — 0.60 eşiğinin altında ~6 katlık bir marj. Bu marj, güvenlik bütçesidir ve 
  eşiğin daha düşük olmamasının nedeni budur.
- *Yalnızca dokunma* (tap-only) akışlarının oynatılması, yapı gereği geçersiz kılma (override) tarafından yakalanmaz.

## T9 — Emülatör tabanlı bot çiftliği

Emüle edilmiş cihazlarda geniş ölçekte botlar.

**Algılama.** `isEmulator`, ortam bağlamı olarak kaydedilir ve **otomasyon skoruna
sıfır ağırlık katar.** Tek başına emülatör kullanımı otomasyon değildir: geliştiriciler, QA mühendisleri ve
masaüstünde Android ürünlerinin kullanıcıları tamamen meşrudur. Algılanan şey, botun *dokunma 
davranışıdır*, bu normalde T1/T10'dur ve buna göre skorlanır.

**Sınırlamalar.** Emülatör algılama kendi başına güvenilmezdir ve bir silahlanma yarışıdır; SDK en iyi 
çabayı gösteren bir kontrol gerçekleştirir (`Build.FINGERPRINT`, `Build.HARDWARE` kalıpları; iOS `TARGET_OS_SIMULATOR`) ve
bunu bir risk olarak değil, arka uç için bir gerçek olarak raporlar. İyi yapılandırılmış bir emülatör, gerçek 
bir cihaz gibi okunacaktır. Bir emülatörü manuel olarak yönlendiren bir insan, doğru bir şekilde `HUMAN` olarak okunacaktır.

## T10 — Betikli (scripted) hareketler

Programatik kaydırmalar ve sürüklemeler: düz çizgiler, sabit süreler, sabit hız.

**Algılama.** Yol verimliliği `straightDistance / pathLength` ≥ 0.97 ve neredeyse sıfır hız CV'si;
kirişten ortalama dikey sapma, kirişin %2.5'inin altındadır. Ölçülen:
`bot-linear-swipes` → **AUTOMATION, skor 0.956, güvenilirlik 0.865**.

Sapma özelliği (deviation feature), örnekleme hızından bağımsız (invariant) olması için özellikle 32 noktalı bir yay-uzunluğu 
yeniden örneklemesi (resampling) üzerinden hesaplanır — daha önceki bir bölüm-başına kavisli (curvature) formülasyon, 
sinyal-tersine çeviren yönde örnekleme hızına bağlıydı ve seyrek örneklenmiş bir insan kaydırmasını betikli olarak okuyordu.
`fp-sparse-sampling` (her biri 3 örnek olarak iletilen insan kaydırmaları) bunun için bir regresyon korumasıdır.

**Sınırlamalar.** Bazı gerçek insan hareketleri doğası gereği etkilidir — hızlı bir oyun kaydırması,
neredeyse sabit hızda düz bir çizgiye yakındır. `fp-game-player` bir koruma vektörüdür; gerçek bir hızlı 
kaydırma (flick) hala insan zamanlama varyansı taşıdığından, hızlı kaydırma ağırlıklı bir insanı eşiğin altında tutan şey 
doğrulama kapısıdır (≥ 2 bağımsız sinyal ≥ 0.70).

## T11 — İnsana benzeyen rastgele otomasyon

En güçlü gerçekçi rakip: özellikle davranış analizini yenmek için koordinatları titreten (jitter),
uykuları titreten ve hareket sırasını değiştiren bir betik.

**Algılama.** Kısmi. İnsan değişkenliği ağır kuyruklu (heavy-tailed) ve otokorelasyonlu (autocorrelated) iken rastgeleleştirme
genellikle *tekdüzedir*; ve uykular genellikle kaba bir ızgaradan
(`sleep(random.choice([0.1, 0.2, 0.3]))`) çekilir, ki bunu kuantizasyon testi yakalar. Basma süresi 
sıklıkla sabit bırakılır çünkü bu, betik yazarının asla üzerinde düşünmediği bir 
uygulama detayıdır — bu nedenle `durationCv`, en büyük zamanlama alt ağırlığını (0.35) taşır.

**Ölçülen: `bot-jittered-taps` → AUTOMATION, skor 0.900, güvenilirlik 0.829; §6.3 geçersiz
kılması (override) üzerinden.** *Kademeli* (graded) skoru 0.730'dur — `automationThreshold`
değerinin 0.020 altında — ve V1'in ömrünün büyük kısmında bu, belgelenmiş bir kaçırmaydı.

Asla ortadan kaldırılarak (tuned away) çözülmedi, bugün de öyle. Eşiği 0.72'ye düşürmek bunu
yakalardı, ancak aynı zamanda `fp-metronomic-human` (0.207) ve `fp-fast-human-tapper` (0.189)'ı
sınıra doğru iter ve gerçek kullanıcıları güvende tutan marjı aşındırırdı. Yanlış pozitiflerin
birincil başarısızlık modu olduğu göz önüne alındığında, bu değiş tokuş reddedildi. Aradaki
boşluğu kapatan şey daha gevşek bir sınır değil, yeni bir kanıt oldu: algılama şartnamesi §6.3,
≥ 8 dokunuş üzerinde `durationCv ≤ 0.02` olan bir basma süresini kendi başına belirleyici sayar.
Kalibrasyon tablosundaki her yanlış-pozitif koruma skoru öncesi ve sonrasında bit-bit aynıdır.

Aynı geçersiz kılma, hiçbir şeyi titretmeyen (jitter) çerçeve-güdümlü otomasyonu da yakalar —
gerçek bir uygulamayı süren Appium, XCUITest, UIAutomator. Bu durum titreşimli bir bottan *daha
zordur*, daha kolay değil: dokunuşlar farklı kontrollere indiği için `repetition` yapısal olarak
0.0'a sabitlenir, aralıklar gerçek WebDriver gidiş-dönüş gecikmesidir, yol (path) olmadığı için
`trajectory` UNKNOWN'dır ve kuvvet okuması olmayan iki-örnekli bir dokunuş `environment`'a yalnızca
`areaCv`'yi bırakır — tek başına kaldığında 0.600'e sınırlandırılmış hâlde (§5.5), yani hiçbir
güçlü-sinyal oyu kullanmaz. Kademeli skoru 0.258'tir — HUMAN — ve koşu uzadıkça saldırgan için
*iyileşir*.
`bot-appium-taps` bunu `strongSignalCount == 0` ile 0.900'e sabitler; bu da yakalayanın ağırlıklı
ortalama değil, geçersiz kılma olduğunun kanıtıdır.

Mimari azaltma altta hâlâ geçerlidir: arka uç **sadece etiketi değil, skoru alır**; böylece bir
risk motoru, SDK'nın tek başına doğru bir şekilde suçlamayı reddettiği eşik-altı 0.73'ü hesap
yaşı, IP itibarı ve eylem hızıyla birleştirerek değerlendirebilir.

**Sınırlamalar.** §6.3'ün saldırgana maliyeti tam olarak tek satırdır: basma süresini ±4 ms
titretmek `durationCv`'yi 0.024'e çıkarır ve skoru ≈0.205'e geri döndürür. Bu gizlenmiş değil,
kayda geçirilmiştir — kalan (residual) T11 riski budur ve §6.3'ün otomasyonu bitirmek yerine
maliyetini yükseltmesinin nedenidir. Daha genel olarak, eylemler arası gecikmeleri log-normal
dağılımdan (log-normal distribution) örnekleyen, basma süresini değiştiren ve kaydedilmiş yolları
interpole eden bir saldırgan, V1'in dokunma özellikleriyle yakalanmayacaktır. Bu,
cihaz üzerinde davranış analizinin kabul edilen tavanıdır. Aday V2 sinyalleri (dokunma ile ivmeölçer/
jiroskop korelasyonu — gerçek bir parmak cihazı hareket ettirir, enjekte edilen bir olay hareket ettirmez) 
algılama spesifikasyonu, §11'de V1 kapsamı dışında olarak belgelenmiştir.

## T12 — Çalışma zamanı kancalama (Runtime hooking) (Frida, Xposed, LSPosed)

`HUMAN` kararı vermesi için işlem içinde SDK'yı kancalamak (hooking) veya ona sentetik örnekler beslemek.

**Algılama: V1'de yok.** Root/jailbreak göstergeleri, 
sıfır skor ağırlığıyla yalnızca ortam bağlamı olarak rapor edilir. Kanca (hook) algılama, bir kütüphanenin işlem-içinde (in-process) kaybettiği bir silahlanma yarışıdır: 
SDK'nın gerçekleştirdiği herhangi bir kontrol, algılamaya çalıştığı aynı mekanizma tarafından kancalanabilir ve agresif 
kontroller yasal olarak root'lanmış geliştirici cihazlarında yanlış pozitifler üretir.

**Azaltma (Mitigation).** SDK'nın işi değil. Platform onayı (attestation) — Play Integrity API, Apple App Attest /
DeviceCheck — doğru kontroldür, sunucu tarafından doğrulanır ve ana uygulamanın kullanımına sunulur.
Bu garantiye ihtiyaç duyan entegratörler, TouchGuard'ın davranışsal skorunu sunucu tarafındaki bir 
onay (attestation) kararıyla birleştirmelidir. SDK bunu bilinçli olarak kötü bir şekilde tekrarlamaz.

## T13 — Yamalı (Patched) SDK

Saldırgan, her zaman `HUMAN` raporlaması için SDK ikili dosyasını değiştirir veya değiştirir, veya telemetriyi 
doğrudan veri alma (ingest) uç noktasına (endpoint) taklit eder.

**Algılama: İstemci tarafında imkansızdır, tanım gereği.** Saldırganın cihazında çalışan kod
kendi bütünlüğüne kefil olamaz. Üzerinde oynanmakta olan artefaktın içindeki kurcalama önleme (anti-tamper) kontrolleri 
gösterişten ibarettir.

**Gerçek kontrol olan arka uç (backend) azaltmaları:**
- Her sonuç bir HMAC imzası, `timestamp` ve `nonce` taşır; sunucu bir tekrar (replay) 
  penceresi uygular ve yeniden kullanılan nonce'leri reddeder.
- Kurulum (installation) başına hız sınırlaması (rate limiting).
- Sıkı şema doğrulaması (schema validation) — sahte bir yük, kendisini kısıtlayan iyi biçimlendirilmiş (well-formed) bir yük olmalıdır.
- **Yokluk şüphelidir.** Geçmişte raporlayan ve sonra duran bir kurulum veya inandırıcı olmayan 
  bir şekilde tekdüze güvenilirlikle yalnızca `HUMAN` raporlayan bir kurulumun kendisi bir sinyaldir. Sunucu dağılımı 
  görür; istemci zaman içinde akla yatkın bir tane taklit edemez.
- SDK'ya hiçbir sır (secret) gömülmez. İstemci sırlarının çıkarılabilir olduğu varsayılır, bu nedenle imzalama anahtarı (signing key),
  artefakta gönderilmek yerine ana uygulamanın kendi doğrulanmış arka uç oturumu tarafından sağlanır.
- Bunun yerine bir uygulamanın kendi kendini kaydetmesine (`TG_SELF_ENROLLMENT_ENABLED`) izin veren bir dağıtım, anahtarı 
  artefaktın dışında tutar ancak istemcinin kimliğini doğrulamaktan (authenticating) vazgeçer: bir sahtekar uydurulmuş kurulum 
  id'lerini kaydedebilir, hız sınırlandırılır, ve hala işe yarayan azaltmalar yukarıdaki dört artı kurulum başına 
  iptaldir (revocation). Sadece bir kuruluma kefil olacak bir arka uç olmadığında bunu seçin — bu değiş tokuş 
  [`backend.md`](backend.md#self-enrollment-when-the-base-url-has-to-be-enough) dosyasında açıklanmıştır.

---

## Toplu dürüstlük beyanı

TouchGuard tam bot algılaması **iddia etmez** ve hiçbir yapılandırması 
son kullanıcılara veya denetçilere bu şekilde açıklanmamalıdır. Yukarıdaki 13 tehditten: 6'sı güçlü bir şekilde, 2'si 
kısmen algılanır, 1'i bilinçli politika ile bastırılır ve 3'ü işlem içi herhangi bir istemci (client) 
kütüphanesinin dürüstçe iddia edebileceği sınırların dışındadır. Sunulan değer, 0.30'luk bir `humanThreshold` 
değerine karşı 0.207'lik en kötü insan skoruna (worst human score) sahip koruma (guard) paketi genelinde ölçülen
sıfır yanlış-pozitif (false-positive) oranına sahip kalibre edilmiş davranışsal bir skordur, bu 
bir risk kararı için yararlı bir girdidir ve bundan başka bir şey değildir.
