"""
FeeScreenRec (Windows): ekran ve ses kaydedici

- Ekran      : mss ile yakalanır (tam monitör veya seçilen bölge), ffmpeg ile H.264 olarak kodlanır.
               NVIDIA (NVENC), AMD (AMF), Intel (QSV) donanımı varsa onu kullanır, yoksa CPU (libx264).
- Sistem sesi: WASAPI loopback (pyaudiowpatch) ile bilgisayardan çıkan ses kaydedilir.
- Mikrofon   : Varsayılan mikrofondan ses kaydedilir.
- Seviye     : Sistem sesi ve mikrofon için ayrı canlı ses göstergeleri ve kazanç ayarı.
- Duraklat   : Video ve ses birlikte duraklar; duraklama süresi kayda girmez.
- Kısayollar : F9 = başlat/durdur, F10 = duraklat/devam (uygulama odakta değilken de çalışır).
- Durdurunca : Sesler zaman damgasına göre hizalanır, ffmpeg ile karıştırılıp tek MP4 olur.

Fikirler MusaibShaikh/Screen-Recorder, Emony088/wasapi_recorder ve AIgrator/ScreenCast
(hepsi MIT lisanslı) projelerinden esinlenmiştir.
"""

import os
import sys
import time
import shutil
import tempfile
import threading
import subprocess
import datetime as dt
import ctypes
import ctypes.wintypes
import hashlib
import json
import sqlite3
import queue
import urllib.request
import re
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import numpy as np
import mss
import imageio_ffmpeg

try:
    import pyaudiowpatch as pyaudio
except ImportError:  # GUI yine açılsın, kayıt başlarken hata gösterelim
    pyaudio = None

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
SAMPLE_BYTES = 2  # paInt16

# Kalite profilleri: CPU (CRF) ve donanım (CQ/QP) kalite değeri, ses bit hızı.
# Düşük CRF = daha kaliteli ve daha büyük dosya.
QUALITY_PROFILES = {
    "Yüksek": {"cpu": 18, "hw": 20, "audio": "256k"},
    "Standart": {"cpu": 22, "hw": 23, "audio": "192k"},
    "Küçük": {"cpu": 27, "hw": 28, "audio": "128k"},
}
DEFAULT_QUALITY = "Standart"

# Video kodlayıcılar, öncelik sırasıyla (son eleman her zaman çalışan CPU yedeğidir).
# {hw} ve {cpu} değerleri seçilen kalite profilinden doldurulur.
ENCODERS = [
    ("h264_nvenc", ["-preset", "p4", "-cq", "{hw}", "-b:v", "0"]),          # NVIDIA
    ("h264_amf", ["-quality", "speed", "-rc", "cqp", "-qp_i", "{hw}", "-qp_p", "{hw}"]),  # AMD
    ("h264_qsv", ["-preset", "veryfast", "-global_quality", "{hw}"]),       # Intel
    ("libx264", ["-preset", "veryfast", "-crf", "{cpu}"]),                  # CPU
]


def fill_quality(opts, quality):
    """Kodlayıcı seçeneklerindeki {hw}/{cpu} şablonlarını profil değerleriyle doldurur."""
    prof = QUALITY_PROFILES.get(quality, QUALITY_PROFILES[DEFAULT_QUALITY])
    return [str(o).replace("{hw}", str(prof["hw"])).replace("{cpu}", str(prof["cpu"])) for o in opts]

# Windows genel kısayol sabitleri
WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001
MOD_NOREPEAT = 0x4000
VK_F9 = 0x78
VK_F10 = 0x79
HOTKEY_START_STOP = 1
HOTKEY_PAUSE = 2
HOTKEY_DRAW = 3
HOTKEY_CLEAR = 4
HOTKEY_SHOT = 5
MOD_CONTROL = 0x0002
MOD_ALT = 0x0001
VK_D = 0x44
VK_X = 0x58
MOD_SHIFT = 0x0004
HOTKEY_MOD_BITS = {"Alt": MOD_ALT, "Ctrl": MOD_CONTROL, "Shift": MOD_SHIFT}
# Genel kısayollar: kullanıcı değiştirebilir; ayar veritabanında (settings) saklanır.
HOTKEY_IDS = {"start": HOTKEY_START_STOP, "pause": HOTKEY_PAUSE, "draw": HOTKEY_DRAW, "clear": HOTKEY_CLEAR,
              "shot": HOTKEY_SHOT}
HOTKEY_LABELS = {"start": "Başlat / Durdur", "pause": "Duraklat / Devam",
                 "draw": "Çizim modu", "clear": "Tüm çizimleri sil", "shot": "Ekran görüntüsü"}
DEFAULT_HOTKEYS = {"start": {"mods": [], "key": "F9"}, "pause": {"mods": [], "key": "F10"},
                   "draw": {"mods": ["Ctrl", "Alt"], "key": "D"}, "clear": {"mods": ["Ctrl", "Alt"], "key": "X"},
                   "shot": {"mods": ["Ctrl", "Alt"], "key": "S"}}


def get_setting(key, default=None):
    con = _app_db()
    row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    con.close()
    return row[0] if row else default


def set_setting(key, value):
    con = _app_db()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
    con.commit()
    con.close()


def hotkey_text(spec):
    """{'mods': ['Ctrl'], 'key': 'D'} -> 'Ctrl+D'."""
    return "+".join(list(spec["mods"]) + [spec["key"]])


def hotkey_vk(key):
    """Tuş adından Windows sanal tuş kodu: F1..F12 veya tek harf/rakam."""
    if key.startswith("F") and key[1:].isdigit():
        return 0x70 + int(key[1:]) - 1
    return ord(key)  # büyük harf ve rakamların VK kodu karakterin kendisidir


def hotkey_mod_bits(mods):
    bits = MOD_NOREPEAT
    for m in mods:
        bits |= HOTKEY_MOD_BITS[m]
    return bits


def load_hotkeys():
    hk = json.loads(json.dumps(DEFAULT_HOTKEYS))
    raw = get_setting("hotkeys", None)
    if raw:
        try:
            saved = json.loads(raw)
            for action in hk:
                if action in saved:
                    hk[action] = saved[action]
        except ValueError:
            pass  # bozuk kayıt: varsayılanlar kullanılır
    return hk


def save_hotkeys(hk):
    set_setting("hotkeys", json.dumps(hk, ensure_ascii=False))



class HotkeyThread:
    """Genel kısayolları kendi ileti döngüsü olan ayrı bir iş parçacığında kaydeder ve dinler.

    WM_HOTKEY, kısayolu kaydeden iş parçacığına gönderilir. Kayıt Tk'nin iş parçacığında yapılırsa
    Tk'nin ileti döngüsü bu iletiyi alıp atabilir ve kısayol tepki vermez. Bu yüzden kayıt ve
    dinleme burada yapılır; basılan kısayolların kimlikleri `events` kuyruğuyla ana iş parçacığına iletilir.
    """

    WM_APP_CMD = 0x8001  # WM_APP + 1: kuyruktaki komutu işle

    def __init__(self):
        self.events = queue.Queue()  # basılan kısayol kimlikleri
        self._requests = queue.Queue()
        self._ready = threading.Event()
        self._tid = None
        self._u = ctypes.WinDLL("user32")
        self._u.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        self._u.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._u.GetMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        self._u.PeekMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        self._u.PostThreadMessageW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        threading.Thread(target=self._run, daemon=True, name="hotkeys").start()
        self._ready.wait(5)

    def _run(self):
        msg = ctypes.wintypes.MSG()
        # İleti kuyruğu ilk Peek çağrısıyla oluşur; ardından komut göndermek güvenlidir.
        self._u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._tid = ctypes.windll.kernel32.GetCurrentThreadId()
        self._ready.set()
        while self._u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                self.events.put(int(msg.wParam))
            elif msg.message == self.WM_APP_CMD:
                while True:
                    try:
                        kind, arg, box, done = self._requests.get_nowait()
                    except queue.Empty:
                        break
                    box.append(self._handle(kind, arg))
                    done.set()
                    if kind == "quit":
                        return

    def _handle(self, kind, arg):
        for hk_id in HOTKEY_IDS.values():
            self._u.UnregisterHotKey(None, hk_id)
        if kind != "apply":
            return []
        return [action for action, spec in arg.items()
                if not self._u.RegisterHotKey(None, HOTKEY_IDS[action], hotkey_mod_bits(spec["mods"]),
                                              hotkey_vk(spec["key"]))]

    def _call(self, kind, arg=None):
        if self._tid is None:
            return list(arg or [])
        box, done = [], threading.Event()
        self._requests.put((kind, arg, box, done))
        self._u.PostThreadMessageW(self._tid, self.WM_APP_CMD, 0, 0)
        done.wait(3)
        return box[0] if box else list(arg or [])

    def apply(self, hotkeys):
        """Kısayolları yeniden kaydeder; kaydedilemeyen işlemlerin adlarını döndürür."""
        return self._call("apply", {a: dict(s) for a, s in hotkeys.items()})

    def off(self):
        self._call("off")

    def stop(self):
        self._call("quit")


WDA_EXCLUDEFROMCAPTURE = 0x11  # pencere ekran yakalamasına girmez (Windows 10 2004+)
# Çizgi renkleri: ad -> (Tk renk kodu, OpenCV BGR)
DRAW_COLORS = {
    "Kırmızı": ("#ff2d2d", (0, 0, 255)),
    "Sarı": ("#ffd60a", (10, 214, 255)),
    "Yeşil": ("#22c55e", (94, 197, 34)),
    "Mavi": ("#3b82f6", (246, 130, 59)),
    "Beyaz": ("#ffffff", (255, 255, 255)),
}
DEFAULT_COLOR = "Kırmızı"
APP_VERSION = "1.9.1"  # kurulum dosyası adı ve pencere başlığı bu değeri kullanır
STROKE_WIDTHS = {"İnce": 2, "Orta": 4, "Kalın": 8}  # çizgi kalınlıkları (piksel)
DEFAULT_STROKE = "Orta"

TRACK_LABELS = {"system": "Sistem", "mic": "Mikrofon"}

try:
    import pystray
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # tepsi ikonu olmadan da uygulama çalışır
    pystray = None

# Çizim araçları: tuş -> (araç kimliği, görünen ad)
TOOLS = {"p": ("free", "Serbest"), "a": ("arrow", "Ok"), "r": ("rect", "Dikdörtgen"), "t": ("text", "Metin")}
TEXT_FONT_SIZE = 32
TEXT_SIZES = {"Küçük": 20, "Orta": 32, "Büyük": 48}  # ad -> yazı boyutu (px)

try:
    import cv2  # web kamerası için
except ImportError:
    cv2 = None

PIP_MARGIN = 16  # kamera penceresinin kenarlara uzaklığı (px)


