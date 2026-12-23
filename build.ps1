# FeeScreenRec: uygulama klasörünü ve kurulum dosyasını derler, SHA-256 özetini yazar.
# Kullanım (proje klasöründe):  powershell -ExecutionPolicy Bypass -File .\build.ps1
#
# İsteğe bağlı imzalama: SIGN_CMD ortam değişkenine imzalama komutu verilirse
# (ör. "signtool sign /fd SHA256 /a /tr <zaman_damgası_url> /td SHA256 {file}")
# hem EXE hem kurulum dosyası imzalanır. {file} yerine dosya yolu konur.

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

# Sürüm tek kaynaktan okunur: screen_recorder.py içindeki APP_VERSION.
$source = Get-Content (Join-Path $root "screen_recorder.py") -Raw
$version = [regex]::Match($source, 'APP_VERSION = "([^"]+)"').Groups[1].Value
if (-not $version) { throw "screen_recorder.py içinde APP_VERSION bulunamadı." }
Write-Host "Sürüm: $version"

function Invoke-Sign($file) {
    if ($env:SIGN_CMD) {
        $cmd = $env:SIGN_CMD.Replace("{file}", "`"$file`"")
        Write-Host "İmzalanıyor: $file"
        cmd /c $cmd
        if ($LASTEXITCODE -ne 0) { throw "İmzalama başarısız: $file" }
    }
}

# 1) Uygulama klasörü (PyInstaller, tek klasör): açılışta geçici klasöre açma olmadığı için hızlı başlar
#    ve kurulum programı ham dosyaları daha iyi sıkıştırır.
python -m PyInstaller --noconfirm --onedir --windowed --name screen_recorder `
    --distpath dist --workpath build --specpath build --add-data "$root\lang;lang" --add-data "$root\assets;assets" --icon "$root\assets\icon.ico" screen_recorder.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller başarısız." }
$appdir = Join-Path $root "dist\screen_recorder"
$internal = Join-Path $appdir "_internal"

# Kullanılmayan büyük dosyalar paketten çıkarılır:
# - Google API: 600'ü aşkın servis tanımından yalnızca Drive v3 kullanılır (~110 MB).
# - OpenCV'nin kendi ffmpeg eklentisi: kamera DirectShow ile açılır, kodlama ayrı ffmpeg ile yapılır (~40 MB).
$docs = Join-Path $internal "googleapiclient\discovery_cache\documents"
if (Test-Path $docs) {
    Get-ChildItem $docs -File | Where-Object { $_.Name -ne "drive.v3.json" } | Remove-Item -Force
    if (-not (Test-Path (Join-Path $docs "drive.v3.json"))) { throw "drive.v3.json bulunamadı." }
}
Get-ChildItem (Join-Path $internal "cv2") -Filter "opencv_videoio_ffmpeg*.dll" -ErrorAction SilentlyContinue | Remove-Item -Force

$exe = Join-Path $appdir "screen_recorder.exe"
Invoke-Sign $exe

# 2) Kurulum dosyası (Inno Setup 6)
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
          "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    throw "Inno Setup 6 bulunamadı. https://jrsoftware.org/isinfo.php adresinden kurun."
}
& $iscc "/DAppVersion=$version" (Join-Path $root "installer.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup derlemesi başarısız." }
$setup = Join-Path $root "dist\FeeScreenRec-Setup-$version.exe"
Invoke-Sign $setup

# 3) SHA-256 özeti (indirenin dosyayı doğrulaması için)
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
"$hash  $(Split-Path $setup -Leaf)" | Set-Content -Path "$setup.sha256" -Encoding ascii
# 4) Sürüm bilgi dosyası (isteğe bağlı): UPDATE_BASE_URL verilirse latest.json üretilir.
#    Bu dosyayı ve kurulum dosyasını kendi https barındırmanıza yüklersiniz; betik yükleme yapmaz.
if ($env:UPDATE_BASE_URL) {
    $base = $env:UPDATE_BASE_URL.TrimEnd("/")
    $manifest = [ordered]@{
        version = $version
        url     = "$base/$(Split-Path $setup -Leaf)"
        sha256  = $hash
    }
    $json = $manifest | ConvertTo-Json
    [System.IO.File]::WriteAllText((Join-Path $root "dist\latest.json"), $json, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Sürüm bilgisi: dist\latest.json"
}

Write-Host "Tamam: $setup"
Write-Host "SHA-256: $hash"
