# Algılama Nasıl Çalışır

*[English](detection.md)*

Motorun okunabilir bir turu. **`shared/detection-spec.md` kural koyucudur (normative)** — her formül, eşik değeri (threshold) ve tolerans orada bulunur ve bu belge ile şartname (spec) çeliştiğinde, şartname geçerlidir. Önce bunu okuyun, kesin aritmetiğe ihtiyaç duyduğunuzda ise şartnameye başvurun.

## Problemin şekli

İnsanlar belirli şekillerde gürültülüdür (tutarsızdır). Tam olarak 100 ms aralıklarla dokunmayız, her seferinde tam olarak 50 ms boyunca basılı tutmayız, kaydırmalarımız dümdüz gitmek yerine kavis çizer, parmaklarımız hızlanır ve yavaşlar, hedefi aşar ve düzeltiriz, parmak basıncımız ve temas alanımız değişkenlik gösterir. Otomasyon ise belirli şekillerde düzenlidir — genellikle kimse onu düzensiz yapacak kodu yazmadığı için.

Bu nedenle algılama "bu dokunuş bir bot mu?" sorusundan ibaret değildir — tek bir dokunuş neredeyse hiçbir bilgi taşımaz. Algılama şudur: *bir hareketler (gestures) penceresi boyunca, değişkenlik yapısı bir insanla tutarlı mı?*

Bunu izleyen iki kural vardır ve bunlar iyi niyetlere bırakılmak yerine yapısal olarak uygulanır:

- **Asla tek bir dokunuş üzerinden karar vermeyin.** `minimumGestures` (varsayılan 3) değerinin altında yanıt `UNKNOWN` (BİLİNMİYOR) olur — ve pratikte 4. hareketten önce hiçbir şey sınıflandırılmaz, çünkü herhangi bir davranışsal sinyalin güven tabanını aşmaya yetecek girdiye kavuştuğu ilk sayı odur.
- **Asla tek bir sinyal üzerinden karar vermeyin.** `AUTOMATION` (OTOMASYON) kararına varılabilmesi için en az iki bağımsız sinyalin birbirinden bağımsız olarak 0.70'i aşması gerekir.

## Koordinat uzayı: köşegen birimleri

Tüm uzamsal (spatial) matematik, ekran köşegeninin 1.0'a eşit olduğu ve her iki eksenin aynı köşegen uzunluğuna bölündüğü **u-uzayında (u-space)** gerçekleşir. Bu, onu izotropik (eşyönsüz) yapar — 45°'lik bir kaydırma hangi yöne işaret ederse etsin aynı uzunluktadır — ve cihazdan bağımsız hale getirir, böylece "0.0005 du tolerans", 5 inçlik bir telefonda ve 13 inçlik bir tablette aynı fiziksel anlama gelir. Bir cihazda kalibre edilen eşik değerleri bir diğerine aktarılabilir.

Ekran boyutu mevcut değilse, ham piksellere (raw pixels) dönmek yerine her uzamsal sinyal `UNAVAILABLE` (MEVCUT DEĞİL) olur, çünkü cihazlar arasında piksel eşik değerinin hiçbir anlamı yoktur.

## Hareketler

Örnekler, pointer-down/pointer-up (işaretçi-aşağı/işaretçi-yukarı) durumlarına göre hareketlere (gestures) bölünür ve `TAP`, `LONG_PRESS`, `SWIPE`, `SCROLL`, `MULTI_TOUCH` veya `UNKNOWN` olarak tiplendirilir (şartname §2.2). İptal edilen hareketler her şeyden hariç tutulur — bunlar bir kanıt değildir ve bunları dahil etmek öfkeyle çıkış yapmayı (rage-quit) bir bot gibi gösterebilir.

## Beş sinyal

Her biri `[0, 1]` aralığında bir risk değeri ve üç durumlu (tri-state) bir kullanılabilirlik üretir. **Eksik bir sinyal asla riski artırmaz** — ağırlığı kaldırılır ve geri kalanlar yeniden normalize edilir. "Bunu ölçemedik" ve "bu bir bot gibi görünüyor" durumları asla aynı sayıyla ifade edilmemelidir.

