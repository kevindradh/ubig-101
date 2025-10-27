# ==========================================================
# SISTEM ABSENSI RFID DENGAN ESP32, SUPABASE & SD CARD BACKUP
# Versi: 4.8 (MicroPython - DS3231 RTC I2C)
# Platform: MicroPython ESP32
# Perbaikan:
# - Fixed SD Card load/save operations
# - Removed ESP32 RTC, only use DS3231
# - Changed from DS1302 (3-wire) to DS3231 (I2C)
# - Fixed attendance sync from SD Card on boot
# ==========================================================

import time
import machine
import network
import urequests as requests
import ujson as json
from machine import Pin, SPI, I2C, PWM
import gc

# Import library eksternal (harus diupload ke board)
from mfrc522 import MFRC522
from ssd1306 import SSD1306_I2C
from ds3231 import DS3231  # ← GANTI dari ds1302 ke ds3231
import sdcard
import os

# ==========================================================
# KONFIGURASI
# ==========================================================

# WiFi
WIFI_SSID = "kvnd"
WIFI_PASSWORD = "00000000"

# Supabase
SUPABASE_URL = ""
SUPABASE_KEY = ""
DEVICE_ID = 2
VERSION = "4.8-MP"

# Pin Configuration
PIN_RFID_CS = 5
PIN_RFID_SCK = 18
PIN_RFID_MOSI = 23
PIN_RFID_MISO = 19
PIN_RFID_RST = 4

PIN_SD_CS = 25
PIN_SD_SCK = 14
PIN_SD_MOSI = 13
PIN_SD_MISO = 12

PIN_I2C_SCL = 22
PIN_I2C_SDA = 21

# DS3231 RTC menggunakan I2C yang sama dengan OLED
# Tidak perlu pin terpisah, hanya SCL dan SDA
# Pin 32K dan SQW bersifat opsional (tidak digunakan)

PIN_BUZZER = 15

# Behavior Settings
IDLE_TIMEOUT_SECONDS = 15
DEBOUNCE_DELAY_MS = 5000
OLED_MESSAGE_DURATION_MS = 3000
SCROLL_DELAY_MS = 200
MAX_CHAR_PER_LINE = 16
COOLDOWN_MINUTES = 15
COOLDOWN_MS = COOLDOWN_MINUTES * 60 * 1000

# Upload Settings
MAX_RETRY_UPLOAD = 3
RETRY_DELAY_SECONDS = 2
WIFI_CHECK_TIMEOUT = 10
HTTP_TIMEOUT = 15000
BATCH_SIZE_LIMIT = 100
WIFI_CHECK_INTERVAL = 30000
OFFLINE_MODE_THRESHOLD = 60000

# Cache Limits
MAX_RFID_CACHE = 100
MAX_ATTENDANCE_QUEUE = 50
MAX_COOLDOWN_CACHE = 100
MAX_SD_RECORDS = 500

# File paths - PERBAIKAN: Gunakan path yang benar
ATTENDANCE_FILE = "/sd/attendance_backup.json"
RFID_CACHE_FILE = "/sd/rfid_cache.json"
ORGANIZATION_FILE = "/sd/organization.json"

# ==========================================================
# GLOBAL VARIABLES
# ==========================================================

# Hardware objects
wlan = None
rtc_ds3231 = None  # ← GANTI dari rtc_ds1302 ke rtc_ds3231
i2c = None  # ← TAMBAHAN: I2C object untuk OLED dan RTC
rfid_reader = None
oled = None
buzzer = None
sd = None

# Status flags
is_online = False
offline_mode_active = False
rtc_available = False
rfid_available = False
sd_card_available = False

# Timing
last_wifi_check = 0
wifi_disconnected_since = 0
last_tap_time = 0
last_read_time = 0
oled_message_timer = 0
oled_is_displaying_message = False

# Data structures
rfid_cache = []
cooldown_cache = []
attendance_queue = []

# Device & Organization
DEVICE_SERIAL = ""
organization_id = 0
organization_name = "Memuat..."
organization_phone = "No Phone"
org_data = {"id": 1, "name": "Unknown Org", "phone": "No Phone"}

# OLED scrolling
line_scroll = [
    {"text": "", "scroll_pos": 0, "last_scroll_time": 0, "needs_scroll": False}
    for _ in range(4)
]
display_needs_refresh = True

# Last card info
last_card_uid = ""

# ==========================================================
# HARDWARE INITIALIZATION
# ==========================================================

def init_buzzer():
    """Initialize buzzer PWM"""
    global buzzer
    buzzer = PWM(Pin(PIN_BUZZER), freq=2000, duty=0)
    print("✓ Buzzer initialized")

def init_i2c_oled():
    """Initialize I2C and OLED display"""
    global oled, i2c
    try:
        i2c = I2C(0, scl=Pin(PIN_I2C_SCL), sda=Pin(PIN_I2C_SDA), freq=400000)
        
        # Scan I2C devices
        devices = i2c.scan()
        print(f"I2C devices found: {[hex(d) for d in devices]}")
        
        # OLED biasanya di 0x3C atau 0x3D
        oled_addr = 0x3C if 0x3C in devices else (0x3D if 0x3D in devices else None)
        
        if oled_addr is None:
            print("✗ OLED not found on I2C bus")
            return False
        
        oled = SSD1306_I2C(128, 64, i2c, addr=oled_addr)
        oled.fill(0)
        oled.show()
        print(f"✓ OLED Display initialized at 0x{oled_addr:02X}")
        return True
    except Exception as e:
        print(f"✗ OLED init failed: {e}")
        return False

def init_rfid():
    """Initialize RFID reader"""
    global rfid_reader, rfid_available
    try:
        spi = SPI(1, baudrate=1000000, polarity=0, phase=0,
                  sck=Pin(PIN_RFID_SCK), mosi=Pin(PIN_RFID_MOSI), miso=Pin(PIN_RFID_MISO))
        rfid_reader = MFRC522(spi, Pin(PIN_RFID_CS), Pin(PIN_RFID_RST))
        
        # Test read version register
        version = rfid_reader.read(0x37)
        if version in [0x88, 0x90, 0x91, 0x92, 0xB2]:
            print(f"✓ RFID Reader OK (Version: 0x{version:02X})")
            rfid_available = True
            return True
        else:
            print(f"✗ RFID Reader not detected (Version: 0x{version:02X})")
            rfid_available = False
            return False
    except Exception as e:
        print(f"✗ RFID init failed: {e}")
        rfid_available = False
        return False

def init_rtc_ds3231():
    """Initialize DS3231 RTC module via I2C"""
    global rtc_ds3231, rtc_available
    
    if i2c is None:
        print("✗ I2C not initialized")
        rtc_available = False
        return False
    
    try:
        rtc_ds3231 = DS3231(i2c)
        
        # Check if RTC is running
        if not rtc_ds3231.is_running():
            print("⚠ RTC DS3231 oscillator stopped")
            # RTC masih bisa digunakan, tapi mungkin perlu set waktu
        
        # Get current datetime
        datetime = rtc_ds3231.date_time()
        
        # Validate datetime
        if datetime and len(datetime) >= 6:
            year, month, day, hour, minute, second = datetime[:6]
            
            # Jika tahun kurang dari 2024 atau lebih dari 2030, set ke default 2024
            if year < 2024 or year > 2030:
                print(f"⚠ RTC year is {year}, setting to 2024 default")
                rtc_ds3231.date_time((2024, 1, 1, 0, 0, 0, 1))  # 2024-01-01 00:00:00 Monday
                time.sleep_ms(100)
                datetime = rtc_ds3231.date_time()
                year = datetime[0]
            
            if 2024 <= year <= 2030 and 1 <= month <= 12 and 1 <= day <= 31:
                # Get temperature (bonus feature dari DS3231)
                try:
                    temp = rtc_ds3231.get_temperature()
                    print(f"✓ RTC DS3231 OK: {year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}")
                    print(f"  Temperature: {temp:.2f}°C")
                except:
                    print(f"✓ RTC DS3231 OK: {year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}")
                
                rtc_available = True
                return True
        
        print("✗ RTC DS3231 invalid data")
        rtc_available = False
        return False
    except Exception as e:
        print(f"✗ RTC DS3231 init failed: {e}")
        rtc_available = False
        return False

def init_sd_card():
    """Initialize SD Card"""
    global sd, sd_card_available
    try:
        spi = SPI(2, baudrate=1000000, polarity=0, phase=0,
                  sck=Pin(PIN_SD_SCK), mosi=Pin(PIN_SD_MOSI), miso=Pin(PIN_SD_MISO))
        sd = sdcard.SDCard(spi, Pin(PIN_SD_CS))
        
        # Mount SD card
        try:
            os.mount(sd, '/sd')
        except:
            # Jika sudah mount, unmount dulu
            try:
                os.umount('/sd')
            except:
                pass
            os.mount(sd, '/sd')
        
        # Test write
        try:
            with open('/sd/test.txt', 'w') as f:
                f.write('test')
            os.remove('/sd/test.txt')
        except Exception as e:
            print(f"✗ SD Card write test failed: {e}")
            return False
        
        print("✓ SD Card initialized")
        sd_card_available = True
        return True
    except Exception as e:
        print(f"✗ SD Card init failed: {e}")
        sd_card_available = False
        return False

# ==========================================================
# BUZZER FUNCTIONS
# ==========================================================

def tone(freq, duration_ms):
    """Play tone on buzzer"""
    buzzer.freq(freq)
    buzzer.duty(512)  # 50% duty cycle
    time.sleep_ms(duration_ms)
    buzzer.duty(0)

def siap_digunakan():
    """Ready sound"""
    tone(1047, 120)
    time.sleep_ms(10)
    tone(1175, 120)
    time.sleep_ms(10)
    tone(1319, 120)

def muat():
    """Loading sound"""
    tone(523, 200)
    time.sleep_ms(10)
    tone(659, 200)
    time.sleep_ms(10)
    tone(784, 150)

def scan_success():
    """Scan success sound"""
    tone(1500, 150)
    time.sleep_ms(100)
    tone(2000, 50)
    time.sleep_ms(10)
    tone(3000, 50)
    time.sleep_ms(10)
    tone(3500, 100)

def success():
    """Success sound"""
    tone(2000, 50)
    time.sleep_ms(10)
    tone(3000, 50)
    time.sleep_ms(10)
    tone(3500, 100)

def danger():
    """Danger sound"""
    for _ in range(3):
        tone(500, 200)
        time.sleep_ms(100)

def warning():
    """Warning sound"""
    tone(800, 100)
    time.sleep_ms(100)
    tone(800, 100)

# ==========================================================
# OLED DISPLAY FUNCTIONS
# ==========================================================