def make_tray_image(recording):
    """Tepsi ikonu: boşta mavi, kayıt sırasında kırmızı daire."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    color = (220, 38, 38, 255) if recording else (37, 99, 235, 255)
    ImageDraw.Draw(img).ellipse((6, 6, 58, 58), fill=color)
    return img


def ffmpeg_exe():
    return imageio_ffmpeg.get_ffmpeg_exe()


_ENCODER_CACHE = {}  # (genişlik, yükseklik, kalite) -> (kodlayıcı, seçenekler)
_ENCODER_LOCK = threading.Lock()


def pick_encoder(width, height, quality=DEFAULT_QUALITY):
    """Donanım kodlayıcıyı kısa bir test kaydıyla dener; çalışmazsa CPU (libx264) seçilir.

    Sonuç önbelleğe alınır: aynı boyut ve kalitede sonraki kayıtlar beklemeden başlar.
    """
    key = (width, height, quality)
    with _ENCODER_LOCK:
        if key in _ENCODER_CACHE:
            return _ENCODER_CACHE[key]
        ff = ffmpeg_exe()
        result = None
        for name, opts in ENCODERS[:-1]:
            opts = fill_quality(opts, quality)
            test = subprocess.run(
                [ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                 "-i", f"testsrc=size={width}x{height}:rate=30", "-frames:v", "10",
                 "-c:v", name] + opts + ["-pix_fmt", "yuv420p", "-f", "null", "-"],
                capture_output=True, creationflags=CREATE_NO_WINDOW)
            if test.returncode == 0:
                result = (name, opts)
                break
        if result is None:
            name, opts = ENCODERS[-1]
            result = (name, fill_quality(opts, quality))
        _ENCODER_CACHE[key] = result
        return result


CAM_POSITIONS = ["Sağ alt", "Sağ üst", "Sol alt", "Sol üst"]
CAM_SIZES = {"Küçük": 1 / 6, "Orta": 1 / 4, "Büyük": 1 / 3}  # ekran genişliğinin oranı
CAM_SHAPES = ["Dikdörtgen", "Yuvarlak"]


def overlay_camera(frame, cam_frame, pos="Sağ alt", size_ratio=0.25, round_shape=False):
    """Kamera karesini ekran karesinin bir köşesine küçük bir pencere olarak yerleştirir.

    frame: ekran karesi (H, W, 3), yerinde değiştirilir. cam_frame: kamera karesi veya None.
    pos: CAM_POSITIONS'tan biri. size_ratio: genişliğin oranı. round_shape: daire şeklinde kırpar.
    """
    if cam_frame is None:
        return frame
    H, W = frame.shape[:2]
    pw = max(120, int(W * size_ratio)) & ~1  # çift genişlik
    mask = None
    if round_shape:
        h0, w0 = cam_frame.shape[:2]
        s = min(h0, w0)
        y0, x0 = (h0 - s) // 2, (w0 - s) // 2
        small = cv2.resize(cam_frame[y0:y0 + s, x0:x0 + s], (pw, pw), interpolation=cv2.INTER_AREA)
        ph = pw
        circle = np.zeros((ph, pw), np.uint8)
        cv2.circle(circle, (pw // 2, ph // 2), pw // 2, 255, -1)
        mask = circle.astype(bool)
    else:
        ph = max(2, int(cam_frame.shape[0] * pw / cam_frame.shape[1])) & ~1
        small = cv2.resize(cam_frame, (pw, ph), interpolation=cv2.INTER_AREA)

    m = PIP_MARGIN
    x = W - pw - m if pos.startswith("Sağ") else m
    y = H - ph - m if pos.endswith("alt") else m
    if x < 0 or y < 0 or x + pw > W or y + ph > H:
        return frame
    roi = frame[y:y + ph, x:x + pw]  # görünüm: değişiklik doğrudan frame'e yazılır
    if mask is None:
        roi[:] = small
    else:
        roi[mask] = small[mask]
    return frame


def _load_font(size):
    """Türkçe harfleri destekleyen bir Windows yazı tipi; bulunamazsa Pillow'un varsayılanı."""
    for name in ("segoeuib.ttf", "arialbd.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def render_text(text, bgr, size=TEXT_FONT_SIZE):
    """Metni (siyah kenarlıklı) BGR görüntü ve alfa maskesi olarak üretir; bir kez çağrılır."""
    font = _load_font(size)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    left, top, right, bottom = probe.textbbox((0, 0), text, font=font, stroke_width=2)
    w, h = right - left + 4, bottom - top + 4
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pos = (2 - left, 2 - top)
    draw.text(pos, text, font=font, fill=(0, 0, 0, 255), stroke_width=2, stroke_fill=(0, 0, 0, 255))
    draw.text(pos, text, font=font, fill=(bgr[2], bgr[1], bgr[0], 255))
    arr = np.asarray(img)
    color = np.ascontiguousarray(arr[:, :, 2::-1])  # RGB -> BGR
    alpha = arr[:, :, 3].astype(np.float32) / 255.0
    return color, alpha


def blend_image(frame, img, alpha, x, y):
    """img'yi (alfa ile) kare üzerine (x, y) konumuna karıştırır; kare dışına taşan kısım kırpılır."""
    H, W = frame.shape[:2]
    h, w = img.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    if x0 >= x1 or y0 >= y1:
        return
    ix0, iy0 = x0 - x, y0 - y
    ix1, iy1 = ix0 + (x1 - x0), iy0 + (y1 - y0)
    a = alpha[iy0:iy1, ix0:ix1, None]
    roi = frame[y0:y1, x0:x1]
    roi[:] = (roi * (1 - a) + img[iy0:iy1, ix0:ix1] * a).astype(np.uint8)


KEY_DURATION = 1.5  # tuş rozetinin görünme süresi (sn)
KEY_BADGE_BG = (25, 25, 25)
MODIFIER_VKS = {0x11: "Ctrl", 0x12: "Alt", 0x10: "Shift", 0x5B: "Win"}  # VK_CONTROL, VK_MENU, VK_SHIFT, Win
SPECIAL_KEYS = {0x0D: "Enter", 0x1B: "Esc", 0x09: "Tab", 0x08: "Backspace", 0x20: "Space",
                0x2E: "Del", 0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down"}
for _i in range(12):  # F1..F12
    SPECIAL_KEYS[0x70 + _i] = f"F{_i + 1}"
KEY_CODES = (list(MODIFIER_VKS) + list(SPECIAL_KEYS)
             + list(range(0x30, 0x3A))      # 0-9
             + list(range(0x41, 0x5B)))     # A-Z
MODIFIER_ORDER = ["Ctrl", "Alt", "Shift", "Win"]


def key_label(held_modifiers, vk):
    """Bir tuş basımının gösterilecek adı; gösterilmeyecekse None.

    Gizlilik: düz harf ve rakamlar (yazılan metin) gösterilmez; yalnızca Ctrl/Alt/Win ile
    birlikte basılan tuşlar (kısayollar) ve özel tuşlar (Enter, Esc, F1...) gösterilir.
    """
    if vk in MODIFIER_VKS:
        return None
    if vk in SPECIAL_KEYS:
        name = SPECIAL_KEYS[vk]
    elif 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        name = chr(vk)
    else:
        return None
    mods = [m for m in MODIFIER_ORDER if m in held_modifiers]
    if vk in SPECIAL_KEYS or any(m in mods for m in ("Ctrl", "Alt", "Win")):
        return "+".join(mods + [name])
    return None


CLICK_DURATION = 0.5  # tıklama halkasının görünme süresi (sn)
CLICK_COLOR_BGR = (0, 215, 255)  # sarı
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02


def draw_click_effects(frame, clicks, now_t, left, top):
    """Son CLICK_DURATION içindeki tıklamaları, büyüyüp sönen halkalar olarak çizer.

    clicks: [(zaman_sn, x, y), ...] (ekran koordinatları); now_t: karenin kayıt zamanı.
    """
    for t, x, y in list(clicks):
        age = now_t - t
        if 0 <= age < CLICK_DURATION:
            p = age / CLICK_DURATION
            radius = int(12 + 40 * p)
            thickness = max(1, int(6 * (1 - p)))
            cv2.circle(frame, (int(x - left), int(y - top)), radius, CLICK_COLOR_BGR, thickness, cv2.LINE_AA)
    return frame


def draw_pointer(frame, pos, left, top, halo=False):
    """Fare imlecini (kayıt karesinde görünmediği için) küçük beyaz noktayla gösterir.

    halo: True ise imlecin etrafına sarı bir vurgu halkası çizilir (imleci daha kolay bulmak için).
    """
    cx, cy = int(pos[0] - left), int(pos[1] - top)
    H, W = frame.shape[:2]
    if 0 <= cx < W and 0 <= cy < H:
        if halo:
            cv2.circle(frame, (cx, cy), 18, CLICK_COLOR_BGR, 3, cv2.LINE_AA)
        cv2.circle(frame, (cx, cy), 9, (0, 0, 0), -1, cv2.LINE_AA)
        cv2.circle(frame, (cx, cy), 6, (255, 255, 255), -1, cv2.LINE_AA)
    return frame


def draw_key_badges(frame, keys, now_t):
    """Son KEY_DURATION içindeki tuş rozetlerini ekranın alt ortasında yatay sıralar.

    keys: [(zaman_sn, img, alpha, ad), ...]; img/alpha: render_text çıktısı.
    """
    H, W = frame.shape[:2]
    active = [k for k in list(keys) if 0 <= now_t - k[0] < KEY_DURATION][-4:]
    if not active:
        return frame
    sizes = [(k[1].shape[1] + 24, k[1].shape[0] + 12) for k in active]
    total = sum(w for w, _ in sizes) + 10 * (len(active) - 1)
    x = (W - total) // 2
    y = H - max(h for _, h in sizes) - 70
    for (t, img, alpha, _), (w, h) in zip(active, sizes):
        if 0 <= x and x + w <= W and y >= 0:
            cv2.rectangle(frame, (x, y), (x + w, y + h), KEY_BADGE_BG, -1)
            blend_image(frame, img, alpha, x + 12, y + 6)
        x += w + 10
    return frame


def draw_annotations(frame, annotations, left, top):
    """Açıklamaları kayıt karesine işler. left/top: kaydedilen alanın köşesi (ekran koordinatı).

    Türler: "free" (serbest çizgi), "arrow" (ok), "rect" (dikdörtgen): pts = [başlangıç, bitiş];
            "text" (metin): pos, img, alpha (önceden üretilmiş).
    """
    for a in annotations:
        kind = a.get("type", "free")
        if kind == "text":
            blend_image(frame, a["img"], a["alpha"], int(a["pos"][0] - left), int(a["pos"][1] - top))
            continue
        pts = [(int(x - left), int(y - top)) for x, y in list(a["pts"])]
        if len(pts) < 2:
            continue
        if kind == "arrow":
            cv2.arrowedLine(frame, pts[0], pts[-1], a["bgr"], a.get("w", 4), cv2.LINE_AA, tipLength=0.15)
        elif kind == "rect":
            cv2.rectangle(frame, pts[0], pts[-1], a["bgr"], a.get("w", 4), cv2.LINE_AA)
        else:
            cv2.polylines(frame, [np.array(pts, np.int32)], False, a["bgr"], a.get("w", 4), cv2.LINE_AA)
    return frame


class AudioTrack:
    """Gelen ses parçalarını kayıt saatine göre yerleştirir ve diske yazar.

    Loopback gibi cihazlar sessizlikte veri göndermez; aradaki boşluklar
    sıfırla doldurulur, böylece ses ile video senkron kalır.

    Ses bellekte biriktirilmez: ham s16le olarak path dosyasına yazılır. Böylece bellek kullanımı
    kayıt süresiyle artmaz ve WAV biçiminin 4 GB sınırı (48 kHz stereo için ~6 saat) uygulanmaz.
    """

    def __init__(self, name, rate, channels, path):
        self.name = name
        self.rate = rate
        self.channels = channels
        self.path = path
        self.frame_bytes = SAMPLE_BYTES * channels
        self.frames = 0  # dosyaya yazılan örnek sayısı
        self.error = None  # ilk yazma hatası (ör. disk dolu); sonrasında veri yazılmaz
        self.lock = threading.Lock()
        self.level = 0.0  # son parçanın tepe seviyesi (0..1), gösterge için
        self._file = open(path, "wb", buffering=1 << 18)

    def _pad(self, frames):
        """Dosyaya sessizlik yazar; uzun boşluklar parça parça yazılır."""
        left = frames * self.frame_bytes
        zeros = bytes(min(left, 1 << 20))
        while left > 0:
            n = min(left, len(zeros))
            self._file.write(zeros[:n])
            left -= n
        self.frames += frames

    def push(self, data, now):
        """now: kayıt saati (duraklama süresi düşülmüş), saniye cinsinden."""
        frames = len(data) // self.frame_bytes
        samples = np.frombuffer(data, dtype=np.int16)
        self.level = float(np.abs(samples.astype(np.int32)).max()) / 32768.0 if samples.size else 0.0
        with self.lock:
            if self.error is not None or self._file.closed:
                return
            try:
                gap = int(now * self.rate) - frames - self.frames
                if gap > 0:
                    self._pad(gap)
                self._file.write(data)
                self.frames += frames
            except OSError as e:
                self.error = e

    def finish(self, duration):
        """Sesi video süresine kadar sessizlikle tamamlar, dosyayı kapatır ve yolunu döndürür."""
        with self.lock:
            try:
                if self.error is None:
                    missing = int(duration * self.rate) - self.frames
                    if missing > 0:
                        self._pad(missing)
                self._file.close()
            except OSError as e:
                self.error = self.error or e
        if self.error is not None:
            raise RuntimeError(f"Ses diske yazılamadı: {self.error}")
        return self.path

    def close(self):
        """Dosyayı tamamlamadan kapatır (hata yolunda; açık dosya Windows'ta silinemez)."""
        with self.lock:
            try:
                self._file.close()
            except OSError:
                pass


def keep_awake(on):
    """Windows'un ekranı kapatmasını ve uykuya geçmesini engeller (on=True) ya da serbest bırakır.

    İstek çağıran iş parçacığına bağlıdır: aynı iş parçacığından bırakılmalıdır; iş parçacığı biterse
    Windows isteği kendiliğinden kaldırır. Ekran kapanırsa ekran yakalama siyah kare verebilir.
    """
    if sys.platform != "win32":
        return
    flags = 0x80000000  # ES_CONTINUOUS
    if on:
        flags |= 0x00000001 | 0x00000002  # ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
    fn = ctypes.windll.kernel32.SetThreadExecutionState
    fn.argtypes = [ctypes.c_uint]
    fn.restype = ctypes.c_uint
    fn(flags)


class Recorder:
    def __init__(self, monitor_index, fps, use_system, use_mic, out_path, region=None, window_hwnd=None,
                 cam_index=None,
                 cam_pos="Sağ alt", cam_size="Orta", cam_shape="Dikdörtgen",
                 highlight_clicks=True, show_cursor=True, highlight_keys=True,
                 quality=DEFAULT_QUALITY, mixed_track=True, cursor_halo=False):
        self.monitor_index = monitor_index
        self.fps = fps
        self.use_system = use_system
        self.use_mic = use_mic
        self.out_path = out_path
        self.region = region  # {"left","top","width","height"} (mutlak koordinat) veya None
        self.window_hwnd = window_hwnd  # verilirse kare PrintWindow ile pencereden alınır
        self.grabber = None
        self.cam_index = cam_index  # None: kamera kapalı; sayı: web kamerası indeksi
        self.cam_pos = cam_pos
        self.cam_size_ratio = CAM_SIZES[cam_size]
        self.cam_round = cam_shape == "Yuvarlak"
        self.cam = None
        self.cam_thread = None
        self._cam_frame = None  # en son kamera karesi (kamera iş parçacığı yazar)
        self.annotations = []  # çizgiler: {"tk", "bgr", "pts": [(x, y), ...]} (ekran koordinatları)
        self.highlight_clicks = highlight_clicks
        self.show_cursor = show_cursor
        self.cursor_halo = cursor_halo  # imlecin etrafında vurgu halkası
        self.clicks = []  # [(kayıt_zamanı, x, y)] sol/sağ tıklama anları
        self.zoom_clicks = []  # otomatik zoom için tıklamalar (çizim ve kontrol çubuğu tıklamaları hariç)
        self.drawing = False  # çizim modu açıkken tıklamalar zoom'a alınmaz
        self.ignore_rects = []  # [(sol, üst, sağ, alt)]: bu alanlardaki tıklamalar zoom'a alınmaz
        self.zoom_data = None  # durdurulunca: {"w", "h", "clicks": [(t, x, y)]} (karedeki koordinatlar)
        self.click_thread = None
        self.highlight_keys = highlight_keys
        self.keys = []  # [(kayıt_zamanı, img, alpha, ad)] gösterilecek kısayollar
        self.key_thread = None
        self.encoder = None
        self.quality = quality if quality in QUALITY_PROFILES else DEFAULT_QUALITY
        self.audio_bitrate = QUALITY_PROFILES[self.quality]["audio"]
        self.mixed_track = mixed_track  # True: ilk iz karışımdır; False: yalnızca kaynak izleri
        self.gains = {}  # {"system": 1.0, "mic": 1.0}, durdurulurken uygulanır

        self.tmpdir = tempfile.mkdtemp(prefix="screenrec_")
        self.video_tmp = os.path.join(self.tmpdir, "video.mp4")
        self.tracks = []
        self.streams = []
        self.pa = None
        self.ff = None
        self.frames = 0
        self.video_error = None
        self.stop_event = threading.Event()
        self.thread = None
        self.t0 = None
        self._clock_lock = threading.Lock()
        self._paused_total = 0.0
        self._pause_at = None  # None ise kayıt aktif

    # ------------------------------------------------------------ zaman/duraklat
    def clock(self):
        """Kayıt saati: başlangıçtan beri geçen, duraklama süreleri düşülmüş süre."""
        with self._clock_lock:
            now = time.perf_counter()
            current_pause = (now - self._pause_at) if self._pause_at is not None else 0.0
            return now - self.t0 - self._paused_total - current_pause

    @property
    def paused(self):
        return self._pause_at is not None

    def pause(self):
        with self._clock_lock:
            if self._pause_at is None:
                self._pause_at = time.perf_counter()

    def resume(self):
        with self._clock_lock:
            if self._pause_at is not None:
                self._paused_total += time.perf_counter() - self._pause_at
                self._pause_at = None

    # ------------------------------------------------------------ fare
    def _mouse_state(self):
        """(sol_basılı, sağ_basılı, x, y) döndürür. Windows dışında hep boş."""
        if sys.platform != "win32":
            return False, False, 0, 0
        u32 = ctypes.windll.user32
        pt = ctypes.wintypes.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        left = bool(u32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        right = bool(u32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)
        return left, right, pt.x, pt.y

    def _keys_state(self):
        """Basılı olan sanal tuş kodlarının kümesi. Windows dışında boş."""
        if sys.platform != "win32":
            return set()
        u32 = ctypes.windll.user32
        return {vk for vk in KEY_CODES if u32.GetAsyncKeyState(vk) & 0x8000}

    def _key_loop(self):
        """Tuşların basılma anlarını yoklar; yalnızca gösterilecek kısayolları kaydeder."""
        was = set()
        while not self.stop_event.is_set():
            down = self._keys_state()
            for vk in down - was:
                if self.paused:
                    continue
                held = {MODIFIER_VKS[m] for m in MODIFIER_VKS if m in down}
                label = key_label(held, vk)
                if label:
                    img, alpha = render_text(label, (255, 255, 255), size=28)
                    now = self.clock()
                    self.keys.append((now, img, alpha, label))
                    # Süresi geçen rozetler atılır; uzun kayıtlarda görüntüleri bellekte birikmez.
                    while now - self.keys[0][0] > KEY_DURATION:
                        self.keys.pop(0)
            was = down
            time.sleep(0.005)

    def _click_loop(self):
        """Tıklama anlarını (basılma kenarı) ~200 kez/sn yoklar; kısa tıklamalar kaçmaz."""
        was = [False, False]
        while not self.stop_event.is_set():
            left, right, x, y = self._mouse_state()
            for i, down in enumerate((left, right)):
                if down and not was[i] and not self.paused:
                    now = self.clock()
                    self.clicks.append((now, x, y))
                    if not self.drawing and not any(l <= x < r and t_ <= y < b for l, t_, r, b in self.ignore_rects):
                        self.zoom_clicks.append((now, x, y))
                was[i] = down
            time.sleep(0.005)

    def levels(self):
        """Ses kaynaklarının anlık seviyeleri, örn. {"system": 0.4, "mic": 0.0}."""
        return {t.name: t.level for t in self.tracks}

    # ------------------------------------------------------------------ start
    def start(self):
        if self.region:
            r = dict(self.region)
        else:
            with mss.MSS() as sct:
                r = dict(sct.monitors[self.monitor_index])
        self.width = r["width"] - (r["width"] % 2)   # yuv420p çift boyut ister
        self.height = r["height"] - (r["height"] % 2)
        self.grab_region = {"left": r["left"], "top": r["top"],
                            "width": self.width, "height": self.height}
        if self.window_hwnd and sys.platform == "win32":
            self.grabber = WindowGrabber(self.window_hwnd, self.width, self.height)

        if self.cam_index is not None:
            if cv2 is None:
                raise RuntimeError("opencv-python-headless kurulu değil (pip install -r requirements.txt).")
            self.cam = cv2.VideoCapture(self.cam_index, cv2.CAP_DSHOW)
            if not self.cam.isOpened():
                self.cam.release()
                self.cam = None
                raise RuntimeError(f"Web kamerası (Kamera {self.cam_index}) açılamadı. "
                                   "Başka bir uygulama kullanıyor olabilir.")
            self.cam_thread = threading.Thread(target=self._cam_loop, daemon=True)
            self.cam_thread.start()

        self.encoder, opts = pick_encoder(self.width, self.height, self.quality)
        self.ff = subprocess.Popen(
            [ffmpeg_exe(), "-y", "-loglevel", "error",
             "-f", "rawvideo", "-pix_fmt", "bgr24",
             "-s", f"{self.width}x{self.height}", "-r", str(self.fps), "-i", "-",
             "-an", "-c:v", self.encoder] + opts + ["-pix_fmt", "yuv420p", self.video_tmp],
            stdin=subprocess.PIPE,
            stderr=open(os.path.join(self.tmpdir, "ffmpeg_video.log"), "w"),
            creationflags=CREATE_NO_WINDOW)

        try:
            if self.use_system or self.use_mic:
                if pyaudio is None:
                    raise RuntimeError("pyaudiowpatch kurulu değil (pip install -r requirements.txt).")
                self.pa = pyaudio.PyAudio()
                if self.use_system:
                    self._open_loopback()
                if self.use_mic:
                    self._open_mic()
        except Exception:
            self._cleanup_audio()
            for track in self.tracks:
                track.close()
            self.ff.kill()
            self.stop_event.set()
            if self.cam is not None:
                self.cam.release()
                self.cam = None
            raise

        # Saat, cihazlar açıldıktan hemen sonra başlar; böylece açılış gecikmesi kayda girmez.
        self.t0 = time.perf_counter()
        for s in self.streams:
            s.start_stream()

        self.thread = threading.Thread(target=self._video_loop, daemon=True)
        self.thread.start()
        # Tıklamalar her zaman izlenir: halka seçeneği kapalı olsa da otomatik zoom için gerekir.
        self.click_thread = threading.Thread(target=self._click_loop, daemon=True)
        self.click_thread.start()
        if self.highlight_keys:
            self.key_thread = threading.Thread(target=self._key_loop, daemon=True)
            self.key_thread.start()

    def _open_loopback(self):
        dev = self.pa.get_default_wasapi_loopback()
        rate = int(dev["defaultSampleRate"])
        ch = int(dev["maxInputChannels"])
        self._open_stream(dev, rate, ch, self._new_track("system", rate, ch))

    def _open_mic(self):
        dev = self.pa.get_default_input_device_info()
        rate = int(dev["defaultSampleRate"])
        ch = max(1, min(2, int(dev["maxInputChannels"])))
        self._open_stream(dev, rate, ch, self._new_track("mic", rate, ch))

    def _new_track(self, name, rate, ch):
        return AudioTrack(name, rate, ch, os.path.join(self.tmpdir, f"{name}.pcm"))

    def _open_stream(self, dev, rate, ch, track):
        def callback(in_data, frame_count, time_info, status):
            if self.paused:  # duraklamada sesi at, göstergeyi sıfırla
                track.level = 0.0
                return (None, pyaudio.paContinue)
            track.push(in_data, self.clock())
            return (None, pyaudio.paContinue)

        stream = self.pa.open(format=pyaudio.paInt16, channels=ch, rate=rate,
                              input=True, input_device_index=dev["index"],
                              frames_per_buffer=1024, stream_callback=callback,
                              start=False)  # start() içinde, saat başladıktan sonra açılır
        self.streams.append(stream)
        self.tracks.append(track)

    # ------------------------------------------------------------ kamera
    def _cam_loop(self):
        """Kameradan sürekli kare okur; yalnızca en son kare saklanır."""
        while not self.stop_event.is_set():
            ok, frame = self.cam.read()
            if ok:
                self._cam_frame = frame
            else:
                time.sleep(0.01)

    # ------------------------------------------------------------ video loop
    def _grab_frame(self, sct):
        """Bir BGR kare alır: pencere modunda PrintWindow, aksi halde (ya da hata olursa) ekran bölgesi."""
        if self.grabber is not None:
            frame = self.grabber.grab()
            if frame is not None:
                return frame
        shot = sct.grab(self.grab_region)
        return np.ascontiguousarray(np.asarray(shot)[:, :, :3])  # BGRA -> BGR, yazılabilir kopya

    def _video_loop(self):
        """Kayıt saatine göre sabit fps'te kare yazar (yavaşsa kareyi tekrarlar)."""
        try:
            keep_awake(True)  # kullanıcı fareye dokunmasa da kayıt boyunca ekran açık kalır
            with mss.MSS() as sct:
                while not self.stop_event.is_set():
                    if self.paused:
                        time.sleep(0.01)
                        continue
                    target = int(self.clock() * self.fps)
                    if target > self.frames:
                        frame = self._grab_frame(sct)
                        left, top = self.grab_region["left"], self.grab_region["top"]
                        if self.annotations:
                            draw_annotations(frame, list(self.annotations), left, top)
                        frame_time = target / self.fps
                        if self.highlight_clicks:
                            draw_click_effects(frame, self.clicks, frame_time, left, top)
                        if self.show_cursor:
                            _, _, mx, my = self._mouse_state()
                            draw_pointer(frame, (mx, my), left, top, halo=self.cursor_halo)
                        if self.highlight_keys:
                            draw_key_badges(frame, list(self.keys), frame_time)
                        if self.cam is not None:
                            overlay_camera(frame, self._cam_frame, self.cam_pos,
                                           self.cam_size_ratio, self.cam_round)
                        data = frame.tobytes()
                        for _ in range(target - self.frames):
                            self.ff.stdin.write(data)
                        self.frames = target
                    else:
                        time.sleep(0.003)
        except Exception as e:  # ffmpeg kapandıysa vs.
            self.video_error = e
        finally:
            keep_awake(False)

    # ------------------------------------------------------------------ stop
    def stop(self, gains=None):
        """gains: {"system": 0..2, "mic": 0..2} kazançları; None ise 1.0 kullanılır."""
        self.gains = gains or {}
        self.stop_event.set()
        if self.thread:
            self.thread.join()
        if self.cam_thread:
            self.cam_thread.join()
        if self.click_thread:
            self.click_thread.join()
        if self.key_thread:
            self.key_thread.join()
        if self.grabber is not None:
            self.grabber.close()
            self.grabber = None
        if self.cam is not None:
            self.cam.release()
            self.cam = None
        duration = self.frames / self.fps

        self._cleanup_audio()

        try:
            self.ff.stdin.close()
        except OSError:
            pass
        self.ff.wait()

        if self.video_error:
            for track in self.tracks:
                track.close()
            raise RuntimeError(f"Video kaydı hatası: {self.video_error}")

        self._mux(duration)
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        g = self.grab_region
        self.zoom_data = {"w": self.width, "h": self.height, "clicks": [
            (round(t_, 3), x - g["left"], y - g["top"]) for t_, x, y in self.zoom_clicks
            if 0 <= x - g["left"] < self.width and 0 <= y - g["top"] < self.height and t_ <= duration]}
        return self.out_path

    def _cleanup_audio(self):
        for s in self.streams:
            try:
                s.stop_stream()
                s.close()
            except Exception:
                pass
        self.streams = []
        if self.pa:
            self.pa.terminate()
            self.pa = None

    def _mux(self, duration):
        if not self.tracks:
            shutil.move(self.video_tmp, self.out_path)
            return

        cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-i", self.video_tmp]
        try:
            for track in self.tracks:
                cmd += ["-f", "s16le", "-ar", str(track.rate), "-ac", str(track.channels),
                        "-i", track.finish(duration)]
        finally:
            for track in self.tracks:
                track.close()

        n = len(self.tracks)
        parts = []
        for i, track in enumerate(self.tracks):
            gain = self.gains.get(track.name, 1.0)
            vol = f",volume={gain:.3f}" if abs(gain - 1.0) > 1e-3 else ""
            parts.append(f"[{i + 1}:a]aformat=sample_fmts=fltp:channel_layouts=stereo,"
                         f"aresample=48000{vol}[a{i}]")

        if n == 1 or not self.mixed_track:
            # karışım izi yok: her kaynak kendi izinde (ses boyutu daha küçük)
            maps = ["-map", "0:v:0"]
            titles = []
            for i, track in enumerate(self.tracks):
                maps += ["-map", f"[a{i}]"]
                titles.append(TRACK_LABELS.get(track.name, track.name))
        else:
            # 1. iz: tüm kaynakların karışımı (çoğu oynatıcı bunu çalar)
            # 2.. iz: her kaynağın kendi izi (sonradan ayrı ayrı düzenlemek için)
            for i in range(n):
                parts.append(f"[a{i}]asplit=2[a{i}m][a{i}o]")
            parts.append("".join(f"[a{i}m]" for i in range(n))
                         + f"amix=inputs={n}:duration=longest[mix]")
            maps = ["-map", "0:v:0", "-map", "[mix]"]
            for i in range(n):
                maps += ["-map", f"[a{i}o]"]
            titles = ["Karışık"] + [TRACK_LABELS.get(t.name, t.name) for t in self.tracks]

        cmd += ["-filter_complex", ";".join(parts)] + maps
        for k, title in enumerate(titles):
            cmd += [f"-metadata:s:a:{k}", f"title={title}"]
        cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", self.audio_bitrate,
                "-movflags", "+faststart", self.out_path]
        subprocess.run(cmd, check=True, creationflags=CREATE_NO_WINDOW)


# ============================================================ dil (çeviri)
# Metinler kodda Türkçe olarak yazılır; t(anahtar, Türkçe) seçili dilde karşılığı varsa onu,
# yoksa Türkçe metni döndürür. Çeviriler lang/<kod>.json dosyalarında tutulur; uygulama
# açılışta bunları SQLite veritabanına (app.db) yazar ve dil seçimini de orada saklar.
SUPPORTED_LANGS = {"tr": "Türkçe", "en": "English"}
DEFAULT_LANG = "tr"
_STRINGS = {}  # seçili dilin anahtar -> metin sözlüğü


def _resource_dir():
    """Kaynak klasörü: geliştirmede proje klasörü, EXE'de PyInstaller'ın açtığı geçici klasör."""
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def _app_db():
    folder = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "EkranSesKaydedici")
    os.makedirs(folder, exist_ok=True)
    con = sqlite3.connect(os.path.join(folder, "app.db"))
    con.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS translations (lang TEXT, key TEXT, text TEXT, "
                "PRIMARY KEY (lang, key))")
    return con


def get_language():
    con = _app_db()
    row = con.execute("SELECT value FROM settings WHERE key = 'lang'").fetchone()
    con.close()
    code = row[0] if row else DEFAULT_LANG
    return code if code in SUPPORTED_LANGS else DEFAULT_LANG


def set_language(code):
    if code not in SUPPORTED_LANGS:
        raise ValueError(f"Desteklenmeyen dil: {code}")
    con = _app_db()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('lang', ?)", (code,))
    con.commit()
    con.close()


def load_language(code):
    """lang/<kod>.json çevirilerini SQLite'a yazar (varsa günceller) ve aktif sözlüğü yükler."""
    con = _app_db()
    path = os.path.join(_resource_dir(), "lang", f"{code}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        con.executemany("INSERT OR REPLACE INTO translations (lang, key, text) VALUES (?, ?, ?)",
                        [(code, k, v) for k, v in data.items()])
        con.commit()
    rows = con.execute("SELECT key, text FROM translations WHERE lang = ?", (code,)).fetchall()
    con.close()
    _STRINGS.clear()
    _STRINGS.update(dict(rows))


def t(key, default):
    """Seçili dildeki metin; yoksa Türkçe varsayılan (default)."""
    return _STRINGS.get(key, default)


# ============================================================ tema (clam)
# Windows'un yerel ttk teması düğme ve sekme renklerini yok sayar; clam tema renklerin tamamını
# uygulamaya izin verir. Koyu palet: koyu gri zemin, kayıt düğmesi kırmızı vurgu.
PAUSE_COLOR = "#f5a524"  # duraklatılmış kayıtta sayaç rengi
THEME = {"bg": "#1e1f22", "panel": "#2b2d31", "field": "#313338", "border": "#3a3d43",
         "fg": "#e6e6e6", "muted": "#9aa0a6", "accent": "#e5484d", "accent_hi": "#f2676b",
         "accent_off": "#6b2a2d", "meter": "#3ba55d", "hover": "#3a3d43", "disabled": "#6b7077",
         # 1.9.0: sol menü ve ayrıntılı yüzeyler
         "side": "#18191c", "nav_hover": "#25272b", "sel": "#3f4147", "border_soft": "#383a40",
         "scroll": "#43464d", "scroll_hi": "#585c63"}


def apply_theme(root):
    """Ana pencere ve alt pencerelere koyu clam temasını uygular."""
    T = THEME
    s = ttk.Style(root)
    s.theme_use("clam")
    root.configure(bg=T["bg"])
    root.option_add("*Toplevel.background", T["bg"])
    root.option_add("*Listbox.background", T["field"])
    root.option_add("*Listbox.foreground", T["fg"])
    root.option_add("*Listbox.selectBackground", T["accent"])
    root.option_add("*Listbox.selectForeground", "white")
    root.option_add("*Listbox.highlightThickness", 0)
    root.option_add("*TCombobox*Listbox.background", T["field"])
    root.option_add("*TCombobox*Listbox.foreground", T["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", T["accent"])
    s.configure(".", background=T["bg"], foreground=T["fg"], fieldbackground=T["field"],
                bordercolor=T["border"], darkcolor=T["bg"], lightcolor=T["bg"],
                troughcolor=T["field"], focuscolor=T["accent"], font=("Segoe UI", 10))
    s.configure("TFrame", background=T["bg"])
    s.configure("TLabel", background=T["bg"], foreground=T["fg"])
    s.configure("Muted.TLabel", background=T["bg"], foreground=T["muted"])
    s.configure("TLabelframe", background=T["bg"], bordercolor=T["border"])
    s.configure("TLabelframe.Label", background=T["bg"], foreground=T["muted"])
    s.configure("TButton", background=T["panel"], foreground=T["fg"], bordercolor=T["border"],
                focusthickness=0, padding=(10, 5))
    s.map("TButton", background=[("active", T["hover"]), ("disabled", T["bg"])],
          foreground=[("disabled", T["disabled"])])
    s.configure("Accent.TButton", background=T["accent"], foreground="white", bordercolor=T["accent"],
                font=("Segoe UI", 11, "bold"), padding=(14, 8))
    s.map("Accent.TButton", background=[("active", T["accent_hi"]), ("disabled", T["accent_off"])],
          foreground=[("disabled", "#c9b3b4")])
    s.configure("TCheckbutton", background=T["bg"], foreground=T["fg"])
    s.map("TCheckbutton", background=[("active", T["bg"])], indicatorbackground=[("selected", T["accent"])])
    s.configure("TEntry", fieldbackground=T["field"], foreground=T["fg"], insertcolor=T["fg"],
                bordercolor=T["border"])
    s.configure("TCombobox", fieldbackground=T["field"], foreground=T["fg"], background=T["panel"],
                arrowcolor=T["fg"], selectbackground=T["field"], selectforeground=T["fg"])
    s.map("TCombobox", fieldbackground=[("readonly", T["field"])], foreground=[("readonly", T["fg"])],
          selectbackground=[("readonly", T["field"])])
    s.configure("TNotebook", background=T["bg"], bordercolor=T["border"], tabmargins=(2, 4, 2, 0))
    s.configure("TNotebook.Tab", background=T["panel"], foreground=T["muted"], padding=(14, 6))
    s.map("TNotebook.Tab", background=[("selected", T["bg"])], foreground=[("selected", T["fg"])])
    s.configure("Horizontal.TProgressbar", troughcolor=T["field"], background=T["meter"],
                bordercolor=T["field"], lightcolor=T["meter"], darkcolor=T["meter"])
    s.configure("Horizontal.TScale", background=T["bg"], troughcolor=T["field"], sliderlength=14)

    # --- 1.9.0 görünümü: ince kaydırma çubuğu, odak çerçevesiz kayıt düğmesi, özel onay kutusu göstergesi
    s.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    s.configure("Vertical.TScrollbar", background=T["scroll"], troughcolor=T["bg"], bordercolor=T["bg"],
                lightcolor=T["scroll"], darkcolor=T["scroll"], arrowsize=0, gripcount=0, width=8)
    s.map("Vertical.TScrollbar", background=[("active", T["scroll_hi"]), ("pressed", T["scroll_hi"])])
    s.layout("Accent.TButton", [("Button.border", {"sticky": "nswe", "border": "1", "children": [
        ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})])
    s.element_create("cb.indicator", "image", *_checkbox_images(),
                     ("disabled selected", _KEEP_IMG["dis_on"]), ("disabled", _KEEP_IMG["dis_off"]),
                     ("selected", _KEEP_IMG["on"]), ("active", _KEEP_IMG["hover"]))
    s.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
        ("cb.indicator", {"side": "left", "sticky": ""}),
        ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
            ("Checkbutton.label", {"sticky": "nswe"})]})]})])
    s.configure("Bar.TLabel", background=T["side"], foreground=T["muted"])
    s.configure("Dock.Time.TLabel", background=T["side"], foreground=T["fg"], font=("Consolas", 14, "bold"))
    s.configure("Dock.Muted.TLabel", background=T["side"], foreground=T["muted"], font=("Segoe UI", 9))
    s.configure("Card.TFrame", background=T["panel"])
    s.configure("Card.TLabel", background=T["panel"], foreground=T["fg"])
    s.configure("Card.Title.TLabel", background=T["panel"], foreground=T["fg"], font=("Segoe UI", 11, "bold"))
    s.configure("Card.TCheckbutton", background=T["panel"], foreground=T["fg"])
    s.configure("Mode.TButton", background=T["field"], foreground=T["fg"], bordercolor=T["border_soft"],
                padding=(12, 9), anchor="w")
    s.map("Mode.TButton", background=[("active", T["nav_hover"])], bordercolor=[("active", T["accent"])])
    root.option_add("*TCombobox*Listbox.selectBackground", T["sel"])
    root.option_add("*TCombobox*Listbox.selectForeground", T["fg"])


_KEEP_IMG = {}  # özel PhotoImage'ler çöp toplayıcıya kaptırılmasın diye burada tutulur


def _checkbox_images():
    """Onay kutusu için boş, üzerine gelmiş, seçili ve pasif 16x16 PhotoImage'leri üretir."""
    from PIL import Image, ImageDraw, ImageTk
    T = THEME

    def make(fill, border, tick=None):
        img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, 15, 15], fill=fill, outline=border)
        if tick:
            d.line([(4, 8), (7, 11), (12, 5)], fill=tick, width=2)
        return ImageTk.PhotoImage(img)

    _KEEP_IMG["off"] = make(T["panel"], "#5c5f66")
    _KEEP_IMG["hover"] = make("#35373c", "#80848e")
    _KEEP_IMG["on"] = make(T["accent"], T["accent"], tick="white")
    _KEEP_IMG["dis_off"] = make("#232428", T["border_soft"])
    _KEEP_IMG["dis_on"] = make(T["accent_off"], T["accent_off"], tick="#c9b3b4")
    return (_KEEP_IMG["off"],)


def _dark_titlebar(root):
    """Windows'ta pencere başlık çubuğunu koyu yapar (DWM). Desteklenmiyorsa sessizce atlanır."""
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (yeni ve eski Windows 10 sürümleri)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
        caption = ctypes.c_int(0x1C1918)  # #18191c, COLORREF (BGR); Windows 11'de başlık rengi
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
    except Exception:
        pass