| Sinyal | Ağırlık | Sorular |
|---|---|---|
| `timing` | 0.28 | Ritim çok mu düzenli veya bir ızgaraya mı (grid) kuantize edilmiş? |
| `repetition` | 0.28 | Hareketler birbirinin neredeyse kopyası mı? |
| `trajectory` | 0.22 | Yollar çok mu düz, çok mu pürüzsüz, çok mu sabit hızlı? |
| `coordinate` | 0.12 | Dokunuşlar, çok az yerde ve tekrarlanan noktalara mı iniyor? |
| `environment` | 0.10 | Basınç ve temas alanı mantıksız derecede değişmez mi? |

### timing (0.28)

Dört alt özellik, *her birinin taklit edilmesinin ne kadar zor olduğuna* göre ağırlıklandırılmıştır:

- `durationCv` **0.35** — basılı tutma süresinin değişkenliği. En yüksek ağırlığa sahiptir, çünkü basılı tutma süresi komut dosyası (script) yazarlarının unuttuğu şeydir: titretilmiş (jittered) bir tıklayıcı bile neredeyse her zaman dokunuşu sabit 50 ms boyunca basılı tutar.
- `intervalQuantization` **0.30** — dokunuşlar arası zaman aralıklarının `{5, 10, 16, 20, 25, 32, 50, 100}` ms'lik bir ızgarada (grid) kümelenip kümelenmediğini test eder. Hem `sleep(0.1)` hem de `sleep(random.choice([0.1, 0.2]))` komutlarını yakalar, çünkü her ikisi de 100 ms ızgarasına düşer.
- `intervalCv` **0.20** — zaman aralıklarının kendi değişkenliği. Bir saldırganın alt etmesi ucuzdur (kolaydır), bu nedenle üç deterministik özelliğin en düşük ağırlığına sahiptir.
- `intervalEntropy` **0.15** — zaman aralığı dağılımının Shannon entropisi, `log2(min(n, B))` ile normalize edilmiştir.

### repetition (0.28)

Penceredeki her bir hareket çiftini dört boyutta karşılaştırır: yeniden örneklenmiş şekil (0.40), başlangıç konumu (0.25), süre (0.20) ve hız profili (0.15). Şekil karşılaştırması, her yolu eşit yay uzunluğuna sahip 32 noktaya yeniden örnekler ve merkez (centroid) ile RMS yayılımı (extent) ile normalize eder, böylece hareketin nerede ve ne kadar büyük olduğundan bağımsız olarak *formu* eşleştirir.

Bir çift, benzerlik ≥ 0.90 olduğunda **kopya (duplicate)** sayılır **ve yalnızca her ikisi de yol (path) hareketi olduğunda.** Bu kısıtlama yük taşıyıcıdır (kritiktir): bir dokunma (tap) çifti yalnızca iki karşılaştırılabilir boyut (konum, süre) sunar ve bir insanın bir düğmeye 32 kez basarak ürettiği ~500 çift boyunca tesadüfi çifte eşleşmeler kaçınılmazdır. Uyuşan dört boyut kanıttır; iki boyut ise şanstır.

Raporlanan miktar `dupGestureFraction`'dır (kopya hareket oranı) — en az bir kopya eşi (partner) olan *hareketlerin* oranıdır — *çiftlerin* oranı değildir. Yeniden oynatma kütüphanesi büyüdükçe çift oranı seyreltilir (5 kayıt × 4 yeniden oynatma, 190'dan yalnızca 30 kopya çift verir), bu da bir saldırganın sadece daha fazla kayıt yaparak tespitten kaçmasına olanak tanır. Hareket oranı, kütüphane boyutuna göre değişmez (invariant).

### trajectory (0.22)

- `pathEfficiency` 0.30 — `straightLineDistance / pathLength`. İnsanların kaydırmaları kavis çizer; komut dosyasıyla yapılan sürüklemeler (drags) çizmez.
- `velocityCv` 0.30 — insanlar hareketlere yavaş başlar ve yavaş bitirir (ease in and out); interpolasyon sabit hızlıdır.
- `pathDeviation` 0.20 — 32 noktalı yeniden örnekleme üzerinden ilk→son kirişe (chord) olan ortalama dik mesafe. Özellikle örnekleme hızından bağımsız (invariant) olduğu için seçilmiştir; daha önceki segment başına eğrilik formülasyonu örnekleme daha ince hale geldikçe küçüldü, bu da seyrek örneklenmiş (sparsely-sampled) bir insan kaydırmasının *daha* robotik okunmasına neden oldu. `fp-sparse-sampling` bu gerilemeye (regression) karşı koruma sağlar.
- `microCorrection` 0.10 — hedefi aşıp geri dönme düzeltmeleri (reversals), ≥ 12 örnek gerektirir.
- `jerk` 0.10 — ≥ 8 örnek gerektirir.