def oled_show_text(lines):
    """Display text on OLED (max 4 lines)"""
    global display_needs_refresh
    oled.fill(0)
    y_pos = 0
    for i, line in enumerate(lines[:4]):
        if line:
            # Center text
            text_width = len(line) * 8
            x_pos = max(0, (128 - text_width) // 2)
            oled.text(line[:16], x_pos, y_pos, 1)
        y_pos += 16
    oled.show()
    display_needs_refresh = False

def oled_wrap_text(text):
    """Wrap long text into multiple lines"""
    words = text.split()
    lines = []
    current_line = ""
    
    for word in words:
        if len(current_line + " " + word) <= MAX_CHAR_PER_LINE:
            current_line = current_line + " " + word if current_line else word
        else:
            if current_line:
                lines.append(current_line)
            current_line = word
    
    if current_line:
        lines.append(current_line)
    
    oled_show_text(lines[:4])

# ==========================================================
# DEVICE IDENTIFICATION
# ==========================================================

def get_esp32_serial():
    """Generate device serial number from ESP32 MAC"""
    import ubinascii
    mac = ubinascii.hexlify(network.WLAN().config('mac')).decode().upper()
    serial = f"UBIG-101-{mac[-8:]}"
    return serial

# ==========================================================
# WIFI FUNCTIONS
# ==========================================================

def connect_wifi():
    """Connect to WiFi"""
    global wlan, is_online
    
    print(f"Connecting to WiFi: {WIFI_SSID}")
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    
    if not wlan.isconnected():
        wlan.connect(WIFI_SSID, WIFI_PASSWORD)
        
        timeout = 15
        elapsed = 0
        while not wlan.isconnected() and elapsed < timeout:
            print(".", end="")
            time.sleep(1)
            elapsed += 1
        print()
    
    if wlan.isconnected():
        print("✓ WiFi Connected!")
        print(f"  IP: {wlan.ifconfig()[0]}")
        print(f"  RSSI: {wlan.status('rssi')}")
        is_online = True
        return True
    else:
        print("✗ WiFi Connection Failed!")
        is_online = False
        return False

def check_internet():
    """Check internet connectivity"""
    try:
        response = requests.get("http://clients3.google.com/generate_204", timeout=5)
        response.close()
        return response.status_code in [200, 204]
    except:
        return False

def ensure_wifi_connection():
    """Ensure WiFi is connected with good signal"""
    if not wlan or not wlan.isconnected():
        return connect_wifi()
    
    # Check signal strength
    rssi = wlan.status('rssi')
    if rssi < -80:
        print("✗ Weak WiFi signal")
        return False
    
    # Check internet
    if not check_internet():
        print("✗ No internet connection")
        return False
    
    return True

# ==========================================================
# TIME SYNCHRONIZATION - HANYA MENGGUNAKAN DS1302
# ==========================================================

def sync_time_ntp():
    """Sync DS3231 RTC directly from NTP with retries and fallback hosts"""
    global rtc_available
    
    if not rtc_available:
        print("✗ RTC DS3231 not available")
        return False
    
    if not wlan or not wlan.isconnected():
        print("✗ WiFi not connected")
        return False
    
    if not check_internet():
        print("✗ No internet, skip NTP sync")
        return False
    
    print("Syncing DS3231 from NTP...")
    
    import ntptime, time
    ntp_hosts = [
        "pool.ntp.org",
        "asia.pool.ntp.org",
        "time.google.com",
        "129.6.15.28",  # IP langsung (time.nist.gov)
    ]
    
    for host in ntp_hosts:
        try:
            ntptime.host = host
            print(f" → Trying NTP host: {host}")
            ntptime.settime()
            
            # Get time from machine RTC (updated by ntptime)
            t = time.localtime()
            
            # Convert to DS3231 format: (year, month, day, hour, minute, second, weekday)
            # localtime weekday is 0-6 (Mon-Sun), DS3231 needs 1-7 (Mon-Sun)
            weekday = (t[6] + 1) if t[6] < 6 else 7
            
            # Set DS3231 time
            rtc_ds3231.date_time((t[0], t[1], t[2], t[3], t[4], t[5], weekday))
            
            # Verify the time was set correctly
            new_time = rtc_ds3231.date_time()
            print(f"✓ RTC synced from {host}: {new_time[0]:04d}-{new_time[1]:02d}-{new_time[2]:02d} {new_time[3]:02d}:{new_time[4]:02d}:{new_time[5]:02d}")
            
            # Tampilkan suhu dari DS3231 (fitur tambahan)
            try:
                temp = rtc_ds3231.get_temperature()
                print(f"  DS3231 Temperature: {temp:.2f}°C")
            except:
                pass
            
            return True
        except Exception as e:
            print(f"✗ NTP sync failed with {host}: {e}")
            time.sleep(2)
    
    print("✗ All NTP servers failed")
    return False

def get_current_time_string():
    """Get current time in ISO8601 format from DS3231"""
    if rtc_available:
        dt = rtc_ds3231.date_time()
        if dt and len(dt) >= 6:
            return f"{dt[0]:04d}-{dt[1]:02d}-{dt[2]:02d}T{dt[3]:02d}:{dt[4]:02d}:{dt[5]:02d}+00:00"
    
    return "2024-01-01T00:00:00+00:00"

def get_rtc_display_time():
    """Get time for OLED display (HH:MM:SS)"""
    if rtc_available:
        dt = rtc_ds3231.date_time()
        if dt and len(dt) >= 6:
            return f"{dt[3]:02d}:{dt[4]:02d}:{dt[5]:02d}"
    return "00:00:00"

# ==========================================================
# CACHE MANAGEMENT
# ==========================================================

def clear_rfid_cache():
    """Clear RFID cache"""
    global rfid_cache
    rfid_cache = []

def add_to_rfid_cache(card_number, member_id, name, department):
    """Add entry to RFID cache"""
    if len(rfid_cache) >= MAX_RFID_CACHE:
        return False
    
    rfid_cache.append({
        "card_number": card_number,
        "member_id": member_id,
        "name": name,
        "department": department
    })
    return True

def find_in_rfid_cache(card_number):
    """Find user in RFID cache"""
    for entry in rfid_cache:
        if entry["card_number"] == card_number:
            return entry
    return None

def clear_cooldown_cache():
    """Clear cooldown cache"""
    global cooldown_cache
    cooldown_cache = []

def is_card_in_cooldown(card_number):
    """Check if card is in cooldown period"""
    current_time = time.ticks_ms()
    
    for entry in cooldown_cache:
        if entry["card_number"] == card_number:
            elapsed = time.ticks_diff(current_time, entry["last_scan_time"])
            if elapsed < COOLDOWN_MS:
                return True
            else:
                entry["last_scan_time"] = current_time
                return False
    
    # Add new entry
    if len(cooldown_cache) < MAX_COOLDOWN_CACHE:
        cooldown_cache.append({
            "card_number": card_number,
            "last_scan_time": current_time
        })
    
    return False

def get_remaining_cooldown_time(card_number):
    """Get remaining cooldown time"""
    current_time = time.ticks_ms()
    
    for entry in cooldown_cache:
        if entry["card_number"] == card_number:
            elapsed = time.ticks_diff(current_time, entry["last_scan_time"])
            if elapsed < COOLDOWN_MS:
                remaining = (COOLDOWN_MS - elapsed) // 1000
                minutes = remaining // 60
                seconds = remaining % 60
                return f"{minutes:02d}:{seconds:02d}"
    
    return "00:00"

def clear_attendance_queue():
    """Clear attendance queue"""
    global attendance_queue
    attendance_queue = []

def add_to_attendance_queue(member_id, event_time):
    """Add attendance record to queue"""
    if len(attendance_queue) >= MAX_ATTENDANCE_QUEUE:
        return False
    
    attendance_queue.append({
        "member_id_input": member_id,
        "event_time_input": event_time
    })
    
    # PENTING: Simpan ke SD card setiap kali ada data baru
    if sd_card_available:
        save_attendance_to_sd()
    
    return True

def remove_from_attendance_queue(count):
    """Remove records from queue"""
    global attendance_queue
    if count >= len(attendance_queue):
        clear_attendance_queue()
    else:
        attendance_queue = attendance_queue[count:]

# ==========================================================
# SD CARD OPERATIONS - PERBAIKAN CRITICAL
# ==========================================================

def save_attendance_to_sd():
    """Save attendance queue to SD card - FIXED"""
    if not sd_card_available or len(attendance_queue) == 0:
        return False
    
    try:
        # Read existing data
        existing_data = []
        try:
            if "attendance_backup.json" in os.listdir('/sd'):
                with open(ATTENDANCE_FILE, 'r') as f:
                    content = f.read()
                    if content:
                        existing_data = json.loads(content)
        except Exception as e:
            print(f"⚠ Could not read existing attendance file: {e}")
            existing_data = []
        
        # Add new data from queue
        for entry in attendance_queue:
            # Check for duplicates
            exists = False
            for existing in existing_data:
                if (existing.get("member_id_input") == entry["member_id_input"] and 
                    existing.get("event_time_input") == entry["event_time_input"]):
                    exists = True
                    break
            
            if not exists and len(existing_data) < MAX_SD_RECORDS:
                existing_data.append({
                    "member_id_input": entry["member_id_input"],
                    "event_time_input": entry["event_time_input"],
                    "device_id": DEVICE_ID,
                    "timestamp_saved": get_current_time_string()
                })
        
        # Save to file
        with open(ATTENDANCE_FILE, 'w') as f:
            f.write(json.dumps(existing_data))
        
        print(f"✓ Attendance saved to SD ({len(existing_data)} records)")
        return True
    except Exception as e:
        print(f"✗ SD save attendance failed: {e}")
        return False

def load_attendance_from_sd():
    """Load attendance data from SD card - FIXED"""
    global attendance_queue
    
    if not sd_card_available:
        print("⚠ SD Card not available")
        return False
    
    try:
        if "attendance_backup.json" in os.listdir('/sd'):
            print(f"Loading attendance from {ATTENDANCE_FILE}...")
            with open(ATTENDANCE_FILE, 'r') as f:
                content = f.read()
                if not content:
                    print("⚠ Attendance file is empty")
                    return False
                
                backup_data = json.loads(content)
            
            clear_attendance_queue()
            loaded_count = 0
            
            for entry in backup_data:
                if len(attendance_queue) >= MAX_ATTENDANCE_QUEUE:
                    print("⚠ Queue full, stopping load")
                    break
                attendance_queue.append({
                    "member_id_input": entry.get("member_id_input"),
                    "event_time_input": entry.get("event_time_input")
                })
                loaded_count += 1
            
            print(f"✓ Loaded {loaded_count} attendance records from SD")
            return loaded_count > 0
        else:
            print("⚠ No attendance backup file found")
            return False
    except Exception as e:
        print(f"✗ SD load attendance failed: {e}")
        return False

def clear_attendance_from_sd():
    """Clear attendance backup file"""
    if not sd_card_available:
        return False
    
    try:
        if "attendance_backup.json" in os.listdir('/sd'):
            os.remove(ATTENDANCE_FILE)
            print("✓ Attendance backup cleared from SD")
        return True
    except Exception as e:
        print(f"✗ SD clear attendance failed: {e}")
        return False

def save_rfid_cache_to_sd():
    """Save RFID cache to SD card - FIXED"""
    if not sd_card_available or len(rfid_cache) == 0:
        return False
    
    try:
        with open(RFID_CACHE_FILE, 'w') as f:
            f.write(json.dumps(rfid_cache))
        print(f"✓ RFID cache saved ({len(rfid_cache)} records)")
        return True
    except Exception as e:
        print(f"✗ RFID cache save failed: {e}")
        return False

def load_rfid_cache_from_sd():
    """Load RFID cache from SD card - FIXED"""
    global rfid_cache
    
    if not sd_card_available:
        print("⚠ SD Card not available")
        return False
    
    try:
        if "rfid_cache.json" in os.listdir('/sd'):
            print(f"Loading RFID cache from {RFID_CACHE_FILE}...")
            with open(RFID_CACHE_FILE, 'r') as f:
                content = f.read()
                if not content:
                    print("⚠ RFID cache file is empty")
                    return False
                
                cache_data = json.loads(content)
            
            clear_rfid_cache()
            loaded_count = 0
            
            for entry in cache_data:
                if add_to_rfid_cache(
                    entry.get("card_number"),
                    entry.get("member_id"),
                    entry.get("name"),
                    entry.get("department")
                ):
                    loaded_count += 1
            
            print(f"✓ Loaded {loaded_count} RFID records from SD")
            return loaded_count > 0
        else:
            print("⚠ No RFID cache file found")
            return False
    except Exception as e:
        print(f"✗ RFID cache load failed: {e}")
        return False

def save_organization_to_sd():
    """Save organization data to SD card - FIXED"""
    if not sd_card_available:
        return False
    
    try:
        data = {
            "id": org_data["id"],
            "name": org_data["name"],
            "phone": org_data["phone"],
            "saved_at": get_current_time_string()
        }
        with open(ORGANIZATION_FILE, 'w') as f:
            f.write(json.dumps(data))
        print("✓ Organization data saved to SD")
        return True
    except Exception as e:
        print(f"✗ Organization save failed: {e}")
        return False

def load_organization_from_sd():
    """Load organization data from SD card - FIXED"""
    global organization_name, organization_phone, organization_id, org_data
    
    if not sd_card_available:
        print("⚠ SD Card not available")
        return False
    
    try:
        if "organization.json" in os.listdir('/sd'):
            print(f"Loading organization from {ORGANIZATION_FILE}...")
            with open(ORGANIZATION_FILE, 'r') as f:
                content = f.read()
                if not content:
                    print("⚠ Organization file is empty")
                    return False
                
                data = json.loads(content)
            
            org_data["id"] = data.get("id", 1)
            org_data["name"] = data.get("name", "Unknown Org")
            org_data["phone"] = data.get("phone", "No Phone")
            organization_name = org_data["name"]
            organization_phone = org_data["phone"]
            organization_id = org_data["id"]
            
            print(f"✓ Organization loaded: {organization_name} (ID: {organization_id})")
            return True
        else:
            print("⚠ No organization file found")
            return False
    except Exception as e:
        print(f"✗ Organization load failed: {e}")
        return False

def get_sd_backup_count():
    """Get number of backup records"""
    if not sd_card_available:
        return 0
    
    try:
        if "attendance_backup.json" in os.listdir('/sd'):
            with open(ATTENDANCE_FILE, 'r') as f:
                content = f.read()
                if content:
                    data = json.loads(content)
                    return len(data)
    except:
        pass
    
    return 0

# ==========================================================
# SERVER COMMUNICATION
# ==========================================================

def check_device_activation():
    """Check if device is activated"""
    global organization_id
    
    print("Checking device activation...")
    print(f"Serial: {DEVICE_SERIAL}")
    
    try:
        url = f"{SUPABASE_URL}/rest/v1/attendance_devices?serial_number=eq.{DEVICE_SERIAL}&select=id,organization_id,is_active,device_name"
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}"
        }
        
        response = requests.get(url, headers=headers, timeout=10)
        data = json.loads(response.text)
        response.close()
        
        if len(data) > 0:
            device = data[0]
            
            if device.get("organization_id") is None:
                print("✗ Device not linked to organization")
                return False
            
            if not device.get("is_active"):
                print("✗ Device not active")
                return False
            
            organization_id = device["organization_id"]
            print(f"✓ Device validated! Org ID: {organization_id}")
            return True
        else:
            print("✗ Device not registered")
            return False
    except Exception as e:
        print(f"✗ Device check failed: {e}")
        return False

