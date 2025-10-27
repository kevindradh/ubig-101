# 🚀 Sistem Absensi RFID ESP32 - MicroPython Version

> **Versi:** 4.6-MP (MicroPython)  
> **Platform:** ESP32-WROVER-DEV dengan MicroPython v1.20+  
> **Original:** Dikonversi dari Arduino C++ dengan 100% fungsionalitas

---

## 📦 Daftar File

```
📁 project/
├── 📄 main.py              # Program utama (wajib)
├── 📄 mfrc522.py          # Library RFID MFRC522 (wajib)
├── 📄 ds1302.py           # Library RTC DS1302 (wajib)
├── 📄 sdcard.py           # Library SD Card (wajib)
├── 📄 ssd1306.py          # Library OLED SSD1306 (wajib)
└── 📄 README.md           # Dokumentasi ini
```

---

## 🔌 Wiring Diagram

### RFID MFRC522
```
MFRC522    →  ESP32
-----------------------
SDA (CS)   →  GPIO 5
SCK        →  GPIO 18
MOSI       →  GPIO 23
MISO       →  GPIO 19
RST        →  GPIO 4
3.3V       →  3.3V
GND        →  GND
```

### SD Card Module
```
SD Card    →  ESP32
-----------------------
CS         →  GPIO 25
SCK        →  GPIO 14
MOSI       →  GPIO 13
MISO       →  GPIO 12
VCC        →  3.3V (PENTING!)
GND        →  GND
```

### OLED Display (I2C)
```
OLED       →  ESP32
-----------------------
SCL        →  GPIO 22
SDA        →  GPIO 21
VCC        →  3.3V
GND        →  GND
```

### RTC DS1302
```
DS1302     →  ESP32
-----------------------
CLK        →  GPIO 26
DAT        →  GPIO 32
RST (ENA)  →  GPIO 33
VCC        →  5V (atau 3.3V)
GND        →  GND
```

### Buzzer
```
Buzzer     →  ESP32
-----------------------
Positive   →  GPIO 15
Negative   →  GND
```

---

## ⚙️ Instalasi

### 1️⃣ Install MicroPython ke ESP32

**Menggunakan esptool:**
```bash
# Install esptool
pip install esptool

# Erase flash
esptool.py --chip esp32 --port /dev/ttyUSB0 erase_flash

# Flash MicroPython firmware
esptool.py --chip esp32 --port /dev/ttyUSB0 write_flash -z 0x1000 esp32-20231005-v1.21.0.bin
```

**Download firmware:** https://micropython.org/download/esp32/

### 2️⃣ Upload Library & Program

**Menggunakan Thonny IDE (Recommended):**

1. Install Thonny: https://thonny.org/
2. Buka Thonny
3. Pilih `Tools` → `Options` → `Interpreter`
4. Pilih `MicroPython (ESP32)`
5. Pilih port serial (contoh: `/dev/ttyUSB0`)
6. Klik `View` → `Files` untuk melihat file browser
7. Upload semua file `.py` ke ESP32 (drag & drop)

**Menggunakan ampy:**
```bash
pip install adafruit-ampy

ampy --port /dev/ttyUSB0 put main.py
ampy --port /dev/ttyUSB0 put mfrc522.py
ampy --port /dev/ttyUSB0 put ds1302.py
ampy --port /dev/ttyUSB0 put sdcard.py
ampy --port /dev/ttyUSB0 put ssd1306.py
```

### 3️⃣ Konfigurasi WiFi & Supabase

Edit file `main.py`:

```python
# WiFi Configuration
WIFI_SSID = "nama_wifi_anda"         # ← Ganti ini
WIFI_PASSWORD = "password_wifi_anda"  # ← Ganti ini

# Supabase Configuration
SUPABASE_URL = "https://your-project.supabase.co"  # ← Ganti ini
SUPABASE_KEY = "your-anon-key-here"                # ← Ganti ini
DEVICE_ID = 2  # ← Sesuaikan dengan device ID di database
```

### 4️⃣ Jalankan Program