Sinyal, hareketler arasındaki ortalama (mean) değil **medyan**dır, böylece olağandışı tek bir kaydırma kararı belirleyemez. Medyan örnek sayısı 6'nın altındaysa, tüm sinyal `UNAVAILABLE` (MEVCUT DEĞİL) olur.

### coordinate (0.12)

- `exactRepeat` 0.55 — başka bir dokunuşun 0.0005 du (1080p bir telefonda ≈ 1.7 px) yakınına inen dokunuşların oranı. Enjekte edilen koordinat adresli otomasyon tam olarak tekrarlar; parmaklar tekrarlamaz.
- `spatialEntropy` 0.45 — 16×32 ızgara (grid) üzerinden normalize edilmiş Shannon entropisi.

Bilerek düşük ağırlıklandırılmıştır: meşru (legitimate) kullanıcı arayüzleri dokunuşları yoğunlaştırır (bir klavye, bir "ileri" düğmesi), bu nedenle uzamsal yoğunlaşma zayıf bir kanıttır.

### environment (0.10)

Sabit basınç (flat pressure) ve sıfır temas alanı enjekte edilmiş olayları gösterir — *ancak yalnızca cihaz aksini rapor edebiliyorsa.* Sinyal **kabiliyet-geçitlidir (capability-gated)**: yalnızca cihaz oturum içinde (in-session) basınç veya temas alanı değerlerinin gerçekten değiştiğini gösterdikten sonra katkıda bulunur. Basınç sensörü olmayan bir cihaz asla risk vermez, `UNAVAILABLE` (MEVCUT DEĞİL) verir. Bu, "sensör yok" ile "sentetik olay" arasındaki farktır ve bunları birbirine karıştırmak tüm cihaz ailelerini cezalandırmak olur.

Temas alanı iki ek korumaya sahiptir ve ikisi de gerçek bir cihaz hakkında akıl yürütmenin değil onu ölçmenin sonucudur ([measurement-harness.tr.md](measurement-harness.tr.md)):

- **`areaFlat` çözünebilir adımlar ister.** Ölçülen iPhone'da bir parmak için `majorRadius` ≈ 12.1 pt'nin katlarına nicelenmiştir — oturumun tamamı yalnızca 12.104 ve 24.208 üretti. Gerçek bir kaydırma dolayısıyla tek bir adımda oturur ve `sd == 0` *tam olarak* okur; yani "temas alanı hiç değişmedi" ifadesi yalnızca bir bot için değil bir el için de doğruydu: korumasızken `environment`'ı gerçek bir kullanıcının aleyhine 0.45'e sürdü. Terim artık düzlüğün kanıt sayılabilmesi için pencerenin en az beş çözünebilir adım kapsamasını ister.
- **`areaCv` tek başına kaldığında 0.60'a sınırlandırılır.** Jestler arası sabit alan enjekte girdiyi gerçekten ayırır — parmak için 0.354'e karşı XCUITest dokunuşları için tam 0.000 — ama her dokunuş için tek bir alan kovası raporlayan donanım birebir aynı görünür ve tek bir oturum ikisini ayırt edemez. 0.60, yapı gereği 0.70'lik güçlü-sinyal eşiğinin altındadır; terim kademeli skoru yükseltebilir ve doğrulayıcı olabilir, ama suçlamak için gereken iki oydan birini asla kullanamaz.

`isEmulator` bağlam (context) olarak kaydedilir ve **sıfır** katkıda bulunur.

## Birleştirme

```
rawScore = Σ(wᵢ · rᵢ) / Σ(wᵢ)     over AVAILABLE signals only
```

### Doğrulama kapısı

```
strongCount = |{ i : AVAILABLE and rᵢ ≥ 0.70 }|
automationScore = strongCount ≥ 2 ? rawScore : min(rawScore, automationThreshold − 0.001)
```