def sync_rfid_cache():
    """Sync RFID cache from server"""
    global organization_name, organization_phone, organization_id
    
    print("Syncing RFID cache...")
    
    if not ensure_wifi_connection():
        print("✗ No connection")
        oled_show_text(["Sinkronisasi", "Gagal!", "Tidak Ada Internet"])
        danger()
        return False
    
    oled_show_text(["Sinkronisasi", "Ke Server..."])
    
    # Validate device first
    if not check_device_activation():
        print("ERROR: Device not activated!")
        oled_show_text(["Gagal Sinkron", "Belum Aktivasi", "Hubungi:", organization_phone])
        danger()
        time.sleep(3)
        return False
    
    try:
        # 1. Get organization data
        org_url = f"{SUPABASE_URL}/rest/v1/organizations?id=eq.{organization_id}&select=name,phone"
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}"
        }
        
        response = requests.get(org_url, headers=headers, timeout=10)
        org_data_response = json.loads(response.text)
        response.close()
        
        if len(org_data_response) > 0:
            org_data["id"] = organization_id
            org_data["name"] = org_data_response[0]["name"]
            org_data["phone"] = org_data_response[0]["phone"]
            organization_name = org_data["name"]
            organization_phone = org_data["phone"]
            print(f"✓ Organization: {organization_name}")
            save_organization_to_sd()
        
        # 2. Get RFID cards
        query = "card_number,organization_member_id,organization_members(user_profiles(first_name,last_name),departments!organization_members_department_id_fkey(name))"
        cards_url = f"{SUPABASE_URL}/rest/v1/rfid_cards?select={query}&organization_members.organization_id=eq.{organization_id}"
        
        response = requests.get(cards_url, headers=headers, timeout=15)
        cards_data = json.loads(response.text)
        response.close()
        
        clear_rfid_cache()
        
        for item in cards_data:
            first_name = ""
            last_name = ""
            
            if item.get("organization_members") and item["organization_members"].get("user_profiles"):
                profile = item["organization_members"]["user_profiles"]
                first_name = profile.get("first_name", "")
                last_name = profile.get("last_name", "")
            
            name = f"{first_name} {last_name}".strip()
            if not name:
                name = "Nama Kosong"
            
            department_name = "No Dept"
            if item.get("organization_members") and item["organization_members"].get("departments"):
                department_name = item["organization_members"]["departments"].get("name", "No Dept")
            
            member_id = item["organization_member_id"]
            card_number = item["card_number"]
            
            add_to_rfid_cache(card_number, member_id, name, department_name)
        
        print(f"✓ Sync success! {len(rfid_cache)} cards loaded")
        
        # Save cache to SD
        save_rfid_cache_to_sd()
        
        # Sync RTC from NTP
        sync_time_ntp()
        
        oled_show_text(["Sinkronisasi", "Berhasil", "Data Tersimpan"])
        muat()
        return True
        
    except Exception as e:
        print(f"✗ Sync failed: {e}")
        oled_show_text(["Sinkronisasi", "Gagal!"])
        danger()
        return False

def upload_attendance_batch():
    """Upload attendance batch to server"""
    global IDLE_TIMEOUT_SECONDS
    
    if len(attendance_queue) == 0:
        return True
    
    # Validate device before upload
    if not check_device_activation():
        print("ERROR: Device not active!")
        oled_show_text(["Gagal Upload", "Belum Aktivasi", "Hubungi:", organization_phone])
        danger()
        IDLE_TIMEOUT_SECONDS += 15
        time.sleep(3)
        return False
    
    batch_size = min(len(attendance_queue), BATCH_SIZE_LIMIT)
    
    print(f"\n--- Uploading {batch_size} records ---")
    oled_show_text(["Mengirim Data", f"{batch_size} item", "Ke Server..."])
    
    for attempt in range(MAX_RETRY_UPLOAD):
        if not ensure_wifi_connection():
            print(f"Upload attempt {attempt + 1}: No connection")
            
            if attempt < MAX_RETRY_UPLOAD - 1:
                oled_show_text(["Tidak Ada Internet", f"Percobaan {attempt + 1}", "Mengulang..."])
                warning()
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            else:
                oled_show_text(["Upload Gagal", "Karena Tidak", "Ada Koneksi", "Internet"])
                danger()
                IDLE_TIMEOUT_SECONDS += 15
                return False
        
        try:
            url = f"{SUPABASE_URL}/rest/v1/rpc/handle_attendance_batch"
            headers = {
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "Content-Type": "application/json"
            }
            
            taps = []
            for i in range(batch_size):
                taps.append({
                    "member_id_input": attendance_queue[i]["member_id_input"],
                    "event_time_input": attendance_queue[i]["event_time_input"]
                })
            
            payload = json.dumps({"taps": taps})
            
            print(f"Upload attempt {attempt + 1}...")
            response = requests.post(url, headers=headers, data=payload, timeout=15)
            response_text = response.text
            response.close()
            
            if response.status_code == 200 and "BATCH_PROCESSED" in response_text:
                IDLE_TIMEOUT_SECONDS = 15
                print("✓ Upload successful!")
                success()
                
                # Remove uploaded records
                remove_from_attendance_queue(batch_size)
                
                # Update SD backup
                if len(attendance_queue) == 0:
                    clear_attendance_from_sd()
                    print("✓ All data uploaded, backup cleared")
                else:
                    save_attendance_to_sd()
                
                oled_show_text(["Upload Sukses", f"{batch_size} data", "terkirim"])
                time.sleep(1)
                return True
            else:
                print(f"Server response unexpected: {response_text[:100]}")
                
        except Exception as e:
            print(f"HTTP Error: {e}")
        
        if attempt < MAX_RETRY_UPLOAD - 1:
            oled_show_text(["Upload Gagal", f"Percobaan {attempt + 1}", "Mengulang..."])
            warning()
            time.sleep(RETRY_DELAY_SECONDS)
        else:
            oled_show_text(["Upload Gagal", "Karena Tidak", "Ada Koneksi", "Internet"])
            danger()
            IDLE_TIMEOUT_SECONDS += 15
            return False
    
    return False

# ==========================================================
# CONNECTION STATUS UPDATE
# ==========================================================

