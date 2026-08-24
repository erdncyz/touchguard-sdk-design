# TouchGuard Algılama Spesifikasyonu

*[English](detection-spec.md)*

**Spesifikasyon sürümü:** 1 · **modelVersion:** `1.3.0` · **schemaVersion:** `1`
**Durum:** KURAL KOYUCU (NORMATİF). Bu belge, algılama motoru için tek doğruluk kaynağıdır.

Kotlin (`touchguard-core`) ve Swift (`TouchGuardCore`) uygulamaları *bu* belgenin bağımsız portlarıdır (uyarlamalarıdır). Aralarında uyuşmazlık olduğunda, bu belge geçerli sayılır. Platformlar arası denklik (parity), `shared/test-vectors/` tarafından üretilen her sinyalde, `automationScore` üzerinde ve `confidence` üzerinde **±0.001** mutlak toleransla zorunlu kılınmıştır; `classification` tam olarak eşleşmelidir.

> **Kalibrasyon dürüstlüğü.** Aşağıdaki her bir sabit, kendi saha verilerimizden değil, yayınlanan davranışsal-biyometrik aralıklarından ve [Ek C](#ek-c--referans-materyali) içindeki referans materyallerden elde edilmiş *belgelenmiş bir başlangıç değeridir*. Bunlar üretim için kalibre edilmemiştir. Buradaki hiçbir şey koda gömülü (hardcoded) olamaz; bkz. [§9](#9-yapılandırma).

---

## 1. Koordinat uzayları ve birimler

Üç uzay mevcuttur. Bunların birbirine karıştırılması, denklik (parity) hatalarının en olası kaynağıdır, bu yüzden her biri isimlendirilmiştir.

| Uzay | Tanım | Kullanım yeri |
|---|---|---|
| **device (cihaz)** | OS tarafından raporlanan ham pikseller | sadece toplayıcı (collector) girdisi, hiçbir zaman özelliklerde (features) kullanılmaz |
| **normalized (normalize edilmiş)** | `nx = x / screenWidth`, `ny = y / screenHeight`, her biri ∈ [0,1] | grid gruplama (binning), telemetri (özet belgenin §35'i) |
| **u-space (köşegen birimleri, `du`)** | `ux = x / diag`, `uy = y / diag` burada `diag = sqrt(screenWidth² + screenHeight²)` | **tüm mesafe, hız, eğrilik hesaplamaları** |

u-space mevcuttur çünkü *normalize edilmiş* uzay anizotropiktir: 1440×3120 bir ekran yatay harekete kıyasla dikey hareketi sıkıştırır, bu nedenle normalize edilmiş uzaydaki bir "mesafe" gerçek bir mesafe değildir. u-space izotropik ve cihazdan bağımsızdır — ekran köşegeni tam olarak `1.0 du`'dur. Bu belgedeki tüm uzamsal eşikler `du` cinsinden; tüm hızlar `du/s` cinsinden; eşiğin açıkça ms olarak belirtildiği yerler hariç tüm zamanlar **saniye** (`Double`) cinsindendir.

Eğer `screenWidth` veya `screenHeight` mevcut değilse veya ≤ 0 ise, **tüm uzamsal özellikler UNAVAILABLE (KULLANILAMAZ) hale gelir** (bkz. §4). Motor, tahmin edilmiş bir ekran boyutu atamamalıdır.

## 2. Girdi modeli

### 2.1 `TouchSample` (platformdan bağımsız; toplayıcılar tarafından üretilir)

| Alan | Tür | Notlar |
|---|---|---|
| `pointerId` | `Int` | bir jest içinde sabittir |
| `phase` | `DOWN \| MOVE \| UP \| CANCEL` | |
| `t` | `Double` | saniye, **monotonik (monotonic)** saat, oturum başlangıcına göre |
| `x`, `y` | `Double` | cihaz pikselleri |
| `pressure` | `Double?` | platform bunu raporlamadığında `null` |
| `size` | `Double?` | normalize edilmiş temas boyutu, yoksa `null` |
| `major`, `minor` | `Double?` | temas elipsi eksenleri, cihaz pikseli, yoksa `null` |
| `toolType` | `FINGER \| STYLUS \| MOUSE \| UNKNOWN` | |

Toplayıcılar KESİNLİKLE monotonik bir saat kullanmalıdır (`SystemClock.uptimeMillis` / `event.timestamp`), asla gerçek zamanlı (wall-clock) bir saat kullanmamalıdır. Gerçek zamanlı saat monotonik değildir ve saldırgan tarafından ayarlanabilir (özet belgenin §66'sı).

`CANCEL`, bir jesti sonlandırır ve onu `cancelled = true` olarak işaretler; iptal edilen jestler kaydedilir ancak **tüm özellik (feature) hesaplamalarından hariç tutulur**. Hâlâ `totalGesturesObserved` (gözlemlenen toplam jest) için sayılırlar ancak `gestureCount` için sayılmazlar.

### 2.2 `Gesture`

Bölütleme (segmentation) (kural koyucu):

- Bir jest, hiçbir işaretçi aşağı (down) durumda değilken ilk `DOWN` ile **açılır**.
- Bir jest, tüm işaretçiler `UP` veya `CANCEL` olduğunda **kapanır**.
- **Birincil yol (primary path)**, açılış `DOWN`'ı ile eşleşen `pointerId`'ye sahip işaretçinin örnek dizisidir. Çoklu işaretçi jestleri, yol (path) özellikleri için yalnızca o yolu tutar.
- `maxPointerCount > 1` ⇒ tür `MULTI_TOUCH`.

Saniye cinsinden `D = tEnd − tStart` ve `du` cinsinden `dist = |pLast − pFirst|` olsun. Sırasıyla:

| Koşul | Tür |
|---|---|
| `maxPointerCount > 1` | `MULTI_TOUCH` |
| toplayıcı bunu bir kaydırma (scroll) olarak etiketlemişse | `SCROLL` |
| `dist ≤ 0.02` ve `D > 0.50` | `LONG_PRESS` |
| `dist ≤ 0.02` ve önceki jest `TAP` ise, boşluk `≤ 0.30`, ağırlık merkezi mesafesi `≤ 0.05` | `DOUBLE_TAP` |
| `dist ≤ 0.02` | `TAP` |
| `D ≤ 0.60` | `SWIPE` |
| aksi takdirde | `DRAG` |

"boşluk (gap)" = `tStart(bu_jest) − tEnd(önceki)`. Çift dokunuşun (double tap) ilk dokunuşu `TAP` olarak kalır; yalnızca ikincisi yeniden etiketlenir — çift birleştirilmez, böylece zamanlama özellikleri hâlâ her ikisini de görür.

`TAP`, `SWIPE`, `DRAG` V1 öncelikli türlerdir (özet belgenin §32'si); geri kalanı toplanır, türlenir ve raporlanır ancak özel özellikler (features) taşımazlar.

### 2.3 Geçmiş (History) arabelleği

En son `maxGestureHistory` (varsayılan 100) jestten oluşan sınırlandırılmış bir dairesel (ring) arabellek, yalnızca bellektedir. Ham örnekler **yalnızca** bu arabelleğin içinde tutulur ve hiçbir zaman diske yazılmaz ve hiçbir zaman aktarılmaz (özet belgenin §78, §80'i). Tahliye (eviction) kesinlikle ilk girenin ilk çıkması (oldest-first) şeklindedir.

## 3. Deterministik (Belirlenimci) ilkeller

Denkliğin (parity) birebir aynı olmasına bağlı olduğu şeyler aşağıda varsayılmak yerine açıkça belirtilmiştir:

- Tüm aritmetik işlemler IEEE-754 `double`'dır (Kotlin `Double`, Swift `Double`).
- **Toplama sırası indeks sırasıdır, artan şekildedir.** Çiftler halinde/Kahan telafisi yok, paralel indirgeme (reduction) yok, sırası belirtilmeyen bir `reduce` yok.
- `mean(v)` = `sum(v) / n`.
- `sd(v)` = **örneklem (sample)** standart sapması, `sqrt( Σ(vᵢ − mean)² / (n − 1) )`, `n ≥ 2` gerektirir; kare sapma (squared-deviation) toplamı da artan indeks sırasıyla biriktirilir. `n < 2` için UNAVAILABLE döner.
- `cv(v)` = `sd(v) / |mean(v)|`; `n < 2` veya `mean(v) == 0` olduğunda UNAVAILABLE döner.
- `clamp01(x)` = `min(1, max(0, x))`; `clamp01(NaN)` **`0` olarak tanımlanır** ve açıkça uygulanmalıdır, çünkü `min`/`max` NaN'yi platformlar arasında farklı şekilde yayar.
- `log2(x)`, KESİNLİKLE `ln(x) / ln(2.0)` olarak hesaplanmalıdır. Platformlardaki `log2` intrinsikleri (yerleşik işlevleri) son bitlerde farklılık gösterir; bu yöntem her iki portun da aynı kod yolunu kullanmasını sağlar.
- `cᵢ` sayılarına, toplam `n`'e ve `B` tane gruba (bin) sahip gruplandırılmış bir dağılım üzerinden entropi:
  Artan indeks sırasında grupları (bins) dönerek `pᵢ = cᵢ/n` olmak üzere `H = −Σ_{cᵢ>0} pᵢ·log2(pᵢ)`.
  **Normalize edilmiş** entropi `Hₙ = H / log2(min(n, B))`, ve `min(n,B) ≤ 1` olduğunda `Hₙ = 0`'dır.
  `log2(B)` yerine `log2(min(n,B))`'ye bölmek kasıtlıdır: 8 örnekle 8'den fazla grubu işgal edemezsiniz, bu nedenle `log2(B)` ile normalize etmek küçük örneklemler için yapay olarak düşük bir entropi raporlar ve yapay bir otomasyon riski üretir.
- `median(v)`: artan şekilde sırala; tek `n` → ortadaki eleman; çift `n` → ortadaki iki elemanın ortalaması. Sıralama, eşit anahtarlar için deterministik olmalıdır (kararlı (stable) bir sıralama veya ilkeller (primitives) üzerinden bir sıralama kullanın).
- `atan2(dy, dx)` üzerinden açılar. Açı farkı, `round` = sıfırdan-uzağa-yuvarla (round-half-away-from-zero) olmak üzere `wrap(a) = a − 2π·round(a / 2π)` ile `(−π, π]` aralığına sarılır (wrap edilir).

### 3.1 Yol yeniden örnekleme (`resample32`)

Tekrar (repetition) sinyali tarafından kullanılır. Girdi: `du` cinsinden birincil-yol (primary-path) noktaları. Çıktı: tam olarak 32 nokta.

1. Kümülatif (birikimli) yay uzunluğunu hesaplayın `s₀ = 0 … s_{n−1} = L`.
2. Eğer `n < 2` veya `L == 0` ise → ilk noktanın 32 kopyasını döndürün.
3. `k = 0 … 31` için: `target = L · k / 31`; `s_{i+1} ≥ target` olan **en küçük** `i`'yi bulun;
   `f = (target − sᵢ) / (s_{i+1} − sᵢ)` (bu payda 0 ise `f = 0`);
   `pᵢ + f·(p_{i+1} − pᵢ)` yay (emit).
4. Nokta 0 tam olarak ilk girdi noktasıdır ve nokta 31 tam olarak son noktadır.

### 3.2 Şekil normalleştirme (`shapeNormalize`)

Bir *şekli* konumdan ve ölçekten bağımsız olarak karşılaştırmak için bir `resample32` çıktısına uygulanır:
ağırlık merkezini (centroid) çıkarın, ardından `rms = sqrt( Σ|pᵢ − centroid|² / 32 )`'ye bölün. Eğer `rms == 0` ise, 32 tane sıfır noktası döndürün.

## 4. Özellik (Feature) kullanılabilirliği

Her sinyal ve alt-özellik, üç aşamalı bir durum (tri-state) taşır (özet belgenin §31'i):

```
AVAILABLE     bunu hesaplamak için yeterli geçerli girdi mevcuttu
UNAVAILABLE   platform veya bu oturum girdiyi sağlayamıyor
UNKNOWN       girdi mevcut olabilir ancak henüz yeterli değil
```

**Eksiklik (absence) asla riski artırmaz.** Bu katı bir sabittir (invariant) ve yapısal olarak zorunlu kılınmıştır: `UNAVAILABLE`/`UNKNOWN` olan bir terim, herhangi bir değere varsayılan (default) yapılmak yerine *ağırlıklı ortalamadan (weighted mean) çıkarılır ve ağırlığı yeniden normalize edilerek yok edilir*. Basıncı (pressure) raporlamayan bir cihaz, basıncı bilgi vermeyen bir cihazla birebir aynı skoru almalıdır.

## 5. Sinyaller

Her biri `[0,1]` aralığında bir risk üreten (1 = en fazla otomasyona benzer) beş sinyal.

| Sinyal | Ağırlık | Minimum girdi | Ağırlığın gerekçesi |
|---|---|---|---|
| `timing` (zamanlama) | 0.28 | ≥ 4 jest | saf (naive) bir otomasyonun sahtesini üretmesi en zor, hesaplaması ucuz |
| `repetition` (tekrar) | 0.28 | ≥ 4 aynı tür jest | kaydet/oynat (record/replay) katili |
| `trajectory` (yörünge) | 0.22 | ≥ 3 yol (path) jesti, medyan ≥ 6 örnek | güçlüdür ancak yol örnekleme yoğunluğu gerektirir |
| `coordinate` (koordinat) | 0.12 | ≥ 6 jest | tek başına zayıftır, insanlar için kolaylıkla tesadüfi olabilir |
| `environment` (ortam) | 0.10 | kapasite gösterilmiş olmalıdır (§5.5) | kesin ama dar kapsamlı |

Ağırlıkların toplamı `1.00`'dır. Bunlar sabit (constant) değil, yapılandırmadır (configuration).

### 5.1 `timing` — ağırlık 0.28

İptal edilen jestler hariç olmak üzere geçmiş (history) üzerinden kronolojik sırayla alınan girdiler:

- **jestler arası aralıklar (inter-gesture intervals)** `Iⱼ = tStart_{j+1} − tEnd_j` saniye, `j = 0 … m−2`. `m ≥ 4` jest (≥ 3 aralık) gerektirir. `> 60 s` olan aralıklar, davranış olarak değil atıl (idle) boşluklar olarak değerlendirilip atılır.
- **dokunuş süreleri (tap durations)** `Dₖ`: `TAP` ve `DOUBLE_TAP` jestlerinin süreleri. ≥ 3 gerektirir.

| Alt-özellik | Ağırlık | Formül |
|---|---|---|
| `intervalCv` | 0.20 | `clamp01(1 − cv(I) / 0.35)` |
| `durationCv` | 0.35 | `clamp01(1 − cv(D) / 0.25)` |
| `intervalQuantization` | 0.30 | aşağıya bakınız |
| `intervalEntropy` | 0.15 | `clamp01(1 − Hₙ(I) / 0.60)`, [10 ms, 10 s] üzerinde log-aralıklı 16 grup (bin) |

Ağırlıklar ne kadar bariz göründüğüne göre değil, **miktarın sahtesini üretmenin ne kadar zor olduğuna** göre sıralanmıştır. Uyku (sleep) sürelerini rastgeleleştirmek bir satırlık bir betik (script) işidir, dolayısıyla `intervalCv` — en sezgisel zamanlama belirtisi (tell) — *en az* güvenilir olandır ve en düşük ağırlığı taşır. Enjekte edilen bir dokunuşun parmak-basılı-tutma süresini değiştirmek, tehdit modelindeki otomasyon çerçevelerinin (frameworks) sunmadığı bir kontrol gerektirir, bu nedenle `durationCv` en yüksek ağırlığı taşır. `intervalQuantization` ikisinin arasında oturur: rastgeleleştirmeyi hayatta atlatır ancak bir API değişikliğini atlatamaz.

`intervalQuantization`, `intervalCv`'nin kaçırdığı *titremeli (jittered)* betiği yakalar — örn. `sleep(randomChoice(100, 200, 300))` sağlıklı bir CV'ye sahiptir ancak her aralık 100 ms'lik bir grid'e oturur. Aday grid `g ∈ {5, 10, 16, 20, 25, 32, 50, 100}` ms için, aralıklar ms'ye çevrilmiş ve **en yakın tam sayı ms'ye yuvarlanmış** olarak:

```
rᵢ  = min(Iᵢ mod g, g − (Iᵢ mod g)) / g        ∈ [0, 0.5]
q_g = 1 − 2·mean(r)
q   = max over g of q_g
risk = clamp01( (q − 0.5) / 0.5 )
```

Eşit (uniform) dağılmış rastgele aralıklar `mean(r) ≈ 0.25` verir, yani `q ≈ 0.5` ve risk ≈ 0; mükemmel gridlenmiş aralıklar `q = 1` ve risk 1 verir. 16 ms ve 32 ms adayları mevcuttur çünkü kareye kilitli (frame-locked) otomasyon 60 Hz vsync ile hizalanır.

`intervalEntropy` için log-aralıklı grup sınırları (bin edges) `10 ms · (1000)^(i/16)`, `i = 0…16`'dır; ilk sınırın altındaki değerler grup 0'a, son sınırın üstündeki değerler grup 15'e düşer.

`timing = ` AVAILABLE olan alt-özelliklerin ağırlıklı ortalamasıdır, ağırlıklar yeniden normalize edilir.

**İnsan referansı (Human anchor):** gerçek kullanıcılar için dokunuşlar arası aralık (inter-tap-interval) CV'si genellikle 0.3–0.8; betiklerde ≈ 0.

### 5.2 `repetition` — ağırlık 0.28

Kaydet/oynat (record/replay) ve otomatik tıklayıcı (auto-clicker) sinyali (özet belgenin §39'u). İptal edilmemiş en son `M = min(historySize, 20)` jesti alın. **Aynı jest türüne** sahip tüm sırasız (unordered) çiftleri oluşturun. ≥ 6 böyle çift (≈ 4 aynı tür jest) gerektirir, aksi takdirde UNKNOWN döner.

Her çift için, `[0,1]` aralığında benzerlik terimleri:

| Terim | Ağırlık | Formül | Uygulandığı yer |
|---|---|---|---|
| `shape` | 0.40 | `clamp01(1 − meanPointDistance(shapeNormalize(resample32(a)), …(b)) / 0.35)` | yalnızca yol jestleri |
| `position` | 0.25 | `clamp01(1 − dPos / 0.05)` | tümü |
| `duration` | 0.20 | `clamp01(1 − relDiff(Dₐ, D_b) / 0.30)` | tümü |
| `velocity` | 0.15 | `clamp01(1 − relDiff(vₐ, v_b) / 0.30)` | yalnızca yol jestleri |

burada `relDiff(p, q) = |p − q| / max(1e−9, 0.5·(p + q))`, `v` = ortalama hız = `du/s` cinsinden `pathLength / D`, ve `dPos` = yol olmayan jestler için iki jestin **ilk örnek konumları** arasındaki mesafedir; yol jestleri için ilk örnek mesafesi ile son örnek mesafesinin ortalamasıdır. Uygulanmayan terimler düşürülür ve ağırlıklar yeniden normalize edilir (bu nedenle bir dokunuş çifti yalnızca konum + süre üzerinden değerlendirilir).

`sᵢⱼ` = çiftin terimlerinin ağırlıklı ortalaması. Bir çift `sᵢⱼ ≥ 0.90` **ve her iki jest de yol (path) jesti ise** bir **kopya (duplicate)** sayılır. O zaman:

```
dupGestureFraction = |{ ≥ 1 kopya partneri olan jestler }| / |penceredeki jestler|
repetition         = max( clamp01( (mean(s) − 0.55) / 0.35 ),
                          clamp01( dupGestureFraction / 0.30 ) )
```

Buradaki iki ayrıntı, formülün düşmanca (adversarial) vakalara karşı ölçülmesiyle elde edilmiştir ve her ikisi de göründüğünden daha önemlidir:

**Kopya *çiftler* değil, kopya *jestler*.** 20 jest boyunca 5 kayıttan oluşan bir kitaplığı (library) döngüye sokan bir tekrar (replay) aracı yalnızca ≈ %16 kopya *çift* üretir — ve kitaplık büyüdükçe bu rakam düşmeye devam eder, dolayısıyla çift oranlı bir eşik yalnızca daha fazla jest kaydedilerek yenilir. Aynı oturumda %100 kopya *jest* vardır. Jestleri saymak, ölçümü tekrar-kitaplığı boyutuna karşı değişmez (invariant) kılar.

**Kopyalar (duplicates) yalnızca yol (path) çiftleri için iddia edilir.** Bir dokunuş çifti yalnızca iki karşılaştırılabilir boyut (konum, süre) sunar. Uzun bir oturumun ürettiği yüzlerce çift arasında, bazı *gerçek insan* dokunuş çiftleri tesadüfen her ikisinde de eşleşir — bir düğmeye 32 kez basan gerçek bir kullanıcıyı işaretleyecek (flag) kadar eşleşme görülebilir. Bir yol çifti ayrıca şekil (ağırlık 0.40) ve hız (velocity) üzerinde de uyuşmalıdır. Dört uyuşan boyut kanıttır; ikisi şanstır. Dokunuş oturumları bu nedenle yalnızca `mean(s)` ile değerlendirilir, bu da gerçek bir otomatik tıklayıcı (auto-clicker) için hâlâ doygunluğa (saturate) ulaşır çünkü süreleri yalnızca benzer olmak yerine birebir aynıdır.

Bir merkezi-eğilim terimi ile bir kopya teriminin `max`'ı kasıtlıdır: 20 çeşitli jest arasında 5 tane özdeş jest ateşleyen bir tekrar saldırısı `mean(s)` değerini zar zor oynatır, ancak `dupGestureFraction`'ı doygunluğa ulaştırır.

**İşlenmiş yanlış-pozitif kontrolü — aynı düğmeye 30 kez dokunan bir insan.** `position ≈ 1.0` (aynı düğme), ancak insan dokunuş-süresi CV'si ≈ 0.25, ortalama göreli süre farkının ≈ 0.28 olduğu anlamına gelir, yani `duration ≈ clamp01(1 − 0.28/0.30) ≈ 0.07`; hiçbir şekil veya hız terimi uygulanmaz.
`mean(s) ≈ (0.25·1.0 + 0.20·0.07) / 0.45 ≈ 0.59` → ilk terim ≈ 0.11, `dupFraction ≈ 0` → **`repetition ≈ 0.11`**. Sinyal doğru bir şekilde ateşlemeyi (fire) reddeder. Aynı düğmedeki bir otomatik tıklayıcı `duration ≈ 1.0` → `mean(s) ≈ 1.0` → `repetition = 1.0` değerine sahip olacaktır.

### 5.3 `trajectory` — ağırlık 0.22

Yalnızca yol jestleri (`SWIPE`, `DRAG`, `SCROLL`). Bir jest, birincil yolunda ≥ 6 örnek varsa katılır. ≥ 3 katılan jest gerektirir **ve** bunlar arasındaki medyan birincil-yol örnek sayısının ≥ 6 olması gerekir — aksi takdirde tüm sinyal UNAVAILABLE olur.

Bu medyan koruması (guard) bir yanlış-pozitif savunmasıdır, bir incelik değildir: Android yük altında `MOVE` olaylarını birleştirir (coalesce) ve bazı cihazlar gerçek bir insan kaydırması (swipe) için 2-3 nokta verir. 3 nokta üzerinde hesaplanan düzlük ve hız varyansı, betiklenmiş doğrusal (linear) bir sürükleme (drag) ile tamamen aynı görünür. Örnekleme aradaki farkı söylemek için çok seyrek (sparse) olduğunda, dürüst cevap "sinyal yok" demektir.

Katılan her jest başına, `L` = yol uzunluğu, `S` = düz çizgi başlangıç→bitiş mesafesi, `Δt > 0` olan ardışık örnekler üzerinden hızlar `vᵢ = |Δp| / Δt`, ve ivmeler `aᵢ = (v_{i+1} − vᵢ) / (t_{i+2} − t_{i+1})` olmak üzere:

| Alt-özellik | Ağırlık | Minimum örnek sayısı | Formül |
|---|---|---|---|
| `pathEfficiency` | 0.30 | `L > 0` | `clamp01( (S/L − 0.97) / 0.03 )` |
| `velocityCv` | 0.30 | ≥ 3 hız | `clamp01(1 − cv(v) / 0.35)` |
| `pathDeviation` | 0.20 | ≥ 6, `S > 0` | `clamp01(1 − (meanPerpDeviation / S) / 0.025)` |
| `microCorrection` | 0.10 | **≥ 12** | `\|Δθ\| > 0.35 rad` olan hiçbir dönüş (turn) yoksa `1.0`, aksi takdirde `clamp01(1 − count/3)` |
| `jerk` | 0.10 | ≥ 8 örnek ve ≥ 2 ivme | `clamp01(1 − cv(a) / 0.60)` |

`meanPerpDeviation`, `resample32(path)`'in 32 noktası boyunca kirişten (ilk nokta → son nokta) olan ortalama dik (perpendicular) mesafedir.

`pathDeviation`, daha bariz olan "birim uzunluk başına ortalama yön değişikliği"nin yerini alır: bu nicelik (quantity) sinyali tersine çevirecek şekilde **örnekleme hızına bağımlıdır**. Parça (segment) başına yön değişikliği büyüklüğü, örnekleme inceldikçe (finer) küçülür, bu nedenle 6 birleştirilmiş (coalesced) nokta olarak iletilen bir insan kaydırması ile betiklenmiş bir doğrusal sürükleme birbirinden ayırt edilemez — ve düşük — değerler üretir ki bu formül bunu *otomasyon* olarak okur. Kirişten dik sapma, hem yeniden örnekleme (resampling) hem de doğrusal enterpolasyon (linear interpolation) altında değişmez (invariant) kalır, bu nedenle OS'nin onu ne kadar yoğun örneklediğine bakılmaksızın yolun aynı fiziksel yaylanmasını (bow) ölçer.

`microCorrection` aynı nedenden ötürü **≥ 12 örnek** gerektirir: "hiçbir yön tersine çevrilmesi (reversal) gözlemlenmedi", yalnızca örnekleme bunu gözlemleyecek kadar yoğunsa makine benzeri hareketin kanıtıdır. Bu eşiğin altında terim UNAVAILABLE olur ve §4 uyarınca ağırlığı yeniden normalize edilerek yok edilir — `1.0` değerine varsayılan (default) yapılamaz.

`trajectory` = jest başına düşen ağırlıklı ortalamaların **medyanıdır**. Ortalaması değil, medyanı alınır; böylece on eğri insan hareketi (flick) arasındaki tek bir gerçekten düz insan hareketi sinyali yukarı sürükleyemez.

**İnsan referansları:** gerçek kaydırma yolları düz çizgiden ≈ %4.8 daha uzun seyreder (`S/L ≈ 0.954`), bu değer 0.97 tabanının (floor) oldukça altındadır; insan kaydırma içi hız CV'si ≈ 0.51 iken enjekte edilen doğrusal enterpolasyon için bu ≈ 0'dır. 0.025 `pathDeviation` referansı aynı %4.8 yedeklilik (redundancy) rakamından gelir: pürüzsüz yaylanmış bir yol için, `L/S ≈ 1 + (8/3)(h/S)²`, yani %4.8 yedeklilik `h ≈ 0.13·S` bir ok (sagitta) yüksekliği ve `≈ (2/3)h ≈ 0.09·S` değerinde bir ortalama dik sapma ima eder. 0.025 referansı bu nedenle insan merkezi değerinin kabaca 3.5 katı altında oturur, bu da gerçekten ortalamadan daha düz olan kaydırmalar için pay bırakır.

### 5.4 `coordinate` — ağırlık 0.12

≥ 6 iptal edilmemiş jest gerektirir.

| Alt-özellik | Ağırlık | Formül |
|---|---|---|
| `exactRepeat` | 0.55 | `clamp01(exactRepeatRate / 0.50)` |
| `spatialEntropy` | 0.45 | `clamp01(1 − Hₙ(startPoints) / 0.70)`, 16×32 normalize edilmiş grid (512 grup) üzerinde |

`exactRepeatRate` = herhangi bir önceki başlangıç noktasının **0.0005 du** yakınında yatan jest başlangıç noktalarının oranı. 1440×3120'lik bir ekranda bu tolerans ≈ 1.7 pikseldir — "kullanıcı aynı düğmeye bastı"yı değil, *bit düzeyinde özdeş* enjekte edilmiş koordinatları tespit eder. İnsan parmağının tekrarlanan bir hedefe yerleştirilmesi 2 pikselden çok daha fazla değişir, bu yüzden tolerans bu kadar sıkı ve ağırlık bu kadar düşüktür. Grid grupları (bins) `floor(nx·16)` ve `floor(ny·32)` şeklindedir, `[0,15]` ve `[0,31]` aralıklarına sıkıştırılır (clamped), index = `by·16 + bx`.

### 5.5 `environment` — ağırlık 0.10, kapasite gösterimiyle sınırlı (gated)

Enjekte edilen girdiler (`adb shell input`, UIAutomator, XCUITest) yaygın olarak tamamen `pressure == 1.0` ve sıfır temas alanı ile ulaşırken, gerçek parmaklar sürekli varyasyon üretir. Saf (naive) kontrol ayrıca ünlü bir yanlış-pozitif üreticisidir, çünkü **birçok gerçek cihaz her gerçek dokunuş için tam olarak 1.0 sabit `pressure` ve 0 `size` raporlar** — basitçe basınç veya alan algılamaları yoktur. Yalnızca "sabit basınç", *enjekte edilen olay* ile *basınç sensörü olmayan cihaz* ayrımını yapamaz ve §31, ikincisini cezalandırmayı yasaklar.

Dolayısıyla, bu sinyal, cihazın mevcut oturumda bu şeyi ölçebileceğini *kanıtlamasına* bağlıdır (gated):

```
pressureCapable = bu oturumdaki bir noktada, bir jestin örnekleri üzerinden sd(pressure) > 0
areaCapable     = bu oturumdaki bir noktada, bir örneğin major > 0 veya size > 0'a sahip olması
```

Yalnızca gösterilmiş (demonstrated) olan bir yetenek katkıda bulunur; aksi takdirde o terim UNAVAILABLE olur.
En son `min(historySize, 20)` jest üzerinden değerlendirilir. `A`, o penceredeki mevcut (present) tüm `major` değerleri olsun:

```
areaQuantum  = A'nın iki farklı değeri arasındaki en küçük kesin pozitif fark
               (A ikiden az farklı değer içeriyorsa tanımsızdır)
areaResolved = areaQuantum tanımlıdır ve (max(A) − min(A)) / areaQuantum ≥ 4
```

| Alt-özellik | Ağırlık | Önkoşul | Formül |
|---|---|---|---|
| `pressureFlat` | 0.50 | `pressureCapable` | basınç `sd == 0`'a (tam olarak) sahip olan ≥ 3 örnekli jestlerin oranı, `clamp01(oran / 0.5)` |
| `pressureCv` | 0.30 | `pressureCapable` | `clamp01(1 − cv(tüm basınçlar) / 0.23)` |
| `areaFlat` | 0.20 | `areaCapable` **ve** `areaResolved` | `major` `sd == 0`'a (tam olarak) sahip olan ≥ 3 `major` örnekli jestlerin oranı, `clamp01(oran / 0.5)` |
| `areaCv` | 0.20 | `areaCapable` ve `\|A\| ≥ 2` | `clamp01(1 − cv(A) / 0.12)` |

Her iki kapasite de gösterilmemişse, `environment` UNAVAILABLE olur ve 0.10'luk ağırlığı yeniden normalize edilerek yok edilir — basınç donanımı olmayan bir cihaz, tam olarak amaçlandığı gibi tamamen zamanlama, tekrar, yörünge ve koordinat üzerinden puanlanır.

**`areaResolved` normatiftir ve yük taşır (load-bearing).** `areaFlat`, temas alanının bir jest içinde *tam olarak* sabit kalıp kalmadığını sorar ve bu soru yalnızca platform onun değiştiğini raporlayabilecek olsaydı anlamlıdır. Bir iPhone 15 Pro Max üzerinde ölçüldü: gerçek bir parmak için `UITouch.majorRadius`, ≈ 12.1 pt'nin katlarına nicelenmiştir (quantized) — oturumun tamamı yalnızca iki farklı değer üretti, 12.104 ve 24.208, ve `majorRadiusTolerance` tam olarak yarım adım olan 6.052'ydi. Dolayısıyla gerçek bir kaydırma tüm süresi boyunca tek bir adımda oturur ve `sd == 0` **tam olarak** okur; korumasız `areaFlat` gerçek bir el için 1.0'a ulaşıp `environment`'ın tam 0.10'unu kullanıcıyı suçlamanın arkasına koydu. §31 bir cihazı sensörünün kabalığı (coarseness) yüzünden cezalandırmayı yasakladığından, terim artık düzlüğün kanıt sayılabilmesi için pencerede en az beş çözünebilir adım olmasını ister.

**`areaCv` tek başına kaldığında sınırlandırılır (capped).** Jestler arası sabit temas alanı enjekte girdiyi net biçimde ayırır — aynı ölçüm parmak için cv 0.354, tek bir özdeş yarıçap raporlayan XCUITest-enjekte dokunuşlar için 0.0000 verir — ama "her dokunuş için tek bir alan kovası" gerçekten kaba donanımın da davranışıdır ve bu SDK tek bir oturumdan ikisini ayırt edemez. Bu yüzden `areaCv` *tek* mevcut alt-özellik olduğunda `environment` sınırlandırılır:

```
environment = min(weightedMean(terimler), 0.60)     areaCv tek AVAILABLE alt-özellik olduğunda
```

0.60, §6.1'in 0.70'lik güçlü-sinyal eşiğinin yapı gereği altındadır. Sabit alan kademeli skoru yükseltebilir ve doğrulayıcı (corroborating) olabilir, ama suçlamak için gereken iki güçlü-sinyal oyundan birini asla kullanamaz ve dolayısıyla kaba sensörlü bir cihazı tek başına asla AUTOMATION kararına dönüştüremez.

`isEmulator` / `isSimulator` ve ham kapasite boolean'ları **yalnızca bağlam (context) bayrakları** olarak raporlanır ve puana hiçbir katkıda bulunmaz. Bir emülatör (emulator) bir bot değil, bir geliştirme ortamıdır (özet belgenin §50'si).

**İnsan referansı:** insan basınç CV'si ≈ 0.23; betiklerde ve HID enjeksiyonunda ≈ 0. İnsan temas-alanı CV'si, enjekte dokunuşların tam 0.0'ına karşı **donanımda 0.354 ölçüldü**, dolayısıyla 0.12'lik referans gerçek bir ele karşı 2.9× marj bırakır.

Sentetik insan vektörleri gerçek elden *daha dardır* — `major` değerini 9–15 pt aralığından çekerler, bu da CV 0.118–0.158 verir ve en darı (`boundary-three-gestures`, üç dokunuş) referansa değip sıfır olmayan bir `areaCv` puanlar. Bu, ayarlanarak (tuned) gizlenmek yerine belirtilmiştir: `automationScore`'a sonuçlanan katkı 0.003'tür ve gerçekçi olmayan şey referans değil üretecin aralığıdır. Referans donanım ölçümüne dayandırılmıştır.

## 6. Füzyon → `automationScore`

```
availableWeight = AVAILABLE sinyaller üzerinden Σ wᵢ           (sinyal sırası: timing, repetition,
rawScore        = Σ (wᵢ · rᵢ) / availableWeight                  trajectory, coordinate, environment)
```

Eğer `availableWeight == 0` → `insufficientData`, `automationScore = 0`, `confidence = 0`, sınıflandırma (classification) `UNKNOWN`.

### 6.1 Doğrulama kapısı (Corroboration gate) — birincil yanlış-pozitif savunması

Özet belgenin §43'ü ("hiçbir zaman tek bir sinyalle karar verme"), eşik (threshold) ayarlamasına bırakılmak yerine yapısal olarak zorunlu kılınmıştır:

```
strongCount = |{ i : sinyal i AVAILABLE ve rᵢ ≥ 0.70 }|

automationScore = strongCount ≥ 2
                ? rawScore
                : min(rawScore, automationThreshold − 0.001)
```

Sonuç kesindir: **tek bir sinyal, boyutu ne olursa olsun, hiçbir zaman `AUTOMATION` üretemez.** Tesadüfen bir piksele tekrar tekrar dokunan veya kaydırmaları (swipes) tesadüfen dümdüz olan bir kullanıcı işaretlenemez (flaglenemez). Bağımsız iki davranışsal boyutun her ikisi de uçlarda (extreme) olmalıdır.

Bu kapı, *yapılandırılmış* `automationThreshold`'a referans verir, bu nedenle bir entegratör (integrator) eşikleri yeniden ayarlarsa (retune) tutarlı kalır.

### 6.2 Belirleyici kanıt (Decisive evidence) geçersiz kılması (override) — tekrar (replay)

Ağırlıklı bir ortalama, yapısal olarak *"bir boyut kesin sonuçtur"* ifadesini anlatamaz ve V1'de tek bir boyutun gerçekten öyle olduğu tam olarak bir durum vardır.

Bir kaydet/oynat (record/replay) aracı, bir insanı kaydettiği için **insan** yörüngelerini (trajectories) yeniden üretir. Bu nedenle `trajectory` sinyali haklı olarak masum (≈ 0.13) okur ve jestler arası zamanlaması önemsiz bir şekilde rastgeleleştirilmiştir (≈ 0.30). Bu dürüst (honest) düşük okumaların doygunluğa (saturated) ulaşmış bir `repetition` (tekrar) ile ortalamasının alınması ≈ 0.47 — rahatlıkla `UNKNOWN` — üretir, oysa şekil, konum, süre *ve* hızının tümü sıkı toleranslar dahilinde eşleşen 20 jest, insan elinin fiziksel olarak üretemeyeceği bir şeydir. Ortalama alma (averaging), kesin (conclusive) kanıt için yanlış bir operatördür.

Bu nedenle, §6.1 kapısından **sonra** uygulanır:

```
decisiveReplay = repetition AVAILABLE
                 and repetition        ≥ 0.95
                 and dupGestureFraction ≥ 0.60
                 and pairCount          ≥ 12
                 and gestureCount       ≥ 8

if decisiveReplay:  automationScore = max(automationScore, 0.90)
```

Daha sonra `automationScore`, `[0,1]` aralığına kilitlenir (clamped).

Bu geçersiz kılma (override), doğrulama kapısını atlar (bypasses), bu yüzden kapıdan çok daha sıkı korunur. Ampirik gerekçe şudur: Bu kural için en zor *insan* düşmanı, tekrar eden aynı-yönlü akış (feed) kaydırmasıdır — var olan en yaygın jest davranışıdır ve yüzeysel olarak en çok tekrara (replay) benzeyenidir. `fp-repeated-scrolling`'e karşı ölçüldüğünde, insan kaydırması `dupGestureFraction = 0.10`'a ulaşır. Eşik 0.60'tır, en kötü insan vakasının kabaca **6 katı üzerindedir** ve bunun da ötesinde `repetition ≥ 0.95` gerektirir. Ayrıca §5.2 kopyaları (duplicates) yalnızca yol (path) çiftleri için iddia ettiği için, dokunuş (tap) oturumlarından da tetiklenemez.

Yeni geçersiz kılmalar aynı çıtayı (bar) aşmalıdır: kalıcı bir regresyon vektörü olarak Ek B'ye kaydedilmiş olan, onlara benzeyen en zor insan davranışına karşı ölçülmüş bir marj. §6.3, V1'deki ikinci ve son olanıdır.

### 6.3 Belirleyici kanıt geçersiz kılması — makine-tutarlı dokunuş basılı tutma süresi

Yalnızca-dokunuştan (tap-only) oluşan enjekte edilmiş girdi, kademeli (graded) sinyallerin hepsini birden yener ve bu bir tesadüf değildir:

- Farklı hedeflere atılan dokunuşlarda `repetition` **0.0'ın üstüne çıkamaz**. §5.2 dokunuş çiftlerine yalnızca konum (0.25) ve süre (0.20) terimlerini verir; ikisinde de birebir aynı olan iki dokunuş bile `mean(s) = 0.20/0.45 ≈ 0.444`'e ulaşır ki bu 0.55 ofsetinin altındadır. Yani 0.28'lik ağırlığı, yapısal olarak değerlendiremediği bir kanıt üzerinden "insan" oyu verir.
- Yol (path) jesti olmadığı için `trajectory` UNKNOWN'dır.
- Kuvvet (force) algılaması olmayan bir cihazda `environment` neredeyse dilsizdir: `pressureCapable` false'tur ve `areaFlat` tek bir jest içinde üç `major` örneği ister ki iki-örnekli bir dokunuşta bu asla olmaz. Yalnızca `areaCv` ayakta kalır ve tek başına kaldığında 0.60'a sınırlandırılır (§5.5) — `0.10 × 0.60 / availableWeight` değerinde ve güçlü-sinyal oyu olmadan. Platform hiç temas yarıçapı raporlamıyorsa sinyal tümüyle UNAVAILABLE olur ve o da kalmaz.
- `intervalCv`, `intervalQuantization` ve `intervalEntropy`'nin üçü de masum okur, çünkü bir sürücünün (driver) gidiş-dönüş gecikmesi gerçekten düzensizdir. Betik (script) bunun için hiçbir bedel ödemez.

Ayakta kalan tek şey, tehdit modelindeki otomasyon çerçevelerinin (frameworks) açmadığı parmak-basılı-tutma süresidir — §5.1'de `durationCv`'ye en yüksek ağırlığı zaten veren gerekçenin aynısı. Ama ağırlık yeterli değildir: `trajectory` yokken ve `environment` sınırlandırılmışken doygunluğa ulaşmış bir `durationCv` nihai skorun sadece `0.28 × 0.35 / 0.78 = 0.126`'sına erişir. `bot-appium-taps` üzerinde ölçüldüğünde kademeli skor 0.258'dir — `HUMAN` — ve koşu uzadıkça saldırgan için *daha da iyileşir*.

Bu nedenle, §6.1'den **sonra** ve §6.2'den bağımsız olarak uygulanır:

```
decisiveFixedHold = timing AVAILABLE
                    ve durationCv hesaplanmış        (yani >= 3 dokunuş süresi, §5.1)
                    ve durationCount >= 8            (decisiveMinTapDurations)
                    ve durationCv    <= 0.02         (decisiveDurationCvMax)
                    ve accessibilityActive DEĞİL

if decisiveFixedHold:  automationScore = max(automationScore, 0.90)
```

`durationCount`, `cv(D)`'nin üzerinde ölçüldüğü dokunuş süresi sayısıdır ve tam bu amaçla `timing` detay torbasına (detail bag) yayımlanır.

**Erişilebilirlik istisnası normatiftir ve taşıyıcıdır (load-bearing).** Bir yardımcı teknoloji servisi (assistive service) her dokunuşu birebir aynı süre basılı tutar: `fp-accessibility-user` `durationCv = 0.0000` ölçer. Geçersiz kılmanın öncülü (premise) "hiçbir *el* bu kadar tutarlı basılı tutamaz"dır ve yardımcı teknoloji servisi, bu öncülün ölçülebilir biçimde yanlış olduğu meşru bir el-dışı girdi kaynağıdır. §7.1'in "sönümleme skora değil güvene uygulanır" kuralı *ağırlıklı ortalamayı* yönetir; bir geçersiz kılma ise yapısı gereği ağırlıklı ortalama değildir ve yalnızca güven kapısına güvenmek, ana uygulamaya bir VoiceOver kullanıcısı için hâlâ 0.90'lık bir `automationScore` teslim ederdi. Etiket yerine skoru okuyan bir ana uygulama — ki §52 bunu açıkça teşvik eder — sınıflandırma ne derse desin yanlış bir suçlama üzerine hareket ederdi.

**Ampirik gerekçe.** Üçü de `shared/tools/probe.py` ile yeniden üretilebilen üç bağımsız ölçüm:

| En zor meşru vaka | En düşük `durationCv` | 0.02'ye göre marj |
|---|---|---|
| Kalibre edilmiş koruma takımı (taban `fp-no-pressure-device`) | 0.216 | 10.8× |
| `n = 8`'de 599 sentetik insan dokunuş oturumu | 0.112 | 5.6× |
| Aynısı, olay zaman damgaları 60 Hz yenileme sınırına nicelenmiş (quantized) | 0.086 | 4.3× |

Üçüncü satır, eşiğin neden daha gevşek olmadığının nedenidir: ekran yenileme nicelemesi, gerçek bir elin neredeyse birebir aynı süreler üretebilmesinin tek makul mekanizmasıdır ve 0.02 ondan uzakta durur. `durationCount >= 8` ise eşiğin neden daha sıkı olmadığının nedenidir — insan tabanı örnek sayısıyla yükselir (4 dokunuşta 0.035, 7'de 0.078, 8'de 0.112) ve sekiz, bu tabanın §6.2'nin emsal olarak koyduğu ~6× marjla 0.02'yi aştığı yerdir. Dört dokunuşta marj 1.75× olurdu.

**Bilinen sınırlama.** Basılı tutma süresine ±4 ms'lik bir titreşim (jitter) `durationCv`'yi 0.024'e çıkarır ve bu geçersiz kılmayı yener; kademeli skor o zaman ≈ 0.205'e döner. Bu, §5.1'in `intervalCv`'siyle aynı sınıftan bir sınırlamadır: bu ipucu, ilgili niceliği değiştirmeyi bilen bir saldırgana karşı değersizdir. Bedeli, dokunuş başına bir W3C Actions `pause`'udur ki XCUITest'in kendi `tap()`'i bunu sunmaz. İnce ayarla silinmek yerine buraya kaydedilmiştir, çünkü alternatif — daha gevşek bir eşik — koruma takımının vazgeçmeye razı olmadığı yanlış-pozitif marjını harcar.

## 7. `confidence` (güven)

`confidence`, "bu skora ne kadar güvenilmeli" sorusuna cevap verir ve **skorun değerinden bağımsız olarak** hesaplanır — zayıf kanıtlı yüksek bir skor `AUTOMATION` değil, `UNKNOWN` vermelidir (özet belgenin §45'i).

| Bileşen | Ağırlık | Formül |
|---|---|---|
| `sampleSufficiency` (örneklem yeterliliği) | 0.40 | `clamp01(gestureCount / 8)` |
| `signalCoverage` (sinyal kapsamı) | 0.25 | `availableWeight` (ağırlıklar toplamı 1'dir, yani bu zaten bir kesirdir) |
| `signalAgreement` (sinyal uyumu) | 0.20 | `1 − 0.5·clamp01( sd(available rᵢ) / 0.50 )`, yani `[0.5, 1.0]` aralığına bağlı; yalnızca bir sinyal AVAILABLE ise **0.5** |
| `gestureDiversity` (jest çeşitliliği) | 0.15 | `clamp01(distinctGestureTypes / 2)` |

```
confidence = exp( Σ wₖ · ln(max(cₖ, 0.01)) )
```

Bu **ağırlıklı geometrik** bir ortalamadır, böylece çökmüş herhangi bir tekil bileşen sonucu aşağı çeker — aritmetik bir ortalama olsaydı, tek bir sinyali mevcut olan tek bir türe ait 30 jestin (kendini) güvenliymiş (confident) gibi göstermesine izin verirdi.

`signalAgreement`, 0'a ulaşmasına izin verilmek yerine kasıtlı olarak **0.5'te aşağıdan sınırlandırılmıştır (bounded below)**. Sinyaller arasındaki anlaşmazlık bir veto değil, hafif bir uyarıdır (caution). Sınırlandırılmamış bir dağılım cezası (dispersion penalty), §6.1'de zaten yapısal olarak zorunlu kılınan doğrulama (corroboration) gerekliliğini çifte sayardı (double-counts), ve geometrik ortalama ile kombinasyon halinde, tek bir muhalif sinyale sahip olan *herhangi bir* oturumu kalıcı olarak sınıflandırılamaz (unclassifiable) hale getirirdi — bu muhalefetin sadece kendi boyutu üzerinde düşük risk raporlayan dürüst bir sinyal olduğu oturumlar dahil.

`sampleSufficiency`, `minimumGestures` varsayılanı 3 iken **8** jestte 1.0'a ulaşır. Bu boşluk kasıtlıdır ve iki sayının da bu kadar küçük olması da kasıtlıdır: 30 jestten sonra gelen bir karar, korumakla görevli olduğu şey çoktan olup bittikten sonra gelir. Motorun ne zaman konuşabileceğine gerçekte karar veren şey `minimumGestures` değildir — §5'teki minimum girdi aritmetiğidir. 3 jestte yalnızca `environment` mevcut olabilir, dolayısıyla `signalCoverage` 0.10'dur ve `confidence` ≈0.30'u geçemez; skor ne derse desin rapor `UNKNOWN` / `LOW_CONFIDENCE` olur. Davranışsal kanıtın ilk kez var olduğu jest **4.** jesttir (`timing` ≥ 4 jest, `repetition` ≥ 6 aynı-tür çift = 4 aynı-tür jest ister) ve kapsamı 0.66'ya, güveni 0.50 tabanının üzerine çıkarır. Yani pratikte: 4. jestten önce hiçbir şey, 4. jestten itibaren kanıtlar uyuştuğunda bir karar, uyuşmadığında `UNKNOWN`.

Bu nedenle `minimumGestures = 3` güvene değil, **aritmetiğe** konmuş bir tabandır — erken kararı tutan şey güven kapısıdır ve bunu, jest sayısı gibi kalite hakkında hiçbir şey söylemeyen bir ölçüt yerine gerçekten mevcut olan kanıta bakarak yapar. Eski, daha ihtiyatlı davranışı isteyen entegratörler `minimumGestures`'ı değil `minimumConfidence` ve `confidenceFullSampleCount`'u geri yükseltir; yayınlanan jest parmak izi uygulamasının *resmi* bir kimlik iddiasından önce istediği ≥ 30 kaydırma, "bu telefonu bir insan mı tutuyor" sorusundan daha katı bir soruya aittir.

### 7.1 Erişilebilirlik (Accessibility) yönetimi

Yardımcı servisler (TalkBack, Switch Access, VoiceOver, Switch Control, AssistiveTouch), gerçek bir kullanıcı adına dokunuşları (touches) sentezlerler (synthesize), bu nedenle çıktıları *meşru olarak (legitimately)* betiklenmiş (scripted) gibi görünür: tekdüze (uniform) süreler, özdeş koordinatlar, doğrusal (linear) yollar. Bunu otomasyon olarak değerlendirmek, engelli kullanıcıları yanlış sınıflandırmak anlamına gelir ki bu, bu sistemin üretebileceği en kötü yanlış pozitif (false positive) durumdur.

`accessibilityActive` olduğunda:

```
effectiveMinimumGestures = minimumGestures × 3            (ACCESSIBILITY_SAMPLE_MULTIPLIER)
confidence               = confidence × 0.5               (ACCESSIBILITY_CONFIDENCE_FACTOR)
```

Sönümleme çarpanı bağımsız olarak seçilmez, **`minimumConfidence`'a göre tanımlanır**: `accessibilityConfidenceFactor × 1.0 ≤ minimumConfidence` koşulu sağlanmalıdır, böylece hiçbir yardımcı servis oturumu mükemmel güvende bile sınıflandırılamaz. Güven tabanının 0.50'ye düşürülmesiyle çarpanın da 0.50'ye düşürülmesinin nedeni budur. Birini yeniden kalibre eden, diğerini de yeniden kalibre etmek zorundadır; çarpanı tabanın üzerinde bırakmak, sabit aralıklı betiklenmiş bir akışın VoiceOver açık bir cihazda `AUTOMATION` olarak raporlanmaya başlaması demektir ve bu, bu motorun üretebileceği tek en kötü sonuçtur. §9 varsayılanlarıyla yardımcı servis tabanı 9 jesttir ve sönümlenmiş güven en fazla 0.50 − ε olabilir.

Sönümleme (damping) **skora değil, güvene (confidence)** iner. Skoru bastırmak, bu oturumları sessizce `HUMAN` olarak yeniden etiketlemek olurdu — motorun hak etmediği (earned) bir iddia. Güveni (confidence) azaltmak, onları dürüst (truthful) ifade olan `UNKNOWN`'a taşır: *bu girdi akışı bu motor tarafından davranışsal olarak yorumlanamaz.* Erişilebilirlik durumu bir bağlam (context) bayrağı olarak raporlanır, böylece bir entegratör kendi politikasını uygulayabilir.

## 8. Sınıflandırma (Classification)

```
if gestureCount < effectiveMinimumGestures  → UNKNOWN   (reason: INSUFFICIENT_DATA)
if availableWeight == 0                     → UNKNOWN   (reason: NO_SIGNALS)
if confidence < minimumConfidence           → UNKNOWN   (reason: LOW_CONFIDENCE)
if automationScore ≥ automationThreshold    → AUTOMATION
if automationScore ≤ humanThreshold         → HUMAN
otherwise                                   → UNKNOWN   (reason: INDETERMINATE)
```

Kesinlikle bu sırayla değerlendirilir. `reason` yalnızca hata ayıklama (debug) anlık görüntüsünde (snapshot) açığa çıkarılır; public API yüzeyi üç-değerli enum kalır (özet belgenin §110'u).

Asimetriye dikkat edin: `AUTOMATION`, `automationThreshold`'da veya üzerinde bir skor **ve** doğrulayan iki güçlü sinyal **ve** yeterli güven (confidence) **ve** yeterli örnek gerektirir.
`HUMAN`, güven ile birlikte yalnızca düşük bir skor gerektirir. Sistem `AUTOMATION`'a değil, her zaman `UNKNOWN`'a ve `HUMAN`'a doğru (fail toward) başarısız olacak şekilde inşa edilmiştir.

## 9. Yapılandırma (Configuration)

Yukarıdaki hiçbir şey koda gömülü (hardcoded) olamaz (özet belgenin §47'si). Varsayılanlar:

```
minimumGestures                  = 3
humanThreshold                   = 0.30
automationThreshold              = 0.75
minimumConfidence                = 0.50
maxGestureHistory                = 100
sessionTimeoutMinutes            = 30
corroborationSignalMin           = 0.70
corroborationRequiredSignals     = 2
decisiveRepetitionMin            = 0.95
decisiveDupGestureMin            = 0.60
decisiveMinPairs                 = 12
decisiveMinGestures              = 8
decisiveDurationCvMax            = 0.02
decisiveMinTapDurations          = 8
decisiveScoreFloor               = 0.90
confidenceFullSampleCount        = 8
accessibilitySampleMultiplier    = 3
accessibilityConfidenceFactor    = 0.50
signalWeights = { timing: 0.28, repetition: 0.28, trajectory: 0.22,
                  coordinate: 0.12, environment: 0.10 }
```

Geçersiz (invalid) yapılandırma (negatif değerler, `humanThreshold > automationThreshold`, ağırlıkların pozitif bir sayıya eşit olmaması) `initialize()`'da reddedilmeli ve varsayılanlara (defaults) geri dönülerek hata ayıklama (debug) kanalı aracılığıyla raporlanmalıdır — hiçbir zaman barındıran (host) uygulamaya istisna fırlatılmamalıdır (throwing) (§85).

## 10. Android ↔ iOS touch feature compatibility matrix (dokunma özelliği uyumluluk matrisi)

| Özellik (Feature) | Android kaynağı | iOS kaynağı | Denklik (Parity) |
|---|---|---|---|
| position (konum) | `MotionEvent.getX/getY`, `rawX/rawY` | `UITouch.location(in:)` | tam |
| timestamp (zaman damgası) | `eventTime`, `downTime` (ms, uptime) | `UITouch.timestamp` (s, boot) | saniyeye çevrildikten sonra tam |
| historical samples (geçmiş örnekler) | `getHistoricalX/Y/EventTime` — **boşaltılmalıdır (drained)** | `UIEvent.coalescedTouches(for:)` | her ikisi de boşaltılırsa tam |
| pressure (basınç) | `getPressure()` — 0…1, genelde sabit 1.0 | `force` / `maximumPossibleForce` | kısmi — aşağıya bakınız |
| contact area (temas alanı) | `getSize()`, `touchMajor/Minor`, `toolMajor/Minor` | `majorRadius`, `majorRadiusTolerance` | kısmi, farklı birimler |
| orientation (yönelim) | `getOrientation()` | *(yok)* | yalnızca Android, V1'de kullanılmıyor |
| pointer count (işaretçi sayısı) | `getPointerCount()` | `event.allTouches` sayısı | tam |
| tool type (araç türü) | `getToolType()` | `UITouch.type` (`.direct/.pencil/.indirect…`) | yaklaşık eşleştirme |
| tap count (dokunuş sayısı) | bizim tarafımızdan türetilir | `UITouch.tapCount` | denklik için her ikisinde de biz türetiriz |
| accessibility state (erişilebilirlik durumu) | `AccessibilityManager.isTouchExplorationEnabled` + enabled-services taraması | `UIAccessibility.isVoiceOverRunning` / `isSwitchControlRunning` / `isAssistiveTouchRunning` | yaklaşık |
| scroll flag (kaydırma bayrağı) | `InputDevice.SOURCE_CLASS_POINTER` ekseninden `MotionEvent` | `UIScrollView` temsilcisi (delegate) (V1'de bağlı değil) | yalnızca Android |

**Basınç uyarısı (Pressure caveat).** Android, birçok modelde `1.0` sabiti olan, cihaza bağımlı 0…1 arası bir değer raporlar; iOS yalnızca 3D-Touch yetenekli donanımlarda `force` raporlar, aksi takdirde `maximumPossibleForce`'u izleyen bir değer raporlar. Hiçbiri mutlak (absolute) terimlerle platformlar arası karşılaştırılabilir değildir.
Bu nedenle §5.5, basıncı yalnızca *değişkenlik (variability)* (CV, düzlük (flatness)) yoluyla ve yalnızca cihazın değişebileceğini göstermesinden sonra kullanır — asla mutlak büyüklük (absolute magnitude) yoluyla değil.

Özet belgenin §26'sına göre `MotionEvent.FLAG_WINDOW_IS_OBSCURED`'ı, enjekte edilmiş (injected) olay bayraklarını veya herhangi bir "bu sentetik (synthetic) midir" OS ipucunu kasıtlı olarak **kullanmıyoruz**. Böyle güvenilir bir bayrak yoktur ve ona benzeyenler tehdit modelindeki otomasyon çerçeveleri (frameworks) tarafından önemsiz (trivially) bir şekilde atlatılır (bypassed).

İvmeölçer (accelerometer) ve jiroskop (gyroscope) özellikleri (Ek C'deki referans materyalin gösterdiği üzere bilgi vericidir (informative) — gerçek anlamda elde tutulan bir telefon hiçbir zaman mükemmel bir şekilde hareketsiz değildir) **V1 kapsamı dışındadır**: bunlar bir sensör bağımlılığı (dependency) ekler, yorumlamak için elde/düz/yürüyüş bağlamına (context) ihtiyaç duyar ve talep edilen veri envanterinde yer almamışlardır. En yüksek değere sahip V2 adayı olarak buraya kaydedilmiştir.

## 11. Android ↔ iOS cihaz bilgisi (device info) uyumluluk matrisi

| Alan | Android | iOS | Notlar |
|---|---|---|---|
| `platform` | `"android"` | `"ios"` | |
| `manufacturer` | `Build.MANUFACTURER` | `"Apple"` | iOS'te sabit |
| `model` | `Build.MODEL` (`SM-S938B`) | `utsname.machine` (`iPhone17,3`) | Android pazarlamaya dönüktür, iOS dahili bir kimliktir; her ikisi de cihaz kimlikleri (identities) değil, model sınıflarıdır |
| `osVersion` | `Build.VERSION.RELEASE` | `UIDevice.systemVersion` | |
| `appVersion` / `appBuild` | `PackageInfo.versionName` / `longVersionCode` | `CFBundleShortVersionString` / `CFBundleVersion` | |
| `sdkVersion` | SDK sabiti | SDK sabiti | |
| `screenWidth/Height` | `WindowMetrics.bounds` (API 30+) aksi takdirde `DisplayMetrics` | `UIScreen.nativeBounds` | **her ikisinde de piksel** |
| `screenScale` | `density` | `UIScreen.nativeScale` | |
| `screenDensity` | `densityDpi` | türetilmiş `scale × 163` | iOS'te yaklaşık |
| `refreshRate` | `Display.refreshRate` | `UIScreen.maximumFramesPerSecond` | iOS akımı (current) değil, maksimumu raporlar |
| `locale` | `Locale.getDefault().toLanguageTag()` | BCP-47'ye normalize edilmiş `Locale.current.identifier` | `_` → `-` olarak normalize edin |
| `timezone` | `TimeZone.getDefault().id` | `TimeZone.current.identifier` | her ikisinde de IANA |
| `deviceClass` | türetilmiş: `phone/tablet/tv/foldable` | türetilmiş: `phone/pad` | en küçük genişlikten sezgisel (heuristic) |
| `isEmulator` / `isSimulator` | `Build.FINGERPRINT`/`PRODUCT`/`HARDWARE` sezgiselleri | `TARGET_OS_SIMULATOR` + `SIMULATOR_DEVICE_NAME` | yalnızca bağlam (context), hiçbir zaman risk değil |

Hiçbir platformda bunları asla okumayın (§14): IMEI, IMSI, SIM seri, MAC adresi, Wi-Fi SSID, Bluetooth kimlikleri, telefon numarası, kişiler (contacts), pano (clipboard), fotoğraflar, SMS, arama geçmişi (call history), GPS, reklam kimliği (advertising ID), donanım seri (hardware serial), `Settings.Secure.ANDROID_ID`, `identifierForVendor`.
`identifierForVendor`'a açıkça dikkat çekilmiştir, çünkü bir iOS kurulum (installation) kimliği için refleks seçimidir ve **uygulamalar arası, satıcı (vendor) kapsamlı bir cihaz tanımlayıcısıdır (identifier)** — kesinlikle (precisely) §15'in yasakladığı kalıcı cihaz parmak izi davranışıdır. Bunun yerine rastgele bir UUID üretiyoruz.

## 12. Hata Ayıklama (Debug) çıktısı

`DebugSnapshot` (yalnızca debug buildleri; public API buna bağımlı olmamalıdır, §87):

```
classification, automationScore, confidence, gestureCount, totalGesturesObserved,
classificationReason,
signals:    { timing, repetition, trajectory, coordinate, environment } her biri için { value, availability }
subFeatures: kullanılabilirlikleriyle (availability) birlikte sinyal-başına isimlendirilmiş değerler
contextFlags: { isEmulator, accessibilityActive, pressureCapable, areaCapable, areaResolved }
              — bu küme aynı zamanda iletilir (§10) ve `additionalProperties: false` olan bir
                nesneye girer; dolayısıyla buraya `telemetry.schema.json`'a eklemeden bir anahtar
                eklemek her raporu reddettirir. İki portun da bu iki kümenin uyuştuğunu doğrulaması
                gerekir.
config, modelVersion, specVersion
```

## Ek A — denklik test sözleşmesi (parity test contract)

`shared/test-vectors/*.json` (şema: `shared/schemas/test-vector.schema.json`) içindekilerin her biri sentetik bir örneklem akışı (sample stream), bir yapılandırma (config) ve beklentiler (expectations) içerir. Her iki port da şunları yapmalıdır:

1. örnekleri gerçek jest oluşturucuya (gesture builder) ve motora beslemek — salt test için kısayol yolu yok;
2. `expected.classification` ile tam olarak eşleşmek;
3. `expected.signals.*`, `automationScore`, `confidence` ile vektörün kesin (exact) değerleri sabitlediği (pinlediği) durumlarda **±0.001** içinde eşleşmek ve vektörün bir aralık sabitlediği durumlarda `[min, max]` içine düşmek;
4. `expected.availability.*` ile tam olarak eşleşmek.

Vektörler, kesin değerleri yalnızca bu belgenin onları net (unambiguously) olarak belirlediği durumlarda sabitler (pins). Bir değer, yeniden kalibre edilmesi (recalibrated) muhtemel bir sabite bağlıysa, vektör bir **aralığı** ve sınıflandırmayı sabitler, böylece yeniden kalibrasyon her vektörü yeniden üretmeyi gerektirmez.

## Ek B — yanlış-pozitif regresyon takımı (false-positive regression suite)

Bu vektörler KESİNLİKLE `AUTOMATION` üretmemelidir. Bunlardan herhangi birini bozan bir değişiklik, ne kadar gerçek-pozitif (true-positive) tespit (detection) eklediğine bakılmaksızın reddedilir (özet belgenin §48'i, §117'si).

| Vektör | Neden tehlikelidir | Ölçülen skor | Sonuç |
|---|---|---|---|
| `fp-metronomic-human` | sabit (steady) bir tempoda insan — `timing`, kendi başına 0.58'e doygunlaşır | 0.207 | HUMAN |
| `fp-fast-human-tapper` | çok hızlı ritmik dokunuş — klasik otomatik tıklayıcı benzeri | 0.189 | HUMAN |
| `fp-repeated-scrolling` | tekrar eden aynı-yönlü akış (feed) kaydırması — tekrar (replay) geçersiz kılması (override) için en zor düşman | 0.177 | HUMAN |
| `fp-same-button-32x` | bir hedefe 32 dokunuş — baştan sona konum benzerliği ≈ 1.0 | 0.137 | HUMAN |
| `fp-sparse-sampling` | kaydırma başına 3 örnek — `trajectory` güvenli (confident) değil, UNAVAILABLE olmalıdır | 0.054 | HUMAN |
| `fp-no-pressure-device` | hiçbir basıncın raporlanmaması — sinyal mevcut değilmiş gibi puanlanmalıdır | 0.059 | HUMAN |
| `fp-game-player` | hızlı düz flickler (sırçatmalar) — yüksek yol verimliliği (path efficiency) jeste özgüdür | 0.048 | HUMAN |
| `fp-accessibility-user` | yardımcı-servis (assistive-service) tarafından sentezlenmiş dokunuşlar — bir betikten gerçekten (genuinely) ayırt edilemez | 0.305 | UNKNOWN |

Bunların her biri, tek bir sinyalin haklı olarak doygunluğa (saturates) ulaştığı durumlardır, dolayısıyla toplu olarak doğrulama (corroboration) kapısı için test takımıdır (test suite). Ölçülen en kötü insan skoru, 0.30'luk `humanThreshold` ve 0.75'lik `automationThreshold`'a karşı 0.207'dir.

`fp-accessibility-user`, `HUMAN`'a ulaşmayan tek vektördür ve bu ucu ucuna bir kaçırış değil (near-miss), tasarlanan sonuçtur: sentezlenen (synthesized) yardımcı (assistive) girdi bu motor tarafından davranışsal olarak yorumlanamaz, bu nedenle doğru (truthful) cevap `UNKNOWN`'dur. Bu, üç kat korunur — doğrulama (corroboration) kapısı, §7.1 güven sönümlemesi (confidence damping) ve `automationScore`'unu 0.90'a yükseltmek yerine 0.305'te tutan §6.3 erişilebilirlik istisnası. `durationCv`'si 0.0000'dır: §6.3 için farkla en zor düşmandır ve güvende olmasının tek nedeni istisnanın açıkça yazılmış olmasıdır.

### Ölçülen tespit kapsamı (Measured detection coverage)

Aynı motor, aynı sabitler, otomasyon senaryoları (scenarios) üzerinden çalıştırıldı:

| Vektör | Tehdit | Skor | Yakalayan | Sonuç |
|---|---|---|---|---|
| `bot-fixed-taps` | temel otomatik tıklayıcı / `adb shell input tap` | 1.000 | kademeli skor | AUTOMATION |
| `bot-linear-swipes` | betiklenmiş doğrusal sürüklemeler (UIAutomator/XCUITest) | 0.956 | kademeli skor | AUTOMATION |
| `bot-record-replay` | kaydet/oynat (record/replay) araçları | 0.900 | §6.2 replay | AUTOMATION |
| `bot-jittered-taps` | insan-benzeri rastgeleleştirilmiş otomasyon | 0.900 | §6.3 sabit tutma | AUTOMATION |
| `bot-appium-taps` | ayrı UI hedeflerinde Appium/XCUITest takımı | 0.900 | §6.3 sabit tutma | AUTOMATION |

`bot-jittered-taps`, `modelVersion` 1.2.0'a kadar 0.730'da **bilinen bir ıskalamaydı (miss)**. Koordinatları rastgeleleştirir (randomises) ve o kadar iyi uyur (sleeps) ki yalnızca `repetition` doygunluğa ulaşır; 0.730'a inmek için `automationThreshold`'u düşürmek `fp-metronomic-human` ve `fp-fast-human-tapper`'ı sınıra yaklaştıracaktı ki §48 bunu yasaklar. §6.3 onu bir eşiğe dokunmadan yakalar, çünkü hiç rastgeleleştirmediği nicelik basma süresiydi.

`bot-appium-taps`, §6.3'ün kendisi için yazıldığı vektördür ve sabitlenmiş (pinned) olmasının nedeni şudur: `timing` 0.505, `repetition` 0.0, `coordinate` 0.0, `trajectory` UNKNOWN ve `environment` 0.600 okur — bu son değer tek mevcut alt-özelliği olan `areaCv`'nin sınırıdır. `strongSignalCount` **sıfırdır**, yani 0.258'lik bir ham skorda hem kademeli yol hem §6.1 kapısı hâlâ "insan" der. Gelecekteki bir değişiklik bu vektörü kademeli skordan geçirirse, geçersiz kılma test edilmiyor demektir.

`fp-quantized-area-device` ve `fp-single-area-bucket-device`, §5.5 alan korumasının iki yarısını sabitler ve ikisi de aynı ölçülen cihaza göre modellenmiştir. İlki kaba donanımdaki gerçek bir eldir: korumasızken `areaFlat` 0.9'a ulaşır ve `environment`'ı kullanıcının aleyhine 0.45'e sürer; `areaResolved` ile 0.000'dır. İkincisi tek alan kovalı donanımdaki gerçek bir eldir ve yalnızca alandan enjeksiyondan ayırt edilemez: sınırlandırılmamışken 0.950 okur — güçlü bir sinyal, ki §6.1 yalnızca iki tane ister — ve sınır onu 0.600'de tutar.

## Ek C — referans materyali

`threathunterX/gesture-fingerprint` (Apache-2.0, Python) **yalnızca kavramsal (conceptual) referans** olarak incelenmiştir. Hiçbir kod kopyalanmadı, uyarlanmadı (adapted) veya çevrilmedi; bu spesifikasyon ve her iki uygulama da orijinaldir. Yayınladığı ampirik dağılımlar — insan kaydırma-hız (swipe-velocity) dalgalanması ≈ 0.51 iken betiklerde ≈ 0, insan basınç (pressure) CV'si ≈ 0.23 iken betiklerde ≈ 0, insan yol (path) yedekliliği (redundancy) ≈ %4.8, enjekte edilen olaylar için sıfır temas alanı ve resmi (formal) sınıflandırma için ≥ 30 kaydırma / ≥ 50 dokunuş minimumu — yukarıdaki sabitler için kalibrasyon referansları (anchors) olarak kullanılır ve lisanslı materyal olarak değil, dokunma (touch) davranışıyla ilgili gerçekler olarak alıntılanır (cited). Herhangi bir kodun herhangi bir zamanda dahil (incorporated) edilmesi durumunda Apache-2.0 şartları bu projenin Apache-2.0 lisansı ile uyumludur, bu durumda `NOTICE` atıfı (attribution) gerekecektir.

Kural-tabanlı (rule-based) çok-boyutlu çapraz-doğrulama yaklaşımı (cross-validation approach), §6.1'deki doğrulama (corroboration) kapısını bağımsız olarak doğrular; cihaza özgü kalibrasyon (device-specific calibration) gerekliliği, bu belgenin başındaki kalibrasyon uyarısını (caveat) bağımsız olarak doğrular.