# ============================================================ google drive
# Google Cloud'da oluşturulan Masaüstü uygulaması OAuth istemcisi. Boşsa Drive özelliği kapalıdır.
GOOGLE_CLIENT_ID = ""
GOOGLE_CLIENT_SECRET = ""
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]  # yalnızca uygulamanın yüklediği dosyalar
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def parse_emails(text):
    """Virgül, noktalı virgül veya boşlukla ayrılmış adresleri listeler. Geçersizse ValueError."""
    emails = [e.strip() for e in re.split(r"[,;\s]+", text) if e.strip()]
    if not emails:
        raise ValueError("En az bir e-posta adresi girin.")
    bad = [e for e in emails if not EMAIL_RE.match(e)]
    if bad:
        raise ValueError("Geçersiz e-posta adresi: " + ", ".join(bad))
    return emails


def _data_dir():
    folder = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "EkranSesKaydedici")
    os.makedirs(folder, exist_ok=True)
    return folder


GOOGLE_AUTH_DEFAULTS = {"auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token",
                        "redirect_uris": ["http://localhost"]}


def google_client_path():
    return os.path.join(_data_dir(), "google_client.json")


def google_client_config():
    """OAuth istemcisi. Önce google_client.json (Google Cloud'dan indirilen 'Masaüstü uygulaması' dosyası),
    yoksa koddaki sabitler. Hiçbiri yoksa None."""
    path = google_client_path()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        cfg = data.get("installed")
        if not cfg or not cfg.get("client_id") or not cfg.get("client_secret"):
            raise ValueError("google_client.json içinde 'installed' bölümünde client_id ve client_secret olmalı.")
        return {**GOOGLE_AUTH_DEFAULTS, **cfg}
    if GOOGLE_CLIENT_ID:
        return {**GOOGLE_AUTH_DEFAULTS, "client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET}
    return None


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_protect(data):
    """Veriyi Windows DPAPI ile şifreler: yalnızca bu Windows kullanıcısı çözebilir."""
    return _dpapi(data, protect=True)


def dpapi_unprotect(data):
    return _dpapi(data, protect=False)


def _dpapi(data, protect):
    if sys.platform != "win32":
        raise RuntimeError("DPAPI yalnızca Windows'ta kullanılabilir.")
    buf = ctypes.create_string_buffer(data, len(data))  # çağrı bitene kadar yaşamalı
    blob_in = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _drive_token_path():
    return os.path.join(_data_dir(), "drive_token.bin")  # DPAPI ile şifreli


def _load_drive_token():
    from google.oauth2.credentials import Credentials
    path = _drive_token_path()
    if os.path.exists(path):
        with open(path, "rb") as f:
            info = json.loads(dpapi_unprotect(f.read()).decode("utf-8"))
        return Credentials.from_authorized_user_info(info, DRIVE_SCOPES)
    legacy = os.path.join(_data_dir(), "drive_token.json")  # eski sürümün düz metin dosyası: taşınır, silinir
    if os.path.exists(legacy):
        creds = Credentials.from_authorized_user_file(legacy, DRIVE_SCOPES)
        _save_drive_token(creds)
        os.remove(legacy)
        return creds
    return None


def _save_drive_token(creds):
    tmp = _drive_token_path() + ".tmp"
    with open(tmp, "wb") as f:
        f.write(dpapi_protect(creds.to_json().encode("utf-8")))
    os.replace(tmp, _drive_token_path())


def drive_setup_hint():
    return ("Google istemci dosyası bulunamadı. Google Cloud'da oluşturduğunuz 'Masaüstü uygulaması' "
            "OAuth dosyasını şu adla kaydedin:\n" + google_client_path())


def drive_credentials():
    """Kayıtlı oturumu kullanır ya da yeniler; gerekirse tarayıcıda Google girişi başlatır."""
    from google.auth.transport.requests import Request
    from google_auth_oauthlib.flow import InstalledAppFlow

    cfg = google_client_config()
    if cfg is None:
        raise RuntimeError(drive_setup_hint())
    creds = _load_drive_token()
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:
            creds = None  # yenileme reddedildi (ör. iptal edilmiş erişim): yeniden giriş
    if not (creds and creds.valid):
        flow = InstalledAppFlow.from_client_config({"installed": cfg}, DRIVE_SCOPES)
        creds = flow.run_local_server(port=0)
    _save_drive_token(creds)
    return creds


def upload_and_share(service, path, share_emails, progress=None):
    """Dosyayı Drive'a yükler ve yalnızca verilen adreslere okuma izni verir.

    'anyone' izni verilmez. Dönüş: (bağlantı, izin verilemeyen adresler [(adres, hata)]).
    Bir adresin izni başarısız olsa da yüklenen dosyanın bağlantısı döndürülür.
    """
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(path, mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
    request = service.files().create(body={"name": os.path.basename(path)}, media_body=media,
                                     fields="id, webViewLink")
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status and progress:
            progress(status.progress())
    file_id = response["id"]
    failed = []
    for email in share_emails:
        try:
            service.permissions().create(
                fileId=file_id, body={"type": "user", "role": "reader", "emailAddress": email},
                sendNotificationEmail=True, fields="id").execute()
        except Exception as e:
            failed.append((email, str(e)))
    return response.get("webViewLink"), failed


def drive_upload(path, share_emails, progress=None):
    from googleapiclient.discovery import build

    service = build("drive", "v3", credentials=drive_credentials(), cache_discovery=False)
    return upload_and_share(service, path, share_emails, progress)


# ============================================================ güncelleme
# Sürüm bilgi dosyası (JSON: {"version", "url", "sha256"}). Boşsa güncelleme denetimi kapalıdır.
UPDATE_MANIFEST_URL = "https://github.com/SHapeloglu/FeeScreenRec/releases/latest/download/latest.json"


def parse_version(text):
    """'1.2.3' -> (1, 2, 3). Sayı içermeyen metin için (0,)."""
    parts = tuple(int(p) for p in re.findall(r"\d+", str(text))[:3])
    return parts or (0,)


def check_manifest(info, current=None):
    """Sürüm bilgisini doğrular. Yeni sürüm varsa info'yu, yoksa None döndürür."""
    current = APP_VERSION if current is None else current
    for key in ("version", "url", "sha256"):
        if not info.get(key):
            raise ValueError(f"Sürüm bilgisinde '{key}' eksik.")
    if not str(info["url"]).lower().startswith("https://"):
        raise ValueError("Kurulum adresi https:// ile başlamalı.")
    if len(str(info["sha256"])) != 64:
        raise ValueError("Geçersiz SHA-256 özeti.")
    return info if parse_version(info["version"]) > parse_version(current) else None


def fetch_update_info(url, timeout=10):
    """Sürüm bilgi dosyasını indirir ve doğrular. Yeni sürüm yoksa None."""
    if not url.lower().startswith("https://"):
        raise ValueError("Güncelleme adresi https:// ile başlamalı.")
    req = urllib.request.Request(url, headers={"User-Agent": f"EkranSesKaydedici/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        info = json.loads(r.read(64 * 1024).decode("utf-8"))
    return check_manifest(info)


def download_update(info, dst, timeout=60, progress=None):
    """Kurulum dosyasını indirir; SHA-256 özeti tutmazsa dosyayı siler ve ValueError verir.

    progress(indirilen_bayt, toplam_bayt) çağrılır (toplam bilinmiyorsa 0). Arka plan iş parçacığında çalışır.
    """
    h = hashlib.sha256()
    with urllib.request.urlopen(info["url"], timeout=timeout) as r, open(dst, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if h.hexdigest() != str(info["sha256"]).lower():
        os.remove(dst)
        raise ValueError("İndirilen dosyanın özeti eşleşmiyor; kurulum iptal edildi.")
    return dst


# ============================================================ kırpma
def parse_time(text):
    """'SS', 'MM:SS' veya 'HH:MM:SS(.ms)' biçimini saniyeye çevirir. Geçersizse ValueError."""
    parts = text.strip().replace(",", ".").split(":")
    if not 1 <= len(parts) <= 3:
        raise ValueError(text)
    secs = 0.0
    for p in parts:
        secs = secs * 60 + float(p)
    return secs


def format_time(sec):
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    return f"{h:02d}:{m:02d}:{sec % 60:05.2f}"


def media_info(path):
    """(süre_sn, genişlik, yükseklik, ses_izi_sayısı) bilgisini ffmpeg -i çıktısından okur."""
    out = subprocess.run([ffmpeg_exe(), "-i", path], capture_output=True, text=True,
                         creationflags=CREATE_NO_WINDOW).stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if not m:
        raise RuntimeError("Dosyanın süresi okunamadı.")
    duration = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    v = re.search(r"Video:[^\n]*?,\s(\d{2,5})x(\d{2,5})", out)
    width, height = (int(v[1]), int(v[2])) if v else (1280, 720)
    audio = sum(1 for line in out.splitlines() if "Audio:" in line)
    return duration, width & ~1, height & ~1, audio



def save_zoom_clicks(path, data):
    """Kaydın tıklama bilgisini (otomatik zoom için) uygulama veritabanında saklar."""
    con = _app_db()
    con.execute("CREATE TABLE IF NOT EXISTS zoom_clicks (path TEXT PRIMARY KEY, data TEXT)")
    con.execute("INSERT OR REPLACE INTO zoom_clicks (path, data) VALUES (?, ?)",
                (os.path.normcase(os.path.abspath(path)), json.dumps(data)))
    con.commit()
    con.close()


def load_zoom_clicks(path):
    con = _app_db()
    con.execute("CREATE TABLE IF NOT EXISTS zoom_clicks (path TEXT PRIMARY KEY, data TEXT)")
    row = con.execute("SELECT data FROM zoom_clicks WHERE path = ?",
                      (os.path.normcase(os.path.abspath(path)),)).fetchone()
    con.close()
    return json.loads(row[0]) if row else None


def forget_zoom_clicks(path):
    con = _app_db()
    con.execute("CREATE TABLE IF NOT EXISTS zoom_clicks (path TEXT PRIMARY KEY, data TEXT)")
    con.execute("DELETE FROM zoom_clicks WHERE path = ?", (os.path.normcase(os.path.abspath(path)),))
    con.commit()
    con.close()


def send_to_recycle_bin(path):
    """Dosyayı Geri Dönüşüm Kutusu'na taşır (kalıcı silmez). Başarılıysa True."""
    if sys.platform != "win32":
        return False

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
                    ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]

    op = SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0"  # çift sıfırla biten liste
    op.fFlags = 0x40 | 0x10 | 0x04 | 0x400  # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
    shell32 = ctypes.WinDLL("shell32")
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
    return shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not os.path.exists(path)


def video_fps(path):
    out = subprocess.run([ffmpeg_exe(), "-i", path], capture_output=True, text=True,
                         creationflags=CREATE_NO_WINDOW).stderr
    m = re.search(r"Video:.*?(\d+(?:\.\d+)?) fps", out)
    return float(m[1]) if m else 30.0


ZOOM_FACTOR = 1.8  # tıklamada yakınlaştırma oranı
ZOOM_LEAD = 0.35  # tıklamadan bu kadar önce yakınlaşmaya başlar (sn)
ZOOM_HOLD = 1.6  # tıklamadan sonra bu kadar yakın kalır (sn)


def zoom_plan(clicks, n_frames, fps, width, height, factor=ZOOM_FACTOR):
    """Her kare için (oran, merkez_x, merkez_y) üretir: tıklamalarda yumuşakça yakınlaşır, sonra uzaklaşır."""
    clicks = sorted(clicks)
    dt = 1.0 / fps
    kz = 1 - np.exp(-dt / 0.18)  # yakınlaşma yumuşatması
    kc = 1 - np.exp(-dt / 0.25)  # kaydırma yumuşatması
    z, cx, cy = 1.0, width / 2, height / 2
    j = 0
    active = None
    plan = []
    for i in range(n_frames):
        ft = i * dt
        while j < len(clicks) and clicks[j][0] - ZOOM_LEAD <= ft:
            active = clicks[j]
            j += 1
        if active is not None and ft <= active[0] + ZOOM_HOLD:
            tz, tx, ty = factor, active[1], active[2]
        else:
            tz, tx, ty = 1.0, cx, cy
        if z < 1.02 and tz > 1.0:
            cx, cy = tx, ty  # tam görünümden yakınlaşırken doğrudan tıklanan yere odaklan
        z += (tz - z) * kz
        cx += (tx - cx) * kc
        cy += (ty - cy) * kc
        plan.append((z, cx, cy))
    return plan


def build_auto_zoom(src, dst, clicks, quality=DEFAULT_QUALITY, progress=None):
    """Kaydı, tıklamaların olduğu anlarda o noktaya yakınlaşarak yeniden kodlar. Ses izleri aynen kopyalanır."""
    duration, W, H, n_audio = media_info(src)
    fps = video_fps(src)
    n_frames = max(1, int(round(duration * fps)))
    plan = zoom_plan(clicks, n_frames, fps, W, H)
    prof = QUALITY_PROFILES.get(quality, QUALITY_PROFILES[DEFAULT_QUALITY])
    dec = subprocess.Popen([ffmpeg_exe(), "-loglevel", "error", "-i", src, "-vf", f"scale={W}:{H}",
                            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                           stdout=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
    enc_cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
               "-s", f"{W}x{H}", "-r", f"{fps:g}", "-i", "-", "-i", src, "-map", "0:v"]
    if n_audio:
        enc_cmd += ["-map", "1:a", "-c:a", "copy"]
    enc_cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(prof["cpu"]), "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", dst]
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
    size = W * H * 3
    i = 0
    try:
        while True:
            buf = dec.stdout.read(size)
            if len(buf) < size:
                break
            z, cx, cy = plan[min(i, len(plan) - 1)]
            if z > 1.003:
                frame = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
                cw, ch = W / z, H / z
                x0 = min(max(cx - cw / 2, 0), W - cw)
                y0 = min(max(cy - ch / 2, 0), H - ch)
                crop = frame[int(y0):int(y0 + ch), int(x0):int(x0 + cw)]
                buf = cv2.resize(crop, (W, H), interpolation=cv2.INTER_LINEAR).tobytes()
            enc.stdin.write(buf)
            i += 1
            if progress and i % 15 == 0:
                progress(min(1.0, i / n_frames))
    finally:
        dec.stdout.close()
        dec.wait()
        try:
            enc.stdin.close()
        except OSError:
            pass
        enc.wait()
    if enc.returncode != 0 or i == 0:
        raise RuntimeError("ffmpeg kodlama hatası")
    return dst


def exclude_from_capture(widget, no_activate=False):
    """Pencereyi ekran yakalamasından dışlar (kayda girmez). no_activate: tıklanınca odak almaz."""
    if sys.platform != "win32":
        return False
    u32 = ctypes.WinDLL("user32")
    u32.GetAncestor.restype = ctypes.c_void_p
    u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    u32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    u32.SetWindowDisplayAffinity.restype = ctypes.c_int
    hwnd = u32.GetAncestor(widget.winfo_id(), 2)  # GA_ROOT
    if no_activate:
        u32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        style = u32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
        u32.SetWindowLongW(hwnd, -20, style | 0x08000000)  # WS_EX_NOACTIVATE
    return bool(u32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))


def copy_image_to_clipboard(img):
    """PIL görüntüsünü Windows panosuna (CF_DIB) kopyalar. Başarılıysa True."""
    if sys.platform != "win32":
        return False
    import io
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    data = buf.getvalue()[14:]  # BMP dosya başlığı atılır; kalan DIB'dir
    k32 = ctypes.WinDLL("kernel32")
    u32 = ctypes.WinDLL("user32")
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k32.GlobalFree.argtypes = [ctypes.c_void_p]
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    u32.SetClipboardData.restype = ctypes.c_void_p
    h = k32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    if not h:
        return False
    p = k32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    k32.GlobalUnlock(h)
    if not u32.OpenClipboard(None):
        k32.GlobalFree(h)
        return False
    try:
        u32.EmptyClipboard()
        if not u32.SetClipboardData(8, h):  # CF_DIB; başarılıysa bellek panoya geçer
            k32.GlobalFree(h)
            return False
    finally:
        u32.CloseClipboard()
    return True


def export_gif(src, dst, fps=12, width=800):
    """MP4'ü paylaşmaya uygun GIF'e çevirir (en fazla `width` px genişlik, kendi renk paleti)."""
    vf = (f"fps={fps},scale='min({width},iw)':-2:flags=lanczos,split[a][b];"
          "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4")
    subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", src, "-vf", vf, "-an", dst],
                   check=True, creationflags=CREATE_NO_WINDOW)


TRACK_TITLES_3 = ["Karışık", "Sistem", "Mikrofon"]  # kayıtta üretilen üç ses izinin adları


EFFECT_TYPES = ("blur", "text", "arrow")  # düzenleyicideki efekt türleri
TEXT_EFFECT_COLOR = "white"


def _ff_path(p):
    """Bir dosya yolunu ffmpeg filtre argümanında güvenle kullanılacak biçime çevirir (Windows'ta ':' kaçışı)."""
    return p.replace("\\", "/").replace(":", "\\:")


def _font_path():
    windir = os.environ.get("WINDIR", r"C:\Windows")
    for name in ("arial.ttf", "segoeui.ttf", "calibri.ttf"):
        p = os.path.join(windir, "Fonts", name)
        if os.path.exists(p):
            return p
    raise RuntimeError("Metin efekti için yazı tipi bulunamadı (Arial, Segoe UI veya Calibri gerekli).")


def normalize_effects(effects, W, H):
    """Efektleri çıktı karesine sığdırır: geçersiz olanları atar, blur kutularını çift piksele ve kareye kırpar.

    Her efekt: {"type": "blur", "x", "y", "w", "h", "start", "end"} ya da
    {"type": "text", "text", "x", "y", "size", "start", "end"}. start/end çıktı zamanıdır (sn).
    """
    out = []
    for ef in effects:
        kind = ef.get("type")
        s, e = float(ef.get("start", 0)), float(ef.get("end", 0))
        if kind not in EFFECT_TYPES or not (0 <= s < e):
            continue
        if kind == "blur":
            x = max(0, min(int(ef["x"]), W - 2)) & ~1
            y = max(0, min(int(ef["y"]), H - 2)) & ~1
            w = min(int(ef["w"]), W - x) & ~1
            h = min(int(ef["h"]), H - y) & ~1
            if w < 2 or h < 2:
                continue
            out.append({"type": "blur", "x": x, "y": y, "w": w, "h": h, "start": s, "end": e})
        elif kind == "arrow":
            x1, y1 = max(0, min(int(ef["x"]), W - 1)), max(0, min(int(ef["y"]), H - 1))
            x2, y2 = max(0, min(int(ef["x2"]), W - 1)), max(0, min(int(ef["y2"]), H - 1))
            if (x1, y1) == (x2, y2):
                continue
            out.append({"type": "arrow", "x": x1, "y": y1, "x2": x2, "y2": y2, "start": s, "end": e})
        else:
            text = str(ef.get("text", "")).strip()
            if not text:
                continue
            out.append({"type": "text", "text": text, "x": max(0, int(ef["x"])), "y": max(0, int(ef["y"])),
                        "size": max(8, min(int(ef.get("size", 40)), 300)), "start": s, "end": e})
    return out


def arrow_png(path, x1, y1, x2, y2):
    """Kırmızı bir ok çizen şeffaf PNG yazar. Döner: PNG'nin çıktı karesindeki sol üst köşesi (x, y)."""
    import math
    from PIL import Image, ImageDraw
    margin = 18
    ox = max(0, min(x1, x2) - margin)
    oy = max(0, min(y1, y2) - margin)
    w = max(x1, x2) + margin - ox
    h = max(y1, y2) + margin - oy
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    p1, p2 = (x1 - ox, y1 - oy), (x2 - ox, y2 - oy)
    color = (255, 40, 40, 255)
    d.line([p1, p2], fill=color, width=6)
    ang = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    head_len, spread = 28, math.radians(28)
    d.polygon([p2,
               (p2[0] - head_len * math.cos(ang - spread), p2[1] - head_len * math.sin(ang - spread)),
               (p2[0] - head_len * math.cos(ang + spread), p2[1] - head_len * math.sin(ang + spread))], fill=color)
    img.save(path)
    return ox, oy


def effect_chain(effects, tmpdir, first_input, total, label_in="vcat", label_out="vout"):
    """Efektleri ffmpeg filter_complex parçalarına çevirir (girdi [label_in], çıktı [label_out]).

    Döner: (filtre_parçaları, ek_girdiler). Ok efektleri için PNG'ler ek girdi olarak eklenir; ek girdilerin
    indeksi first_input'tan başlar, total toplam çıktı süresidir (sn).
    Metin, tmpdir içindeki bir dosyadan okunur; böylece metindeki özel karakterler filtreyi bozmaz.
    """
    font = _ff_path(_font_path())
    parts = []
    extra = []  # ffmpeg girdi argümanları (-loop, -t, -i, png)
    n_img = 0
    cur = label_in
    for i, ef in enumerate(effects):
        nxt = f"vfx{i}" if i < len(effects) - 1 else label_out
        en = f"enable='between(t,{ef['start']:.3f},{ef['end']:.3f})'"
        if ef["type"] == "arrow":
            png = os.path.join(tmpdir, f"arrow{i}.png")
            ox, oy = arrow_png(png, ef["x"], ef["y"], ef["x2"], ef["y2"])
            idx = first_input + n_img
            n_img += 1
            extra += ["-loop", "1", "-t", f"{total:.3f}", "-i", png]
            parts.append(f"[{cur}][{idx}:v]overlay={ox}:{oy}:{en}[{nxt}]")
        elif ef["type"] == "blur":
            # Küçültüp yeniden büyütmek, boyuta göre güçlü ve güvenilir bir bulanıklık verir.
            sw, sh = max(2, (ef["w"] // 8) & ~1), max(2, (ef["h"] // 8) & ~1)
            parts.append(f"[{cur}]split[bs{i}][bt{i}];"
                         f"[bt{i}]crop={ef['w']}:{ef['h']}:{ef['x']}:{ef['y']},"
                         f"scale={sw}:{sh},scale={ef['w']}:{ef['h']}[bb{i}];"
                         f"[bs{i}][bb{i}]overlay={ef['x']}:{ef['y']}:{en}[{nxt}]")
        else:
            tf = os.path.join(tmpdir, f"text{i}.txt")
            with open(tf, "w", encoding="utf-8") as f:
                f.write(ef["text"])
            parts.append(f"[{cur}]drawtext=fontfile='{font}':textfile='{_ff_path(tf)}':expansion=none:"
                         f"x={ef['x']}:y={ef['y']}:fontsize={ef['size']}:fontcolor={TEXT_EFFECT_COLOR}:"
                         f"borderw=3:bordercolor=black:{en}[{nxt}]")
        cur = nxt
    return parts, extra


def build_edit(segments, dst, quality=DEFAULT_QUALITY, effects=None):
    """segments: [(kaynak, başlangıç, bitiş), ...] sırayla birleştirilip yeniden kodlanır.

    Tüm ses izleri korunur (kaynaklar arasında en az ses izi sayısı kadar). Çıktı, ilk parçanın
    çözünürlüğünde olur; diğer kaynaklar buna ölçeklenir. effects: çıktı zamanına göre bulanıklaştırma
    ve metin efektleri (bkz. normalize_effects). Döner: (genişlik, yükseklik).
    """
    infos = {}
    for src, _, _ in segments:
        if src not in infos:
            infos[src] = media_info(src)
    _, W, H, _ = infos[segments[0][0]]
    n_audio = min(info[3] for info in infos.values())

    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error"]
    index = {}
    for src in infos:
        index[src] = len(index)
        cmd += ["-i", src]

    eff = normalize_effects(effects or [], W, H)
    N = len(segments)
    parts = []
    for k, (src, s, e) in enumerate(segments):
        i = index[src]
        parts.append(f"[{i}:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS,fps=30,"
                     f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
                     f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{k}]")
        for ai in range(n_audio):  # 'ai': çeviri fonksiyonu t() gölgelenmesin
            parts.append(f"[{i}:a:{ai}]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
                         f"aformat=sample_fmts=fltp:channel_layouts=stereo:sample_rates=48000[a{k}_{ai}]")
    vlab = "vcat" if eff else "vout"  # efekt varsa birleşik görüntü efekt zincirine girer
    parts.append("".join(f"[v{k}]" for k in range(N)) + f"concat=n={N}:v=1:a=0[{vlab}]")
    maps = ["-map", "[vout]"]
    for ai in range(n_audio):
        parts.append("".join(f"[a{k}_{ai}]" for k in range(N)) + f"concat=n={N}:v=0:a=1[aout{ai}]")
        maps += ["-map", f"[aout{ai}]"]
    tmpdir = tempfile.mkdtemp(prefix="fsr_fx_") if eff else None
    extra_inputs = []
    if eff:
        fx_parts, extra_inputs = effect_chain(eff, tmpdir, first_input=len(infos),
                                              total=sum(e - s for _, s, e in segments))
        parts.extend(fx_parts)

    titles = TRACK_TITLES_3 if n_audio == 3 else [f"{t('track.n', 'Ses')} {i + 1}" for i in range(n_audio)]
    cmd += extra_inputs  # ok efektlerinin PNG girdileri (kaynak girdilerinden sonra)
    cmd += ["-filter_complex", ";".join(parts)] + maps
    for ai in range(n_audio):
        cmd += [f"-metadata:s:a:{ai}", f"title={titles[ai]}"]
    prof = QUALITY_PROFILES.get(quality, QUALITY_PROFILES[DEFAULT_QUALITY])
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(prof["cpu"]), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", prof["audio"], "-movflags", "+faststart", dst]
    try:
        subprocess.run(cmd, check=True, creationflags=CREATE_NO_WINDOW)
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)
    return W, H


def edit_zoom_data(segments, W, H):
    """Birleştirilmiş/kırpılmış çıktının otomatik zoom verisini, kaynak tıklamalarından üretir.

    Her tıklama, parçası çıktıda başladığı andan itibaren aynı göreli zamanda kalır (parça ofseti eklenir),
    koordinatları ise kaynak karesinden çıktı karesine ölçeklenir (build_edit ile aynı sığdırma ve ortalama).
    Hiçbir kaynakta tıklama verisi yoksa None döner.
    """
    out = []
    found = False
    offset = 0.0
    cache = {}
    for src, s, e in segments:
        if src not in cache:
            cache[src] = load_zoom_clicks(src)
        data = cache[src]
        if data is not None:
            found = True
            w, h = data["w"], data["h"]
            k = min(W / w, H / h)
            ox, oy = (W - w * k) / 2, (H - h * k) / 2
            for t_, x, y in data["clicks"]:
                if s <= t_ < e:
                    out.append((round(offset + (t_ - s), 3), round(x * k + ox, 1), round(y * k + oy, 1)))
        offset += e - s
    return {"w": W, "h": H, "clicks": sorted(out)} if found else None


class TrimWindow(tk.Toplevel):
    """Kayıt düzenleyici: bir veya daha fazla MP4'ten parçalar seçip tek dosyada sırayla birleştirir.

    Her parçanın kendi kaynağı, başlangıcı ve bitişi vardır; bu sayede tek kaynağı kesmek,
    birden çok kesim yapmak ve farklı kayıtları birleştirmek aynı ekrandan yapılır.
    """

    def __init__(self, master, initial_path=None):
        super().__init__(master)
        self.title(t("trim.title", "Kayıt Düzenle (Kırp / Birleştir)"))
        self.resizable(False, False)
        self.transient(master)
        self.sources = {}  # kaynak yolu -> süre (sn)
        self.segments = []  # [(kaynak_yolu, başlangıç_sn, bitiş_sn)] çalma sırasına göre
        self.src_var = tk.StringVar(value="")
        self.start_var = tk.StringVar(value="00:00:00.00")
        self.end_var = tk.StringVar(value="00:00:00.00")
        self.info_var = tk.StringVar(value=t("trim.info0", "Önce bir kayıt kaynağı ekleyin."))

        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        pad = {"padx": 6, "pady": 4}
        ttk.Label(frm, text=t("trim.source", "Kaynak:")).grid(row=0, column=0, sticky="w", **pad)
        self.src_combo = ttk.Combobox(frm, textvariable=self.src_var, state="readonly", width=50)
        self.src_combo.grid(row=0, column=1, **pad)
        self.src_combo.bind("<<ComboboxSelected>>", lambda e: self._on_source_change())
        ttk.Button(frm, text=t("trim.add_source", "Kaynak ekle..."), command=self._browse).grid(row=0, column=2, **pad)

        ttk.Label(frm, text=t("trim.start", "Başlangıç:")).grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.start_var, width=16).grid(row=1, column=1, sticky="w", **pad)
        ttk.Label(frm, text=t("trim.end", "Bitiş:")).grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.end_var, width=16).grid(row=2, column=1, sticky="w", **pad)
        ttk.Button(frm, text=t("trim.add_seg", "Parça ekle"), command=self._add_segment).grid(row=2, column=2, **pad)
        ttk.Label(frm, text=t("trim.hint", "Saniye (12.5) veya SS:SS / DD:SS.ms biçiminde girin."),
                  foreground="gray").grid(row=3, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(frm, textvariable=self.info_var).grid(row=4, column=0, columnspan=3, sticky="w", **pad)

        ttk.Label(frm, text=t("trim.segs", "Parçalar (bu sırayla birleştirilir):")).grid(
            row=5, column=0, columnspan=3, sticky="w", **pad)
        self.listbox = tk.Listbox(frm, height=8, width=70)
        self.listbox.grid(row=6, column=0, columnspan=2, sticky="nsew", **pad)
        side = ttk.Frame(frm)
        side.grid(row=6, column=2, sticky="n", **pad)
        ttk.Button(side, text=t("btn.up", "Yukarı"), command=lambda: self._move(-1)).pack(fill="x", pady=2)
        ttk.Button(side, text=t("btn.down", "Aşağı"), command=lambda: self._move(1)).pack(fill="x", pady=2)
        ttk.Button(side, text=t("btn.delete", "Sil"), command=self._remove).pack(fill="x", pady=2)
        ttk.Button(side, text=t("btn.clear", "Temizle"), command=self._clear).pack(fill="x", pady=2)

        # --- Efektler: çıktı zamanına göre bulanıklaştırma kutusu ve metin
        self.effects = []  # efektler (çıktı koordinatları, bkz. normalize_effects)
        self.fx_labels = {"blur": t("fx.blur", "Bulanıklaştır"), "text": t("fx.text", "Metin"),
                          "arrow": t("fx.arrow", "Ok")}
        self.fx_type_var = tk.StringVar(value=self.fx_labels["blur"])
        self.fx_vars = {k: tk.StringVar(value=d) for k, d in [
            ("x", "0"), ("y", "0"), ("w", "160"), ("h", "60"), ("text", ""), ("size", "40"),
            ("x2", "0"), ("y2", "0"), ("start", "0"), ("end", "2")]}
        fx = ttk.LabelFrame(frm, text=t("trim.fx_frame", "Efektler (çıktı zamanına göre)"), padding=6)
        fx.grid(row=7, column=0, columnspan=3, sticky="ew", **pad)
        ttk.Combobox(fx, textvariable=self.fx_type_var, state="readonly", width=14,
                     values=list(self.fx_labels.values())).grid(row=0, column=0, sticky="w", padx=4, pady=2)
        ttk.Label(fx, text=t("fx.xy", "x / y (px):")).grid(row=0, column=1, sticky="e", padx=4)
        ttk.Entry(fx, textvariable=self.fx_vars["x"], width=6).grid(row=0, column=2, sticky="w")
        ttk.Entry(fx, textvariable=self.fx_vars["y"], width=6).grid(row=0, column=3, sticky="w", padx=(2, 8))
        ttk.Label(fx, text=t("fx.wh", "w / h (px):")).grid(row=1, column=1, sticky="e", padx=4)
        ttk.Entry(fx, textvariable=self.fx_vars["w"], width=6).grid(row=1, column=2, sticky="w")
        ttk.Entry(fx, textvariable=self.fx_vars["h"], width=6).grid(row=1, column=3, sticky="w", padx=(2, 8))
        ttk.Label(fx, text=t("fx.text", "Metin")+":").grid(row=2, column=0, sticky="w", padx=4)
        ttk.Entry(fx, textvariable=self.fx_vars["text"], width=22).grid(row=2, column=1, columnspan=2, sticky="w", padx=4)
        ttk.Label(fx, text=t("fx.size", "Boyut:")).grid(row=2, column=3, sticky="e", padx=4)
        ttk.Entry(fx, textvariable=self.fx_vars["size"], width=6).grid(row=2, column=4, sticky="w")
        ttk.Label(fx, text=t("fx.arrow_end", "Ok ucu x / y (px):")).grid(row=3, column=0, sticky="w", padx=4)
        ttk.Entry(fx, textvariable=self.fx_vars["x2"], width=6).grid(row=3, column=1, sticky="w", padx=4)
        ttk.Entry(fx, textvariable=self.fx_vars["y2"], width=6).grid(row=3, column=2, sticky="w", padx=4)
        ttk.Label(fx, text=t("fx.span", "Başlangıç / bitiş (sn):")).grid(row=4, column=0, sticky="w", padx=4)
        ttk.Entry(fx, textvariable=self.fx_vars["start"], width=8).grid(row=4, column=1, sticky="w", padx=4)
        ttk.Entry(fx, textvariable=self.fx_vars["end"], width=8).grid(row=4, column=2, sticky="w", padx=4)
        ttk.Button(fx, text=t("fx.add", "Efekt ekle"), command=self._add_effect).grid(row=4, column=3, columnspan=2, sticky="w", padx=4)
        self.fx_list = tk.Listbox(fx, height=4, width=60)
        self.fx_list.grid(row=5, column=0, columnspan=4, sticky="nsew", padx=4, pady=2)
        ttk.Button(fx, text=t("btn.delete", "Sil"), command=self._remove_effect).grid(row=5, column=4, sticky="n", padx=4)
        ttk.Button(fx, text=t("fx.preview", "Önizleme (fareyle seç)"), command=self._open_preview).grid(
            row=6, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Label(fx, text=t("fx.hint", "Koordinatlar çıktı karesinin pikselleridir. Önizlemede fareyle sürükleyerek "
                                        "alanı seçebilirsiniz. Bulanıklaştırma hassas bilgiyi gizler; metin ve ok açıklama ekler."),
                  foreground="gray", wraplength=520, justify="left").grid(row=7, column=0, columnspan=5, sticky="w", padx=4)

        btns = ttk.Frame(frm)
        btns.grid(row=8, column=0, columnspan=3, pady=8)
        self.small_var = tk.BooleanVar(value=False)  # küçük boyutta kaydet (yeniden kodlar)
        ttk.Checkbutton(btns, text=t("chk.small", "Küçük boyut"), variable=self.small_var).pack(side="left", padx=4)
        ttk.Button(btns, text=t("btn.save_merge", "Kaydet (birleştir)"), command=self._save).pack(side="left", padx=4)
        ttk.Button(btns, text=t("btn.save_gif", "GIF olarak kaydet"), command=self._save_gif).pack(side="left", padx=4)
        ttk.Button(btns, text=t("btn.close", "Kapat"), command=self.destroy).pack(side="left", padx=4)

        if initial_path and os.path.exists(initial_path):
            self._add_source(initial_path)

    def _browse(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("MP4 video", "*.mp4")],
                                          initialdir=os.path.join(os.path.expanduser("~"), "Videos"))
        if path:
            self._add_source(path)

    def _add_source(self, path):
        if path not in self.sources:
            try:
                duration = media_info(path)[0]
            except Exception as e:
                messagebox.showerror(t("title.error", "Hata"), t("err.open_file", "Dosya açılamadı:\n{e}").format(e=e), parent=self)
                return
            self.sources[path] = duration
        self.src_combo.configure(values=list(self.sources))
        self.src_var.set(path)
        self._on_source_change()

    def _on_source_change(self):
        path = self.src_var.get()
        if path in self.sources:
            d = self.sources[path]
            self.start_var.set("00:00:00.00")
            self.end_var.set(format_time(d))
            self.info_var.set(t("trim.src_len", "Seçili kaynak süresi: {d}").format(d=format_time(d)))

    def _add_segment(self):
        path = self.src_var.get()
        if path not in self.sources:
            messagebox.showwarning(t("title.warning", "Uyarı"), t("trim.need_src", "Önce bir kaynak ekleyin."), parent=self)
            return
        try:
            start = parse_time(self.start_var.get())
            end = parse_time(self.end_var.get())
        except ValueError:
            messagebox.showerror(t("title.error", "Hata"), t("err.time", "Zaman biçimi geçersiz."), parent=self)
            return
        dur = self.sources[path]
        if not (0 <= start < end <= dur + 0.05):
            messagebox.showerror(t("title.error", "Hata"), t("err.range", "Aralık geçersiz: başlangıç bitişten önce ve ") +
                                         t("err.range2", "süre içinde olmalı (0 - {d}).").format(d=format_time(dur)), parent=self)
            return
        self.segments.append((path, start, min(end, dur)))
        self._refresh_list()
        self.info_var.set(t("trim.ready", "{n} parça hazır.").format(n=len(self.segments)))

    def _refresh_list(self):
        self.listbox.delete(0, "end")
        for i, (path, s, e) in enumerate(self.segments, 1):
            self.listbox.insert("end", f"{i}. {os.path.basename(path)}   {format_time(s)} → {format_time(e)}")

    def _remove(self):
        sel = self.listbox.curselection()
        if sel:
            del self.segments[sel[0]]
            self._refresh_list()

    def _clear(self):
        self.segments.clear()
        self._refresh_list()

    def _move(self, delta):
        sel = self.listbox.curselection()
        if not sel:
            return
        i = sel[0]
        j = i + delta
        if 0 <= j < len(self.segments):
            self.segments[i], self.segments[j] = self.segments[j], self.segments[i]
            self._refresh_list()
            self.listbox.selection_set(j)

    def _add_effect(self):
        kind = next(k for k, v in self.fx_labels.items() if v == self.fx_type_var.get())
        v = self.fx_vars
        try:
            ef = {"type": kind, "x": int(v["x"].get()), "y": int(v["y"].get()),
                  "w": int(v["w"].get()), "h": int(v["h"].get()), "text": v["text"].get().strip(),
                  "size": int(v["size"].get()), "x2": int(v["x2"].get()), "y2": int(v["y2"].get()),
                  "start": parse_time(v["start"].get()), "end": parse_time(v["end"].get())}
        except ValueError:
            messagebox.showerror(t("title.error", "Hata"), t("err.time", "Zaman veya sayı biçimi geçersiz."), parent=self)
            return
        if not (0 <= ef["start"] < ef["end"]):
            messagebox.showerror(t("title.error", "Hata"), t("fx.badtime", "Başlangıç bitişten önce olmalı."), parent=self)
            return
        if kind == "blur" and (ef["w"] < 2 or ef["h"] < 2):
            messagebox.showerror(t("title.error", "Hata"), t("fx.bad_box", "Bulanıklaştırma için w ve h en az 2 piksel olmalı."), parent=self)
            return
        if kind == "text" and not ef["text"]:
            messagebox.showerror(t("title.error", "Hata"), t("fx.need_text", "Metin efekti için metin girin."), parent=self)
            return
        if kind == "arrow" and (ef["x"], ef["y"]) == (ef["x2"], ef["y2"]):
            messagebox.showerror(t("title.error", "Hata"), t("fx.bad_arrow", "Ok için başlangıç ve uç noktası farklı olmalı."), parent=self)
            return
        self.effects.append(ef)
        self._refresh_fx()

    def _open_preview(self):
        """Çıktının ilk karesini gösterir; fareyle sürükleyerek bulanıklaştırma, metin veya ok konumu seçilir."""
        if self.segments:
            src, start = self.segments[0][0], self.segments[0][1]
        elif self.src_var.get() in self.sources:
            src, start = self.src_var.get(), 0.0
        else:
            messagebox.showwarning(t("title.warning", "Uyarı"), t("trim.need_src", "Önce bir kaynak ekleyin."), parent=self)
            return
        try:
            _, W, H, _ = media_info(src)
            tmpdir = tempfile.mkdtemp(prefix="fsr_pv_")
            png = os.path.join(tmpdir, "frame.png")
            subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", src,
                            "-frames:v", "1", "-vf",
                            f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2",
                            png], check=True, creationflags=CREATE_NO_WINDOW)
            from PIL import Image, ImageTk
            img = Image.open(png).convert("RGB")
        except Exception as e:
            messagebox.showerror(t("title.error", "Hata"), t("fx.preview_failed", "Önizleme açılamadı:\n{e}").format(e=e), parent=self)
            return
        self._pv_W, self._pv_H = W, H
        self._pv_scale = min(800 / W, 480 / H)
        dw, dh = int(W * self._pv_scale), int(H * self._pv_scale)
        top = tk.Toplevel(self)
        top.title(t("fx.preview_title", "Önizleme: alanı fareyle seçin"))
        top.transient(self)
        self._pv_img = ImageTk.PhotoImage(img.resize((dw, dh)))  # referans tutulur, yoksa çizim kaybolur
        cv = tk.Canvas(top, width=dw, height=dh, highlightthickness=0, cursor="cross")
        cv.pack(padx=8, pady=8)
        cv.create_image(0, 0, anchor="nw", image=self._pv_img)
        self._pv_canvas = cv
        self._pv_start = None
        self._pv_item = None
        cv.bind("<ButtonPress-1>", self._pv_press)
        cv.bind("<B1-Motion>", self._pv_drag)
        cv.bind("<ButtonRelease-1>", self._pv_release)

    def _pv_clamp(self, e):
        """Canvas koordinatını çıktı karesi pikseline çevirir (kare içinde)."""
        x = int(min(max(e.x, 0), self._pv_W * self._pv_scale) / self._pv_scale)
        y = int(min(max(e.y, 0), self._pv_H * self._pv_scale) / self._pv_scale)
        return x, y

    def _pv_press(self, e):
        self._pv_start = self._pv_clamp(e)
        if self._pv_item is not None:
            self._pv_canvas.delete(self._pv_item)
            self._pv_item = None

    def _pv_drag(self, e):
        if self._pv_start is None:
            return
        x, y = self._pv_clamp(e)
        sx, sy = self._pv_start[0] * self._pv_scale, self._pv_start[1] * self._pv_scale
        if self._pv_item is not None:
            self._pv_canvas.delete(self._pv_item)
        if self.fx_labels_inv().get(self.fx_type_var.get()) == "arrow":
            self._pv_item = self._pv_canvas.create_line(sx, sy, x * self._pv_scale, y * self._pv_scale,
                                                        fill="red", width=3, arrow="last")
        else:
            self._pv_item = self._pv_canvas.create_rectangle(sx, sy, x * self._pv_scale, y * self._pv_scale,
                                                             outline="red", width=2)

    def _pv_release(self, e):
        if self._pv_start is None:
            return
        x, y = self._pv_clamp(e)
        sx, sy = self._pv_start
        kind = self.fx_labels_inv().get(self.fx_type_var.get())
        if kind == "arrow":
            self.fx_vars["x"].set(str(sx)); self.fx_vars["y"].set(str(sy))
            self.fx_vars["x2"].set(str(x)); self.fx_vars["y2"].set(str(y))
        elif kind == "blur":
            self.fx_vars["x"].set(str(min(sx, x))); self.fx_vars["y"].set(str(min(sy, y)))
            self.fx_vars["w"].set(str(abs(x - sx))); self.fx_vars["h"].set(str(abs(y - sy)))
        else:
            self.fx_vars["x"].set(str(sx)); self.fx_vars["y"].set(str(sy))
        self._pv_start = None

    def fx_labels_inv(self):
        """Görünen tür adından iç türe (blur/text/arrow) eşleme."""
        return {v: k for k, v in self.fx_labels.items()}

    def _refresh_fx(self):
        self.fx_list.delete(0, "end")
        for ef in self.effects:
            span = f"{format_time(ef['start'])} → {format_time(ef['end'])}"
            if ef["type"] == "blur":
                desc = f"{self.fx_labels['blur']} ({ef['x']},{ef['y']}) {ef['w']}x{ef['h']}"
            elif ef["type"] == "arrow":
                desc = f"{self.fx_labels['arrow']} ({ef['x']},{ef['y']})→({ef['x2']},{ef['y2']})"
            else:
                desc = f"{self.fx_labels['text']} \"{ef['text']}\" ({ef['x']},{ef['y']}) {ef['size']}px"
            self.fx_list.insert("end", f"{desc}   {span}")

    def _remove_effect(self):
        sel = self.fx_list.curselection()
        if sel:
            del self.effects[sel[0]]
            self._refresh_fx()

    def _save(self):
        if not self.segments:
            messagebox.showwarning(t("title.warning", "Uyarı"), t("trim.need_seg", "Önce en az bir parça ekleyin."), parent=self)
            return
        base, _ = os.path.splitext(self.segments[0][0])
        dst = f"{base}_duzenlenmis.mp4"
        if os.path.exists(dst):
            dst = f"{base}_duzenlenmis_{dt.datetime.now().strftime('%H%M%S')}.mp4"

        self.config(cursor="watch")
        self.update()
        try:
            W, H = build_edit(list(self.segments), dst,
                              quality="Küçük" if self.small_var.get() else DEFAULT_QUALITY,
                              effects=list(self.effects))
            zd = edit_zoom_data(list(self.segments), W, H)
            if zd is not None:
                try:
                    save_zoom_clicks(dst, zd)  # düzenlenmiş dosyada da otomatik zoom çalışsın
                except Exception:
                    pass  # zoom bilgisi kaydedilemese de düzenlenmiş kayıt geçerlidir
            messagebox.showinfo(t("title.ok", "Tamam"), t("trim.saved", "Düzenlenmiş kayıt kaydedildi:\n{dst}").format(dst=dst), parent=self)
        except Exception as e:
            messagebox.showerror(t("title.error", "Hata"), t("trim.failed", "Düzenleme başarısız:\n{e}").format(e=e), parent=self)
        finally:
            self.config(cursor="")


    def _save_gif(self):
        """Parçaları (parça yoksa seçili kaynağın tamamını) GIF olarak kaydeder."""
        segs = list(self.segments)
        if not segs and self.src_var.get() in self.sources:
            path = self.src_var.get()
            segs = [(path, 0.0, self.sources[path])]
        if not segs:
            messagebox.showwarning(t("title.warning", "Uyarı"), t("trim.need_src", "Önce bir kaynak ekleyin."), parent=self)
            return
        total = sum(e - s for _, s, e in segs)
        if total > 60 and not messagebox.askyesno(
                t("title.warning", "Uyarı"),
                t("gif.long", "GIF {d} sürecek; uzun GIF'ler çok büyük olur. Yine de devam edilsin mi?").format(
                    d=format_time(total)), parent=self):
            return
        base, _ = os.path.splitext(segs[0][0])
        dst = f"{base}_duzenlenmis.gif"
        if os.path.exists(dst):
            dst = f"{base}_duzenlenmis_{dt.datetime.now().strftime('%H%M%S')}.gif"
        tmp = os.path.join(tempfile.gettempdir(), f"feescreenrec_gif_{os.getpid()}.mp4")
        self.config(cursor="watch")
        self.update()
        try:
            build_edit(segs, tmp, quality="Küçük", effects=list(self.effects))
            export_gif(tmp, dst)
            messagebox.showinfo(t("title.ok", "Tamam"), t("gif.saved", "GIF kaydedildi:\n{dst}").format(dst=dst), parent=self)
        except Exception as e:
            messagebox.showerror(t("title.error", "Hata"), t("gif.failed", "GIF oluşturulamadı:\n{e}").format(e=e), parent=self)
        finally:
            self.config(cursor="")
            if os.path.exists(tmp):
                os.remove(tmp)