def update_connection_status():
    """Update connection status periodically"""
    global is_online, offline_mode_active, last_wifi_check, wifi_disconnected_since
    
    current_time = time.ticks_ms()
    
    # Check WiFi every interval
    if time.ticks_diff(current_time, last_wifi_check) < WIFI_CHECK_INTERVAL:
        return
    
    last_wifi_check = current_time
    
    # Check WiFi status
    wifi_connected = wlan and wlan.isconnected()
    
    if wifi_connected:
        # Check internet
        internet_ok = check_internet()
        
        if internet_ok:
            # Online mode
            if not is_online:
                print("✓ Switching to ONLINE mode")
                is_online = True
                offline_mode_active = False
                wifi_disconnected_since = 0
                
                oled_show_text(["Sistem Online", "WiFi Terhubung", "Dengan Koneksi", "Internet"])
                muat()
                time.sleep(2)
        else:
            # WiFi OK but no internet
            if is_online:
                print("⚠ Internet lost, switching to OFFLINE")
                is_online = False
                offline_mode_active = True
                wifi_disconnected_since = current_time
                
                oled_show_text(["Sistem Offline", "WiFi Terhubung", "Tidak ada", "Internet"])
                warning()
                time.sleep(2)
    else:
        # WiFi disconnected
        if is_online:
            print("⚠ WiFi disconnected")
            is_online = False
            wifi_disconnected_since = current_time
        
        # Enter offline mode after threshold
        if not offline_mode_active and wifi_disconnected_since > 0:
            elapsed = time.ticks_diff(current_time, wifi_disconnected_since)
            if elapsed > OFFLINE_MODE_THRESHOLD:
                print("✓ Switching to OFFLINE mode")
                offline_mode_active = True
                
                oled_show_text(["Sistem Offline", "Gagal Terhubung", "ke WiFi"])
                warning()
                time.sleep(2)

# ==========================================================
# RFID CARD READING
# ==========================================================

def bytes_to_hex(data):
    """Convert bytes to hex string (4 bytes only for standard MIFARE cards)"""
    # Pastikan hanya 4 byte pertama yang diambil
    data = data[:4] if len(data) > 4 else data
    return ''.join(['{:02x}'.format(b) for b in data])

def read_rfid_card():
    """Read RFID card"""
    try:
        (stat, tag_type) = rfid_reader.request(rfid_reader.REQIDL)
        if stat == rfid_reader.OK:
            (stat, uid) = rfid_reader.SelectTagSN()
            if stat == rfid_reader.OK:
                card_id = bytes_to_hex(uid)
                return card_id
    except:
        pass
    
    return None

# ==========================================================
# MAIN SETUP
# ==========================================================

def setup():
    """Main setup function"""
    global DEVICE_SERIAL, last_tap_time
    
    print("\n" + "="*50)
    print("SISTEM ABSENSI RFID - MicroPython v" + VERSION)
    print("="*50)
    
    # 1. Initialize hardware
    print("\n===== HARDWARE INITIALIZATION =====")
    
    init_buzzer()
    
    if not init_i2c_oled():
        print("CRITICAL: OLED required!")
        while True:
            danger()
            time.sleep(5)
    
    # Boot screen
    oled_show_text(["Teaching Factory", "SMKN 100 Malang", "Malang - Jawa Timur", "0812 3456 7890"])
    time.sleep(2)
    
    oled_show_text(["Bekerja Sama", "Dengan PT UBIG", "Malang - Jawa Timur", "0812 3456 7890"])
    time.sleep(2)
    
    # 2. Get device serial
    print("\n===== DEVICE IDENTIFICATION =====")
    DEVICE_SERIAL = get_esp32_serial()
    print(f"Serial: {DEVICE_SERIAL}")
    
    oled_show_text(["UBIG 101", "Serial Number:", DEVICE_SERIAL])
    time.sleep(2)
    
    # 3. Initialize SD Card - CRITICAL
    print("\n===== SD CARD INITIALIZATION =====")
    oled_show_text(["Inisialisasi", "SD Card..."])
    time.sleep(1)
    
    if init_sd_card():
        oled_show_text(["Inisialisasi", "SD Card", "Berhasil"])
        time.sleep(1)
        
        # PENTING: Load data dari SD Card saat boot
        print("\n===== LOADING DATA FROM SD CARD =====")
        
        # Load organization first
        org_loaded = load_organization_from_sd()
        if org_loaded:
            oled_show_text(["Organisasi:", organization_name, "Berhasil dimuat"])
            time.sleep(1)
        
        # Load RFID cache
        rfid_loaded = load_rfid_cache_from_sd()
        if rfid_loaded:
            oled_show_text(["RFID Cache:", f"{len(rfid_cache)} kartu", "Berhasil dimuat"])
            time.sleep(1)
        
        # Load attendance backup
        attendance_loaded = load_attendance_from_sd()
        if attendance_loaded:
            backup_count = len(attendance_queue)
            oled_show_text(["Attendance:", f"{backup_count} data", "Belum diupload", "Berhasil dimuat"])
            time.sleep(2)
    else:
        # SD Card required - stop system
        oled_show_text(["SD Card Gagal", "Sistem Berhenti", "Pasang SD Card", "Nyalakan Ulang"])
        while True:
            danger()
            time.sleep(5)
    
    # 4. Initialize RFID
    print("\n===== RFID INITIALIZATION =====")
    oled_show_text(["Inisialisasi RFID", "Reader..."])
    time.sleep(1)
    
    if init_rfid():
        oled_show_text(["RFID Reader", "Sukses"])
        time.sleep(1)
    else:
        # RFID required - stop system
        oled_show_text(["RFID Reader", "Gagal!", "Cek koneksi RFID", "Nyalakan Ulang"])
        while True:
            danger()
            time.sleep(5)
    
    # 5. Initialize RTC DS3231
    print("\n===== RTC INITIALIZATION =====")
    oled_show_text(["Inisialisasi", "RTC DS3231..."])
    time.sleep(1)

    if init_rtc_ds3231():
        oled_show_text(["Inisialisasi", "RTC DS3231", "Berhasil", get_rtc_display_time()])
        time.sleep(1.5)
    else:
        oled_show_text(["RTC DS3231", "Gagal", "Waktu akan", "tidak akurat"])
        warning()
        time.sleep(2)
    
    # 6. WiFi & Internet
    print("\n===== WIFI & INTERNET =====")
    oled_wrap_text(f"Menghubungkan ke WiFi '{WIFI_SSID}'...")
    
    wifi_connected = connect_wifi()
    internet_available = False
    
    if wifi_connected:
        oled_show_text(["WiFi Terhubung", "Cek Internet..."])
        internet_available = check_internet()
        time.sleep(1)
        
        if internet_available:
            oled_show_text(["Mode Online", "WiFi", "Terhubung"])
            muat()
            time.sleep(1.5)
        else:
            print("⚠ WiFi OK but no internet")
            oled_show_text(["Mode Offline", "WiFi Terhubung", "Tanpa", "Koneksi Internet"])
            warning()
            time.sleep(2)
    else:
        print("⚠ WiFi failed - OFFLINE mode")
        oled_show_text(["Mode Offline", "Tidak Dapat", "Terhubung", "Ke WiFi"])
        warning()
        time.sleep(2)
    
    # 7. Time & Data Sync
    print("\n===== SYNCHRONIZATION =====")
    
    if is_online:
        # Online mode - sync from server
        print("MODE: ONLINE - Syncing from server")
        
        # Sync time from NTP to DS1302
        oled_show_text(["Sinkronisasi", "Waktu dari NTP", "Ke DS1302..."])
        if sync_time_ntp():
            oled_show_text(["Sinkronisasi", "Waktu", "Berhasil", get_rtc_display_time()])
            time.sleep(1)
        
        # Sync RFID cache from server
        if not sync_rfid_cache():
            # Fallback to SD card (already loaded at boot)
            print("⚠ Sync failed, using data from SD")
            oled_show_text(["Sinkronisasi Gagal", "Menggunakan data", "dari SD Card"])
            time.sleep(2)
        
        # Try to upload pending attendance
        if len(attendance_queue) > 0:
            print(f"Found {len(attendance_queue)} pending attendance records")
            oled_show_text(["Mengunggah data", "absensi pending", f"{len(attendance_queue)} records"])
            time.sleep(1)
            
            upload_attendance_batch()
    else:
        # Offline mode - use data from SD (already loaded)
        print("MODE: OFFLINE - Using data from SD Card")
        
        if len(rfid_cache) > 0:
            oled_show_text(["Mode Offline", f"{len(rfid_cache)} RFID", "dari SD Card", "Siap digunakan"])
        else:
            oled_show_text(["Mode Offline", "Tidak ada RFID", "cache", "Perlu sinkronisasi"])
        time.sleep(2)
    
    # 8. System ready
    print(f"\n===== System Ready (v{VERSION}) =====")
    print(f"Serial: {DEVICE_SERIAL}")
    print(f"Mode: {'ONLINE' if is_online else 'OFFLINE'}")
    print(f"Organization: {organization_name}")
    print(f"SD Card: {'Available' if sd_card_available else 'N/A'}")
    print(f"RFID Cache: {len(rfid_cache)}")
    print(f"Queue: {len(attendance_queue)}")
    print(f"RTC Time: {get_rtc_display_time()}")
    
    status_prefix = "ONLINE" if is_online else "OFFLINE"
    oled_show_text([organization_name, "Scan Kartu Anda!", "", status_prefix])
    siap_digunakan()
    
    last_tap_time = time.ticks_ms()

# ==========================================================
# MAIN LOOP
# ==========================================================

def loop():
    """Main loop function"""
    global last_tap_time, last_card_uid, last_read_time, oled_is_displaying_message, oled_message_timer
    global IDLE_TIMEOUT_SECONDS
    
    current_millis = time.ticks_ms()
    
    # Update connection status
    update_connection_status()
    
    # Reset OLED display after timeout
    if oled_is_displaying_message:
        if time.ticks_diff(current_millis, oled_message_timer) > OLED_MESSAGE_DURATION_MS:
            status_prefix = "ONLINE" if is_online else "OFFLINE"
            oled_show_text([organization_name, "Scan Kartu Anda!", "", status_prefix])
            oled_is_displaying_message = False
    
    # Idle timeout - upload if online
    idle_elapsed = time.ticks_diff(current_millis, last_tap_time)
    if idle_elapsed > (IDLE_TIMEOUT_SECONDS * 1000):
        if len(attendance_queue) > 0:
            if is_online:
                print("Idle timeout: Attempting upload...")
                oled_wrap_text("Mengirim Data Ke Server...")
                
                upload_success = upload_attendance_batch()
                
                if upload_success:
                    print("✓ Upload successful")
                else:
                    print("✗ Upload failed, data kept in queue & SD")
                
                status_prefix = "ONLINE" if is_online else "OFFLINE"
                oled_show_text([organization_name, "Scan Kartu Anda!", "", status_prefix])
                oled_is_displaying_message = False
            else:
                print(f"Idle timeout: OFFLINE mode, skip upload. Queue: {len(attendance_queue)}")
        
        last_tap_time = current_millis
    
    # Read RFID card
    card_id = read_rfid_card()
    
    if card_id:
        # Debounce check
        if card_id == last_card_uid:
            if time.ticks_diff(current_millis, last_read_time) < DEBOUNCE_DELAY_MS:
                return
        
        last_card_uid = card_id
        last_read_time = current_millis
        scan_success()
        
        # Find in cache
        user_data = find_in_rfid_cache(card_id)
        
        if user_data:
            name = user_data["name"]
            department = user_data["department"]
            
            # Check cooldown
            if is_card_in_cooldown(card_id):
                remaining_time = get_remaining_cooldown_time(card_id)
                oled_show_text([organization_name, "Sudah Presensi", f"Tunggu: {remaining_time}", name])
                warning()
            else:
                oled_show_text([organization_name, "Berhasil", name, department])
                
                member_id = user_data["member_id"]
                timestamp_str = get_current_time_string()
                
                add_to_attendance_queue(member_id, timestamp_str)
                
                print(f"Queue: {len(attendance_queue)} | SD: {get_sd_backup_count()} | "
                      f"Card OK: {name} - {department} ({card_id})")
        else:
            oled_show_text([organization_name, "Tidak terdaftar", f"ID {card_id[:8]}", ""])
            print(f"Card rejected: {card_id}")
            warning()
        
        last_tap_time = current_millis
        oled_message_timer = current_millis
        oled_is_displaying_message = True
    
    time.sleep_ms(50)
    gc.collect()  # Garbage collection