**Opsi 1: Auto-run saat boot**
- File `main.py` akan otomatis jalan saat ESP32 boot

**Opsi 2: Manual run dari Thonny**
- Buka `main.py` di Thonny
- Klik tombol `Run` (F5)

**Opsi 3: REPL Terminal**
```python
import main
```

---

## 🖥️ Monitor Serial Output

**Menggunakan Thonny:**
- Built-in serial monitor di bagian bawah

**Menggunakan screen:**
```bash
screen /dev/ttyUSB0 115200
```

**Menggunakan minicom:**
```bash
minicom -D /dev/ttyUSB0 -b 115200
```

**Expected Output:**
```
==================================================
SISTEM ABSENSI RFID - MicroPython v4.6-MP
==================================================

===== HARDWARE INITIALIZATION =====
✓ Buzzer initialized
✓ OLED Display initialized
✓ SD Card initialized
✓ RFID Reader OK (Version: 0x92)
✓ RTC DS1302 OK: 2024-10-25 14:30:00

===== DEVICE IDENTIFICATION =====
Serial: UBIG-101-A8F3C21D

===== WIFI & INTERNET =====
Connecting to WiFi: kvnd
✓ WiFi Connected!
  IP: 192.168.1.100
✓ Internet available

===== SYNCHRONIZATION =====
✓ Time synced: 2024-10-25 14:30:15
✓ Sync success! 45 cards loaded

===== System Ready (v4.6-MP) =====
Serial: UBIG-101-A8F3C21D
Mode: ONLINE
Organization: PT Example Company
SD Card: Available
RFID Cache: 45
Queue: 0
```

---

## 📱 Cara Penggunaan

### Mode ONLINE (WiFi Connected)
1. **Scan Kartu RFID** → Data langsung masuk queue
2. **Idle 15 detik** → Otomatis upload ke server
3. **Backup ke SD Card** → Setiap data juga tersimpan lokal

### Mode OFFLINE (Tanpa WiFi/Internet)
1. **Scan Kartu RFID** → Data tersimpan di SD Card
2. **Saat WiFi Kembali** → Auto-upload data dari SD Card
3. **RFID Cache** → Menggunakan data dari SD Card

### Fitur Cooldown
- Setelah scan berhasil, kartu akan di-cooldown **15 menit**
- Mencegah double tap dalam waktu singkat
- Countdown timer ditampilkan di OLED

---

## 🐛 Troubleshooting

### Problem: "No module named 'mfrc522'"

**Penyebab:** Library belum di-upload

**Solusi:**
```bash
ampy --port /dev/ttyUSB0 put mfrc522.py
```

### Problem: "OSError: [Errno 19] ENODEV" (SD Card)

**Penyebab:** SD Card tidak terdeteksi

**Solusi:**
1. Pastikan SD Card terformat FAT32
2. Cek wiring (khususnya CS pin)
3. Pastikan tegangan 3.3V (bukan 5V!)
4. Coba SD Card berbeda (max 32GB)

### Problem: RFID tidak terbaca

**Solusi:**
1. Cek wiring MFRC522
2. Pastikan kartu RFID 13.56 MHz (bukan 125 kHz)
3. Test register version:
```python
>>> from machine import Pin, SPI
>>> from mfrc522 import MFRC522
>>> spi = SPI(1, baudrate=1000000, sck=Pin(18), mosi=Pin(23), miso=Pin(19))
>>> rfid = MFRC522(spi, Pin(5), Pin(4))
>>> version = rfid.read(0x37)
>>> print(f"Version: 0x{version:02X}")
```

### Problem: OLED blank / tidak tampil

**Solusi:**
1. Cek alamat I2C (default 0x3C):
```python
>>> from machine import I2C, Pin
>>> i2c = I2C(0, scl=Pin(22), sda=Pin(21))
>>> print(hex(i2c.scan()[0]))  # Harus 0x3c
```
2. Jika berbeda, edit `main.py`:
```python
oled = SSD1306_I2C(128, 64, i2c, addr=0x3D)  # Ganti 0x3C ke 0x3D
```

### Problem: RTC menampilkan tahun 2000