Bu, yanlış pozitiflere (false positives) karşı birincil yapısal savunmadır. Sabit bir tempodaki bir insan kendi başına `timing`'i (zamanlamayı) doyurabilir (saturate) — `fp-metronomic-human` bu sinyalde ~0.58'e ulaşır — ve kapı (gate), tek bir doymuş boyutun (dimension), ağırlıklardan veya gelecekteki yeniden ayarlamalardan (retuning) bağımsız olarak matematiksel olarak `AUTOMATION` (OTOMASYON) üretememesini sağlar.

### Kesin kanıt geçersiz kılması

Ağırlıklı bir ortalama *"bir boyut kesin sonuç verir (conclusive)"* durumunu ifade edemez. Kayıt/yeniden oynatma (Record/replay) tam olarak bu durumdur: yeniden oynatılan yollar gerçekten insandı, bu nedenle zamanlama (0.297) ve yörünge (0.128) dürüstçe masum (innocent) olarak okunur ve kesin tekrarlama bulgusunun (1.000) ortalamasını 0.470'e düşürür — `UNKNOWN`.

Bu nedenle iki dar geçersiz kılma (override) mevcuttur. İlkinde (şartname §6.2) dört eşzamanlı koruma (guard) vardır:

```
repetition AVAILABLE and repetition ≥ 0.95 and dupGestureFraction ≥ 0.60
  and pairCount ≥ 12 and gestureCount ≥ 8
    → automationScore = max(automationScore, 0.90)
```

0.60 kopya hareket (duplicate-gesture) eşiği, en zorlu meşru benzerine (legitimate lookalike) göre kalibre edilmiştir: bir akışı (feed) tekrar tekrar kaydıran (scrolling) bir insan; bu 0.10 olarak ölçülür. ~6 katlık bir marj (margin) güvenlik bütçesidir.

### İkinci geçersiz kılma: makine-tutarlı dokunuş basma süresi

Yalnızca-dokunuştan oluşan enjekte girdi — gerçek bir uygulamada dolaşan bir Appium veya XCUITest takımı — kademeli (graded) sinyallerin hepsini aynı anda yener ve her biri *dürüstçe* yanılır:

- `repetition` 0.0 okur ve **başka bir şey okuyamaz**. Farklı hedeflere atılan dokunuşlar yalnızca konum ve süre üzerinden karşılaştırılır, yani aritmetik tavan `0.20/0.45 ≈ 0.444`'tür ve bu 0.55 ofsetinin altındadır. 0.28'lik ağırlığı, cevaplayamadığı bir soruda "insan" oyu verir.
- `trajectory` UNKNOWN'dır — yol (path) yoktur.
- `environment` neredeyse dilsizdir — kuvvet sensörü yoktur ve iki-örnekli bir dokunuş `areaFlat`'ın üç-örnek tabanını asla karşılamaz. Yalnızca `areaCv` ayakta kalır, 0.60'a sınırlandırılmış hâlde, ve hiçbir güçlü-sinyal oyu kullanmaz.
- Aralık (interval) öznitelikleri masum okur, çünkü WebDriver gidiş-dönüş gecikmesi gerçekten düzensizdir. Betik bunu bedavaya alır.

Geriye kalan tek şey, mikrosaniyesine kadar aynı olan basma süresidir. Ama doygunluğa ulaşmış bir `durationCv` skorun yalnızca `0.28 × 0.35 / 0.78 = 0.126`'sı kadar değerlidir; bu yüzden `bot-appium-taps` üzerindeki kademeli karar 0.258'dir — HUMAN — ve koşu uzadıkça saldırgan için *iyileşir*.

```
timing AVAILABLE ve durationCv ≤ 0.02 ve durationCount ≥ 8
  ve accessibilityActive DEĞİL
    → automationScore = max(automationScore, 0.90)
```