# ============================================================ çizim
class DrawOverlay(tk.Toplevel):
    """Çizim modu: kaydedilen alanın üstüne hafif karartılmış bir katman koyar, fareyle çizilir.

    Katman ekran yakalamaya girmez (WDA_EXCLUDEFROMCAPTURE); çizgiler kayıt karelerine
    Recorder tarafından işlenir. Bu yüzden kayda karartma veya katman girmez.
    """

    def __init__(self, master, geo, strokes, on_exit, color_var, size_var, width_var):
        super().__init__(master)
        self.geo = geo
        self.strokes = strokes  # Recorder.annotations ile aynı liste
        self.on_exit = on_exit
        self.color_var = color_var  # seçili renk adı (ana pencere ile paylaşılır)
        self.size_var = size_var  # seçili metin boyutu adı (ana pencere ile paylaşılır)
        self.width_var = width_var  # seçili çizgi kalınlığı adı (ana pencere ile paylaşılır)
        self.current = None
        self.last = None
        self.excluded = False
        self.tool = "free"  # TOOLS'taki araç kimliklerinden biri
        self.text_entry = None  # metin yazılırken açık olan giriş kutusu

        self.overrideredirect(True)
        self.geometry(f"{geo['width']}x{geo['height']}+{geo['left']}+{geo['top']}")
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.15)
        self.configure(bg="black")

        self.canvas = tk.Canvas(self, bg="black", highlightthickness=0, cursor="pencil")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._begin)
        self.canvas.bind("<B1-Motion>", self._move)
        self.canvas.bind("<ButtonRelease-1>", self._end)
        self.canvas.bind("<ButtonPress-3>", lambda e: self.clear_strokes())
        self.bind("<Escape>", lambda e: self.on_exit())
        self.bind("<Key>", self._on_key)
        self.bind("<Control-z>", self._undo)
        self.hint = self.canvas.create_text(
            12, 12, anchor="nw", fill="white", font=("Segoe UI", 11, "bold"), tags="hint")
        self._update_hint()
        self.focus_force()

        self.update()
        self._exclude_from_capture()
        self._redraw()
        self.toolbar = DrawToolbar(self)

    def destroy(self):
        self.toolbar = None
        super().destroy()

    def _focus(self):
        """Odağı katmana verir (tuş kısayolları için) ve araç çubuğunu üstte tutar."""
        self.focus_force()
        self._lift_controls()

    def _lift_controls(self):
        """Katmana tıklanınca katman öne gelir; araç ve kontrol çubukları altında kalırsa
        saydamlıktan görünür ama tıklanamaz. Bu yüzden ikisi de yeniden üste alınır."""
        if getattr(self, "toolbar", None) is not None:
            self.toolbar.lift()
        chrome = getattr(self.master, "chrome", None)
        if chrome is not None:
            chrome.lift()

    def _on_key(self, e):
        """1-5: renk, P/A/R/T: araç. Metin yazılırken tuşlar kutuya gider, burada yorumlanmaz."""
        if self.text_entry is not None or not e.char:
            return
        names = list(DRAW_COLORS)
        sizes = list(TEXT_SIZES)
        if e.char in "12345":
            self.color_var.set(names[int(e.char) - 1])
        elif e.char.lower() in TOOLS:
            self.tool = TOOLS[e.char.lower()][0]
        elif e.char in "[]":
            i = sizes.index(self.size_var.get()) + (1 if e.char == "]" else -1)
            self.size_var.set(sizes[max(0, min(len(sizes) - 1, i))])
        else:
            return
        self._update_hint()
        if self.toolbar is not None:
            self.toolbar.refresh()

    def _undo(self, e):
        """Ctrl+Z: son açıklamayı geri alır (metin kutusu açıkken yoksayılır)."""
        if self.text_entry is None and self.strokes:
            self.strokes.pop()
            self._redraw()
        return "break"

    def _update_hint(self):
        name = self.color_var.get()
        tool_name = t("tool." + self.tool, next(n for k, n in TOOLS.values() if k == self.tool))
        self.canvas.itemconfigure(
            self.hint,
            text=t("draw.hint", "Renk: {color}   Araç: {tool}   Metin: {size}   ").format(color=name, tool=tool_name, size=self.size_var.get()) +
                 t("draw.hint2", "(1-5 renk | P/A/R/T araç | [ ] metin boyutu | Ctrl+Z geri al | ") +
                 t("draw.hint3", "sağ tık temizle | Esc kapat)"),
            fill=DRAW_COLORS[name][0])

    def _to_canvas(self, x, y):
        return x - self.geo["left"], y - self.geo["top"]

    def _exclude_from_capture(self):
        self.excluded = exclude_from_capture(self)

    def _redraw(self):
        """Tüm açıklamaları tuvale yeniden çizer (önizlemeler hariç)."""
        self.canvas.delete("stroke")
        for a in list(self.strokes):
            kind = a.get("type", "free")
            if kind == "text":
                x, y = self._to_canvas(*a["pos"])
                self.canvas.create_text(x, y, text=a["text"], anchor="nw", fill=a["tk"],
                                        font=("Segoe UI", -a["px"], "bold"), tags="stroke")
                continue
            pts = [self._to_canvas(x, y) for x, y in list(a["pts"])]
            if kind == "free":
                for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                    self.canvas.create_line(x0, y0, x1, y1, fill=a["tk"], width=a.get("w", 4),
                                            capstyle="round", joinstyle="round", tags="stroke")
            elif len(pts) == 2:
                self._draw_shape(kind, pts, a["tk"], tags="stroke", width=a.get("w", 4))

    def _draw_shape(self, kind, pts, color, tags, width=4):
        (x0, y0), (x1, y1) = pts
        if kind == "arrow":
            self.canvas.create_line(x0, y0, x1, y1, fill=color, width=width,
                                    arrow="last", arrowshape=(18, 22, 8), tags=tags)
        elif kind == "rect":
            self.canvas.create_rectangle(x0, y0, x1, y1, outline=color, width=width, tags=tags)

    def _begin(self, e):
        self._lift_controls()
        if self.tool == "text":
            self._start_text(e)
            return
        name = self.color_var.get()
        self.current = {"type": self.tool, "tk": DRAW_COLORS[name][0], "bgr": DRAW_COLORS[name][1],
                        "w": STROKE_WIDTHS[self.width_var.get()], "pts": [(e.x_root, e.y_root)]}
        self.strokes.append(self.current)
        self.last = (e.x, e.y)

    def _move(self, e):
        if self.current is None:
            return
        cur = (e.x_root, e.y_root)
        if self.current["type"] == "free":
            self.current["pts"].append(cur)
            self.canvas.create_line(self.last[0], self.last[1], e.x, e.y, fill=self.current["tk"],
                                    width=self.current["w"], capstyle="round", joinstyle="round", tags="stroke")
            self.last = (e.x, e.y)
        else:  # ok / dikdörtgen: başlangıç sabit, bitiş fareyle birlikte hareket eder
            pts = self.current["pts"]
            if len(pts) == 1:
                pts.append(cur)
            else:
                pts[1] = cur
            self.canvas.delete("preview")
            start = self._to_canvas(*pts[0])
            self._draw_shape(self.current["type"], [start, (e.x, e.y)], self.current["tk"],
                             tags="preview", width=self.current["w"])

    def _end(self, e):
        if self.current is not None:
            self.canvas.delete("preview")
            if len(self.current["pts"]) < 2:  # sadece tıklama: çizgi yok
                self.strokes.remove(self.current)
            self._redraw()
        self.current = None
        self.last = None

    def _start_text(self, e):
        """Tıklanan yere bir metin kutusu açar; Enter kaydeder, Esc iptal eder."""
        if self.text_entry is not None:
            self._cancel_text()
        name = self.color_var.get()
        tk_color = DRAW_COLORS[name][0]
        pos_root = (e.x_root, e.y_root)
        px = TEXT_SIZES[self.size_var.get()]
        entry = tk.Entry(self.canvas, font=("Segoe UI", -px, "bold"), fg=tk_color, bg="#202020",
                         insertbackground=tk_color, relief="flat", width=28)
        self.canvas.create_window(e.x, e.y, window=entry, anchor="nw")
        entry.focus_set()
        self.text_entry = entry
        entry.bind("<Return>", lambda ev: (self._commit_text(pos_root), "break")[1])
        entry.bind("<Escape>", lambda ev: (self._cancel_text(), "break")[1])

    def _commit_text(self, pos_root):
        entry = self.text_entry
        text = entry.get().strip() if entry is not None else ""
        self._cancel_text()
        if text:
            name = self.color_var.get()
            px = TEXT_SIZES[self.size_var.get()]
            color, alpha = render_text(text, DRAW_COLORS[name][1], size=px)
            self.strokes.append({"type": "text", "tk": DRAW_COLORS[name][0], "bgr": DRAW_COLORS[name][1],
                                 "pos": pos_root, "text": text, "px": px, "img": color, "alpha": alpha})
            self._redraw()

    def _cancel_text(self):
        if self.text_entry is not None:
            self.text_entry.destroy()
            self.text_entry = None
        self._focus()

    def clear_strokes(self):
        self.strokes.clear()
        self.canvas.delete("stroke")
        self.canvas.delete("preview")