# ==========================================================
# MAIN ENTRY POINT
# ==========================================================

if __name__ == "__main__":
    try:
        setup()
        
        while True:
            loop()
            
    except KeyboardInterrupt:
        print("\n\nProgram stopped by user")
        oled_show_text(["Sistem", "Dihentikan"])
        if buzzer:
            buzzer.deinit()
    except Exception as e:
        print(f"\n\nFATAL ERROR: {e}")
        oled_show_text(["ERROR FATAL", str(e)[:16], "Restart Device"])
        danger()
        import sys
        sys.print_exception(e)# ==========================================================
# SISTEM ABSENSI RFID DENGAN ESP32, SUPABASE & SD CARD BACKUP
# Versi: 4.6 (MicroPython)
# Platform: MicroPython ESP32
# ==========================================================

import time
import machine
import network
import urequests as requests
import ujson as json
from machine import Pin, SPI, I2C, RTC, PWM
import gc

# Import library eksternal (harus diupload ke board)
from mfrc522 import MFRC522
from ssd1306 import SSD1306_I2C
from ds1302 import DS1302
import sdcard
import os

# ==========================================================
# KONFIGURASI
# ==========================================================

# WiFi
WIFI_SSID = "kvnd"
WIFI_PASSWORD = "00000000"

# Supabase
SUPABASE_URL = "https://oxkuxwkehinhyxfsauqe.supabase.co"
SUPABASE_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Im94a3V4d2tlaGluaHl4ZnNhdXFlIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NTc5NDYxOTMsImV4cCI6MjA3MzUyMjE5M30.g3BjGtZCSFxnBDwMWkaM2mEcnCkoDL92fvTP_gUgR20"
DEVICE_ID = 2
VERSION = "4.6-MP"

# Pin Configuration
PIN_RFID_CS = 5
PIN_RFID_SCK = 18
PIN_RFID_MOSI = 23
PIN_RFID_MISO = 19
PIN_RFID_RST = 4

PIN_SD_CS = 25
PIN_SD_SCK = 14
PIN_SD_MOSI = 13
PIN_SD_MISO = 12

PIN_I2C_SCL = 22
PIN_I2C_SDA = 21

PIN_DS1302_CLK = 26
PIN_DS1302_DAT = 32
PIN_DS1302_ENA = 33

PIN_BUZZER = 15

# Behavior Settings
IDLE_TIMEOUT_SECONDS = 15
DEBOUNCE_DELAY_MS = 5000
OLED_MESSAGE_DURATION_MS = 3000
SCROLL_DELAY_MS = 200
MAX_CHAR_PER_LINE = 16
COOLDOWN_MINUTES = 15
COOLDOWN_MS = COOLDOWN_MINUTES * 60 * 1000

# Upload Settings
MAX_RETRY_UPLOAD = 3
RETRY_DELAY_SECONDS = 2
WIFI_CHECK_TIMEOUT = 10
HTTP_TIMEOUT = 15000
BATCH_SIZE_LIMIT = 100
WIFI_CHECK_INTERVAL = 30000
OFFLINE_MODE_THRESHOLD = 60000

# Cache Limits
MAX_RFID_CACHE = 100
MAX_ATTENDANCE_QUEUE = 50
MAX_COOLDOWN_CACHE = 100
MAX_SD_RECORDS = 500

# File paths
ATTENDANCE_FILE = "/sd/attendance_backup.json"
RFID_CACHE_FILE = "/sd/rfid_cache.json"
ORGANIZATION_FILE = "/sd/organization.json"

# ==========================================================
# GLOBAL VARIABLES
# ==========================================================

# Hardware objects
wlan = None
rtc_hw = None
rtc_ds1302 = None
rfid_reader = None
oled = None
buzzer = None
sd = None

# Status flags
is_online = False
offline_mode_active = False
rtc_available = False
rfid_available = False
sd_card_available = False
esp32_time_synced = False

# Timing
last_wifi_check = 0
wifi_disconnected_since = 0
last_tap_time = 0
last_read_time = 0
oled_message_timer = 0
oled_is_displaying_message = False

# Data structures
rfid_cache = []
cooldown_cache = []
attendance_queue = []

# Device & Organization
DEVICE_SERIAL = ""
organization_id = 0
organization_name = "Memuat..."
organization_phone = "No Phone"
org_data = {"id": 1, "name": "Unknown Org", "phone": "No Phone"}

# OLED scrolling
line_scroll = [
    {"text": "", "scroll_pos": 0, "last_scroll_time": 0, "needs_scroll": False}
    for _ in range(4)
]
display_needs_refresh = True

# Last card info
last_card_uid = ""

# ==========================================================
# HARDWARE INITIALIZATION
# ==========================================================

def init_buzzer():
    """Initialize buzzer PWM"""
    global buzzer
    buzzer = PWM(Pin(PIN_BUZZER), freq=2000, duty=0)
    print("✓ Buzzer initialized")

def init_i2c_oled():
    """Initialize I2C and OLED display"""
    global oled
    try:
        i2c = I2C(0, scl=Pin(PIN_I2C_SCL), sda=Pin(PIN_I2C_SDA), freq=400000)
        oled = SSD1306_I2C(128, 64, i2c)
        oled.fill(0)
        oled.show()
        print("✓ OLED Display initialized")
        return True
    except Exception as e:
        print(f"✗ OLED init failed: {e}")
        return False

def init_rfid():
    """Initialize RFID reader"""
    global rfid_reader, rfid_available
    try:
        spi = SPI(1, baudrate=1000000, polarity=0, phase=0,
                  sck=Pin(PIN_RFID_SCK), mosi=Pin(PIN_RFID_MOSI), miso=Pin(PIN_RFID_MISO))
        rfid_reader = MFRC522(spi, Pin(PIN_RFID_CS), Pin(PIN_RFID_RST))
        
        # Test read version register
        version = rfid_reader.read(0x37)
        if version in [0x88, 0x90, 0x91, 0x92, 0xB2]:
            print(f"✓ RFID Reader OK (Version: 0x{version:02X})")
            rfid_available = True
            return True
        else:
            print(f"✗ RFID Reader not detected (Version: 0x{version:02X})")
            rfid_available = False
            return False
    except Exception as e:
        print(f"✗ RFID init failed: {e}")
        rfid_available = False
        return False

def init_rtc_ds3231():
    """Initialize DS3231 RTC module via I2C"""
    global rtc_ds3231, rtc_available, i2c
    
    if i2c is None:
        print("✗ I2C not initialized")
        rtc_available = False
        return False
    
    try:
        rtc_ds3231 = DS3231(i2c)
        
        # Check if RTC is running
        if not rtc_ds3231.is_running():
            print("⚠ RTC DS3231 oscillator stopped")
            # RTC masih bisa digunakan, tapi mungkin perlu set waktu
        
        # Get current datetime
        datetime = rtc_ds3231.date_time()
        
        # Validate datetime
        if datetime and len(datetime) >= 6:
            year, month, day, hour, minute, second = datetime[:6]
            
            # Jika tahun kurang dari 2024, set ke default 2024
            if year < 2024:
                print(f"⚠ RTC year is {year}, setting to 2024 default")
                rtc_ds3231.date_time((2024, 1, 1, 0, 0, 0, 1))  # 2024-01-01 00:00:00 Monday
                time.sleep_ms(100)
                datetime = rtc_ds3231.date_time()
                year = datetime[0]
            
            if 2024 <= year <= 2099 and 1 <= month <= 12 and 1 <= day <= 31:
                # Get temperature (bonus feature dari DS3231)
                try:
                    temp = rtc_ds3231.get_temperature()
                    print(f"✓ RTC DS3231 OK: {year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}")
                    print(f"  Temperature: {temp:.2f}°C")
                except:
                    print(f"✓ RTC DS3231 OK: {year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}")
                
                rtc_available = True
                return True
        
        print("✗ RTC DS3231 invalid data")
        rtc_available = False
        return False
    except Exception as e:
        print(f"✗ RTC DS3231 init failed: {e}")
        rtc_available = False
        return False

def init_sd_card():
    """Initialize SD Card"""
    global sd, sd_card_available
    try:
        spi = SPI(2, baudrate=1000000, polarity=0, phase=0,
                  sck=Pin(PIN_SD_SCK), mosi=Pin(PIN_SD_MOSI), miso=Pin(PIN_SD_MISO))
        sd = sdcard.SDCard(spi, Pin(PIN_SD_CS))
        
        # Mount SD card
        os.mount(sd, '/sd')
        
        # Test write
        with open('/sd/test.txt', 'w') as f:
            f.write('test')
        os.remove('/sd/test.txt')
        
        print("✓ SD Card initialized")
        sd_card_available = True
        return True
    except Exception as e:
        print(f"✗ SD Card init failed: {e}")
        sd_card_available = False
        return False

# ==========================================================
# BUZZER FUNCTIONS
# ==========================================================

def tone(freq, duration_ms):
    """Play tone on buzzer"""
    buzzer.freq(freq)
    buzzer.duty(512)  # 50% duty cycle
    time.sleep_ms(duration_ms)
    buzzer.duty(0)

def siap_digunakan():
    """Ready sound"""
    tone(1047, 120)
    time.sleep_ms(10)
    tone(1175, 120)
    time.sleep_ms(10)
    tone(1319, 120)

def muat():
    """Loading sound"""
    tone(523, 200)
    time.sleep_ms(10)
    tone(659, 200)
    time.sleep_ms(10)
    tone(784, 150)

def scan_success():
    """Scan success sound"""
    tone(1500, 150)
    time.sleep_ms(100)
    tone(2000, 50)
    time.sleep_ms(10)
    tone(3000, 50)
    time.sleep_ms(10)
    tone(3500, 100)

def success():
    """Success sound"""
    tone(2000, 50)
    time.sleep_ms(10)
    tone(3000, 50)
    time.sleep_ms(10)
    tone(3500, 100)

def danger():
    """Danger sound"""
    for _ in range(3):
        tone(500, 200)
        time.sleep_ms(100)

def warning():
    """Warning sound"""
    tone(800, 100)
    time.sleep_ms(100)
    tone(800, 100)

# ==========================================================
# OLED DISPLAY FUNCTIONS
# ==========================================================