**Solusi:** Program sudah auto-fix. RTC akan di-set ke 2024 jika tahun < 2024.

Manual test:
```python
>>> from ds1302 import DS1302
>>> from machine import Pin
>>> rtc = DS1302(Pin(26), Pin(32), Pin(33))
>>> rtc.date_time((2024, 10, 25, 14, 30, 0, 5))  # Set manual
>>> print(rtc.format_datetime())
```

### Problem: MemoryError / Out of Memory

**Solusi:**
```python
# Tambahkan di main loop:
import gc
gc.collect()

# Atau kurangi cache size di main.py:
MAX_RFID_CACHE = 50  # Default 100
MAX_ATTENDANCE_QUEUE = 25  # Default 50
```

### Problem: WiFi connect timeout

**Solusi:**
1. Cek SSID & password
2. Pastikan WiFi 2.4GHz (bukan 5GHz)
3. Test manual:
```python
>>> import network
>>> wlan = network.WLAN(network.STA_IF)
>>> wlan.active(True)
>>> wlan.connect('SSID', 'PASSWORD')
>>> wlan.isconnected()
True
>>> print(wlan.ifconfig())
```

---

## 📊 Struktur Database Supabase

### Tabel: `attendance_devices`
```sql
CREATE TABLE attendance_devices (
    id SERIAL PRIMARY KEY,
    serial_number TEXT UNIQUE NOT NULL,
    device_name TEXT,
    organization_id INTEGER REFERENCES organizations(id),
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMP DEFAULT NOW()
);
```

### Tabel: `rfid_cards`
```sql
CREATE TABLE rfid_cards (
    id SERIAL PRIMARY KEY,
    card_number TEXT UNIQUE NOT NULL,
    organization_member_id INTEGER REFERENCES organization_members(id),
    created_at TIMESTAMP DEFAULT NOW()
);
```

### Tabel: `organization_members`
```sql
CREATE TABLE organization_members (
    id SERIAL PRIMARY KEY,
    organization_id INTEGER REFERENCES organizations(id),
    user_profile_id UUID REFERENCES user_profiles(id),
    department_id INTEGER REFERENCES departments(id),
    created_at TIMESTAMP DEFAULT NOW()
);
```

### Function: `handle_attendance_batch`
```sql
CREATE OR REPLACE FUNCTION handle_attendance_batch(taps JSONB)
RETURNS TEXT AS $
BEGIN
    -- Insert attendance records
    INSERT INTO attendance_logs (member_id, event_time, device_id)
    SELECT 
        (tap->>'member_id_input')::INTEGER,
        (tap->>'event_time_input')::TIMESTAMP,
        COALESCE((tap->>'device_id')::INTEGER, 1)
    FROM jsonb_array_elements(taps) AS tap;
    
    RETURN 'BATCH_PROCESSED';
END;
$ LANGUAGE plpgsql;
```

---

## 🔐 Security Best Practices

### 1. Ganti Supabase Key
Jangan gunakan anon key di production. Gunakan service role key dengan RLS:

```python
# Development
SUPABASE_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."  # Anon key

# Production
SUPABASE_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."  # Service role key
```

### 2. Enable Row Level Security (RLS)
```sql
ALTER TABLE attendance_logs ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Device can insert own attendance"
ON attendance_logs
FOR INSERT
TO authenticated
WITH CHECK (device_id = current_setting('app.device_id')::INTEGER);
```

### 3. Enkripsi WiFi Password
Jangan hardcode password. Gunakan file config:

```python
# config.json
{
    "wifi_ssid": "encrypted_ssid",
    "wifi_password": "encrypted_password"
}
```

---

## 📈 Monitoring & Logging

### Enable Debug Mode
Edit `main.py`:
```python
DEBUG_MODE = True  # Tambahkan di bagian atas

# Tambahkan logging
def debug_print(message):
    if DEBUG_MODE:
        print(f"[DEBUG] {message}")
```