class DrawToolbar(tk.Toplevel):
    """Çizim modunda araç, renk, çizgi kalınlığı ve metin boyutunu fareyle seçmek için araç çubuğu.

    Kayda girmez ve tıklanınca odak almaz; böylece klavye kısayolları çizim katmanında
    çalışmaya devam eder. Sol baştaki tutamaçtan sürüklenerek taşınır.
    """

    TOOL_ICONS = {"free": "✎", "arrow": "➚", "rect": "▭", "text": "T"}

    def __init__(self, overlay):
        super().__init__(overlay)
        self.ov = overlay
        T = THEME
        self.bg, self.sel = T["panel"], T["border"]
        self.overrideredirect(True)
        self.transient(overlay)  # sahibi katman: her zaman katmanın üstünde kalır
        self.attributes("-topmost", True)
        self.configure(bg=T["border"])
        bar = tk.Frame(self, bg=self.bg, padx=4, pady=3)
        bar.pack(padx=1, pady=1)
        self.items = []  # (widget, seçili mi? fonksiyonu)

        grip = tk.Label(bar, text="⠿", bg=self.bg, fg=T["muted"], font=("Segoe UI", 14), cursor="fleur")
        grip.pack(side="left", padx=(2, 6))
        grip.bind("<ButtonPress-1>", self._grab)
        grip.bind("<B1-Motion>", self._drag)

        for key, (kind, name) in TOOLS.items():
            w = self._label(bar, f"{self.TOOL_ICONS[kind]} {key.upper()}", lambda k=kind: setattr(self.ov, "tool", k),
                            tip=t("tool." + kind, name))
            self.items.append((w, lambda k=kind: self.ov.tool == k))
        self._sep(bar)
        for i, (name, (tk_color, _)) in enumerate(DRAW_COLORS.items(), start=1):
            w = self._label(bar, "●", lambda n=name: self.ov.color_var.set(n), fg=tk_color,
                            font=("Segoe UI", 15), tip=f"{i}")
            self.items.append((w, lambda n=name: self.ov.color_var.get() == n))
        self._sep(bar)
        for name, px in STROKE_WIDTHS.items():
            c = tk.Canvas(bar, width=26, height=24, bg=self.bg, highlightthickness=0, cursor="hand2")
            c.create_line(5, 12, 21, 12, width=px, fill=T["fg"], capstyle="round")
            c.pack(side="left", padx=1)
            c.bind("<Button-1>", lambda e, n=name: self._click(lambda: self.ov.width_var.set(n)))
            self.items.append((c, lambda n=name: self.ov.width_var.get() == n))
        self._sep(bar)
        for name, pt in zip(TEXT_SIZES, (9, 12, 15)):
            w = self._label(bar, "A", lambda n=name: self.ov.size_var.set(n), font=("Segoe UI", pt, "bold"))
            self.items.append((w, lambda n=name: self.ov.size_var.get() == n))
        self._sep(bar)
        self._label(bar, "↶", lambda: self.ov._undo(None), font=("Segoe UI", 13, "bold"))
        self._label(bar, t("tb.clear", "Temizle"), self.ov.clear_strokes, font=("Segoe UI", 9))
        close = tk.Label(bar, text="✕", bg=self.bg, fg=T["accent_hi"], font=("Segoe UI", 12, "bold"),
                         padx=6, cursor="hand2")
        close.pack(side="left", padx=(4, 2))
        close.bind("<Button-1>", lambda e: self.ov.on_exit())

        self.update_idletasks()
        geo = overlay.geo
        x = geo["left"] + max(0, (geo["width"] - self.winfo_reqwidth()) // 2)
        self.geometry(f"+{x}+{geo['top'] + 8}")
        self.update()
        exclude_from_capture(self, no_activate=True)
        self.refresh()

    def _sep(self, bar):
        tk.Frame(bar, width=1, height=22, bg=THEME["border"]).pack(side="left", padx=5)

    def _label(self, bar, text, cmd, fg=None, font=("Segoe UI", 10, "bold"), tip=None):
        w = tk.Label(bar, text=text, bg=self.bg, fg=fg or THEME["fg"], font=font, padx=5, pady=1, cursor="hand2")
        w.pack(side="left", padx=1)
        w.bind("<Button-1>", lambda e: self._click(cmd))
        return w

    def _click(self, cmd):
        cmd()
        self.ov._update_hint()
        self.refresh()
        self.ov._focus()

    def refresh(self):
        """Seçili araç, renk, kalınlık ve boyutu vurgular."""
        for w, is_on in self.items:
            w.configure(bg=self.sel if is_on() else self.bg)

    def _grab(self, e):
        self._off = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _drag(self, e):
        self.geometry(f"+{e.x_root - self._off[0]}+{e.y_root - self._off[1]}")


class RecordingChrome:
    """Kayıt sırasında: kaydedilen bölgenin çevresinde ince bir çerçeve ve küçük bir kontrol çubuğu.

    İkisi de kayda girmez ve tıklanınca odak almaz. Tam ekran kayıtta çerçeve çizilmez
    (bölge ekranın kendisidir). Çubuk soldaki tutamaçtan sürüklenerek taşınır.
    """

    THICK = 3

    def __init__(self, app, region, monitor, draw_frame):
        self.app = app
        T = THEME
        self.bg = T["panel"]
        self.frames = []
        if draw_frame:
            l, t_, w, h = region["left"], region["top"], region["width"], region["height"]
            k = self.THICK
            for x, y, fw, fh in ((l - k, t_ - k, w + 2 * k, k), (l - k, t_ + h, w + 2 * k, k),
                                 (l - k, t_, k, h), (l + w, t_, k, h)):
                f = tk.Toplevel(app)
                f.overrideredirect(True)
                f.attributes("-topmost", True)
                f.configure(bg=T["accent"])
                f.geometry(f"{fw}x{fh}+{x}+{y}")
                self.frames.append(f)

        bar = self.bar = tk.Toplevel(app)
        bar.overrideredirect(True)
        bar.attributes("-topmost", True)
        bar.configure(bg=T["border"])
        inner = tk.Frame(bar, bg=self.bg, padx=4, pady=2)
        inner.pack(padx=1, pady=1)
        grip = tk.Label(inner, text="⠿", bg=self.bg, fg=T["muted"], font=("Segoe UI", 13), cursor="fleur")
        grip.pack(side="left", padx=(2, 4))
        grip.bind("<ButtonPress-1>", self._grab)
        grip.bind("<B1-Motion>", self._drag)
        self.dot = tk.Label(inner, text="●", bg=self.bg, fg=T["accent"], font=("Segoe UI", 12))
        self.dot.pack(side="left")
        self.time_lbl = tk.Label(inner, text="00:00:00", bg=self.bg, fg=T["fg"], font=("Segoe UI", 11, "bold"))
        self.time_lbl.pack(side="left", padx=(2, 8))
        self.pause_lbl = self._button(inner, "❚❚", app.toggle_pause, t("cb.pause", "Duraklat / devam"))
        self._button(inner, "■", app.toggle_record, t("cb.stop", "Durdur"), fg=T["accent_hi"])
        self._button(inner, "🖍", app.toggle_draw, t("cb.draw", "Çiz"))
        self._button(inner, "📷", app.take_screenshot, t("cb.shot", "Ekran görüntüsü"))

        bar.update_idletasks()
        bw, bh = bar.winfo_reqwidth(), bar.winfo_reqheight()
        x = region["left"] + (region["width"] - bw) // 2
        below = region["top"] + region["height"] + 10
        if draw_frame and below + bh <= monitor["top"] + monitor["height"] - 50:
            y = below  # bölgenin altında, ekranda yer varsa
        else:
            y = region["top"] + region["height"] - bh - 60  # bölgenin içinde, alt kenara yakın
        x = min(max(x, monitor["left"]), monitor["left"] + monitor["width"] - bw)
        bar.geometry(f"+{x}+{y}")
        bar.update()
        for w in self.frames + [bar]:
            w.update_idletasks()
            exclude_from_capture(w, no_activate=True)
        self._sync_ignore()

    def _button(self, parent, text, cmd, tip, fg=None):
        b = tk.Label(parent, text=text, bg=self.bg, fg=fg or THEME["fg"], font=("Segoe UI", 12, "bold"),
                     padx=6, cursor="hand2")
        b.pack(side="left", padx=1)
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.configure(bg=THEME["hover"]))
        b.bind("<Leave>", lambda e: b.configure(bg=self.bg))
        return b

    def _sync_ignore(self):
        """Çubuğa yapılan tıklamalar otomatik zoom'u tetiklemesin."""
        rec = self.app.recorder
        if rec is not None:
            b = self.bar
            rec.ignore_rects = [(b.winfo_rootx(), b.winfo_rooty(),
                                 b.winfo_rootx() + b.winfo_width(), b.winfo_rooty() + b.winfo_height())]

    def _grab(self, e):
        self._off = (e.x_root - self.bar.winfo_x(), e.y_root - self.bar.winfo_y())

    def _drag(self, e):
        self.bar.geometry(f"+{e.x_root - self._off[0]}+{e.y_root - self._off[1]}")
        self._sync_ignore()

    def set_time(self, text):
        self.time_lbl.configure(text=text)

    def set_paused(self, paused):
        self.dot.configure(fg=PAUSE_COLOR if paused else THEME["accent"])
        self.pause_lbl.configure(text="▶" if paused else "❚❚")

    def lift(self):
        for w in self.frames + [self.bar]:
            w.lift()

    def destroy(self):
        for w in self.frames + [self.bar]:
            try:
                w.destroy()
            except tk.TclError:
                pass
        self.frames = []


# ============================================================ pencere yakalama
class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]


class WindowGrabber:
    """PrintWindow ile bir pencerenin kendi içeriğini alır; pencere başka pencerelerin altındayken de.

    PW_RENDERFULLCONTENT, DWM ile çizilen pencerelerde (tarayıcılar, modern uygulamalar) doğru içerik verir.
    Çizim başarısız olursa grab() None döndürür; çağıran ekran yakalamaya döner.
    """

    PW_RENDERFULLCONTENT = 0x2

    def __init__(self, hwnd, width, height):
        self.hwnd = hwnd
        self.width, self.height = width, height
        u32 = ctypes.windll.user32
        gdi = ctypes.windll.gdi32
        # 64 bit işaretçi tutamaçları için dönüş/argüman tiplerini açıkça veriyoruz.
        vp = ctypes.c_void_p
        u32.GetDC.restype, u32.GetDC.argtypes = vp, [vp]
        u32.ReleaseDC.argtypes = [vp, vp]
        u32.PrintWindow.argtypes = [vp, vp, ctypes.c_uint]
        gdi.CreateCompatibleDC.restype, gdi.CreateCompatibleDC.argtypes = vp, [vp]
        gdi.CreateCompatibleBitmap.restype = vp
        gdi.CreateCompatibleBitmap.argtypes = [vp, ctypes.c_int, ctypes.c_int]
        gdi.SelectObject.restype, gdi.SelectObject.argtypes = vp, [vp, vp]
        gdi.GetDIBits.argtypes = [vp, vp, ctypes.c_uint, ctypes.c_uint, vp, vp, ctypes.c_uint]
        gdi.DeleteObject.argtypes = [vp]
        gdi.DeleteDC.argtypes = [vp]

        self.screen_dc = u32.GetDC(None)
        self.mem_dc = gdi.CreateCompatibleDC(self.screen_dc)
        self.bmp = gdi.CreateCompatibleBitmap(self.screen_dc, width, height)
        self.old = gdi.SelectObject(self.mem_dc, self.bmp)
        self.buf = ctypes.create_string_buffer(width * height * 4)
        self.bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)

    def grab(self):
        """Pencerenin BGR karesi (numpy, yazılabilir kopya) ya da None."""
        ok = ctypes.windll.user32.PrintWindow(self.hwnd, self.mem_dc, self.PW_RENDERFULLCONTENT)
        if not ok:
            return None
        ctypes.windll.gdi32.GetDIBits(self.screen_dc, self.bmp, 0, self.height,
                                      self.buf, ctypes.byref(self.bmi), 0)
        bgra = np.frombuffer(self.buf, dtype=np.uint8).reshape(self.height, self.width, 4)
        return np.ascontiguousarray(bgra[:, :, :3])

    def close(self):
        gdi = ctypes.windll.gdi32
        gdi.SelectObject(self.mem_dc, self.old)
        gdi.DeleteObject(self.bmp)
        gdi.DeleteDC(self.mem_dc)
        ctypes.windll.user32.ReleaseDC(None, self.screen_dc)


def list_windows(exclude_pid=None):
    """Görünür, başlıklı ve gizlenmemiş pencerelerin listesi: [(başlık, bölge_dict), ...].

    Bölge, pencerenin ekrandaki (fiziksel piksel) dikdörtgenidir; kayıt bu alanı yakalar.
    Kendi uygulama penceremiz, simge durumuna küçültülmüş, çok küçük ve Windows'ta
    gizlenmiş (UWP gizli) pencereler atlanır.
    """
    if sys.platform != "win32":
        return []
    u32 = ctypes.windll.user32
    dwm = ctypes.windll.dwmapi
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    own_pid = os.getpid() if exclude_pid is None else exclude_pid
    DWMWA_CLOAKED = 14
    found = []

    def callback(hwnd, _lparam):
        if not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd):
            return True
        n = u32.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        pid = ctypes.wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == own_pid:
            return True
        cloaked = ctypes.c_int(0)
        dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:
            return True
        rect = ctypes.wintypes.RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(rect))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w < 100 or h < 100:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, buf, n + 1)
        found.append((buf.value, {"left": rect.left, "top": rect.top, "width": w, "height": h}, hwnd))
        return True

    u32.EnumWindows(WNDENUMPROC(callback), 0)
    return found


class WindowPicker(tk.Toplevel):
    """Açık pencerelerin listesinden birini seçtirir. Seçim self.result = (başlık, bölge) olur."""

    def __init__(self, master):
        super().__init__(master)
        self.title(t("pick.title", "Pencere seç"))
        self.transient(master)
        self.resizable(False, False)
        self.result = None
        self.windows = []
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(frm, width=72, height=16)
        self.listbox.grid(row=0, column=0, columnspan=3, sticky="nsew")
        self.listbox.bind("<Double-Button-1>", lambda e: self._ok())
        ttk.Button(frm, text=t("btn.refresh", "Yenile"), command=self._refresh).grid(row=1, column=0, pady=8, sticky="w")
        ttk.Button(frm, text=t("btn.pick", "Seç"), command=self._ok).grid(row=1, column=1, pady=8)
        ttk.Button(frm, text=t("btn.cancel", "İptal"), command=self.destroy).grid(row=1, column=2, pady=8, sticky="e")
        self._refresh()

    def _refresh(self):
        self.windows = list_windows()
        self.listbox.delete(0, "end")
        for title, r, _hwnd in self.windows:
            self.listbox.insert("end", f"{title[:60]}   ({r['width']}x{r['height']})")

    def _ok(self):
        sel = self.listbox.curselection()
        if sel:
            self.result = self.windows[sel[0]]
            self.destroy()


# ============================================================ bölge seçimi
class RegionSelector(tk.Toplevel):
    """Seçilen monitörün üstüne yarı saydam bir katman koyar; sürükleyerek alan seçilir."""

    MIN_SIZE = 50

    def __init__(self, master, mon):
        super().__init__(master)
        self.result = None
        self.mon = mon
        self.overrideredirect(True)
        self.geometry(f"{mon['width']}x{mon['height']}+{mon['left']}+{mon['top']}")
        self.attributes("-alpha", 0.3)
        self.attributes("-topmost", True)
        self.configure(bg="black")

        self.canvas = tk.Canvas(self, bg="black", highlightthickness=0, cursor="cross")
        self.canvas.pack(fill="both", expand=True)
        self.start_xy = None
        self.rect_id = None

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<ButtonPress-3>", lambda e: self.destroy())
        self.bind("<Escape>", lambda e: self.destroy())
        self.canvas.create_text(mon["width"] // 2, 40, fill="white", font=("Segoe UI", 16, "bold"),
                                text=t("region.hint", "Alanı sürükleyerek seçin. İptal: Esc veya sağ tık"))
        self.update_idletasks()
        self.focus_force()

    def _press(self, e):
        self.start_xy = (e.x, e.y)
        self.rect_id = self.canvas.create_rectangle(e.x, e.y, e.x, e.y,
                                                    outline="red", width=2)

    def _drag(self, e):
        if self.rect_id:
            x0, y0 = self.start_xy
            self.canvas.coords(self.rect_id, x0, y0, e.x, e.y)

    def _release(self, e):
        if not self.start_xy:
            return
        x0, y0 = self.start_xy
        x1, y1 = e.x, e.y
        left, top = min(x0, x1), min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w >= self.MIN_SIZE and h >= self.MIN_SIZE:
            self.result = {"left": self.mon["left"] + left, "top": self.mon["top"] + top,
                           "width": w, "height": h}
        self.destroy()