def oled_show_text(lines):
    """Display text on OLED (max 4 lines)"""
    global display_needs_refresh
    oled.fill(0)
    y_pos = 0
    for i, line in enumerate(lines[:4]):
        if line:
            # Center text
            text_width = len(line) * 8
            x_pos = max(0, (128 - text_width) // 2)
            oled.text(line[:16], x_pos, y_pos, 1)
        y_pos += 16
    oled.show()
    display_needs_refresh = False

def oled_wrap_text(text):
    """Wrap long text into multiple lines"""
    words = text.split()
    lines = []
    current_line = ""
    
    for word in words:
        if len(current_line + " " + word) <= MAX_CHAR_PER_LINE:
            current_line = current_line + " " + word if current_line else word
        else:
            if current_line:
                lines.append(current_line)
            current_line = word
    
    if current_line:
        lines.append(current_line)
    
    oled_show_text(lines[:4])

# ==========================================================
# DEVICE IDENTIFICATION
# ==========================================================

def get_esp32_serial():
    """Generate device serial number from ESP32 MAC"""
    import ubinascii
    mac = ubinascii.hexlify(network.WLAN().config('mac')).decode().upper()
    serial = f"UBIG-101-{mac[-8:]}"
    return serial

# ==========================================================
# WIFI FUNCTIONS
# ==========================================================

def connect_wifi():
    """Connect to WiFi"""
    global wlan, is_online
    
    print(f"Connecting to WiFi: {WIFI_SSID}")
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    
    if not wlan.isconnected():
        wlan.connect(WIFI_SSID, WIFI_PASSWORD)
        
        timeout = 15
        elapsed = 0
        while not wlan.isconnected() and elapsed < timeout:
            print(".", end="")
            time.sleep(1)
            elapsed += 1
        print()
    
    if wlan.isconnected():
        print("✓ WiFi Connected!")
        print(f"  IP: {wlan.ifconfig()[0]}")
        print(f"  RSSI: {wlan.status('rssi')}")
        is_online = True
        return True
    else:
        print("✗ WiFi Connection Failed!")
        is_online = False
        return False

def check_internet():
    """Check internet connectivity"""
    try:
        response = requests.get("http://clients3.google.com/generate_204", timeout=5)
        response.close()
        return response.status_code in [200, 204]
    except:
        return False

def ensure_wifi_connection():
    """Ensure WiFi is connected with good signal"""
    if not wlan or not wlan.isconnected():
        return connect_wifi()
    
    # Check signal strength
    rssi = wlan.status('rssi')
    if rssi < -80:
        print("✗ Weak WiFi signal")
        return False
    
    # Check internet
    if not check_internet():
        print("✗ No internet connection")
        return False
    
    return True

# ==========================================================
# TIME SYNCHRONIZATION
# ==========================================================

def sync_time_ntp():
    """Sync DS3231 RTC directly from NTP"""
    global rtc_available
    
    if not rtc_available:
        print("✗ RTC DS3231 not available")
        return False
    
    if not wlan or not wlan.isconnected():
        print("✗ WiFi not connected")
        return False
    
    if not check_internet():
        print("✗ No internet, skip NTP sync")
        return False
    
    print("Syncing DS3231 from NTP...")
    
    try:
        import ntptime
        
        # Get NTP time (returns tuple: (year, month, day, hour, minute, second, weekday, yearday))
        ntptime.settime()
        
        # Get time from machine RTC (updated by ntptime)
        t = time.localtime()
        
        # Convert to DS3231 format: (year, month, day, hour, minute, second, weekday)
        # localtime weekday is 0-6 (Mon-Sun), DS3231 needs 1-7 (Mon-Sun)
        weekday = t[6] + 1
        if weekday > 7:
            weekday = 1
        
        # Set DS3231 time
        rtc_ds3231.date_time((t[0], t[1], t[2], t[3], t[4], t[5], weekday))
        
        # Verify the time was set correctly
        new_time = rtc_ds3231.date_time()
        print(f"✓ RTC synced from NTP: {new_time[0]:04d}-{new_time[1]:02d}-{new_time[2]:02d} {new_time[3]:02d}:{new_time[4]:02d}:{new_time[5]:02d}")
        return True
    except Exception as e:
        print(f"✗ NTP sync failed: {e}")
        return False

def sync_rtc_with_ntp():
    """Sync DS1302 RTC with NTP time"""
    if not rtc_available or not esp32_time_synced:
        return False
    
    print("Syncing DS1302 from ESP32 RTC...")
    
    try:
        rtc_hw = RTC()
        dt = rtc_hw.datetime()
        
        # Convert to DS1302 format: (year, month, day, hour, minute, second, weekday)
        weekday = dt[3] if dt[3] != 0 else 7  # Convert Sunday from 0 to 7
        rtc_ds1302.date_time((dt[0], dt[1], dt[2], dt[4], dt[5], dt[6], weekday))
        
        print(f"✓ RTC DS1302 synced: {dt[0]:04d}-{dt[1]:02d}-{dt[2]:02d} "
              f"{dt[4]:02d}:{dt[5]:02d}:{dt[6]:02d}")
        return True
    except Exception as e:
        print(f"✗ RTC sync failed: {e}")
        return False

def get_current_time_string():
    """Get current time in ISO8601 format from DS3231"""
    if rtc_available:
        dt = rtc_ds3231.date_time()
        if dt and len(dt) >= 6:
            return f"{dt[0]:04d}-{dt[1]:02d}-{dt[2]:02d}T{dt[3]:02d}:{dt[4]:02d}:{dt[5]:02d}+00:00"
    
    return "2024-01-01T00:00:00+00:00"

def get_rtc_display_time():
    """Get time for OLED display (HH:MM:SS)"""
    if rtc_available:
        dt = rtc_ds3231.date_time()
        if dt and len(dt) >= 6:
            return f"{dt[3]:02d}:{dt[4]:02d}:{dt[5]:02d}"
    return "00:00:00"

# ==========================================================
# CACHE MANAGEMENT
# ==========================================================

def clear_rfid_cache():
    """Clear RFID cache"""
    global rfid_cache
    rfid_cache = []

def add_to_rfid_cache(card_number, member_id, name, department):
    """Add entry to RFID cache"""
    if len(rfid_cache) >= MAX_RFID_CACHE:
        return False
    
    rfid_cache.append({
        "card_number": card_number,
        "member_id": member_id,
        "name": name,
        "department": department
    })
    return True

def find_in_rfid_cache(card_number):
    """Find user in RFID cache"""
    for entry in rfid_cache:
        if entry["card_number"] == card_number:
            return entry
    return None

def clear_cooldown_cache():
    """Clear cooldown cache"""
    global cooldown_cache
    cooldown_cache = []

def is_card_in_cooldown(card_number):
    """Check if card is in cooldown period"""
    current_time = time.ticks_ms()
    
    for entry in cooldown_cache:
        if entry["card_number"] == card_number:
            elapsed = time.ticks_diff(current_time, entry["last_scan_time"])
            if elapsed < COOLDOWN_MS:
                return True
            else:
                entry["last_scan_time"] = current_time
                return False
    
    # Add new entry
    if len(cooldown_cache) < MAX_COOLDOWN_CACHE:
        cooldown_cache.append({
            "card_number": card_number,
            "last_scan_time": current_time
        })
    
    return False

def get_remaining_cooldown_time(card_number):
    """Get remaining cooldown time"""
    current_time = time.ticks_ms()
    
    for entry in cooldown_cache:
        if entry["card_number"] == card_number:
            elapsed = time.ticks_diff(current_time, entry["last_scan_time"])
            if elapsed < COOLDOWN_MS:
                remaining = (COOLDOWN_MS - elapsed) // 1000
                minutes = remaining // 60
                seconds = remaining % 60
                return f"{minutes:02d}:{seconds:02d}"
    
    return "00:00"

def clear_attendance_queue():
    """Clear attendance queue"""
    global attendance_queue
    attendance_queue = []

def add_to_attendance_queue(member_id, event_time):
    """Add attendance record to queue"""
    if len(attendance_queue) >= MAX_ATTENDANCE_QUEUE:
        return False
    
    attendance_queue.append({
        "member_id_input": member_id,
        "event_time_input": event_time
    })
    
    # Save to SD card
    if sd_card_available:
        save_attendance_to_sd()
    
    return True

def remove_from_attendance_queue(count):
    """Remove records from queue"""
    global attendance_queue
    if count >= len(attendance_queue):
        clear_attendance_queue()
    else:
        attendance_queue = attendance_queue[count:]

# ==========================================================
# SD CARD OPERATIONS
# ==========================================================

def save_attendance_to_sd():
    """Save attendance queue to SD card"""
    if not sd_card_available or len(attendance_queue) == 0:
        return False
    
    try:
        # Read existing data
        existing_data = []
        if ATTENDANCE_FILE in os.listdir('/sd'):
            with open(ATTENDANCE_FILE, 'r') as f:
                existing_data = json.load(f)
        
        # Add new data
        for entry in attendance_queue:
            # Check for duplicates
            exists = False
            for existing in existing_data:
                if (existing["member_id_input"] == entry["member_id_input"] and 
                    existing["event_time_input"] == entry["event_time_input"]):
                    exists = True
                    break
            
            if not exists and len(existing_data) < MAX_SD_RECORDS:
                existing_data.append({
                    "member_id_input": entry["member_id_input"],
                    "event_time_input": entry["event_time_input"],
                    "device_id": DEVICE_ID,
                    "timestamp_saved": get_current_time_string()
                })
        
        # Save to file
        with open(ATTENDANCE_FILE, 'w') as f:
            json.dump(existing_data, f)
        
        print(f"✓ Data saved to SD ({len(existing_data)} records)")
        return True
    except Exception as e:
        print(f"✗ SD save failed: {e}")
        return False

def load_attendance_from_sd():
    """Load attendance data from SD card"""
    if not sd_card_available:
        return False
    
    try:
        if ATTENDANCE_FILE in os.listdir('/sd'):
            with open(ATTENDANCE_FILE, 'r') as f:
                backup_data = json.load(f)
            
            clear_attendance_queue()
            for entry in backup_data:
                if len(attendance_queue) >= MAX_ATTENDANCE_QUEUE:
                    break
                add_to_attendance_queue(entry["member_id_input"], entry["event_time_input"])
            
            print(f"✓ Loaded {len(attendance_queue)} records from SD")
            return True
    except Exception as e:
        print(f"✗ SD load failed: {e}")
    
    return False

def clear_attendance_from_sd():
    """Clear attendance backup file"""
    if not sd_card_available:
        return False
    
    try:
        if ATTENDANCE_FILE in os.listdir('/sd'):
            os.remove(ATTENDANCE_FILE)
            print("✓ SD backup file deleted")
        return True
    except Exception as e:
        print(f"✗ SD delete failed: {e}")
        return False

def save_rfid_cache_to_sd():
    """Save RFID cache to SD card"""
    if not sd_card_available or len(rfid_cache) == 0:
        return False
    
    try:
        with open(RFID_CACHE_FILE, 'w') as f:
            json.dump(rfid_cache, f)
        print(f"✓ RFID cache saved ({len(rfid_cache)} records)")
        return True
    except Exception as e:
        print(f"✗ RFID cache save failed: {e}")
        return False

def load_rfid_cache_from_sd():
    """Load RFID cache from SD card"""
    if not sd_card_available:
        return False
    
    try:
        if RFID_CACHE_FILE in os.listdir('/sd'):
            with open(RFID_CACHE_FILE, 'r') as f:
                cache_data = json.load(f)
            
            clear_rfid_cache()
            for entry in cache_data:
                add_to_rfid_cache(entry["card_number"], entry["member_id"],
                                 entry["name"], entry["department"])
            
            print(f"✓ RFID cache loaded ({len(rfid_cache)} records)")
            return True
    except Exception as e:
        print(f"✗ RFID cache load failed: {e}")
    
    return False

def save_organization_to_sd():
    """Save organization data to SD card"""
    if not sd_card_available:
        return False
    
    try:
        data = {
            "id": org_data["id"],
            "name": org_data["name"],
            "phone": org_data["phone"],
            "saved_at": get_current_time_string()
        }
        with open(ORGANIZATION_FILE, 'w') as f:
            json.dump(data, f)
        print("✓ Organization data saved")
        return True
    except Exception as e:
        print(f"✗ Organization save failed: {e}")
        return False

def load_organization_from_sd():
    """Load organization data from SD card"""
    global organization_name, organization_phone, organization_id
    
    if not sd_card_available:
        return False
    
    try:
        if ORGANIZATION_FILE in os.listdir('/sd'):
            with open(ORGANIZATION_FILE, 'r') as f:
                data = json.load(f)
            
            org_data["id"] = data["id"]
            org_data["name"] = data["name"]
            org_data["phone"] = data["phone"]
            organization_name = data["name"]
            organization_phone = data["phone"]
            organization_id = data["id"]
            
            print(f"✓ Organization loaded: {organization_name}")
            return True
    except Exception as e:
        print(f"✗ Organization load failed: {e}")
    
    return False

def get_sd_backup_count():
    """Get number of backup records"""
    if not sd_card_available:
        return 0
    
    try:
        if ATTENDANCE_FILE in os.listdir('/sd'):
            with open(ATTENDANCE_FILE, 'r') as f:
                data = json.load(f)
            return len(data)
    except:
        pass
    
    return 0

# ==========================================================
# SERVER COMMUNICATION
# ==========================================================

def check_device_activation():
    """Check if device is activated"""
    global organization_id
    
    print("Checking device activation...")
    print(f"Serial: {DEVICE_SERIAL}")
    
    try:
        url = f"{SUPABASE_URL}/rest/v1/attendance_devices?serial_number=eq.{DEVICE_SERIAL}&select=id,organization_id,is_active,device_name"
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}"
        }
        
        response = requests.get(url, headers=headers, timeout=10)
        data = json.loads(response.text)
        response.close()
        
        if len(data) > 0:
            device = data[0]
            
            if device.get("organization_id") is None:
                print("✗ Device not linked to organization")
                return False
            
            if not device.get("is_active"):
                print("✗ Device not active")
                return False
            
            organization_id = device["organization_id"]
            print(f"✓ Device validated! Org ID: {organization_id}")
            return True
        else:
            print("✗ Device not registered")
            return False
    except Exception as e:
        print(f"✗ Device check failed: {e}")
        return False