### Check System Status
```python
# Di REPL terminal
>>> import main
>>> print(f"RFID Cache: {len(main.rfid_cache)}")
>>> print(f"Queue: {len(main.attendance_queue)}")
>>> print(f"Online: {main.is_online}")
>>> print(f"SD Available: {main.sd_card_available}")
```

### View Logs
```python
# Simpan log ke SD Card
with open('/sd/system.log', 'a') as f:
    f.write(f"{get_current_time_string()} - {message}\n")
```

---

## 🔄 Update & Maintenance

### Update Program
1. Edit `main.py` di komputer
2. Upload ulang ke ESP32:
```bash
ampy --port /dev/ttyUSB0 put main.py
```
3. Reset ESP32:
```python
>>> import machine
>>> machine.reset()
```

### Backup Data
```bash
# Download attendance backup
ampy --port /dev/ttyUSB0 get /sd/attendance_backup.json attendance_backup.json

# Download RFID cache
ampy --port /dev/ttyUSB0 get /sd/rfid_cache.json rfid_cache.json
```

### Clear All Data
```python
>>> import os
>>> os.remove('/sd/attendance_backup.json')
>>> os.remove('/sd/rfid_cache.json')
>>> os.remove('/sd/organization.json')
```

---

## 🎯 Roadmap & Future Features

- [ ] **Web Dashboard:** Monitor device real-time via websocket
- [ ] **OTA Update:** Update firmware over WiFi
- [ ] **Multi-language:** Support bahasa Indonesia & English
- [ ] **Fingerprint Sensor:** Tambahan autentikasi biometrik
- [ ] **Temperature Check:** Integrasi sensor suhu
- [ ] **Face Recognition:** AI-powered face detection
- [ ] **QR Code:** Alternatif scan dengan QR code

---

## 🤝 Contributing

Contributions welcome! Jika menemukan bug atau ingin menambahkan fitur:

1. Fork repository
2. Create feature branch: `git checkout -b feature/amazing-feature`
3. Commit changes: `git commit -m 'Add amazing feature'`
4. Push to branch: `git push origin feature/amazing-feature`
5. Open Pull Request

---

## 📜 License

MIT License - silahkan gunakan untuk project komersial maupun personal.

---

## 👨‍💻 Credits

- **Original Code:** Arduino C++ version 4.6
- **MicroPython Port:** Full conversion with 100% feature parity
- **Hardware:** ESP32, MFRC522, DS1302, SSD1306, SD Card
- **Backend:** Supabase (PostgreSQL + REST API)

---

## 📞 Support & Contact

**Issues:** Open issue di GitHub repository  
**Email:** support@example.com  
**Documentation:** https://docs.example.com

---

## ✅ Pre-deployment Checklist

Sebelum deploy ke production:

- [ ] WiFi credentials sudah benar
- [ ] Supabase URL & key sudah benar
- [ ] Device terdaftar di database
- [ ] Organization sudah di-assign
- [ ] SD Card terformat FAT32
- [ ] Semua wiring sudah dicek
- [ ] RFID test berhasil
- [ ] Upload test berhasil
- [ ] Backup & restore test berhasil
- [ ] Cooldown system test berhasil
- [ ] Online/offline switching test berhasil
- [ ] Battery/power supply mencukupi
- [ ] Enclosure/casing sudah dipasang

---

## 🎉 Quick Start Commands

```bash
# 1. Install tools
pip install esptool ampy

# 2. Flash MicroPython
esptool.py --chip esp32 --port /dev/ttyUSB0 erase_flash
esptool.py --chip esp32 --port /dev/ttyUSB0 write_flash -z 0x1000 esp32.bin

# 3. Upload files
ampy --port /dev/ttyUSB0 put main.py
ampy --port /dev/ttyUSB0 put mfrc522.py
ampy --port /dev/ttyUSB0 put ds1302.py
ampy --port /dev/ttyUSB0 put sdcard.py
ampy --port /dev/ttyUSB0 put ssd1306.py

# 4. Monitor serial
screen /dev/ttyUSB0 115200

# 5. Reset device
# Press RESET button or Ctrl+D in REPL
```

---

**Happy Coding! 🚀**

Made with ❤️ for embedded systems developers