# ============================================================ arayüz (GUI)
# ============================================================ yardım sekmesi
# Her bölüm: (başlık anahtarı, Türkçe başlık, gövde anahtarı, Türkçe gövde).
# İngilizce karşılıkları lang/en.json içindedir.
HELP_SECTIONS = [
    ("help.h1", "Karışık ses izi", "help.b1", """Kayıtta sistem sesi ve mikrofon açıksa üç ses izi oluşur: 'Karışık' (ikisinin birleşimi), 'Sistem' ve 'Mikrofon'.

Karışık iz, yalnızca bir ses izini çalan oynatıcılarda bile hem video/oyun sesinin hem sizin sesinizin birlikte duyulmasını sağlar. Ayrı izler ise düzenlemede yalnızca birini kullanmak ya da birinin sesini sonradan ayarlamak içindir.

Ses sekmesindeki 'Karışık ses izi' kutusunu kapatırsanız karışık iz kaydedilmez; dosya biraz küçülür."""),
    ("help.h2", "Web kamerası (Kamera sekmesi)", "help.b2", """1. 'Web kamerası' listesinden Kamera 0, 1 veya 2'yi seçin. 'Kapalı' ise kamera kullanılmaz.
2. Konum: kamera penceresinin ekranın hangi köşesinde duracağını seçin (Sağ alt, Sağ üst, Sol alt, Sol üst).
3. Boyut: ekran genişliğinin 1/6'sı (Küçük), 1/4'ü (Orta) ya da 1/3'ü (Büyük).
4. Şekil: Dikdörtgen veya Yuvarlak (yuvarlakta görüntü daire içine alınır).

Ayarlar kayda başlarken uygulanır; kayıt sırasında değiştirmek için durdurup yeniden başlatın.

Kamera açılamazsa kayıt başlamaz ve bir hata gösterilir. Bu genellikle kameranın başka bir uygulama tarafından kullanıldığı anlamına gelir. O uygulamayı kapatıp tekrar deneyin ya da başka bir kamera numarası seçin."""),
    ("help.h3", "Zamanlama", "help.b3", """Kaydı belirli bir saatte kendiliğinden başlatır ve süre dolunca durdurup dosyayı kaydeder.

1. 'Başlangıç (saat:dakika)' kutusuna 14:30 gibi bir saat yazın.
2. 'Süre (dk)' kutusuna kaç dakika kaydedeceğinizi yazın (1 ile 1440 arası).
3. 'Zamanla' düğmesine basın. Durum satırında planlanan başlangıç görünür.

Saat geçmişse zamanlama ertesi güne kurulur. 'Zamanlamayı iptal' bekleyen zamanlamayı kaldırır; zaten başlamış bir kaydı durdurmaz (onu F9 ile durdurun). Bir kayıt zaten sürüyorsa zamanlanan başlangıç atlanır.

Önemli: Uygulama açık kalmalıdır. Pencereyi kapatırsanız uygulama sistem tepsisinde çalışmaya devam eder; uygulama tamamen kapatılırsa zamanlama da iptal olur. Bilgisayarın o saatte açık olması gerekir."""),
    ("help.h4", "Çizim, metin, tıklama halkası ve imleç", "help.b4", """ÇİZİM
Kayıt sürerken Ctrl+Alt+D tuşuna veya 'Çiz' düğmesine basarak çizim modunu açın. Çizimi fareyle yaparsınız:
• P: serbest çizgi   • A: ok   • R: dikdörtgen   • T: metin
• Renk: 1 Kırmızı, 2 Sarı, 3 Yeşil, 4 Mavi, 5 Beyaz (ana pencerede de 'Renk' listesinden seçilir)
• Çizgi kalınlığı: ana pencerede 'Çizgi' listesinden İnce, Orta ya da Kalın
• Ctrl+Z son çizimi geri alır. Sağ tık tüm çizimleri siler. Esc çizim modunu kapatır; kayıt devam eder.

ARAÇ ÇUBUĞU
Çizim modu açılınca kayıt alanının üstünde küçük bir araç çubuğu çıkar; kayda girmez. Soldan sağa: araçlar (✎ serbest, ➚ ok, ▭ dikdörtgen, T metin; yanlarındaki harf kısayoldur), beş renk, üç çizgi kalınlığı, üç metin boyutu (A), ↶ geri al, Temizle ve ✕ kapat. Seçili olan vurgulanır. Çubuğu soldaki ⠿ tutamacından sürükleyerek taşıyabilirsiniz. Klavye kısayolları da çalışmaya devam eder.

METİN
T aracını seçin, tuvalde istediğiniz yere tıklayın. Açılan kutuya yazın: Enter kaydeder, Esc iptal eder. Metnin boyutu '[' ve ']' tuşlarıyla (ya da ana pencerede 'Metin' listesiyle) Küçük, Orta ya da Büyük yapılır. Türkçe karakterler desteklenir.

TIKLAMA HALKASI
Fareye tıkladığınızda yarım saniye süren sarı bir halka çıkar. İzleyicinin nereye tıkladığınızı görmesi için kullanılır. Kapalıysa tıklamalar görünmez.

İMLEÇ
Ekran kaydı Windows'un fare imlecini almadığı için, fare konumu küçük beyaz bir nokta olarak çizilir. Kapalıysa kayıtta imleç görünmez.

İMLEÇ VURGU HALKASI
'Çizim ve fare' sekmesindeki 'İmleç vurgu halkası' açıksa, imlecin etrafına sarı bir halka çizilir; izleyicinin imleci kolayca bulmasını sağlar. Varsayılan olarak kapalıdır."""),
    ("help.h5", "Kırpma penceresi (✂ Kırp...)", "help.b5", """Kayıt bittikten sonra açılır; kayıt sürerken kullanılamaz. Birden çok parçayı kesip birleştirebilirsiniz.

1. 'Kaynak ekle...' ile bir MP4 dosyası seçin. Kaynağın süresi üstte yazar.
2. 'Başlangıç' ve 'Bitiş' alanlarına 12.5 (saniye) ya da 01:23 (dakika:saniye) gibi değerler yazın, 'Parça ekle'ye basın.
3. Aynı kaynaktan birkaç parça ekleyerek bölümler kesebilir, farklı kaynaklardan parça ekleyerek birleştirebilirsiniz. Listedeki sıra çıktıdaki sıradır; 'Yukarı', 'Aşağı', 'Sil' ve 'Temizle' ile düzenleyin.
4. 'Kaydet (birleştir)' tek bir dosya üretir. Dosya, ilk parçanın kaynak dosyasının yanına '<ad>_duzenlenmis.mp4' olarak kaydedilir. Orijinal dosya değişmez.
5. 'Küçük boyut' işaretliyse çıktı küçük kalite profiliyle yeniden kodlanır: dosya daha küçük, kalite biraz daha düşük olur.
6. 'GIF olarak kaydet' parçaları (parça yoksa seçili kaynağın tamamını) sessiz, en fazla 800 px genişliğinde, saniyede 12 karelik bir GIF yapar. GIF'ler büyük olur; birkaç saniyelik kısa parçalar için uygundur.

EFEKTLER (kaydedilen dosyaya ve GIF'e uygulanır)
'Efektler' bölümünde, çıktının zamanına göre (saniye) efekt ekleyebilirsiniz:
• Bulanıklaştır: hassas bilgiyi gizlemek için bir alanı bulanıklaştırır. x, y, w, h alanları çıktı karesinin pikselleridir.
• Metin: karenin belirtilen konumuna açıklama yazısı ekler. Metin, x ve y konumu ve 'Boyut' (piksel) ile belirlenir.
• Ok: başlangıç (x, y) noktasından uç (ok ucu x / y) noktasına kırmızı bir ok çizer.
• Önizleme (fareyle seç): çıktının ilk karesini açar. Fareyle sürükleyerek bulanıklaştırma alanını, metin konumunu ya da oku seçersiniz; koordinatlar otomatik doldurulur.
Başlangıç ve bitiş, saniye cinsinden çıktı zamanıdır. Listeden seçip 'Sil' ile kaldırabilirsiniz."""),
    ("help.h8", "Kayıtlar sekmesi ve otomatik zoom", "help.b8", """KAYITLAR SEKMESİ
Kayıt klasöründeki kayıtları (kayit_...), ekran görüntülerini (ekran_...) ve bunlardan üretilen dosyaları en yenisi üstte listeler. Bir dosyayı seçip: 'Aç' (çift tık da açar), 'Klasörde göster', 'Kırp...' (MP4), '🔍 Otomatik zoom' (MP4) veya 'Sil' kullanın. Sil, dosyayı Geri Dönüşüm Kutusu'na taşır; oradan geri alabilirsiniz.

OTOMATİK ZOOM
Kayıt sırasında yaptığınız tıklamalar saklanır. '🔍 Otomatik zoom', kaydın bir kopyasını '<ad>_zoom.mp4' olarak üretir: her tıklamadan hemen önce o noktaya yumuşakça 1,8 kat yakınlaşır, kısa süre sonra geri uzaklaşır; art arda tıklamalarda görüntü tıklanan yerler arasında kayar. Ses aynen korunur, orijinal dosya değişmez. İşlem arka planda yapılır; ilerleme durum satırında görünür.
Çizim modundaki ve kontrol çubuğundaki tıklamalar yakınlaştırmaz. Tıklama bilgisi 1.7.0 ve sonrasında yapılan kayıtlarda vardır. Kırpılmış ya da birleştirilmiş dosyalarda da bu bilgi korunur, bu yüzden otomatik zoom onlarda da çalışır.

KAYIT ÇERÇEVESİ VE KONTROL ÇUBUĞU
Kayıt sekmesindeki seçenek açıksa (varsayılan), kayıt sürerken bölge ya da pencere kaydında kaydedilen alanın çevresinde kırmızı ince bir çerçeve görünür. Ayrıca süreyi gösteren küçük bir çubukla duraklatabilir (❚❚ / ▶), durdurabilir (■), çizim modunu açabilir (🖍) ve ekran görüntüsü alabilirsiniz (📷). Çubuğu soldaki ⠿ tutamacından sürükleyerek taşıyın. Çerçeve ve çubuk kayda girmez."""),
    ("help.h7", "Ekran görüntüsü ve geri sayım", "help.b7", """EKRAN GÖRÜNTÜSÜ
'📷 Görüntü' düğmesi ya da Ctrl+Alt+S, kayıt alanının (bölge, pencere veya ekran) PNG görüntüsünü kayıt klasörüne 'ekran_<tarih>_<saat>.png' adıyla kaydeder ve panoya kopyalar; doğrudan bir sohbete ya da belgeye yapıştırabilirsiniz. Kayıt sürerken alınırsa ekrandaki çizimler de görüntüye eklenir.

GERİ SAYIM
Kayıt sekmesindeki 'Başlamadan önce 3 sn geri say' açıksa, kayıt başlatıldığında ekranın ortasında 3-2-1 sayılır; bu sürede hazırlanabilirsiniz. Geri sayım kayda girmez. Sayım sırasında başlat/durdur kısayoluna (varsayılan F9) yeniden basmak iptal eder. Zamanlanmış kayıtlar geri saymadan başlar.

SÜRE GÖSTERGESİ
Kayıt sürerken üstteki süre kırmızı, duraklatıldığında turuncu görünür."""),
    ("help.h6", "Kısayollar", "help.b6", """GENEL (uygulama odakta olmasa da çalışır; Kısayollar sekmesinden değiştirilebilir)
• F9: Kaydı başlat / durdur
• F10: Duraklat / devam
• Ctrl+Alt+D: Çizim modunu aç / kapat
• Ctrl+Alt+X: Tüm çizimleri temizle
• Ctrl+Alt+S: Ekran görüntüsü al

ÇİZİM MODUNDAYKEN
• 1 – 5: Renk seç (Kırmızı, Sarı, Yeşil, Mavi, Beyaz)
• P / A / R / T: Serbest çizgi / ok / dikdörtgen / metin
• [ ve ]: Metin boyutunu küçült / büyüt
• Ctrl+Z: Son çizimi geri al
• Sağ tık: Tüm çizimleri temizle
• Esc: Çizim modundan çık

METİN KUTUSU AÇIKKEN
• Enter: Metni kaydet
• Esc: İptal et

KISAYOL TUŞLARI SEÇENEĞİ
Açıksa, Ctrl / Alt / Win ile basılan tuşlar ile Enter, Esc, F1–F12 gibi özel tuşlar kayda kısa rozet olarak eklenir. Düz harfler ve rakamlar kayda girmez."""),
]


# Simgeler: Windows'un Segoe MDL2 Assets yazı tipinden (Windows 10/11'de vardır). Yoksa Unicode yedekleri kullanılır.
ICON_FONT_OK = False  # App açılırken yazı tipi varlığı denetlenir
ICON_CODES = {"record": "\ue7c8", "mic": "\ue720", "camera": "\ue714", "pencil": "\ue70f", "clock": "\ue823",
              "share": "\ue72d", "folder": "\ue8b7", "keyboard": "\ue765", "help": "\ue897",
              "fullscreen": "\ue740", "window": "\ue737", "region": "\ue7a8",
              "pause": "\ue769", "trim": "\ue7a8", "reveal": "\ue8da", "shot": "\ue722"}
ICON_FALLBACK = {"record": "●", "mic": "♪", "camera": "◉", "pencil": "✎", "clock": "◷", "share": "↗",
                 "folder": "▤", "keyboard": "⌨", "help": "?", "fullscreen": "▣", "window": "▭", "region": "⬚"}


def icon_glyph(key):
    """(karakter, yazı tipi) döndürür. Segoe MDL2 yoksa Unicode yedeği kullanılır."""
    if ICON_FONT_OK and key in ICON_CODES:
        return ICON_CODES[key], ("Segoe MDL2 Assets", 11)
    return ICON_FALLBACK.get(key, ""), ("Segoe UI", 10)


def _work_area():
    """Ekranın kullanılabilir alanı (görev çubuğu hariç) piksel olarak: (sol, üst, sağ, alt). Windows dışında None."""
    if sys.platform != "win32":
        return None

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    rect = RECT()
    if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
        return rect.left, rect.top, rect.right, rect.bottom
    return None


def mdl2_photo(key, px, rgb):
    """Segoe MDL2 simgesini PhotoImage olarak üretir (düğme resmi için). Font yoksa None döner."""
    if not ICON_FONT_OK or key not in ICON_CODES:
        return None
    from PIL import Image, ImageDraw, ImageFont, ImageTk
    path = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "segmdl2.ttf")
    if not os.path.exists(path):
        return None
    font = ImageFont.truetype(path, px)
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((px / 2, px / 2), ICON_CODES[key], font=font, fill=rgb, anchor="mm")
    return ImageTk.PhotoImage(img)


def ui_scale(widget):
    """Ekran ölçeği: 100% için 1.0, 150% için 1.5 (Tk 'scaling' değeri 96 DPI'da 96/72 = 1.333'tür)."""
    return widget.tk.call("tk", "scaling") / (96 / 72)


class TopNotebook(tk.Frame):
    """Üstte yatay sekme çubuğu (ttk.Notebook yerine).

    add(frame, text=..., icon=...) ile sayfa eklenir; sayfalar .content içinde yaşar. Sekme değişince
    <<NotebookTabChanged>> olayı üretilir ve select() seçili sayfanın yolunu döndürür. bar, sağ tarafa ek
    öğe (dil seçimi gibi) koymak için kullanılır.
    """

    def __init__(self, master):
        T = THEME
        super().__init__(master, bg=T["bg"])
        self.bar = tk.Frame(self, bg=T["side"])
        self.bar.pack(side="top", fill="x")
        tk.Frame(self, bg=T["border_soft"], height=1).pack(side="top", fill="x")
        self._tabs = tk.Frame(self.bar, bg=T["side"])
        self._tabs.pack(side="left", fill="y", padx=(12, 0))
        # Sabit içerik boyutu: sayfa değişince pencere boyutu zıplamaz
        k = ui_scale(self)
        # İçerik kaydırılabilir: pencere küçükse sığmayan kısım dikey kaydırmayla görülür
        wrap = tk.Frame(self, bg=T["bg"])
        wrap.pack(side="top", fill="both", expand=True, padx=16, pady=12)
        self._vsb = ttk.Scrollbar(wrap, orient="vertical", command=lambda *a: self._canvas.yview(*a))
        self._canvas = tk.Canvas(wrap, bg=T["bg"], highlightthickness=0, bd=0,
                                 width=round(928 * k), height=round(400 * k),
                                 yscrollcommand=lambda a, b: self._on_yscroll(a, b))
        self._canvas.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(self._canvas, bg=T["bg"])
        self._win = self._canvas.create_window(0, 0, window=self.content, anchor="nw")
        self._canvas.bind("<Configure>", lambda e: self.after_idle(self._layout))
        self.content.bind("<Configure>", lambda e: self.after_idle(self._layout))
        self._canvas.bind("<Enter>", lambda e: self._canvas.bind_all("<MouseWheel>", self._wheel))
        self._canvas.bind("<Leave>", lambda e: self._canvas.unbind_all("<MouseWheel>"))
        self._pages = []  # {"frame", "row", "bar", "lbl"}
        self._current = None
        self._icons_on = True
        self.bind("<Configure>", lambda e: self.after_idle(self._on_resize))
        self.after_idle(self._on_resize)  # ilk yerleşimden sonra bir kez daha

    def _on_resize(self, event=None):
        """Simgeler yalnızca sığarsa gösterilir: sekmeler (simgelerle) ile sağdaki dil seçici çakışmasın."""
        bar_w = self.bar.winfo_width()
        reserve = sum(w.winfo_reqwidth() for w in self.bar.winfo_children() if w is not self._tabs) + 40
        icons_w = sum(p["icon"].winfo_reqwidth() + 6 for p in self._pages if p["icon"] is not None)
        text_w = self._tabs.winfo_reqwidth() - (icons_w if self._icons_on else 0)
        show = text_w + icons_w + reserve <= bar_w
        if show == self._icons_on:
            return
        self._icons_on = show
        for p in self._pages:
            if p["icon"] is None:
                continue
            if show:
                p["icon"].pack(side="left", padx=(0, 6), before=p["lbl"])
            else:
                p["icon"].pack_forget()

    def _layout(self):
        cw = self._canvas.winfo_width()
        ch = self._canvas.winfo_height()
        rh = self.content.winfo_reqheight()
        self._canvas.itemconfigure(self._win, width=cw, height=max(ch, rh))
        self._canvas.configure(scrollregion=(0, 0, cw, max(ch, rh)))
        need = rh > ch
        shown = self._vsb.winfo_ismapped()
        if need and not shown:
            self._vsb.pack(side="right", fill="y", before=self._canvas)
        elif not need and shown:
            self._vsb.pack_forget()
            self._canvas.yview_moveto(0)

    def _on_yscroll(self, first, last):
        self._vsb.set(first, last)

    def _wheel(self, event):
        if self._vsb.winfo_ismapped():
            self._canvas.yview_scroll(int(-event.delta / 120), "units")

    def add(self, frame, text="", icon=""):
        T = THEME
        row = tk.Frame(self._tabs, bg=T["side"], cursor="hand2")
        row.pack(side="left", fill="y")
        inner = tk.Frame(row, bg=T["side"], cursor="hand2")
        inner.pack(side="top", padx=7, pady=(11, 8))
        ic = None
        if icon:
            glyph, font = icon_glyph(icon)
            ic = tk.Label(inner, text=glyph, bg=T["side"], fg=T["muted"], font=font, cursor="hand2")
            ic.pack(side="left", padx=(0, 6))
        label = tk.Label(inner, text=text, bg=T["side"], fg=T["muted"], font=("Segoe UI", 9), cursor="hand2")
        label.pack(side="left")
        bar = tk.Frame(row, height=3, bg=T["side"])
        bar.pack(side="bottom", fill="x")
        page = {"frame": frame, "row": row, "inner": inner, "bar": bar, "lbl": label, "icon": ic}
        self._pages.append(page)
        for w in [row, inner, label, bar] + ([ic] if ic else []):
            w.bind("<Button-1>", lambda e, p=page: self._activate(p))
            w.bind("<Enter>", lambda e, p=page: self._hover(p, True))
            w.bind("<Leave>", lambda e, p=page: self._hover(p, False))
        if self._current is None:
            self._activate(page)

    def _paint(self, page, bg, fg, font_bold):
        for w in (page["row"], page["inner"], page["lbl"]) + ((page["icon"],) if page["icon"] else ()):
            w.configure(bg=bg)
        page["lbl"].configure(fg=fg, font=("Segoe UI", 9, "bold") if font_bold else ("Segoe UI", 9))
        if page["icon"]:
            page["icon"].configure(fg=fg)

    def _hover(self, page, on):
        if page["frame"] is self._current:
            return
        self._paint(page, THEME["nav_hover"] if on else THEME["side"], THEME["muted"], False)

    def _activate(self, page):
        if page["frame"] is self._current:
            return
        T = THEME
        for p in self._pages:
            selected = p is page
            p["frame"].pack_forget()
            p["bar"].configure(bg=T["accent"] if selected else T["side"])
            self._paint(p, T["side"], T["fg"] if selected else T["muted"], selected)
        page["frame"].pack(in_=self.content, fill="both", expand=True)
        self._current = page["frame"]
        self.after_idle(self._layout)  # sayfa değişince kaydırma çubuğu yeniden hesaplanır
        self.event_generate("<<NotebookTabChanged>>")

    def select(self):
        return str(self._current) if self._current is not None else ""


SideNotebook = TopNotebook  # eski ad (test betikleri için)


def build_help_tab(frame):
    """Yardım sekmesi: solda konu listesi, sağda seçili konunun okuma paneli."""
    T = THEME
    topics = tk.Listbox(frame, width=34, height=20, bd=0, highlightthickness=0, exportselection=False,
                        bg=T["side"], fg=T["fg"], selectbackground=T["sel"], selectforeground=T["fg"],
                        activestyle="none", font=("Segoe UI", 10))
    topics.pack(side="left", fill="y")
    txt = tk.Text(frame, wrap="word", height=20, width=60, bd=0, highlightthickness=0,
                  bg=T["field"], fg=T["fg"], insertbackground=T["fg"], padx=14, pady=12,
                  font=("Segoe UI", 10), cursor="arrow")
    sb = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
    txt.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    txt.pack(side="left", fill="both", expand=True, padx=(10, 0))
    txt.tag_configure("h", font=("Segoe UI", 12, "bold"), foreground=T["accent"], spacing3=8)

    def show(index):
        hk, hd, bk, bd = HELP_SECTIONS[index]
        txt.configure(state="normal")
        txt.delete("1.0", "end")
        txt.insert("end", t(hk, hd) + "\n", "h")
        txt.insert("end", t(bk, bd) + "\n")
        txt.configure(state="disabled")
        txt.yview_moveto(0)

    for hk, hd, bk, bd in HELP_SECTIONS:
        topics.insert("end", "  " + t(hk, hd))

    def on_pick(_event):
        sel = topics.curselection()
        if sel:
            show(sel[0])

    topics.bind("<<ListboxSelect>>", on_pick)
    topics.selection_set(0)
    show(0)


TEMP_PREFIXES = ("screenrec_", "fsr_fx_", "fsr_pv_")  # tempfile.mkdtemp önekleri (kayıt, efekt, önizleme)


def leftover_temp_items():
    """Uygulamanın geçici klasör ve dosyaları (kayıt, efekt önizlemesi, GIF). Bulunamazsa boş liste."""
    base = tempfile.gettempdir()
    try:
        names = os.listdir(base)
    except OSError:
        return []
    items = []
    for name in names:
        p = os.path.join(base, name)
        if os.path.isdir(p) and name.startswith(TEMP_PREFIXES):
            items.append(p)
        elif os.path.isfile(p) and name.startswith("feescreenrec_gif_") and name.endswith(".mp4"):
            items.append(p)
    return items