def sync_rfid_cache():
    """Sync RFID cache from server"""
    global organization_name, organization_phone, organization_id
    
    print("Syncing RFID cache...")
    
    if not ensure_wifi_connection():
        print("✗ No connection")
        oled_show_text(["Sinkronisasi", "Gagal!", "Tidak Ada Internet"])
        danger()
        return False
    
    oled_show_text(["Sinkronisasi", "Ke Server..."])
    
    # Validate device first
    if not check_device_activation():
        print("ERROR: Device not activated!")
        oled_show_text(["Gagal Sinkron", "Belum Aktivasi", "Hubungi:", organization_phone])
        danger()
        time.sleep(3)
        return False
    
    try:
        # 1. Get organization data
        org_url = f"{SUPABASE_URL}/rest/v1/organizations?id=eq.{organization_id}&select=name,phone"
        headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}"
        }
        
        response = requests.get(org_url, headers=headers, timeout=10)
        org_data_response = json.loads(response.text)
        response.close()
        
        if len(org_data_response) > 0:
            org_data["id"] = organization_id
            org_data["name"] = org_data_response[0]["name"]
            org_data["phone"] = org_data_response[0]["phone"]
            organization_name = org_data["name"]
            organization_phone = org_data["phone"]
            print(f"✓ Organization: {organization_name}")
            save_organization_to_sd()
        
        # 2. Get RFID cards
        query = "card_number,organization_member_id,organization_members(user_profiles(first_name,last_name),departments!organization_members_department_id_fkey(name))"
        cards_url = f"{SUPABASE_URL}/rest/v1/rfid_cards?select={query}&organization_members.organization_id=eq.{organization_id}"
        
        response = requests.get(cards_url, headers=headers, timeout=15)
        cards_data = json.loads(response.text)
        response.close()
        
        clear_rfid_cache()
        
        for item in cards_data:
            first_name = ""
            last_name = ""
            
            if item.get("organization_members") and item["organization_members"].get("user_profiles"):
                profile = item["organization_members"]["user_profiles"]
                first_name = profile.get("first_name", "")
                last_name = profile.get("last_name", "")
            
            name = f"{first_name} {last_name}".strip()
            if not name:
                name = "Nama Kosong"
            
            department_name = "No Dept"
            if item.get("organization_members") and item["organization_members"].get("departments"):
                department_name = item["organization_members"]["departments"].get("name", "No Dept")
            
            member_id = item["organization_member_id"]
            card_number = item["card_number"]
            
            add_to_rfid_cache(card_number, member_id, name, department_name)
        
        print(f"✓ Sync success! {len(rfid_cache)} cards loaded")
        
        # Save cache to SD
        save_rfid_cache_to_sd()
        
        # Sync RTC
        sync_rtc_with_ntp()
        
        oled_show_text(["Sinkronisasi", "Berhasil", "Data Tersimpan"])
        muat()
        return True
        
    except Exception as e:
        print(f"✗ Sync failed: {e}")
        oled_show_text(["Sinkronisasi", "Gagal!"])
        danger()
        return False

def upload_attendance_batch():
    """Upload attendance batch to server"""
    global IDLE_TIMEOUT_SECONDS
    
    if len(attendance_queue) == 0:
        return True
    
    # Validate device before upload
    if not check_device_activation():
        print("ERROR: Device not active!")
        oled_show_text(["Gagal Upload", "Belum Aktivasi", "Hubungi:", organization_phone])
        danger()
        IDLE_TIMEOUT_SECONDS += 15
        time.sleep(3)
        return False
    
    batch_size = min(len(attendance_queue), BATCH_SIZE_LIMIT)
    
    print(f"\n--- Uploading {batch_size} records ---")
    oled_show_text(["Mengirim Data", f"{batch_size} item", "Ke Server..."])
    
    for attempt in range(MAX_RETRY_UPLOAD):
        if not ensure_wifi_connection():
            print(f"Upload attempt {attempt + 1}: No connection")
            
            if attempt < MAX_RETRY_UPLOAD - 1:
                oled_show_text(["Tidak Ada Internet", f"Percobaan {attempt + 1}", "Mengulang..."])
                warning()
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            else:
                oled_show_text(["Upload Gagal", "Karena Tidak", "Ada Koneksi", "Internet"])
                danger()
                IDLE_TIMEOUT_SECONDS += 15
                return False
        
        try:
            url = f"{SUPABASE_URL}/rest/v1/rpc/handle_attendance_batch"
            headers = {
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "Content-Type": "application/json"
            }
            
            taps = []
            for i in range(batch_size):
                taps.append({
                    "member_id_input": attendance_queue[i]["member_id_input"],
                    "event_time_input": attendance_queue[i]["event_time_input"]
                })
            
            payload = json.dumps({"taps": taps})
            
            print(f"Upload attempt {attempt + 1}...")
            response = requests.post(url, headers=headers, data=payload, timeout=15)
            response_text = response.text
            response.close()
            
            if response.status_code == 200 and "BATCH_PROCESSED" in response_text:
                IDLE_TIMEOUT_SECONDS = 15
                print("✓ Upload successful!")
                success()
                
                # Remove uploaded records
                remove_from_attendance_queue(batch_size)
                
                # Clear SD backup if all uploaded
                if len(attendance_queue) == 0:
                    clear_attendance_from_sd()
                    print("✓ All data uploaded, backup cleared")
                
                oled_show_text(["Upload Sukses", f"{batch_size} data", "terkirim"])
                time.sleep(1)
                return True
            else:
                print(f"Server response unexpected: {response_text[:100]}")
                
        except Exception as e:
            print(f"HTTP Error: {e}")
        
        if attempt < MAX_RETRY_UPLOAD - 1:
            oled_show_text(["Upload Gagal", f"Percobaan {attempt + 1}", "Mengulang..."])
            warning()
            time.sleep(RETRY_DELAY_SECONDS)
        else:
            oled_show_text(["Upload Gagal", "Karena Tidak", "Ada Koneksi", "Internet"])
            danger()
            IDLE_TIMEOUT_SECONDS += 15
            return False
    
    return False

# ==========================================================
# CONNECTION STATUS UPDATE
# ==========================================================

def update_connection_status():
    """Update connection status periodically"""
    global is_online, offline_mode_active, last_wifi_check, wifi_disconnected_since
    
    current_time = time.ticks_ms()
    
    # Check WiFi every interval
    if time.ticks_diff(current_time, last_wifi_check) < WIFI_CHECK_INTERVAL:
        return
    
    last_wifi_check = current_time
    
    # Check WiFi status
    wifi_connected = wlan and wlan.isconnected()
    
    if wifi_connected:
        # Check internet
        internet_ok = check_internet()
        
        if internet_ok:
            # Online mode
            if not is_online:
                print("✓ Switching to ONLINE mode")
                is_online = True
                offline_mode_active = False
                wifi_disconnected_since = 0
                
                oled_show_text(["Sistem Online", "WiFi Terhubung", "Dengan Koneksi", "Internet"])
                muat()
                time.sleep(2)
        else:
            # WiFi OK but no internet
            if is_online:
                print("⚠ Internet lost, switching to OFFLINE")
                is_online = False
                offline_mode_active = True
                wifi_disconnected_since = current_time
                
                oled_show_text(["Sistem Offline", "WiFi Terhubung", "Tidak ada", "Internet"])
                warning()
                time.sleep(2)
    else:
        # WiFi disconnected
        if is_online:
            print("⚠ WiFi disconnected")
            is_online = False
            wifi_disconnected_since = current_time
        
        # Enter offline mode after threshold
        if not offline_mode_active and wifi_disconnected_since > 0:
            elapsed = time.ticks_diff(current_time, wifi_disconnected_since)
            if elapsed > OFFLINE_MODE_THRESHOLD:
                print("✓ Switching to OFFLINE mode")
                offline_mode_active = True
                
                oled_show_text(["Sistem Offline", "Gagal Terhubung", "ke WiFi"])
                warning()
                time.sleep(2)

