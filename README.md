# FeeScreenRec

Ücretsiz, filigransız, süre sınırsız: kaydet ve aynı yerde düzenle.

Ekranını, bilgisayar sesini ve istersen mikrofonunu tek bir MP4'e kaydet. Sonra aynı uygulamada kırp, birleştir, bulanıklaştır, metin ve ok ekle, tıklamalara otomatik zoom uygula ya da GIF'e çevir.

Windows için ekran ve ses kaydedici. Ekranı, bilgisayardan çıkan sesi (sistem sesi) ve isteğe bağlı mikrofonu aynı anda kaydeder; isteğe bağlı olarak web kamerası görüntüsü ve ekran üzerine çizim ekler. Çıktı tek bir MP4 dosyasıdır.

## İçindekiler

- [Kurulum (son kullanıcı)](#kurulum-son-kullanıcı)
- [Hızlı başlangıç](#hızlı-başlangıç)
- [Ana pencere ve sekmeler](#ana-pencere-ve-sekmeler)
- [Kayıt alanı: ekran, bölge, pencere](#kayıt-alanı-ekran-bölge-pencere)
- [Ses](#ses)
- [Kalite ve dosya boyutu](#kalite-ve-dosya-boyutu)
- [Kısayollar](#kısayollar)
- [Çizim, metin, tıklama halkası ve imleç](#çizim-metin-tıklama-halkası-ve-imleç)
- [Web kamerası](#web-kamerası)
- [Zamanlanmış kayıt](#zamanlanmış-kayıt)
- [Kayıt kırpma ve birleştirme](#kayıt-kırpma-ve-birleştirme)
- [Kaydı paylaşma](#kaydı-paylaşma)
- [Google Drive](#google-drive)
- [Sistem tepsisi](#sistem-tepsisi)
- [Dil](#dil)
- [Güncelleme](#güncelleme)
- [Geliştirici: çalıştırma ve paketleme](#geliştirici-çalıştırma-ve-paketleme)
- [Sınırlar ve bilinenler](#sınırlar-ve-bilinenler)
- [Teşekkür](#teşekkür)

## Kurulum (son kullanıcı)

1. [Releases](https://github.com/SHapeloglu/FeeScreenRec/releases) sayfasından en son `FeeScreenRec-Setup-<sürüm>.exe` dosyasını indirin.
2. Dosyayı çalıştırın ve kurulum sihirbazını izleyin. Kurulum kullanıcı klasörüne yapılır; yönetici izni gerekmez.
3. Kurulum dosyası imzasızdır; Windows SmartScreen uyarısı çıkabilir. "Ek bilgi" → "Yine de çalıştır" ile devam edebilirsiniz.

Kaldırmak için Windows Ayarlar → Uygulamalar bölümünden FeeScreenRec'i seçin.

## Hızlı başlangıç

1. Uygulamayı açın. Ekran ve alanı seçin (varsayılan: tam ekran).
2. **Kayıt** sekmesinde FPS ve kaliteyi ayarlayın; **Klasör** kayıtların yazılacağı yeri gösterir.
3. **● Kaydı Başlat (F9)** düğmesine basın veya F9 tuşuna basın.
4. Bitirmek için aynı düğmeye ya da F9'a tekrar basın. Dosya seçili klasöre yazılır.
5. **📂 Gezgin'de göster** ile dosyayı bulun, **✂ Kırp...** ile düzenleyin.

Kayıt dosyası `kayit_` ile başlar ve tarih-saat bilgisi içerir.

## Ana pencere ve sekmeler

Pencerenin üst kısmında her zaman görünenler: büyük kayıt süresi (kayıtta kırmızı, duraklatınca turuncu), durum satırı ve düğmeler (**Kaydı Başlat**, **Duraklat**, **Kırp...**, **Gezgin'de göster**, **📷 Görüntü**).

Ayarlar sekmelerde toplanmıştır:

| Sekme | İçerik |
|---|---|
| **Kayıt** | Ekran, alan (bölge/tam ekran/pencere), FPS, kalite, klasör, 3 sn geri sayım, kayıt çerçevesi ve kontrol çubuğu |
| **Ses** | Sistem sesi ve mikrofon: açma/kapama, canlı seviye, kazanç, karışık ses izi |
| **Kamera** | Web kamerası seçimi, konum, boyut, şekil |
| **Çizim ve fare** | Çizim aracı, renk, metin boyutu, çizgi kalınlığı, tıklama halkası, imleç, kısayol tuşları |
| **Zamanlama** | Belirli saatte otomatik başlatma |
| **Paylaşım** | Google Drive'a yükleme |
| **Kayıtlar** | Son kayıtlar ve ekran görüntüleri: aç, klasörde göster, kırp, otomatik zoom, sil |
| **Kısayollar** | Genel kısayolları değiştirme |
| **Yardım** | Bu uygulamadaki özelliklerin kısa kullanım kılavuzu |

Alt satırda **Dil** seçici bulunur.

## Kayıt alanı: ekran, bölge, pencere

- **Ekran:** Birden çok monitör varsa listeden seçin.
- **Tam ekran:** Seçili monitörün tamamı kaydedilir (varsayılan).
- **Bölge seç:** Monitörün üstünde fareyle bir alan çizersiniz (en az 50×50 piksel); yalnızca o alan kaydedilir.
- **Pencere:** Açık bir uygulama penceresini seçersiniz; kayıt yalnızca o pencerenin alanını alır. Liste **Yenile** ile güncellenir. Kendi uygulamanızın penceresi listede görünmez.

### Pencere yakalama hakkında

Pencere, Windows'un `PrintWindow` API'siyle alınır. Bu sayede pencerenin üstündeki diğer pencereler **kayda girmez**; pencere başka pencerelerin arkasında olsa da içeriği kaydedilir.

Sınırlar:
- Pencere kayıt sırasında taşınabilir; kayıt pencerenin içeriğini takip eder.
- Pencere boyutu kayıt sırasında değişirse kayıt boyutu sabit kalır; boyutu kayıt öncesi ayarlayın.
- Simge durumuna küçültülmüş pencereler listelenmez.
- Bazı uygulamalar (oyunlar ve doğrudan GPU'ya çizen uygulamalar) `PrintWindow` ile boş görüntü verebilir. Bu durumda görüntü siyah ya da boş olabilir; o durumda **Bölge seç** veya **Tam ekran** kullanın.

## Ses

**Ses** sekmesinde iki kaynak vardır: **Sistem sesi (hoparlör)** ve **Mikrofon**. Her biri için:
- Onay kutusu: kaynağı açar/kapatır.
- Seviye çubuğu: sesin canlı seviyesini gösterir.
- Kazanç kaydırıcısı: 0–200% arasında ses düzeyini ayarlar. Kayıt sırasında da değiştirebilirsiniz.

Sistem sesi, hoparlörden çıkan sesi (YouTube, oyun, toplantı) ek bir sanal ses kartı olmadan alır.

### Karışık ses izi

Sistem sesi ve mikrofon birlikte açıksa kayıtta üç ses izi oluşur:

1. **Karışık** (varsayılan): İki kaynağın birleşimi. Yalnızca bir ses izini çalan oynatıcılarda bile hem video sesini hem sesinizi birlikte duyarsınız.
2. **Sistem**: Yalnızca sistem sesi.
3. **Mikrofon**: Yalnızca mikrofon.

Ayrı izler, kayıt sonrasında yalnızca bir kaynağı kullanmak ya da birinin sesini sonradan ayarlamak içindir. **Karışık ses izi** kutusunu kapatırsanız karışık iz kaydedilmez ve dosya biraz küçülür.

## Kalite ve dosya boyutu

**Kayıt** sekmesindeki **Kalite** listesinden bir profil seçin:

- **Yüksek:** En iyi görüntü, en büyük dosya. Ses 256 kbps.
- **Standart (varsayılan):** Dengeli. Ses 192 kbps.
- **Küçük:** Daha küçük dosya; metin ve arayüz genelde okunur kalır. Ses 128 kbps.

Kırpma penceresindeki **Küçük boyut** kutusu, düzenlenmiş kaydı küçük profille yeniden kodlar.

Not: Boyut farkı içeriğe bağlıdır. Sabit bir test kaynağında Küçük profil, Standart'a göre yaklaşık %39 daha küçük çıktı.

Kodlayıcı seçimi otomatiktir: NVIDIA (NVENC), AMD (AMF) ve Intel (QSV) donanım kodlayıcıları sırayla denenir, çalışan ilk kodlayıcı kullanılır; hiçbiri yoksa CPU (libx264) kullanılır. Hangisinin kullanıldığı durum satırında yazar.

## Kısayollar

Genel kısayollar **Kısayollar** sekmesinden değiştirilebilir: işlemin yanındaki **Değiştir** düğmesine basıp yeni tuş kombinasyonunu girin (Esc iptal eder). Değişiklik hemen kaydedilir; **Varsayılana dön** ile geri alabilirsiniz. Harf ve rakamlar için Ctrl veya Alt gerekir; çakışan ya da başka bir uygulama tarafından kullanılan kısayollar reddedilir.

Aşağıdaki tablo varsayılan kısayolları gösterir:

**Genel (uygulama odakta olmasa da çalışır):**

| Tuş | İşlev |
|---|---|
| **F9** | Kaydı başlat / durdur |
| **F10** | Duraklat / devam. Duraklatılan süre kayda girmez |
| **Ctrl+Alt+D** | Çizim modunu aç / kapat |
| **Ctrl+Alt+X** | Tüm çizimleri temizle |
| **Ctrl+Alt+S** | Ekran görüntüsü al (PNG + panoya kopyala) |

**Çizim modundayken:**

| Tuş | İşlev |
|---|---|
| **1 – 5** | Renk: Kırmızı, Sarı, Yeşil, Mavi, Beyaz |
| **P / A / R / T** | Serbest çizgi / ok / dikdörtgen / metin |
| **[** ve **]** | Metin boyutunu küçült / büyüt |
| **Ctrl+Z** | Son çizimi geri al |
| **Sağ tık** | Tüm çizimleri temizle |
| **Esc** | Çizim modundan çık (kayıt devam eder) |

**Metin kutusu açıkken:** Enter kaydeder, Esc iptal eder.

**Kısayol tuşları seçeneği:** Açıksa Ctrl, Alt veya Win ile basılan tuşlar (ör. `Ctrl+S`, `Ctrl+Shift+Z`) ile Enter, Esc, Tab, Backspace, boşluk, ok tuşları ve F1–F12 ekranın alt ortasında kısa süre rozet olarak görünür.

**Gizlilik:** Düz harf ve rakamlar (yazdığınız metin) ve Shift ile yazılan harfler **kayda girmez**. Parolanızı yazdığınızda videoda görünmez. Yine de kısayol olarak kullandığınız tuşlar (ör. Ctrl+V) görünür.

## Çizim, metin, tıklama halkası ve imleç

### Çizim

Kayıt sürerken **Ctrl+Alt+D** tuşuna veya **🖍 Çiz** düğmesine basarak çizim modunu açın. Çizimi fareyle yaparsınız:

- **P** serbest çizgi, **A** ok, **R** dikdörtgen: Ok ve dikdörtgen için başlangıç noktasından sürükleyip bırakın.
- **Renk**: 1–5 tuşlarıyla ya da ana pencerede **Renk** listesinden seçin.
- **Çizgi**: İnce (2 px), Orta (4 px) veya Kalın (8 px). Seçim sonra çizilen şekillere uygulanır.
- **Ctrl+Z**: son çizimi geri alır. **Sağ tık** tüm çizimleri temizler. **Ctrl+Alt+X** de tüm çizimleri siler.
- **Esc** veya **Ctrl+Alt+D** çizim modunu kapatır; kayıt devam eder.

### Araç çubuğu

Çizim modu açılınca kayıt alanının üstünde küçük bir araç çubuğu çıkar; kayda girmez ve tıklanınca klavye odağını çalmaz, yani kısayollar çalışmaya devam eder. Soldan sağa:

- **Araçlar:** ✎ serbest (P), ➚ ok (A), ▭ dikdörtgen (R), T metin (T)
- **Renkler:** beş renk (1–5)
- **Çizgi kalınlığı:** ince, orta, kalın
- **Metin boyutu:** üç boy **A**
- **↶** geri al, **Temizle**, **✕** çizim modunu kapat

Seçili olanlar vurgulanır. Çubuğu soldaki **⠿** tutamacından sürükleyerek taşıyabilirsiniz.

Her çizim, çizildiği andaki rengiyle kaydedilir; renk sonradan değişirse önceki çizimler etkilenmez.

### Metin

Metin eklemek için:

1. **T** tuşuyla metin aracını seçin.
2. Tuvalde metnin başlayacağı yere tıklayın. Bir kutu açılır.
3. Metni yazın. **Enter** kaydeder, **Esc** iptal eder.

Metnin boyutu **[** ve **]** tuşlarıyla ya da ana pencerede **Metin** listesinden (Küçük / Orta / Büyük) seçilir. Türkçe karakterler desteklenir; metin siyah kenarlıkla çizilir.

### Tıklama halkası

**Tıklama halkası** açıksa fareye tıkladığınızda sarı bir halka büyüyüp yaklaşık yarım saniyede kaybolur. Bu, izleyicinin nereye tıkladığınızı görmesini sağlar. Kapalıysa tıklamalar görünmez.

### İmleç

Ekran yakalama Windows'un fare imlecini almaz. **İmleç** açıksa fare konumu kayıtta küçük beyaz bir nokta olarak çizilir. Kapalıysa kayıtta imleç görünmez.

**İmleç vurgu halkası** (Çizim ve fare sekmesi) açıksa imlecin etrafına sarı bir halka çizilir; izleyicinin imleci kolayca bulmasını sağlar. Varsayılan olarak kapalıdır.

## Web kamerası

**Kamera** sekmesinde **Web kamerası** listesinden Kamera 0, 1 veya 2'yi seçerseniz kamera görüntüsü ekran kaydının üstüne bir pencere olarak eklenir.

- **Konum:** Sağ alt (varsayılan), Sağ üst, Sol alt, Sol üst.
- **Boyut:** Küçük (ekran genişliğinin 1/6'sı), Orta (1/4, varsayılan), Büyük (1/3).
- **Şekil:** Dikdörtgen (varsayılan) veya Yuvarlak (kare kırpılıp daire içine alınır).

Ayarlar kayda başlarken uygulanır; kayıt sırasında değiştirmek için durdurup yeniden başlatın. Duraklatma kamerayı da duraklatır.

Kamera açılamazsa (genellikle başka bir uygulama kullanıyorsa ya da numara yanlışsa) kayıt başlamaz ve bir hata gösterilir. Doğru kamera numarasını deneyerek bulabilirsiniz.

## Zamanlanmış kayıt

**Zamanlama** sekmesinde:

1. **Başlangıç (saat:dakika)** alanına `14:30` gibi bir saat yazın.
2. **Süre (dk)** alanına kaç dakika kaydedeceğinizi yazın (1–1440).
3. **Zamanla**'ya basın. Durum satırında planlanan başlangıç görünür.

Kayıt o saatte kendiliğinden başlar ve süre dolunca durup dosyayı kaydeder.

- Saat geçmişse zamanlama ertesi güne kurulur.
- **Zamanlamayı iptal** bekleyen başlangıcı kaldırır. Zaten başlamış bir kaydı durdurmaz; onu F9 ile durdurun.
- Bir kayıt zaten sürüyorsa zamanlanan başlangıç atlanır.
- Uygulama açık kalmalıdır. Pencereyi kapatmak uygulamayı tepsiye gizler ve zamanlama çalışmaya devam eder; uygulama tamamen kapatılırsa zamanlama iptal olur. Bilgisayar o saatte açık olmalıdır.

## Kayıt kırpma ve birleştirme

Kayıt bittikten sonra **✂ Kırp...** düğmesiyle açılan pencere bir düzenleyicidir. Kayıt sürerken kullanılamaz.

1. **Kaynak ekle...** ile bir veya birden çok MP4 seçin. Kaynağın süresi üstte yazar.
2. **Başlangıç** ve **Bitiş** alanlarına `12.5` (saniye) ya da `01:23` (dakika:saniye) gibi değerler yazın, **Parça ekle**'ye basın.
3. Aynı kaynaktan birkaç parça ekleyerek bölümler kesebilir, farklı kaynaklardan parça ekleyerek birleştirebilirsiniz. Listedeki sıra çıktıdaki sıradır; **Yukarı**, **Aşağı**, **Sil** ve **Temizle** ile düzenleyin.
4. **Kaydet (birleştir)** tek bir dosya üretir. Dosya, ilk parçanın kaynak dosyasının yanına `<ad>_duzenlenmis.mp4` olarak kaydedilir. Orijinal dosya değişmez.
5. **Küçük boyut** işaretliyse çıktı küçük kalite profiliyle yeniden kodlanır.
6. **GIF olarak kaydet** parçaları (parça yoksa seçili kaynağın tamamını) sessiz bir GIF'e çevirir: en fazla 800 px genişlik, saniyede 12 kare, `<ad>_duzenlenmis.gif`. GIF'ler büyük olur; birkaç saniyelik kısa parçalar için uygundur.

### Efektler

**Efektler** bölümünde, çıktının zamanına göre (saniye) efekt eklenir. Efektler kaydedilen dosyaya ve GIF'e uygulanır.

- **Bulanıklaştır:** Hassas bilgiyi gizlemek için bir alanı bulanıklaştırır. `x`, `y`, `w`, `h` çıktı karesinin pikselleridir.
- **Metin:** Belirtilen konuma açıklama yazısı ekler. Konum (`x`, `y`) ve **Boyut** (piksel) ile belirlenir.
- **Ok:** Başlangıç (`x`, `y`) noktasından uç (**Ok ucu x / y**) noktasına kırmızı bir ok çizer.
- **Önizleme (fareyle seç):** Çıktının ilk karesini açar. Fareyle sürükleyerek bulanıklaştırma alanını, metin konumunu ya da oku seçersiniz; koordinatlar otomatik doldurulur.

Başlangıç ve bitiş saniye cinsinden çıktı zamanıdır. Listeden seçip **Sil** ile kaldırabilirsiniz.

## Ekran görüntüsü

**📷 Görüntü** düğmesi ya da **Ctrl+Alt+S**, kayıt alanının (bölge, pencere veya ekran) PNG görüntüsünü kayıt klasörüne `ekran_<tarih>_<saat>.png` olarak kaydeder ve panoya kopyalar. Kayıt sürerken alınırsa ekrandaki çizimler de görüntüye eklenir.

## Kayıt çerçevesi ve kontrol çubuğu

**Kayıt** sekmesindeki **Kayıt sırasında çerçeve ve kontrol çubuğu göster** açıksa (varsayılan), kayıt sürerken:

- Bölge ya da pencere kaydında kaydedilen alanın çevresinde ince kırmızı bir çerçeve görünür (tam ekranda çerçeve çizilmez).
- Süreyi gösteren küçük bir çubuk çıkar: **❚❚ / ▶** duraklat/devam, **■** durdur, **🖍** çizim modu, **📷** ekran görüntüsü. Çubuk soldaki **⠿** tutamacından sürüklenir.

Çerçeve ve çubuk kayda girmez ve tıklanınca klavye odağını almaz.

## Kayıtlar sekmesi

Kayıt klasöründeki kayıtlar (`kayit_...`), ekran görüntüleri (`ekran_...`) ve bunlardan üretilen dosyalar en yenisi üstte listelenir. Bir dosya seçip **Aç** (çift tık da açar), **Klasörde göster**, **Kırp...**, **🔍 Otomatik zoom** veya **Sil** kullanın. **Sil**, dosyayı Geri Dönüşüm Kutusu'na taşır; kalıcı silmez.

## Otomatik zoom

Kayıt sırasında yapılan tıklamalar saklanır. **Kayıtlar** sekmesinde bir kayıt seçip **🔍 Otomatik zoom**'a basınca `<ad>_zoom.mp4` adlı bir kopya üretilir:

- Her tıklamadan hemen önce tıklanan noktaya yumuşakça 1,8 kat yakınlaşır, yaklaşık 1,5 saniye sonra geri uzaklaşır.
- Art arda tıklamalarda görüntü tıklanan yerler arasında kayar.
- Ses izleri aynen korunur, orijinal dosya değişmez. İşlem arka planda yapılır; ilerleme durum satırında görünür.

Çizim modundaki ve kontrol çubuğundaki tıklamalar yakınlaştırmaz. Tıklama bilgisi 1.7.0 ve sonrasında yapılan kayıtlarda vardır. Kırpılmış veya birleştirilmiş dosyalarda da bu bilgi korunur, bu yüzden otomatik zoom onlarda da çalışır. Bilgi, uygulamanın veritabanında dosya yoluna göre tutulur; dosyayı başka klasöre taşırsanız zoom için kullanılamaz.

## Geri sayım

**Kayıt** sekmesindeki **Başlamadan önce 3 sn geri say** açıksa (varsayılan), kayıt başlatılınca ekranın ortasında 3-2-1 sayılır. Geri sayım kayda girmez. Sayım sırasında başlat/durdur kısayoluna (varsayılan F9) yeniden basmak iptal eder. Zamanlanmış kayıtlar geri saymadan başlar.

## Kaydı paylaşma

**📂 Gezgin'de göster** düğmesi son kaydı Dosya Gezgini'nde seçili olarak açar; dosyayı doğrudan e-postaya, sohbete ya da sürücünüze sürükleyebilirsiniz. Bu düğme hiçbir yere yükleme yapmaz.

## Google Drive

**Paylaşım** sekmesindeki **☁ Drive'a yükle** düğmesi son kaydı kendi Google Drive'ınıza yükler ve bağlantıyı **yalnızca girdiğiniz Google hesaplarına** açar. Bağlantı herkese açık olmaz.

- İlk kullanımda tarayıcıda Google girişi açılır. İzin yalnızca uygulamanın yüklediği dosyalara erişim verir (`drive.file`).
- Yüklenen bağlantı panoya kopyalanır.
- Oturum bilgisi `%LOCALAPPDATA%\EkranSesKaydedici\drive_token.json` dosyasında tutulur. Bu dosyayı kimseyle paylaşmayın.
- Geliştirici için: Google Cloud'da bir **Masaüstü uygulaması** OAuth istemcisi oluşturup kimliği ve sırrı `GOOGLE_CLIENT_ID` ve `GOOGLE_CLIENT_SECRET` sabitlerine yazın. Bu sabitler boşken düğme yalnızca bilgi mesajı verir.

## Sistem tepsisi

Pencereyi kapatmak uygulamayı kapatmaz; pencere sistem tepsisine gizlenir ve kayıt sürer. Tepsi ikonu boşta **mavi**, kayıt sırasında **kırmızı** olur.

Tepsi ikonuna sağ tıklayarak **Göster**, **Başlat / Durdur (F9)**, **Duraklat / Devam (F10)** ve **Çıkış** komutlarına ulaşabilirsiniz. Uygulamayı tamamen kapatmak için **Çıkış**'ı seçin; kayıt varsa önce durdurulup kaydedilir.

## Dil

Varsayılan dil Türkçedir. Alt satırdaki **Dil** listesinden İngilizce seçebilirsiniz; değişiklik uygulamayı yeniden açtığınızda geçerli olur.

- Çeviriler `lang\<kod>.json` dosyalarındadır (ör. `lang\en.json`). Uygulama açılışta bunları `%LOCALAPPDATA%\EkranSesKaydedici\app.db` (SQLite) veritabanına yazar ve dil seçimini de orada saklar.
- Yeni dil eklemek için `lang\<kod>.json` dosyasını aynı anahtarlarla çevirin ve `SUPPORTED_LANGS` listesine ekleyin.
- Görünen metinlerin tamamı (sekmeler, Yardım dahil) çevrilmiştir. Kayıt kalitesi, renk ve kalınlık seçeneklerinin iç değerleri Türkçe kalır; yalnızca gösterilen etiketler çevrilir.

## Güncelleme

Uygulama açılışta yeni sürüm arar. Yeni sürüm varsa size sorar; onaylarsanız kurulum dosyasını indirir, SHA-256 özetini doğrular, kurulumu çalıştırır ve uygulamayı günceller. Kayıt sürerken soru sorulmaz. Özet tutmazsa kurulum iptal edilir.

## Geliştirici: çalıştırma ve paketleme

### Kaynaktan çalıştırma

Python 3.10+ kurun (python.org; "Add python.exe to PATH" seçeneğini işaretleyin), ardından proje klasöründe:

```powershell
pip install -r requirements.txt
python screen_recorder.py
```

`imageio-ffmpeg` ffmpeg'i otomatik getirir; ayrıca ffmpeg kurmanız gerekmez.

### Kurulum dosyası üretme

1. [Inno Setup 6](https://jrsoftware.org/isinfo.php) kurun.
2. Proje klasöründe çalıştırın:

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

Betik uygulamayı tek klasör olarak derler (`dist\screen_recorder\`; hızlı açılır), kullanılmayan büyük dosyaları (Drive v3 dışındaki Google API tanımları, OpenCV'nin ffmpeg eklentisi) çıkarır, kurulum dosyasını üretir (`dist\FeeScreenRec-Setup-<sürüm>.exe`) ve SHA-256 özetini `.sha256` dosyasına yazar. Sürüm numarası `screen_recorder.py` içindeki `APP_VERSION` sabitinden gelir.

- `SIGN_CMD` ortam değişkeni verilirse EXE ve kurulum dosyası imzalanır (ayrıntı `build.ps1` başındadır).
- `UPDATE_BASE_URL` verilirse güncelleme bilgi dosyası (`latest.json`) üretilir.

### Sürüm bilgi dosyası

`latest.json` şu alanları içerir: `version`, `url` (https), `sha256`. Uygulama bu dosyayı `UPDATE_MANIFEST_URL` adresinden okur.

### Yalnızca EXE (kurulum olmadan)

```powershell
pip install pyinstaller
pyinstaller --onedir --windowed --name screen_recorder --add-data "lang;lang" --add-data "assets;assets" --icon assets\icon.ico screen_recorder.py
```

`--add-data` bayrakları çeviri dosyalarını ve ikonu pakete ekler; bunlar olmadan İngilizce dil seçeneği çalışmaz. Uygulama `dist\screen_recorder\screen_recorder.exe` ile açılır; klasörün tamamı birlikte taşınmalıdır. `build.ps1` ile derlenen kurulum dosyası yaklaşık 75 MB'tır (ffmpeg ve OpenCV dahil).

## Sınırlar ve bilinenler

- `pyaudiowpatch` bazı çok yeni Python sürümleri için wheel yayınlamayabilir. Kurulum hata verirse Python 3.12 kullanın.
- Kayıt sırasında ses cihazını değiştirirseniz (ör. kulaklık takmak) o oturumda ses kaynağı eski cihazda kalabilir; yeni bir kayıt başlatmanız yeterlidir.
- Pencere yakalama bazı uygulamalarda boş görüntü verebilir (bkz. yukarıdaki bölüm).
- Kurulum dosyası imzasızdır.
- Uygulamanın iç dosya adları (`screen_recorder.exe`, `%LOCALAPPDATA%\EkranSesKaydedici`) önceki sürümlerle uyum için değiştirilmedi; yalnızca görünen ad FeeScreenRec oldu.

## Lisans

FeeScreenRec özgür yazılımdır ve [GNU GPL sürüm 3](LICENSE) ile lisanslanmıştır. Kullanabilir, inceleyebilir, değiştirebilir ve paylaşabilirsiniz; dağıttığınız değiştirilmiş sürümler de aynı lisansla ve kaynak koduyla paylaşılmalıdır. Program hiçbir garanti vermeden sunulur. Pakette yer alan bileşenler ve lisansları: [THIRD_PARTY.md](THIRD_PARTY.md).

## Teşekkür

Duraklat/devam, bölge seçimi ve genel kısayol fikirleri [MusaibShaikh/Screen-Recorder](https://github.com/MusaibShaikh/Screen-Recorder) (MIT lisanslı) projesinden esinlenmiştir. Kod bu projeden kopyalanmadı; kendi uygulamamıza göre yeniden yazıldı.
