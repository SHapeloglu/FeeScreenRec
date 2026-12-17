# Ekran + Ses Kaydedici (Windows)

Ekranı, bilgisayardan çıkan sesi (sistem sesi) ve isteğe bağlı mikrofonu aynı anda kaydeden küçük bir masaüstü uygulaması. Çıktı tek bir MP4 dosyasıdır.

## Kurulum

1. Python 3.10+ yükleyin (python.org). Kurulumda "Add python.exe to PATH" seçeneğini işaretleyin.
2. Proje klasöründe PowerShell açıp bağımlılıkları kurun:

```powershell
pip install -r requirements.txt
```

`imageio-ffmpeg` ffmpeg'i otomatik getirdiği için ayrıca ffmpeg kurmanız gerekmez.

## Çalıştırma

```powershell
python screen_recorder.py
```

- **Ekran**: Birden fazla monitörünüz varsa listeden seçin.
- **FPS**: 15 / 24 / 30 / 60.
- **Sistem sesini kaydet**: Hoparlörden çıkan sesi (YouTube, oyun, toplantı sesi vb.) kaydeder. Ek bir sanal ses kartı gerekmez.
- **Mikrofonu kaydet**: Varsayılan mikrofonu kaydeder.
- **Kaydı Başlat / Durdur**: Kayıt bittiğinde dosya seçilen klasöre `kayit_YYYYAAGG_SSDDSS.mp4` adıyla yazılır.

## Kısayollar ve özellikler

- **F9**: Kaydı başlatır / durdurur (uygulama odakta olmasa da çalışır).
- **F10**: Duraklatır / devam ettirir. Duraklatılan süre kayda girmez.
- **Bölge seç**: Seçilen monitörün üstünde fareyle bir alan çizersiniz; sadece o alan kaydedilir. **Tam ekran** ile geri dönebilirsiniz. Kaydı Esc ile iptal edebilirsiniz.

## Dil

Varsayılan dil Türkçedir. Ana penceredeki **Dil** listesinden İngilizce'yi seçebilirsiniz; değişiklik uygulamayı yeniden açtığınızda uygulanır.

- Çeviriler `lang\<kod>.json` dosyalarındadır (ör. `lang\en.json`). Uygulama açılışta bunları `%LOCALAPPDATA%\EkranSesKaydedici\app.db` (SQLite) veritabanına yazar ve dil seçimini de orada saklar.
- Yeni bir dil eklemek için `lang\<kod>.json` dosyasını aynı anahtarlarla çevirip `SUPPORTED_LANGS` listesine dili ekleyin.
- Ana pencere, kırpma penceresi, pencere seçimi, çizim ipuçları, durum mesajları, uyarı kutuları ve tepsi menüsü çevrilmiştir.
- Kayıt kalitesi, renk ve kalınlık listeleri gibi iç değerler Türkçe kalır; yalnızca gösterilen etiketler çevrilir.

## Kalite ve dosya boyutu

Ana penceredeki **Kalite** listesinden bir profil seçin:

- **Yüksek:** En iyi görüntü, en büyük dosya. Ses 256 kbps.
- **Standart (varsayılan):** Dengeli. Ses 192 kbps.
- **Küçük:** Daha küçük dosya; metin ve arayüz genelde okunur kalır. Ses 128 kbps.

**Karışık ses izi** kutusunu kapatırsanız, ilk ses izi (tüm seslerin karışımı) kaydedilmez; yalnızca sistem ve mikrofon izleri kalır. Bu, ses boyutunu yaklaşık üçte bir azaltır.

Kırpma penceresindeki **Küçük boyut** kutusu, düzenlenmiş kaydı küçük profille yeniden kodlar.

Not: Boyut farkı içeriğe bağlıdır. Sabit bir test kaynağında Küçük, Standart'a göre yaklaşık %39 daha küçük çıktı.

## Pencere yakalama

**Pencere** düğmesiyle açık bir uygulama penceresini seçebilirsiniz; kayıt yalnızca o pencerenin alanını alır. Liste **Yenile** ile güncellenir; kendi uygulamanın penceresi listede görünmez.

Pencere, Windows'un `PrintWindow` API'si ile alınır: pencerenin üstündeki diğer pencereler **kayda girmez**; pencere başka pencerelerin arkasında olsa da içeriği kaydedilir.