# ==========================================================
# RFID CARD READING
# ==========================================================

def bytes_to_hex(data):
    """Convert bytes to hex string (4 bytes only for standard MIFARE cards)"""
    # Pastikan hanya 4 byte pertama yang diambil
    data = data[:4] if len(data) > 4 else data
    return ''.join(['{:02x}'.format(b) for b in data])

def read_rfid_card():
    """Read RFID card"""
    try:
        (stat, tag_type) = rfid_reader.request(rfid_reader.REQIDL)
        if stat == rfid_reader.OK:
            (stat, uid) = rfid_reader.SelectTagSN()
            if stat == rfid_reader.OK:
                card_id = bytes_to_hex(uid)
                return card_id
    except:
        pass
    
    return None

# ==========================================================
# MAIN SETUP
# ==========================================================

def setup():
    """Main setup function"""
    global DEVICE_SERIAL, last_tap_time
    
    print("\n" + "="*50)
    print("SISTEM ABSENSI RFID - MicroPython v" + VERSION)
    print("="*50)
    
    # 1. Initialize hardware
    print("\n===== HARDWARE INITIALIZATION =====")
    
    init_buzzer()
    
    if not init_i2c_oled():
        print("CRITICAL: OLED required!")
        while True:
            danger()
            time.sleep(5)
    
    # Boot screen
    oled_show_text(["Teaching Factory", "SMKN 100 Malang", "Malang - Jawa Timur", "0812 3456 7890"])
    time.sleep(2)
    
    oled_show_text(["Bekerja Sama", "Dengan PT UBIG", "Malang - Jawa Timur", "0812 3456 7890"])
    time.sleep(2)
    
    # 2. Get device serial
    print("\n===== DEVICE IDENTIFICATION =====")
    DEVICE_SERIAL = get_esp32_serial()
    print(f"Serial: {DEVICE_SERIAL}")
    
    oled_show_text(["UBIG 101", "Serial Number:", DEVICE_SERIAL])
    time.sleep(2)
    
    # 3. Initialize SD Card
    print("\n===== SD CARD INITIALIZATION =====")
    oled_show_text(["Inisialisasi", "SD Card..."])
    time.sleep(1)
    
    if init_sd_card():
        oled_show_text(["Inisialisasi", "SD Card", "Berhasil"])
        time.sleep(1)
        
        # Load backup if exists
        backup_count = get_sd_backup_count()
        if backup_count > 0:
            oled_show_text(["Ditemukan", f"{backup_count} data", "Belum diupload"])
            time.sleep(1)
            
            if load_attendance_from_sd():
                oled_show_text(["Menambahkan Ke", "Antrean", f"{len(attendance_queue)} data"])
                time.sleep(2)
    else:
        # SD Card required - stop system
        oled_show_text(["SD Card Gagal", "Sistem Berhenti", "Pasang SD Card", "Nyalakan Ulang"])
        while True:
            danger()
            time.sleep(5)
    
    # 4. Initialize RFID
    print("\n===== RFID INITIALIZATION =====")
    oled_show_text(["Inisialisasi RFID", "Reader..."])
    time.sleep(1)
    
    if init_rfid():
        oled_show_text(["RFID Reader", "Sukses"])
        time.sleep(1)
    else:
        # RFID required - stop system
        oled_show_text(["RFID Reader", "Gagal!", "Cek koneksi RFID", "Nyalakan Ulang"])
        while True:
            danger()
            time.sleep(5)
    
    # 5. Initialize RTC
    print("\n===== RTC INITIALIZATION =====")
    oled_show_text(["Inisialisasi", "RTC DS1302..."])
    time.sleep(1)
    
    if init_rtc_ds3231():
        oled_show_text(["Inisialisasi", "RTC DS3231", "Berhasil", get_rtc_display_time()])
        time.sleep(1.5)
    else:
        oled_show_text(["RTC DS3231", "Gagal", "Waktu akan", "tidak akurat"])
        warning()
        time.sleep(2)
    
    # 6. WiFi & Internet
    print("\n===== WIFI & INTERNET =====")
    oled_wrap_text(f"Menghubungkan ke WiFi '{WIFI_SSID}'...")
    
    wifi_connected = connect_wifi()
    internet_available = False
    
    if wifi_connected:
        oled_show_text(["WiFi Terhubung", "Cek Internet..."])
        internet_available = check_internet()
        time.sleep(1)
        
        if internet_available:
            oled_show_text(["Mode Online", "WiFi", "Terhubung"])
            muat()
            time.sleep(1.5)
        else:
            print("⚠ WiFi OK but no internet")
            oled_show_text(["Mode Offline", "WiFi Terhubung", "Tanpa", "Koneksi Internet"])
            warning()
            time.sleep(2)
    else:
        print("⚠ WiFi failed - OFFLINE mode")
        oled_show_text(["Mode Offline", "Tidak Dapat", "Terhubung", "Ke WiFi"])
        warning()
        time.sleep(2)
    
    # 7. Time & Data Sync
    print("\n===== SYNCHRONIZATION =====")

    if is_online:
        # Online mode - sync from server
        print("MODE: ONLINE - Syncing from server")
        
        # Sync time from NTP to DS3231
        oled_show_text(["Sinkronisasi", "Waktu dari NTP", "Ke DS3231..."])
        if sync_time_ntp():
            oled_show_text(["Sinkronisasi", "Waktu", "Berhasil", get_rtc_display_time()])
            time.sleep(1)
        
        # Sync RFID cache from server
        if not sync_rfid_cache():
            # Fallback to SD card (already loaded at boot)
            print("⚠ Sync failed, using data from SD")
            oled_show_text(["Sinkronisasi Gagal", "Menggunakan data", "dari SD Card"])
            time.sleep(2)
        
        # Try to upload pending attendance
        if len(attendance_queue) > 0:
            print(f"Found {len(attendance_queue)} pending attendance records")
            oled_show_text(["Mengunggah data", "absensi pending", f"{len(attendance_queue)} records"])
            time.sleep(1)
            
            upload_attendance_batch()
    else:
        # Offline mode - use data from SD (already loaded)
        print("MODE: OFFLINE - Using data from SD Card")
        
        if len(rfid_cache) > 0:
            oled_show_text(["Mode Offline", f"{len(rfid_cache)} RFID", "dari SD Card", "Siap digunakan"])
        else:
            oled_show_text(["Mode Offline", "Tidak ada RFID", "cache", "Perlu sinkronisasi"])
        time.sleep(2)
    
    # 8. System ready
    print(f"\n===== System Ready (v{VERSION}) =====")
    print(f"Serial: {DEVICE_SERIAL}")
    print(f"Mode: {'ONLINE' if is_online else 'OFFLINE'}")
    print(f"Organization: {organization_name}")
    print(f"SD Card: {'Available' if sd_card_available else 'N/A'}")
    print(f"RFID Cache: {len(rfid_cache)}")
    print(f"Queue: {len(attendance_queue)}")
    
    status_prefix = "ONLINE" if is_online else "OFFLINE"
    oled_show_text([organization_name, "Scan Kartu Anda!", "", status_prefix])
    siap_digunakan()
    
    last_tap_time = time.ticks_ms()

# ==========================================================
# MAIN LOOP
# ==========================================================

def loop():
    """Main loop function"""
    global last_tap_time, last_card_uid, last_read_time, oled_is_displaying_message, oled_message_timer
    global IDLE_TIMEOUT_SECONDS
    
    current_millis = time.ticks_ms()
    
    # Update connection status
    update_connection_status()
    
    # Reset OLED display after timeout
    if oled_is_displaying_message:
        if time.ticks_diff(current_millis, oled_message_timer) > OLED_MESSAGE_DURATION_MS:
            status_prefix = "ONLINE" if is_online else "OFFLINE"
            oled_show_text([organization_name, "Scan Kartu Anda!", "", status_prefix])
            oled_is_displaying_message = False
    
    # Idle timeout - upload if online
    idle_elapsed = time.ticks_diff(current_millis, last_tap_time)
    if idle_elapsed > (IDLE_TIMEOUT_SECONDS * 1000):
        if len(attendance_queue) > 0:
            if is_online:
                print("Idle timeout: Attempting upload...")
                oled_wrap_text("Mengirim Data Ke Server...")
                
                upload_success = upload_attendance_batch()
                
                if upload_success:
                    print("✓ Upload successful")
                else:
                    print("✗ Upload failed, data kept in queue")
                
                status_prefix = "ONLINE" if is_online else "OFFLINE"
                oled_show_text([organization_name, "Scan Kartu Anda!", "", status_prefix])
                oled_is_displaying_message = False
            else:
                print(f"Idle timeout: OFFLINE mode, skip upload. Queue: {len(attendance_queue)}")
        
        last_tap_time = current_millis
    
    # Read RFID card
    card_id = read_rfid_card()
    
    if card_id:
        # Debounce check
        if card_id == last_card_uid:
            if time.ticks_diff(current_millis, last_read_time) < DEBOUNCE_DELAY_MS:
                return
        
        last_card_uid = card_id
        last_read_time = current_millis
        scan_success()
        
        # Find in cache
        user_data = find_in_rfid_cache(card_id)
        
        if user_data:
            name = user_data["name"]
            department = user_data["department"]
            
            # Check cooldown
            if is_card_in_cooldown(card_id):
                remaining_time = get_remaining_cooldown_time(card_id)
                oled_show_text([organization_name, "Sudah Presensi", f"Tunggu: {remaining_time}", name])
                warning()
            else:
                oled_show_text([organization_name, "Berhasil", name, department])
                
                member_id = user_data["member_id"]
                timestamp_str = get_current_time_string()
                
                add_to_attendance_queue(member_id, timestamp_str)
                
                print(f"Queue: {len(attendance_queue)} | SD: {get_sd_backup_count()} | "
                      f"Card OK: {name} - {department} ({card_id})")
        else:
            oled_show_text([organization_name, "Tidak terdaftar", f"ID {card_id[:8]}", ""])
            print(f"Card rejected: {card_id}")
            warning()
        
        last_tap_time = current_millis
        oled_message_timer = current_millis
        oled_is_displaying_message = True
    
    time.sleep_ms(50)
    gc.collect()  # Garbage collection

# ==========================================================
# MAIN ENTRY POINT
# ==========================================================

if __name__ == "__main__":
    try:
        setup()
        
        while True:
            loop()
            
    except KeyboardInterrupt:
        print("\n\nProgram stopped by user")
        oled_show_text(["Sistem", "Dihentikan"])
        if buzzer:
            buzzer.deinit()
    except Exception as e:
        print(f"\n\nFATAL ERROR: {e}")
        oled_show_text(["ERROR FATAL", str(e)[:16], "Restart Device"])
        danger()
        import sys
        sys.print_exception(e)
