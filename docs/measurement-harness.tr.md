# Gerçek bir cihazda enjekte dokunuşları ölçmek

Bu SDK hakkındaki iki soru bir dizüstü bilgisayarda cevaplanamaz ve ikisi de algılama şartnamesindeki
sayıları belirler:

1. **Enjekte girdi gerçek donanımda bir dokunuşu gerçekten tekdüze mi tutuyor?** Şartname §6.3, ≥ 8
   dokunuş üzerinde `durationCv ≤ 0.02` olmasını kendi başına belirleyici sayar. Bu eşik yalnızca
   ölçülmüş bir marja karşı savunulabilir — cihazın kendi zaman damgası çözünürlüğü basma süresini
   bulanıklaştırıyor olsaydı kural ölü kod olurdu.
2. **Bir parmağın temas alanı, enjekte bir olayın alanının değişmediği yerde değişiyor mu?**
   `majorRadius`, bir `areaCv` alt-özniteliği için adaydı. Şartname §5.5 bir sezgiye dayanarak
   sinyal eklemeyi yasaklar, çünkü yanlış bir tahmin gerçek bir kullanıcıyı suçlar.

Bu koşum (harness) enjekte yarısını cevaplar. Parmak yarısı senin elini gerektirir; son bölüm bunu
aynı uygulamada nasıl yapacağını, yani ikisinin doğrudan karşılaştırılabilir olmasını anlatır. İkisi
de artık koşuldu; [parmak yarısı](#parmak-yarısı) neyin geri döndüğünü ve şartnamede neyi
değiştirdiğini kaydeder — ortaya çıkardığı bir yanlış pozitif dahil; `environment`'ın 1.3.0 model
sürümünde `areaResolved` kapısını ve `areaCv` sınırını kazanmasının nedeni odur.

## Neden Appium değil de XCUITest

Appium'un iOS sürücüsü *zaten* XCUITest'tir. WebDriverAgent bir XCUITest paketidir ve
`driver.find_element(...).click` çağrısı `XCUIElement.tap()`'e iner. Yani bu testlerin enjekte ettiği
olaylar, bir Ruby Appium takımının olaylarıyla aynı yoldan uygulamaya ulaşır — eksik olan tek şey bir
WebDriver gidiş-dönüşüdür. Temas şekli ve uygulamanın gördüğü zaman damgaları birebir aynıdır; yalnızca
*aralıklar* farklıdır. Aşağıdaki üç desenden biri, tam olarak o gecikmenin yerini tutmak için düzensiz
beklemeler ekler.

Appium'un kurulu olmasına gerek kalmaması yan faydadır; asıl nokta ölçümün sadık olmasıdır.

## Çalıştırmak

```bash
tools/measure_ios_touches.sh
```

Hepsi bu. Bağlı (*connected*) ilk iPhone veya iPad'i bulur (`available (paired)` ve `unavailable`
olanlar bu Mac'in tanıdığı ama ulaşamadığı cihazlardır), örnek uygulamayı ve `MeasureUITests` paketini
derler, üç deseni de cihazda koşar ve yalnızca raporları yazdırır.

```bash
tools/measure_ios_touches.sh 5708EFDE-C5CD-5A1A-A0BB-EEB073652DF0   # belirli bir cihaz
PATTERN=press tools/measure_ios_touches.sh                          # yalnızca tek desen
DEVELOPMENT_TEAM=ABCDE12345 tools/measure_ios_touches.sh            # kendi imzalama ekibin
```

`PATTERN` şunlardan biridir: `taps`, `press`, `scripted`, `all` (varsayılan). Cihaz kimlikleri
`xcrun devicectl list devices` çıktısından gelir. Cihazın kilidi açık olmalı ve bu Mac'e güvenmelidir.

Xcode'u kendin sürmeyi tercih edersen elle karşılığı şudur — projenin kayıtlı ayarları CI için kod
imzalamayı kapatır, bu yüzden imzalamanın komut satırında geri açılması gerekir:

```bash
xcodebuild test \
  -project ios-sdk/ExampleApp/ExampleApp.xcodeproj \
  -scheme ExampleApp \
  -destination 'id=<cihaz-kimliği>' \
  -allowProvisioningUpdates \
  CODE_SIGNING_ALLOWED=YES CODE_SIGNING_REQUIRED=YES \
  CODE_SIGN_STYLE=Automatic DEVELOPMENT_TEAM=<ekibin>
```

## Üç desen

| `PATTERN` | Test | Neyi modeller |
|---|---|---|
| `taps` | `testTwelveDefaultTaps` | Appium'da `element.click`: `XCUIElement.tap()`, aynı nokta, açık süre yok |
| `press` | `testTwelvePressesWithAFixedDuration` | açık süreli bir dokunuş / `mobile: touchAndHold` |
| `scripted` | `testTwelveTapsAtDistinctCoordinatesWithIrregularSleeps` | **saha vakası**: farklı kontroller, düzensiz WebDriver-gecikmesi beklemeleri |

Önemli olan üçüncüsü. İlk ikisi `repetition` ve `coordinate`'i de doygunluğa ulaştırır, yani kademeli
(graded) yol onları zaten yakalar; yalnızca üçüncüsü §6.3'ü yalıtır.

## Raporu okumak

Bir iPhone 15 Pro Max (`iPhone16,2`) üzerinde, model sürümü 1.2.0 ile ölçüldü:

```
===== distinct coordinates + irregular sleeps x12 =====
contacts         12  (taps 12)
hold durationCv  0.0000   (spec 6.3 fires at <= 0.02)
holds            0.058333 0.058333 0.058333 ...          on ikisi de aynı
smallest hold Δ  0  (every hold identical to the microsecond)
samples per tap  2 2 2 2 2 2 2 2 2 2 2 2
taps with a MOVE 0 of 12
major samples    12 reported of 24 (0 = 'unknown', excluded)
majorRadius      min 25.164  max 25.164  mean 25.164  cv 0.0000
radii per tap    1 1 1 1 1 1 1 1 1 1 1 1   (spec 5.5 areaFlat needs >= 3)
maxPossibleForce 0.000  (0 = no force sensor, pressure is NaN)
verdict          AUTOMATION score=0.900 raw=0.259
fixedHold        true   strong=0
  timing 0.628  repetition 0.000  trajectory unknown
  coordinate 0.000  environment unavailable
```

Satır satır, her biri neyi kesinleştiriyor:

- **`hold durationCv 0.0000`** ve `smallest hold Δ 0`. `tap()` her seferinde tam olarak `0.058333 s`
  (7/120 s) üretir. Açık süreli bir `press(forDuration: 0.1)` bu kadar kusursuz değildir —
  `durationCv` ~0.002 civarına, sd ise ~0.27 ms'ye oturur — ama bu bile 0.02 eşiğinin bir büyüklük
  mertebesi içindedir. Rapordaki milisaniye-altı farklar ayrıca zaman damgalarının 120 Hz ekrana
  nicelenmiş **olmadığını** kanıtlar; makul olan endişe tam olarak buydu.
- **`raw 0.259`, `strong=0` ile birlikte.** Kademeli skor *insan* okur ve hiçbir sinyal güçlü bile
  değildir, yani §6.1'in doğrulama kapısı yükseltmeyi (escalation) reddederdi. Karar 0.900 ise
  yalnızca `fixedHold` tetiklendiği içindir. Bu, geçersiz kılmanın (override) yazıldığı vakanın
  donanımda yeniden üretilmiş hâlidir.
- **`repetition 0.000`.** Bu bir kalibrasyon kaçırması değil, yapısaldır: dokunuş çiftleri yalnızca
  konum ve süre üzerinden karşılaştırılır, yani aritmetik tavan `0.20/0.45 ≈ 0.444`'tür ve 0.55
  ofsetinin altındadır. Farklı kontrollere atılan dokunuşlar burada asla sıfırın üstüne çıkamaz.
- **`samples per tap 2`, `taps with a MOVE 0 of 12`.** Enjekte bir dokunuş bir DOWN, bir UP ve arada
  hiçbir şeydir.
- **`radii per tap 1`.** `majorRadius` DOWN'da bildirilir (25.164) ve UP'ta 0 döner; 0 ise bir ölçüm
  değil UIKit'in "bilinmiyor"udur — SDK'nın onu NaN'a çevirmesinin nedeni de tam budur. Hareket başına
  bir kullanılabilir alan örneği kalır, `areaFlat` ise üç ister. **`environment`'ın 1.2.0'da
  UNAVAILABLE okumasının nedeni budur** ve bu bir eşik değil, bir kapıdır. 1.3.0 altında aynı oturum
  tek bir terim kazanır: jestler arası on iki yarıçap üzerinden `areaCv` — hepsi 25.164, yani
  `cv = 0` ve alt öznitelik doygunluğa ulaşır. Tek başına kaldığında 0.60'a sınırlandırılır (§5.5),
  bu da `environment = 0.600` yapar ve yukarıdaki blok üzerinden aritmetikle
  `raw = (0.28 × 0.628 + 0.10 × 0.600) / 0.78 = 0.302` verir. Hâlâ güçlü sinyal yok, yakalayan hâlâ
  §6.3.
- **`maxPossibleForce 0.000`.** Bu cihazda Force Touch donanımı yoktur, yani `touch.force` sabit 0'dır
  ve SDK basıncı parmak için de bot için de NaN olarak bildirir. Modern iPhone'larda basınç zayıf bir
  sinyal değildir; hiç olmayan bir sinyaldir.

## Parmak yarısı

Enjekte sayılar ancak aynı ekrandan ve aynı cihazdan alınmış bir insan referansının yanında anlam
taşır. Koşum uygulamayı cihazda kurulu bırakır, yani:

1. Cihazda **ExampleApp**'i aç. **Measurement** bölümü en üsttedir.
2. **Reset (finger)**'a bas — bu izi temizler ve TouchGuard oturumunu döndürür, böylece aşağıdaki
   karar yalnızca senin dokunuşlarınla ilgili olur.
3. **TAP TARGET**'a elinle bir düzine kez, normal hızda ve farklı yerlerine dokun.
4. Aynı bloğu oku. Metin seçilebilir durumdadır.

Bundan sonra ne olacağını üç sayı belirledi. Üçü de artık ölçüldü — aynı iPhone 15 Pro Max'te, aynı
ekranda, aynı derlemede, elle atılmış on bir dokunuş:

```
contacts         11  (taps 11)
hold durationCv  0.2861
samples per tap  2 2 2 2 2 2 2 2 2 2 2
taps with a MOVE 0 of 11
majorRadius      min 12.104  max 24.208  cv 0.3535
radii per tap    1 1 1 1 1 1 1 1 1 1 1
radiusTolerance  6.052
maxPossibleForce 0.000
verdict          HUMAN score=0.161
```

| Sayı | Parmak | Enjekte | Neyi kesinleştirdi |
|---|---|---|---|
| `hold durationCv` | 0.2861 | 0.0000 | §6.3'ün eşiği bol marjla güvenli: 0.02'nin 14.3× üstünde ve sentetik koruma takımının insan tabanı olarak koyduğu 0.112'den 2.5× daha gevşek. Eşik olduğu gibi kalıyor. |
| `taps with a MOVE` | 11'de 0 | 12'de 0 | Ayırt edici olarak ölü. Bir parmak dokunuşu da bir DOWN, bir UP ve arada hiçbir şeydir; fikir hiç yazılmadı. |
| `radii per tap` | 1 | 1 | `areaFlat`'ın jest-içi gevşetilmesi de ölü — bir parmak dokunuş başına üç değil bir yarıçap bildiriyor. **Ama jestler arası `majorRadius` onları gerçekten ayırıyor**: el için 0.3535, XCUITest için tam olarak 0.0000. `areaCv` (§5.5) 0.20 ağırlığıyla bundan doğdu. |

**Ölçüm ayrıca bir yanlış pozitif de yakaladı ve asıl önemli sonuç budur.** Bu cihazda kuvvet
sensörü olmadığı için `areaFlat`, `environment`'ın tek terimiydi ve yukarıdaki rapor neden yanlış
tetiklendiğini gösteriyor: `majorRadius` ≈ 12.1 pt'nin katlarına nicelenmiştir (`radiusTolerance
6.052` ve oturumun tamamı yalnızca iki değer üretti: 12.104 ve 24.208). Tek bir jest dolayısıyla tek
bir adımda oturur ve `sd == 0` *tam olarak* okur; yani "temas alanı hiç değişmedi" bir el için de
doğruydu. El dokunmaya devam ettikçe `environment` 0.500'e, ardından 1.000'e tırmandı — canlı bir
insan, donanımın aslında çözemediği bir alan sinyaliyle suçlamaya doğru sürüklendi.

Düzeltme §5.5'teki `areaResolved` kapısıdır: düzlük ancak pencere en az beş çözünebilir adım
kapsadığında kanıt sayılır. Değişikliğin iki yarısı da bu cihazın sayılarından üretilen vektörlerle
sabitlenmiştir — `fp-quantized-area-device` (korumasız 0.45 → 0.000) ve
`fp-single-area-bucket-device` (sınırsız 0.950 → 0.600). `areaCv` sınırı ise aynı problemin diğer
yüzünü cevaplar: gerçekten kaba donanım ile enjekte bir oturum, ikisi de her dokunuş için tek bir
alan kovası raporlar ve tek bir oturum bunları ayırt edemez; bu yüzden `areaCv` tek başına kaldığında
`environment` — yapı gereği güçlü-sinyal eşiğinin altında olan — 0.60'ta tutulur.

## Aynı ölçüm, Android'de

Yukarıdaki her şey bir iPhone sayısıdır ve ürettiği şartname sabiti de bir iPhone sabitidir:
`AREA_RESOLVED_STEPS = 4`, ~12.1 pt'lik bir `UITouch.majorRadius` ızgarasına karşı kalibre edildi.
Android temas boyutunu `MotionEvent.getTouchMajor()` üzerinden piksel olarak, panelin sürücüsünün
açtığı ızgarada bildirir — neredeyse kesinlikle daha ince bir ızgarada. Daha inceyse kapı Android'de
açık kalır ve `areaFlat` orada canlı kalır; yani iki port kodda anlaşır, gerçek donanımın hangi dala
girdiğinde anlaşmaz. Bu meşru bir sonuçtur ama **varsayılmak** değil ölçülmek zorundadır; ölçülene
kadar `areaResolved` tek bacaklı bir eşiktir.

```bash
tools/measure_android_touches.sh                 # bağlı ilk cihaz, dört desenin hepsi
tools/measure_android_touches.sh <seri-no>       # belirli bir cihaz (adb devices)
PATTERN=press tools/measure_android_touches.sh   # taps | press | scripted | raw
```

Sürücü örnek uygulamayı ve enstrümantasyonunu derleyip kurar, ekranı uyandırıp kilidi açar, her
deseni kendi enstrümantasyon çağrısında koşar ve her birinin `TGMEASURE` etiketiyle logcat'e yazdığı
raporu basar.

| `PATTERN` | Test | Neyi modeller |
|---|---|---|
| `taps` | `twelveDefaultTaps` | Appium'da `element.click`: `UiDevice.click`, aynı nokta |
| `press` | `twelvePressesWithAFixedDuration` | sabit süreli basma / `mobile: longClickGesture` |
| `scripted` | `twelveTapsAtDistinctCoordinatesWithIrregularSleeps` | **saha vakası**: farklı noktalar, düzensiz sürücü-gecikmesi beklemeleri |
| `raw` | `twelveHandBuiltTapsLikeAdbInput` | `adb shell input tap`: aynı olay zamanıyla elle kurulmuş bir DOWN ve UP |

iOS koşumundan iki şey farklıdır ve ikisi de Android'in lehinedir:

- **UIAutomator, Appium'un kullandığı enjeksiyon yolunun aynısıdır** — iOS'ta XCUITest'in olduğu
  gerekçenin aynısıyla: Appium'un Android sürücüsü *zaten* UiAutomator2'dir ve `element.click`
  `UiAutomation.injectInputEvent`'e iner; `adb shell input tap` de aynı çağrıyı yapar. Dördüncü desen
  şu yüzden var: `input tap`, `uptimeMillis()`'i bir kez okuyup iki olayı da onunla damgalar, yani
  basma süresi tekdüze olmakla kalmaz, sıfır olur. Bu §6.3'ün yozlaşmış (degenerate) ucudur ve ayrıca
  görülmeye değer.
- **Test, uygulamanın kendi süreci içinde koşar.** Bir enstrümantasyon testi, XCUITest'in olduğu gibi
  süreç-dışı değildir; bu yüzden rapor doğrudan `TouchTrace`'ten, karar da doğrudan
  `TouchGuard.debugSnapshot()`'tan gelir — ekrandan etiket kazımak yok. Ayrıca her desen başlamadan
  önce izi süreç içinde sıfırlayıp oturumu döndürebilir.

Android raporu, iOS'un üretemediği üç satır taşır ve yukarıdaki soruyu belirleyen satırlar onlardır:

```
distinct majors  <oturumun ürettiği farklı touchMajor değeri sayısı>
major quantum    <aralarındaki en küçük sıfırdan farklı adım>  → span <n> steps  (5.5 needs >= 4)
inputDevice      <panel adı>
  touchMajor ax  min … max … fuzz … resolution …
```

`fuzz`, Android'in `majorRadiusTolerance` karşılığıdır; `resolution` ise beyan edilmiş bir kuantuma en
yakın şeydir — ikisi de doğrudan `InputDevice`'tan okunur. Ölçülen adım ile beyan edilen adım
arasında, `areaResolved`'ın dört adım şartı bu donanımda ya marja sahiptir ya da değildir.

**Henüz koşulmadı.** Koşum yazıldığından beri hiçbir Android cihaz bağlanmadı, dolayısıyla yukarıdaki
tablolarda iPhone kolonunun karşılığı bir Android kolonu yok. Parmak yarısı iOS'takiyle aynı
prosedürdür — **Measurement** kartı örnek uygulamanın en üstündedir, aynı `Reset (finger)` düğmesi ve
aynı canlı raporla.

## Koşum neyden oluşuyor

| Dosya | Görevi |
|---|---|
| `tools/measure_ios_touches.sh` | tek komutluk sürücü: cihaz keşfi, imzalama geçersiz kılmaları, rapor ayıklama |
| `ios-sdk/ExampleApp/MeasureUITests/MeasureUITests.swift` | üç enjeksiyon deseni; ölçer ve yazdırır, doğrulama (assert) yapmaz |
| `ios-sdk/ExampleApp/MeasureUITests/ExternalAppMeasureUITests.swift` | aynı desenler, paket kimliğiyle *kurulu bir host uygulamaya* yöneltilmiş hâli; gerçek bir entegrasyonu ölçmek için |
| `ios-sdk/ExampleApp/ExampleApp/TouchTrace.swift` | ham örnek kaydedici ve rapor |
| `ios-sdk/ExampleApp/ExampleApp/Dashboard.swift` | **Measurement** bölümü: dokunuş hedefi, sıfırlama düğmeleri, canlı rapor |
| `tools/measure_android_touches.sh` | Android sürücüsü: cihaz keşfi, kurulum, desen başına koşum, logcat'ten ayıklama |
| `android-sdk/sample-app/src/androidTest/.../MeasureTouchesTest.kt` | dört enjeksiyon deseni; ölçer ve yazdırır, doğrulama yapmaz |
| `android-sdk/sample-app/.../TouchTrace.kt` | ham örnek kaydedici ve rapor, Kotlin tarafı |
| `android-sdk/sample-app/.../MainActivity.kt` | **Measurement** kartı: dokunuş hedefi, sıfırlama düğmeleri, canlı rapor |

`TouchTrace` bilinçli olarak SDK'da değil örnek uygulamada yaşar. `Log.swift`, hiçbir log satırının
koordinat, kuvvet değeri veya hareket yolu içermemesi değişmezini (invariant) taşır — birleşik log,
cihazı bağlayan herkes tarafından okunabilir — ve ham bir örnek dökümü bunu bozardı. Bu yüzden
kaydedici, SDK'nın kullandığı aynı genel (public) mekanizmayla uygulamanın içinde ayrı bir pasif
`UIGestureRecognizer`'dır: kendi `state`'ini asla atamaz, dolayısıyla asla tanımaz (recognize), asla
bir dokunuşu tüketmez ve altındaki uygulamanın gördüğü şeyi değiştiremez. Kaydettiği hiçbir şey
iletilmez veya diske yazılmaz.

Kotlin `TouchTrace` aynı kararın aynı gerekçeyle verilmiş hâlidir: `Log.kt` koordinatları logcat'in
dışında tutar, bu yüzden kaydedici örnek uygulamada bir `Window.Callback` sarmalayıcısıdır — SDK'nın
kendi toplayıcısının kullandığı mekanizmanın aynısı; olayı okur ve her zaman delegenin cevabını döner,
dolayısıyla ne bir dokunuşu tüketebilir ne de dağıtımı (dispatch) değiştirebilir. Ayrıca Android'in
her `ACTION_MOVE`'a paketlediği tarihsel (historical) örnekleri de okur, çünkü `MotionEventReader`
okuyor; onları düşüren bir iz, SDK'nın hiç görmediği bir örnekleme hızını bildirirdi.