Sınırlar:
- Pencere kayıt sırasında taşınabilir; kayıt, pencerenin içeriğini takip eder. Ancak pencere boyutu kayıt sırasında değişirse kayıt boyutu sabit kalır; boyutu kayıt öncesi ayarlayın.
- Simge durumuna küçültülmüş pencereler listelenmez.
- Bazı uygulamalar (ör. oyunlar, doğrudan GPU'ya çizen uygulamalar) `PrintWindow` ile boş görüntü verebilir. Bu durumda kayıt otomatik olarak ekran yakalamaya döner; o zaman üstteki pencereler görünür.

## Google Drive'a yükleme (yalnızca seçilen kişiler)

**☁ Drive'a yükle** düğmesi son kaydı kendi Google Drive'ınıza yükler ve bağlantıyı yalnızca girdiğiniz Google hesaplarına açar. Bağlantı herkese açık olmaz.

- İlk kullanımda tarayıcıda Google girişi açılır; izin, yalnızca uygulamanın yüklediği dosyalara erişim verir (`drive.file`).
- Oturum bilgisi `%LOCALAPPDATA%\EkranSesKaydedici\drive_token.json` dosyasında tutulur. Bu dosyayı kimseyle paylaşmayın.
- Geliştirici için: Google Cloud'da bir **Masaüstü uygulaması** OAuth istemcisi oluşturup kimliği `GOOGLE_CLIENT_ID` ve `GOOGLE_CLIENT_SECRET` sabitlerine yazın. Boşken düğme yalnızca bilgi mesajı verir.

## Kaydı paylaşma (Dosya Gezgini)

Son kaydı **📂 Gezgin'de göster** düğmesiyle Dosya Gezgini'nde açabilirsiniz; dosya seçili gelir ve doğrudan e-postaya, sohbete ya da sürücünüze sürükleyebilirsiniz. Bu düğme hiçbir yere yükleme yapmaz; dosya yalnızca bilgisayarınızda kalır.

## Güncelleme

Uygulama, `UPDATE_MANIFEST_URL` adresi tanımlıysa açılışta yeni sürüm arar. Yeni sürüm varsa size sorar; onaylarsanız kurulum dosyasını indirir, SHA-256 özetini doğrular ve kurulumu çalıştırıp uygulamayı günceller. Kayıt sürerken soru sorulmaz. Özet tutmazsa kurulum iptal edilir.

Sürüm bilgi dosyası (`latest.json`) şu biçimdedir: `version`, `url` (https), `sha256`. `build.ps1`, `UPDATE_BASE_URL` ortam değişkeni verilirse bu dosyayı üretir.

## Kurulum dosyası oluşturma (geliştirici)

Sürüm numarası `screen_recorder.py` içindeki `APP_VERSION` sabitinden gelir. Kurulum dosyası için:

1. [Inno Setup 6](https://jrsoftware.org/isinfo.php) kurun.
2. Proje klasöründe `build.ps1` çalıştırın. Betik EXE'yi derler, `dist\EkranSesKaydedici-Setup-<sürüm>.exe` kurulum dosyasını üretir ve SHA-256 özetini `.sha256` dosyasına yazar.
3. İmzalamak için `SIGN_CMD` ortam değişkenine imzalama komutunu verin (ayrıntı `build.ps1` başındadır).

## Zamanlanmış kayıt

Ana penceredeki **Zamanlı başlangıç (SS:DD)** alanına saati (ör. `14:30`) ve **Süre (dk)** alanına dakikayı yazıp **Zamanla**'ya basın. Kayıt o saatte kendiliğinden başlar ve süre dolunca durup dosyayı kaydeder.

- Saat geçmişse zamanlama ertesi güne kurulur.
- **Zamanlamayı iptal** bekleyen başlangıcı kaldırır. Zaten başlamış bir kayıt iptal edilmez, devam eder.
- Uygulama ve bilgisayar o saatte açık olmalıdır. Uygulama simge durumundayken de çalışır, ama kapatılmış olursa zamanlama da kalkar.
- Zamanlı kaydı elle durdurursanız, otomatik durdurma iptal olur.

## Kayıt düzenleme (kırpma, çoklu kesim, birleştirme)

"Kayıt Kırp" penceresi artık bir düzenleyici:

1. **Kaynak ekle...** ile bir veya birden çok MP4 seçin.
2. Kaynağı seçip **Başlangıç** ve **Bitiş** girin, **Parça ekle** deyin. Aynı kaynaktan birden çok parça ekleyerek kesim yapabilirsiniz.
3. Farklı kaynaklardan da parça ekleyebilirsiniz; liste yukarıdan aşağıya bu sırayla birleştirilir. **Yukarı / Aşağı / Sil / Temizle** ile listeyi düzenleyin.
4. **Kaydet (birleştir)** ile tek bir `*_duzenlenmis.mp4` dosyası oluşur.

Not: Birleştirmede kaynakların ses izi sayısı farklıysa, en az ses izi olan kaynağın sayısı kadar ses izi korunur. Çıktı, ilk parçanın kaynağının çözünürlüğüne ölçeklenir.

## Tıklama vurgulama ve imleç

- **Tıklamaları vurgula**: Fare tıklandığında sarı bir halka büyüyüp yaklaşık yarım saniyede kaybolur. Sol ve sağ tıklamaların ikisi de vurgulanır; duraklamada tıklamalar kaydedilmez.
- **İmleci göster**: Ekran yakalama imleci almadığı için, fare konumu küçük beyaz bir noktayla gösterilir. (Bu bir nokta, ok şeklinde değil.)

- **Kısayol tuşları**: Ctrl, Alt veya Win ile birlikte basılan tuşlar (ör. `Ctrl+S`, `Ctrl+Shift+Z`) ile Enter, Esc, Tab, Backspace, boşluk, ok tuşları ve F1–F12 ekranın alt ortasında kısa süre rozet olarak görünür.

**Gizlilik:** Düz harf ve rakamlar (yazdığınız metin) ve Shift ile yazılan harfler **kayda girmez**. Parolanızı yazdığınızda videoda görünmez. Yine de kısayol olarak kullandığınız tuşlar (ör. Ctrl+V) görünür.

Üç seçenek de (tıklama halkası, imleç, kısayol tuşları) kayıt başlamadan açılıp kapatılabilir.

## Ses seviyesi ve kodlama

- **Ses**: Sistem sesi ve mikrofon için ayrı canlı seviye çubuğu ve % kazanç kaydırıcısı vardır. Kazanç durdururken uygulanır, kayıt sırasında da değiştirebilirsiniz (0–200%).
- **Donanım hızlandırma**: Kayıt başlarken NVIDIA (NVENC), AMD (AMF) ve Intel (QSV) kodlayıcılar sırayla denenir; çalışan ilk kodlayıcı kullanılır. Hiçbiri yoksa CPU (libx264) kullanılır. Durum çubuğunda hangi kodlayıcının kullanıldığı yazar.

## Ekran üzerine çizim

Kayıt sürerken **Ctrl+Alt+D** (veya **🖍 Çiz** düğmesi) ile çizim modunu açın: ekran hafifçe karartılır ve farenin sol tuşuyla kırmızı çizgi çizebilirsiniz.

- **Ctrl+Alt+D** veya **Esc**: çizim modunu kapatır (kayıt devam eder).
- **Araçlar** (çizim modundayken): **P** serbest çizgi, **A** ok, **R** dikdörtgen, **T** metin.
  - Ok ve dikdörtgen: farenin sol tuşuyla başlangıç noktasından sürükleyin, bırakınca çizilir.
  - Metin: tıklanan yere bir kutu açılır; yazıp **Enter** ile kaydedin, **Esc** ile iptal edin. Türkçe karakterler desteklenir; metin siyah kenarlıkla çizilir.
- **Ctrl+Z**: son açıklamayı geri alır (metin kutusu açıkken yoksayılır).
- **Çizgi** listesi: İnce (2 px), Orta (4 px) veya Kalın (8 px). Seçim sonra çizilen şekil ve çizgilere uygulanır; önceki çizimler değişmez.
- **[ ]** tuşları: metin boyutunu küçültür / büyütür (Küçük 20, Orta 32, Büyük 48 px). Ana pencerede **Metin** listesinden de seçilebilir.
- **1–5 tuşları** (çizim modundayken): renk seçer — Kırmızı, Sarı, Yeşil, Mavi, Beyaz. Ana pencerede de **Çizgi rengi** listesinden seçebilirsiniz.
- Her çizgi çizildiği andaki rengiyle kaydedilir; sonradan renk değiştirmek mevcut çizgileri etkilemez.
- **Ctrl+Alt+X**: tüm çizgileri temizler.
- Sağ tık: çizgileri temizler (çizim modundayken).

Çizgiler kaydedilen videoya, çizildikleri andan itibaren işlenir. Karartma ve çizim katmanı kayda girmez; yalnızca çizgiler görünür. Bu, Windows 10 (2004 ve sonrası) ve Windows 11 üzerinde çalışır. Daha eski bir Windows sürümünde karartma kayda da girebilir.

## Kayıt kırpma

Ana pencerede **✂ Kırp...** düğmesine basın. Son kaydedilen dosya otomatik açılır (başka bir dosya için **Seç...**). Başlangıç ve bitiş değerlerini saniye (`12.5`) veya `SS:SS` / `DD:SS.ms` biçiminde girin ve **Kırp ve Kaydet**'e basın. Sonuç aynı klasörde `…_kirpilmis.mp4` adıyla kaydedilir; orijinal dosya değişmez. Kırpma sırasında tüm ses izleri korunur. Kırpma kayıt durdurulmuşken yapılabilir.

## Web kamerası

"Web kamerası" listesinden bir kamera (Kamera 0, 1 veya 2) seçerseniz, kamera görüntüsü ekran kaydına bir pencere olarak eklenir. Pencerenin ayarları:

- **Konum**: Sağ alt (varsayılan), Sağ üst, Sol alt, Sol üst.
- **Boyut**: Küçük (ekran genişliğinin 1/6'sı), Orta (1/4, varsayılan), Büyük (1/3).
- **Şekil**: Dikdörtgen (varsayılan) veya Yuvarlak (kameradan kare kırpılıp daire içine alınır).

Ayarlar kayıt başlarken uygulanır; kayıt sırasında değiştirmek için durdurup yeniden başlatın. Duraklatma kamerayı da duraklatır. Kamera açılamazsa (başka bir uygulama kullanıyorsa veya indeks yanlışsa) kayıt başlamaz ve hata mesajı gösterilir. Hangi kameranın hangi indeks olduğunu deneyerek bulabilirsiniz.

## Sistem tepsisi

Pencereyi kapatmak uygulamayı kapatmaz; pencere sistem tepsisine gizlenir ve kayıt sürer. Tepsi ikonu boşta **mavi**, kayıt sırasında **kırmızı** olur. İkona sağ tıklayarak Başlat/Durdur, Duraklat/Devam yapabilir veya Çıkış'ı seçebilirsiniz. Tamamen kapatmak için tepsi menüsünden **Çıkış**'ı seçin (kayıt varsa önce durdurulur ve kaydedilir).

## Ses izleri

Sistem sesi ve mikrofon birlikte kaydedildiğinde MP4 içinde üç ses izi bulunur:

1. **Karışık** (varsayılan): İki kaynağın birleşimi; çoğu oynatıcı bunu çalar.
2. **Sistem**: Yalnızca sistem sesi.
3. **Mikrofon**: Yalnızca mikrofon.

Bu sayede sonradan bir ses kaynağını ayrı ayrı düzenleyebilirsiniz.

## Nasıl çalışır

- Ekran `mss` ile yakalanır ve `libx264` ile sıkıştırılır.
- Sistem sesi WASAPI loopback ile alınır. Ses olmadığı anlarda sessizlik eklenerek ses ile görüntü senkron tutulur.
- Durdurulunca iki ses kaynağı (sistem + mikrofon) `amix` ile karıştırılıp AAC olarak videoya eklenir.

## EXE olarak paketleme (isteğe bağlı)

```powershell
pip install pyinstaller
pyinstaller --onefile --windowed --name screen_recorder screen_recorder.py
```

Çıktı `dist\screen_recorder.exe` olur (yaklaşık 64 MB; ffmpeg dahil olduğu için büyüktür). EXE'yi çift tıklayarak doğrudan çalıştırabilirsiniz, Python kurulu olması gerekmez.

## Teşekkür

Duraklat/devam, bölge seçimi ve genel kısayol fikirleri [MusaibShaikh/Screen-Recorder](https://github.com/MusaibShaikh/Screen-Recorder) (MIT lisanslı) projesinden esinlenmiştir. Kod bu projeden kopyalanmadı; kendi uygulamamıza göre yeniden yazıldı.

## Notlar

- `pyaudiowpatch` bazı çok yeni Python sürümleri için wheel yayınlamayabilir. Kurulum hata verirse Python 3.12 kullanın.
- Sistem sesi ve mikrofon aynı anda açıksa iki ses birlikte kaydedilir.
- Kayıt sırasında ses cihazını değiştirirseniz (ör. kulaklık takmak) o oturumda ses kaynağı eski cihazda kalabilir; yeni kayıt başlatmanız yeterlidir.
