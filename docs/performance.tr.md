# Performans

*[English](performance.md)*

TouchGuard, başkasının uygulamasının içinde, onların kullanıcı arayüzünü çizen iş parçacığında çalışır. Bu durum, tasarımı algılama matematiğinden daha fazla kısıtlar, bu nedenle maliyet varsayılmak yerine ölçülür: bu sayfadaki her sayı, normal test takımında çalışan bir test tarafından yazdırılır ve içinde kalması gereken bütçe aynı testte bir doğrulamadır.

| | Android | iOS |
|---|---|---|
| test | [`PerformanceTest.kt`](../android-sdk/touchguard-core/src/test/kotlin/com/touchguard/core/PerformanceTest.kt) | [`PerformanceTests.swift`](../ios-sdk/Tests/TouchGuardCoreTests/PerformanceTests.swift) |
| run | `./gradlew :touchguard-core:test --tests '*PerformanceTest*'` | `swift test --filter PerformanceTests` |

## İki maliyet aynı türden maliyet değildir

**Dokunma yolu** — Android'de `dispatchTouchEvent`, iOS'te pasif bir `UIGestureRecognizer` — ProMotion'da 120 Hz'e, bazı Android panellerinde 240 Hz'e kadar, her dokunma örneği için UI iş parçacığında çalışır. Bu, örnekler arasında 4–8 ms bırakır ve barındıran uygulamanın temelde bunun tamamına ihtiyacı vardır.
Buradaki bütçe *örnek başına mikrosaniye* ve aynı zamanda *örnek başına bayt*tır: tahsisatın yoğun olduğu bir dokunma yolu, tam da bu SDK'nın ölçmek için var olduğu hızlı kaydırma sırasında GC duraklamaları veya takılmalar olarak kendini gösterir. Kaydırmayı ölçmek, kaydırmanın takılma nedeni olmamalıdır.

Buna bağlı olarak, dokunma yolu tek bir şey yapar: platform olayını bir `TouchSample`a dönüştürmek ve açık jestin koordinat dizilerine beş double eklemek. Hiçbir özellik hesaplanmaz, hiçbir koleksiyon oluşturulmaz, hiçbir dize formatlanmaz, hiçbir şey loglanmaz.

**Analiz** UI iş parçacığı dışında çalışır — iOS'te bir `actor`, `Dispatchers.Default` üzerinde bir coroutine — en fazla `analysisMinIntervalMillis` süresinde bir kez (varsayılan olarak 250 ms), içinde ikili yol benzerliği bulunan `maxGestureHistory` (100) jestle sınırlandırılmış bir geçmiş üzerinden. Bu, geçmiş boyutuyla ikinci dereceden orantılıdır, bu yüzden geçmiş sınırlandırılmıştır. Burada milisaniyeler uygundur; onlarca milisaniye uygundur. Sadece "kısıtlamadan daha yavaş" olması bir problem olurdu.

## Ölçümler

Apple M4, macOS 26.6.2. Android rakamları JBR 21'de (JVM, `-server`, JIT-ısınmış); iOS rakamları `swift test` üzerinden her iki konfigürasyonda, çünkü aradaki fark büyük ve sadece biri yayına giriyor.