def item_size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.hotkeys = load_hotkeys()  # kısayollar; düğme ve durum metinleri bunu kullanır
        apply_theme(self)
        icon_path = os.path.join(_resource_dir(), "assets", "icon.ico")
        if os.path.exists(icon_path):
            try:
                self.iconbitmap(icon_path)
            except tk.TclError:
                pass
        self.title(f"FeeScreenRec {APP_VERSION}")
        self.resizable(False, False)
        self.recorder = None
        self.started_at = None
        self.region = None
        self.window_hwnd = None  # seçili pencerenin tutamacı (PrintWindow için)
        self.sched_start_var = tk.StringVar(value="")  # zamanlı kayıt: başlangıç saati (SS:DD)
        self.sched_min_var = tk.StringVar(value="30")  # zamanlı kayıt: süre (dakika)
        self.sched_at = None  # bekleyen başlangıç zamanı (datetime)
        self.sched_stop_at = None  # zamanlı başlatılan kaydın otomatik durma zamanı
        self.sched_duration = dt.timedelta(minutes=30)
        self._sched_loop = False  # zamanlayıcı döngüsü çalışıyor mu
        self._pending_update = None  # arka planda bulunan yeni sürüm bilgisi
        self._update_asked = False  # kullanıcıya bu oturumda zaten soruldu mu
        self.last_output = None  # son kaydedilen dosya (kırpma penceresi için)
        self.draw_overlay = None  # açıksa çizim katmanı
        self.color_var = tk.StringVar(value=DEFAULT_COLOR)  # çizgi rengi (ana pencere + çizim katmanı)
        self.text_size_var = tk.StringVar(value="Orta")  # metin boyutu
        self.stroke_var = tk.StringVar(value=DEFAULT_STROKE)  # çizgi kalınlığı
        self.click_var = tk.BooleanVar(value=True)  # tıklamaları vurgula
        self.cursor_var = tk.BooleanVar(value=True)  # imleci göster
        self.halo_var = tk.BooleanVar(value=False)  # imlecin etrafında vurgu halkası
        self.key_var = tk.BooleanVar(value=True)  # kısayol tuşlarını göster
        self.quality_var = tk.StringVar(value=DEFAULT_QUALITY)  # kayıt kalitesi profili
        self.mix_var = tk.BooleanVar(value=True)  # ilk ses izi olarak karışım eklensin mi
        self.countdown_var = tk.BooleanVar(value=get_setting("countdown", "1") == "1")  # 3 sn geri sayım
        self._countdown = None  # geri sayım sürerken {"win": pencere, "n": kalan sn}
        self.chrome_var = tk.BooleanVar(value=get_setting("rec_chrome", "1") == "1")  # çerçeve + kontrol çubuğu
        self.chrome = None  # kayıt sırasında RecordingChrome
        self._zoom_job = None  # otomatik zoom sürerken {"thread", "result", "progress"}

        with mss.MSS() as sct:
            self.monitors = list(sct.monitors[1:])

        self.out_dir = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "Videos"))
        self.fps_var = tk.StringVar(value="30")
        self.sys_var = tk.BooleanVar(value=True)
        self.mic_var = tk.BooleanVar(value=True)
        self.sys_gain = tk.DoubleVar(value=100.0)
        self.mic_gain = tk.DoubleVar(value=100.0)
        self.sys_pct = tk.StringVar(value="100%")
        self.mic_pct = tk.StringVar(value="100%")
        self.region_var = tk.StringVar(value="Tam ekran")
        self.cam_var = tk.StringVar(value="Kapalı")
        self.cam_pos_var = tk.StringVar(value="Sağ alt")
        self.cam_size_var = tk.StringVar(value="Orta")
        self.cam_shape_var = tk.StringVar(value="Dikdörtgen")
        self.status_var = tk.StringVar(value=t("status.ready", "Hazır") + "  " + t("status.hint", "({a}: başlat/durdur, {b}: duraklat)").format(a=hotkey_text(self.hotkeys["start"]), b=hotkey_text(self.hotkeys["pause"])))
        self.time_var = tk.StringVar(value="00:00:00")

        self.tray = None
        self.tray_q = queue.Queue()  # tepsi menüsünden gelen komutlar (Tk ana iş parçacığında işlenir)
        self._tray_state = None

        global ICON_FONT_OK
        import tkinter.font as tkfont
        ICON_FONT_OK = "Segoe MDL2 Assets" in tkfont.families(self)
        self._build_ui()
        k = ui_scale(self)  # DPI'ya göre boyut: 150% ölçekte aynı düzen sığsın
        w, h = round(960 * k), round(580 * k)
        mw, mh = round(860 * k), round(520 * k)
        area = _work_area()  # ekranın kullanılabilir alanına sığdır (görev çubuğu hariç)
        x = y = 40
        if area:
            left, top, right, bottom = area
            aw, ah = right - left, bottom - top
            w, h = min(w, aw - 20), min(h, ah - 48)  # başlık çubuğu (~31 px) ve kenarlık için pay
            mw, mh = min(mw, w), min(mh, h)
            x, y = left + max(0, (aw - w) // 2), top  # üstten hizalı: alt çubuk görev çubuğunun üstünde kalır
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(mw, mh)
        self.after(150, lambda: _dark_titlebar(self))  # pencere oluştuktan sonra koyu başlık çubuğu
        self._register_hotkeys()
        self._setup_tray()
        self._poll_meters()
        self._poll_tray()
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)

    def _card(self, parent):
        """Kayıt sekmesindeki kart: 1px kenarlıklı, panel zeminli çerçeve. (dış çerçeve, iç alan) döndürür."""
        outer = tk.Frame(parent, bg=THEME["border_soft"])
        inner = ttk.Frame(outer, style="Card.TFrame", padding=(16, 14))
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        return outer, inner

    def _sync_mode_cards(self):
        """Seçili kartı gerçek kayıt modundan çizer: pencere, özel bölge veya tam ekran."""
        mode = "window" if self.window_hwnd else ("region" if self.region else "fullscreen")
        for key, card in self.mode_cards.items():
            color = THEME["accent"] if key == mode else THEME["border_soft"]
            card.configure(highlightbackground=color, highlightcolor=color)

    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}
        T = THEME
        root = ttk.Frame(self)
        root.pack(fill="both", expand=True)

        # Alt kayıt dock'u: kayıt düğmeleri, süre, ikincil işlemler ve durum her sekmede görünür.
        tk.Frame(root, bg=T["border_soft"], height=1).pack(side="bottom", fill="x")
        dock = tk.Frame(root, bg=T["side"])
        dock.pack(side="bottom", fill="x")
        status_row = tk.Frame(dock, bg=T["side"])
        status_row.pack(fill="x", padx=16, pady=(8, 0))
        ttk.Label(status_row, textvariable=self.status_var, style="Dock.Muted.TLabel").pack(side="left")
        dock_in = tk.Frame(dock, bg=T["side"])
        dock_in.pack(fill="x", padx=16, pady=(6, 10))
        self._dock_imgs = []  # PhotoImage'ler çöp toplayıcıya gitmesin diye burada tutulur

        def dock_text(text):
            return re.sub(r"^\S+\s+", "", text) if ICON_FONT_OK else text

        def dock_btn(key, text, **kw):
            img = mdl2_photo(key, round(16 * ui_scale(self)), (230, 230, 230))
            if img is not None:
                self._dock_imgs.append(img)
                kw.update(image=img, compound="left")
            return dock_text(text) if img is not None else text, kw

        txt, kw = dock_btn("record", t("btn.start", "● Kaydı Başlat") + self._hk_suffix("start"))
        self.start_btn = ttk.Button(dock_in, text=txt, command=self.toggle_record, style="Accent.TButton", **kw)
        self.start_btn.pack(side="left", ipady=6)
        txt, kw = dock_btn("pause", t("btn.pause", "❚❚ Duraklat") + self._hk_suffix("pause"))
        self.pause_btn = ttk.Button(dock_in, text=txt, command=self.toggle_pause, state="disabled", **kw)
        self.pause_btn.pack(side="left", padx=(8, 0))
        tk.Label(dock_in, text="●", bg=T["side"], fg=T["accent"], font=("Segoe UI", 11)).pack(side="left", padx=(18, 6))
        self.time_lbl = ttk.Label(dock_in, textvariable=self.time_var, style="Dock.Time.TLabel")
        self.time_lbl.pack(side="left")
        for key, text, cmd, extra in (
                ("shot", t("btn.shot", "📷 Görüntü"), self.take_screenshot, {}),
                ("reveal", t("btn.reveal", "📂 Gezgin'de göster"), self._reveal_last, {}),
                ("trim", t("btn.edit", "✂ Kırp..."), self._open_trim, {"width": 10})):
            txt, kw = dock_btn(key, text)
            kw.update(extra)
            ttk.Button(dock_in, text=txt, command=cmd, **kw).pack(side="right", padx=(6, 0))

        nb = TopNotebook(root)
        nb.pack(fill="both", expand=True)
        tab_icons = {"tab.record": "record", "tab.audio": "mic", "tab.camera": "camera", "tab.draw": "pencil",
                     "tab.schedule": "clock", "tab.share": "share", "tab.files": "folder", "tab.hotkeys": "keyboard",
                     "tab.help": "help"}

        def tab(key, default):
            frame = ttk.Frame(nb.content, padding=12)
            nb.add(frame, text=t(key, default), icon=tab_icons.get(key, ""))
            return frame

        # --- Kayıt: iki kart. Sol: yakalama alanı (mod düğmeleri). Sağ: video ve kayıt ayarları.
        rec = tab("tab.record", "Kayıt")
        rec.columnconfigure(0, weight=3)  # sol kart (yakalama alanı) daha geniş
        rec.columnconfigure(1, weight=2)
        rec.rowconfigure(0, weight=1)

        area_outer, area = self._card(rec)
        area_outer.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        ttk.Label(area, text=t("card.area", "Yakalama Alanı"), style="Card.Title.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        ttk.Label(area, text=t("lbl.screen", "Ekran:"), style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=3)
        names = [f"Ekran {i} ({m['width']}x{m['height']})"
                 for i, m in enumerate(self.monitors, start=1)]
        self.mon_combo = ttk.Combobox(area, values=names, state="readonly", width=24)
        self.mon_combo.current(0)
        self.mon_combo.grid(row=1, column=1, columnspan=2, sticky="w", pady=3)
        ttk.Label(area, text=t("lbl.area", "Alan:"), style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Label(area, textvariable=self.region_var, style="Card.TLabel").grid(
            row=2, column=1, columnspan=2, sticky="w", pady=3)
        modes = ttk.Frame(area, style="Card.TFrame")
        modes.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        self.mode_cards = {}
        for i, (key, title, desc, cmd) in enumerate((
                ("fullscreen", t("btn.fullscreen", "Tam ekran"), t("mode.full.desc", "Bütün ekranı kaydeder"), self._reset_region),
                ("window", t("btn.window", "Pencere"), t("mode.window.desc", "Seçilen uygulamayı kaydeder"), self._pick_window),
                ("region", t("mode.region.title", "Özel Bölge"), t("mode.region.desc", "Ekranın bir alanını seçin"), self._pick_region))):
            modes.columnconfigure(i, weight=1, uniform="modes")
            card = tk.Frame(modes, bg=T["field"], cursor="hand2", highlightthickness=2,
                            highlightbackground=T["border_soft"], highlightcolor=T["border_soft"])
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            glyph, gfont = icon_glyph(key)
            ic = tk.Label(card, text=glyph, bg=T["field"], fg=T["fg"], font=(gfont[0], 20 if ICON_FONT_OK else 16),
                          cursor="hand2")
            ic.pack(pady=(14, 6))
            tl = tk.Label(card, text=title, bg=T["field"], fg=T["fg"], font=("Segoe UI", 10, "bold"), cursor="hand2")
            tl.pack()
            dl = tk.Label(card, text=desc, bg=T["field"], fg=T["muted"], font=("Segoe UI", 9), wraplength=120,
                          justify="center", cursor="hand2")
            dl.pack(pady=(3, 14), padx=8)
            for w in (card, ic, tl, dl):
                w.bind("<Button-1>", lambda e, c=cmd: c())
            self.mode_cards[key] = card
        self.region_var.trace_add("write", lambda *a: self._sync_mode_cards())
        self._sync_mode_cards()

        set_outer, sets = self._card(rec)
        set_outer.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        ttk.Label(sets, text=t("card.settings", "Video ve Kayıt Ayarları"), style="Card.Title.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))
        ttk.Label(sets, text=t("lbl.fps", "FPS:"), style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Combobox(sets, textvariable=self.fps_var, values=["15", "24", "30", "60"],
                     width=6, state="readonly").grid(row=1, column=1, sticky="w", padx=(6, 14), pady=3)
        ttk.Label(sets, text=t("lbl.quality", "Kalite:"), style="Card.TLabel").grid(row=1, column=2, sticky="w", pady=3)
        ttk.Combobox(sets, textvariable=self.quality_var, values=list(QUALITY_PROFILES),
                     width=9, state="readonly").grid(row=1, column=3, sticky="w", padx=(6, 0), pady=3)
        ttk.Label(sets, text=t("lbl.folder", "Klasör:"), style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Entry(sets, textvariable=self.out_dir, width=24).grid(row=2, column=1, columnspan=2, sticky="ew", padx=6, pady=3)
        ttk.Button(sets, text=t("btn.browse", "Seç..."), command=self._pick_dir).grid(row=2, column=3, sticky="w", pady=3)
        ttk.Checkbutton(sets, text=t("chk.countdown", "Başlamadan önce 3 sn geri say"), variable=self.countdown_var,
                        style="Card.TCheckbutton",
                        command=lambda: set_setting("countdown", "1" if self.countdown_var.get() else "0")).grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(12, 0))
        ttk.Checkbutton(sets, text=t("chk.chrome", "Kayıt sırasında çerçeve ve kontrol çubuğu göster"),
                        variable=self.chrome_var, style="Card.TCheckbutton",
                        command=lambda: set_setting("rec_chrome", "1" if self.chrome_var.get() else "0")).grid(
            row=4, column=0, columnspan=4, sticky="w", pady=(4, 0))

        # --- Ses: kaynak açma/kapama, canlı seviye, kazanç
        aud = tab("tab.audio", "Ses")
        self.sys_meter = self._audio_row(aud, 0, t("audio.sys", "Sistem sesi (hoparlör)"), self.sys_var,
                                         self.sys_gain, self.sys_pct)
        self.mic_meter = self._audio_row(aud, 1, t("audio.mic", "Mikrofon"), self.mic_var,
                                         self.mic_gain, self.mic_pct)
        ttk.Checkbutton(aud, text=t("chk.mix", "Karışık ses izi"), variable=self.mix_var).grid(
            row=2, column=0, columnspan=4, sticky="w", padx=4, pady=(12, 0))

        # --- Kamera: web kamerası ve görünüm
        cam = tab("tab.camera", "Kamera")
        ttk.Label(cam, text=t("frame.webcam", "Web kamerası")).grid(row=0, column=0, sticky="w", **pad)
        ttk.Combobox(cam, textvariable=self.cam_var, width=14, state="readonly",
                     values=["Kapalı", "Kamera 0", "Kamera 1", "Kamera 2"]).grid(row=0, column=1, sticky="w", **pad)
        for i, (label, var, values) in enumerate([
                (t("cam.pos", "Konum"), self.cam_pos_var, CAM_POSITIONS),
                (t("cam.size", "Boyut"), self.cam_size_var, list(CAM_SIZES)),
                (t("cam.shape", "Şekil"), self.cam_shape_var, CAM_SHAPES)], start=1):
            ttk.Label(cam, text=label).grid(row=i, column=0, sticky="w", **pad)
            ttk.Combobox(cam, textvariable=var, values=values, width=14,
                         state="readonly").grid(row=i, column=1, sticky="w", **pad)

        # --- Çizim ve fare
        drw = tab("tab.draw", "Çizim ve fare")
        self.draw_btn = ttk.Button(drw, text=t("btn.draw", "🖍 Çiz") + self._hk_suffix("draw"), width=22,
                   command=self.toggle_draw)
        self.draw_btn.grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(drw, text=t("lbl.color", "Renk:")).grid(row=1, column=0, sticky="w", **pad)
        ttk.Combobox(drw, textvariable=self.color_var, values=list(DRAW_COLORS), state="readonly",
                     width=12).grid(row=1, column=1, sticky="w", **pad)
        ttk.Label(drw, text=t("lbl.text_size", "Metin:")).grid(row=2, column=0, sticky="w", **pad)
        ttk.Combobox(drw, textvariable=self.text_size_var, values=list(TEXT_SIZES), state="readonly",
                     width=12).grid(row=2, column=1, sticky="w", **pad)
        ttk.Label(drw, text=t("lbl.line", "Çizgi:")).grid(row=3, column=0, sticky="w", **pad)
        ttk.Combobox(drw, textvariable=self.stroke_var, values=list(STROKE_WIDTHS), state="readonly",
                     width=12).grid(row=3, column=1, sticky="w", **pad)
        ttk.Checkbutton(drw, text=t("chk.click", "Tıklama halkası"),
                        variable=self.click_var).grid(row=4, column=0, columnspan=2, sticky="w", padx=4, pady=(12, 2))
        ttk.Checkbutton(drw, text=t("chk.cursor", "İmleç"),
                        variable=self.cursor_var).grid(row=5, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Checkbutton(drw, text=t("chk.keys", "Kısayol tuşları"),
                        variable=self.key_var).grid(row=6, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Checkbutton(drw, text=t("chk.halo", "İmleç vurgu halkası"),
                        variable=self.halo_var).grid(row=7, column=0, columnspan=2, sticky="w", padx=4, pady=2)

        # --- Zamanlama
        sch = tab("tab.schedule", "Zamanlama")
        ttk.Label(sch, text=t("lbl.sched_start", "Başlangıç (saat:dakika):")).grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(sch, textvariable=self.sched_start_var, width=8).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(sch, text=t("lbl.duration", "Süre (dk):")).grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(sch, textvariable=self.sched_min_var, width=8).grid(row=1, column=1, sticky="w", **pad)
        sch_btns = ttk.Frame(sch)
        sch_btns.grid(row=2, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(sch_btns, text=t("btn.schedule", "Zamanla"), command=self._arm_schedule).pack(side="left")
        ttk.Button(sch_btns, text=t("btn.cancel_schedule", "Zamanlamayı iptal"),
                   command=self._cancel_schedule).pack(side="left", padx=4)

        # --- Paylaşım
        shr = tab("tab.share", "Paylaşım")
        ttk.Button(shr, text=t("btn.drive", "☁ Drive'a yükle (seçilen kişiler)"),
                   command=self._upload_drive).grid(row=0, column=0, sticky="w", **pad)

        self.files_tab = tab("tab.files", "Kayıtlar")
        self._build_files_tab(self.files_tab)
        nb.bind("<<NotebookTabChanged>>",
                lambda e: self._refresh_files() if nb.select() == str(self.files_tab) else None)
        self._build_hotkey_tab(tab("tab.hotkeys", "Kısayollar"))
        build_help_tab(tab("tab.help", "Yardım"))

        # Üst çubuğun sağında: dil seçimi
        self.lang_var = tk.StringVar(value=SUPPORTED_LANGS[get_language()])
        lang_combo = ttk.Combobox(nb.bar, textvariable=self.lang_var, values=list(SUPPORTED_LANGS.values()),
                                  state="readonly", width=9)
        lang_combo.pack(side="right", padx=(0, 16), pady=8)
        lang_combo.bind("<<ComboboxSelected>>", self._on_language_change)
        ttk.Label(nb.bar, text=t("lbl.language", "Dil:"), style="Bar.TLabel").pack(side="right", padx=(0, 6))

    def _audio_row(self, parent, row, text, enabled_var, gain_var, pct_var):
        """Bir ses kaynağı için: [onay kutusu] [seviye çubuğu] [kazanç kaydırıcı] [%]."""
        ttk.Checkbutton(parent, text=text, variable=enabled_var, width=22).grid(
            row=row, column=0, sticky="w", padx=4, pady=3)
        meter = ttk.Progressbar(parent, maximum=100, length=170)
        meter.grid(row=row, column=1, padx=4)
        ttk.Scale(parent, from_=0, to=200, variable=gain_var, length=140,
                  command=lambda v, p=pct_var: p.set(f"{float(v):.0f}%")).grid(
            row=row, column=2, padx=4)
        ttk.Label(parent, textvariable=pct_var, width=6).grid(row=row, column=3, sticky="w")
        return meter

    def _pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get())
        if d:
            self.out_dir.set(d)

    def toggle_draw(self):
        """Çizim modunu açar/kapatır. Yalnızca kayıt sürerken çalışır."""
        if self.draw_overlay is not None:
            self._close_draw()
            return
        if self.recorder is None:
            self.status_var.set(t("status.draw_first", "Çizim için önce kaydı başlatın."))
            return
        self.draw_overlay = DrawOverlay(self, self.recorder.grab_region,
                                        self.recorder.annotations, on_exit=self._close_draw,
                                        color_var=self.color_var, size_var=self.text_size_var,
                                        width_var=self.stroke_var)
        self.recorder.drawing = True
        if self.chrome is not None:
            self.chrome.lift()
        self.status_var.set(t("status.draw_on", "Çizim açık: araç çubuğundan veya kısayollarla seçin (Esc: kapat)"))

    def _close_draw(self):
        if self.draw_overlay is not None:
            self.draw_overlay.destroy()
            self.draw_overlay = None
        if self.recorder is not None:
            self.recorder.drawing = False
            self.status_var.set(t("status.recording_plain", "Kaydediliyor"))

    def clear_drawings(self):
        if self.recorder is not None:
            self.recorder.annotations.clear()
        if self.draw_overlay is not None:
            self.draw_overlay.clear_strokes()

    def _open_trim(self):
        if self.recorder is not None:
            messagebox.showinfo(t("title.info", "Bilgi"), t("info.stop_first", "Kırpmadan önce kaydı durdurun."))
            return
        TrimWindow(self, self.last_output)

    def _pick_region(self):
        mon = self.monitors[self.mon_combo.current()]
        sel = RegionSelector(self, mon)
        self.wait_window(sel)
        if sel.result:
            self.region = sel.result
            self.window_hwnd = None
            self.region_var.set(f"{sel.result['width']}x{sel.result['height']} ({t('lbl.region', 'bölge')})")
        else:
            self.status_var.set(t("status.region_cancel", "Bölge seçimi iptal edildi (en az 50x50 sürükleyin)."))

    def _reveal_last(self):
        """Son kaydedilen dosyayı Dosya Gezgini'nde seçili olarak açar. Hiçbir yere yüklemez."""
        path = self.last_output
        if not path or not os.path.exists(path):
            messagebox.showinfo(t("title.info", "Bilgi"), t("info.nothing_show", "Gösterilecek kayıt yok. Önce bir kayıt yapın."))
            return
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])

    def _on_language_change(self, _event=None):
        """Dili veritabanına kaydeder; arayüz bir sonraki açılışta yeni dille kurulur."""
        code = next(c for c, name in SUPPORTED_LANGS.items() if name == self.lang_var.get())
        set_language(code)
        messagebox.showinfo(t("title.lang", "Dil"), t("lbl.lang_note", "Dil değişikliği, uygulama yeniden açıldığında uygulanır."))

    def _upload_drive(self):
        """Son kaydı Drive'a yükler; bağlantıyı yalnızca girilen Google hesapları açabilir."""
        path = self.last_output
        if not path or not os.path.exists(path):
            messagebox.showinfo(t("title.info", "Bilgi"), t("info.nothing_up", "Yüklenecek kayıt yok. Önce bir kayıt yapın."))
            return
        try:
            cfg = google_client_config()
        except ValueError as e:
            messagebox.showerror(t("title.error", "Hata"), str(e))
            return
        if cfg is None:
            messagebox.showinfo(t("title.info", "Bilgi"), drive_setup_hint())
            return
        # Son kullanılan adresler önerilir: tek tıkla yeniden paylaşım için bir kez Tamam demek yeter.
        raw = simpledialog.askstring(
            t("drive.ask_title", "Paylaşılacak kişiler"),
            t("drive.ask_prompt", "Bağlantıyı açabilecek Google e-posta adreslerini yazın\n(virgülle ayırın):"),
            initialvalue=get_setting("drive_emails", ""), parent=self)
        if not raw:
            return
        try:
            emails = parse_emails(raw)
        except ValueError as e:
            messagebox.showerror(t("title.error", "Hata"), str(e))
            return
        set_setting("drive_emails", ", ".join(emails))

        result = {}

        def worker():
            try:
                result["link"], result["failed"] = drive_upload(path, emails)
            except Exception as e:
                result["error"] = e

        self.status_var.set(t("drive.uploading", "Drive'a yükleniyor... (tarayıcıda Google girişi istenebilir)"))
        th = threading.Thread(target=worker, daemon=True)
        th.start()
        self._wait_drive(th, result, emails)

    def _wait_drive(self, th, result, emails):
        if th.is_alive():
            self.after(300, lambda: self._wait_drive(th, result, emails))
            return
        if "error" in result:
            self.status_var.set(t("drive.fail_status", "Drive yüklemesi başarısız."))
            messagebox.showerror(t("title.error", "Hata"), t("drive.failed", "Drive'a yüklenemedi:\n{err}").format(err=result['error']))
            return
        link = result.get("link") or ""
        self.clipboard_clear()
        self.clipboard_append(link)
        self.status_var.set(t("drive.done_status", "Drive'a yüklendi; bağlantı panoya kopyalandı."))
        text = (t("drive.done", "Yüklendi. Bağlantı panoya kopyalandı:\n{link}\n\n").format(link=link) +
                t("drive.only", "Yalnızca şu hesaplar açabilir: {emails}").format(
                    emails=', '.join(e for e in emails if e not in dict(result.get("failed", [])))))
        if result.get("failed"):
            bad = "\n".join(f"{e}: {err}" for e, err in result["failed"])
            text += "\n\n" + t("drive.partial", "Şu adreslere izin verilemedi (dosya yüklendi, bağlantı yine de kopyalandı):\n{bad}").format(bad=bad)
            messagebox.showwarning(t("title.ok", "Tamam"), text)
        else:
            messagebox.showinfo(t("title.ok", "Tamam"), text)

    def _offer_temp_cleanup(self):
        """Hata sonrası kalan geçici dosyaları listeler ve yalnızca kullanıcı onaylarsa siler."""
        items = leftover_temp_items()
        if not items:
            return
        size = sum(item_size(p) for p in items)
        if not messagebox.askyesno(
                t("tmp.title", "Geçici dosyalar"),
                t("tmp.ask", "Hatadan kalan {n} geçici öğe ({mb:.1f} MB) var.\nSilinsin mi?").format(
                    n=len(items), mb=size / (1024 * 1024)), parent=self):
            return
        for p in items:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    os.remove(p)
                except OSError:
                    pass
        self.status_var.set(t("tmp.done", "Geçici dosyalar temizlendi."))

    def _pick_window(self):
        pick = WindowPicker(self)
        self.wait_window(pick)
        if pick.result:
            title, rect, hwnd = pick.result
            self.region = rect
            self.window_hwnd = hwnd
            short = title if len(title) <= 26 else title[:23] + "..."
            self.region_var.set(f"Pencere: {short}")
            self.status_var.set(t("status.window_region", "Pencere bölge olarak alındı; pencere kayıt sırasında taşınırsa bölge sabit kalır."))

    def _reset_region(self):
        self.region = None
        self.window_hwnd = None
        self.region_var.set("Tam ekran")

    # ---------------------------------------------------------- kayıtlar sekmesi
    FILE_PATTERNS = ("kayit_*.mp4", "kayit_*.gif", "ekran_*.png")

    def _build_files_tab(self, frame):
        cols = ("name", "date", "size")
        self.files_tree = ttk.Treeview(frame, columns=cols, show="headings", height=9, selectmode="browse")
        for c, (text, w) in zip(cols, ((t("files.name", "Dosya"), 300), (t("files.date", "Tarih"), 130),
                                       (t("files.size", "Boyut"), 80))):
            self.files_tree.heading(c, text=text)
            self.files_tree.column(c, width=w, anchor="w" if c == "name" else "e")
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.files_tree.yview)
        self.files_tree.configure(yscrollcommand=sb.set)
        self.files_tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.files_tree.bind("<Double-1>", lambda e: self._file_open())
        btns = ttk.Frame(frame)
        btns.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        actions = (("files.open", "Aç", self._file_open),
                   ("files.reveal", "Klasörde göster", self._file_reveal),
                   ("files.trim", "Kırp...", self._file_trim),
                   ("files.zoom", "🔍 Otomatik zoom", self._file_zoom),
                   ("files.delete", "Sil", self._file_delete),
                   ("files.refresh", "Yenile", self._refresh_files))
        for i, (key, default, cmd) in enumerate(actions):  # iki satır, üçer düğme: sayfa genişliğine sığar
            ttk.Button(btns, text=t(key, default), command=cmd).grid(row=i // 3, column=i % 3, sticky="ew", padx=(0, 4), pady=(0, 4))
        self.files_paths = {}

    def _refresh_files(self):
        """Kayıt klasöründeki kayıtları, ekran görüntülerini ve düzenlenmiş dosyaları yeniden listeler (en yeni üstte)."""
        import glob
        folder = self.out_dir.get()
        paths = set()
        for pat in self.FILE_PATTERNS:
            paths.update(glob.glob(os.path.join(folder, pat)))
        items = sorted(((os.path.getmtime(p), p) for p in paths if os.path.isfile(p)), reverse=True)[:300]
        selected = self._file_selected(quiet=True)
        self.files_tree.delete(*self.files_tree.get_children())
        self.files_paths = {}
        for mtime, p in items:
            size = os.path.getsize(p)
            size_txt = f"{size / 1048576:.1f} MB" if size >= 1048576 else f"{max(1, size // 1024)} KB"
            iid = self.files_tree.insert("", "end", values=(
                os.path.basename(p), dt.datetime.fromtimestamp(mtime).strftime("%d.%m.%Y %H:%M"), size_txt))
            self.files_paths[iid] = p
            if p == selected:
                self.files_tree.selection_set(iid)

    def _file_selected(self, quiet=False):
        sel = self.files_tree.selection() if hasattr(self, "files_tree") else ()
        path = self.files_paths.get(sel[0]) if sel else None
        if path is None and not quiet:
            messagebox.showinfo(t("title.info", "Bilgi"), t("files.pick", "Önce listeden bir dosya seçin."))
        return path

    def _select_file(self, path):
        for iid, p in self.files_paths.items():
            if p == path:
                self.files_tree.selection_set(iid)
                self.files_tree.see(iid)

    def _file_open(self):
        path = self._file_selected()
        if path and os.path.exists(path):
            os.startfile(path)

    def _file_reveal(self):
        path = self._file_selected()
        if path and os.path.exists(path):
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')

    def _file_trim(self):
        path = self._file_selected()
        if not path:
            return
        if not path.lower().endswith(".mp4"):
            messagebox.showinfo(t("title.info", "Bilgi"), t("files.mp4_only", "Bu işlem yalnızca MP4 kayıtlar içindir."))
            return
        if self.recorder is not None:
            messagebox.showinfo(t("title.info", "Bilgi"), t("info.stop_first", "Kırpmadan önce kaydı durdurun."))
            return
        TrimWindow(self, path)

    def _file_delete(self):
        path = self._file_selected()
        if not path:
            return
        if not messagebox.askyesno(t("title.confirm", "Onay"),
                                   t("files.ask_delete", "'{name}' Geri Dönüşüm Kutusu'na taşınsın mı?").format(
                                       name=os.path.basename(path))):
            return
        if send_to_recycle_bin(path):
            forget_zoom_clicks(path)
            self.status_var.set(t("files.deleted", "Geri Dönüşüm Kutusu'na taşındı: {name}").format(name=os.path.basename(path)))
        else:
            messagebox.showerror(t("title.error", "Hata"), t("files.delete_failed", "Dosya taşınamadı (açık olabilir)."))
        self._refresh_files()

    def _file_zoom(self):
        path = self._file_selected()
        if not path:
            return
        if self._zoom_job is not None:
            messagebox.showinfo(t("title.info", "Bilgi"), t("zoom.busy", "Bir otomatik zoom işlemi zaten sürüyor."))
            return
        if not path.lower().endswith(".mp4"):
            messagebox.showinfo(t("title.info", "Bilgi"), t("files.mp4_only", "Bu işlem yalnızca MP4 kayıtlar içindir."))
            return
        data = load_zoom_clicks(path)
        if data is None:
            messagebox.showinfo(t("title.info", "Bilgi"), t("zoom.no_data",
                                "Bu dosya için tıklama bilgisi yok. Otomatik zoom yalnızca bu sürümle yapılan "
                                "orijinal kayıtlarda kullanılabilir (düzenlenmiş dosyalarda değil)."))
            return
        if not data["clicks"]:
            messagebox.showinfo(t("title.info", "Bilgi"), t("zoom.no_clicks", "Bu kayıtta tıklama yok; yakınlaştırılacak an bulunamadı."))
            return
        base, _ = os.path.splitext(path)
        dst = f"{base}_zoom.mp4"
        if os.path.exists(dst):
            dst = f"{base}_zoom_{dt.datetime.now().strftime('%H%M%S')}.mp4"
        job = {"progress": 0.0, "result": None, "error": None, "dst": dst}
        quality = self.quality_var.get()  # Tk değişkeni yalnızca ana iş parçacığında okunur

        def worker():
            try:
                job["result"] = build_auto_zoom(path, dst, data["clicks"], quality=quality,
                                                progress=lambda p: job.__setitem__("progress", p))
            except Exception as e:
                job["error"] = e
                if os.path.exists(dst):
                    os.remove(dst)

        job["thread"] = threading.Thread(target=worker, daemon=True)
        self._zoom_job = job
        job["thread"].start()
        self._poll_zoom()

    def _poll_zoom(self):
        job = self._zoom_job
        if job is None:
            return
        if job["thread"].is_alive():
            self.status_var.set(t("zoom.progress", "Otomatik zoom hazırlanıyor: %{p}").format(p=int(job["progress"] * 100)))
            self.after(300, self._poll_zoom)
            return
        self._zoom_job = None
        if job["error"] is not None:
            self.status_var.set(t("zoom.fail_status", "Otomatik zoom başarısız."))
            messagebox.showerror(t("title.error", "Hata"), t("zoom.failed", "Otomatik zoom yapılamadı:\n{e}").format(e=job["error"]))
            return
        name = os.path.basename(job["dst"])
        self.status_var.set(t("zoom.done", "Otomatik zoom kaydedildi: {name}").format(name=name))
        self._refresh_files()
        self._select_file(job["dst"])

    # ---------------------------------------------------------- göstergeler
    def _poll_meters(self):
        """Ses seviye çubuklarını ~12 kez/sn günceller."""
        levels = self.recorder.levels() if self.recorder is not None else {}
        self.sys_meter["value"] = min(100.0, levels.get("system", 0.0) * 100.0)
        self.mic_meter["value"] = min(100.0, levels.get("mic", 0.0) * 100.0)
        self.after(80, self._poll_meters)

    # ---------------------------------------------------------- kayıt kontrolü
    def toggle_record(self):
        if self._countdown is not None:
            self._cancel_countdown()
        elif self.recorder is None:
            if self.countdown_var.get():
                self._begin_countdown(3)
            else:
                self.start()
        else:
            self.stop()

    def _begin_countdown(self, seconds):
        """Seçili ekranın ortasında büyük bir geri sayım gösterir, sonra kaydı başlatır."""
        mon = self.region or self.monitors[self.mon_combo.current()]
        # Geri sayım sürerken kodlayıcı arka planda seçilir; sayım bitince kayıt beklemeden başlar.
        threading.Thread(target=pick_encoder, daemon=True,
                         args=(mon["width"] - mon["width"] % 2, mon["height"] - mon["height"] % 2,
                               self.quality_var.get())).start()
        win = tk.Toplevel(self)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.85)
        win.configure(bg=THEME["bg"])
        lbl = tk.Label(win, text=str(seconds), bg=THEME["bg"], fg=THEME["accent"],
                       font=("Segoe UI", 96, "bold"), width=2)
        lbl.pack(padx=30, pady=10)
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        win.geometry(f"+{mon['left'] + (mon['width'] - w) // 2}+{mon['top'] + (mon['height'] - h) // 2}")
        win.update()
        exclude_from_capture(win, no_activate=True)
        self._countdown = {"win": win, "lbl": lbl, "n": seconds}
        self.status_var.set(t("status.countdown", "Kayıt birazdan başlıyor (iptal: {key})").format(
            key=hotkey_text(self.hotkeys["start"])))
        self.after(1000, self._countdown_step)

    def _countdown_step(self):
        cd = self._countdown
        if cd is None:
            return
        cd["n"] -= 1
        if cd["n"] > 0:
            cd["lbl"].configure(text=str(cd["n"]))
            self.after(1000, self._countdown_step)
            return
        cd["win"].destroy()
        self._countdown = None
        self.update()  # pencere ekrandan kalksın, sonra kayıt başlasın
        self.start()

    def _cancel_countdown(self):
        if self._countdown is not None:
            self._countdown["win"].destroy()
            self._countdown = None
        self.status_var.set(t("status.countdown_cancel", "Geri sayım iptal edildi."))

    def take_screenshot(self):
        """Kayıt alanının (kayıt yoksa seçili alanın) PNG görüntüsünü kaydeder ve panoya kopyalar.

        Kayıt sürüyorsa ekrandaki çizimler de görüntüye işlenir.
        """
        if self.recorder is not None:
            area = self.recorder.grab_region
        else:
            area = self.region or self.monitors[self.mon_combo.current()]
        area = {k: int(area[k]) for k in ("left", "top", "width", "height")}
        try:
            with mss.MSS() as sct:
                shot = sct.grab(area)
            frame = np.array(shot)[:, :, :3].copy()  # BGRA -> BGR
            if self.recorder is not None and self.recorder.annotations and cv2 is not None:
                draw_annotations(frame, list(self.recorder.annotations), area["left"], area["top"])
            img = Image.fromarray(frame[:, :, ::-1].copy())
            os.makedirs(self.out_dir.get(), exist_ok=True)
            path = os.path.join(self.out_dir.get(), dt.datetime.now().strftime("ekran_%Y%m%d_%H%M%S.png"))
            img.save(path)
        except Exception as e:
            messagebox.showerror(t("title.error", "Hata"), t("shot.failed", "Ekran görüntüsü alınamadı:\n{e}").format(e=e))
            return
        copied = copy_image_to_clipboard(img)
        self.last_shot = path
        if hasattr(self, "files_tree"):
            self._refresh_files()
        msg = t("shot.saved", "Ekran görüntüsü kaydedildi: {name}").format(name=os.path.basename(path))
        if copied:
            msg += t("shot.copied", " (panoya kopyalandı)")
        self.status_var.set(msg)

    def start(self):
        os.makedirs(self.out_dir.get(), exist_ok=True)
        name = dt.datetime.now().strftime("kayit_%Y%m%d_%H%M%S.mp4")
        out = os.path.join(self.out_dir.get(), name)
        cam_text = self.cam_var.get()
        cam_index = None if cam_text == "Kapalı" else int(cam_text.split()[-1])
        try:
            self.recorder = Recorder(
                monitor_index=self.mon_combo.current() + 1,
                fps=int(self.fps_var.get()),
                use_system=self.sys_var.get(),
                use_mic=self.mic_var.get(),
                out_path=out,
                region=self.region,
                window_hwnd=self.window_hwnd,
                cam_index=cam_index,
                cam_pos=self.cam_pos_var.get(),
                cam_size=self.cam_size_var.get(),
                cam_shape=self.cam_shape_var.get(),
                highlight_clicks=self.click_var.get(),
                show_cursor=self.cursor_var.get(),
                cursor_halo=self.halo_var.get(),
                highlight_keys=self.key_var.get(),
                quality=self.quality_var.get(),
                mixed_track=self.mix_var.get())
            self.recorder.start()
        except Exception as e:
            self.recorder = None
            messagebox.showerror(t("title.error", "Hata"), t("err.start", "Kayıt başlatılamadı:\n{e}").format(e=e))
            self._offer_temp_cleanup()
            return

        self.start_btn.config(text=t("btn.stop", "■ Durdur") + self._hk_suffix("start"))
        self.pause_btn.config(state="normal", text=t("btn.pause", "❚❚ Duraklat") + self._hk_suffix("pause"))
        self.status_var.set(t("status.recording", "Kaydediliyor → {name}  [{enc}]").format(name=name, enc=self.recorder.encoder))
        self.time_lbl.configure(foreground=THEME["accent"])  # kayıt sürerken sayaç kırmızı
        if self.chrome_var.get():
            try:
                mon = self.monitors[self.mon_combo.current()]
                self.chrome = RecordingChrome(self, self.recorder.grab_region, mon, draw_frame=self.region is not None)
            except Exception:
                self.chrome = None  # çerçeve/çubuk açılamazsa kayıt yine sürer
        self._tick()

    def toggle_pause(self):
        if self.recorder is None:
            return
        if self.recorder.paused:
            self.recorder.resume()
            self.pause_btn.config(text=t("btn.pause", "❚❚ Duraklat") + self._hk_suffix("pause"))
            self.status_var.set(t("status.recording_plain", "Kaydediliyor"))
            self.time_lbl.configure(foreground=THEME["accent"])
            if self.chrome is not None:
                self.chrome.set_paused(False)
        else:
            self.recorder.pause()
            self.pause_btn.config(text=t("btn.resume", "▶ Devam") + self._hk_suffix("pause"))
            self.status_var.set(t("status.paused", "Duraklatıldı"))
            self.time_lbl.configure(foreground=PAUSE_COLOR)
            if self.chrome is not None:
                self.chrome.set_paused(True)

    # ---------------------------------------------------------- güncelleme
    def _start_update_check(self):
        """Adres tanımlıysa arka planda yeni sürüm arar. Hata olursa uygulama etkilenmez."""
        if not UPDATE_MANIFEST_URL:
            return

        def worker():
            try:
                self._pending_update = fetch_update_info(UPDATE_MANIFEST_URL)
            except Exception:
                pass  # ağ yok ya da adres hatalı: sessizce geç

        threading.Thread(target=worker, daemon=True).start()
        self.after(2000, self._poll_update)

    def _poll_update(self):
        """Yeni sürüm bulunduysa, kayıt yokken bir kez sorar."""
        if self._update_asked:
            return
        if self._pending_update and self.recorder is None:
            self._update_asked = True
            self._offer_update(self._pending_update)
        else:
            self.after(5000, self._poll_update)  # yeni sürüm yok ya da kayıt sürüyor: sonra tekrar bak

    def _offer_update(self, info):
        if not messagebox.askyesno(
                t("title.update", "Güncelleme"),
                t("upd.offer", "Yeni sürüm {version} var (şu an {current}).\n").format(version=info['version'], current=APP_VERSION) +
                t("upd.offer2", "İndirilip kurulsun mu? Uygulama kurulum sırasında kapanır.")):
            return
        dst = os.path.join(tempfile.gettempdir(), f"EkranSesKaydedici-Setup-{info['version']}.exe")
        result = {}

        def worker():
            try:
                download_update(info, dst, progress=lambda d, n: result.update(done=d, total=n))
                result["ok"] = True
            except Exception as e:
                result["error"] = e

        self.status_var.set(t("upd.downloading", "Güncelleme indiriliyor..."))
        th = threading.Thread(target=worker, daemon=True)
        th.start()
        self._wait_update(th, result, dst)

    def _wait_update(self, th, result, dst):
        """İndirme sürerken pencere serbest kalır; ilerleme durum çubuğunda gösterilir."""
        if th.is_alive():
            total = result.get("total") or 0
            if total:
                pct = int(result.get("done", 0) * 100 / total)
                self.status_var.set(t("upd.progress", "Güncelleme indiriliyor... %{p}").format(p=pct))
            self.after(300, lambda: self._wait_update(th, result, dst))
            return
        if "error" in result:
            self.status_var.set(t("upd.fail_status", "Güncelleme indirilemedi."))
            messagebox.showerror(t("title.error", "Hata"), t("upd.failed", "Güncelleme indirilemedi:\n{e}").format(e=result["error"]))
            return
        subprocess.Popen([dst, "/SILENT", "/NORESTART"])
        self._quit_app()

    # ---------------------------------------------------------- zamanlama
    def _arm_schedule(self):
        """Başlangıç saatini ve süreyi doğrular; saat geçmişse ertesi güne kurar."""
        m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", self.sched_start_var.get())
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            messagebox.showerror(t("title.error", "Hata"), t("sched.bad_time", "Başlangıç saati SS:DD biçiminde olmalı (ör. 14:30)."))
            return
        try:
            minutes = int(self.sched_min_var.get())
        except ValueError:
            minutes = 0
        if not 1 <= minutes <= 1440:
            messagebox.showerror(t("title.error", "Hata"), t("sched.bad_dur", "Süre 1 ile 1440 dakika arasında olmalı."))
            return
        now = dt.datetime.now()
        at = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
        if at <= now:
            at += dt.timedelta(days=1)
        self.sched_at = at
        self.sched_duration = dt.timedelta(minutes=minutes)
        self.status_var.set(t("sched.set", "Zamanlandı: {at} başlayacak, {minutes} dk sürecek. ").format(at=f"{at:%d.%m %H:%M}", minutes=minutes) +
                            t("sched.keep_open", "Uygulama açık kalmalı."))
        if not self._sched_loop:
            self._sched_loop = True
            self._poll_schedule()

    def _cancel_schedule(self):
        """Bekleyen başlangıcı iptal eder. Zaten başlamış bir kayıt otomatik durmaz, devam eder."""
        self.sched_at = None
        self.sched_stop_at = None
        self.status_var.set(t("sched.cancelled", "Zamanlama iptal edildi."))

    def _poll_schedule(self):
        now = dt.datetime.now()
        if self.sched_at is not None and now >= self.sched_at:
            due, self.sched_at = self.sched_at, None
            if self.recorder is None:
                self.start()
                if self.recorder is not None:
                    self.sched_stop_at = now + self.sched_duration
            else:
                self.status_var.set(t("sched.skipped", "{due} zamanlaması atlandı: kayıt zaten çalışıyordu.").format(due=f"{due:%H:%M}"))
        if self.sched_stop_at is not None:
            if self.recorder is None:
                self.sched_stop_at = None  # kullanıcı elle durdurdu
            elif now >= self.sched_stop_at:
                self.sched_stop_at = None
                self.stop()
        if self.sched_at is None and self.sched_stop_at is None:
            self._sched_loop = False
        else:
            self.after(1000, self._poll_schedule)

    def _tick(self):
        if self.recorder is None:
            return
        s = int(self.recorder.clock())
        self.time_var.set(f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}")
        if self.chrome is not None:
            self.chrome.set_time(self.time_var.get())
        self.after(500, self._tick)

    def stop(self):
        if self.recorder is None:
            return
        self._close_draw()
        if self.chrome is not None:
            self.chrome.destroy()
            self.chrome = None
        self.start_btn.config(state="disabled")
        self.pause_btn.config(state="disabled")
        self.status_var.set(t("status.preparing", "Dosya hazırlanıyor, lütfen bekleyin..."))
        self.update()
        rec, self.recorder = self.recorder, None
        gains = {"system": self.sys_gain.get() / 100.0, "mic": self.mic_gain.get() / 100.0}
        try:
            out = rec.stop(gains=gains)
            self.last_output = out
            if rec.zoom_data is not None:
                try:
                    save_zoom_clicks(out, rec.zoom_data)
                except Exception:
                    pass  # zoom bilgisi kaydedilemese de kayıt geçerlidir
            self.status_var.set(t("status.saved", "Kaydedildi: {out}").format(out=out))
        except Exception as e:
            self.status_var.set(t("status.error", "Hata oluştu"))
            messagebox.showerror(t("title.error", "Hata"), t("err.save", "Kayıt kaydedilemedi:\n{e}\n\nGeçici dosyalar: {tmp}").format(e=e, tmp=rec.tmpdir))
            self._offer_temp_cleanup()
        self.start_btn.config(text=t("btn.start", "● Kaydı Başlat") + self._hk_suffix("start"), state="normal")
        self.pause_btn.config(text=t("btn.pause", "❚❚ Duraklat") + self._hk_suffix("pause"))
        self.time_var.set("00:00:00")
        self.time_lbl.configure(foreground=THEME["fg"])
        if hasattr(self, "files_tree"):
            self._refresh_files()

    # ----------------------------------------------------- genel kısayollar
    def _register_hotkeys(self):
        """Windows RegisterHotKey: uygulama odakta değilken de kısayollar çalışır."""
        if sys.platform != "win32":
            return
        self._hk_thread = HotkeyThread()
        self._apply_hotkeys()
        self._poll_hotkeys()

    def _apply_hotkeys(self):
        """Kayıtlı kısayolları yeniden kaydeder; kaydedilemeyen işlemlerin adlarını döndürür."""
        if getattr(self, "_hk_thread", None) is None:
            return []
        return self._hk_thread.apply(self.hotkeys)

    def _hk_suffix(self, action):
        return f" ({hotkey_text(self.hotkeys[action])})"

    def _refresh_hotkey_labels(self):
        """Düğme metinlerindeki kısayol yazısını güncel tuşla değiştirir."""
        def relabel(btn, action):
            base = re.sub(r" \([^()]*\)$", "", btn.cget("text"))
            btn.config(text=base + self._hk_suffix(action))
        relabel(self.start_btn, "start")
        relabel(self.pause_btn, "pause")
        relabel(self.draw_btn, "draw")

    def _build_hotkey_tab(self, frame):
        ttk.Label(frame, text=t("hk.intro", "Genel kısayolları buradan değiştirebilirsiniz. Değiştir'e basın, "
                                             "yeni tuş kombinasyonunu girin; Esc iptal eder. Değişiklik hemen "
                                             "kaydedilir ve uygulama odakta değilken de geçerlidir."),
                  wraplength=520, style="Muted.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", padx=8, pady=(4, 10))
        self.hk_vars = {}
        for i, action in enumerate(HOTKEY_IDS, start=1):
            ttk.Label(frame, text=t("hk." + action, HOTKEY_LABELS[action])).grid(row=i, column=0, sticky="w", padx=8, pady=6)
            var = tk.StringVar(value=hotkey_text(self.hotkeys[action]))
            self.hk_vars[action] = var
            ttk.Label(frame, textvariable=var, width=16, font=("Segoe UI", 10, "bold")).grid(row=i, column=1, sticky="w", padx=8)
            ttk.Button(frame, text=t("hk.change", "Değiştir"),
                       command=lambda a=action: self._hk_capture(a)).grid(row=i, column=2, padx=8)
        row = len(HOTKEY_IDS) + 1
        ttk.Button(frame, text=t("hk.reset", "Varsayılana dön"), command=self._hk_reset).grid(
            row=row, column=0, sticky="w", padx=8, pady=(14, 0))
        self.hk_msg = tk.StringVar(value="")
        ttk.Label(frame, textvariable=self.hk_msg, style="Muted.TLabel").grid(
            row=row, column=1, columnspan=2, sticky="w", pady=(14, 0))
        self._hk_active = None

    def _hk_capture(self, action):
        self._hk_active = action
        self._apply_hotkeys_off()  # yakalama sırasında genel kısayollar tetiklenmesin
        self.hk_msg.set(t("hk.press", "Yeni tuş kombinasyonuna basın (Esc iptal)..."))
        self.bind("<KeyPress>", self._hk_key)

    def _apply_hotkeys_off(self):
        if getattr(self, "_hk_thread", None) is not None:
            self._hk_thread.off()

    def _hk_end(self, message):
        self.unbind("<KeyPress>")
        self._hk_active = None
        self._apply_hotkeys()
        self.hk_msg.set(message)

    def _hk_key(self, e):
        if e.keysym == "Escape":
            self._hk_end(t("hk.cancelled", "İptal edildi."))
            return "break"
        if e.keysym in ("Control_L", "Control_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R", "Win_L", "Win_R"):
            return "break"  # yalnızca değiştirici tuş: ana tuşu bekle
        key = e.keysym
        if len(key) == 1 and key.isalnum():
            key = key.upper()
        elif not re.fullmatch(r"F([1-9]|1[0-2])", key):
            self.hk_msg.set(t("hk.unsupported", "Bu tuş desteklenmiyor (harf, rakam veya F1–F12 kullanın)."))
            return "break"
        mods = []
        if e.state & 0x0004:
            mods.append("Ctrl")
        if e.state & (0x0008 | 0x20000):
            mods.append("Alt")
        if e.state & 0x0001:
            mods.append("Shift")
        is_fkey = bool(re.fullmatch(r"F\d+", key))
        if not is_fkey and not mods:
            self.hk_msg.set(t("hk.need_mod", "Harf ve rakamlar için Ctrl veya Alt gerekir; yazarken yanlışlıkla tetiklenmesin."))
            return "break"
        spec = {"mods": mods, "key": key}
        action = self._hk_active
        for other, s in self.hotkeys.items():
            if other != action and s["mods"] == mods and s["key"] == key:
                self.hk_msg.set(t("hk.conflict", "Bu kısayol zaten başka bir işlemde kullanılıyor."))
                return "break"
        old = self.hotkeys[action]
        self.hotkeys[action] = spec
        if action in self._apply_hotkeys():
            self.hotkeys[action] = old
            self._hk_end(t("hk.in_use", "Bu kısayol başka bir uygulama tarafından kullanılıyor."))
            return "break"
        save_hotkeys(self.hotkeys)
        self.hk_vars[action].set(hotkey_text(spec))
        self._refresh_hotkey_labels()
        self._hk_end(t("hk.saved", "Kaydedildi."))
        return "break"

    def _hk_reset(self):
        self.hotkeys = json.loads(json.dumps(DEFAULT_HOTKEYS))
        self._apply_hotkeys()
        save_hotkeys(self.hotkeys)
        for action, var in self.hk_vars.items():
            var.set(hotkey_text(self.hotkeys[action]))
        self._refresh_hotkey_labels()
        self.hk_msg.set(t("hk.reset_done", "Varsayılan kısayollar geri yüklendi."))

    def _poll_hotkeys(self):
        """Kısayol iş parçacığından gelen basışları ana (Tk) iş parçacığında işler."""
        if getattr(self, "_hk_thread", None) is None:
            return  # uygulama kapanıyor
        actions = {HOTKEY_START_STOP: self.toggle_record, HOTKEY_PAUSE: self.toggle_pause,
                   HOTKEY_DRAW: self.toggle_draw, HOTKEY_CLEAR: self.clear_drawings,
                   HOTKEY_SHOT: self.take_screenshot}
        while True:
            try:
                hk_id = self._hk_thread.events.get_nowait()
            except queue.Empty:
                break
            if hk_id in actions:
                actions[hk_id]()
        self.after(50, self._poll_hotkeys)

    # --------------------------------------------------------- sistem tepsisi
    def _setup_tray(self):
        if pystray is None:
            return
        menu = pystray.Menu(
            pystray.MenuItem(t("tray.show", "Göster"), lambda icon, item: self.tray_q.put("show"), default=True),
            pystray.MenuItem(t("tray.toggle", "Başlat / Durdur"), lambda icon, item: self.tray_q.put("toggle")),
            pystray.MenuItem(t("tray.pause", "Duraklat / Devam"), lambda icon, item: self.tray_q.put("pause")),
            pystray.MenuItem(t("tray.quit", "Çıkış"), lambda icon, item: self.tray_q.put("quit")))
        self.tray = pystray.Icon("screen_recorder", make_tray_image(False),
                                 "FeeScreenRec", menu)
        self.tray.run_detached()

    def _poll_tray(self):
        """Tepsi komutlarını işler ve kayıt durumuna göre ikon rengini günceller."""
        while True:
            try:
                action = self.tray_q.get_nowait()
            except queue.Empty:
                break
            if action == "show":
                self.deiconify()
                self.lift()
            elif action == "toggle":
                self.toggle_record()
            elif action == "pause":
                self.toggle_pause()
            elif action == "quit":
                self._quit_app()
                return

        state = self.recorder is not None
        if self.tray is not None and state != self._tray_state:
            self._tray_state = state
            self.tray.icon = make_tray_image(state)
            self.tray.title = t("status.recording_plain", "Kaydediliyor") if state else "FeeScreenRec"
        self.after(150, self._poll_tray)

    def _on_window_close(self):
        """Tepsi varsa pencereyi gizler (kayıt sürer); yoksa uygulamayı kapatır."""
        if self.tray is not None:
            self.withdraw()
        else:
            self._quit_app()

    def _quit_app(self):
        if self.chrome is not None:
            self.chrome.destroy()
            self.chrome = None
        if self._countdown is not None:
            self._cancel_countdown()
        if self.recorder is not None:
            self.stop()
        if getattr(self, "_hk_thread", None) is not None:
            self._hk_thread.stop()
            self._hk_thread = None
        if self.tray is not None:
            self.tray.stop()
            self.tray = None
        self.destroy()


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            # Tk ve mss aynı (fiziksel) piksel koordinatlarını kullansın diye DPI farkındalığı
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    load_language(get_language())  # çeviriler arayüz kurulmadan önce yüklenir
    app = App()
    app._start_update_check()
    app.mainloop()