0.02'yi üç ölçülmüş marj destekler ve en sıkısı en önemlisidir: olay zaman damgaları 60 Hz yenileme sınırına nicelenmiş 599 sentetik insan dokunuş oturumunda — gerçek bir elin neredeyse birebir aynı süreler üretebilmesinin tek makul yolu — gözlenen en düşük CV 0.086'dır, hâlâ 4.3× uzakta. `durationCount ≥ 8` ise diğer yarısıdır: insan tabanı örnek sayısıyla tırmanır (4 dokunuşta 0.035, 8'de 0.112) ve sekiz, 0.02'yi ~6× marjla aştığı yerdir.

**Taşıyıcı (load-bearing) kısım erişilebilirlik istisnasıdır.** Bir yardımcı teknoloji servisi de her dokunuşu birebir aynı tutar — `fp-accessibility-user` `durationCv = 0.0000` ölçer, bu kuralın sahip olduğu tek en zor düşman. Güven sönümlemesi *sınıflandırmayı* zaten engeller, ama skor hâlâ 0.90 okurdu ve `automationScore`'u doğrudan okuyan bir ana uygulama buna göre hareket ederdi. Bu yüzden yardımcı teknoloji servisi etkinken geçersiz kılma hiç tetiklenmez.

Bunu yenmenin saldırgana maliyeti ±4 ms'lik basma titreşimidir (jitter); üstü örtülmek yerine dürüstçe belgelenmiştir — `docs/threat-model.md` T11'e bakın.

Yukarıdaki her sayı donanımda yeniden üretilebilir: `tools/measure_ios_touches.sh`, bağlı bir iPhone'u enjekte dokunuşlarla sürer ve basma sürelerini, temas yarıçaplarını ve motorun kendi kararını yazdırır; `tools/measure_android_touches.sh` de aynısını bağlı bir Android cihazda UIAutomator üzerinden yapar. Android bacağı henüz koşulmadı ve bu tek bir sabit için önemli: `areaResolved`'ın dört adım şartı iPhone'un yarıçap ızgarasına göre kalibre edildi, Android'inki ise büyük olasılıkla daha ince. Bkz. [`docs/measurement-harness.tr.md`](measurement-harness.tr.md).

## Güven

Güven (Confidence), **skordan bağımsız** olarak hesaplanır — "ne kadar suçlu (guilty)?" sorusuna değil, "ne kadar biliyoruz?" sorusuna cevap verir. Aşağıdakilerin ağırlıklı geometrik ortalamasıdır:

- `sampleSufficiency` 0.40 — `gestureCount / 8`
- `signalCoverage` 0.25 — toplam ağırlık üzerinden mevcut ağırlık
- `signalAgreement` 0.20 — `1 − 0.5·clamp01(sd / 0.50)`, `[0.5, 1.0]` ile sınırlandırılmış
- `gestureDiversity` 0.15

`signalAgreement` üzerindeki sınır (bound) önemlidir: sınırlandırılmamış (unbounded) bir terim, sinyaller her uyuşmadığında (disagreed) geometrik ortalamayı çökertirdi, bu da doğrulama (corroboration) gereksinimini kapının zaten yapısal olarak uyguladığı durumu iki kez sayardı (double-counted) ve meşru algılamaları `LOW_CONFIDENCE` (DÜŞÜK GÜVEN) arkasında engellerdi.

Düşük güvene (confidence) sahip yüksek bir skor `UNKNOWN` (BİLİNMİYOR) verir. `automationScore = 0.91, confidence = 0.20` bir suçlama değildir; bu bir yetersiz bilgi (ignorance) durumudur.

## Erişilebilirlik sönümlemesi

Aktif bir yardımcı servis (assistive service) ile: `effectiveMinimumGestures` × 3, `confidence` × 0.5.

Sönümleme (damping) skora **değil**, güvene (confidence) yansır. Skoru bastırmak, bu oturumları `HUMAN` (İNSAN) olarak yeniden etiketlerdi — yardımcı etkinlikler gerçekten sentetik olduğundan motorun henüz kazanmadığı bir iddia. Güveni (confidence) düşürmek, dürüst bir cevap olan `UNKNOWN` (BİLİNMİYOR) üretir.

## Sınıflandırma

```
gestureCount < effectiveMinimumGestures  → UNKNOWN (INSUFFICIENT_DATA)
confidence   < minimumConfidence         → UNKNOWN (LOW_CONFIDENCE)
automationScore ≥ automationThreshold    → AUTOMATION
automationScore ≤ humanThreshold         → HUMAN
otherwise                                → UNKNOWN (INCONCLUSIVE)
```

Hiçbir eşik değeri koda gömülü (hardcoded) değildir; hepsi `TouchGuardConfig`'den gelir. `UNKNOWN` (BİLİNMİYOR) birinci sınıf bir yanıttır, bir hata (error) değildir ve bir ana uygulama (host app) bunu asla suçluluk (guilt) olarak ele almamalıdır.

## Kalibrasyon taban çizgisi

Varsayılan eşik değerlerinde `shared/tools/probe.py` tarafından ölçülmüştür. `python3 shared/tools/probe.py` ile yeniden üretilebilir (reproduce).

| senaryo | sınıf | skor | güven |
|---|---|---|---|
| human-mixed | HUMAN | 0.019 | 0.995 |
| fp-quantized-area | HUMAN | 0.037 | 0.992 |
| fp-single-area-bucket | HUMAN | 0.119 | 0.944 |
| fp-same-button-32x | HUMAN | 0.137 | 0.909 |
| fp-repeated-scrolling | HUMAN | 0.177 | 0.877 |
| fp-fast-human-tapper | HUMAN | 0.189 | 0.904 |
| fp-metronomic-human | HUMAN | 0.207 | 0.791 |
| fp-accessibility-user | UNKNOWN | 0.305 | 0.376 |
| bot-appium-taps | AUTOMATION (§6.3) | 0.900 | 0.784 |
| bot-jittered-taps | AUTOMATION (§6.3) | 0.900 | 0.829 |
| bot-record-replay | AUTOMATION (§6.2) | 0.900 | 0.811 |
| bot-linear-swipes | AUTOMATION | 0.956 | 0.865 |
| bot-fixed-taps | AUTOMATION | 1.000 | 0.908 |
| boundary-3-taps | UNKNOWN (LOW_CONFIDENCE) | 0.003 | 0.298 |
| boundary-4-taps | HUMAN | 0.168 | 0.585 |

En kötü insan skoru, 0.30'luk bir `humanThreshold` (insan eşiği) değerine karşı 0.207'dir — 0.09 marj. **Koruma takımı (guard suite) genelinde sıfır yanlış pozitif (false positive).**

`bot-jittered-taps`, §6.3 geçersiz kılmasına kadar 0.730'da belgelenmiş bir kaçırmaydı (miss). Ona ulaşmak için `automationThreshold` değerini düşürmek, `fp-metronomic-human` ve `fp-fast-human-tapper`'ı koruyan marjı sıkıştırırdı ve yanlış pozitif önceliği (false-positive priority) bu takası kabul edilemez kılar — bu yüzden çözüm bir eşik değişikliği değil, yeni bir kanıt kuralı oldu. Yukarıdaki tablodaki her koruma skoru öncesi ve sonrasında bit-bit aynıdır. `docs/threat-model.md` T11'e bakın.

## Neden eşik değerleri sabit değil de yapılandırmadır

Yukarıdaki her sayı `TouchGuardConfig` içinde yer alır. Bu varsayılanlar, deterministik bir LCG (Lineer Kongrüansiyel Üreteç) tarafından üretilen *sentetik* senaryolara göre kalibre edilmiştir — bu makul ve yeniden üretilebilir (reproducible) bir başlangıç noktasıdır, saha verisi (field data) değildir. Gerçek kalibrasyon, gerçek cihazlardaki gerçek kullanıcılardan gelen üretim trafiğini gerektirir ki bu depoda (repository) bu veri bulunmamaktadır. Bu verilere sahip entegratörler yeniden ayarlama (retune) yapmalıdır ve `shared/tools/probe.py` çalışma tezgahı (workbench), ürünü piyasaya sürmeden (shipping) önce entegratörlerin bir değişikliğin her senaryoya ne yaptığını görebilmeleri için mevcuttur.

## Çapraz platform paritesi

Kotlin ve Swift, **şartnamenin bağımsız transkripsiyonlarıdır**, birbirlerinin çevirileri (translations) değildir ve her ikisi de ortak vektörlerle ±0.001'e kadar uyuşmalıdır. Buna ulaşmak, kayan nokta (floating point) konusunda disiplin gerektirir: sabit artan toplama sırası, platform `log2` yerine `ln(x) / ln(2)`, `n − 1` ile örneklem standart sapması ve kütüphaneye özgü yuvarlamaya dayanmama.

`shared/tools/reference_engine.py`, vektörlerin beklenen değerlerini *üretmek* için kullanılan üçüncü ve bağımsız bir transkripsiyondur — böylece yerel (native) takımların savunduğu sayılar (assert against), ilk yazılan uygulamadan değil, şartnameden gelir. Bu bir şartname kahinidir (specification oracle); piyasaya sürülmez (shipped) ve desteklenen bir uygulama (supported implementation) değildir.