| | Android (JVM) | iOS (`-Onone`, `swift test`) | iOS (`-O`, release) | bütçe |
|---|---|---|---|---|
| dokunma yolu, örnek başına | **0.036 µs** | 0.160 µs | **0.041 µs** | < 416 ns (Android, 240 Hz aralığının %10'u) · < 830 ns (iOS, 120 Hz'in %10'u) |
| dokunma yolu, örnek başına tahsisat | **139 bayt** | 0 net canlı blok | 0 net canlı blok | < 256 bayt/örnek |
| tam analiz, 100 jest | **p50 0.50 ms · p95 0.89 ms · max 2.75 ms** | p50 4.52 ms | **p50 0.18 ms** | p95 < 50 ms |
| `evaluateAction`, senkronize | **0.35 ms** | 4.45 ms | **0.19 ms** | < 16 ms ≙ bir 60 Hz kare |
| RAM'de tutulan geçmiş, 100 jest | **104 KiB** | 104 KiB | 104 KiB | < 1 MB |

Örnek başına maliyeti, sığması gereken aralığa göre okuyun: 4.16 ms'nin 0.036 µs'si, **dokunma bütçesinin %0.00087'sidir**. Sürekli bir 240 Hz'de, bu saniyede 8.6 µs CPU demektir.

İki portun 104 KiB'de uyuşması tesadüf değildir ve tek başına her iki sayıdan da daha değerlidir: bu, her ikisinin de jest başına aynı beş paralel `Double` dizisini aynı dizi uzunluklarıyla tuttuğu, yani portların sadece vektörler üzerinde sayısal olarak eşdeğer olmakla kalmayıp yapısal olarak da eşdeğer olduğu anlamına gelir.

### Neden doğrulamalar ölçümlerden daha gevşek?

Bilinçli olarak yaklaşık 10 kat boşluk bırakılmıştır. Onu yazan makineye göre kalibre edilmiş bir performans testi, yüklü bir CI makinesinde başarısız olur ve kimsenin müdahale edemeyeceği nedenlerle başarısız olan bir test sessize alınır — bu noktada hiçbir şeyi korumaz. Bu bütçeler, gerçekten meydana gelen başarısızlık olan, büyüklük derecesi gerilemelerini yakalamak için belirlenmiştir: birisi dokunma yoluna bir `map { }` ekler veya geçmiş sınırını kaldırır ve sayı %10 yerine 10 kat değişir.

### iOS rakamları neden iki kez alıntılanmıştır?

`swift test`, `-Onone` ile derler. Optimize edici olmadan Swift, yayın derlemelerinin kaldırdığı jenerik uzmanlaşmayı, ARC trafiğini ve sınır kontrollerini korur, bu yüzden burada hata ayıklama ~4 kat daha yavaştır. Doğrulamalar bilerek *hata ayıklama* rakamlarına göre yazılmıştır: yalnızca optimize edici açıkken geçerli olan bir bütçe, geliştiricilerin gerçekten çalıştırdığı konfigürasyonda kontrol edilmeyen bir bütçedir.

## Tahsisat sayıları iki platformda farklı şeyler ifade eder

Android değişimi ölçer: `com.sun.management.ThreadMXBean.getThreadAllocatedBytes`, bu iş parçacığı tarafından tahsis edilen kümülatif baytları verir; bu kesinlikle doğru niceliktir — hemen toplanan çöpler de dahil olmak üzere oluşturulan çöpleri sayar, çünkü duraklamaya neden olan bu çöptür.

Darwin eşdeğer bir iş parçacığı başına sayaç sunmaz. Bu nedenle `PerformanceTests.swift`, işlemden önce ve sonra canlı yığın *bloklarını* (`malloc_zone_statistics`) ölçer ve canlı kümenin örnek sayısıyla birlikte büyümediğini doğrular. Saf değişimi göremez, bu yüzden iki kontrol arasında daha zayıf olanıdır ve belgelendirme yorumunda bu belirtilmiştir. Yakaladığı şey ise önemli olan gerilemedir: örnek başına bir kez tahsisat yapan herhangi bir şey, kullanımda olan blokların doğrusal olarak tırmanmasına neden olurken, amorti edilmiş dizi ikiye katlama logaritmiktir.

Android'deki örnek başına 139 bayt sıfır değildir ve sıfır olduğunu iddia etmek yalan olur. Bunlar şunlardır:

- Arkalarında amorti edilmiş ikiye katlama bulunan, büyüyebilen dizilere beş `double` ekleme, ve
- Bir `Gesture` nesnesi ile *tamamlanmış* jest başına beş `copyOf` dizi anlık görüntüsü — ki bu, kaydırma başına ~200 örnekte, 200 örneğe amorti edilir.

### Ölçüm hemen kendi masrafını çıkardı

Bu testin ilk çalıştırması **244.6 bayt/örnek** raporladı. Nedeni `GestureBuilder.OpenGesture` içindeki `ArrayList<Double>` idi: örnek başına kutulanmış beş `java.lang.Double` tahsisatı, örnek başına hemen ~80 bayt çöp, kaydırma sırasında ~80 KB/s tahsisat. Bunu ilkel bir `DoubleBuffer` ile değiştirmek rakamı 139.4 bayta ve örnek başına süreyi 0.097 µs'den 0.036 µs'ye düşürdü.

Bu hata, takımdaki diğer tüm testler için görünmezdi — sınıflandırmalar öncesinde ve sonrasında aynıydı. Bir tasarım belgesinde bir paragraf yerine, performans bütçesini çalıştırılabilir bir test olarak tutmanın argümanı budur. Swift'in `[Double]`'ı halihazırda kutudan çıkarılmıştı, bu nedenle düzeltme aynı zamanda portlar arasındaki yapısal eşitliği de sağladı.

## Ne ile sınırlandırılmıştır ve ne tarafından

| Kaynak | Sınır | Belirleyen |
|---|---|---|
| jest geçmişi | `maxGestureHistory` = 100 jest ≈ 104 KiB | `DetectionConfig` |
| açık-jest arabellekleri | bir jestin örnekleri, tamamlandığında serbest bırakılır | — |
| analiz frekansı | `analysisMinIntervalMillis` = 250 ms başına bir kez | `TouchGuardConfig` |
| kalıcı veri | bir UUID (`installationId`) | — |
| iş parçacıkları | hiçbiri sahiplenilmiş değil; bir coroutine dispatcher / bir actor | — |

Geçmiş sınırı, bellek garantisinden önce bir gizlilik garantisidir (§79): ham koordinatlar ve basınç o dairesel arabellekte yaşar ve başka hiçbir yerde bulunmaz — asla diskte değil, asla iletilmez — bu nedenle boyutu, SDK'nın herhangi bir andaki toplam ham veri maruziyetidir.

## Barındıranın kaçınamayacağı maliyet

Başlangıç: `initialize()`, bir UUID okur veya oluşturur. Android'de bu, Keystore destekli bir anahtar oluşturan ilk `EncryptedSharedPreferences` açılışıdır — soğuk başlangıçta arka planda güvenli bir yolda, kurulum başına bir kez on milisaniye civarındadır. iOS'te bir Keychain sorgusudur.

İkili dosya boyutu: Android AAR yalnızca koddur — `buildConfig`, `resValues` ve `shaders` tamamen kapalıdır, dolayısıyla ana bilgisayarın kaynak tablosuna hiçbir şey eklemez ve barındıranın kaynak adlarıyla çakışamaz. Motor modülünün Kotlin stdlib dışında hiçbir bağımlılığı yoktur; `:touchguard`, çoğu uygulamanın zaten taşıdığı `kotlinx-coroutines-android` ve `androidx.security-crypto`'yu ekler. iOS'in hiçbir üçüncü taraf bağımlılığı yoktur.

Pil: zamanlayıcı yok, yoklama yok, uyanık kalma kilidi yok, arka planda çalıştırma yok. SDK yalnızca bir parmak ekrandayken çalışır ve analiz bu sırada 4 Hz'e düşürülür. `stop()` çağrıldığında ve uygulama arka plana geçtiğinde tamamen durur.

## Yeniden ölçme

```bash
cd android-sdk && ./gradlew :touchguard-core:test --tests '*PerformanceTest*' --info | grep -E 'touch path|analysis|history'
cd ios-sdk     && swift test --filter PerformanceTests
cd ios-sdk     && swift test -c release --filter PerformanceTests   # the configuration that ships
```

Dokunma yolunda herhangi bir şeyi değiştirirseniz, öncesinde ve sonrasında tahsisat testini çalıştırın. Bu, hiçbir fonksiyonel testin hareket ettiğini asla yakalayamayacağı tek sayıdır.
