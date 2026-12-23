#!/usr/bin/env python3

import hashlib
import requests
import json
import os
import time
import re
import asyncio
import random
import pytz
from dateutil import parser
from html import escape as h
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, Tuple
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes, ConversationHandler,
    ApplicationHandlerStop
)
# ==================== IMPORT PAKASIR ====================
try:
    from pakasir_payment import (
        init_pakasir,
        get_pakasir,
        delete_pakasir_transaction,
        get_pakasir_transaction,
        save_pakasir_transaction,
        generate_deposit_keyboard,
        load_pakasir_transactions,
        generate_qr_image
    )
    PAKASIR_AVAILABLE = True
except ImportError:
    PAKASIR_AVAILABLE = False
    print("⚠️ Pakasir module not found. Deposit QRIS disabled.")

# ==================== KONFIGURASI ====================
CONFIG_FILE = "/root/ppob/config.json"
PRODUK_ADMIN_FILE = "/root/data-ppob/produk_admin.json"
SALDO_FILE = "/root/data-ppob/saldo.json"
LOG_TRX_FILE = "/root/data-ppob/log_transaksi.json"
USER_DATA_FILE = "/root/data-ppob/client.json"
# ==================== REMOTE SERVER CONFIG ====================
REMOTE_CONFIG_FILE = "/root/ppob/remote-server.json"

ADMIN_IDS = [1668998643]  # GANTI DENGAN ID TELEGRAM ANDA

# ==================== DESAIN ====================
LINE = "────────────────────────"
LINE_BOLD = "━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# ==================== CONSTANTS ====================
MIN_DEPOSIT = 1000
MAX_DEPOSIT = 10000000
MAX_RETRY = 3
RETRY_DELAY = 2

# ==================== FUNGSI SENSOR NOMOR ====================
def sensor_nomor(nomor: str) -> str:
    """
    Menyensor nomor tujuan untuk privacy
    Contoh: 08232370xxxx → 082323****
    """
    if not nomor:
        return "-"

    nomor_str = str(nomor).strip()

    # Jika nomor terlalu pendek, tampilkan apa adanya
    if len(nomor_str) <= 4:
        return nomor_str

    # Tampilkan 6-7 digit pertama + bintang
    visible_digits = min(6, len(nomor_str) - 2)
    hidden_part = "*" * (len(nomor_str) - visible_digits)

    return nomor_str[:visible_digits] + hidden_part

# ==================== FUNGSI VALIDASI OTP ====================

def is_valid_otp(otp_code) -> bool:
    """
    Validasi apakah OTP valid
    Returns: True jika OTP valid, False jika tidak
    """
    if otp_code is None:
        return False

    otp_str = str(otp_code).strip()

    # ~ TOLAK jika:
    # - string kosong
    # - hanya karakter "-" atau "_" atau "*"
    # - "None" atau "null"
    # - kurang dari 3 digit (biasanya OTP minimal 4 digit)
    invalid_patterns = ["", "-", "_", "*", "None", "null", "undefined"]

    if otp_str in invalid_patterns:
        return False

    if len(otp_str) < 3:
        return False

    # Jika hanya terdiri dari angka, lebih valid
    if otp_str.isdigit():
        return True

    # ~ Jika kombinasi angka dan huruf (biasanya untuk beberapa layanan)
    # Minimal harus ada angka
    if any(c.isdigit() for c in otp_str):
        return True

    return False

def load_config() -> Dict:
    if not os.path.exists(CONFIG_FILE):
        default = {
            "digiflazz": {"username": "", "api_key": ""},
            "telegram": {"bot_token": ""},
            "log_channel": {"chat_id": "", "username": ""}
        }
        with open(CONFIG_FILE, 'w') as f:
            json.dump(default, f, indent=2)
        return default
    with open(CONFIG_FILE, 'r') as f:
        config = json.load(f)
    if "log_channel" not in config:
        config["log_channel"] = {"chat_id": "", "username": ""}
        with open(CONFIG_FILE, 'w') as f:
            json.dump(config, f, indent=2)
    return config

def load_pakasir_config() -> Dict:
    """Load konfigurasi Pakasir V2"""
    PAKASIR_CONFIG_FILE = "/root/ppob/pakasir_config.json"
    if not os.path.exists(PAKASIR_CONFIG_FILE):
        default = {
            "api_key": "",
            "slug": "",
            "base_url": "https://app.pakasir.com",
            "polling_interval": 5,
            "timeout_minutes": 25,
            "payment_method": "qris"
        }
        with open(PAKASIR_CONFIG_FILE, 'w') as f:
            json.dump(default, f, indent=2)
        return default

    with open(PAKASIR_CONFIG_FILE, 'r') as f:
        config = json.load(f)

    # Backward compat
    if "merchant_id" in config and "slug" not in config:
        config["slug"] = config["merchant_id"]
        del config["merchant_id"]
        with open(PAKASIR_CONFIG_FILE, 'w') as f:
            json.dump(config, f, indent=2)

    return config

# ==================== KONFIGURASI RUMAHOTP ====================
RUMAHOTP_CONFIG_FILE = "/root/ppob/rumahotp_config.json"

def load_rumahotp_config() -> Dict:
    """Load konfigurasi RumahOTP"""
    if not os.path.exists(RUMAHOTP_CONFIG_FILE):
        default = {
            "api_key": "",
            "base_url": "https://www.rumahotp.io/api"
        }
        with open(RUMAHOTP_CONFIG_FILE, 'w') as f:
            json.dump(default, f, indent=2)
        return default
    with open(RUMAHOTP_CONFIG_FILE, 'r') as f:
        return json.load(f)

def rumahotp_request(endpoint: str, params: dict = None) -> Dict:
    """Fungsi dasar untuk request ke API RumahOTP"""
    config = load_rumahotp_config()
    api_key = config.get("api_key")
    base_url = config.get("base_url", "https://www.rumahotp.io/api")

    if not api_key:
        return {"success": False, "error": "API Key RumahOTP belum diisi"}

    url = f"{base_url}/{endpoint}"
    headers = {
        "x-apikey": api_key,
        "Accept": "application/json"
    }

    try:
        response = requests.get(url, headers=headers, params=params, timeout=30)
        data = response.json()

        if data.get("success"):
            return {"success": True, "data": data.get("data")}
        else:
            error_msg = data.get("error", {}).get("message", "Unknown error")
            return {"success": False, "error": error_msg}
    except Exception as e:
        return {"success": False, "error": str(e)}

# ==================== FUNGSI API RUMAHOTP ====================

def rumahotp_balance() -> Dict:
    """Cek saldo akun"""
    return rumahotp_request("v1/user/balance")

def rumahotp_services() -> Dict:
    """Daftar layanan/aplikasi"""
    return rumahotp_request("v2/services")

def rumahotp_countries(service_id: int) -> Dict:
    """Daftar negara berdasarkan service_id"""
    return rumahotp_request("v2/countries", {"service_id": service_id})

def rumahotp_order(number_id: int, provider_id: int, operator_id: int) -> Dict:
    """Pesan nomor virtual"""
    params = {
        "number_id": number_id,
        "provider_id": provider_id,
        "operator_id": operator_id
    }
    return rumahotp_request("v2/orders", params)

def rumahotp_check_order(order_id: str) -> Dict:
    """Cek status dan OTP dari pesanan"""
    return rumahotp_request("v1/orders/get_status", {"order_id": order_id})

def rumahotp_set_status(order_id: str, status: str) -> Dict:
    """Ubah status pesanan (cancel, done, resend)"""
    return rumahotp_request("v1/orders/set_status", {"order_id": order_id, "status": status})

# ==================== KONFIGURASI NOKOS ====================
NOKOS_CONFIG_FILE = "/root/data-ppob/nokos_config.json"

def load_nokos_config() -> Dict:
    if not os.path.exists(NOKOS_CONFIG_FILE):
        default = {
            "flat_fee": 1000,
            "refund_enabled": True,
            "expired_minutes": 5
        }
        with open(NOKOS_CONFIG_FILE, 'w') as f:
            json.dump(default, f, indent=2)
        return default
    with open(NOKOS_CONFIG_FILE, 'r') as f:
        return json.load(f)

def get_nokos_price(modal: int) -> int:
    """Hitung harga jual = modal + flat fee"""
    config = load_nokos_config()
    flat_fee = config.get("flat_fee", 1000)
    return modal + flat_fee

def format_expired_time(expired_at) -> str:
    """Format waktu expired menjadi format yang rapi"""
    if not expired_at:
        return "⏳ ±5 menit"

    try:
        if isinstance(expired_at, (int, float)):
            expired_dt = datetime.fromtimestamp(expired_at / 1000)
        else:
            expired_dt = datetime.fromisoformat(expired_at.replace('Z', '+00:00'))

        remaining = (expired_dt - datetime.now()).total_seconds()

        if remaining <= 0:
            return "⏰ Kadaluarsa"

        minutes = int(remaining // 60)
        seconds = int(remaining % 60)

        if minutes > 0:
            return f"⏳ {minutes}m {seconds}d"
        else:
            return f"⏳ {seconds}d"

    except Exception as e:
        print(f"⚠️ Error format expired: {e}")
        return "⏳ ±5 menit"

# ==================== DATABASE NOKOS ====================
NOKOS_TRX_FILE = "/root/data-ppob/nokos_transaksi.json"

def load_nokos_transactions() -> Dict:
    if not os.path.exists(NOKOS_TRX_FILE):
        return {}
    try:
        with open(NOKOS_TRX_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_nokos_transaction(user_id: int, order_id: str, data: dict) -> None:
    trx = load_nokos_transactions()
    uid = str(user_id)
    if uid not in trx:
        trx[uid] = {}
    trx[uid][order_id] = data
    with open(NOKOS_TRX_FILE, 'w') as f:
        json.dump(trx, f, indent=2)

def get_nokos_transaction(user_id: int, order_id: str) -> Optional[dict]:
    """Ambil transaksi Nokos dengan default value untuk field baru"""
    trx = load_nokos_transactions()
    data = trx.get(str(user_id), {}).get(order_id)

    if data:
        # ~ TAMBAHKAN DEFAULT VALUE UNTUK FIELD BARU
        if "otp_code" not in data:
            data["otp_code"] = None

    return data

def get_user_active_nokos(user_id: int) -> Optional[dict]:
    """Ambil transaksi Nokos yang sedang aktif (belum expired & belum dibatalkan)"""
    trx = load_nokos_transactions()
    user_trx = trx.get(str(user_id), {})

    current_time = datetime.now()

    for order_id, data in user_trx.items():
        if data.get("status") in ["canceled", "completed", "expired"]:
            continue

        if data.get("refunded", False):
            continue

        # ~ CEK STATUS KE RUMAHOTP TERLEBIH DAHULU
        try:
            result = rumahotp_check_order(order_id)
            if result.get("success"):
                order_data = result.get("data", {})
                otp_code = order_data.get("otp_code")
                status_rumahotp = order_data.get("status", "")

                # ~ JIKA SUDAH COMPLETED ATAU DAPAT OTP
                if status_rumahotp.lower() == "completed" or (otp_code and str(otp_code).strip() not in ["", "-", "None"]):
                    data["status"] = "completed"
                    data["otp_code"] = otp_code
                    save_nokos_transaction(user_id, order_id, data)
                    continue
        except Exception as e:
            print(f"⚠️ Gagal cek status order {order_id}: {e}")

        # ~ CEK EXPIRED
        expired_at = data.get("expired_at")
        if expired_at:
            try:
                if isinstance(expired_at, (int, float)):
                    expired_dt = datetime.fromtimestamp(expired_at / 1000)
                else:
                    expired_dt = datetime.fromisoformat(expired_at.replace('Z', '+00:00'))

                if current_time > expired_dt:
                    user_id_int = int(user_id)
                    price = data.get("price", 0)

                    if price > 0 and not data.get("refunded", False):
                        refund_balance(user_id_int, price)
                        data["status"] = "expired"
                        data["refunded"] = True
                        data["refunded_at"] = current_time.isoformat()
                        save_nokos_transaction(user_id_int, order_id, data)

                        try:
                            import asyncio
                            asyncio.create_task(send_refund_notification(user_id_int, order_id, price))
                        except:
                            pass

                    continue
            except Exception as e:
                print(f"⚠️ Error parsing expired_at: {e}")
                continue

        # ~ HANYA YANG BELUM EXPIRED DAN BELUM COMPLETED
        if data.get("status") in ["pending", "ordered"]:
            return {"order_id": order_id, **data}

    return None

# ==================== LOG KE CHANNEL ====================
async def kirim_log_channel(bot, text: str) -> None:
    try:
        config = load_config()
        channel_id = config.get("log_channel", {}).get("chat_id", "").strip()
        if not channel_id:
            return
        await bot.send_message(chat_id=channel_id, text=text, parse_mode=None)
    except Exception as e:
        print(f"⚠️ Gagal kirim log ke channel: {e}")

# ==================== DATABASE USER ====================
def load_user_data() -> Dict:
    if not os.path.exists(USER_DATA_FILE):
        default = {"users": {}, "statistics": {"total_users": 0}}
        with open(USER_DATA_FILE, 'w') as f:
            json.dump(default, f, indent=2)
        return default
    try:
        with open(USER_DATA_FILE, 'r') as f:
            return json.load(f)
    except:
        return {"users": {}, "statistics": {"total_users": 0}}

def save_user_data(data: Dict) -> None:
    with open(USER_DATA_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def register_user(user_id: int, username: Optional[str] = None, full_name: Optional[str] = None) -> bool:
    data = load_user_data()
    uid = str(user_id)
    if uid not in data["users"]:
        data["users"][uid] = {
            "username": username,
            "full_name": full_name,
            "first_seen": datetime.now().isoformat(),
            "last_active": datetime.now().isoformat()
        }
        data["statistics"]["total_users"] = len(data["users"])
        save_user_data(data)
        return True
    return False

def update_user_activity(user_id: int) -> bool:
    data = load_user_data()
    uid = str(user_id)
    if uid in data["users"]:
        data["users"][uid]["last_active"] = datetime.now().isoformat()
        save_user_data(data)
        return True
    return False

def get_total_users() -> int:
    data = load_user_data()
    return data["statistics"].get("total_users", 0)

# ==================== DATABASE SALDO ====================
def load_saldo() -> Dict:
    if not os.path.exists(SALDO_FILE):
        return {}
    try:
        with open(SALDO_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_saldo(data: Dict) -> None:
    with open(SALDO_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def get_balance(user_id: int) -> int:
    data = load_saldo()
    uid = str(user_id)
    return data.get(uid, 0)

def add_balance(user_id: int, amount: int) -> bool:
    data = load_saldo()
    uid = str(user_id)
    data[uid] = data.get(uid, 0) + amount
    save_saldo(data)
    return True

def deduct_balance(user_id: int, amount: int) -> bool:
    data = load_saldo()
    uid = str(user_id)
    if data.get(uid, 0) < amount:
        return False
    data[uid] = data.get(uid, 0) - amount
    save_saldo(data)
    return True

# ==================== LOG TRANSAKSI ====================
def load_logs() -> Dict:
    if not os.path.exists(LOG_TRX_FILE):
        return {}
    try:
        with open(LOG_TRX_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_log(user_id: int, product_name: str, price: int, target: str, status: str, error_msg: str = "", user_name: str = "") -> None:
    try:
        print(f"🔍 save_log CALLED: {product_name} - Rp {price} - {status}")
        
        # ~ LOAD LOGS
        logs = load_logs()
        print(f"🔍 save_log: logs loaded, users: {len(logs)}")
        
        uid = str(user_id)
        if uid not in logs:
            logs[uid] = []
            print(f"🔍 save_log: new user {uid}")
        
        # ~ TAMBAHKAN ENTRI
        new_entry = {
            "waktu": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "nama": user_name if user_name else "Unknown",
            "produk": product_name,
            "harga": price,
            "tujuan": target,
            "status": status,
            "error": error_msg
        }
        logs[uid].append(new_entry)
        print(f"🔍 save_log: entry added, now {len(logs[uid])} entries for user {uid}")
        
        # ~ BATASI 20 ENTRI PER USER
        logs[uid] = logs[uid][-20:]
        
        # ~ HITUNG TOTAL SEBELUM WRITE
        total_before = sum(len(v) for v in logs.values())
        print(f"🔍 save_log: total before write = {total_before}")
        
        # ~ FORCE WRITE KE FILE
        print(f"🔍 save_log: writing to {LOG_TRX_FILE}")
        with open(LOG_TRX_FILE, 'w') as f:
            json.dump(logs, f, indent=2)
            f.flush()
            os.fsync(f.fileno())  # ~ FORCE SYNC KE DISK
        
        # ~ VERIFY: BACA ULANG
        with open(LOG_TRX_FILE, 'r') as f:
            verify_data = json.load(f)
            total_after = sum(len(v) for v in verify_data.values())
            print(f"🔍 VERIFY: total transaksi = {total_after}")
        
        print(f"✅ save_log SUCCESS: {product_name} - Rp {price}")
        
    except Exception as e:
        print(f"❌ save_log ERROR: {e}")
        import traceback
        traceback.print_exc()

def get_user_trx_count(user_id: int) -> int:
    logs = load_logs()
    return len(logs.get(str(user_id), []))

# ==================== PRODUK ADMIN ====================
def load_admin_products() -> Dict:
    if not os.path.exists(PRODUK_ADMIN_FILE):
        return {}
    with open(PRODUK_ADMIN_FILE, 'r') as f:
        return json.load(f)

def save_admin_products(products: Dict) -> None:
    with open(PRODUK_ADMIN_FILE, 'w') as f:
        json.dump(products, f, indent=2)

def get_active_products() -> Dict:
    products = load_admin_products()
    return {k: v for k, v in products.items() if v.get("status") == "aktif"}

def get_products_by_category(kategori: str) -> Dict:
    all_products = get_active_products()
    return {k: v for k, v in all_products.items() if v.get("kategori") == kategori}

def get_products_by_provider(kategori: str, provider: str) -> Dict:
    products = get_products_by_category(kategori)
    return {k: v for k, v in products.items() if v.get("provider", "").upper() == provider.upper()}

def get_all_providers(kategori: str) -> list:
    products = get_products_by_category(kategori)
    providers = set()
    for p in products.values():
        prov = p.get("provider", "")
        if prov:
            providers.add(prov.upper())
    return sorted(list(providers))

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

def get_product_by_code(product_code: str) -> Optional[Dict]:
    products = load_admin_products()
    return products.get(product_code)

# ==================== API DIGIFLAZZ ====================
def generate_signature(username: str, api_key: str, ref_id: str) -> str:
    return hashlib.md5(f"{username}{api_key}{ref_id}".encode()).hexdigest()

def generate_signature_cmd(username: str, api_key: str, cmd: str) -> str:
    return hashlib.md5(f"{username}{api_key}{cmd}".encode()).hexdigest()

def cek_saldo_digiflazz() -> Dict:
    config = load_config()
    username = config["digiflazz"]["username"]
    api_key = config["digiflazz"]["api_key"]
    base_url = "https://api.digiflazz.com/v1"

    if not username or not api_key:
        return {"success": False, "error": "Username atau API Key tidak ditemukan"}

    signature = generate_signature_cmd(username, api_key, "depo")
    payload = {"cmd": "depo", "username": username, "sign": signature}

    try:
        response = requests.post(f"{base_url}/cek-saldo", json=payload, timeout=30)
        data = response.json()
        if data.get("data"):
            return {"success": True, "balance": data["data"].get("deposit", 0)}
        return {"success": False, "error": data.get("message", "Unknown error")}
    except requests.exceptions.Timeout:
        return {"success": False, "error": "Timeout koneksi ke Digiflazz"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "Gagal terhubung ke Digiflazz"}
    except Exception as e:
        return {"success": False, "error": str(e)}

def get_product_from_api(product_code: str) -> Optional[Dict]:
    config = load_config()
    username = config["digiflazz"]["username"]
    api_key = config["digiflazz"]["api_key"]
    base_url = "https://api.digiflazz.com/v1"

    signature = generate_signature_cmd(username, api_key, "pricelist")
    payload = {
        "cmd": "prepaid",
        "username": username,
        "sign": signature,
        "code": product_code
    }

    try:
        res = requests.post(f"{base_url}/price-list", json=payload, timeout=30)
        data = res.json()
        products = data.get("data", [])
        if products and isinstance(products, list):
            return products[0]
        return None
    except:
        return None

def get_postpaid_product(product_code: str) -> Optional[Dict]:
    config = load_config()
    username = config["digiflazz"]["username"]
    api_key = config["digiflazz"]["api_key"]
    base_url = "https://api.digiflazz.com/v1"

    signature = generate_signature_cmd(username, api_key, "pricelist")
    payload = {
        "cmd": "pasca",
        "username": username,
        "sign": signature,
        "code": product_code
    }

    try:
        res = requests.post(f"{base_url}/price-list", json=payload, timeout=30)
        data = res.json()
        products = data.get("data", [])
        if products and isinstance(products, list):
            return products[0]
        return None
    except:
        return None

def topup(product_code: str, customer_no: str, ref_id: str) -> Dict:
    config = load_config()
    username = config["digiflazz"]["username"]
    api_key = config["digiflazz"]["api_key"]
    base_url = "https://api.digiflazz.com/v1"

    signature = generate_signature(username, api_key, ref_id)

    payload = {
        "username": username,
        "buyer_sku_code": product_code,
        "customer_no": customer_no,
        "ref_id": ref_id,
        "sign": signature
    }

    for attempt in range(MAX_RETRY):
        try:
            res = requests.post(f"{base_url}/transaction", json=payload, timeout=60)
            data = res.json()
            if data.get("data", {}).get("status") == "Sukses":
                return data
            elif data.get("data", {}).get("status") == "Pending":
                return data
            elif attempt < MAX_RETRY - 1:
                time.sleep(RETRY_DELAY)
                continue
            return data
        except requests.exceptions.Timeout:
            if attempt < MAX_RETRY - 1:
                time.sleep(RETRY_DELAY)
                continue
            return {"data": {"status": "Error", "message": "Timeout setelah beberapa percobaan"}}
        except Exception as e:
            if attempt < MAX_RETRY - 1:
                time.sleep(RETRY_DELAY)
                continue
            return {"data": {"status": "Error", "message": str(e)}}

    return {"data": {"status": "Error", "message": "Gagal setelah retry"}}

def bayar_tagihan(product_code: str, customer_no: str, ref_id: str) -> Dict:
    config = load_config()
    username = config["digiflazz"]["username"]
    api_key = config["digiflazz"]["api_key"]
    base_url = "https://api.digiflazz.com/v1"

    signature = generate_signature(username, api_key, ref_id)

    payload = {
        "commands": "pay-pasca",
        "username": username,
        "buyer_sku_code": product_code,
        "customer_no": customer_no,
        "ref_id": ref_id,
        "sign": signature
    }

    for attempt in range(MAX_RETRY):
        try:
            res = requests.post(f"{base_url}/transaction", json=payload, timeout=60)
            data = res.json()
            status = data.get("data", {}).get("status")
            if status == "Sukses":
                return data
            elif status == "Pending":
                return data
            elif attempt < MAX_RETRY - 1:
                time.sleep(RETRY_DELAY)
                continue
            return data
        except requests.exceptions.Timeout:
            if attempt < MAX_RETRY - 1:
                time.sleep(RETRY_DELAY)
                continue
            return {"data": {"status": "Error", "message": "Timeout setelah beberapa percobaan"}}
        except Exception as e:
            if attempt < MAX_RETRY - 1:
                time.sleep(RETRY_DELAY)
                continue
            return {"data": {"status": "Error", "message": str(e)}}

    return {"data": {"status": "Error", "message": "Gagal setelah retry"}}

def cek_tagihan_postpaid(product_code: str, customer_no: str) -> Dict:
    config = load_config()
    username = config["digiflazz"]["username"]
    api_key = config["digiflazz"]["api_key"]
    base_url = "https://api.digiflazz.com/v1"

    ref_id = f"INQ{int(time.time())}"
    signature = generate_signature(username, api_key, ref_id)

    payload = {
        "commands": "inq-pasca",
        "username": username,
        "buyer_sku_code": product_code,
        "customer_no": customer_no,
        "ref_id": ref_id,
        "sign": signature
    }

    try:
        res = requests.post(f"{base_url}/transaction", json=payload, timeout=30)
        data = res.json()
        print(f"🔍 Inq-pasca response: {json.dumps(data, indent=2)}")

        product = data.get("data")
        if not product:
            return {
                "success": False,
                "error": f"Tagihan untuk ID {customer_no} tidak ditemukan"
            }
        if isinstance(product, list):
            product = product[0] if product else {}

        status = product.get("status", "")
        if status and status.lower() not in ("sukses",):
            return {
                "success": False,
                "error": product.get("message", "Gagal mengambil data tagihan")
            }

        customer_name = product.get("customer_name", "Unknown")
        admin_fee = float(product.get("admin", 0) or 0)
        price = float(product.get("price", 0) or 0)
        selling_price = float(product.get("selling_price", 0) or 0)

        desc = product.get("desc", {}) or {}
        detail_list = desc.get("detail", [])

        tagihan = 0.0
        periode_list = []
        if isinstance(detail_list, list) and detail_list:
            for d in detail_list:
                try:
                    tagihan += float(d.get("nilai_tagihan", 0) or 0)
                except (TypeError, ValueError):
                    pass
                if d.get("periode"):
                    periode_list.append(str(d.get("periode")))
        else:
            tagihan = price

        periode = "/".join(periode_list)
        total = selling_price if selling_price > 0 else (tagihan + admin_fee)

        return {
            "success": True,
            "nama": customer_name,
            "customer_name": customer_name,
            "product_name": product.get("buyer_sku_code", product_code),
            "periode": periode,
            "tagihan": tagihan,
            "admin_fee": admin_fee,
            "total": total,
            "ref_id": ref_id,
            "data": product
        }

    except requests.exceptions.Timeout:
        return {"success": False, "error": "Waktu koneksi habis. Silakan coba lagi."}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "Gagal terhubung ke server. Periksa koneksi internet."}
    except json.JSONDecodeError:
        return {"success": False, "error": "Respons server tidak valid."}
    except Exception as e:
        print(f"❌ Error cek tagihan: {e}")
        return {"success": False, "error": str(e)}

# ==================== VARIABLE GLOBAL UPTIME ====================
BOT_START_TIME = datetime.now()

# ==================== FUNGSI HITUNG PENGELUARAN USER ====================
def get_user_total_spent(user_id: int) -> int:
    logs = load_logs()
    uid = str(user_id)
    total = 0
    for log in logs.get(uid, []):
        if log.get("status") == "Sukses":
            total += log.get("harga", 0)
    return total

def get_user_today_spent(user_id: int) -> int:
    logs = load_logs()
    uid = str(user_id)
    today = datetime.now().strftime("%Y-%m-%d")
    total = 0
    for log in logs.get(uid, []):
        if log.get("status") == "Sukses" and log.get("waktu", "").startswith(today):
            total += log.get("harga", 0)
    return total

def get_user_month_spent(user_id: int) -> int:
    logs = load_logs()
    uid = str(user_id)
    month = datetime.now().strftime("%Y-%m")
    total = 0
    for log in logs.get(uid, []):
        if log.get("status") == "Sukses" and log.get("waktu", "").startswith(month):
            total += log.get("harga", 0)
    return total

def get_total_products_active() -> int:
    products = load_admin_products()
    return sum(1 for p in products.values() if p.get("status") == "aktif")

def get_uptime() -> str:
    delta = datetime.now() - BOT_START_TIME
    days = delta.days
    hours, remainder = divmod(delta.seconds, 3600)
    minutes, seconds = divmod(remainder, 60)

    if days > 0:
        return f"{days}h {hours}j {minutes}m"
    elif hours > 0:
        return f"{hours}j {minutes}m"
    else:
        return f"{minutes}m {seconds}d"

# ==================== FUNGSI HITUNG PENDAPATAN ADMIN ====================
def get_admin_total_income() -> int:
    """Hitung total pendapatan admin dari semua transaksi SUKSES"""
    logs = load_logs()
    total = 0
    for uid, user_logs in logs.items():
        for log in user_logs:
            if log.get("status") == "Sukses":
                total += log.get("harga", 0)
    return total

def get_admin_today_income() -> int:
    """Hitung pendapatan admin HARI INI"""
    logs = load_logs()
    today = datetime.now().strftime("%Y-%m-%d")
    total = 0
    for uid, user_logs in logs.items():
        for log in user_logs:
            if log.get("status") == "Sukses" and log.get("waktu", "").startswith(today):
                total += log.get("harga", 0)
    return total

def get_admin_month_income() -> int:
    """Hitung pendapatan admin BULAN INI"""
    logs = load_logs()
    month = datetime.now().strftime("%Y-%m")
    total = 0
    for uid, user_logs in logs.items():
        for log in user_logs:
            if log.get("status") == "Sukses" and log.get("waktu", "").startswith(month):
                total += log.get("harga", 0)
    return total

# ==================== CACHE DIGIFLAZZ ====================
CACHE_FILE = "/root/data-ppob/digiflazz_cache.json"
CACHE_DURATION = 300  # 5 menit dalam detik

def save_digiflazz_cache(products_data: list) -> None:
    """Simpan data produk ke cache dengan timestamp"""
    cache_data = {
        "timestamp": time.time(),
        "products": products_data
    }
    try:
        with open(CACHE_FILE, 'w') as f:
            json.dump(cache_data, f, indent=2)
        print(f"✅ Cache disimpan: {len(products_data)} produk")
    except Exception as e:
        print(f"⚠️ Gagal simpan cache: {e}")

def load_digiflazz_cache() -> tuple:
    """
    Load cache dan return (products, remaining_time)
    - products: list produk atau None
    - remaining_time: sisa waktu dalam detik (0 jika expired/tidak ada)
    """
    if not os.path.exists(CACHE_FILE):
        print("📭 Cache file tidak ditemukan")
        return None, 0

    try:
        with open(CACHE_FILE, 'r') as f:
            cache_data = json.load(f)

        # ~ VALIDASI: pastikan cache_data adalah dict
        if not isinstance(cache_data, dict):
            print(f"⚠️ Cache format invalid: {type(cache_data)}")
            return None, 0

        timestamp = cache_data.get("timestamp", 0)
        products = cache_data.get("products", [])

        # ~ VALIDASI: pastikan products adalah list
        if not isinstance(products, list):
            print(f"⚠️ Products di cache bukan list: {type(products)}")
            return None, 0

        elapsed = time.time() - timestamp
        remaining = max(0, CACHE_DURATION - elapsed)

        if remaining > 0 and products:
            print(f"✅ Cache valid, sisa {int(remaining)} detik, {len(products)} produk")
            return products, int(remaining)
        else:
            print(f"⏳ Cache expired (elapsed: {int(elapsed)}s)")
            return None, 0

    except json.JSONDecodeError as e:
        print(f"⚠️ JSON error di cache: {e}")
        return None, 0
    except Exception as e:
        print(f"⚠️ Gagal baca cache: {e}")
        return None, 0

# ==================== DATABASE BLACKLIST ====================
BLACKLIST_FILE = "/root/data-ppob/blacklist.json"

def load_blacklist() -> Dict:
    """Load daftar blacklist"""
    if not os.path.exists(BLACKLIST_FILE):
        default = {"users": []}
        with open(BLACKLIST_FILE, 'w') as f:
            json.dump(default, f, indent=2)
        return default
    try:
        with open(BLACKLIST_FILE, 'r') as f:
            return json.load(f)
    except:
        return {"users": []}

def save_blacklist(data: Dict) -> None:
    """Simpan daftar blacklist"""
    with open(BLACKLIST_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def is_user_blacklisted(user_id: int) -> bool:
    """Cek apakah user ada di blacklist"""
    data = load_blacklist()
    return str(user_id) in data.get("users", [])

def add_user_to_blacklist(user_id: int) -> bool:
    """Tambah user ke blacklist"""
    data = load_blacklist()
    uid = str(user_id)
    if uid in data.get("users", []):
        return False
    data["users"].append(uid)
    save_blacklist(data)
    return True

def remove_user_from_blacklist(user_id: int) -> bool:
    """Hapus user dari blacklist"""
    data = load_blacklist()
    uid = str(user_id)
    if uid not in data.get("users", []):
        return False
    data["users"].remove(uid)
    save_blacklist(data)
    return True

FAVORIT_FILE = "/root/data-ppob/favorit_user.json"

def load_favorit_user() -> Dict:
    """Load daftar favorit per user"""
    if not os.path.exists(FAVORIT_FILE):
        return {}
    try:
        with open(FAVORIT_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_favorit_user(data: Dict) -> None:
    with open(FAVORIT_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def get_user_favorit(user_id: int) -> list:
    """Ambil daftar favorit user"""
    data = load_favorit_user()
    uid = str(user_id)
    return data.get(uid, [])

def add_user_favorit(user_id: int, product_code: str) -> bool:
    """Tambah produk ke favorit user"""
    data = load_favorit_user()
    uid = str(user_id)
    if uid not in data:
        data[uid] = []
    if product_code in data[uid]:
        return False
    data[uid].append(product_code)
    save_favorit_user(data)
    return True

def remove_user_favorit(user_id: int, product_code: str) -> bool:
    """Hapus produk dari favorit user"""
    data = load_favorit_user()
    uid = str(user_id)
    if uid not in data or product_code not in data[uid]:
        return False
    data[uid].remove(product_code)
    save_favorit_user(data)
    return True

def is_user_favorit(user_id: int, product_code: str) -> bool:
    """Cek apakah produk ada di favorit user"""
    data = load_favorit_user()
    uid = str(user_id)
    return uid in data and product_code in data[uid]

def get_user_pending_deposit(user_id: int) -> list:
    """
    Cek apakah user memiliki transaksi deposit yang masih pending dan BELUM expired
    Returns: list of pending transactions
    """
    trx_data = load_pakasir_transactions()
    pending_list = []

    for order_id, trx in trx_data.items():
        if trx.get("user_id") == user_id and trx.get("status") == "pending":
            # ~ CEK APAKAH SUDAH EXPIRED
            expired_at = trx.get("expired_at")
            is_expired = False

            if expired_at:
                try:
                    if isinstance(expired_at, (int, float)):
                        expired_dt = datetime.fromtimestamp(expired_at / 1000)
                    else:
                        expired_dt = datetime.fromisoformat(expired_at.replace('Z', '+00:00'))

                    if datetime.now() > expired_dt:
                        is_expired = True
                        trx["status"] = "expired"
                        save_pakasir_transaction(order_id, trx)
                        continue
                except:
                    pass

            if not is_expired:
                pending_list.append({
                    "order_id": order_id,
                    "amount": trx.get("amount", 0),
                    "total_payment": trx.get("total_payment", 0),
                    "expired_at": trx.get("expired_at"),
                    "payment_number": trx.get("payment_number"),
                    "message_id": trx.get("message_id"),
                    "chat_id": trx.get("chat_id"),
                    "fee": trx.get("fee", 0)
                })

    return pending_list

def cek_status_transaksi(ref_id: str) -> Dict:
    config = load_config()
    username = config["digiflazz"]["username"]
    api_key = config["digiflazz"]["api_key"]
    base_url = "https://api.digiflazz.com/v1"

    signature = generate_signature(username, api_key, ref_id)
    payload = {
        "username": username,
        "ref_id": ref_id,
        "sign": signature
    }

    try:
        res = requests.post(f"{base_url}/transaction", json=payload, timeout=30)
        data = res.json()

        # ~ LOG LENGKAP
        print(f"🔍 [CEK STATUS] ref_id: {ref_id}")
        print(f"🔍 [CEK STATUS] Full Response: {json.dumps(data, indent=2)}")

        return data
    except Exception as e:
        print(f"❌ [CEK STATUS] Error: {e}")
        return {"data": {"status": "Error", "message": str(e)}}

def get_total_transactions_global() -> int:
    """Hitung total semua transaksi dari semua user"""
    logs = load_logs()
    total = 0
    for uid, user_logs in logs.items():
        total += len(user_logs)
    return total

def get_total_success_transactions() -> int:
    """Hitung total transaksi SUKSES dari semua user"""
    logs = load_logs()
    total = 0
    for uid, user_logs in logs.items():
        for log in user_logs:
            if log.get("status") == "Sukses":
                total += 1
    return total

def refund_balance(user_id: int, amount: int) -> bool:
    """Refund saldo user"""
    try:
        current = get_balance(user_id)
        add_balance(user_id, amount)
        print(f"💰 Refund Rp {amount:,.0f} ke user {user_id}")
        return True
    except Exception as e:
        print(f"❌ Gagal refund: {e}")
        return False

TRIAL_EXPIRED_FILE = "/root/data-ppob/trial_expired.json"

def load_trial_expired() -> Dict:
    """Load daftar trial yang akan expired"""
    if not os.path.exists(TRIAL_EXPIRED_FILE):
        return {}
    try:
        with open(TRIAL_EXPIRED_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_trial_expired(data: Dict) -> None:
    """Simpan daftar trial yang akan expired"""
    with open(TRIAL_EXPIRED_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def add_trial_expired(user_id: int, protocol: str, username: str, expired_at: str) -> None:
    """Tambah trial ke daftar expired"""
    data = load_trial_expired()
    key = f"{user_id}_{username}"
    data[key] = {
        "user_id": user_id,
        "protocol": protocol,
        "username": username,
        "expired_at": expired_at,
        "created_at": datetime.now().isoformat(),
        "status": "pending"
    }
    save_trial_expired(data)

def remove_trial_expired(user_id: int, username: str) -> bool:
    """Hapus trial dari daftar expired"""
    data = load_trial_expired()
    key = f"{user_id}_{username}"
    if key in data:
        del data[key]
        save_trial_expired(data)
        return True
    return False

def get_expired_trials() -> list:
    """Ambil semua trial yang sudah expired dan belum dihapus"""
    data = load_trial_expired()
    current_time = datetime.now()
    expired_list = []
    
    for key, item in data.items():
        if item.get("status") == "pending":
            expired_at = item.get("expired_at")
            if expired_at:
                try:
                    expired_dt = datetime.fromisoformat(expired_at)
                    if current_time >= expired_dt:
                        expired_list.append(item)
                except:
                    pass
    
    return expired_list

def check_trial_limit(user_id: str, protocol: str) -> Tuple[bool, str, int, int, Dict]:
    """
    Cek apakah user masih bisa trial
    Returns: (allowed, message, remaining_today, remaining_protocol, today_trials)
    """
    global trial_history
    
    today = datetime.now(WIB).strftime('%Y-%m-%d')
    user_trials = trial_history.get(user_id, {})
    today_trials = user_trials.get(today, {})
    
    # Hitung total trial hari ini
    total_today = len(today_trials)
    
    # Hitung trial protokol ini hari ini
    protocol_count = sum(1 for p in today_trials.values() if p.get('protocol') == protocol)
    
    # Cek limit total per hari
    if total_today >= MAX_TRIAL_PER_DAY:
        return False, f"⚠️ LIMIT HARIAN TERCAPAI (MAX {MAX_TRIAL_PER_DAY}x)", 0, 0, today_trials
    
    # Cek limit per protokol
    if protocol_count >= MAX_TRIAL_PER_PROTOCOL:
        return False, f"⚠️ Anda sudah trial {VPN_NAMES.get(protocol, protocol.upper())} hari ini (maks {MAX_TRIAL_PER_PROTOCOL}x)", 0, 0, today_trials
    
    # Hitung sisa limit
    remaining_today = MAX_TRIAL_PER_DAY - total_today
    remaining_protocol = MAX_TRIAL_PER_PROTOCOL - protocol_count
    
    return True, "", remaining_today, remaining_protocol, today_trials

async def delete_trial_account_on_server(protocol: str, username: str) -> Dict:
    """
    Hapus akun trial dari server via api-delete.sh
    """
    try:
        command = f"bash /etc/conf/api-delete.sh {protocol} {username} 2>&1"
        result = await run_remote_command(command, timeout=30)
        
        print(f"🗑️ Delete result for {username}: {result}")
        
        if not result.get("success"):
            return {"success": False, "error": result.get("error", "Unknown error")}
        
        output = result.get("output", "")
        
        # 🔥 PARSE JSON RESPONSE
        try:
            import json
            data = json.loads(output)
            
            if data.get("status") == "error":
                # 🔥 USER TIDAK DITEMUKAN
                if "tidak ditemukan" in data.get("message", ""):
                    return {
                        "success": True, 
                        "not_found": True,
                        "message": data.get("message")
                    }
                return {"success": False, "error": data.get("message")}
            
            return {
                "success": True,
                "message": data.get("message", "Deleted"),
                "not_found": False
            }
            
        except json.JSONDecodeError:
            # 🔥 FALLBACK: cek manual
            if "tidak ditemukan" in output.lower() or "not found" in output.lower():
                return {
                    "success": True,
                    "not_found": True,
                    "message": "User tidak ditemukan di server"
                }
            return {"success": True, "message": output, "not_found": False}
            
    except Exception as e:
        return {"success": False, "error": str(e)}

async def auto_delete_trial_loop(context: ContextTypes.DEFAULT_TYPE):
    """
    Loop untuk mengecek dan menghapus trial yang sudah expired
    Berjalan setiap 60 detik
    FIX: Tambahkan flag notifikasi agar tidak duplikat
    """
    try:
        print("🔄 Running auto-delete trial loop...")
        
        expired_trials = get_expired_trials()
        deleted_count = 0
        
        for trial in expired_trials:
            user_id = trial.get("user_id")
            protocol = trial.get("protocol")
            username = trial.get("username")
            key = f"{user_id}_{username}"
            
            # 🔥 FIX 1: SKIP JIKA SUDAH DITANDAI SELESAI DI trial_expired.json
            data = load_trial_expired()
            if data.get(key, {}).get("status") == "deleted":
                print(f"⏭️ Skip {username} - sudah dihapus sebelumnya")
                continue
            
            # 🔥 FIX 2: SKIP JIKA NOTIFIKASI EXPIRED SUDAH DIKIRIM
            if is_expired_notified(user_id, key, "trial_expired"):
                print(f"⏭️ Skip notif {username} - sudah dikirim")
            else:
                # Kirim notifikasi HANYA SEKALI
                try:
                    await context.bot.send_message(
                        chat_id=user_id,
                        text=(
                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                            f"  ⏰ AKUN TRIAL EXPIRED\n"
                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                            f"📌 Protokol : {protocol.upper()}\n"
                            f"👤 Username : {username}\n"
                            f"📅 Waktu    : {datetime.now().strftime('%d %b %Y %H:%M')}\n\n"
                            f"Akun trial Anda sudah berakhir.\n"
                            f"Silakan buat akun berbayar untuk melanjutkan.\n"
                            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
                        ),
                        parse_mode=None
                    )
                    # 🔥 TANDAI SUDAH DIKIRIM
                    mark_expired_notified(user_id, key, "trial_expired")
                    print(f"📧 Notifikasi trial expired terkirim ke {user_id} ({username})")
                except Exception as e:
                    print(f"⚠️ Gagal kirim notifikasi ke {user_id}: {e}")
            
            print(f"⏰ Trial {username} ({protocol}) expired, deleting...")
            
            # 🔥 HAPUS AKUN DARI SERVER
            result = await delete_trial_account_on_server(protocol, username)
            
            if result.get("success"):
                deleted_count += 1
                
                # 🔥 UPDATE STATUS DI DATABASE trial_expired.json
                data = load_trial_expired()
                if key in data:
                    data[key]["status"] = "deleted"
                    data[key]["deleted_at"] = datetime.now().isoformat()
                    save_trial_expired(data)
                
                # 🔥 UPDATE DATABASE VPN (set status expired) - PENTING UNTUK CEGAH LOOP LAIN
                accounts = get_user_vpn_accounts(user_id)
                for acc in accounts:
                    if acc.get("username") == username and acc.get("type") == "trial":
                        update_vpn_account(user_id, acc.get("id"), {
                            "status": "expired",
                            "deleted_at": datetime.now().isoformat()
                        })
                        # 🔥 TANDAI JUGA NOTIF EXPIRED AGAR check_expired_accounts_loop SKIP
                        mark_expired_notified(user_id, acc.get("id"), "expired")
                        print(f"✅ Updated status {username} → expired + marked notified")
                        break
                
                # 🔥 LOG KE CHANNEL
                log_text = (
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"🗑️ TRIAL AUTO-DELETED\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"📌 Protokol : {protocol.upper()}\n"
                    f"👤 Username : {username}\n"
                    f"👤 User ID  : {user_id}\n"
                    f"🕒 Waktu    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━"
                )
                
            else:
                print(f"❌ Gagal hapus {username}: {result.get('error')}")
                # Note: biarkan status pending agar dicoba lagi di loop berikutnya
        
        if deleted_count > 0:
            print(f"✅ Auto-delete trial: {deleted_count} akun dihapus")
        
    except Exception as e:
        print(f"❌ Error di auto_delete_trial_loop: {e}")
        import traceback
        traceback.print_exc()

async def send_refund_notification(user_id: int, order_id: str, amount: int):
    """Kirim notifikasi refund ke user"""
    try:
        from telegram import Bot
        import os

        bot_token = load_config()["telegram"]["bot_token"]
        bot = Bot(token=bot_token)

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"🔄 *REFUND OTOMATIS*\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"🧾 Order ID: <code>{order_id}</code>\n"
            f"💰 Refund: Rp {amount:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"Waktu pembayaran telah habis.\n"
            f"Saldo Anda telah dikembalikan.\n"
            f"Silakan pesan ulang jika masih butuh.\n"
            f"━━━━━━━━━━━━━━━━━━━━━"
        )

        await bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode='HTML'
        )
    except Exception as e:
        print(f"⚠️ Gagal kirim notifikasi refund ke {user_id}: {e}")

def format_waktu(waktu_str: str) -> str:
    """
    Format waktu dari ISO ke format yang lebih rapi
    Contoh: 2026-08-28T17:57:12 → 28/08/2026 17:57
    """
    if not waktu_str or waktu_str == "Unknown":
        return "-"

    try:
        # ~ COBA PARSE ISO FORMAT
        dt = datetime.fromisoformat(waktu_str.replace('Z', '+00:00'))
        return dt.strftime("%d/%m/%Y %H:%M")
    except:
        # ~ JIKA GAGAL, COBA POTONG MANUAL
        if len(waktu_str) >= 16:
            # ~ HAPUS T DAN POTONG SAMPAI MENIT
            waktu_clean = waktu_str.replace('T', ' ')[:16]
            # ~ COBA BALIK FORMAT (YYYY-MM-DD → DD/MM/YYYY)
            parts = waktu_clean.split(' ')
            if len(parts) == 2:
                date_parts = parts[0].split('-')
                if len(date_parts) == 3:
                    return f"{date_parts[2]}/{date_parts[1]}/{date_parts[0]} {parts[1]}"
            return waktu_clean
        return waktu_str

# ==================== FUNGSI PENCARIAN LAYANAN ====================

def cari_layanan(services_data: list, keyword: str) -> list:
    """
    Cari layanan berdasarkan keyword dari HURUF DEPAN (case insensitive)
    Contoh: keyword 'w' → hanya layanan yang dimulai huruf 'w'
    """
    if not keyword or not services_data:
        return services_data

    keyword_lower = keyword.lower().strip()
    hasil = []

    for svc in services_data:
        name = svc.get("service_name", "").lower()
        code = str(svc.get("service_code", "")).lower()

        # ~ HANYA COCOK DARI HURUF DEPAN (prefix)
        if name.startswith(keyword_lower) or code.startswith(keyword_lower):
            hasil.append(svc)

    return hasil

# ==================== FILE FAVORIT OTP ====================
FAVORIT_OTP_FILE = "/root/data-ppob/favorit_otp.json"

def load_favorit_otp() -> Dict:
    """Load daftar favorit OTP per user"""
    if not os.path.exists(FAVORIT_OTP_FILE):
        return {}
    try:
        with open(FAVORIT_OTP_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_favorit_otp(data: Dict) -> None:
    """Simpan daftar favorit OTP"""
    with open(FAVORIT_OTP_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def get_user_favorit_otp(user_id: int) -> list:
    """Ambil daftar favorit OTP user"""
    data = load_favorit_otp()
    uid = str(user_id)
    return data.get(uid, [])

def add_user_favorit_otp(user_id: int, service_code: str, service_name: str) -> bool:
    """Tambah layanan ke favorit OTP user"""
    data = load_favorit_otp()
    uid = str(user_id)
    if uid not in data:
        data[uid] = []

    # ~ CEK APAKAH SUDAH ADA
    for item in data[uid]:
        if item.get("code") == service_code:
            return False

    data[uid].append({
        "code": service_code,
        "name": service_name,
        "added_at": datetime.now().isoformat()
    })
    save_favorit_otp(data)
    return True

def remove_user_favorit_otp(user_id: int, service_code: str) -> bool:
    """Hapus layanan dari favorit OTP user"""
    data = load_favorit_otp()
    uid = str(user_id)
    if uid not in data:
        return False

    for idx, item in enumerate(data[uid]):
        if item.get("code") == service_code:
            data[uid].pop(idx)
            save_favorit_otp(data)
            return True
    return False

def is_user_favorit_otp(user_id: int, service_code: str) -> bool:
    """Cek apakah layanan sudah di favorit"""
    data = load_favorit_otp()
    uid = str(user_id)
    if uid not in data:
        return False
    for item in data[uid]:
        if item.get("code") == service_code:
            return True
    return False

# ==================== VPN CONFIG ====================
# ==================== VNSTAT CONFIG ====================
VNSTAT_REPORT_HOUR = 23      # Jam kirim laporan (06:00 WIB)
VNSTAT_REPORT_MINUTE = 58     # Menit
VNSTAT_TIMEOUT = 30          # Timeout SSH ke server tunneling
VPN_DATA_FILE = "/root/data-ppob/vpn_accounts.json"

# Harga per protokol (per 30 hari)
VPN_PRICES = {
    "vmess": 8640,
    "vless": 8640,
    "trojan": 8640,
    "ssh": 8640
}

# ==================== VPN CONFIG ====================
# Script path di server (CREATE)
VPN_SCRIPTS = {
    "vmess": "/etc/conf/api-vm.sh",
    "vless": "/etc/conf/api-vl.sh",
    "trojan": "/etc/conf/api-trj.sh",
    "ssh": "/etc/conf/api-ssh.sh"
}

# Script path di server (RENEW)
VPN_RENEW_SCRIPTS = {
    "vmess": "/etc/conf/api-renewvm.sh",
    "vless": "/etc/conf/api-renewvl.sh",
    "trojan": "/etc/conf/api-renewtrj.sh",
    "ssh": "/etc/conf/api-renewssh.sh"
}

# Nama display
VPN_NAMES = {
    "vmess": "VMESS",
    "vless": "VLESS",
    "trojan": "TROJAN",
    "ssh": "SSH"
}

MAX_TRIAL_PER_DAY = 4           # Maksimal trial per hari (semua protokol)
MAX_TRIAL_PER_PROTOCOL = 4      # Maksimal trial per protokol per hari
RESET_HOUR = 0                  # Jam reset (0 = 00:00 WIB)
RESET_MINUTE = 0                # Menit reset
AUTO_RENEW_CHECK_INTERVAL = 3600 
AUTO_RENEW_MIN_DAYS = 1
AUTO_RENEW_MAX_DAYS = 90
WAITING_AUTO_RENEW_CUSTOM = 130

BANDWIDTH_REPORT_HOUR = 23         # Jam laporan (23:xx)
BANDWIDTH_REPORT_MINUTE = 58       # Menit laporan
BANDWIDTH_TIMEZONE = "Asia/Jakarta"  # WIB
BANDWIDTH_TIMEOUT = 30             # Timeout SSH ke server tunneling (detik)

# ==================== VPN CONFIG ====================
# Timeout untuk SSH (detik)
SSH_TIMEOUT_CREATE = 60
SSH_TIMEOUT_RENEW = 120

# ==================== TRIAL CONFIG ====================
TRIAL_LIMIT_PER_DAY = 1  # Maksimal trial per hari
TRIAL_RESET_HOUR = 0     # Jam reset (0 = tengah malam)

# Durasi yang tersedia (hari)
VPN_DURATIONS = [7, 15, 30]
VPN_DEFAULT_DURATION = 30
VPN_QUOTA = 350  # GB
VPN_IP_LIMIT = 1
TRIAL_HOURS = 1
VPN_MIN_DAYS = 1
VPN_MAX_DAYS = 99

# ==================== RECOVERY CONFIG ====================
RECOVERY_PRICE_PER_DAY = 288  # Harga per hari recovery
RECOVERY_STATES = {
    "WAITING_USERNAME": 300,
    "WAITING_DURATION": 301,
    "WAITING_CONFIRM": 302
}

# ==================== TRIAL CONFIG ====================
TRIAL_DURATION_HOURS = 1  # 1 jam
TRIAL_LIMIT_PER_DAY = 3
TRIAL_RESET_HOUR = 0
TRIAL_LOG_FILE = "/root/data-ppob/trial_log.json"

# ==================== EXPIRED NOTIFICATION CONFIG ====================
EXPIRED_NOTIFY_DAYS = 1  # Kirim notifikasi 1 hari sebelum expired
EXPIRED_CHECK_INTERVAL = 3600  # Cek setiap 1 jam (3600 detik)
EXPIRED_NOTIFY_FILE = "/root/data-ppob/expired_notified.json"

# ==================== EXPIRED CONFIG ====================
EXPIRED_NOTIFY_DAYS = 1  # Kirim notifikasi 1 hari sebelum expired
EXPIRED_GRACE_DAYS = 1   # Masa tenggang 7 hari setelah expired sebelum dihapus
EXPIRED_CHECK_INTERVAL = 3600  # Cek setiap 1 jam
EXPIRED_NOTIFY_FILE = "/root/data-ppob/expired_notified.json"

WAITING_RECOVERY_USERNAME, WAITING_RECOVERY_DURATION, WAITING_RECOVERY_CONFIRM = range(300, 303)

# States untuk Conversation
VPN_SELECT_DURATION, VPN_INPUT_USERNAME, VPN_CONFIRM = range(200, 203)

# ==================== LOAD REMOTE CONFIG ====================
def load_remote_config() -> Dict:
    """Load konfigurasi server remote"""
    if not os.path.exists(REMOTE_CONFIG_FILE):
        default = {
            "server": {
                "domain": "",
                "port": 22,
                "username": "",
                "password": "",
                "script_path": "/etc/conf/api-vm.sh"
            }
        }
        with open(REMOTE_CONFIG_FILE, 'w') as f:
            json.dump(default, f, indent=2)
        return default
    try:
        with open(REMOTE_CONFIG_FILE, 'r') as f:
            return json.load(f)
    except:
        return {"server": {"domain": "", "port": 22, "username": "", "password": "", "script_path": "/etc/conf/api-vm.sh"}}

# ==================== DATABASE VPN ====================
def load_vpn_accounts() -> Dict:
    """Load semua akun VPN"""
    if not os.path.exists(VPN_DATA_FILE):
        return {}
    try:
        with open(VPN_DATA_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_vpn_accounts(data: Dict) -> None:
    """Simpan akun VPN"""
    with open(VPN_DATA_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def get_user_vpn_accounts(user_id: int) -> list:
    """Ambil semua akun VPN milik user"""
    data = load_vpn_accounts()
    uid = str(user_id)
    return data.get(uid, [])

def add_vpn_account(user_id: int, account_data: dict) -> bool:
    """Tambah akun VPN baru"""
    data = load_vpn_accounts()
    uid = str(user_id)
    if uid not in data:
        data[uid] = []
    account_data["id"] = f"VPN_{int(time.time())}_{user_id}"
    account_data["created_at"] = datetime.now().isoformat()
    data[uid].append(account_data)
    save_vpn_accounts(data)
    return True

def get_vpn_account(user_id: int, account_id: str) -> Optional[dict]:
    """Ambil detail akun VPN berdasarkan ID"""
    for acc in get_user_vpn_accounts(user_id):
        if acc.get("id") == account_id:
            return acc
    return None

def update_vpn_account(user_id: int, account_id: str, new_data: dict) -> bool:
    """Update data akun VPN"""
    data = load_vpn_accounts()
    uid = str(user_id)
    for idx, acc in enumerate(data.get(uid, [])):
        if acc.get("id") == account_id:
            data[uid][idx].update(new_data)
            save_vpn_accounts(data)
            return True
    return False

# ==================== AUTO RENEW FUNCTIONS ====================

def get_auto_renew_price(protocol: str, days: int) -> int:
    """Hitung harga auto renew = harga per hari * days"""
    price_per_day = VPN_PRICES.get(protocol, 10000) // 30
    return price_per_day * days


def calculate_next_renew_date(expired_at: str) -> Optional[str]:
    """Hitung H-1 expired = kapan auto renew dijalankan"""
    try:
        try:
            expired_dt = datetime.strptime(expired_at, "%Y-%m-%d")
        except ValueError:
            try:
                expired_dt = datetime.strptime(expired_at, "%d %b %Y")
            except ValueError:
                expired_dt = datetime.fromisoformat(expired_at.replace('Z', '+00:00'))
        
        renew_dt = expired_dt - timedelta(days=1)
        return renew_dt.strftime("%Y-%m-%d")
    except Exception as e:
        print(f"⚠️ Error calculate_next_renew: {e}")
        return None


def days_until_renew(renew_date: str) -> int:
    """Hitung sisa hari sampai renew (0 = hari ini, negatif = sudah lewat)"""
    try:
        renew_dt = datetime.strptime(renew_date, "%Y-%m-%d").date()
        today = datetime.now().date()
        return (renew_dt - today).days
    except:
        return 999


def update_auto_renew_data(user_id: int, account_id: str, data: dict) -> bool:
    """Update field auto_renew di akun"""
    try:
        accounts = load_vpn_accounts()
        uid = str(user_id)
        
        for idx, acc in enumerate(accounts.get(uid, [])):
            if acc.get("id") == account_id:
                if "auto_renew" not in accounts[uid][idx]:
                    accounts[uid][idx]["auto_renew"] = {}
                accounts[uid][idx]["auto_renew"].update(data)
                save_vpn_accounts(accounts)
                return True
        return False
    except Exception as e:
        print(f"❌ Error update_auto_renew_data: {e}")
        return False


def enable_auto_renew(user_id: int, account_id: str, days: int) -> Tuple[bool, str]:
    """Aktifkan auto renew untuk akun"""
    try:
        if days < AUTO_RENEW_MIN_DAYS or days > AUTO_RENEW_MAX_DAYS:
            return False, f"Durasi harus {AUTO_RENEW_MIN_DAYS}-{AUTO_RENEW_MAX_DAYS} hari"
        
        account = get_vpn_account(user_id, account_id)
        if not account:
            return False, "Akun tidak ditemukan"
        
        if account.get("status") != "active":
            return False, "Akun tidak aktif"
        
        expired_at = account.get("expired_at", "")
        next_renew = calculate_next_renew_date(expired_at)
        
        if not next_renew:
            return False, "Gagal menghitung tanggal renew"
        
        data = {
            "enabled": True,
            "days": days,
            "next_renew_at": next_renew,
            "failed_attempts": 0,
            "activated_at": datetime.now().isoformat()
        }
        
        if update_auto_renew_data(user_id, account_id, data):
            return True, f"Auto renew aktif: {days} hari"
        return False, "Gagal menyimpan"
    except Exception as e:
        return False, str(e)


def disable_auto_renew(user_id: int, account_id: str) -> Tuple[bool, str]:
    """Nonaktifkan auto renew"""
    try:
        data = {
            "enabled": False,
            "disabled_at": datetime.now().isoformat()
        }
        if update_auto_renew_data(user_id, account_id, data):
            return True, "Auto renew dinonaktifkan"
        return False, "Gagal menyimpan"
    except Exception as e:
        return False, str(e)

TRIAL_LOG_FILE = "/root/data-ppob/trial_log.json"

def load_trial_log() -> Dict:
    """Load log trial user"""
    if not os.path.exists(TRIAL_LOG_FILE):
        return {}
    try:
        with open(TRIAL_LOG_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_trial_log(data: Dict) -> None:
    """Simpan log trial user"""
    with open(TRIAL_LOG_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def get_user_trial_today(user_id: int) -> int:
    """
    Hitung jumlah trial user hari ini
    Returns: int (jumlah trial hari ini)
    """
    data = load_trial_log()
    uid = str(user_id)
    today = datetime.now().strftime("%Y-%m-%d")
    
    if uid not in data:
        return 0
    
    return data[uid].get(today, 0)

def increment_user_trial(user_id: int) -> int:
    """
    Tambah 1 trial user hari ini
    Returns: int (jumlah trial setelah ditambah)
    """
    data = load_trial_log()
    uid = str(user_id)
    today = datetime.now().strftime("%Y-%m-%d")
    
    if uid not in data:
        data[uid] = {}
    
    current = data[uid].get(today, 0)
    data[uid][today] = current + 1
    
    save_trial_log(data)
    return data[uid][today]

def reset_trial_log() -> None:
    """Hapus log trial yang lebih dari 7 hari (opsional)"""
    data = load_trial_log()
    today = datetime.now()
    seven_days_ago = (today - timedelta(days=7)).strftime("%Y-%m-%d")
    
    for uid in list(data.keys()):
        for date_str in list(data[uid].keys()):
            if date_str < seven_days_ago:
                del data[uid][date_str]
        if not data[uid]:
            del data[uid]
    
    save_trial_log(data)

# ==================== SSH REMOTE EXECUTOR ====================
import subprocess
import asyncio

async def run_remote_command(command: str, timeout: int = 120) -> Dict:
    """
    Eksekusi command di server remote via sshpass dengan support ssh-rsa
    timeout: 120 detik (2 menit) untuk proses renew yang lebih lama
    """
    config = load_remote_config()
    server = config.get("server", {})

    domain = server.get("domain", "")
    port = server.get("port", 22)
    username = server.get("username", "")
    password = server.get("password", "")

    if not domain or not username or not password:
        return {
            "success": False,
            "error": "❌ Konfigurasi remote server belum lengkap!\nSilakan isi remote-server.json"
        }

    # SSH OPTIONS (support ssh-rsa)
    ssh_opts = (
        "-o HostKeyAlgorithms=+ssh-rsa "
        "-o StrictHostKeyChecking=no "
        "-o UserKnownHostsFile=/dev/null "
        "-o LogLevel=ERROR "
        "-o ConnectTimeout=30 "
        "-o ServerAliveInterval=10 "
        "-o ServerAliveCountMax=3"
    )

    # BUILD SSH COMMAND
    ssh_cmd = (
        f"sshpass -p '{password}' "
        f"ssh {ssh_opts} "
        f"-p {port} "
        f"{username}@{domain} "
        f"'{command}'"
    )

    print(f"🔍 Executing: {command[:80]}...")
    print(f"⏳ Timeout: {timeout} detik")

    try:
        process = await asyncio.create_subprocess_shell(
            ssh_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            shell=True
        )

        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)

        output = stdout.decode('utf-8', errors='ignore').strip()
        error = stderr.decode('utf-8', errors='ignore').strip()

        print(f"📡 Return code: {process.returncode}")
        print(f"📡 Output length: {len(output)}")

        if process.returncode != 0:
            return {
                "success": False,
                "output": output,
                "error": error or f"Exit code: {process.returncode}"
            }

        if error and any(kw in error.lower() for kw in ['error', 'fail', 'not found', 'permission denied']):
            return {"success": False, "output": output, "error": error}

        return {"success": True, "output": output, "error": error}

    except asyncio.TimeoutError:
        return {"success": False, "error": f"❌ Timeout! Server tidak merespon setelah {timeout} detik."}
    except FileNotFoundError:
        return {"success": False, "error": "❌ sshpass tidak terinstall!\nInstall: apt-get install sshpass -y"}
    except Exception as e:
        return {"success": False, "error": f"❌ Error: {str(e)}"}

import random
import string

async def create_vpn_remote(protocol: str, username: str, days: int, quota: int, ip_limit: int = 1, password: str = None, mode: str = "create") -> Dict:
    """
    Panggil script VPN di server remote
    protocol: vmess, vless, trojan, ssh
    mode: create, renew
    """
    config = load_remote_config()
    script_path = config.get("server", {}).get("script_path", "")

    if mode == "renew":
        # ~ PAKAI SCRIPT RENEW (SEKARANG PAKAI ARGUMEN)
        script_path = VPN_RENEW_SCRIPTS.get(protocol)
        timeout = 180

        # ~ SEMUA PROTOKOL RENEW PAKAI ARGUMEN
        # Format: username days quota iplimit
        command = f"bash {script_path} {username} {days} {quota} {ip_limit} 2>&1"

    else:
        # CREATE
        if not script_path or script_path == "/etc/conf/api-vm.sh":
            script_path = VPN_SCRIPTS.get(protocol, f"/etc/conf/api-{protocol}.sh")
        timeout = 60

        if protocol == "ssh":
            if not password:
                password = generate_ssh_password()
            command = f"bash {script_path} {username} {password} {quota} {ip_limit} {days} 2>&1"
        else:
            command = f"bash {script_path} {username} {days} {quota} {ip_limit} 2>&1"

    print(f"🔍 Mode: {mode}, Timeout: {timeout}s")
    print(f"🔍 Command: {command[:100]}...")

    result = await run_remote_command(command, timeout=timeout)

    return result

def generate_ssh_password(length: int = 8) -> str:
    """
    Generate password SSH: 6 huruf kecil + 2 angka
    Contoh: abcdef12
    """
    # 6 huruf kecil
    letters = ''.join(random.choices(string.ascii_lowercase, k=6))
    # 2 angka
    digits = ''.join(random.choices(string.digits, k=2))
    # Gabung dan shuffle
    password = letters + digits
    # Shuffle biar acak (angka bisa di depan/tengah/belakang)
    password_list = list(password)
    random.shuffle(password_list)
    return ''.join(password_list)

def generate_trial_username(protocol: str) -> str:
    """
    Generate username trial dengan format:
    trial_{protocol}_{random 6 karakter (huruf+angka)}
    Contoh: trial_vmess_a1b2c3
    """
    import random
    import string
    
    # ~ GENERATE 6 KARAKTER RANDOM (HURUF KECIL + ANGKA)
    random_chars = ''.join(random.choices(string.ascii_lowercase + string.digits, k=6))
    
    # ~ BUAT USERNAME
    username = f"trial_{protocol}_{random_chars}"
    
    return username

def generate_custom_username(protocol: str) -> str:
    """
    Generate username AUTO dengan format:
    {protocol}_{random_digits}
    Contoh: vmess_1234, vless_5678
    """
    import random
    import string
    
    # 🔥 GENERATE 4 DIGIT ANGKA RANDOM
    random_digits = ''.join(random.choices(string.digits, k=6))
    
    # 🔥 BUAT USERNAME
    username = f"{protocol}_{random_digits}"
    
    return username

def is_username_used(username: str) -> bool:
    """Cek apakah username sudah dipakai"""
    all_accounts = load_vpn_accounts()
    for uid, acc_list in all_accounts.items():
        for acc in acc_list:
            if acc.get("username") == username:
                return True
    return False

def load_expired_notified() -> Dict:
    """Load daftar user yang sudah mendapat notifikasi expired"""
    if not os.path.exists(EXPIRED_NOTIFY_FILE):
        return {}
    try:
        with open(EXPIRED_NOTIFY_FILE, 'r') as f:
            return json.load(f)
    except:
        return {}

def save_expired_notified(data: Dict) -> None:
    """Simpan daftar user yang sudah mendapat notifikasi expired"""
    with open(EXPIRED_NOTIFY_FILE, 'w') as f:
        json.dump(data, f, indent=2)

def mark_expired_notified(user_id: int, account_id: str, notification_type: str) -> None:
    """
    Tandai user sudah mendapat notifikasi expired
    notification_type: 'warning' (1 hari sebelum) atau 'expired' (hari expired)
    """
    data = load_expired_notified()
    uid = str(user_id)
    if uid not in data:
        data[uid] = {}
    if account_id not in data[uid]:
        data[uid][account_id] = []
    if notification_type not in data[uid][account_id]:
        data[uid][account_id].append(notification_type)
    save_expired_notified(data)

def is_expired_notified(user_id: int, account_id: str, notification_type: str) -> bool:
    """Cek apakah user sudah mendapat notifikasi expired tertentu"""
    data = load_expired_notified()
    uid = str(user_id)
    if uid not in data:
        return False
    if account_id not in data[uid]:
        return False
    return notification_type in data[uid][account_id]

TRIAL_HISTORY_FILE = "/root/data-ppob/trial_history.json"
TRIAL_DURATION_HOURS = 1
WIB = pytz.timezone('Asia/Jakarta')

def load_trial_history():
    """Load history trial dari file"""
    try:
        if os.path.exists(TRIAL_HISTORY_FILE):
            with open(TRIAL_HISTORY_FILE, 'r') as f:
                return json.load(f)
    except:
        pass
    return {}

def save_trial_history(history=None):
    """Save history trial ke file"""
    global trial_history
    try:
        if history is None:
            history = trial_history
        with open(TRIAL_HISTORY_FILE, 'w') as f:
            json.dump(history, f, indent=2)
        print("✅ Trial history saved")
    except Exception as e:
        print(f"❌ Gagal save trial history: {e}")

# Initialize trial history
trial_history = load_trial_history()

# ============================================================
# 🔥 FUNGSI UNTUK RESET TRIAL
# ============================================================

# ==================== DAILY TRIAL RESET (V2 - EFFICIENT) ====================
RESET_LOG_FILE = "/root/data-ppob/last_trial_reset.json"

def reset_daily_trials():
    """
    Reset semua trial user setiap jam 00:00 WIB.
    GUARD: Cegah reset 2x di tanggal yang sama (anti-spam).
    """
    global trial_history

    today = datetime.now(WIB).strftime("%Y-%m-%d")

    # ~ CEK: sudah reset hari ini belum?
    try:
        if os.path.exists(RESET_LOG_FILE):
            with open(RESET_LOG_FILE, 'r') as f:
                log_data = json.load(f)
            if log_data.get("last_reset_date") == today:
                return  # Skip, sudah reset hari ini
    except:
        pass

    # ~ RESET HISTORY TRIAL
    trial_history = {}
    save_trial_history()

    # ~ SIMPAN TANGGAL RESET
    try:
        with open(RESET_LOG_FILE, 'w') as f:
            json.dump({"last_reset_date": today}, f)
    except:
        pass

    now = datetime.now(WIB)
    print(f"🔄 RESET TRIAL HARIAN: {now.strftime('%d %b %Y %H:%M:%S')} WIB")

    return f"Reset {now.strftime('%Y-%m-%d')}"

async def daily_trial_reset_job(context: ContextTypes.DEFAULT_TYPE):
    """JobQueue callback: Reset trial harian jam 00:00 WIB."""
    try:
        reset_daily_trials()
    except Exception as e:
        print(f"❌ Error daily_trial_reset_job: {e}")


def schedule_daily_reset_jobqueue(app):
    """
    Daftarkan daily reset ke JobQueue.
    Dipanggil sekali di main() setelah app dibuild.
    """
    wib_tz = pytz.timezone("Asia/Jakarta")
    now_wib = datetime.now(wib_tz)

    # Hitung next 00:00 WIB
    tomorrow_wib = now_wib + timedelta(days=1)
    next_reset = tomorrow_wib.replace(hour=0, minute=0, second=0, microsecond=0)

    wait_seconds = (next_reset - now_wib).total_seconds()

    print(f"⏰ Trial reset dijadwalkan: {next_reset.strftime('%Y-%m-%d %H:%M:%S')} WIB")
    print(f"⏳ First run in {wait_seconds/3600:.2f} hours")

    # Run pertama (besok jam 00:00)
    app.job_queue.run_once(
        daily_trial_reset_job,
        when=wait_seconds,
        name="daily_trial_reset_first"
    )

    # Run berulang tiap 24 jam
    app.job_queue.run_repeating(
        daily_trial_reset_job,
        interval=86400,
        first=wait_seconds + 86400,
        name="daily_trial_reset_repeating"
    )

async def check_expired_accounts_loop(context: ContextTypes.DEFAULT_TYPE):
    """
    Loop untuk mengecek akun yang:
    1. Mau expired (kirim warning)
    2. Sudah expired (update status + notifikasi)
    3. Melewati grace period (auto delete dari server)
    Berjalan setiap 1 jam

    FIX: Guard notif "expired" tidak lagi skip seluruh blok.
    Sekarang hanya skip notif expired, tapi tetap lanjut ke logika delete.
    """
    try:
        print("🔄 Running check expired accounts loop...")

        all_accounts = load_vpn_accounts()
        current_time = datetime.now()

        warning_count = 0
        expired_count = 0
        deleted_count = 0
        failed_count = 0

        for uid, accounts in all_accounts.items():
            user_id = int(uid)

            for acc in accounts:
                try:
                    # 🔥 SKIP akun trial (sudah ditangani auto_delete_trial_loop)
                    if acc.get("type") == "trial":
                        continue

                    # 🔥 SKIP akun yang sudah dihapus
                    if acc.get("status") == "deleted":
                        continue

                    account_id = acc.get("id")
                    protocol = acc.get("protocol", "unknown")
                    protocol_name = VPN_NAMES.get(protocol, protocol.upper())
                    username = acc.get("username", "Unknown")

                    expired_at = acc.get("expired_at")
                    if not expired_at:
                        continue

                    # ============================================================
                    # 🔥 PARSE TANGGAL EXPIRED (MULTI FORMAT)
                    # ============================================================
                    try:
                        expired_dt = datetime.strptime(expired_at, "%Y-%m-%d")
                    except ValueError:
                        try:
                            expired_dt = datetime.strptime(expired_at, "%d %b %Y")
                        except ValueError:
                            try:
                                expired_dt = datetime.fromisoformat(
                                    expired_at.replace('Z', '+00:00')
                                )
                            except Exception:
                                print(f"⚠️ Gagal parse tanggal: {expired_at} untuk akun {account_id}")
                                continue

                    days_left = (expired_dt - current_time).days
                    days_after_expired = (current_time - expired_dt).days

                    # ============================================================
                    # 🔥 1. WARNING 1 HARI SEBELUM EXPIRED
                    # ============================================================
                    if 0 <= days_left <= EXPIRED_NOTIFY_DAYS:
                        if not is_expired_notified(user_id, account_id, "warning"):
                            await send_expired_warning(
                                context.bot, user_id, protocol_name,
                                username, expired_at, days_left
                            )
                            mark_expired_notified(user_id, account_id, "warning")
                            warning_count += 1
                        continue  # belum expired, lanjut ke akun berikutnya

                    # ============================================================
                    # 🔥 2. SUDAH EXPIRED → UPDATE STATUS + NOTIFIKASI
                    # ============================================================
                    if days_left < 0:

                        # 2a. Update status → expired (HANYA sekali, saat masih active)
                        if acc.get("status") == "active":
                            update_vpn_account(user_id, account_id, {
                                "status": "expired",
                                "expired_since": current_time.isoformat()
                            })

                            # Kirim notif expired HANYA SEKALI
                            if not is_expired_notified(user_id, account_id, "expired"):
                                await send_expired_notification(
                                    context.bot, user_id, protocol_name,
                                    username, expired_at
                                )
                                mark_expired_notified(user_id, account_id, "expired")
                                expired_count += 1

                        # ========================================================
                        # 🔥 3. CEK GRACE PERIOD → AUTO DELETE
                        # 🔥 FIX: Guard HANYA cek notif "deleted", bukan "expired"!
                        # ========================================================
                        if days_after_expired >= EXPIRED_GRACE_DAYS:

                            # Skip HANYA jika sudah pernah di-delete
                            if is_expired_notified(user_id, account_id, "deleted"):
                                continue

                            print(
                                f"🗑️ Auto-deleting: {username} ({protocol}) "
                                f"- {days_after_expired} hari setelah expired"
                            )

                            delete_result = await delete_trial_account_on_server(
                                protocol, username
                            )

                            if delete_result.get("success"):
                                # Update status → deleted
                                update_vpn_account(user_id, account_id, {
                                    "status": "deleted",
                                    "deleted_at": current_time.isoformat(),
                                    "deleted_reason": (
                                        f"Expired {days_after_expired} days ago "
                                        f"(grace period exceeded)"
                                    )
                                })
                                mark_expired_notified(user_id, account_id, "deleted")
                                deleted_count += 1

                                print(f"✅ Berhasil hapus {username} dari server")

                                # Kirim notif ke user
                                try:
                                    await context.bot.send_message(
                                        chat_id=user_id,
                                        text=(
                                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                                            f"  🗑️ AKUN DIHAPUS PERMANEN\n"
                                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                                            f"📌 Akun {protocol_name} Anda telah dihapus permanen.\n"
                                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                                            f"👤 Username : {username}\n"
                                            f"📅 Expired  : {expired_at}\n"
                                            f"📅 Dihapus  : {current_time.strftime('%d %b %Y')}\n"
                                            f"📊 Alasan   : {days_after_expired} hari setelah expired\n"
                                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                                            f"Silakan buat akun baru untuk melanjutkan.\n"
                                            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
                                        ),
                                        parse_mode=None
                                    )
                                except Exception as e:
                                    print(f"⚠️ Gagal kirim notif delete ke {user_id}: {e}")

                                # Log ke channel
                                log_text = (
                                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                                    f"🗑️ PAID ACCOUNT AUTO-DELETED\n"
                                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                                    f"📌 Protokol : {protocol_name}\n"
                                    f"👤 Username : {username}\n"
                                    f"👤 User ID  : {user_id}\n"
                                    f"📅 Expired  : {expired_at}\n"
                                    f"📅 Dihapus  : {current_time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                                    f"📊 Alasan   : {days_after_expired} hari setelah expired\n"
                                    f"━━━━━━━━━━━━━━━━━━━━━━━━━"
                                )

                            else:
                                # Gagal delete → catat error untuk retry loop berikutnya
                                error_msg = delete_result.get("error", "Unknown error")
                                print(f"❌ Gagal delete {username}: {error_msg}")
                                failed_count += 1

                                update_vpn_account(user_id, account_id, {
                                    "last_delete_error": error_msg[:200],
                                    "last_delete_attempt": current_time.isoformat()
                                })

                except Exception as e:
                    print(f"⚠️ Error processing account {acc.get('id', '?')}: {e}")
                    continue

        # ============================================================
        # 🔥 SUMMARY LOG
        # ============================================================
        if warning_count or expired_count or deleted_count or failed_count:
            print(
                f"✅ Expired summary: "
                f"{warning_count} warnings, "
                f"{expired_count} expired, "
                f"{deleted_count} deleted, "
                f"{failed_count} failed"
            )

    except Exception as e:
        print(f"❌ Error di check_expired_accounts_loop: {e}")
        import traceback
        traceback.print_exc()

async def send_expired_warning(bot, user_id: int, protocol: str, username: str, expired_at: str, days_left: int):
    """
    Kirim notifikasi peringatan 1 hari sebelum expired (TIDAK ke channel)
    """
    try:
        # Format expired date
        try:
            expired_dt = parser.parse(expired_at)
            expired_formatted = expired_dt.strftime("%d %b %Y")
        except:
            expired_formatted = expired_at
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━n"
            f"⚠️ PERINGATAN EXPIRED\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"Akun {protocol} Anda mendekati expired!\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Username : {username}\n"
            f"📅 Expired  : {expired_formatted}\n"
            f"⏳ Sisa     : {days_left} hari lagi\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"Perpanjang supaya akun tidak dihapus\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )
        
        keyboard = [
            [InlineKeyboardButton("🔄 Perpanjang Sekarang", callback_data=f"vpn_menu_{protocol.lower()}")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
        ]
        
        await bot.send_message(
            chat_id=user_id,
            text=text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
        print(f"📧 Expired warning sent to user {user_id} for {username}")
        
    except Exception as e:
        print(f"⚠️ Gagal kirim expired warning ke {user_id}: {e}")

async def send_expired_notification(bot, user_id: int, protocol: str, username: str, expired_at: str):
    """
    Kirim notifikasi akun sudah expired (TIDAK ke channel)
    FIX: Hanya dipanggil jika belum pernah dinotifikasi (dikontrol caller)
    """
    try:
        # Format expired date
        try:
            expired_dt = parser.parse(expired_at)
            expired_formatted = expired_dt.strftime("%d %b %Y")
        except:
            expired_formatted = expired_at
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"⛔ AKUN TELAH EXPIRED\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"🌐 Protocol : {protocol}\n"
            f"👤 Username : {username}\n"
            f"📅 Expired  : {expired_formatted}\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"Akun Anda sudah tidak aktif\n"
            f"Silakan buat akun baru\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )
        
        keyboard = [
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
        ]
        
        await bot.send_message(
            chat_id=user_id,
            text=text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
        print(f"📧 Expired notification sent to user {user_id} for {username}")
        
    except Exception as e:
        print(f"⚠️ Gagal kirim expired notification ke {user_id}: {e}")

async def check_account_status_on_server(protocol: str, username: str) -> Dict:
    """
    Cek status akun di server tunneling
    Returns: {"exists": bool, "expired": str, "status": str}
    """
    try:
        if protocol == "ssh":
            # Cek user SSH
            cmd = f"id {username} 2>/dev/null && echo 'EXISTS' || echo 'NOT_FOUND'"
            result = await run_remote_command(cmd, timeout=30)
            if "EXISTS" in result.get("output", ""):
                # Cek expired SSH
                cmd2 = f"chage -l {username} | grep 'Account expires' | cut -d: -f2"
                result2 = await run_remote_command(cmd2, timeout=30)
                expired = result2.get("output", "").strip()
                return {"exists": True, "expired": expired, "status": "active"}
            return {"exists": False, "expired": None, "status": "not_found"}
        
        else:
            # VMESS/VLESS/TROJAN: cek di config xray
            cmd = f"grep -wE '^### {username}' /etc/xray/config.json | cut -d ' ' -f 3 | sort | uniq"
            result = await run_remote_command(cmd, timeout=30)
            expired = result.get("output", "").strip()
            
            if expired:
                return {"exists": True, "expired": expired, "status": "active"}
            else:
                return {"exists": False, "expired": None, "status": "not_found"}
            
    except Exception as e:
        print(f"❌ Error check status: {e}")
        return {"exists": False, "expired": None, "status": "error", "error": str(e)}

async def recover_account_on_server(protocol: str, username: str, days: int, quota: int = 350, ip_limit: int = 1) -> Dict:
    """
    Recovery akun di server (perpanjang tanpa ganti username/password/config)
    """
    try:
        # ~ PAKAI SCRIPT RENEW YANG SUDAH ADA
        script_path = VPN_RENEW_SCRIPTS.get(protocol)
        
        if not script_path:
            return {"success": False, "error": f"Script renew untuk {protocol} tidak ditemukan"}
        
        # ~ RENEW PAKAI ARGUMEN (username days quota iplimit)
        command = f"bash {script_path} {username} {days} {quota} {ip_limit} 2>&1"
        
        print(f"🔍 Recovery command: {command}")
        
        result = await run_remote_command(command, timeout=180)
        return result
        
    except Exception as e:
        return {"success": False, "error": str(e)}


async def recovery_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu utama recovery akun"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔄 RECOVERY AKUN VPN\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🔍 Masukkan username akun yang ingin di-recovery:\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"-- Akun yang sudah EXPIRED/MATI\n"
            f"   akan dihidupkan kembali tanpa\n"
            f"   mengganti username/password/config.\n\n"
            f"💰 Biaya: Rp {RECOVERY_PRICE_PER_DAY:,.0f}/hari\n\n"
            f"Ketik *BATAL* untuk membatalkan."
        )
        
        await query.edit_message_text(
            text,
            parse_mode='Markdown'
        )
        return WAITING_RECOVERY_USERNAME
        
    except Exception as e:
        print(f"❌ Error di recovery_menu: {e}")
        return ConversationHandler.END

async def recovery_handle_username(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input username dan cari akun di database"""
    try:
        user_input = update.message.text.strip()
        
        if user_input.upper() == "BATAL":
            await update.message.reply_text("❌ Recovery dibatalkan.")
            return ConversationHandler.END
        
        if not user_input:
            await update.message.reply_text(
                "❌ Masukkan username yang valid!\n\n"
                "Ketik *BATAL* untuk membatalkan.",
                parse_mode='Markdown'
            )
            return WAITING_RECOVERY_USERNAME
        
        username = user_input
        user_id = update.effective_user.id
        
        # ~ CEK DI DATABASE BOT
        all_accounts = load_vpn_accounts()
        found_accounts = []
        
        for uid, acc_list in all_accounts.items():
            for acc in acc_list:
                if acc.get("username", "").lower() == username.lower():
                    found_accounts.append({
                        "user_id": uid,
                        "account": acc
                    })
        
        if not found_accounts:
            await update.message.reply_text(
                f"❌ Tidak ada akun dengan username `{username}`.\n\n"
                f"-- Pastikan username yang dimasukkan benar.\n"
                f"Ketik *BATAL* untuk membatalkan.",
                parse_mode='Markdown'
            )
            return WAITING_RECOVERY_USERNAME
        
        # ~ SIMPAN KE CONTEXT
        context.user_data['recovery_username'] = username
        context.user_data['recovery_accounts'] = found_accounts
        
        # ~ TAMPILKAN DAFTAR AKUN
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔍 HASIL PENCARIAN\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Username: `{username}`\n"
            f"📦 Ditemukan: {len(found_accounts)} akun\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Pilih akun yang ingin di-recovery:\n"
        )
        
        keyboard = []
        
        for idx, item in enumerate(found_accounts, 1):
            acc = item["account"]
            protocol = acc.get("protocol", "unknown").upper()
            status = acc.get("status", "unknown")
            expired = acc.get("expired_at", "Unknown")
            host = acc.get("host", "Unknown")
            
            status_icon = "🟢" if status == "active" else "🔴"
            
            text += (
                f"{idx:02d}. {protocol} {status_icon}\n"
                f"   📅 Exp: {expired}\n"
                f"   🌍 Host: {host}\n\n"
            )
            
            keyboard.append([
                InlineKeyboardButton(
                    f"🔄 Recovery {idx} ({protocol})",
                    callback_data=f"recovery_select_{idx}"
                )
            ])
        
        keyboard.append([
            InlineKeyboardButton("❌ Batal", callback_data="menu")
        ])
        
        await update.message.reply_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        return WAITING_RECOVERY_DURATION
        
    except Exception as e:
        print(f"❌ Error di recovery_handle_username: {e}")
        await update.message.reply_text(f"❌ Error: {str(e)[:200]}")
        return ConversationHandler.END

async def recovery_select_account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pilih akun yang akan di-recovery dan pilih durasi"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        idx = int(query.data.replace("recovery_select_", "")) - 1
        found_accounts = context.user_data.get('recovery_accounts', [])
        
        if idx < 0 or idx >= len(found_accounts):
            await query.edit_message_text("❌ Data tidak valid.")
            return
        
        selected = found_accounts[idx]
        context.user_data['recovery_selected'] = selected
        
        acc = selected["account"]
        protocol = acc.get("protocol", "unknown")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        username_db = acc.get("username", "Unknown")
        expired = acc.get("expired_at", "Unknown")
        account_id = acc.get("id")
        target_user_id = selected["user_id"]
        
        # ~ AMBIL USERNAME ASLI DARI REMOTE OUTPUT
        real_username = username_db
        remote_output = acc.get("remote_output", "")
        if remote_output:
            try:
                import json
                data = json.loads(remote_output)
                real_username = data.get("username", username_db)
                print(f"🔍 Username dari remote_output: {real_username}")
            except:
                pass
        
        # ~ CEK USER DI SERVER DENGAN REAL USERNAME
        status_msg = await query.edit_message_text(
            f"⏳ Mengecek keberadaan akun `{real_username}` di server..."
        )
        
        # ~ CEK DI CONFIG XRAY
        check_cmd = ""
        if protocol == "vmess":
            check_cmd = f"grep -wE '^### {real_username}' /etc/xray/config.json | cut -d ' ' -f 3 | sort | uniq"
        elif protocol == "vless":
            check_cmd = f"grep -wE '^#& {real_username}' /etc/xray/config.json | cut -d ' ' -f 3 | sort | uniq"
        elif protocol == "trojan":
            check_cmd = f"grep -wE '^#! {real_username}' /etc/xray/config.json | cut -d ' ' -f 3 | sort | uniq"
        elif protocol == "ssh":
            check_cmd = f"id {real_username} 2>/dev/null && echo 'EXISTS' || echo 'NOT_FOUND'"
        else:
            await status_msg.edit_text("❌ Protokol tidak dikenal.")
            return
        
        result = await run_remote_command(check_cmd, timeout=30)
        output = result.get("output", "").strip()
        
        # ~ CEK APAKAH USER ADA
        if not output or "NOT_FOUND" in output or "no such user" in output.lower():
            await status_msg.edit_text(
                f"❌ Akun `{real_username}` tidak ditemukan di server!\n\n"
                f"-- Silakan buat akun baru melalui menu Create.\n"
                f"User yang tersedia:\n"
                f"• VMESS: josjis, nice, yhshshs, adminku\n"
                f"• VLESS: dekkkk, askkk, adminku\n"
                f"• TROJAN: josss"
            )
            return
        
        # ~ SIMPAN DATA DENGAN REAL USERNAME
        context.user_data['recovery_protocol'] = protocol
        context.user_data['recovery_username'] = real_username
        context.user_data['recovery_user_id'] = target_user_id
        context.user_data['recovery_account_id'] = account_id
        
        price_per_day = RECOVERY_PRICE_PER_DAY
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔄 RECOVERY {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Username: `{real_username}`\n"
            f"📅 Expired: {expired}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📅 Pilih durasi recovery:\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🟢 7 hari  → Rp {price_per_day * 7:,.0f}\n"
            f"  🟢 15 hari → Rp {price_per_day * 15:,.0f}\n"
            f"  🟢 30 hari → Rp {price_per_day * 30:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"-- Harga: Rp {price_per_day:,.0f}/hari\n\n"
            f"Pilih durasi di bawah ini:"
        )
        
        keyboard = [
            [
                InlineKeyboardButton(f"7 Hari (Rp {price_per_day * 7:,.0f})", callback_data="recovery_duration_7"),
                InlineKeyboardButton(f"15 Hari (Rp {price_per_day * 15:,.0f})", callback_data="recovery_duration_15")
            ],
            [
                InlineKeyboardButton(f"30 Hari (Rp {price_per_day * 30:,.0f})", callback_data="recovery_duration_30"),
                InlineKeyboardButton("❌ Batal", callback_data="menu")
            ]
        ]
        
        await status_msg.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        return WAITING_RECOVERY_CONFIRM
        
    except Exception as e:
        print(f"❌ Error di recovery_select_account: {e}")
        await query.edit_message_text(f"❌ Error: {str(e)[:200]}")
        return ConversationHandler.END

async def recovery_execute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Eksekusi recovery akun"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        days = int(query.data.replace("recovery_duration_", ""))
        
        # ~ AMBIL DATA
        user_id = query.from_user.id
        user_name = query.from_user.full_name or "Unknown"
        protocol = context.user_data.get('recovery_protocol')
        username = context.user_data.get('recovery_username')
        account_id = context.user_data.get('recovery_account_id')
        target_user_id = context.user_data.get('recovery_user_id')
        
        if not protocol or not username or not account_id:
            await query.edit_message_text("❌ Data hilang! Silakan mulai dari awal.")
            return
        
        total_price = RECOVERY_PRICE_PER_DAY * days
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        
        # ~ CEK SALDO
        balance = get_balance(user_id)
        if balance < total_price:
            await query.edit_message_text(
                f"❌ Saldo tidak cukup!\n\n"
                f"💰 Biaya recovery: Rp {total_price:,.0f}\n"
                f"💳 Saldo: Rp {balance:,.0f}\n"
                f"🔻 Kurang: Rp {total_price - balance:,.0f}\n\n"
                f"Silakan topup saldo terlebih dahulu."
            )
            return
        
        # ~ LOADING
        loading_msg = await query.edit_message_text(
            f"⏳ Sedang recovery akun {protocol_name}...\n"
            f"Mohon tunggu sebentar..."
        )
        
        # ~ EKSEKUSI RECOVERY
        quota = 350
        ip_limit = 1
        result = await recover_account_on_server(protocol, username, days, quota, ip_limit)
        
        if not result.get("success"):
            error = result.get("error", "Unknown error")
            await loading_msg.edit_text(
                f"❌ Gagal recovery akun {protocol_name}!\n\n"
                f"Error: {error}\n\n"
                f"Silakan coba lagi atau hubungi admin."
            )
            return
        
        # ~ PARSE RESPONSE
        output = result.get("output", "")
        try:
            import json, re
            json_match = re.search(r'\{.*\}', output, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group())
            else:
                data = json.loads(output)
        except:
            await loading_msg.edit_text(
                f"❌ Gagal parse response!\n\n{output[:500]}"
            )
            return
        
        if data.get("status") == "error":
            await loading_msg.edit_text(
                f"❌ Gagal recovery!\n\nError: {data.get('message', 'Unknown error')}"
            )
            return
        
        # ~ POTONG SALDO
        deduct_balance(user_id, total_price)
        new_balance = get_balance(user_id)
        
        # ~ UPDATE DATABASE
        expired = data.get("expired_readable", data.get("expired", "Unknown"))
        update_vpn_account(int(target_user_id), account_id, {
            "expired_at": expired,
            "status": "active",
            "last_recovery": datetime.now().isoformat()
        })
        
        # ~ LOG
        save_log(
            user_id=user_id,
            product_name=f"{protocol_name} Recovery",
            price=total_price,
            target=username,
            status="Sukses",
            error_msg="",
            user_name=user_name
        )
        
        # ~ TAMPILKAN HASIL
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  ✅ RECOVERY BERHASIL!\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📌 Akun {protocol_name} berhasil di-recovery!\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Username    : {username}\n"
            f"📅 Expired Baru: {expired}\n"
            f"📅 Durasi      : {days} hari\n"
            f"💰 Biaya       : Rp {total_price:,.0f}\n"
            f"💳 Sisa Saldo  : Rp {new_balance:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🔑 Konfigurasi akun tetap SAMA.\n"
            f"Silakan gunakan seperti biasa!"
        )
        
        keyboard = [
            [InlineKeyboardButton("📋 List Akun", callback_data="vpn_list")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
        ]
        
        await loading_msg.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
        # ~ LOG KE CHANNEL
        log_text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"✅ RECOVERY {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 User: {user_name} ({user_id})\n"
            f"💰 Biaya: Rp {total_price:,.0f}\n"
            f"👤 Username: {username}\n"
            f"📅 Durasi: {days} hari\n"
            f"📅 Expired Baru: {expired}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        await kirim_log_channel(context.bot, log_text)
        
        context.user_data.clear()
        return ConversationHandler.END
        
    except Exception as e:
        print(f"❌ Error di recovery_execute: {e}")
        import traceback
        traceback.print_exc()
        await query.edit_message_text(f"❌ Error: {str(e)[:200]}")
        return ConversationHandler.END

async def get_server_status(force_refresh: bool = False) -> Dict:
    """
    Ambil status server tunneling via API bash
    """
    try:
        # ~ PANGGIL SCRIPT API STATUS
        command = "bash /etc/conf/api-status.sh"
        
        result = await run_remote_command(command, timeout=15)
        
        if not result.get("success"):
            return {
                "online": False, 
                "error": result.get("error", "Gagal koneksi ke server"),
                "status_icon": "🔴",
                "status_text": "OFFLINE"
            }
        
        output = result.get("output", "")
        print(f"📡 Status API output: {output[:200]}...")
        
        # ~ PARSE JSON
        import json
        import re
        
        # Cari JSON di output
        json_match = re.search(r'\{.*\}', output, re.DOTALL)
        if not json_match:
            return {
                "online": False,
                "error": "Gagal parse response dari server",
                "status_icon": "🔴",
                "status_text": "OFFLINE"
            }
        
        data = json.loads(json_match.group())
        
        if data.get("status") != "success":
            return {
                "online": False,
                "error": data.get("message", "Unknown error"),
                "status_icon": "🔴",
                "status_text": "OFFLINE"
            }
        
        server = data.get("server", {})
        users = data.get("users", {})
        ram = server.get("ram", {})
        disk = server.get("disk", {})
        
        return {
            "online": True,
            "status_icon": "🟢",
            "status_text": "ONLINE",
            "hostname": server.get("hostname", "Unknown"),
            "region": server.get("region", "Unkown"),
            "uptime": server.get("uptime", "Unknown"),
            "cpu": server.get("cpu", "0"),
            "ram": f"{ram.get('used', 0)}/{ram.get('total', 0)} MB ({ram.get('percent', 0)}%)",
            "ram_percent": ram.get("percent", 0),
            "disk": f"{disk.get('used', '0')}/{disk.get('total', '0')} ({disk.get('percent', 0)}%)",
            "disk_percent": disk.get("percent", 0),
            "load": server.get("load", "0.00").replace(',', ''),
            "total_users": users.get("total", 0),
            "active_users": users.get("active", 0),
            "expired_users": users.get("expired", 0),
        }
        
    except json.JSONDecodeError as e:
        print(f"❌ JSON Parse Error: {e}")
        return {
            "online": False,
            "error": f"Gagal parse JSON: {e}",
            "status_icon": "🔴",
            "status_text": "OFFLINE"
        }
    except Exception as e:
        print(f"❌ Error get_server_status: {e}")
        return {
            "online": False, 
            "error": str(e),
            "status_icon": "🔴",
            "status_text": "OFFLINE"
        }

# ==================== MENU VPN ====================
async def vpn_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu utama VPN - Pilih protokol dengan status server"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        
        # Hitung total akun user
        accounts = get_user_vpn_accounts(user_id)
        total_accounts = len(accounts)
        active_accounts = sum(1 for a in accounts if a.get("status") == "active")
        
        # ~ AMBIL STATUS SERVER
        status_msg = await query.edit_message_text(
            "🔄 Sedang memuat data server...."
        )
        
        server_status = await get_server_status()
        
        # ~ FORMAT STATUS SERVER (SIMPLE & CLEAN)
        if server_status.get("online"):
            status_text = (
                f"{server_status.get('status_icon', '🟢')} 𝗦𝘁𝗮𝘁𝘂𝘀 : {server_status.get('status_text', 'ONLINE')}\n"
                f"⏱️ 𝗨𝗽𝘁𝗶𝗺𝗲 : {server_status.get('uptime', 'Unknown')}\n"
                f"🌍 𝗥𝗲𝗴𝗶𝗼𝗻 : {server_status.get('region', 'Unknown')}\n"
                f"⚡ 𝗖𝗣𝗨 : {server_status.get('cpu', '0')} / 100%\n"
                f"💾 𝗥𝗔𝗠 : {server_status.get('ram_percent', '0')}% / 100%\n"
                f"💿 𝗗𝗶𝘀𝗸 : {server_status.get('disk_percent', '0')}% / 100%\n"
            )
        else:
            status_text = (
                f"🔴 𝗦𝘁𝗮𝘁𝘂𝘀 : 𝗢𝗙𝗙𝗟𝗜𝗡𝗘\n"
                f"⚠️ Error: Server Not Response\n"
            )
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"       🌐 𝗣𝗔𝗡𝗘𝗟 𝗩𝗣𝗡 𝗣𝗥𝗘𝗠𝗜𝗨𝗠 🌐\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"                <= 𝗦𝗘𝗥𝗩𝗘𝗥 𝗜𝗡𝗙𝗢 =>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{status_text}"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👥 AKUN ANDA: {total_accounts}\n"
            f"📊 AKUN AKTIF: {active_accounts}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"❐ Rp288 - Harian\n"
            f"❐ Rp2.016 - Mingguan\n"
            f"❐ Rp8.640 - Bulanan\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        )
        
        keyboard = [
            [
                InlineKeyboardButton("VMess", callback_data="vpn_menu_vmess", api_kwargs={"style": "primary"}),
                InlineKeyboardButton("VLess", callback_data="vpn_menu_vless", api_kwargs={"style": "primary"})
            ],
            [
                InlineKeyboardButton("TRojan", callback_data="vpn_menu_trojan", api_kwargs={"style": "primary"}),
                InlineKeyboardButton("SSH", callback_data="vpn_menu_ssh", api_kwargs={"style": "primary"})
            ],
            [
                InlineKeyboardButton("Refresh", callback_data="vpn_menu", api_kwargs={"style": "danger"})
            ],
            [
                InlineKeyboardButton("Detail Akun", callback_data="vpn_list", api_kwargs={"style": "success"})
            ],
            [
                InlineKeyboardButton("🔙 Kembali ke Menu Utama", callback_data="menu")
            ]
        ]
        
        await status_msg.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
    except Exception as e:
        print(f"❌ Error di vpn_menu: {e}")
        try:
            await query.edit_message_text("❌ Gagal mengambil status server. Silakan coba lagi.")
        except:
            pass


async def vpn_menu_protocol(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu untuk protokol tertentu dengan Auto Renew"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        protocol = query.data.replace("vpn_menu_", "")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())

        user_id = query.from_user.id
        accounts = get_user_vpn_accounts(user_id)
        protocol_accounts = [a for a in accounts if a.get("protocol") == protocol]
        active = sum(1 for a in protocol_accounts if a.get("status") == "active")
        
        # Hitung auto renew aktif
        auto_renew_count = 0
        for acc in protocol_accounts:
            if acc.get("auto_renew", {}).get("enabled", False):
                auto_renew_count += 1

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"            🌐 {protocol_name} PREMIUM\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📊 Total Akun {protocol_name}: {len(protocol_accounts)}\n"
            f"✅ Akun {protocol_name} Aktif: {active}\n"
            f"🔄 Auto Perpanjang: {auto_renew_count} akun\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"Pilih aksi di bawah ini:"
        )

        keyboard = [
            [InlineKeyboardButton("Beli Akun PREMIUM", callback_data=f"vpn_create_custom_{protocol}", api_kwargs={"style": "primary"})
            ],
            [InlineKeyboardButton("Uji Coba GRATIS", callback_data=f"vpn_trial_{protocol}", api_kwargs={"style": "primary"})
            ],
            [InlineKeyboardButton("Perpanjang Manual", callback_data=f"vpn_extend_{protocol}", api_kwargs={"style": "success"})
            ],
            [InlineKeyboardButton("Auto Perpanjang", callback_data=f"auto_renew_list_{protocol}", api_kwargs={"style": "success"})
            ],
            [InlineKeyboardButton("🔙 Kembali ke Panel VPN", callback_data="vpn_menu")]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di vpn_menu_protocol: {e}")

async def vpn_trial(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Buat akun trial VPN (1 jam) dengan auto delete dan limit harian"""
    global trial_history
    
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        protocol = query.data.replace("vpn_trial_", "")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        user_id = str(query.from_user.id)
        user_name = query.from_user.full_name or "Unknown"
        
        # ============================================================
        # 🔥 CEK LIMIT TRIAL
        # ============================================================
        
        allowed, limit_msg, remaining_today, remaining_protocol, today_trials = check_trial_limit(user_id, protocol)
        
        if not allowed:
            # Tampilkan pesan limit
            text = (
                f"{limit_msg}\n\n"
                f"📊 STATUS LIMIT HARI INI:\n"
                f"─────────────────────────\n"
                f"📌 Total trial tersisa: {remaining_today}\n"
                f"🌐 Trial {protocol_name} tersisa: {remaining_protocol}\n"
                f"📅 Reset setiap jam 00:00 WIB\n"
                f"─────────────────────────\n"
                f"Silakan create akun berbayar untuk akses tanpa batas."
            )
            
            keyboard = [
                [InlineKeyboardButton("🔨 Create Berbayar", callback_data=f"vpn_create_custom_{protocol}")],
                [InlineKeyboardButton("📋 List Akun", callback_data="vpn_list")],
                [InlineKeyboardButton("🔙 Kembali", callback_data=f"vpn_menu_{protocol}")]
            ]
            
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
            return
        
        # ============================================================
        # 🔥 CEK SUDAH PERNAH TRIAL PROTOKOL INI HARI INI
        # ============================================================
        
        today = datetime.now(WIB).strftime('%Y-%m-%d')
        user_trials = trial_history.get(user_id, {})
        today_trials = user_trials.get(today, {})
        
        # Cek apakah sudah trial protokol ini hari ini
        pernah_trial_protocol = False
        last_trial_time = ""
        for proto, data in today_trials.items():
            if data.get('protocol') == protocol:
                pernah_trial_protocol = True
                last_trial_time = data.get('timestamp', '')
                break
        
        if pernah_trial_protocol:
            text = (
                f"⚠️ Anda sudah pernah trial {protocol_name} hari ini!\n\n"
                f"📅 Trial terakhir: {last_trial_time} WIB\n"
                f"⏳ Reset setiap jam 00:00 WIB\n\n"
                f"Setiap user hanya bisa {MAX_TRIAL_PER_PROTOCOL}x trial per protokol per hari.\n"
                f"Silakan create akun berbayar."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔨 Create Berbayar", callback_data=f"vpn_create_custom_{protocol}")],
                    [InlineKeyboardButton("🔙 Kembali", callback_data=f"vpn_menu_{protocol}")]
                ]),
                parse_mode=None
            )
            return
        
        # ============================================================
        # 🔥 GENERATE USERNAME TRIAL
        # ============================================================
        
        username = generate_trial_username(protocol)
        days = 1
        quota = 1
        ip_limit = 1
        
        # Khusus SSH: generate password
        ssh_password = None
        if protocol == "ssh":
            ssh_password = generate_ssh_password()
        
        await query.edit_message_text(
            f"⏳ Sedang membuat akun trial {protocol_name}...\nMohon tunggu sebentar."
        )
        
        # Panggil script remote
        result = await create_vpn_remote(protocol, username, days, quota, ip_limit, ssh_password)
        
        if not result.get("success"):
            error = result.get("error", "Unknown error")
            output = result.get("output", "")
            
            try:
                data = json.loads(output)
                error_msg = data.get("message", error)
            except:
                error_msg = error
            
            await query.edit_message_text(
                f"❌ Gagal membuat akun trial {protocol_name}!\n\nError: {error_msg}"
            )
            return
        
        output = result.get("output", "")
        print(f"✅ Trial output: {output[:200]}...")
        
        try:
            data = json.loads(output)
        except json.JSONDecodeError:
            await query.edit_message_text(
                f"❌ Gagal parse response!\n\n{output[:500]}"
            )
            return
        
        if data.get("status") == "error":
            await query.edit_message_text(
                f"❌ Gagal membuat trial!\n\nError: {data.get('message')}"
            )
            return
        
        # ============================================================
        # 🔥 HITUNG EXPIRED TIME
        # ============================================================
        
        expired_time = datetime.now() + timedelta(hours=TRIAL_DURATION_HOURS)
        expired_at = expired_time.isoformat()
        expired_display = expired_time.strftime("%d %b %Y %H:%M")
        
        # Ambil data dari JSON
        vpn_username = data.get("username", username)
        domain = data.get("domain", "sg1.servpanel.biz.id")
        expired = data.get("expired_readable", data.get("expired", "Unknown"))
        
        # ============================================================
        # 🔥 SIMPAN KE DATABASE VPN
        # ============================================================
        
        account = {
            "protocol": protocol,
            "username": vpn_username,
            "host": domain,
            "status": "active",
            "expired_at": expired,
            "type": "trial",
            "remote_output": output,
            "trial_expired_at": expired_at
        }
        add_vpn_account(user_id, account)
        
        # ============================================================
        # 🔥 SIMPAN HISTORY TRIAL (UNTUK RESET HARIAN)
        # ============================================================
        
        if user_id not in trial_history:
            trial_history[user_id] = {}
        if today not in trial_history[user_id]:
            trial_history[user_id][today] = {}
        
        # Generate unique key for this trial
        trial_key = f"{protocol}_{datetime.now().strftime('%H%M%S')}"
        trial_history[user_id][today][trial_key] = {
            'protocol': protocol,
            'timestamp': datetime.now(WIB).strftime('%Y-%m-%d %H:%M:%S'),
            'username': vpn_username,
            'expired_at': expired_at
        }
        save_trial_history()
        
        # ============================================================
        # 🔥 TRACKING UNTUK AUTO DELETE
        # ============================================================
        
        add_trial_expired(user_id, protocol, vpn_username, expired_at)
        
        # ============================================================
        # 🔥 LOG TRANSAKSI
        # ============================================================
        
        save_log(
            user_id=user_id,
            product_name=f"{protocol_name} Trial",
            price=0,
            target=vpn_username,
            status="Sukses",
            error_msg="",
            user_name=user_name
        )
        
        # ============================================================
        # 🔥 HITUNG STATISTIK TRIAL HARI INI
        # ============================================================
        
        # Hitung total trial hari ini
        total_today = len(trial_history.get(user_id, {}).get(today, {}))
        
        # Hitung trial protokol ini hari ini
        protocol_today = sum(1 for d in trial_history.get(user_id, {}).get(today, {}).values() 
                           if d.get('protocol') == protocol)
        
        # ============================================================
        # 🔥 FORMAT OUTPUT SESUAI PROTOKOL
        # ============================================================
        
        if protocol == "ssh":
            ssh_password = data.get("password", ssh_password)
            quota = data.get("quota", "5 GB")
            ip_limit = data.get("iplimit", "1")
            port_openssh = data.get("port_openssh", "22")
            port_dropbear = data.get("port_dropbear", "109, 143")
            port_ssh_ws = data.get("port_ssh_ws", "80, 8080, 2086, 8880")
            port_ssl = data.get("port_ssl", "443, 8443")
            port_udp = data.get("port_udp", "1-65535")
            port_dns = data.get("port_dns", "53, 2222")
            port_badvpn = data.get("port_badvpn", "7100, 7300")
            payload = data.get("payload", "GET / HTTP/1.1[crlf]Host: [host][crlf]Upgrade: websocket[crlf][crlf]")
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"SSH ACCOUNT (TRIAL)\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"ACCOUNT DETAILS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Username    : {vpn_username}\n"
                f"Password    : {ssh_password}\n"
                f"Host/IP     : {domain}\n"
                f"Durasi      : {TRIAL_DURATION_HOURS} jam\n"
                f"Expired     : {expired_display}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"LIST PORT AKTIF\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"OpenSSH     : {port_openssh}\n"
                f"Dropbear    : {port_dropbear}\n"
                f"SSH WS      : {port_ssh_ws}\n"
                f"SSL/TLS     : {port_ssl}\n"
                f"SSH UDP     : {port_udp}\n"
                f"DNS         : {port_dns}\n"
                f"BadVPN      : {port_badvpn}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"[ PAYLOAD WS STANDAR ]\n"
                f"{payload}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"[ PAYLOAD WS + ENHANCED ]\n"
                f"GET /cdn-cgi/trace HTTP/1.1[crlf]Host: your.bug.com[crlf]Connection: Keep-Alive[crlf][crlf]PATCH / HTTP/1.1[crlf]Host: {domain}[crlf]Upgrade: websocket[crlf][crlf]\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏳ Auto Delete On {TRIAL_DURATION_HOURS} Hours\n"
                f"━━━━━━━━━━━━━━━━━━━━━━"
            )
            
        elif protocol == "trojan":
            password = data.get("password", data.get("uuid", ""))
            port_tls = data.get("port_tls", "443, 8443")
            port_http = data.get("port_http", "80, 8080, 2082, 2086, 8880")
            port_gprc = data.get("port_gprc", "443")
            path = data.get("path", "/trojan-ws")
            service_name = data.get("service_name", "trojan-grpc")
            
            link_tls_ws = data.get("link_tls_ws") or data.get("link_ws_tls") or f"trojan://{password}@{domain}:443?security=tls&type=ws&path={path}#{vpn_username}"
            link_grpc = data.get("link_grpc", f"trojan://{password}@{domain}:443?security=tls&type=grpc&serviceName={service_name}#{vpn_username}")
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"TRIAL ACCOUNT TROJAN\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"ACCOUNT DETAILS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Username  : {vpn_username}\n"
                f"Password  : {password}\n"
                f"Host/IP   : {domain}\n"
                f"Durasi    : {TRIAL_DURATION_HOURS} jam\n"
                f"Expired   : {expired_display}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"[ LIST PORT AKTIF ]\n"
                f"Port TLS   : {port_tls}\n"
                f"Port HTTP  : {port_http}\n"
                f"Port gRPC  : {port_gprc}\n"
                f"Network    : ws / grpc\n"
                f"Path       : {path}\n"
                f"Service    : {service_name}\n"
                f"─────────────────────────\n"
                f"❐ TLS (WS) URL :\n{link_tls_ws}\n\n"
                f"❐ gRPC URL :\n{link_grpc}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏳ Auto Delete On {TRIAL_DURATION_HOURS} Hours\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━"
            )
            
        elif protocol == "vmess":
            uuid = data.get("uuid", "")
            port_tls = data.get("port_tls", "443, 8443")
            port_http = data.get("port_http", "80, 8080, 2082, 2086, 8880")
            port_gprc = data.get("port_gprc", "443")
            path = data.get("path", "/vmess")
            service_name = data.get("service_name", "vmess-grpc")
            link_tls = data.get("link_tls", "")
            link_http = data.get("link_http", "")
            link_grpc = data.get("link_grpc", "")
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"TRIAL ACCOUNT VMESS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"ACCOUNT DETAILS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Username  : {vpn_username}\n"
                f"UUID      : {uuid}\n"
                f"Host/IP   : {domain}\n"
                f"Durasi    : {TRIAL_DURATION_HOURS} jam\n"
                f"Expired   : {expired_display}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"[ LIST PORT AKTIF ]\n"
                f"Port TLS   : {port_tls}\n"
                f"Port HTTP  : {port_http}\n"
                f"Port gRPC  : {port_gprc}\n"
                f"Alter ID   : 0\n"
                f"Security   : auto\n"
                f"Network    : ws\n"
                f"Path       : {path}\n"
                f"Service    : {service_name}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"❐ TLS URL :\n{link_tls}\n\n"
                f"❐ HTTP URL :\n{link_http}\n\n"
                f"❐ gRPC URL :\n{link_grpc}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏳ Auto Delete On {TRIAL_DURATION_HOURS} Hours\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
            )
            
        elif protocol == "vless":
            uuid = data.get("uuid", "")
            port_tls = data.get("port_tls", "443, 8443")
            port_http = data.get("port_http", "80, 8080, 2082, 2086, 8880")
            port_gprc = data.get("port_gprc", "443")
            path = data.get("path", "/vless")
            service_name = data.get("service_name", "vless-grpc")
            link_tls = data.get("link_tls", "")
            link_http = data.get("link_http", "")
            link_grpc = data.get("link_grpc", "")
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"TRIAL ACCOUNT VLESS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"ACCOUNT DETAILS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Username  : {vpn_username}\n"
                f"UUID      : {uuid}\n"
                f"Host/IP   : {domain}\n"
                f"Durasi    : {TRIAL_DURATION_HOURS} jam\n"
                f"Expired   : {expired_display}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"[ LIST PORT AKTIF ]\n"
                f"Port TLS   : {port_tls}\n"
                f"Port HTTP  : {port_http}\n"
                f"Port gRPC  : {port_gprc}\n"
                f"Alter ID   : 0\n"
                f"Security   : auto\n"
                f"Network    : ws\n"
                f"Path       : {path}\n"
                f"Service    : {service_name}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"❐ TLS URL :\n{link_tls}\n\n"
                f"❐ HTTP URL :\n{link_http}\n\n"
                f"❐ gRPC URL :\n{link_grpc}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏳ Auto Delete On {TRIAL_DURATION_HOURS} Hours\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
            )
        
        # ============================================================
        # 🔥 KIRIM PESAN
        # ============================================================
        
        keyboard = [
            [InlineKeyboardButton("🔨 Buat Berbayar", callback_data=f"vpn_create_custom_{protocol}")],
            [InlineKeyboardButton("📋 List Akun", callback_data="vpn_list")],
            [InlineKeyboardButton("🔙 Kembali", callback_data=f"vpn_menu_{protocol}")]
        ]
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
        # ============================================================
        # 🔥 LOG KE CHANNEL
        # ============================================================
        
        log_text = (
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"{protocol_name} TRIAL BERHASIL DIBUAT\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Pengguna: {user_name}\n"
            f"🌐 Trial: {vpn_username}\n"
            f"⏳ Durasi: {TRIAL_DURATION_HOURS} jam\n"
            f"📅 Expired: {expired_display}\n"
            f"🕒 Waktu: {datetime.now(WIB).strftime('%Y-%m-%d %H:%M:%S')} WIB\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )
        await kirim_log_channel(context.bot, log_text)
        
    except Exception as e:
        print(f"❌ Error di vpn_trial: {e}")
        import traceback
        traceback.print_exc()
        try:
            await query.edit_message_text(f"❌ Gagal: {str(e)[:200]}")
        except:
            pass

async def vpn_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Informasi VPN"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        text = (
            f"🌐 𝗜𝗡𝗙𝗢 𝗩𝗣𝗡 𝗣𝗥𝗘𝗠𝗜𝗨𝗠\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📌 Protokol Tersedia:\n"
        )

        for proto, name in VPN_NAMES.items():
            price = VPN_PRICES.get(proto, 0)
            text += f"   🔰 {name} - Rp {price:,.0f}/30 hari\n"

        text += (
            f"\n🆓 Trial: {TRIAL_HOURS} jam gratis!\n"
            f"-- Bisa custom durasi 7/15/30 hari\n"
        )

        keyboard = [
            [InlineKeyboardButton("🔙 Kembali ke Panel VPN", callback_data="vpn_menu")]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di vpn_info: {e}")

async def vpn_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Daftar semua akun VPN user dengan format rapi dan pagination"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        accounts = get_user_vpn_accounts(user_id)
        
        if not accounts:
            text = (
                f"📭 Belum ada akun VPN.\n\n"
                f"Silakan buat akun melalui menu VPN."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali ke Panel VPN", callback_data="vpn_menu")]
                ]),
                parse_mode=None
            )
            return
        
        # ~ PAGINATION
        items_per_page = 5
        total_items = len(accounts)
        total_pages = (total_items + items_per_page - 1) // items_per_page
        
        # Ambil page dari context atau set default 0
        page = context.user_data.get('vpn_list_page', 0)
        
        # Validasi page
        if page >= total_pages:
            page = total_pages - 1
            context.user_data['vpn_list_page'] = page
        if page < 0:
            page = 0
            context.user_data['vpn_list_page'] = page
        
        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, total_items)
        current_accounts = accounts[start_idx:end_idx]
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  📋 𝗗𝗔𝗙𝗧𝗔𝗥 𝗔𝗞𝗨𝗡 𝗩𝗣𝗡\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"Total: {total_items} akun\n"
            f"Halaman {page + 1}/{total_pages}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        )
        
        keyboard = []
        
        for idx, acc in enumerate(current_accounts, 1):
            protocol = acc.get("protocol", "unknown").upper()
            status = acc.get("status", "unknown")
            status_icon = "🟢" if status == "active" else "🔴"
            type_icon = "🆓" if acc.get("type") == "trial" else "💰"
            username = acc.get("username", "Unknown")
            expired = acc.get("expired_at", "Unknown")
            
            # Format expired
            if expired and expired != "Unknown":
                try:
                    from dateutil import parser
                    expired_dt = parser.parse(expired)
                    expired = expired_dt.strftime("%d %b %Y")
                except:
                    pass
            
            nomor = start_idx + idx
            text += f"{nomor:02d}. {type_icon} {protocol} - {username}\n"
            text += f"   {status_icon} {status} | Exp: {expired}\n\n"
            
            keyboard.append([
                InlineKeyboardButton(
                    f"📊 Detail {nomor}",
                    callback_data=f"vpn_detail_{acc['id']}"
                )
            ])
        
        # ~ TOMBOL NAVIGASI
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Sebelumnya", callback_data="vpn_list_prev"))
        if end_idx < total_items:
            nav.append(InlineKeyboardButton("Berikutnya ➡️", callback_data="vpn_list_next"))
        
        if nav:
            keyboard.append(nav)
        
        keyboard.append([
            InlineKeyboardButton("🔙 Kembali ke Panel VPN", callback_data="vpn_menu")
        ])
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
    except Exception as e:
        print(f"❌ Error di vpn_list: {e}")

async def vpn_list_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman sebelumnya di list akun VPN"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        # Kurangi page
        page = context.user_data.get('vpn_list_page', 0)
        if page > 0:
            context.user_data['vpn_list_page'] = page - 1
        
        # Panggil ulang vpn_list
        await vpn_list(update, context)
        
    except Exception as e:
        print(f"❌ Error di vpn_list_prev_page: {e}")

async def vpn_list_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman selanjutnya di list akun VPN"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        # Tambah page
        page = context.user_data.get('vpn_list_page', 0)
        context.user_data['vpn_list_page'] = page + 1
        
        # Panggil ulang vpn_list
        await vpn_list(update, context)
        
    except Exception as e:
        print(f"❌ Error di vpn_list_next_page: {e}")

async def vpn_detail(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Lihat detail lengkap akun VPN dengan format rapi"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id
        account_id = query.data.replace("vpn_detail_", "")

        account = get_vpn_account(user_id, account_id)
        if not account:
            await query.edit_message_text("❌ Akun tidak ditemukan.")
            return

        protocol = account.get("protocol", "unknown")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        username = account.get("username", "Unknown")
        status = account.get("status", "unknown")
        expired = account.get("expired_at", "Unknown")
        acc_type = account.get("type", "paid")
        days = account.get("days", "-")
        price = account.get("price", 0)
        created_at = account.get("created_at", "Unknown")

        # Format expired
        if expired and expired != "Unknown":
            try:
                from dateutil import parser
                expired_dt = parser.parse(expired)
                expired = expired_dt.strftime("%d %b %Y")
            except:
                pass

        # Format created_at
        if created_at and created_at != "Unknown":
            try:
                from dateutil import parser
                created_dt = parser.parse(created_at)
                created_at = created_dt.strftime("%d %b %Y %H:%M")
            except:
                pass

        # ~ AMBIL OUTPUT ASLI DARI DATABASE
        output = account.get("remote_output", "")

        # ~ JIKA ADA OUTPUT, PARSE DAN TAMPILKAN RAPI
        if output and protocol == "ssh":
            try:
                data = json.loads(output)

                ssh_password = data.get("password", account.get("password", "-"))
                domain = data.get("domain", "sg1.servpanel.biz.id")
                quota = data.get("quota", "-")
                ip_limit = data.get("iplimit", "-")
                port_openssh = data.get("port_openssh", "22")
                port_dropbear = data.get("port_dropbear", "109, 143")
                port_ssh_ws = data.get("port_ssh_ws", "80, 8080, 2086, 8880")
                port_ssl = data.get("port_ssl", "443, 8443")
                port_udp = data.get("port_udp", "1-65535")
                port_dns = data.get("port_dns", "53, 2222")
                port_badvpn = data.get("port_badvpn", "7100, 7300")
                payload = data.get("payload", "GET / HTTP/1.1[crlf]Host: [host][crlf]Upgrade: websocket[crlf][crlf]")
                slowdns_ns = data.get("slowdns_ns", "shshs.kosong")
                slowdns_pubkey = data.get("slowdns_pubkey", "")

                type_label = "TRIAL" if acc_type == "trial" else "PAID"

                text = (
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"  # SSH ACCOUNT DETAIL\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"## ACCOUNT DETAILS\n"
                    f"- Username: {username}\n"
                    f"- Password: {ssh_password}\n"
                    f"- Host/IP: {domain}\n"
                    f"- Quota : {quota}\n"
                    f"- Limit IP: {ip_limit}\n"
                    f"- Expired : {expired}\n"
                    f"- Type: {type_label}\n"
                    f"- Created: {created_at}\n\n"
                    f"## CONNECTION PORTS\n"
                    f"- OpenSSH : {port_openssh}\n"
                    f"- Dropbear : {port_dropbear}\n"
                    f"- SSH WS    : {port_ssh_ws}\n"
                    f"- SSL/TLS   : {port_ssl}\n"
                    f"- SSH UDP    : {port_udp}\n"
                    f"- DNS    : {port_dns}\n"
                    f"- BadVPN    : {port_badvpn}\n\n"
                    f"## PAYLOAD\n"
                    f"{payload}\n\n"
                    f"## SLOWDNS\n"
                    f"- NS    : {slowdns_ns}\n"
                    f"- Pubkey  : {slowdns_pubkey}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━"
                )

                if acc_type == "paid":
                    text += f"\n💰 Harga: Rp {price:,.0f} · {days} hari"
                else:
                    text += f"\n⏳ Trial: 24 jam"

                text += f"\n📊 Status: {status.upper()}"
                text += f"\n━━━━━━━━━━━━━━━━━━━━━━"

            except json.JSONDecodeError:
                # Jika gagal parse, tampilkan raw output
                text = (
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"  📊 DETAIL AKUN SSH\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"👤 Username: {username}\n"
                    f"📊 Status: {status}\n"
                    f"📅 Expired: {expired}\n"
                    f"📌 Type: {acc_type}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"📋 Raw Output:\n{output[:1000]}"
                )

        elif output and protocol in ["vmess", "vless", "trojan"]:
            try:
                data = json.loads(output)

                uuid = data.get("uuid", account.get("uuid", "-"))
                domain = data.get("domain", "sg1.servpanel.biz.id")
                port_tls = data.get("port_tls", "443, 8443")
                port_http = data.get("port_http", "80, 8080, 2082, 2086, 8880")
                port_gprc = data.get("port_gprc", "443")
                path = data.get("path", "/")
                service_name = data.get("service_name", "")
                link_tls = data.get("link_tls", "")
                link_http = data.get("link_http", "")
                link_grpc = data.get("link_grpc", "")

                type_label = "TRIAL" if acc_type == "trial" else "PAID"

                text = (
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"  📊 {protocol_name} ACCOUNT DETAIL\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"📋 ACCOUNT DETAILS\n"
                    f"──────────────────\n"
                    f"👤 Remarks    : {username}\n"
                )

                if uuid:
                    text += f"🔑 UUID       : {uuid}\n"

                text += (
                    f"🌍 Host/IP    : {domain}\n"
                    f"📅 Expired    : {expired}\n"
                    f"📌 Type       : {type_label}\n"
                    f"📅 Created    : {created_at}\n\n"
                    f"🔌 CONNECTION INFO\n"
                    f"──────────────────\n"
                    f"🔹 Port TLS   : {port_tls}\n"
                    f"🔹 Port HTTP  : {port_http}\n"
                )

                if port_gprc:
                    text += f"🔹 Port gRPC  : {port_gprc}\n"

                text += (
                    f"🔹 Alter ID   : 0\n"
                    f"🔹 Security   : auto\n"
                    f"🔹 Network    : ws\n"
                )

                if path:
                    text += f"🔹 Path       : {path}\n"
                if service_name:
                    text += f"🔹 Service    : {service_name}\n"

                text += f"\n🔗 LINKS\n──────────────────\n"

                if link_tls:
                    text += f"🔹 TLS      :\n{link_tls}\n\n"
                if link_http:
                    text += f"🔹 HTTP     :\n{link_http}\n\n"
                if link_grpc:
                    text += f"🔹 gRPC     :\n{link_grpc}\n\n"

                text += f"━━━━━━━━━━━━━━━━━━━━━━"

                if acc_type == "paid":
                    text += f"\n💰 Harga: Rp {price:,.0f} · {days} hari"
                else:
                    text += f"\n⏳ Trial: 24 jam"

                text += f"\n📊 Status: {status.upper()}"
                text += f"\n━━━━━━━━━━━━━━━━━━━━━━"

            except json.JSONDecodeError:
                # Jika gagal parse, tampilkan raw output
                text = (
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"  📊 DETAIL AKUN {protocol_name}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"👤 Username: {username}\n"
                    f"📊 Status: {status}\n"
                    f"📅 Expired: {expired}\n"
                    f"📌 Type: {acc_type}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"📋 Raw Output:\n{output[:1000]}"
                )
        else:
            # Fallback jika tidak ada output
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  📊 DETAIL AKUN {protocol_name}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"👤 Username: {username}\n"
                f"📊 Status: {status}\n"
                f"📅 Expired: {expired}\n"
                f"📌 Type: {acc_type}\n"
                f"📅 Created: {created_at}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━"
            )

        keyboard = [
            [InlineKeyboardButton("🔙 Kembali ke List", callback_data="vpn_list")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di vpn_detail: {e}")
        await query.edit_message_text(f"❌ Gagal: {str(e)}")

async def vpn_create_custom_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start create custom VPN - Pilih masa aktif dengan angka"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        protocol = query.data.replace("vpn_create_custom_", "")
        context.user_data['vpn_protocol'] = protocol
        context.user_data['vpn_days_input'] = ""

        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔨 CREATE {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📅 Masa aktif: ___ hari\n"
            f"💰 Total: Rp 0\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"-- Harga per hari: Rp {price_per_day:,.0f}\n"
            f"📝 Masukkan durasi (1-{VPN_MAX_DAYS} hari):\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )

        keyboard = []

        # Baris 1: 1 2 3
        row1 = []
        for i in range(1, 4):
            row1.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{protocol}_{i}"))
        keyboard.append(row1)

        # Baris 2: 4 5 6
        row2 = []
        for i in range(4, 7):
            row2.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{protocol}_{i}"))
        keyboard.append(row2)

        # Baris 3: 7 8 9
        row3 = []
        for i in range(7, 10):
            row3.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{protocol}_{i}"))
        keyboard.append(row3)

        # Baris 4: 0 | Hapus | OK
        row4 = [
            InlineKeyboardButton("0", callback_data=f"vpn_digit_{protocol}_0"),
            InlineKeyboardButton("⌫ Hapus", callback_data=f"vpn_digit_{protocol}_backspace"),
            InlineKeyboardButton("✅ OK", callback_data=f"vpn_digit_{protocol}_ok")
        ]
        keyboard.append(row4)

        # Baris 5: Batal
        row5 = [
            InlineKeyboardButton("❌ Batal", callback_data=f"vpn_menu_{protocol}")
        ]
        keyboard.append(row5)

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di vpn_create_custom_start: {e}")

async def vpn_handle_digit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input digit untuk custom duration"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # ~ PARSE CALLBACK DATA
        # Format: vpn_digit_{protocol}_{digit}
        data = query.data.replace("vpn_digit_", "")
        parts = data.split("_", 1)

        if len(parts) < 2:
            await query.answer("❌ Data tidak valid!", show_alert=True)
            return

        protocol = parts[0]
        action = parts[1]

        # ~ SIMPAN PROTOCOL KE CONTEXT
        context.user_data['vpn_protocol'] = protocol

        # ~ HANDLE ACTION
        if action == "backspace":
            # Hapus 1 karakter terakhir
            current = context.user_data.get('vpn_days_input', '')
            if len(current) > 0:
                context.user_data['vpn_days_input'] = current[:-1]
            else:
                await query.answer("⚠️ Tidak ada yang dihapus!", show_alert=True)
                return

        elif action == "ok":
            # ~ OK: proses durasi yang sudah diinput
            days_input = context.user_data.get('vpn_days_input', '')
            if not days_input:
                await query.answer("❌ Masukkan durasi terlebih dahulu!", show_alert=True)
                return

            days = int(days_input)
            if days < VPN_MIN_DAYS or days > VPN_MAX_DAYS:
                await query.answer(f"❌ Durasi harus antara {VPN_MIN_DAYS}-{VPN_MAX_DAYS} hari!", show_alert=True)
                return

            # ~ LANJUT KE INPUT USERNAME
            await show_username_input(update, context, protocol, days)
            return

        else:
            # ~ TAMBAHKAN DIGIT
            current = context.user_data.get('vpn_days_input', '')
            if len(current) >= 2:
                await query.answer("⚠️ Maksimal 2 digit!", show_alert=True)
                return
            context.user_data['vpn_days_input'] = current + action

        # ~ UPDATE TAMPILAN
        days_input = context.user_data.get('vpn_days_input', '')
        display_days = days_input if days_input else "___"

        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30
        total_price = price_per_day * int(days_input) if days_input else 0

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔨 CREATE {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📅 Masa aktif: {display_days} hari\n"
            f"💰 Total: Rp {total_price:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"-- Harga per hari: Rp {price_per_day:,.0f}\n"
            f"📝 Masukkan durasi (1-{VPN_MAX_DAYS} hari):\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )

        keyboard = []

        # Baris 1: 1 2 3
        row1 = []
        for i in range(1, 4):
            row1.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{protocol}_{i}"))
        keyboard.append(row1)

        # Baris 2: 4 5 6
        row2 = []
        for i in range(4, 7):
            row2.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{protocol}_{i}"))
        keyboard.append(row2)

        # Baris 3: 7 8 9
        row3 = []
        for i in range(7, 10):
            row3.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{protocol}_{i}"))
        keyboard.append(row3)

        # Baris 4: 0 | Hapus | OK
        row4 = [
            InlineKeyboardButton("0", callback_data=f"vpn_digit_{protocol}_0"),
            InlineKeyboardButton("⌫ Hapus", callback_data=f"vpn_digit_{protocol}_backspace"),
            InlineKeyboardButton("✅ OK", callback_data=f"vpn_digit_{protocol}_ok")
        ]
        keyboard.append(row4)

        # Baris 5: Batal
        row5 = [
            InlineKeyboardButton("❌ Batal", callback_data=f"vpn_menu_{protocol}")
        ]
        keyboard.append(row5)

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di vpn_handle_digit: {e}")
        import traceback
        traceback.print_exc()

async def process_duration(update: Update, context: ContextTypes.DEFAULT_TYPE, days: int):
    """Proses durasi yang dipilih, lanjut ke input username dengan tombol AUTO"""
    try:
        query = update.callback_query
        if not query:
            return
        
        print("🔍 process_duration CALLED!")
        print(f"📝 Days: {days}")
        
        context.user_data['vpn_days'] = days
        context.user_data['vpn_waiting_username'] = True
        context.user_data['state'] = 'VPN_INPUT_USERNAME'
        
        protocol = context.user_data.get('vpn_protocol', 'vmess')
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30
        total_price = price_per_day * days
        
        context.user_data['vpn_price'] = total_price
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔨 CREATE {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📅 Masa aktif: {days} hari\n"
            f"💰 Total harga: Rp {total_price:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"👤 Masukkan username yang diinginkan:\n"
            f"• Minimal 4 karakter\n"
            f"• Hanya huruf, angka, dan underscore\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Atau klik tombol di bawah untuk AUTO generate:\n"
        )
        
        keyboard = [
            [
                InlineKeyboardButton("AUTO", callback_data="vpn_auto_username"),
                InlineKeyboardButton("Batal", callback_data="vpn_cancel_create")
            ]
        ]
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
    except Exception as e:
        print(f"❌ Error di process_duration: {e}")
        import traceback
        traceback.print_exc()

async def vpn_auto_username(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle tombol AUTO generate username
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        
        # 🔥 CEK APAKAH SEDANG DALAM SESI VPN
        if not context.user_data.get('vpn_waiting_username'):
            await query.answer("⚠️ Sesi tidak valid!", show_alert=True)
            return
        
        if context.user_data.get('state') != 'VPN_INPUT_USERNAME':
            await query.answer("⚠️ Sesi tidak valid!", show_alert=True)
            return
        
        protocol = context.user_data.get('vpn_protocol')
        days = context.user_data.get('vpn_days')
        total_price = context.user_data.get('vpn_price')
        
        if not protocol or not days or not total_price:
            await query.edit_message_text(
                "❌ Data session hilang! Silakan mulai dari awal.\n"
                "Klik /menu untuk kembali ke menu utama."
            )
            context.user_data.clear()
            return
        
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        
        # 🔥 GENERATE USERNAME OTOMATIS
        max_attempts = 10
        for attempt in range(max_attempts):
            username = generate_custom_username(protocol)
            
            # CEK APAKAH SUDAH DIPAKAI
            all_accounts = load_vpn_accounts()
            used = False
            for uid, acc_list in all_accounts.items():
                for acc in acc_list:
                    if acc.get("username") == username:
                        used = True
                        break
                if used:
                    break
            
            if not used:
                break
        else:
            # FALLBACK
            username = f"{protocol}_{int(time.time()) % 10000}"
        
        context.user_data['vpn_username'] = username
        
        # 🔥 TAMPILKAN KONFIRMASI
        user_balance = get_balance(user_id)
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  ✅ KONFIRMASI CREATE\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Protokol : {protocol_name}\n"
            f"👤 Username : `{username}`\n"
            f"📅 Durasi   : {days} hari\n"
            f"💰 Harga    : Rp {total_price:,.0f}\n"
            f"💳 Saldo    : Rp {user_balance:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Saldo akan dipotong jika lanjut.\n\n"
            f"Lanjutkan?"
        )
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Ya, Lanjut", callback_data="vpn_confirm_yes"),
                InlineKeyboardButton("❌ Batal", callback_data="vpn_confirm_no")
            ]
        ]
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        
    except Exception as e:
        print(f"❌ Error di vpn_auto_username: {e}")
        import traceback
        traceback.print_exc()
        await query.edit_message_text(f"❌ Gagal: {str(e)[:200]}")

async def vpn_cancel_create(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Batalkan proses create"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        protocol = context.user_data.get('vpn_protocol', 'vmess')
        context.user_data.clear()
        
        await query.edit_message_text(
            f"❌ Create dibatalkan.\n\n"
            f"Klik /menu untuk kembali ke menu utama."
        )
        
    except Exception as e:
        print(f"❌ Error di vpn_cancel_create: {e}")

async def show_username_input(update: Update, context: ContextTypes.DEFAULT_TYPE, protocol: str, days: int):
    """Tampilkan input username - dengan 2 opsi AUTO"""
    try:
        query = update.callback_query
        if not query:
            return

        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30
        total_price = price_per_day * days

        # 🔥 SIMPAN KE CONTEXT
        context.user_data['vpn_protocol'] = protocol
        context.user_data['vpn_days'] = days
        context.user_data['vpn_price'] = total_price
        context.user_data['vpn_waiting_username'] = True
        context.user_data['state'] = 'VPN_INPUT_USERNAME'

        # 🔥 AMBIL NAMA TELEGRAM USER
        user = query.from_user
        telegram_name = user.full_name or user.username or ""
        
        import re
        clean_name = re.sub(r'[^a-zA-Z0-9]', '', telegram_name)
        clean_name = clean_name.lower()
        
        # 🔥 VALIDASI: CEK APAKAH NAMA TERSEDIA
        has_valid_name = False
        if clean_name and len(clean_name) >= 2:
            has_valid_name = True
            if len(clean_name) > 10:
                clean_name = clean_name[:10]
        else:
            clean_name = "user"
            has_valid_name = False

        # 🔥 SIMPAN KE CONTEXT
        context.user_data['vpn_telegram_name'] = clean_name
        context.user_data['vpn_has_valid_name'] = has_valid_name

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔨 CREATE {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📅 Masa aktif: {days} hari\n"
            f"💰 Total harga: Rp {total_price:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Pilih metode pembuatan username:\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🎲 AUTO => Random username\n"
        )

        # 🔥 TAMPILKAN OPSI NAMA TELEGRAM HANYA JIKA VALID
        if has_valid_name:
            text += f"👤 Nama Telegram => {protocol}_{clean_name}\n"
        else:
            text += f"⚠️ Nama Telegram tidak tersedia (otomatis AUTO)\n"

        text += (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Atau ketik manual username yang diinginkan:\n"
            f"• Minimal 4 karakter\n"
            f"• Hanya huruf & angka\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )

        # 🔥 BUAT KEYBOARD
        keyboard = []
        
        # Baris 1: AUTO Random
        auto_row = [InlineKeyboardButton("🎲 AUTO", callback_data="vpn_auto_random")]
        
        # 🔥 TAMBAHKAN TOMBOL NAMA TELEGRAM HANYA JIKA VALID
        if has_valid_name:
            auto_row.append(InlineKeyboardButton(f"👤 {clean_name}", callback_data="vpn_auto_telegram"))
        
        keyboard.append(auto_row)
        keyboard.append([InlineKeyboardButton("❌ Batal", callback_data="vpn_cancel_create")])

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di show_username_input: {e}")
        import traceback
        traceback.print_exc()

async def vpn_auto_random(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle tombol AUTO (random username)
    Format: {protocol}_{random_digits}
    Contoh: vmess_4729
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        
        # 🔥 CEK SESI
        if not context.user_data.get('vpn_waiting_username'):
            await query.answer("⚠️ Sesi tidak valid!", show_alert=True)
            return
        
        if context.user_data.get('state') != 'VPN_INPUT_USERNAME':
            await query.answer("⚠️ Sesi tidak valid!", show_alert=True)
            return
        
        protocol = context.user_data.get('vpn_protocol')
        days = context.user_data.get('vpn_days')
        total_price = context.user_data.get('vpn_price')
        
        if not protocol or not days or not total_price:
            await query.edit_message_text(
                "❌ Data session hilang! Silakan mulai dari awal."
            )
            context.user_data.clear()
            return
        
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        
        # 🔥 GENERATE RANDOM USERNAME
        max_attempts = 10
        for attempt in range(max_attempts):
            username = generate_custom_username(protocol)  # Tanpa nama Telegram
            if not is_username_used(username):
                break
        else:
            username = f"{protocol}_{int(time.time()) % 10000}"
        
        context.user_data['vpn_username'] = username
        
        # 🔥 TAMPILKAN KONFIRMASI
        user_balance = get_balance(user_id)
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  ✅ KONFIRMASI CREATE\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Protokol : {protocol_name}\n"
            f"👤 Username : `{username}` ( AUTO )\n"
            f"📅 Durasi   : {days} hari\n"
            f"💰 Harga    : Rp {total_price:,.0f}\n"
            f"💳 Saldo    : Rp {user_balance:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"⚠️ Saldo akan dipotong jika lanjut.\n\n"
            f"Lanjutkan?"
        )
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Ya, Lanjut", callback_data="vpn_confirm_yes"),
                InlineKeyboardButton("❌ Batal", callback_data="vpn_confirm_no")
            ]
        ]
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        
    except Exception as e:
        print(f"❌ Error di vpn_auto_random: {e}")
        import traceback
        traceback.print_exc()
        await query.edit_message_text(f"❌ Gagal: {str(e)[:200]}")

async def vpn_auto_telegram(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle tombol "Gunakan nama telegram"
    Format: {protocol}_{nama_telegram}
    Contoh: vmess_awan
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        
        # 🔥 CEK SESI
        if not context.user_data.get('vpn_waiting_username'):
            await query.answer("⚠️ Sesi tidak valid!", show_alert=True)
            return
        
        if context.user_data.get('state') != 'VPN_INPUT_USERNAME':
            await query.answer("⚠️ Sesi tidak valid!", show_alert=True)
            return
        
        protocol = context.user_data.get('vpn_protocol')
        days = context.user_data.get('vpn_days')
        total_price = context.user_data.get('vpn_price')
        
        if not protocol or not days or not total_price:
            await query.edit_message_text(
                "❌ Data session hilang! Silakan mulai dari awal."
            )
            context.user_data.clear()
            return
        
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        
        # 🔥 CEK APAKAH NAMA TELEGRAM VALID
        has_valid_name = context.user_data.get('vpn_has_valid_name', False)
        clean_name = context.user_data.get('vpn_telegram_name', 'user')
        
        if not has_valid_name:
            # 🔥 FALLBACK KE AUTO
            await query.answer("⚠️ Nama Telegram tidak tersedia! Menggunakan AUTO...", show_alert=True)
            
            # Generate random username
            max_attempts = 10
            for attempt in range(max_attempts):
                username = generate_custom_username(protocol)
                if not is_username_used(username):
                    break
            else:
                username = f"{protocol}_{int(time.time()) % 10000}"
            
            context.user_data['vpn_username'] = username
            
            # Tampilkan konfirmasi dengan keterangan
            user_balance = get_balance(user_id)
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  ⚠️ NAMA TELEGRAM TIDAK TERSEDIA\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Maaf, username Telegram Anda tidak tersedia.\n"
                f"Otomatis menggunakan AUTO Random.\n\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  ✅ KONFIRMASI CREATE\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"📌 Protokol : {protocol_name}\n"
                f"👤 Username : `{username}` ( AUTO )\n"
                f"📅 Durasi   : {days} hari\n"
                f"💰 Harga    : Rp {total_price:,.0f}\n"
                f"💳 Saldo    : Rp {user_balance:,.0f}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Saldo akan dipotong jika lanjut.\n\n"
                f"Lanjutkan?"
            )
            
            keyboard = [
                [
                    InlineKeyboardButton("✅ Ya, Lanjut", callback_data="vpn_confirm_yes"),
                    InlineKeyboardButton("❌ Batal", callback_data="vpn_confirm_no")
                ]
            ]
            
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
            return
        
        # 🔥 GENERATE USERNAME DENGAN NAMA TELEGRAM
        max_attempts = 10
        for attempt in range(max_attempts):
            username = f"{protocol}_{clean_name}"
            if not is_username_used(username):
                break
            # Kalau dipakai, tambahkan angka
            if attempt == max_attempts - 1:
                username = f"{protocol}_{clean_name}_{int(time.time()) % 100}"
        
        context.user_data['vpn_username'] = username
        
        # 🔥 TAMPILKAN KONFIRMASI
        user_balance = get_balance(user_id)
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  ✅ KONFIRMASI CREATE\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Protokol : {protocol_name}\n"
            f"👤 Username : `{username}`\n"
            f"📅 Durasi   : {days} hari\n"
            f"💰 Harga    : Rp {total_price:,.0f}\n"
            f"💳 Saldo    : Rp {user_balance:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Saldo akan dipotong jika lanjut.\n\n"
            f"Lanjutkan?"
        )
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Ya, Lanjut", callback_data="vpn_confirm_yes"),
                InlineKeyboardButton("❌ Batal", callback_data="vpn_confirm_no")
            ]
        ]
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        
    except Exception as e:
        print(f"❌ Error di vpn_auto_telegram: {e}")
        import traceback
        traceback.print_exc()
        await query.edit_message_text(f"❌ Gagal: {str(e)[:200]}")

async def vpn_cancel_create(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Batalkan proses create"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        protocol = context.user_data.get('vpn_protocol', 'vmess')
        context.user_data.clear()
        
        await query.edit_message_text(
            f"❌ Create dibatalkan.\n\n"
            f"Klik /menu untuk kembali ke menu utama."
        )
        
    except Exception as e:
        print(f"❌ Error di vpn_cancel_create: {e}")

async def vpn_handle_username(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input username - HANYA jika sedang dalam sesi VPN"""
    
    # 🔥 GUARD
    if not context.user_data.get('vpn_waiting_username'):
        return
    if context.user_data.get('state') != 'VPN_INPUT_USERNAME':
        return
    if not context.user_data.get('vpn_protocol'):
        return
    
    print(f"🔍 vpn_handle_username CALLED!")
    print(f"📝 User input: {update.message.text}")
    
    try:
        user_input = update.message.text.strip()
        user_id = update.effective_user.id
        
        # 🔥 CEK BATAL
        if user_input.upper() == "BATAL":
            await update.message.reply_text("❌ Create dibatalkan.")
            context.user_data.clear()
            return
        
        # 🔥 AMBIL DATA DARI CONTEXT
        protocol = context.user_data.get('vpn_protocol')
        days = context.user_data.get('vpn_days')
        total_price = context.user_data.get('vpn_price')
        
        if not protocol or not days or not total_price:
            await update.message.reply_text(
                "❌ Data session hilang! Silakan mulai dari awal.\n"
                "Klik /menu untuk kembali ke menu utama."
            )
            context.user_data.clear()
            return
        
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        
        # 🔥 GENERATE ATAU VALIDASI USERNAME
        import re
        
        if user_input.upper() == "AUTO":
            # 🔥 GENERATE USERNAME OTOMATIS
            # Format: {protocol}_{random_digits}
            max_attempts = 10
            for attempt in range(max_attempts):
                username = generate_custom_username(protocol)
                
                # 🔥 CEK APAKAH USERNAME SUDAH DIPAKAI
                all_accounts = load_vpn_accounts()
                used = False
                for uid, acc_list in all_accounts.items():
                    for acc in acc_list:
                        if acc.get("username") == username:
                            used = True
                            break
                    if used:
                        break
                
                if not used:
                    break
                # Kalau sudah dipakai, loop lagi
            else:
                # 🔥 FALLBACK: tambahkan timestamp
                username = f"{protocol}_{int(time.time()) % 10000}"
            
        else:
            # Validasi username manual
            if not re.match(r'^[a-zA-Z0-9_]{4,20}$', user_input):
                await update.message.reply_text(
                    f"❌ Username tidak valid!\n\n"
                    f"• Minimal 4 karakter\n"
                    f"• Maksimal 20 karakter\n"
                    f"• Hanya huruf, angka, dan underscore\n\n"
                    f"Contoh: `user123` atau `my_vpn`\n\n"
                    f"Ketik *AUTO* untuk generate otomatis\n"
                    f"Ketik *BATAL* untuk membatalkan.",
                    parse_mode='Markdown'
                )
                return
            
            # CEK APAKAH USERNAME SUDAH DIPAKAI
            all_accounts = load_vpn_accounts()
            for uid, acc_list in all_accounts.items():
                for acc in acc_list:
                    if acc.get("username") == user_input:
                        await update.message.reply_text(
                            f"⚠️ Username `{user_input}` sudah dipakai!\n\n"
                            f"Silakan pilih username lain atau ketik *AUTO*.",
                            parse_mode='Markdown'
                        )
                        return
            
            username = user_input
        
        context.user_data['vpn_username'] = username
        
        # 🔥 TAMPILKAN KONFIRMASI
        user_balance = get_balance(user_id)
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  ✅ KONFIRMASI CREATE\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Protokol : {protocol_name}\n"
            f"👤 Username : `{username}`\n"
            f"📅 Durasi   : {days} hari\n"
            f"💰 Harga    : Rp {total_price:,.0f}\n"
            f"💳 Saldo    : Rp {user_balance:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Saldo akan dipotong jika lanjut.\n\n"
            f"Lanjutkan?"
        )
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Ya, Lanjut", callback_data="vpn_confirm_yes"),
                InlineKeyboardButton("❌ Batal", callback_data="vpn_confirm_no")
            ]
        ]
        
        await update.message.reply_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        
    except Exception as e:
        print(f"❌ Error di vpn_handle_username: {e}")
        import traceback
        traceback.print_exc()
        await update.message.reply_text(f"❌ Terjadi kesalahan: {str(e)[:100]}\nSilakan coba lagi.")

async def vpn_select_duration(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle input digit untuk custom duration
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        action = query.data

        # ~ HANDLE DIGIT
        if action.startswith("vpn_digit_"):
            digit = action.replace("vpn_digit_", "")

            if digit == "backspace":
                # Hapus 1 karakter terakhir
                current = context.user_data.get('vpn_days_input', '')
                if len(current) > 0:
                    context.user_data['vpn_days_input'] = current[:-1]
            elif digit == "ok":
                # ~ OK: proses durasi yang sudah diinput
                days_input = context.user_data.get('vpn_days_input', '')
                if days_input:
                    days = int(days_input)
                    if days < VPN_MIN_DAYS or days > VPN_MAX_DAYS:
                        await query.answer(f"❌ Durasi harus antara {VPN_MIN_DAYS}-{VPN_MAX_DAYS} hari!", show_alert=True)
                        return
                    await process_duration(update, context, days)
                else:
                    await query.answer("❌ Masukkan durasi terlebih dahulu!", show_alert=True)
                return
            else:
                # ~ TAMBAHKAN DIGIT
                current = context.user_data.get('vpn_days_input', '')
                if len(current) < 2:  # Maksimal 2 digit
                    context.user_data['vpn_days_input'] = current + digit
                else:
                    await query.answer("⚠️ Maksimal 2 digit!", show_alert=True)
                    return

            # ~ UPDATE TAMPILAN DENGAN DURASI SAAT INI
            days_input = context.user_data.get('vpn_days_input', '')
            display_days = days_input if days_input else "___"

            protocol = context.user_data.get('vpn_protocol', 'vmess')
            protocol_name = VPN_NAMES.get(protocol, protocol.upper())
            price_per_day = VPN_PRICES.get(protocol, 10000) // 30

            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  🔨 CREATE {protocol_name} (CUSTOM)\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📅 Masa aktif: {display_days} hari\n"
                f"💰 Total: Rp {price_per_day * int(days_input) if days_input else 0:,.0f}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"-- Harga per hari: Rp {price_per_day:,.0f}\n"
                f"📝 Masukkan durasi (1-{VPN_MAX_DAYS} hari):\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━"
            )

            # ~ KEYBOARD SAMA
            keyboard = []

            row1 = []
            for i in range(1, 4):
                row1.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{i}"))
            keyboard.append(row1)

            row2 = []
            for i in range(4, 7):
                row2.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{i}"))
            keyboard.append(row2)

            row3 = []
            for i in range(7, 10):
                row3.append(InlineKeyboardButton(str(i), callback_data=f"vpn_digit_{i}"))
            keyboard.append(row3)

            row4 = [
                InlineKeyboardButton("0", callback_data="vpn_digit_0"),
                InlineKeyboardButton("⌫ Hapus", callback_data="vpn_digit_backspace"),
                InlineKeyboardButton("✅ OK", callback_data="vpn_digit_ok")
            ]
            keyboard.append(row4)

            row5 = [
                InlineKeyboardButton("7 Hari", callback_data="vpn_duration_7"),
                InlineKeyboardButton("15 Hari", callback_data="vpn_duration_15"),
                InlineKeyboardButton("30 Hari", callback_data="vpn_duration_30")
            ]
            keyboard.append(row5)

            row6 = [
                InlineKeyboardButton("❌ Batal", callback_data=f"vpn_menu_{protocol}")
            ]
            keyboard.append(row6)

            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
            return

        # ~ HANDLE QUICK PICK (7, 15, 30)
        if action.startswith("vpn_duration_"):
            days = int(action.replace("vpn_duration_", ""))
            await process_duration(update, context, days)
            return

    except Exception as e:
        print(f"❌ Error di vpn_select_duration: {e}")
        return ConversationHandler.END

async def process_duration(update: Update, context: ContextTypes.DEFAULT_TYPE, days: int):
    """
    Proses durasi yang dipilih, lanjut ke input username
    """
    try:
        query = update.callback_query
        if not query:
            return

        context.user_data['vpn_days'] = days

        protocol = context.user_data.get('vpn_protocol', 'vmess')
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30
        total_price = price_per_day * days

        context.user_data['vpn_price'] = total_price

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔨 CREATE {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📅 Masa aktif: {days} hari\n"
            f"💰 Total harga: Rp {total_price:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"👤 Masukkan username yang diinginkan\n"
            f"• Minimal 4 karakter\n"
            f"• Hanya huruf, angka, dan underscore\n"
            f"• Ketik *AUTO* untuk generate otomatis\n\n"
            f"Ketik *BATAL* untuk membatalkan."
        )

        await query.edit_message_text(
            text,
            parse_mode='Markdown'
        )
        return VPN_INPUT_USERNAME

    except Exception as e:
        print(f"❌ Error di process_duration: {e}")
        return ConversationHandler.END

async def vpn_input_username(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input username, lalu konfirmasi"""
    try:
        user_input = update.message.text.strip()
        user_id = update.effective_user.id

        # ~ CEK BATAL
        if user_input.upper() == "BATAL":
            await update.message.reply_text("❌ Create dibatalkan.")
            context.user_data.clear()
            return ConversationHandler.END

        # ~ CEK DATA DI CONTEXT
        protocol = context.user_data.get('vpn_protocol')
        days = context.user_data.get('vpn_days')
        total_price = context.user_data.get('vpn_price')

        if not protocol or not days or not total_price:
            await update.message.reply_text(
                "❌ Data session hilang! Silakan mulai dari awal.\n"
                "Klik /menu untuk kembali ke menu utama."
            )
            context.user_data.clear()
            return ConversationHandler.END

        protocol_name = VPN_NAMES.get(protocol, protocol.upper())

        # ~ GENERATE ATAU VALIDASI USERNAME
        import re

        if user_input.upper() == "AUTO":
            username = f"{protocol}_{user_id}_{int(time.time())}"
        else:
            # Validasi username
            if not re.match(r'^[a-zA-Z0-9_]{4,20}$', user_input):
                await update.message.reply_text(
                    f"❌ Username tidak valid!\n\n"
                    f"• Minimal 4 karakter\n"
                    f"• Maksimal 20 karakter\n"
                    f"• Hanya huruf, angka, dan underscore\n\n"
                    f"Contoh: `user123` atau `my_vpn`\n\n"
                    f"Ketik *AUTO* untuk generate otomatis\n"
                    f"Ketik *BATAL* untuk membatalkan.",
                    parse_mode='Markdown'
                )
                return VPN_INPUT_USERNAME

            # ~ CEK APAKAH USERNAME SUDAH DIPAKAI
            all_accounts = load_vpn_accounts()
            for uid, acc_list in all_accounts.items():
                for acc in acc_list:
                    if acc.get("username") == user_input:
                        await update.message.reply_text(
                            f"⚠️ Username `{user_input}` sudah dipakai!\n\n"
                            f"Silakan pilih username lain atau ketik *AUTO*.",
                            parse_mode='Markdown'
                        )
                        return VPN_INPUT_USERNAME

            username = user_input

        context.user_data['vpn_username'] = username

        # ~ TAMPILKAN KONFIRMASI
        user_balance = get_balance(user_id)

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  ✅ KONFIRMASI CREATE\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Protokol : {protocol_name}\n"
            f"👤 Username : `{username}`\n"
            f"📅 Durasi   : {days} hari\n"
            f"💰 Harga    : Rp {total_price:,.0f}\n"
            f"💳 Saldo    : Rp {user_balance:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Saldo akan dipotong jika lanjut.\n\n"
            f"Lanjutkan?"
        )

        keyboard = [
            [
                InlineKeyboardButton("✅ Ya, Lanjut", callback_data="vpn_confirm_yes"),
                InlineKeyboardButton("❌ Batal", callback_data="vpn_confirm_no")
            ]
        ]

        await update.message.reply_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        return VPN_CONFIRM

    except Exception as e:
        print(f"❌ Error di vpn_input_username: {e}")
        import traceback
        traceback.print_exc()
        await update.message.reply_text(f"❌ Terjadi kesalahan: {str(e)[:100]}\nSilakan coba lagi.")
        return ConversationHandler.END

async def vpn_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Konfirmasi dan eksekusi create VPN"""
    try:
        print("🔍 VPN_CONFIRM CALLED!")
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        print(f"🔍 vpn_confirm called with data: {query.data}")
        
        if query.data == "vpn_confirm_no":
            await query.edit_message_text("❌ Create dibatalkan.")
            context.user_data.clear()
            return
        
        # ~ AMBIL DATA DARI CONTEXT
        user_id = query.from_user.id
        user_name = query.from_user.full_name or "Unknown"
        protocol = context.user_data.get('vpn_protocol')
        days = context.user_data.get('vpn_days')
        username = context.user_data.get('vpn_username')
        total_price = context.user_data.get('vpn_price')
        
        # ~ VALIDASI DATA
        if not protocol or not days or not username or not total_price:
            await query.edit_message_text(
                "❌ Data session hilang! Silakan mulai dari awal.\n"
                "Klik /menu untuk kembali ke menu utama."
            )
            context.user_data.clear()
            return
        
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        
        print(f"📝 Creating {protocol_name} for user {user_id}: {username}, {days} days, Rp {total_price}")
        
        # ~ CEK SALDO
        balance = get_balance(user_id)
        if balance < total_price:
            await query.edit_message_text(
                f"❌ Saldo tidak cukup!\n\n"
                f"💰 Harga: Rp {total_price:,.0f}\n"
                f"💳 Saldo: Rp {balance:,.0f}\n"
                f"🔻 Kurang: Rp {total_price - balance:,.0f}"
            )
            context.user_data.clear()
            return
        
        # ~ LOADING
        await query.edit_message_text(
            f"⏳ Akun {protocol_name} kamu sedang dibuat..."
        )
        
        # ~ KHUSUS SSH: generate password
        ssh_password = None
        if protocol == "ssh":
            ssh_password = generate_ssh_password()
        
        # ~ PANGGIL SCRIPT REMOTE
        quota = VPN_QUOTA
        ip_limit = VPN_IP_LIMIT
        result = await create_vpn_remote(protocol, username, days, quota, ip_limit, ssh_password)
        
        print(f"📡 Remote result: {result}")
        
        if not result.get("success"):
            error = result.get("error", "Unknown error")
            output = result.get("output", "")
            
            try:
                data = json.loads(output)
                error_msg = data.get("message", error)
            except:
                error_msg = error
            
            await query.edit_message_text(
                f"❌ Gagal membuat akun {protocol_name}!\n\n"
                f"Error: {error_msg}\n\n"
                f"Silakan coba lagi."
            )
            context.user_data.clear()
            return
        
        output = result.get("output", "")
        print(f"✅ Output: {output[:200]}...")
        
        try:
            data = json.loads(output)
        except json.JSONDecodeError:
            await query.edit_message_text(
                f"❌ Gagal parse response!\n\n{output[:500]}"
            )
            context.user_data.clear()
            return
        
        if data.get("status") == "error":
            await query.edit_message_text(
                f"❌ Gagal membuat akun!\n\nError: {data.get('message', 'Unknown error')}"
            )
            context.user_data.clear()
            return
        
        # ~ POTONG SALDO
        deduct_balance(user_id, total_price)
        new_balance = get_balance(user_id)
        
        # ~ AMBIL DATA DARI JSON
        vpn_username = data.get("username", username)
        domain = data.get("domain", "sg1.servpanel.biz.id")
        expired = data.get("expired_readable", data.get("expired", "Unknown"))
        
        # ~ SIMPAN KE DATABASE
        account = {
            "protocol": protocol,
            "username": vpn_username,
            "host": domain,
            "status": "active",
            "expired_at": expired,
            "type": "paid",
            "days": days,
            "price": total_price,
            "remote_output": output
        }
        
        # ============================================================
        # ~ FORMAT OUTPUT SESUAI PROTOKOL (SSH/VMESS/VLESS/TROJAN)
        # ============================================================
        
        if protocol == "ssh":
            ssh_password = data.get("password", ssh_password)
            quota = data.get("quota", "100 GB")
            ip_limit = data.get("iplimit", "1")
            port_openssh = data.get("port_openssh", "22")
            port_dropbear = data.get("port_dropbear", "109, 143")
            port_ssh_ws = data.get("port_ssh_ws", "80, 8080, 2086, 8880")
            port_ssl = data.get("port_ssl", "443, 8443")
            port_udp = data.get("port_udp", "1-65535")
            port_dns = data.get("port_dns", "53, 2222")
            port_badvpn = data.get("port_badvpn", "7100, 7300")
            payload = data.get("payload", "GET / HTTP/1.1[crlf]Host: [host][crlf]Upgrade: websocket[crlf][crlf]")
            slowdns_ns = data.get("slowdns_ns", "shshs.kosong")
            slowdns_pubkey = data.get("slowdns_pubkey", "")
            
            account["password"] = ssh_password
            
            text = (
    f"━━━━━━━━━━━━━━━━━━━━━━\n"
    f"SSH PREMIUM Berhasil Dibuat\n"
    f"━━━━━━━━━━━━━━━━━━━━━━\n"
    f"ACCOUNT PREMIUM DETAILS\n"
    f"━━━━━━━━━━━━━━━━━━━━━━\n"
    f"Username    : {vpn_username}\n"
    f"Password    : {ssh_password}\n"
    f"Host/IP     : {domain}\n"
    f"Expired     : {expired}\n"
    f"━━━━━━━━━━━━━━━━━━━━━━\n"
    f"[ LIST PORT AKTIF ]\n"
    f"OpenSSH     : {port_openssh}\n"
    f"Dropbear    : {port_dropbear}\n"
    f"SSH WS      : {port_ssh_ws}\n"
    f"SSL/TLS     : {port_ssl}\n"
    f"SSH UDP     : {port_udp}\n"
    f"DNS         : {port_dns}\n"
    f"BadVPN      : {port_badvpn}\n"
    f"━━━━━━━━━━━━━━━━━━━━━━\n"
    f"[ PAYLOAD WS STANDAR ]\n"
    f"{payload}\n"
    f"━━━━━━━━━━━━━━━━━━━━━━\n"
    f"[ PAYLOAD WS + ENHANCED ]\n"
    f"GET /cdn-cgi/trace HTTP/1.1[crlf]Host: your.bug.com[crlf]Connection: Keep-Alive[crlf][crlf]PATCH / HTTP/1.1[crlf]Host: {domain}[crlf]Upgrade: websocket[crlf][crlf]\n"
    f"━━━━━━━━━━━━━━━━━━━━━━\n"
)
            
        elif protocol == "vmess":
            uuid = data.get("uuid", "")
            port_tls = data.get("port_tls", "443, 8443")
            port_http = data.get("port_http", "80, 8080, 2082, 2086, 8880")
            port_gprc = data.get("port_gprc", "443")
            path = data.get("path", "/vmess")
            service_name = data.get("service_name", "vmess-grpc")
            link_tls = data.get("link_tls", "")
            link_http = data.get("link_http", "")
            link_grpc = data.get("link_grpc", "")
            
            account["uuid"] = uuid
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"VMess PREMIUM Berhasil Dibuat\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"ACCOUNT PREMIUM DETAILS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Username : {vpn_username}\n"
                f"UUID     : {uuid}\n"
                f"Host/IP  : {domain}\n"
                f"Expired  : {expired}\n"
                f"Durasi   : {days} hari\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"[ LIST PORT AKTIF ]\n"
                f"Port TLS   : {port_tls}\n"
                f"Port HTTP  : {port_http}\n"
                f"Port gRPC  : {port_gprc}\n"
                f"Alter ID   : 0\n"
                f"Security   : auto\n"
                f"Network    : ws\n"
                f"Path       : {path}\n"
                f"Service    : {service_name}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"❐ TLS URL :\n{link_tls}\n\n"
                f"❐ HTTP URL :\n{link_http}\n\n"
                f"❐ gRPC URL :\n{link_grpc}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
            )
            
        elif protocol == "vless":
            uuid = data.get("uuid", "")
            port_tls = data.get("port_tls", "443, 8443")
            port_http = data.get("port_http", "80, 8080, 2082, 2086, 8880")
            port_gprc = data.get("port_gprc", "443")
            path = data.get("path", "/vless")
            service_name = data.get("service_name", "vless-grpc")
            link_tls = data.get("link_tls", "")
            link_http = data.get("link_http", "")
            link_grpc = data.get("link_grpc", "")
            
            account["uuid"] = uuid
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"VLess PREMIUM Berhasil dibuat\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"ACCOUNT PREMIUM DETAILS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Username  : {vpn_username}\n"
                f"UUID      : {uuid}\n"
                f"Host/IP   : {domain}\n"
                f"Expired   : {expired}\n"
                f"Durasi    : {days} hari\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"[ LIST PORT AKTIF ]\n"
                f"Port TLS   : {port_tls}\n"
                f"Port HTTP  : {port_http}\n"
                f"Port gRPC  : {port_gprc}\n"
                f"Alter ID   : 0\n"
                f"Security   : auto\n"
                f"Network    : ws\n"
                f"Path       : {path}\n"
                f"Service    : {service_name}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"❐ TLS URL :\n{link_tls}\n\n"
                f"❐ HTTP URL :\n{link_http}\n\n"
                f"❐ gRPC URL :\n{link_grpc}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
            )
            
        elif protocol == "trojan":
            password = data.get("password", data.get("uuid", ""))
            port_tls = data.get("port_tls", "443, 8443")
            port_http = data.get("port_http", "80, 8080, 2082, 2086, 8880")
            port_gprc = data.get("port_gprc", "443")
            path = data.get("path", "/trojan-ws")
            service_name = data.get("service_name", "trojan-grpc")
            
            link_tls_ws = data.get("link_tls_ws") or data.get("link_ws_tls") or f"trojan://{password}@{domain}:443?security=tls&type=ws&path={path}#{vpn_username}"
            link_http_ws = data.get("link_http_ws") or data.get("link_ws_http") or f"trojan://{password}@{domain}:80?security=none&type=ws&path={path}#{vpn_username}"
            link_grpc = data.get("link_grpc", f"trojan://{password}@{domain}:443?security=tls&type=grpc&serviceName={service_name}#{vpn_username}")
            
            account["password"] = password
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"TRojan PREMIUM Berhasil dibuat\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"ACCOUNT PREMIUM DETAILS\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Username  : {vpn_username}\n"
                f"Password  : {password}\n"
                f"Host/IP   : {domain}\n"
                f"Expired   : {expired}\n"
                f"Durasi    : {days} hari\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"[ LIST PORT AKTIF ]\n"
                f"Port TLS   : {port_tls}\n"
                f"Port HTTP  : {port_http}\n"
                f"Port gRPC  : {port_gprc}\n"
                f"Network    : ws / grpc\n"
                f"Path       : {path}\n"
                f"Service    : {service_name}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"❐ TLS (WS) URL :\n{link_tls_ws}\n\n"
                f"❐ gRPC URL :\n{link_grpc}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
            )
        
        # ~ SIMPAN KE DATABASE
        add_vpn_account(user_id, account)
        
        # ~ ~ ~ LOG TRANSAKSI ~ ~ ~
        print(f"🔍 SAVING LOG: {protocol_name} Create (Custom) - Rp {total_price}")
        save_log(
            user_id=user_id,
            product_name=f"{protocol_name} Create (Custom)",
            price=total_price,
            target=vpn_username,
            status="Sukses",
            error_msg="",
            user_name=user_name
        )
        print(f"✅ LOG SAVED!")
        
        keyboard = [
            [InlineKeyboardButton("📋 List Akun", callback_data="vpn_list")],
            [InlineKeyboardButton("🔙 Kembali ke Menu", callback_data=f"vpn_menu_{protocol}")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
        ]
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
        # ~ LOG KE CHANNEL
        log_text = (
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"✅ PEMBELIAN {protocol_name} BERHASIL\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Pembeli: {user_name}\n"
            f"💳 Harga: Rp {total_price:,.0f}\n"
            f"🔁 Durasi: {days} hari\n"
            f"📅 Expired: {expired}\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )
        await kirim_log_channel(context.bot, log_text)
        
        # ~ CLEAR SEMUA DATA
        context.user_data.clear()
        
    except Exception as e:
        print(f"❌ Error di vpn_confirm: {e}")
        import traceback
        traceback.print_exc()
        try:
            await query.edit_message_text(f"❌ Gagal membuat akun: {str(e)[:200]}")
        except:
            pass
        context.user_data.clear()



async def vpn_extend(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu perpanjang akun VPN - pilih akun"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        protocol = query.data.replace("vpn_extend_", "")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        user_id = query.from_user.id

        # ~ AMBIL AKUN AKTIF
        accounts = get_user_vpn_accounts(user_id)
        active = [a for a in accounts if a.get("protocol") == protocol and a.get("status") == "active"]

        if not active:
            text = f"📭 Tidak ada akun {protocol_name} aktif untuk diperpanjang."
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔨 Create", callback_data=f"vpn_create_custom_{protocol}")],
                    [InlineKeyboardButton("🔙 Kembali", callback_data=f"vpn_menu_{protocol}")]
                ]),
                parse_mode=None
            )
            return

        # ~ TAMPILKAN DAFTAR AKUN
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔄 PERPANJANG {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Pilih akun yang mau diperpanjang:\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        )

        keyboard = []

        for idx, acc in enumerate(active, 1):
            username = acc.get("username", "Unknown")
            expired = acc.get("expired_at", "Unknown")
            days_left = 0

            # ~ HITUNG SISA HARI
            try:
                from dateutil import parser
                expired_dt = parser.parse(expired)
                days_left = (expired_dt - datetime.now()).days
                if days_left < 0:
                    days_left = 0
            except:
                pass

            text += f"{idx:02d}. 👤 {username}\n"
            text += f"   📅 Exp: {expired} | ⏳ {days_left} hari tersisa\n\n"

            keyboard.append([
                InlineKeyboardButton(
                    f"🔄 Perpanjang {username}",
                    callback_data=f"vpn_extend_select_{protocol}_{acc['id']}"
                )
            ])

        keyboard.append([InlineKeyboardButton("🔙 Kembali", callback_data=f"vpn_menu_{protocol}")])

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di vpn_extend: {e}")
        await query.edit_message_text(f"❌ Error: {str(e)[:200]}")

async def vpn_extend_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pilih durasi perpanjang"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # ~ PARSE DATA
        data = query.data.replace("vpn_extend_select_", "")
        parts = data.split("_", 1)

        if len(parts) < 2:
            await query.answer("❌ Data tidak valid!", show_alert=True)
            return

        protocol = parts[0]
        account_id = parts[1]

        # ~ SIMPAN KE CONTEXT
        context.user_data['vpn_protocol'] = protocol
        context.user_data['vpn_extend_account_id'] = account_id
        context.user_data['vpn_days_input'] = ""

        # ~ AMBIL DATA AKUN
        user_id = query.from_user.id
        account = get_vpn_account(user_id, account_id)
        if not account:
            await query.edit_message_text("❌ Akun tidak ditemukan.")
            return

        username = account.get("username", "Unknown")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔄 PERPANJANG {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"👤 Username: {username}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📅 Masa aktif: ___ hari\n"
            f"💰 Total: Rp 0\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"-- Harga per hari: Rp {price_per_day:,.0f}\n"
            f"📝 Masukkan durasi perpanjang (1-{VPN_MAX_DAYS} hari):\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )

        keyboard = []

        # Baris 1: 1 2 3
        row1 = []
        for i in range(1, 4):
            row1.append(InlineKeyboardButton(str(i), callback_data=f"vpn_extend_digit_{protocol}_{i}"))
        keyboard.append(row1)

        # Baris 2: 4 5 6
        row2 = []
        for i in range(4, 7):
            row2.append(InlineKeyboardButton(str(i), callback_data=f"vpn_extend_digit_{protocol}_{i}"))
        keyboard.append(row2)

        # Baris 3: 7 8 9
        row3 = []
        for i in range(7, 10):
            row3.append(InlineKeyboardButton(str(i), callback_data=f"vpn_extend_digit_{protocol}_{i}"))
        keyboard.append(row3)

        # Baris 4: 0 | Hapus | OK
        row4 = [
            InlineKeyboardButton("0", callback_data=f"vpn_extend_digit_{protocol}_0"),
            InlineKeyboardButton("⌫ Hapus", callback_data=f"vpn_extend_digit_{protocol}_backspace"),
            InlineKeyboardButton("✅ OK", callback_data=f"vpn_extend_digit_{protocol}_ok")
        ]
        keyboard.append(row4)

        # Baris 5: Batal
        row5 = [
            InlineKeyboardButton("❌ Batal", callback_data=f"vpn_menu_{protocol}")
        ]
        keyboard.append(row5)

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di vpn_extend_select: {e}")
        await query.edit_message_text(f"❌ Error: {str(e)[:200]}")

async def vpn_extend_handle_digit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input digit untuk perpanjang"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # ~ PARSE CALLBACK DATA
        data = query.data.replace("vpn_extend_digit_", "")
        parts = data.split("_", 1)

        if len(parts) < 2:
            await query.answer("❌ Data tidak valid!", show_alert=True)
            return

        protocol = parts[0]
        action = parts[1]

        # ~ SIMPAN PROTOCOL KE CONTEXT
        context.user_data['vpn_protocol'] = protocol

        # ~ HANDLE ACTION
        if action == "backspace":
            current = context.user_data.get('vpn_days_input', '')
            if len(current) > 0:
                context.user_data['vpn_days_input'] = current[:-1]
            else:
                await query.answer("⚠️ Tidak ada yang dihapus!", show_alert=True)
                return

        elif action == "ok":
            days_input = context.user_data.get('vpn_days_input', '')
            if not days_input:
                await query.answer("❌ Masukkan durasi terlebih dahulu!", show_alert=True)
                return

            days = int(days_input)
            if days < VPN_MIN_DAYS or days > VPN_MAX_DAYS:
                await query.answer(f"❌ Durasi harus antara {VPN_MIN_DAYS}-{VPN_MAX_DAYS} hari!", show_alert=True)
                return

            # ~ LANJUT KE KONFIRMASI PERPANJANG
            await show_extend_confirm(update, context, protocol, days)
            return

        else:
            # ~ TAMBAHKAN DIGIT
            current = context.user_data.get('vpn_days_input', '')
            if len(current) >= 2:
                await query.answer("⚠️ Maksimal 2 digit!", show_alert=True)
                return
            context.user_data['vpn_days_input'] = current + action

        # ~ UPDATE TAMPILAN
        days_input = context.user_data.get('vpn_days_input', '')
        display_days = days_input if days_input else "___"

        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30
        total_price = price_per_day * int(days_input) if days_input else 0

        # Ambil username dari akun yang akan diperpanjang
        account_id = context.user_data.get('vpn_extend_account_id')
        username = "Unknown"
        if account_id:
            user_id = query.from_user.id
            account = get_vpn_account(user_id, account_id)
            if account:
                username = account.get("username", "Unknown")

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔄 PERPANJANG {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"👤 Username: {username}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📅 Masa aktif: {display_days} hari\n"
            f"💰 Total: Rp {total_price:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"-- Harga per hari: Rp {price_per_day:,.0f}\n"
            f"📝 Masukkan durasi perpanjang (1-{VPN_MAX_DAYS} hari):\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )

        keyboard = []

        row1 = []
        for i in range(1, 4):
            row1.append(InlineKeyboardButton(str(i), callback_data=f"vpn_extend_digit_{protocol}_{i}"))
        keyboard.append(row1)

        row2 = []
        for i in range(4, 7):
            row2.append(InlineKeyboardButton(str(i), callback_data=f"vpn_extend_digit_{protocol}_{i}"))
        keyboard.append(row2)

        row3 = []
        for i in range(7, 10):
            row3.append(InlineKeyboardButton(str(i), callback_data=f"vpn_extend_digit_{protocol}_{i}"))
        keyboard.append(row3)

        row4 = [
            InlineKeyboardButton("0", callback_data=f"vpn_extend_digit_{protocol}_0"),
            InlineKeyboardButton("⌫ Hapus", callback_data=f"vpn_extend_digit_{protocol}_backspace"),
            InlineKeyboardButton("✅ OK", callback_data=f"vpn_extend_digit_{protocol}_ok")
        ]
        keyboard.append(row4)

        row5 = [
            InlineKeyboardButton("❌ Batal", callback_data=f"vpn_menu_{protocol}")
        ]
        keyboard.append(row5)

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di vpn_extend_handle_digit: {e}")
        import traceback
        traceback.print_exc()

async def show_extend_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE, protocol: str, days: int):
    """Tampilkan konfirmasi perpanjang"""
    try:
        query = update.callback_query
        if not query:
            return

        user_id = query.from_user.id
        account_id = context.user_data.get('vpn_extend_account_id')

        if not account_id:
            await query.edit_message_text("❌ Data akun tidak ditemukan.")
            return

        account = get_vpn_account(user_id, account_id)
        if not account:
            await query.edit_message_text("❌ Akun tidak ditemukan.")
            return

        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30
        total_price = price_per_day * days
        username = account.get("username", "Unknown")

        # ~ SIMPAN KE CONTEXT
        context.user_data['vpn_days'] = days
        context.user_data['vpn_price'] = total_price
        context.user_data['vpn_username'] = username

        # ~ CEK SALDO
        balance = get_balance(user_id)

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  ✅ KONFIRMASI PERPANJANG\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Protokol : {protocol_name}\n"
            f"👤 Username : `{username}`\n"
            f"📅 Tambahan : {days} hari\n"
            f"💰 Biaya    : Rp {total_price:,.0f}\n"
            f"💳 Saldo    : Rp {balance:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"⚠️ Saldo akan dipotong jika lanjut.\n\n"
            f"Lanjutkan?"
        )

        keyboard = [
            [
                InlineKeyboardButton("✅ Ya, Lanjut", callback_data="vpn_extend_confirm_yes"),
                InlineKeyboardButton("❌ Batal", callback_data="vpn_extend_confirm_no")
            ]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )

    except Exception as e:
        print(f"❌ Error di show_extend_confirm: {e}")
        await query.edit_message_text(f"❌ Error: {str(e)[:200]}")

async def vpn_extend_execute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Eksekusi perpanjang akun VPN"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        print(f"🔍 vpn_extend_execute called with data: {query.data}")

        if query.data == "vpn_extend_confirm_no":
            await query.edit_message_text("❌ Perpanjang dibatalkan.")
            context.user_data.clear()
            return

        # ~ AMBIL DATA DARI CONTEXT
        user_id = query.from_user.id
        user_name = query.from_user.full_name or "Unknown"
        protocol = context.user_data.get('vpn_protocol')
        days = context.user_data.get('vpn_days')
        username = context.user_data.get('vpn_username')
        total_price = context.user_data.get('vpn_price')
        account_id = context.user_data.get('vpn_extend_account_id')

        # ~ PRINT SEMUA DATA UNTUK DEBUG
        print(f"🔍 ===== DEBUG DATA ===== ")
        print(f"🔍 user_id: {user_id}")
        print(f"🔍 protocol: {protocol}")
        print(f"🔍 days: {days}")
        print(f"🔍 username: {username}")
        print(f"🔍 total_price: {total_price}")
        print(f"🔍 account_id: {account_id}")
        print(f"🔍 ===================== ")

        # ~ VALIDASI DATA
        if not protocol or not days or not username or not total_price or not account_id:
            await query.edit_message_text(
                "❌ Data session hilang! Silakan mulai dari awal.\n"
                "Klik /menu untuk kembali ke menu utama."
            )
            context.user_data.clear()
            return

        # ~ AMBIL AKUN DARI DATABASE
        account = get_vpn_account(user_id, account_id)
        print(f"🔍 Account from DB: {account}")

        if not account:
            await query.edit_message_text(
                "❌ Akun tidak ditemukan di database!\n"
                "Silakan cek list akun Anda."
            )
            context.user_data.clear()
            return

        # ~ PASTIKAN USERNAME SAMA
        db_username = account.get("username")
        print(f"🔍 Username di DB: {db_username}")
        print(f"🔍 Username di context: {username}")

        # ~ GUNAKAN USERNAME DARI DATABASE (LEBIH AKURAT)
        username = db_username
        print(f"🔍 Username FINAL yang akan dikirim: {username}")

        protocol_name = VPN_NAMES.get(protocol, protocol.upper())

        # ~ CEK SALDO
        balance = get_balance(user_id)
        if balance < total_price:
            await query.edit_message_text(
                f"❌ Saldo tidak cukup!\n\n"
                f"💰 Biaya: Rp {total_price:,.0f}\n"
                f"💳 Saldo: Rp {balance:,.0f}\n"
                f"🔻 Kurang: Rp {total_price - balance:,.0f}"
            )
            context.user_data.clear()
            return

        # ~ LOADING
        loading_msg = await query.edit_message_text(
            f"⏳ Sedang memperpanjang akun {protocol_name}...\n"
            f"Mohon tunggu, proses ini bisa memakan waktu hingga 2 menit."
        )

        # ~ PANGGIL RENEW
        quota = VPN_QUOTA
        ip_limit = VPN_IP_LIMIT

        print(f"🔍 Calling renew with:")
        print(f"  protocol: {protocol}")
        print(f"  username: {username}")
        print(f"  days: {days}")
        print(f"  quota: {quota}")
        print(f"  ip_limit: {ip_limit}")

        result = await create_vpn_remote(protocol, username, days, quota, ip_limit, mode="renew")

        print(f"📡 Remote result: {result}")

        if not result.get("success"):
            error = result.get("error", "Unknown error")
            output = result.get("output", "")

            # ~ PRINT FULL OUTPUT UNTUK DEBUG
            print(f"🔍 FULL OUTPUT: {output}")
            print(f"🔍 FULL ERROR: {error}")

            if "timeout" in error.lower():
                error_msg = "⏳ Waktu koneksi ke server habis (timeout).\nSilakan coba lagi atau hubungi admin."
            else:
                # ~ COBA PARSE JSON DARI OUTPUT
                try:
                    import re
                    json_match = re.search(r'\{.*\}', output, re.DOTALL)
                    if json_match:
                        data = json.loads(json_match.group())
                        error_msg = data.get("message", error)
                    else:
                        error_msg = error or output
                except:
                    error_msg = error or output

            await loading_msg.edit_text(
                f"❌ Gagal memperpanjang akun {protocol_name}!\n\n"
                f"Error: {error_msg}\n\n"
                f"Username: {username}\n"
                f"Silakan coba lagi nanti atau hubungi admin."
            )
            context.user_data.clear()
            return

        output = result.get("output", "")
        print(f"✅ Output: {output}")

        # ~ PARSE JSON DARI OUTPUT
        try:
            import re
            json_match = re.search(r'\{.*\}', output, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group())
            else:
                data = json.loads(output)
        except json.JSONDecodeError as e:
            print(f"❌ JSON Parse Error: {e}")
            await loading_msg.edit_text(
                f"❌ Gagal parse response dari server!\n\n{output[:500]}"
            )
            context.user_data.clear()
            return
        except Exception as e:
            print(f"❌ Error parsing: {e}")
            await loading_msg.edit_text(
                f"❌ Gagal parse response!\n\n{output[:500]}"
            )
            context.user_data.clear()
            return

        if data.get("status") == "error":
            await loading_msg.edit_text(
                f"❌ Gagal memperpanjang akun!\n\nError: {data.get('message', 'Unknown error')}"
            )
            context.user_data.clear()
            return

        # ~ POTONG SALDO
        deduct_balance(user_id, total_price)
        new_balance = get_balance(user_id)

        # ~ AMBIL EXPIRED BARU
        expired = data.get("expired_readable", data.get("expired", "Unknown"))

        # ~ UPDATE DATABASE
        update_vpn_account(user_id, account_id, {
            "expired_at": expired,
            "last_extend": datetime.now().isoformat()
        })

        # ~ LOG
        save_log(
            user_id=user_id,
            product_name=f"{protocol_name} Extend (Custom)",
            price=total_price,
            target=username,
            status="Sukses",
            error_msg="",
            user_name=user_name
        )

        # ~ TAMPILKAN HASIL
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  ✅ {protocol_name} ACCOUNT EXTENDED\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📋 ACCOUNT DETAILS\n"
            f"──────────────────\n"
            f"👤 Username  : {username}\n"
            f"📅 Expired Baru : {expired}\n"
            f"📅 Tambahan  : {days} hari\n"
            f"💰 Biaya     : Rp {total_price:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💳 Sisa Saldo: Rp {new_balance:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━"
        )

        keyboard = [
            [InlineKeyboardButton("📋 List Akun", callback_data="vpn_list")],
            [InlineKeyboardButton("🔙 Kembali ke Menu", callback_data=f"vpn_menu_{protocol}")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
        ]

        await loading_msg.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

        # ~ LOG KE CHANNEL
        log_text = (
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"✅ {protocol_name} EXTEND\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"👤 User: {user_name} ({user_id})\n"
            f"💰 Biaya: Rp {total_price:,.0f}\n"
            f"👤 Username: {username}\n"
            f"📅 Tambahan: {days} hari\n"
            f"📅 Expired Baru: {expired}\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )
        await kirim_log_channel(context.bot, log_text)

        # ~ CLEAR SEMUA DATA
        context.user_data.clear()

    except Exception as e:
        print(f"❌ Error di vpn_extend_execute: {e}")
        import traceback
        traceback.print_exc()
        try:
            await query.edit_message_text(f"❌ Gagal memperpanjang akun: {str(e)[:200]}")
        except:
            pass
        context.user_data.clear()


# ==================== AUTO RENEW HANDLERS ====================

async def auto_renew_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List akun untuk kelola Auto Renew"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        protocol = query.data.replace("auto_renew_list_", "")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        
        accounts = get_user_vpn_accounts(user_id)
        protocol_accounts = [
            acc for acc in accounts 
            if acc.get("protocol") == protocol 
            and acc.get("status") == "active"
            and acc.get("type") == "paid"
        ]
        
        if not protocol_accounts:
            await query.edit_message_text(
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  🔄 AUTO RENEW {protocol_name}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📭 Belum ada akun {protocol_name} aktif.\n\n"
                f"-- Buat akun terlebih dahulu.\n\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔨 Create Akun", callback_data=f"vpn_create_custom_{protocol}")],
                    [InlineKeyboardButton("🔙 Kembali", callback_data=f"vpn_menu_{protocol}")]
                ]),
                parse_mode=None
            )
            return
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔄 AUTO RENEW {protocol_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📊 Total: {len(protocol_accounts)} akun\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Pilih akun untuk kelola Auto Renew:\n\n"
        )
        
        keyboard = []
        
        for idx, acc in enumerate(protocol_accounts, 1):
            username = acc.get("username", "Unknown")
            expired = acc.get("expired_at", "Unknown")
            
            auto_renew = acc.get("auto_renew", {})
            is_ar = auto_renew.get("enabled", False)
            ar_icon = "🟢" if is_ar else "🔴"
            
            try:
                from dateutil import parser
                expired_dt = parser.parse(expired)
                expired_display = expired_dt.strftime("%d %b %Y")
            except:
                expired_display = expired
            
            ar_info = f"{auto_renew.get('days', 0)} hari" if is_ar else "nonaktif"
            
            text += (
                f"{idx:02d}. {username}\n"
                f"    {ar_icon} Auto Renew: {ar_info}\n"
                f"    📅 Exp: {expired_display}\n\n"
            )
            
            keyboard.append([
                InlineKeyboardButton(
                    f"{ar_icon} {idx}. {username}",
                    callback_data=f"auto_renew_menu_{acc['id']}"
                )
            ])
        
        keyboard.append([InlineKeyboardButton("🔙 Kembali", callback_data=f"vpn_menu_{protocol}")])
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
    except Exception as e:
        print(f"❌ Error di auto_renew_list: {e}")


async def auto_renew_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu Auto Renew untuk akun tertentu"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        account_id = query.data.replace("auto_renew_menu_", "")
        
        account = get_vpn_account(user_id, account_id)
        if not account:
            await query.edit_message_text("❌ Akun tidak ditemukan.")
            return
        
        protocol = account.get("protocol", "unknown")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        username = account.get("username", "Unknown")
        expired = account.get("expired_at", "Unknown")
        
        auto_renew = account.get("auto_renew", {})
        is_enabled = auto_renew.get("enabled", False)
        
        if is_enabled:
            days = auto_renew.get("days", 30)
            next_renew = auto_renew.get("next_renew_at", "-")
            total_price = get_auto_renew_price(protocol, days)
            days_left = days_until_renew(next_renew) if next_renew != "-" else 0
            
            details = (
                f"📅 Durasi Renew: {days} hari\n"
                f"💰 Biaya/Renew: Rp {total_price:,.0f}\n"
                f"🔄 Next Renew: {next_renew}\n"
                f"📆 Sisa: {days_left} hari lagi\n"
            )
            
            keyboard = [
                [InlineKeyboardButton("✏️ Ubah Durasi", callback_data=f"auto_renew_enable_{account_id}")],
                [InlineKeyboardButton("❌ Nonaktifkan", callback_data=f"auto_renew_disable_{account_id}")],
                [InlineKeyboardButton("🔙 Kembali", callback_data=f"auto_renew_list_{protocol}")]
            ]
        else:
            details = f"-- Aktifkan untuk auto-perpanjang.\n"
            
            keyboard = [
                [InlineKeyboardButton("✅ Aktifkan", callback_data=f"auto_renew_enable_{account_id}")],
                [InlineKeyboardButton("🔙 Kembali", callback_data=f"auto_renew_list_{protocol}")]
            ]
        
        status_icon = "🟢" if is_enabled else "🔴"
        status_text = "AKTIF" if is_enabled else "NONAKTIF"
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔄 AUTO RENEW\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Akun: {username}\n"
            f"🌐 Protokol: {protocol_name}\n"
            f"📅 Expired: {expired}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{status_icon} Status: {status_text}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{details}"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
    except Exception as e:
        print(f"❌ Error di auto_renew_menu: {e}")


async def auto_renew_enable(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pilih durasi auto renew"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        account_id = query.data.replace("auto_renew_enable_", "")
        
        account = get_vpn_account(user_id, account_id)
        if not account:
            await query.edit_message_text("❌ Akun tidak ditemukan.")
            return
        
        protocol = account.get("protocol", "unknown")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        price_per_day = VPN_PRICES.get(protocol, 10000) // 30
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔄 AKTIFKAN AUTO RENEW\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📌 Akun: {account.get('username')}\n"
            f"🌐 Protokol: {protocol_name}\n"
            f"💰 Harga/hari: Rp {price_per_day:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Pilih durasi auto renew:\n"
            f"  🟢 7 hari  → Rp {price_per_day * 7:,.0f}\n"
            f"  🟢 15 hari → Rp {price_per_day * 15:,.0f}\n"
            f"  🟢 30 hari → Rp {price_per_day * 30:,.0f}\n"
            f"  🟢 60 hari → Rp {price_per_day * 60:,.0f}\n"
            f"  🟢 90 hari → Rp {price_per_day * 90:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"-- Auto renew dijalankan H-1 expired"
        )
        
        keyboard = [
            [
                InlineKeyboardButton("7 Hari", callback_data=f"auto_renew_set_{account_id}_7"),
                InlineKeyboardButton("15 Hari", callback_data=f"auto_renew_set_{account_id}_15")
            ],
            [
                InlineKeyboardButton("30 Hari", callback_data=f"auto_renew_set_{account_id}_30"),
                InlineKeyboardButton("60 Hari", callback_data=f"auto_renew_set_{account_id}_60")
            ],
            [
                InlineKeyboardButton("90 Hari", callback_data=f"auto_renew_set_{account_id}_90")
            ],
            [
                InlineKeyboardButton("✏️ Custom", callback_data=f"auto_renew_custom_{account_id}")
            ],
            [
                InlineKeyboardButton("❌ Batal", callback_data=f"auto_renew_menu_{account_id}")
            ]
        ]
        
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
        
    except Exception as e:
        print(f"❌ Error di auto_renew_enable: {e}")


async def auto_renew_set(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Set durasi auto renew dari tombol preset"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        data = query.data.replace("auto_renew_set_", "")
        
        parts = data.rsplit("_", 1)
        if len(parts) < 2:
            await query.edit_message_text("❌ Data tidak valid.")
            return
        
        account_id = parts[0]
        days = int(parts[1])
        
        success, message = enable_auto_renew(user_id, account_id, days)
        
        if success:
            await query.answer(f"✅ Auto renew {days} hari diaktifkan!", show_alert=True)
            
            # 🔥 TAMPILKAN LANGSUNG MENU AUTO RENEW (TANPA SET query.data)
            account = get_vpn_account(user_id, account_id)
            if not account:
                await query.edit_message_text("❌ Akun tidak ditemukan.")
                return
            
            protocol = account.get("protocol", "unknown")
            protocol_name = VPN_NAMES.get(protocol, protocol.upper())
            username = account.get("username", "Unknown")
            expired = account.get("expired_at", "Unknown")
            
            auto_renew = account.get("auto_renew", {})
            is_enabled = auto_renew.get("enabled", False)
            
            if is_enabled:
                ar_days = auto_renew.get("days", 30)
                next_renew = auto_renew.get("next_renew_at", "-")
                total_price = get_auto_renew_price(protocol, ar_days)
                days_left = days_until_renew(next_renew) if next_renew != "-" else 0
                
                details = (
                    f"📅 Durasi Renew: {ar_days} hari\n"
                    f"💰 Biaya/Renew: Rp {total_price:,.0f}\n"
                    f"🔄 Next Renew: {next_renew}\n"
                    f"📆 Sisa: {days_left} hari lagi\n"
                )
                
                keyboard = [
                    [InlineKeyboardButton("✏️ Ubah Durasi", callback_data=f"auto_renew_enable_{account_id}")],
                    [InlineKeyboardButton("❌ Nonaktifkan", callback_data=f"auto_renew_disable_{account_id}")],
                    [InlineKeyboardButton("🔙 Kembali", callback_data=f"auto_renew_list_{protocol}")]
                ]
            else:
                details = f"-- Aktifkan untuk auto-perpanjang.\n"
                keyboard = [
                    [InlineKeyboardButton("✅ Aktifkan", callback_data=f"auto_renew_enable_{account_id}")],
                    [InlineKeyboardButton("🔙 Kembali", callback_data=f"auto_renew_list_{protocol}")]
                ]
            
            status_icon = "🟢" if is_enabled else "🔴"
            status_text = "AKTIF" if is_enabled else "NONAKTIF"
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  🔄 AUTO RENEW\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"📌 Akun: {username}\n"
                f"🌐 Protokol: {protocol_name}\n"
                f"📅 Expired: {expired}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"{status_icon} Status: {status_text}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"{details}"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━"
            )
            
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
        else:
            await query.edit_message_text(f"❌ Gagal: {message}")
        
    except Exception as e:
        print(f"❌ Error di auto_renew_set: {e}")


async def auto_renew_custom(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Prompt custom durasi"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        account_id = query.data.replace("auto_renew_custom_", "")
        context.user_data['auto_renew_custom_account'] = account_id
        
        await query.edit_message_text(
            f"✏️ CUSTOM DURASI AUTO RENEW\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Masukkan durasi:\n"
            f"• Minimal: {AUTO_RENEW_MIN_DAYS} hari\n"
            f"• Maksimal: {AUTO_RENEW_MAX_DAYS} hari\n\n"
            f"Contoh: 20\n\n"
            f"Ketik BATAL untuk membatalkan.",
            parse_mode=None
        )
        return WAITING_AUTO_RENEW_CUSTOM
        
    except Exception as e:
        print(f"❌ Error di auto_renew_custom: {e}")
        return ConversationHandler.END


async def handle_auto_renew_custom(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input custom durasi"""
    try:
        user_input = update.message.text.strip()
        user_id = update.effective_user.id
        
        if user_input.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.")
            return ConversationHandler.END
        
        try:
            days = int(user_input)
        except ValueError:
            await update.message.reply_text(
                f"❌ Masukkan angka!\nRange: {AUTO_RENEW_MIN_DAYS}-{AUTO_RENEW_MAX_DAYS} hari"
            )
            return WAITING_AUTO_RENEW_CUSTOM
        
        if days < AUTO_RENEW_MIN_DAYS or days > AUTO_RENEW_MAX_DAYS:
            await update.message.reply_text(
                f"❌ Durasi harus {AUTO_RENEW_MIN_DAYS}-{AUTO_RENEW_MAX_DAYS} hari!"
            )
            return WAITING_AUTO_RENEW_CUSTOM
        
        account_id = context.user_data.get('auto_renew_custom_account')
        if not account_id:
            await update.message.reply_text("❌ Data hilang.")
            return ConversationHandler.END
        
        success, message = enable_auto_renew(user_id, account_id, days)
        
        if success:
            account = get_vpn_account(user_id, account_id)
            protocol = account.get("protocol", "unknown")
            total_price = get_auto_renew_price(protocol, days)
            
            await update.message.reply_text(
                f"✅ AUTO RENEW AKTIF\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"📌 Akun: {account.get('username')}\n"
                f"📅 Durasi: {days} hari\n"
                f"💰 Biaya/Renew: Rp {total_price:,.0f}\n"
                f"🔄 Auto renew H-1 expired\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Kelola Auto Renew", callback_data=f"auto_renew_menu_{account_id}")],
                    [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
                ]),
                parse_mode=None
            )
        else:
            await update.message.reply_text(f"❌ Gagal: {message}")
        
        context.user_data.pop('auto_renew_custom_account', None)
        return ConversationHandler.END
        
    except Exception as e:
        print(f"❌ Error handle_auto_renew_custom: {e}")
        return ConversationHandler.END


async def auto_renew_disable(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Konfirmasi disable"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        account_id = query.data.replace("auto_renew_disable_", "")
        
        await query.edit_message_text(
            f"⚠️ NONAKTIFKAN AUTO RENEW\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Yakin ingin menonaktifkan auto renew?\n\n"
            f"⚠️ Akun TIDAK akan diperpanjang otomatis.\n\n"
            f"Anda perlu renew manual nanti.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Ya, Nonaktifkan", callback_data=f"auto_renew_doconfirm_{account_id}")],
                [InlineKeyboardButton("❌ Tidak", callback_data=f"auto_renew_menu_{account_id}")]
            ]),
            parse_mode=None
        )
        
    except Exception as e:
        print(f"❌ Error auto_renew_disable: {e}")


async def auto_renew_disable_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Eksekusi disable"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        
        user_id = query.from_user.id
        account_id = query.data.replace("auto_renew_doconfirm_", "")
        
        success, message = disable_auto_renew(user_id, account_id)
        
        if success:
            await query.answer("✅ Auto renew dinonaktifkan!", show_alert=True)
            
            # 🔥 TAMPILKAN LANGSUNG MENU AUTO RENEW (TANPA SET query.data)
            account = get_vpn_account(user_id, account_id)
            if not account:
                await query.edit_message_text("❌ Akun tidak ditemukan.")
                return
            
            protocol = account.get("protocol", "unknown")
            protocol_name = VPN_NAMES.get(protocol, protocol.upper())
            username = account.get("username", "Unknown")
            expired = account.get("expired_at", "Unknown")
            
            auto_renew = account.get("auto_renew", {})
            is_enabled = auto_renew.get("enabled", False)
            
            if is_enabled:
                ar_days = auto_renew.get("days", 30)
                next_renew = auto_renew.get("next_renew_at", "-")
                total_price = get_auto_renew_price(protocol, ar_days)
                days_left = days_until_renew(next_renew) if next_renew != "-" else 0
                
                details = (
                    f"📅 Durasi Renew: {ar_days} hari\n"
                    f"💰 Biaya/Renew: Rp {total_price:,.0f}\n"
                    f"🔄 Next Renew: {next_renew}\n"
                    f"📆 Sisa: {days_left} hari lagi\n"
                )
                
                keyboard = [
                    [InlineKeyboardButton("✏️ Ubah Durasi", callback_data=f"auto_renew_enable_{account_id}")],
                    [InlineKeyboardButton("❌ Nonaktifkan", callback_data=f"auto_renew_disable_{account_id}")],
                    [InlineKeyboardButton("🔙 Kembali", callback_data=f"auto_renew_list_{protocol}")]
                ]
            else:
                details = f"-- Aktifkan untuk auto-perpanjang.\n"
                keyboard = [
                    [InlineKeyboardButton("✅ Aktifkan", callback_data=f"auto_renew_enable_{account_id}")],
                    [InlineKeyboardButton("🔙 Kembali", callback_data=f"auto_renew_list_{protocol}")]
                ]
            
            status_icon = "🟢" if is_enabled else "🔴"
            status_text = "AKTIF" if is_enabled else "NONAKTIF"
            
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  🔄 AUTO RENEW\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"📌 Akun: {username}\n"
                f"🌐 Protokol: {protocol_name}\n"
                f"📅 Expired: {expired}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"{status_icon} Status: {status_text}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"{details}"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━"
            )
            
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
        else:
            await query.edit_message_text(f"❌ Gagal: {message}")
        
    except Exception as e:
        print(f"❌ Error auto_renew_disable_confirm: {e}")

async def auto_renew_loop(context: ContextTypes.DEFAULT_TYPE):
    """Loop cek dan eksekusi auto renew (setiap 1 jam)"""
    try:
        print("🔄 Running auto-renew loop...")
        
        all_accounts = load_vpn_accounts()
        renewed = 0
        failed = 0
        
        for uid, accounts in all_accounts.items():
            user_id = int(uid)
            
            for acc in accounts:
                try:
                    # Skip kalau bukan paid
                    if acc.get("type") != "paid":
                        continue
                    
                    if acc.get("status") != "active":
                        continue
                    
                    auto_renew = acc.get("auto_renew", {})
                    if not auto_renew.get("enabled", False):
                        continue
                    
                    account_id = acc.get("id")
                    days = auto_renew.get("days", 30)
                    next_renew = auto_renew.get("next_renew_at", "")
                    
                    if not next_renew:
                        expired_at = acc.get("expired_at", "")
                        next_renew = calculate_next_renew_date(expired_at)
                        if next_renew:
                            update_auto_renew_data(user_id, account_id, {
                                "next_renew_at": next_renew
                            })
                        continue
                    
                    days_until = days_until_renew(next_renew)
                    
                    # ============ H-1: Kirim notifikasi ============
                    if days_until == 1:
                        today = datetime.now().strftime("%Y-%m-%d")
                        if auto_renew.get("last_notified") != today:
                            await send_auto_renew_notif(context.bot, user_id, acc, days)
                            update_auto_renew_data(user_id, account_id, {
                                "last_notified": today
                            })
                    
                    # ============ HARI H: Eksekusi renew ============
                    if days_until <= 0:
                        protocol = acc.get("protocol")
                        username = acc.get("username")
                        total_price = get_auto_renew_price(protocol, days)
                        balance = get_balance(user_id)
                        
                        # Saldo kurang
                        if balance < total_price:
                            today = datetime.now().strftime("%Y-%m-%d")
                            if auto_renew.get("last_failed_notif") != today:
                                await send_auto_renew_failed_notif(
                                    context.bot, user_id, acc, total_price, balance
                                )
                                update_auto_renew_data(user_id, account_id, {
                                    "last_failed_notif": today
                                })
                            failed += 1
                            continue
                        
                        # Eksekusi renew
                        result = await create_vpn_remote(
                            protocol, username, days,
                            VPN_QUOTA, VPN_IP_LIMIT,
                            mode="renew"
                        )
                        
                        if result.get("success"):
                            try:
                                import re
                                output = result.get("output", "")
                                json_match = re.search(r'\{.*\}', output, re.DOTALL)
                                data = json.loads(json_match.group()) if json_match else json.loads(output)
                            except:
                                data = {"status": "success"}
                            
                            if data.get("status") != "error":
                                # Potong saldo
                                deduct_balance(user_id, total_price)
                                new_balance = get_balance(user_id)
                                
                                expired_baru = data.get("expired_readable", data.get("expired", ""))
                                
                                # Update akun
                                update_vpn_account(user_id, account_id, {
                                    "expired_at": expired_baru,
                                    "last_auto_renew": datetime.now().isoformat()
                                })
                                
                                # Update next renew
                                next_renew_baru = calculate_next_renew_date(expired_baru)
                                update_auto_renew_data(user_id, account_id, {
                                    "next_renew_at": next_renew_baru,
                                    "last_renew": datetime.now().isoformat(),
                                    "failed_attempts": 0,
                                    "last_notified": None,
                                    "last_failed_notif": None
                                })
                                
                                # Log
                                save_log(
                                    user_id=user_id,
                                    product_name=f"{VPN_NAMES.get(protocol, protocol.upper())} Auto Renew",
                                    price=total_price,
                                    target=username,
                                    status="Sukses",
                                    user_name="Auto Renew"
                                )
                                
                                # Notif sukses
                                try:
                                    await context.bot.send_message(
                                        chat_id=user_id,
                                        text=(
                                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                                            f"  ✅ AUTO RENEW BERHASIL\n"
                                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                                            f"📌 Akun: {username}\n"
                                            f"🌐 Protokol: {protocol.upper()}\n"
                                            f"📅 Tambahan: {days} hari\n"
                                            f"🆕 Expired Baru: {expired_baru}\n"
                                            f"💰 Biaya: Rp {total_price:,.0f}\n"
                                            f"💳 Sisa Saldo: Rp {new_balance:,.0f}\n"
                                            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
                                        ),
                                        parse_mode=None
                                    )
                                except:
                                    pass
                                
                                # Log ke channel
                                await kirim_log_channel(context.bot,
                                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                                    f"🔄 AUTO RENEW BERHASIL\n"
                                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                                    f"👤 User ID: {user_id}\n"
                                    f"📌 Pembeli: {username}\n"
                                    f"🌐 Protokol: {protocol.upper()}\n"
                                    f"📅 Tambahan: {days} hari\n"
                                    f"💰 Biaya: Rp {total_price:,.0f}\n"
                                    f"━━━━━━━━━━━━━━━━━━━━━━━━━"
                                )
                                
                                renewed += 1
                            else:
                                failed += 1
                        else:
                            failed += 1
                
                except Exception as e:
                    print(f"⚠️ Error processing auto renew: {e}")
                    continue
        
        if renewed > 0 or failed > 0:
            print(f"✅ Auto-renew: {renewed} renewed, {failed} failed")
    
    except Exception as e:
        print(f"❌ Error auto_renew_loop: {e}")
        import traceback
        traceback.print_exc()


async def get_vnstat_data() -> Dict:
    """
    Ambil data VNStat dari server tunneling (today, yesterday, month).
    Returns: dict dengan rx/tx/total tiap periode
    """
    try:
        # ~ Script bash yang akan dijalankan di server tunneling
        remote_script = r'''#!/bin/bash
IFACE=$(ip -o -4 route show to default | awk '{print $5}' | head -1)

if [ -z "$IFACE" ]; then
    echo "ERROR:no_interface"
    exit 1
fi

echo "IFACE:$IFACE"

# TODAY
DTODAY=$(vnstat -i "$IFACE" | grep "today" | awk '{print $2" "substr($3,1,1)}')
UTODAY=$(vnstat -i "$IFACE" | grep "today" | awk '{print $5" "substr($6,1,1)}')
TTODAY=$(vnstat -i "$IFACE" | grep "today" | awk '{print $8" "substr($9,1,1)}')

# YESTERDAY
DYEST=$(vnstat -i "$IFACE" | grep "yesterday" | awk '{print $2" "substr($3,1,1)}')
UYEST=$(vnstat -i "$IFACE" | grep "yesterday" | awk '{print $5" "substr($6,1,1)}')
TYEST=$(vnstat -i "$IFACE" | grep "yesterday" | awk '{print $8" "substr($9,1,1)}')

# MONTH
DMON=$(vnstat -i "$IFACE" -m | grep -E '^[A-Z]' | head -1 | awk '{print $3" "substr($4,1,1)}')
UMON=$(vnstat -i "$IFACE" -m | grep -E '^[A-Z]' | head -1 | awk '{print $6" "substr($7,1,1)}')
TMON=$(vnstat -i "$IFACE" -m | grep -E '^[A-Z]' | head -1 | awk '{print $9" "substr($10,1,1)}')

echo "DTODAY:$DTODAY"
echo "UTODAY:$UTODAY"
echo "TTODAY:$TTODAY"
echo "DYEST:$DYEST"
echo "UYEST:$UYEST"
echo "TYEST:$TYEST"
echo "DMON:$DMON"
echo "UMON:$UMON"
echo "TMON:$TMON"
'''

        # ~ Encode base64 biar aman dari quote issue
        import base64
        encoded = base64.b64encode(remote_script.encode()).decode()
        command = f"echo '{encoded}' | base64 -d | bash"

        # ~ Eksekusi via SSH
        result = await run_remote_command(command, timeout=VNSTAT_TIMEOUT)

        if not result.get("success"):
            return {
                "success": False,
                "error": result.get("error", "SSH gagal")
            }

        output = result.get("output", "").strip()
        print(f"📡 [VNSTAT] Output:\n{output}")

        # ~ Parse output
        if "ERROR:" in output:
            return {"success": False, "error": "Gagal deteksi interface"}

        data = {}
        for line in output.split("\n"):
            if ":" in line:
                key, _, val = line.partition(":")
                data[key.strip()] = val.strip()

        # ~ Validasi
        required = ["IFACE", "DTODAY", "UTODAY", "TTODAY",
                    "DYEST", "UYEST", "TYEST",
                    "DMON", "UMON", "TMON"]
        for k in required:
            if k not in data:
                return {"success": False, "error": f"Field '{k}' tidak ditemukan"}

        return {
            "success": True,
            "interface": data["IFACE"],
            "today": {
                "rx": data["DTODAY"] or "0 B",
                "tx": data["UTODAY"] or "0 B",
                "total": data["TTODAY"] or "0 B"
            },
            "yesterday": {
                "rx": data["DYEST"] or "0 B",
                "tx": data["UYEST"] or "0 B",
                "total": data["TYEST"] or "0 B"
            },
            "month": {
                "rx": data["DMON"] or "0 B",
                "tx": data["UMON"] or "0 B",
                "total": data["TMON"] or "0 B"
            }
        }

    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"success": False, "error": str(e)}


def format_vnstat_report(data: Dict) -> str:
    """Format data VNStat jadi pesan telegram yang rapi"""
    if not data.get("success"):
        return (
            f"⚠️ GAGAL AMBIL DATA VNSTAT\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"❌ Error: {data.get('error', 'Unknown')}\n"
            f"━━━━━━━━━━━━━━━━━━━━━"
        )

    iface = data.get("interface", "N/A")
    today = data["today"]
    yesterday = data["yesterday"]
    month = data["month"]

    # ~ Nama server dari config
    remote_config = load_remote_config()
    server_domain = remote_config.get("server", {}).get("domain", "Unknown")

    # ~ Waktu sekarang
    now = datetime.now(pytz.timezone("Asia/Jakarta"))
    hari = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"][now.weekday()]
    bulan_id = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
                "Jul", "Agu", "Sep", "Okt", "Nov", "Des"][now.month - 1]
    tanggal = f"{hari}, {now.day} {bulan_id} {now.year}"

    text = (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"  📊 LAPORAN BANDWIDTH VNSTAT\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🌐 Server     : {server_domain}\n"
        f"📡 Interface  : {iface}\n"
        f"📅 Tanggal    : {tanggal}\n"
        f"🕒 Waktu      : {now.strftime('%H:%M:%S')} WIB\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"\n"
        f"📅 𝗧𝗢𝗗𝗔𝗬 (Hari Ini)\n"
        f"├ 📥 Download : {today['rx']}\n"
        f"├ 📤 Upload   : {today['tx']}\n"
        f"└ 📊 Total    : {today['total']}\n"
        f"\n"
        f"📆 𝗬𝗘𝗦𝗧𝗘𝗥𝗗𝗔𝗬 (Kemarin)\n"
        f"├ 📥 Download : {yesterday['rx']}\n"
        f"├ 📤 Upload   : {yesterday['tx']}\n"
        f"└ 📊 Total    : {yesterday['total']}\n"
        f"\n"
        f"🗓️ 𝗠𝗢𝗡𝗧𝗛 ({now.strftime('%B %Y')})\n"
        f"├ 📥 Download : {month['rx']}\n"
        f"├ 📤 Upload   : {month['tx']}\n"
        f"└ 📊 Total    : {month['total']}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━"
    )

    return text


async def send_vnstat_report(bot) -> bool:
    """Kirim laporan VNStat ke semua admin"""
    try:
        data = await get_vnstat_data()
        report = format_vnstat_report(data)

        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(
                    chat_id=admin_id,
                    text=report,
                    parse_mode=None
                )
                print(f"✅ VNStat report sent to admin {admin_id}")
            except Exception as e:
                print(f"⚠️ Gagal kirim ke admin {admin_id}: {e}")

        return True
    except Exception as e:
        print(f"❌ Error send_vnstat_report: {e}")
        return False


async def vnstat_report_loop(context: ContextTypes.DEFAULT_TYPE):
    """Loop callback untuk kirim laporan VNStat otomatis"""
    print("🔄 Running VNStat report...")
    try:
        await send_vnstat_report(context.bot)
    except Exception as e:
        print(f"❌ Error vnstat_report_loop: {e}")
        import traceback
        traceback.print_exc()

async def vnstat_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Command /vnstat - Cek bandwidth VNStat manual (admin only)"""
    user_id = update.effective_user.id

    if not is_admin(user_id):
        await update.message.reply_text("⛔ Akses ditolak!")
        return

    msg = await update.message.reply_text("⏳ Mengambil data VNStat...")

    try:
        data = await get_vnstat_data()
        report = format_vnstat_report(data)

        try:
            await msg.edit_text(report, parse_mode=None)
        except Exception as e:
            # Pesan terlalu panjang, kirim baru
            await msg.delete()
            await update.message.reply_text(report, parse_mode=None)

    except Exception as e:
        await msg.edit_text(f"❌ Error: {str(e)[:200]}")




async def send_auto_renew_notif(bot, user_id: int, account: dict, days: int):
    """Kirim notifikasi H-1"""
    try:
        protocol = account.get("protocol", "unknown")
        protocol_name = VPN_NAMES.get(protocol, protocol.upper())
        username = account.get("username", "Unknown")
        expired_at = account.get("expired_at", "Unknown")
        
        total_price = get_auto_renew_price(protocol, days)
        balance = get_balance(user_id)
        saldo_cukup = balance >= total_price
        
        status_icon = "✅" if saldo_cukup else "⚠️"
        status_text = "Saldo cukup" if saldo_cukup else "Saldo KURANG"
        
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"  🔔 REMINDER AUTO RENEW\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Akun: {username}\n"
            f"🌐 Protokol: {protocol_name}\n"
            f"📅 Expired: {expired_at}\n\n"
            f"🔄 Auto renew dijalankan BESOK\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📅 Durasi: {days} hari\n"
            f"💰 Biaya: Rp {total_price:,.0f}\n"
            f"💳 Saldo: Rp {balance:,.0f}\n"
            f"{status_icon} {status_text}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        
        if not saldo_cukup:
            text += (
                f"\n⚠️ SALDO KURANG!\n"
                f"🔻 Kurang: Rp {total_price - balance:,.0f}\n\n"
                f"-- Segera topup sebelum besok!"
            )
        
        keyboard = []
        if not saldo_cukup:
            keyboard.append([InlineKeyboardButton("💰 Topup Saldo", callback_data="deposit_menu")])
        
        keyboard.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")])
        
        await bot.send_message(
            chat_id=user_id,
            text=text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
    except Exception as e:
        print(f"⚠️ Gagal kirim notif H-1: {e}")


async def send_auto_renew_failed_notif(bot, user_id: int, account: dict, total_price: int, balance: int):
    """Kirim notifikasi auto renew gagal"""
    try:
        protocol = account.get("protocol", "unknown")
        username = account.get("username", "Unknown")
        
        await bot.send_message(
            chat_id=user_id,
            text=(
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  ⚠️ AUTO RENEW GAGAL\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"📌 Akun: {username}\n"
                f"🌐 Protokol: {protocol.upper()}\n"
                f"💰 Harga: Rp {total_price:,.0f}\n"
                f"💳 Saldo: Rp {balance:,.0f}\n"
                f"🔻 Kurang: Rp {total_price - balance:,.0f}\n\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"-- Segera topup saldo!\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━"
            ),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💰 Topup Saldo", callback_data="deposit_menu")],
                [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
            ]),
            parse_mode=None
        )
    except Exception as e:
        print(f"⚠️ Gagal kirim notif gagal: {e}")

async def nokos_favorit_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Toggle favorit OTP - Update tombol langsung tanpa refresh"""
    try:
        query = update.callback_query
        if not query:
            return

        user_id = query.from_user.id
        service_code = query.data.replace("nokos_favorit_toggle_", "")

        # ~ TOGGLE FAVORIT
        if is_user_favorit_otp(user_id, service_code):
            remove_user_favorit_otp(user_id, service_code)
            new_icon = "➕"
            message = "❌ Dihapus dari favorit"
        else:
            service_name = "Unknown"
            for svc in context.user_data.get('nokos_services_data', []):
                if str(svc.get("service_code")) == service_code:
                    service_name = svc.get("service_name", "Unknown")
                    break
            add_user_favorit_otp(user_id, service_code, service_name)
            new_icon = "⭐"
            message = "✅ Ditambahkan ke favorit"

        # ~ UPDATE CONTEXT
        favorit_list = get_user_favorit_otp(user_id)
        context.user_data['favorit_codes'] = [f.get("code") for f in favorit_list]

        await query.answer(message, show_alert=True)

        # ~ UPDATE TOMBOL YANG DIKLIK
        keyboard = query.message.reply_markup.inline_keyboard
        new_keyboard = []
        target_callback = f"nokos_favorit_toggle_{service_code}"

        for row in keyboard:
            new_row = []
            for btn in row:
                if btn.callback_data == target_callback:
                    new_row.append(InlineKeyboardButton(new_icon, callback_data=target_callback))
                else:
                    new_row.append(btn)
            new_keyboard.append(new_row)

        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(new_keyboard))

    except Exception as e:
        print(f"❌ Error: {e}")

async def nokos_favorit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan daftar favorit OTP user"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        favorit_list = get_user_favorit_otp(user_id)

        if not favorit_list:
            await query.edit_message_text(
                f"📭 *Belum ada favorit OTP*\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Cara menambahkan:\n"
                f"1. Cari layanan di menu Nokos\n"
                f"2. Klik tombol ⭐ di samping layanan\n"
                f"3. Layanan akan tersimpan di sini\n\n"
                f"🔙 Kembali ke menu Nokos",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali ke Nokos", callback_data="nokos_menu")]
                ]),
                parse_mode='Markdown'
            )
            return

        # ~ BUAT TEXT
        text = (
            f"⭐ *FAVORIT OTP*\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"📋 {len(favorit_list)} layanan favorit\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Pilih layanan favorit di bawah ini:"
        )

        # ~ BUAT KEYBOARD 2 KOLOM PER BARIS
        keyboard = []
        row = []

        for idx, fav in enumerate(favorit_list, start=1):
            code = fav.get("code")
            name = fav.get("name", "Unknown")

            display_name = name
            if len(display_name) > 20:
                display_name = display_name[:17] + "..."

            row.append(
                InlineKeyboardButton(
                    f"⭐ {display_name}",
                    callback_data=f"nokos_service_{code}"
                )
            )

            if len(row) == 2 or idx == len(favorit_list):
                keyboard.append(row)
                row = []

        # ~ TOMBOL HAPUS SEMUA
        keyboard.append([
            InlineKeyboardButton("🗑️ Hapus Semua", callback_data="nokos_favorit_clear")
        ])
        keyboard.append([InlineKeyboardButton("🔙 Kembali ke Nokos", callback_data="otp_menu")])

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )

    except Exception as e:
        print(f"❌ Error di nokos_favorit: {e}")

async def nokos_favorit_clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Hapus semua favorit OTP"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        # ~ KONFIRMASI
        keyboard = [
            [InlineKeyboardButton("✅ Ya, Hapus Semua", callback_data="nokos_favorit_clear_confirm")],
            [InlineKeyboardButton("❌ Tidak, Kembali", callback_data="nokos_favorit")]
        ]

        await query.edit_message_text(
            f"⚠️ *HAPUS SEMUA FAVORIT*\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Yakin ingin menghapus semua favorit OTP?\n\n"
            f"Tindakan ini tidak dapat dibatalkan.",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )

    except Exception as e:
        print(f"❌ Error di nokos_favorit_clear: {e}")

async def nokos_favorit_clear_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Eksekusi hapus semua favorit"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        # ~ HAPUS SEMUA
        data = load_favorit_otp()
        uid = str(user_id)
        if uid in data:
            data[uid] = []
            save_favorit_otp(data)
            await query.answer("✅ Semua favorit dihapus!", show_alert=True)

        # ~ KEMBALI KE MENU FAVORIT
        await nokos_favorit(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_favorit_clear_confirm: {e}")

# ==================== FAVORIT MENU USER ====================
async def favorit_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu utama produk favorit user
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        # Ambil daftar produk favorit user
        favorit_codes = get_user_favorit(user_id)

        if not favorit_codes:
            text = (
                f"⭐ 𝗙𝗔𝗩𝗢𝗥𝗜𝗧\n"
                f"{LINE_BOLD}\n\n"
                f"📭 Belum ada produk favorit.\n\n"
                f"-- Cara menambahkan:\n"
                f"   • Buka menu belanja\n"
                f"   • Cari produk yang diinginkan\n"
                f"   • Klik centang️ untuk menambah favorit\n\n"
                f"🔙 Kembali ke Menu Utama"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali", callback_data="menu")]
                ]),
                parse_mode=None
            )
            return

        # Ambil detail produk dari database admin
        all_products = load_admin_products()
        favorit_products = []

        for code in favorit_codes:
            if code in all_products and all_products[code].get("status") == "aktif":
                favorit_products.append((code, all_products[code]))

        if not favorit_products:
            text = (
                f"⭐ 𝗙𝗔𝗩𝗢𝗥𝗜𝗧\n"
                f"{LINE_BOLD}\n\n"
                f"⚠️ Produk favorit tidak tersedia.\n\n"
                f"-- Beberapa produk mungkin sudah dinonaktifkan.\n"
                f"Silakan hapus favorit yang tidak aktif.\n\n"
                f"🔙 Kembali ke Menu Utama"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali", callback_data="menu")]
                ]),
                parse_mode=None
            )
            return

        # Tampilkan produk favorit
        lines = [
            f"⭐ 𝗙𝗔𝗩𝗢𝗥𝗜𝗧\n"
            f"{LINE_BOLD}\n"
            f"📦 {len(favorit_products)} produk favorit\n"
            f"{LINE_BOLD}\n"
        ]

        keyboard = []

        for idx, (code, info) in enumerate(favorit_products, start=1):
            nama = info.get('nama', 'Unknown')
            harga = info.get('harga_jual', 0)
            kategori = info.get('kategori', 'pulsa')
            provider = info.get('provider', 'Unknown')

            lines.append(f"{idx:02d}. {nama}")
            lines.append(f"   💰 Rp {harga:,.0f}")
            lines.append(f"   📂 {kategori.upper()} · {provider}")
            lines.append("")

            keyboard.append([
                InlineKeyboardButton(
                    f"🛒 Beli {nama[:20]}",
                    callback_data=f"buy_{code}_{harga}"
                )
            ])

        # Tombol hapus favorit (opsional)
        keyboard.append([InlineKeyboardButton("❌ Hapus", callback_data="favorit_clear"),
                        InlineKeyboardButton("🔙 Kembali", callback_data="menu")]
        )

        text = "\n".join(lines)
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di favorit_menu: {e}")

async def cek_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        args = context.args
        if not args:
            await update.message.reply_text(
                "❌ Gunakan: /cek [ref_id]\n"
                "Contoh: /cek TRX_1763150400_1668998643"
            )
            return

        ref_id = args[0]
        result = cek_status_transaksi(ref_id)

        data = result.get("data", {})

        # ~ AMBIL STATUS DARI BERBAGAI KEMUNGKINAN
        status = data.get("status")
        if not status:
            status = data.get("sn", {}).get("status")
        if not status:
            status = "Unknown"

        message = data.get("message") or data.get("sn", {}).get("message") or ""

        text = (
            f"🔍 𝗖𝗘𝗞 𝗦𝗧𝗔𝗧𝗨𝗦 𝗧𝗥𝗔𝗡𝗦𝗔𝗞𝗦𝗜\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f" ❐ Ref ID  : {ref_id}\n"
            f" ❐ Status  : {status}\n"
            f" ❐ Pesan   : {message}\n"
            f"━━━━━━━━━━━━━━━━━━━━━"
        )

        await update.message.reply_text(text)
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")

async def favorit_clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Hapus semua produk favorit user
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        # Hapus semua favorit user
        data = load_favorit_user()
        uid = str(user_id)
        if uid in data:
            data[uid] = []
            save_favorit_user(data)

        await query.answer("✅ Semua favorit telah dihapus!", show_alert=True)
        await favorit_menu(update, context)

    except Exception as e:
        print(f"❌ Error di favorit_clear: {e}")

# ==================== BROADCAST ====================
async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        if update.callback_query:
            query = update.callback_query
            await query.answer()
            await query.edit_message_text("⛔ Akses ditolak!")
        return ConversationHandler.END

    query = update.callback_query
    if query:
        await query.answer()
        await query.edit_message_text(
            f"{LINE_BOLD}\n"
            f"📢  BROADCAST PESAN\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan pesan yang ingin di-broadcast ke semua user.\n"
            f"Didukung: Teks, Emoji, Stiker, Foto, Video, Dokumen, Voice.\n\n"
            f"Ketik BATAL untuk membatalkan.",
            parse_mode=None
        )
    return WAITING_BROADCAST


def fetch_digiflazz_products(category: str = "prepaid", force_refresh: bool = False) -> Dict:
    """
    Ambil daftar produk dari Digiflazz dengan cache sederhana.
    - Cek file cache, jika masih valid (5 menit), pakai itu.
    - Jika tidak, panggil API dan simpan ke cache.
    """
    # 1. CEK CACHE
    if not force_refresh and os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, 'r') as f:
                cache_data = json.load(f)

            timestamp = cache_data.get("timestamp", 0)
            products = cache_data.get("products", [])

            # Cek apakah cache masih berlaku (5 menit)
            if time.time() - timestamp < CACHE_DURATION and products:
                print("📦 Menggunakan cache Digiflazz")

                # Tambahkan status is_available berdasarkan produk di bot
                existing_products = load_admin_products()
                existing_active_codes = set()
                for code, info in existing_products.items():
                    if info.get("status") == "aktif":
                        existing_active_codes.add(code)

                for product in products:
                    code = product.get("buyer_sku_code", "")
                    product["is_available"] = code not in existing_active_codes
                    product["existing_name"] = existing_products.get(code, {}).get("nama", "")

                return {
                    "success": True,
                    "products": products,
                    "total": len(products),
                    "from_cache": True,
                    "cache_remaining": int(CACHE_DURATION - (time.time() - timestamp))
                }
        except Exception as e:
            print(f"⚠️ Gagal baca cache: {e}")

    # 2. PANGGIL API (force_refresh atau cache tidak valid)
    print("🔄 Memanggil API Digiflazz...")

    config = load_config()
    username = config.get("digiflazz", {}).get("username", "")
    api_key = config.get("digiflazz", {}).get("api_key", "")
    base_url = "https://api.digiflazz.com/v1"

    if not username or not api_key:
        return {"success": False, "error": "Username atau API Key tidak ditemukan"}

    signature = generate_signature_cmd(username, api_key, "pricelist")
    payload = {
        "cmd": "prepaid" if category == "prepaid" else "pasca",
        "username": username,
        "sign": signature
    }

    try:
        res = requests.post(f"{base_url}/price-list", json=payload, timeout=30)
        data = res.json()
        products = data.get("data", [])

        if not products:
            return {"success": False, "error": "Tidak ada produk ditemukan dari Digiflazz"}

        # SIMPAN KE CACHE
        try:
            cache_data = {
                "timestamp": time.time(),
                "products": products
            }
            with open(CACHE_FILE, 'w') as f:
                json.dump(cache_data, f, indent=2)
            print(f"✅ Cache disimpan: {len(products)} produk")
        except Exception as e:
            print(f"⚠️ Gagal simpan cache: {e}")

        # Tambahkan status is_available
        existing_products = load_admin_products()
        existing_active_codes = set()
        for code, info in existing_products.items():
            if info.get("status") == "aktif":
                existing_active_codes.add(code)

        for product in products:
            code = product.get("buyer_sku_code", "")
            product["is_available"] = code not in existing_active_codes
            product["existing_name"] = existing_products.get(code, {}).get("nama", "")

        return {
            "success": True,
            "products": products,
            "total": len(products),
            "from_cache": False,
            "cache_remaining": CACHE_DURATION
        }

    except requests.exceptions.Timeout:
        return {"success": False, "error": "Timeout: Koneksi ke Digiflazz terlalu lambat"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "Gagal terhubung ke server Digiflazz"}
    except json.JSONDecodeError:
        return {"success": False, "error": "Respons server tidak valid"}
    except Exception as e:
        return {"success": False, "error": str(e)}

async def blacklist_interceptor(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Mengecek apakah user di-blacklist. Jika ya, blokir akses
    dan hentikan pemrosesan update lebih lanjut.
    Admin TIDAK terkena blokir ini.
    """
    user = update.effective_user
    if not user:
        return

    # Admin selalu bisa akses, tidak pernah diblokir
    if is_admin(user.id):
        return

    if is_user_blacklisted(user.id):
        text = (
            f"🚫 AKSES DITOLAK\n\n"
            f"Maaf, akun Anda telah diblokir dari layanan ini.\n"
            f"Silakan hubungi admin jika ini adalah kesalahan.\n\n"
            f"👥 Admin: @awan_yz"
        )

        try:
            if update.callback_query:
                await update.callback_query.answer(
                    "🚫 AKUN ANDA DIBLOKIR....",
                    show_alert=True
                )
            elif update.message:
                await update.message.reply_text(text, parse_mode=None)
        except Exception as e:
            print(f"⚠️ Gagal kirim notifikasi blacklist: {e}")

        # Hentikan semua pemrosesan handler lain untuk update ini
        raise ApplicationHandlerStop

async def handle_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = load_user_data()
    users = list(user_data["users"].keys())
    if not users:
        await update.message.reply_text("❌ Tidak ada user yang terdaftar.")
        return ConversationHandler.END

    status_msg = await update.message.reply_text("⏳ Mengirim broadcast...")
    success, failed = 0, 0

    for uid in users:
        try:
            chat_id = int(uid)
            if update.message.text:
                await context.bot.send_message(chat_id=chat_id, text=update.message.text, parse_mode=None)
            elif update.message.photo:
                await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=update.message.photo[-1].file_id,
                    caption=update.message.caption,
                    parse_mode='Markdown' if update.message.caption else None
                )
            elif update.message.video:
                await context.bot.send_video(
                    chat_id=chat_id,
                    video=update.message.video.file_id,
                    caption=update.message.caption,
                    parse_mode='Markdown' if update.message.caption else None
                )
            elif update.message.sticker:
                await context.bot.send_sticker(chat_id=chat_id, sticker=update.message.sticker.file_id)
            elif update.message.document:
                await context.bot.send_document(
                    chat_id=chat_id,
                    document=update.message.document.file_id,
                    caption=update.message.caption,
                    parse_mode='Markdown' if update.message.caption else None
                )
            elif update.message.animation:
                await context.bot.send_animation(
                    chat_id=chat_id,
                    animation=update.message.animation.file_id,
                    caption=update.message.caption,
                    parse_mode='Markdown' if update.message.caption else None
                )
            elif update.message.voice:
                await context.bot.send_voice(chat_id=chat_id, voice=update.message.voice.file_id)
            elif update.message.audio:
                await context.bot.send_audio(
                    chat_id=chat_id,
                    audio=update.message.audio.file_id,
                    caption=update.message.caption,
                    parse_mode='Markdown' if update.message.caption else None
                )
            success += 1
            await asyncio.sleep(0.05)
        except Exception as e:
            failed += 1
            print(f"❌ Gagal kirim ke {uid}: {e}")

    await status_msg.edit_text(
        f"{LINE_BOLD}\n"
        f"✅  BROADCAST SELESAI\n"
        f"{LINE_BOLD}\n\n"
        f"📤 Berhasil : {success}\n"
        f"❌ Gagal    : {failed}",
        parse_mode=None
    )
    return ConversationHandler.END

async def broadcast_new_product(product_name: str, product_code: str, product_price: int, kategori: str, context: ContextTypes.DEFAULT_TYPE) -> Dict:
    user_data = load_user_data()
    users = list(user_data["users"].keys())
    if not users:
        return {"success": 0, "failed": 0}

    category_names = {
        "pulsa": "𝗣𝗨𝗟𝗦𝗔 𝗥𝗘𝗚𝗨𝗟𝗘𝗥 ",
        "data": "𝗣𝗔𝗞𝗘𝗧 𝗗𝗔𝗧𝗔",
        "pln": "𝗧𝗢𝗞𝗘𝗡 𝗣𝗟𝗡",
        "game": "𝗧𝗢𝗣𝗨𝗣 𝗚𝗔𝗠𝗘",
        "emoney": "💳 E-WALLET"
    }

    text = (
        f"🎉  PRODUK BARU TERSEDIA\n"
        f"{LINE_BOLD}\n\n"
        f"📦 {product_name}\n"
        f"💰 Rp {product_price:,.0f}\n"
        f"📂 {category_names.get(kategori, kategori)}\n\n"
        f"✨ Segera dapatkan produk terbaru kami!\n"
        f"Ketuk tombol di bawah untuk langsung membeli."
    )

    keyboard = [[
        InlineKeyboardButton(
            "🛒  Beli Sekarang",
            callback_data=f"buy_direct_{product_code}|{product_price}"
        )
    ]]

    success, failed = 0, 0
    for uid in users:
        try:
            await context.bot.send_message(
                chat_id=int(uid),
                text=text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
            success += 1
            await asyncio.sleep(0.05)
        except Exception as e:
            failed += 1
            print(f"❌ Gagal broadcast ke {uid}: {e}")

    return {"success": success, "failed": failed}

# ==================== STATES ====================
WAITING_NUMBER, WAITING_CONFIRM = range(2)
WAITING_ADD_CODE, WAITING_ADD_PROFIT = range(10, 12)
WAITING_ADD_BROADCAST_CODE, WAITING_ADD_BROADCAST_PROFIT = range(14, 16)
WAITING_DELETE_CODE = range(20, 21)
WAITING_BROADCAST = range(30, 31)
WAITING_POSTPAID_ID = range(40, 41)
WAITING_POSTPAID_CONFIRM = range(42, 43)
SELECTING_PLN_TYPE = range(50, 51)
WAITING_DEPOSIT_AMOUNT = 71
WAITING_ADD_POSTPAID_CODE, WAITING_ADD_POSTPAID_PROFIT = range(60, 62)
WAITING_DIGIFLAZZ_PROFIT = 80
WAITING_ADD_ALL_PROFIT = 81
WAITING_DELETE_SELECT = 82
WAITING_ADD_ALL_CATEGORY = 83
WAITING_ADD_ALL_PROVIDER = 84
WAITING_MANAGE_USER_ID = 85
WAITING_MANAGE_USER_TOPUP = 86
WAITING_MANAGE_USER_SEARCH = 87
WAITING_ADD_BLACKLIST = 88
WAITING_REMOVE_BLACKLIST = 89
WAITING_MANAGE_USER_MINUS = 90
WAITING_FEEDBACK = 91
WAITING_REPLY_FEEDBACK = 92
WAITING_GROUP_NAME = 113
WAITING_GROUP_NAME_NEW = 114
WAITING_PRODUCT_GROUP = 115
WAITING_GROUP_DELETE = 116
WAITING_EDIT_PRODUCT = 120
WAITING_EDIT_FIELD = 121
WAITING_EDIT_VALUE = 122
WAITING_NOKOS_SERVICE = 123
WAITING_NOKOS_COUNTRY = 124
WAITING_NOKOS_OPERATOR = 125
WAITING_NOKOS_SEARCH = 126

# ==================== REFUND OTOMATIS DENGAN LOOP ====================

async def auto_refund_loop(context: ContextTypes.DEFAULT_TYPE):
    """
    Loop untuk mengecek dan refund order expired secara otomatis
    Berjalan setiap 30 detik
    """
    try:
        print("🔄 Running auto-refund loop...")

        trx_data = load_nokos_transactions()
        current_time = datetime.now()

        refund_count = 0
        expired_count = 0

        for uid, user_trx in trx_data.items():
            for order_id, data in user_trx.items():
                # ~ SKIP JIKA SUDAH EXPIRED ATAU SUDAH DIREFUND ATAU DICANCEL
                if data.get("status") in ["expired", "canceled", "completed"]:
                    continue

                if data.get("refunded", False):
                    continue

                # ~ CEK APAKAH SUDAH DAPAT OTP (CEK KE RUMAHOTP)
                try:
                    result = rumahotp_check_order(order_id)
                    if result.get("success"):
                        order_data = result.get("data", {})
                        otp_code = order_data.get("otp_code")
                        status_rumahotp = order_data.get("status", "")

                        # ~ JIKA SUDAH COMPLETED ATAU DAPAT OTP, SKIP REFUND
                        if status_rumahotp.lower() == "completed" or (otp_code and str(otp_code).strip() not in ["", "-", "None"]):
                            # ~ UPDATE STATUS DI DATABASE JADI COMPLETED
                            data["status"] = "completed"
                            data["otp_code"] = otp_code
                            user_id = int(uid)
                            save_nokos_transaction(user_id, order_id, data)
                            print(f"✅ Order {order_id} sudah completed (OTP: {otp_code}), skip refund")
                            continue
                except Exception as e:
                    print(f"⚠️ Gagal cek status order {order_id}: {e}")

                # ~ CEK EXPIRED
                expired_at = data.get("expired_at")
                if not expired_at:
                    continue

                try:
                    if isinstance(expired_at, (int, float)):
                        expired_dt = datetime.fromtimestamp(expired_at / 1000)
                    else:
                        expired_dt = datetime.fromisoformat(expired_at.replace('Z', '+00:00'))

                    if current_time > expired_dt:
                        expired_count += 1
                        user_id = int(uid)
                        price = data.get("price", 0)

                        # ~ CEK LAGI STATUS DI RUMAHOTP SEBELUM REFUND
                        try:
                            check_result = rumahotp_check_order(order_id)
                            if check_result.get("success"):
                                check_data = check_result.get("data", {})
                                otp_code = check_data.get("otp_code")
                                status_rumahotp = check_data.get("status", "")

                                # ~ JIKA SUDAH COMPLETED ATAU DAPAT OTP, SKIP REFUND
                                if status_rumahotp.lower() == "completed" or (otp_code and str(otp_code).strip() not in ["", "-", "None"]):
                                    data["status"] = "completed"
                                    data["otp_code"] = otp_code
                                    save_nokos_transaction(user_id, order_id, data)
                                    print(f"✅ Order {order_id} sudah completed, skip refund")
                                    continue
                        except Exception as e:
                            print(f"⚠️ Gagal cek status order {order_id} sebelum refund: {e}")

                        # ~ REFUND SALDO (HANYA JIKA BELUM DIRFFUND DAN BELUM DAPAT OTP)
                        if price > 0 and not data.get("refunded", False):
                            refund_balance(user_id, price)
                            refund_count += 1

                            data["status"] = "expired"
                            data["refunded"] = True
                            data["refunded_at"] = current_time.isoformat()
                            save_nokos_transaction(user_id, order_id, data)

                            try:
                                await context.bot.send_message(
                                    chat_id=user_id,
                                    text=(
                                        f"🔄 REFUND OTOMATIS\n"
                                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                                        f"💰 Refund: Rp {price:,.0f}\n"
                                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                                        f"Waktu pembayaran telah habis.\n"
                                        f"Saldo Anda telah dikembalikan."
                                    ),
                                    parse_mode='HTML'
                                )
                            except Exception as e:
                                print(f"⚠️ Gagal kirim notifikasi refund ke {user_id}: {e}")

                            print(f"💰 Refund Rp{price:,} ke user {user_id} untuk order {order_id}")
                        else:
                            print(f"ℹ️ Order {order_id} sudah direfund atau sudah dapat OTP, skip")

                except Exception as e:
                    print(f"⚠️ Error parsing expired_at untuk {order_id}: {e}")
                    continue

        if refund_count > 0 or expired_count > 0:
            print(f"✅ Auto-refund: {refund_count} refund, {expired_count} expired")

    except Exception as e:
        print(f"❌ Error di auto_refund_loop: {e}")

async def nokos_search_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Prompt untuk memasukkan keyword pencarian
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        text = (
            f"🔍 *CARI LAYANAN OTP*\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Masukkan nama layanan yang ingin dicari.\n"
            f"Contoh: `whatsapp`, `telegram`, `grab`\n\n"
            f"-- Pencarian tidak case sensitive.\n"
            f"Ketik *BATAL* untuk membatalkan."
        )

        await query.edit_message_text(
            text,
            parse_mode='Markdown'
        )
        return WAITING_NOKOS_SEARCH

    except Exception as e:
        print(f"❌ Error di nokos_search_prompt: {e}")
        return ConversationHandler.END

async def nokos_search_handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle input keyword pencarian
    """
    try:
        keyword = update.message.text.strip()

        if keyword.upper() == "BATAL":
            await update.message.reply_text("❌ Pencarian dibatalkan.")
            # ~ PANGGIL MENU OTP
            await otp_menu(update, context)
            return ConversationHandler.END

        if not keyword:
            await update.message.reply_text("❌ Masukkan kata kunci pencarian!")
            return WAITING_NOKOS_SEARCH

        # ~ SIMPAN KEYWORD KE CONTEXT
        context.user_data['nokos_search_keyword'] = keyword
        context.user_data['nokos_service_page'] = 0

        # ~ KIRIM PESAN LOADING
        loading_msg = await update.message.reply_text(f"🔄 Mencari: '{keyword}'...")

        # ~ PANGGIL ULANG MENU DENGAN HASIL PENCARIAN
        # ~ GUNAKAN context.bot UNTUK MENGIRIM HASIL
        await show_search_result(update, context, keyword, loading_msg)

        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di nokos_search_handle: {e}")
        return ConversationHandler.END

async def show_search_result(update: Update, context: ContextTypes.DEFAULT_TYPE, keyword: str, loading_msg=None):
    """
    Menampilkan hasil pencarian (tanpa callback_query)
    """
    try:
        # ~ HAPUS PESAN LOADING
        if loading_msg:
            try:
                await loading_msg.delete()
            except:
                pass

        user_id = update.effective_user.id

        # ~ AMBIL DATA LAYANAN
        services_data = context.user_data.get('nokos_services_data')

        if not services_data:
            services = rumahotp_services()
            if not services.get("success"):
                await update.message.reply_text(f"❌ Gagal ambil layanan: {services.get('error')}")
                return
            services_data = services.get("data", [])
            context.user_data['nokos_services_data'] = services_data

        # ~ FILTER DATA BERDASARKAN KEYWORD
        filtered_services = cari_layanan(services_data, keyword)
        total_services = len(filtered_services)

        if not filtered_services:
            await update.message.reply_text(
                f"🔍 Tidak ada layanan yang cocok dengan '{keyword}'.\n\n"
                f"-- Coba gunakan kata kunci lain.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Reset Pencarian", callback_data="nokos_search_reset")],
                    [InlineKeyboardButton("🔙 Kembali ke Menu OTP", callback_data="otp_menu")]
                ])
            )
            return

        # ~ BUAT TEXT HASIL PENCARIAN
        text = (
            f"📞 *NOKOS OTP*\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"🔍 Hasil pencarian: '{keyword}' ({total_services} ditemukan)\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Pilih layanan yang ingin diverifikasi:"
        )

        # ~ BUAT KEYBOARD 2 KOLOM PER BARIS
        keyboard = []
        row = []

        for idx, svc in enumerate(filtered_services[:10], start=1):  # ~ MAKS 10 HASIL
            code = svc.get("service_code")
            name = svc.get("service_name", "Unknown")

            display_name = name
            if len(display_name) > 20:
                display_name = display_name[:17] + "..."

            row.append(
                InlineKeyboardButton(
                    display_name,
                    callback_data=f"nokos_service_{code}"
                )
            )

            if len(row) == 2 or idx == len(filtered_services[:10]):
                keyboard.append(row)
                row = []

        # ~ TOMBOL SEARCH & RESET
        keyboard.append([
            InlineKeyboardButton("🔍 Cari Lagi", callback_data="nokos_search_prompt"),
            InlineKeyboardButton("🔄 Reset", callback_data="nokos_search_reset")
        ])
        keyboard.append([InlineKeyboardButton("🔙 Menu OTP", callback_data="otp_menu")])

        await update.message.reply_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )

    except Exception as e:
        print(f"❌ Error di show_search_result: {e}")
        await update.message.reply_text(f"❌ Terjadi kesalahan: {str(e)[:100]}")

async def nokos_search_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Reset pencarian (kembali ke semua layanan)
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # ~ HAPUS KEYWORD
        context.user_data['nokos_search_keyword'] = ""
        context.user_data['nokos_service_page'] = 0

        await query.edit_message_text("🔄 Reset pencarian...")

        # ~ PANGGIL ULANG MENU
        await nokos_menu(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_search_reset: {e}")

# ==================== NOKOS OTP HANDLER ====================

async def nokos_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu utama Nokos OTP - 5 item per halaman + Compact tombol"""
    try:
        # ~ CEK APAKAH DARI CALLBACK ATAU MESSAGE
        if update.callback_query:
            query = update.callback_query
            await query.answer()
            user_id = query.from_user.id
            edit_func = query.edit_message_text
        else:
            user_id = update.effective_user.id
            edit_func = update.message.reply_text

        # ~ CEK SALDO RUMAHOTP
        balance = rumahotp_balance()
        if balance.get("success"):
            saldo = balance.get("data", {}).get("formated", "Rp0")
        else:
            saldo = "⚠️ Gagal cek saldo"

        # ~ CEK ORDER AKTIF
        active_order = get_user_active_nokos(user_id)
        if active_order:
            expired_at = active_order.get("expired_at")
            time_str = "⏳"
            if expired_at:
                try:
                    if isinstance(expired_at, (int, float)):
                        expired_dt = datetime.fromtimestamp(expired_at / 1000)
                    else:
                        expired_dt = datetime.fromisoformat(expired_at.replace('Z', '+00:00'))
                    remaining = (expired_dt - datetime.now()).total_seconds()
                    if remaining > 0:
                        minutes = int(remaining // 60)
                        seconds = int(remaining % 60)
                        time_str = f"⏳ {minutes}m {seconds}d"
                    else:
                        time_str = "⏰ Expired"
                except:
                    time_str = "⏳"

            keyboard = [
                [InlineKeyboardButton("📋 Cek Status", callback_data=f"nokos_status_{active_order['order_id']}")],
                [InlineKeyboardButton("❌ Batalkan", callback_data=f"nokos_cancel_{active_order['order_id']}")],
                [InlineKeyboardButton("⭐ Favorit", callback_data="nokos_favorit")],
                [InlineKeyboardButton("🔙 Menu OTP", callback_data="otp_menu")]
            ]
            await edit_func(
                f"📞 *NOKOS VIRTUAL OTP*\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"⏳ Anda memiliki order aktif:\n"
                f"🆔 Order: {active_order['order_id']}\n"
                f"📞 Nomor: {active_order.get('phone', 'Belum didapat')}\n"
                f"📊 Status: {active_order.get('status', 'pending')}\n"
                f"{time_str}",
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
            return

        # ~ AMBIL DATA LAYANAN
        services_data = context.user_data.get('nokos_services_data')

        if not services_data:
            services = rumahotp_services()
            if not services.get("success"):
                await edit_func(f"❌ Gagal ambil layanan: {services.get('error')}")
                return
            services_data = services.get("data", [])
            context.user_data['nokos_services_data'] = services_data
            context.user_data['nokos_service_page'] = 0
            context.user_data['nokos_search_keyword'] = ""

        if not services_data:
            await edit_func("❌ Tidak ada layanan tersedia.")
            return

        # ~ CEK APAKAH ADA KEYWORD PENCARIAN
        keyword = context.user_data.get('nokos_search_keyword', '')

        # ~ FILTER DATA BERDASARKAN KEYWORD
        if keyword:
            filtered_services = cari_layanan(services_data, keyword)
            total_services = len(filtered_services)
            title = f"🔍 Hasil pencarian: '{keyword}' ({total_services} ditemukan)"
        else:
            filtered_services = services_data
            total_services = len(filtered_services)
            title = "📋 Pilih layanan yang ingin diverifikasi:"

        if not filtered_services:
            await edit_func(
                f"🔍 Tidak ada layanan yang cocok dengan '{keyword}'.\n\n"
                f"-- Coba gunakan kata kunci lain.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Reset Pencarian", callback_data="nokos_search_reset")],
                    [InlineKeyboardButton("🔙 Kembali ke Menu OTP", callback_data="otp_menu")]
                ])
            )
            return

        # ~ PAGINATION: 5 item per halaman
        page = context.user_data.get('nokos_service_page', 0)
        items_per_page = 5
        total_pages = (total_services + items_per_page - 1) // items_per_page if total_services > 0 else 1

        if page >= total_pages:
            page = total_pages - 1
            context.user_data['nokos_service_page'] = page
        if page < 0:
            page = 0
            context.user_data['nokos_service_page'] = page

        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, total_services)
        current_services = filtered_services[start_idx:end_idx]

        # ~ ========================================
        # ~ AMBIL FAVORIT USER
        # ~ ========================================
        favorit_list = get_user_favorit_otp(user_id)
        favorit_codes = [f.get("code") for f in favorit_list]
        context.user_data['favorit_codes'] = favorit_codes

        # ~ BUAT TABEL LAYANAN
        text = (
            f"📞 *NOKOS VIRTUAL OTP*\n"
            f"📋 Halaman {page + 1}/{total_pages} · {total_services} layanan\n\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
        )

        for idx, svc in enumerate(current_services, start=1):
            nomor = start_idx + idx
            name = svc.get("service_name", "Unknown")
            code = svc.get("service_code")

            # ~ CEK FAVORIT
            is_fav = code in favorit_codes
            fav_mark = "⭐" if is_fav else " "

            # ~ POTONG NAMA
            display_name = name
            if len(display_name) > 18:
                display_name = display_name[:15] + "..."

            # ~ TAMPILKAN DI TABEL
            text += f"  {nomor:02d} -{fav_mark} {display_name:<16}\n"

        text += f"━━━━━━━━━━━━━━━━━━━━━\n\n"
        text += f"Ketuk angka di bawah untuk memilih\n"
        text += f"Ketuk 📌 untuk tambah favorit"

        # ~ ========================================
        # ~ BARIS 1: TOMBOL ANGKA (5 tombol)
        # ~ ========================================
        keyboard = []
        row = []

        for idx, svc in enumerate(current_services, start=1):
            nomor = start_idx + idx
            code = svc.get("service_code")

            row.append(
                InlineKeyboardButton(
                    f"{nomor:02d}",
                    callback_data=f"nokos_service_{code}"
                )
            )

        keyboard.append(row)

        # ~ ========================================
        # ~ BARIS 2: TOMBOL FAVORIT (⭐/➕)
        # ~ ========================================
        fav_row = []

        for idx, svc in enumerate(current_services, start=1):
            code = svc.get("service_code")
            is_fav = code in favorit_codes
            fav_icon = "⭐" if is_fav else "➕"

            fav_row.append(
                InlineKeyboardButton(
                    fav_icon,
                    callback_data=f"nokos_favorit_toggle_{code}"
                )
            )

        keyboard.append(fav_row)

        # ~ NAVIGASI
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Kembali", callback_data="nokos_service_prev"))
        if end_idx < total_services:
            nav.append(InlineKeyboardButton("Lanjut ➡️", callback_data="nokos_service_next"))
        if nav:
            keyboard.append(nav)

        # ~ TOMBOL FAVORIT MENU & SEARCH
        keyboard.append([
            InlineKeyboardButton("🔍 Cari", callback_data="nokos_search_prompt")
        ])

        # ~ TOMBOL RESET (jika ada keyword)
        if keyword:
            keyboard.append([InlineKeyboardButton("🔄 Reset Pencarian", callback_data="nokos_search_reset")])

        keyboard.append([InlineKeyboardButton("🔙 Menu OTP", callback_data="otp_menu")])

        # ~ ========================================
        # ~ EDIT MESSAGE (TANGANI ERROR "Message is not modified")
        # ~ ========================================
        try:
            await edit_func(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        except Exception as e:
            if "Message is not modified" in str(e):
                print("ℹ️ Pesan tidak berubah, skip edit")
                pass
            else:
                raise e

        return WAITING_NOKOS_SERVICE

    except Exception as e:
        print(f"❌ Error di nokos_menu: {e}")
        return ConversationHandler.END

async def nokos_service_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman sebelumnya untuk daftar layanan"""
    try:
        query = update.callback_query
        if query:
            await query.answer()

        # ~ AMBIL PAGE SAAT INI
        page = context.user_data.get('nokos_service_page', 0)
        if page > 0:
            context.user_data['nokos_service_page'] = page - 1

        # ~ PANGGIL ULANG nokos_menu
        await nokos_menu(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_service_prev_page: {e}")

async def nokos_service_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman selanjutnya untuk daftar layanan"""
    try:
        query = update.callback_query
        if query:
            await query.answer()

        # ~ AMBIL DATA DARI CONTEXT
        services_data = context.user_data.get('nokos_services_data', [])
        max_page = (len(services_data) + 4) // 5 - 1 if services_data else 0
        page = context.user_data.get('nokos_service_page', 0)

        if page < max_page:
            context.user_data['nokos_service_page'] = page + 1

        # ~ PANGGIL ULANG nokos_menu
        await nokos_menu(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_service_next_page: {e}")

async def nokos_select_service(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pilih layanan → tampilkan negara dengan pagination"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # ~ LOADING
        await query.edit_message_text("🔄 Tunggu sebentar ya....")

        service_id = query.data.replace("nokos_service_", "")
        context.user_data['nokos_service_id'] = service_id
        context.user_data['nokos_country_page'] = 0

        # ~ RESET DATA NEGARA LAMA
        context.user_data['nokos_countries'] = []

        # ~ SIMPAN NAMA LAYANAN
        services = rumahotp_services()
        service_name = "OTP"  # Default
        if services.get("success"):
            for svc in services.get("data", []):
                if str(svc.get("service_code")) == service_id:
                    service_name = svc.get("service_name", "OTP")
                    context.user_data['nokos_service_name'] = service_name
                    break

        # ~ AMBIL DAFTAR NEGARA
        countries = rumahotp_countries(service_id)

        if not countries.get("success"):
            error_msg = countries.get("error", "Unknown error")
            await query.edit_message_text(
                f"❌ Gagal ambil negara: {error_msg}\n\n"
                f"-- Kemungkinan:\n"
                f"• Layanan tidak tersedia\n"
                f"• Tidak ada negara yang mendukung\n"
                f"• Coba pilih layanan lain",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Pilih Layanan Lain", callback_data="nokos_menu")]
                ])
            )
            return

        countries_data = countries.get("data", [])

        if not countries_data:
            await query.edit_message_text(
                f"❌ Tidak ada negara tersedia untuk layanan ini.\n\n"
                f"-- Silakan pilih layanan lain.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Pilih Layanan Lain", callback_data="nokos_menu")]
                ])
            )
            return

        context.user_data['nokos_countries'] = countries_data

        await show_country_list(update, context)
        return WAITING_NOKOS_COUNTRY

    except Exception as e:
        print(f"❌ Error di nokos_select_service: {e}")
        return ConversationHandler.END

async def show_country_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan daftar negara dalam format tabel dengan tombol angka"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # ~ AMBIL DATA DARI CONTEXT
        countries_data = context.user_data.get('nokos_countries', [])

        # ~ JIKA DATA KOSONG, AMBIL ULANG DARI API
        if not countries_data:
            service_id = context.user_data.get('nokos_service_id')
            if not service_id:
                if query:
                    await query.edit_message_text(
                        "❌ Data hilang. Silakan pilih layanan dari awal.",
                        reply_markup=InlineKeyboardMarkup([
                            [InlineKeyboardButton("🔙 Kembali", callback_data="nokos_menu")]
                        ])
                    )
                return

            await query.edit_message_text("🔄 Tunggu sebentar ya....")

            countries = rumahotp_countries(service_id)
            if countries.get("success"):
                countries_data = countries.get("data", [])
                context.user_data['nokos_countries'] = countries_data
            else:
                if query:
                    await query.edit_message_text(
                        f"❌ Gagal ambil negara: {countries.get('error')}",
                        reply_markup=InlineKeyboardMarkup([
                            [InlineKeyboardButton("🔙 Kembali", callback_data="nokos_menu")]
                        ])
                    )
                return

        if not countries_data:
            if query:
                await query.edit_message_text(
                    "❌ Tidak ada negara tersedia.",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("🔙 Kembali", callback_data="nokos_menu")]
                    ])
                )
            return

        # ~ PAGINATION
        page = context.user_data.get('nokos_country_page', 0)
        items_per_page = 10
        total_items = len(countries_data)
        total_pages = (total_items + items_per_page - 1) // items_per_page if total_items > 0 else 1

        if page >= total_pages:
            page = total_pages - 1
            context.user_data['nokos_country_page'] = page
        if page < 0:
            page = 0
            context.user_data['nokos_country_page'] = page

        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, total_items)
        current_countries = countries_data[start_idx:end_idx]

        # ~ BUAT TABEL NEGARA
        text = (
            f"🌍 Pilih Negara\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"📋 Halaman {page + 1}/{total_pages} · {total_items} negara\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
        )

        for idx, country in enumerate(current_countries, start=1):
            nomor = start_idx + idx
            name = country.get("name", "Unknown")

            display_name = name
            if len(display_name) > 18:
                display_name = display_name[:15] + "..."

            text += f"  {nomor:02d} - {display_name:<18}\n"

        text += f"━━━━━━━━━━━━━━━━━━━━━\n"
        text += f"\nKetuk nomor di bawah untuk memilih negara"

        # ~ BUAT TOMBOL
        keyboard = []
        row = []

        for idx, country in enumerate(current_countries, start=1):
            nomor = start_idx + idx
            number_id = country.get("number_id")

            row.append(
                InlineKeyboardButton(
                    f"{nomor}",
                    callback_data=f"nokos_country_{number_id}"
                )
            )

            if len(row) == 5 or idx == len(current_countries):
                keyboard.append(row)
                row = []

        # ~ NAVIGASI
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Kembali", callback_data="nokos_country_prev"))
        if end_idx < total_items:
            nav.append(InlineKeyboardButton("Lanjut ➡️", callback_data="nokos_country_next"))
        if nav:
            keyboard.append(nav)

        keyboard.append([InlineKeyboardButton("🔙 Menu Utama", callback_data="nokos_menu")])

        if query:
            # ~ FIX: Coba edit, tapi abaikan error "Message is not modified"
            try:
                await query.edit_message_text(
                    text,
                    reply_markup=InlineKeyboardMarkup(keyboard),
                    parse_mode=None
                )
            except Exception as e:
                # ~ HANYA TANGANI ERROR INI
                if "Message is not modified" in str(e):
                    # Diamkan saja, tidak perlu direspon
                    pass
                else:
                    # Error lain tetap ditampilkan
                    raise e

    except Exception as e:
        print(f"❌ Error di show_country_list: {e}")

async def nokos_country_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman sebelumnya untuk daftar negara"""
    try:
        query = update.callback_query
        if query:
            await query.answer()

        page = context.user_data.get('nokos_country_page', 0)
        if page > 0:
            context.user_data['nokos_country_page'] = page - 1

        await show_country_list(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_country_prev_page: {e}")

async def nokos_country_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman selanjutnya untuk daftar negara"""
    try:
        query = update.callback_query
        if query:
            await query.answer()

        page = context.user_data.get('nokos_country_page', 0)
        countries_data = context.user_data.get('nokos_countries', [])
        max_page = (len(countries_data) + 9) // 10 - 1

        if page < max_page:
            context.user_data['nokos_country_page'] = page + 1

        await show_country_list(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_country_next_page: {e}")

async def nokos_select_country(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pilih negara → tampilkan provider dengan markup"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # LOADING
        await query.edit_message_text("🔄 Tunggu sebentar ya....")

        # VALIDASI
        data_raw = query.data
        if not data_raw.startswith("nokos_country_"):
            return
        if data_raw in ["nokos_country_prev", "nokos_country_next"]:
            return

        data = data_raw.replace("nokos_country_", "").split("_")

        if len(data) < 1:
            await query.edit_message_text("❌ Data tidak valid.")
            return

        try:
            number_id = int(data[0])
        except ValueError:
            await query.edit_message_text("❌ Data tidak valid.")
            return

        # ✅ SIMPAN KE CONTEXT
        context.user_data['nokos_number_id'] = number_id
        context.user_data['nokos_price'] = 0
        context.user_data['nokos_provider_page'] = 0

        # ✅ PANGGIL show_provider_list
        await show_provider_list(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_select_country: {e}")
        return ConversationHandler.END

async def nokos_order_execute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Eksekusi pemesanan nomor virtual - Potong Saldo Bot"""
    try:
        query = update.callback_query
        if not query:
            return

        # LOADING
        await query.answer()
        await query.edit_message_text("🔄 Tunggu sebentar ya....")

        # VALIDASI
        data_raw = query.data
        if not data_raw.startswith("nokos_provider_"):
            return

        if data_raw in ["nokos_provider_prev", "nokos_provider_next"]:
            return

        # ✅ PARSE DENGAN BENAR: 3 DATA (number_id, provider_id, price)
        data = data_raw.replace("nokos_provider_", "").split("_")

        # ✅ CEK LENGTH: harus 3
        if len(data) < 3:
            await query.edit_message_text("❌ Data tidak valid.")
            return

        try:
            number_id = int(data[0])
            provider_id = int(data[1])
            price = int(data[2])  # ✅ AMBIL HARGA DARI CALLBACK
        except ValueError:
            await query.edit_message_text("❌ Data tidak valid.")
            return

        user_id = query.from_user.id
        user_name = query.from_user.full_name or "Unknown"
        operator_id = 0

        # AMBIL NAMA LAYANAN
        service_name = context.user_data.get('nokos_service_name', 'Nokos OTP')

        # ✅ CEK APAKAH HARGA VALID
        if price == 0:
            # Fallback: ambil dari API
            service_id = context.user_data.get('nokos_service_id')
            if number_id and service_id:
                countries = rumahotp_countries(service_id)
                if countries.get("success"):
                    for c in countries.get("data", []):
                        if c.get("number_id") == number_id:
                            pricelist = c.get("pricelist", [])
                            if pricelist:
                                price_modal = pricelist[0].get("price", 0)
                                price = get_nokos_price(price_modal)
                                break

        if price == 0:
            await query.edit_message_text("❌ Harga tidak valid. Silakan pilih ulang.")
            return

        # ✅ CEK SALDO USER
        if get_balance(user_id) < price:
            await query.edit_message_text(
                f"❌ Saldo tidak mencukupi!\n"
                f"💰 Harga: Rp {price:,.0f}\n"
                f"💳 Saldo Anda: Rp {get_balance(user_id):,.0f}\n\n"
                f"Silakan topup saldo terlebih dahulu.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("💰 Topup Saldo", callback_data="deposit_menu")],
                    [InlineKeyboardButton("🔙 Menu Nokos", callback_data="nokos_menu")]
                ])
            )
            return

        # ✅ PROSES ORDER KE RUMAHOTP
        result = rumahotp_order(number_id, provider_id, operator_id)

        if not result.get("success"):
            error_msg = result.get('error', 'Unknown error')

            if "stock" in error_msg.lower() or "habis" in error_msg.lower():
                text = (
                    f"❌ Gagal order: {error_msg}\n\n"
                    f"Stok penyedia sedang habis.\n"
                    f"Silakan coba beberapa menit lagi."
                )
            else:
                text = f"❌ Gagal order: {error_msg}"

            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali ke Nokos", callback_data="nokos_menu")]
                ])
            )
            return

        order_data = result.get("data", {})
        order_id = order_data.get("order_id")
        phone = order_data.get("phone_number")
        expired_at = order_data.get("expired_at")

        expired_formatted = format_expired_time(expired_at)

        # ✅ POTONG SALDO USER
        deduct_balance(user_id, price)
        new_balance = get_balance(user_id)

        # ✅ SIMPAN KE DATABASE NOKOS
        save_nokos_transaction(user_id, order_id, {
            "service_id": context.user_data.get('nokos_service_id'),
            "service_name": service_name,
            "phone": phone,
            "price": price,
            "status": "ordered",
            "expired_at": expired_at,
            "created_at": datetime.now().isoformat(),
            "refunded": False,
            "otp_code": None
        })

        # ✅ SIMPAN LOG TRANSAKSI GLOBAL
        save_log(
            user_id=user_id,
            product_name=f"📞 {service_name}",
            price=price,
            target=phone,
            status="Sukses",
            error_msg="",
            user_name=user_name
        )

        # ✅ KIRIM NOTIFIKASI SUKSES
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"✅ ORDER BERHASIL\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📞 Nomor Virtual: {phone}\n"
            f"💳 Harga: Rp {price:,.0f}\n"
            f"💰 Saldo: Rp {new_balance:,.0f}\n"
            f"🧾 Order ID: {order_id}\n"
            f"⏰ Berlaku: {expired_formatted}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"Tunggu kode OTP di nomor virtual Anda.\n"
            f"Jangan share kode OTP ke siapapun!"
        )

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Cek Status", callback_data=f"nokos_status_{order_id}")],
                [InlineKeyboardButton("❌ Batalkan", callback_data=f"nokos_cancel_{order_id}")],
                [InlineKeyboardButton("🔙 Menu Utama", callback_data="nokos_menu")],
            ]),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di nokos_order_execute: {e}")
        import traceback
        traceback.print_exc()
        try:
            await query.edit_message_text(
                "❌ Terjadi kesalahan. Silakan coba lagi.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali", callback_data="nokos_menu")]
                ])
            )
        except Exception as e2:
            print(f"⚠️ Gagal kirim pesan error: {e2}")

async def nokos_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cek status dan OTP + auto log ke channel saat sukses"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        data_raw = query.data
        if not data_raw.startswith("nokos_status_"):
            return

        order_id = data_raw.replace("nokos_status_", "")
        user_id = query.from_user.id

        await query.edit_message_text("⏳ Mengecek status OTP...")

        # ~ AMBIL DATA TRANSAKSI LOKAL
        trx = get_nokos_transaction(user_id, order_id)
        if not trx:
            await query.edit_message_text("❌ Order tidak ditemukan.")
            return

        if trx.get("status") == "canceled":
            await query.edit_message_text("❌ Order ini sudah dibatalkan.")
            return

        # ============================================
        # ~ CEK STATUS KE RUMAHOTP
        # ============================================
        result = rumahotp_check_order(order_id)
        
        # ~ DEBUG: Log full response
        print(f"🔍 [NOKOS STATUS] Order ID: {order_id}")
        print(f"🔍 [NOKOS STATUS] Response: {json.dumps(result, indent=2)}")

        if not result.get("success"):
            error_msg = result.get('error', 'Unknown error')
            await query.edit_message_text(
                f"❌ Gagal cek status: {error_msg}\n\n"
                f"🔧 Debug: Order ID = {order_id}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Coba Lagi", callback_data=f"nokos_status_{order_id}")],
                    [InlineKeyboardButton("🔙 Menu Nokos", callback_data="nokos_menu")]
                ])
            )
            return

        # ============================================
        # ~ PARSE RESPONSE (SUPPORT MULTI FORMAT)
        # ============================================
        data = result.get("data", {})
        
        # ~ HANDLE JIKA DATA ADALAH LIST
        if isinstance(data, list):
            data = data[0] if data else {}
        
        status = data.get("status", "unknown")
        otp_code = data.get("otp_code") or data.get("otp") or data.get("code")
        otp_msg = data.get("otp_msg", "") or data.get("message", "") or data.get("sms", "")
        phone = data.get("phone_number", "") or data.get("phone", "") or trx.get("phone", "-")

        # ~ NORMALISASI OTP (kalau OTP ada di field nested)
        if not otp_code and isinstance(data.get("otp"), dict):
            otp_code = data.get("otp", {}).get("code")

        print(f"🔍 Parsed → Status: {status}, OTP: {otp_code}, Phone: {phone}")

        # ============================================
        # ~ VALIDASI OTP
        # ============================================
        has_otp = is_valid_otp(otp_code)

        # ============================================
        # ~ UPDATE DATABASE LOKAL
        # ============================================
        trx["status"] = status
        trx["last_check"] = datetime.now().isoformat()
        if has_otp:
            trx["otp_code"] = otp_code
        save_nokos_transaction(user_id, order_id, trx)

        # ============================================
        # ~ HANDLE RESPONSE
        # ============================================
        if has_otp:
            # ============ OTP DITERIMA ============
            
            # ~ SENSOR OTP (tampilkan hanya 2 digit pertama + terakhir)
            otp_str = str(otp_code)
            if len(otp_str) > 4:
                otp_sensor = otp_str[:2] + "*" * (len(otp_str) - 3) + otp_str[-1]
            else:
                otp_sensor = otp_str[:1] + "*" * (len(otp_str) - 1)
            
            # ~ SENSOR NOMOR
            phone_sensor = sensor_nomor(phone) if phone != "-" else "-"
            
            text = (
                f"✅ OTP DITERIMA\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"📞 Nomor: <code>{phone}</code>\n"
                f"🔑 Kode OTP: <code>{otp_code}</code>\n"
                f"📝 Pesan: {otp_msg[:100] if otp_msg else 'Tidak ada pesan'}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏰ Waktu: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
            )

            # ============================================
            # ~ KIRIM LOG KE CHANNEL (HANYA 1X)
            # ============================================
            if not trx.get("channel_logged", False):
                # ~ AMBIL DATA USER
                user_data = load_user_data()
                user_info = user_data.get("users", {}).get(str(user_id), {})
                user_name = user_info.get("full_name") or user_info.get("username") or "Unknown"
                
                # ~ AMBIL NAMA LAYANAN
                service_name = trx.get("service_name", "Nokos OTP")
                price = trx.get("price", 0)
                created_at = trx.get("created_at", "")
                
                # ~ FORMAT WAKTU
                try:
                    if created_at:
                        created_dt = datetime.fromisoformat(created_at)
                        created_formatted = created_dt.strftime("%d/%m/%Y %H:%M")
                    else:
                        created_formatted = "-"
                except:
                    created_formatted = "-"
                
                log_text = (
                    f"━━━━━━━━━━━━━━━━━━━━━\n"
                    f"✅ PEMBELIAN NOKOS BERHASIL\n"
                    f"━━━━━━━━━━━━━━━━━━━━━\n"
                    f"👤 Nama      : {user_name}\n"
                    f"🆔 User ID   : {user_id}\n"
                    f"📌 Layanan   : {service_name}\n"
                    f"📞 Nomor     : {phone_sensor}\n"
                    f"🔑 OTP       : {otp_sensor}\n"
                    f"💰 Harga     : Rp {price:,.0f}\n"
                    f"🧾 Order ID  : {order_id}\n"
                    f"📅 Dibuat    : {created_formatted}\n"
                    f"🕒 Sukses    : {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━"
                )
                
                # ~ KIRIM KE LOG CHANNEL
                await kirim_log_channel(context.bot, log_text)
                
                # ~ TANDAI SUDAH DI-LOG
                trx["channel_logged"] = True
                trx["otp_received_at"] = datetime.now().isoformat()
                save_nokos_transaction(user_id, order_id, trx)
                
                print(f"✅ Log OTP ke channel terkirim untuk order {order_id}")

        else:
            # ============ BELUM ADA OTP ============
            text = (
                f"📭 BELUM ADA OTP MASUK\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"📞 Nomor: <code>{phone}</code>\n"
                f"📊 Status: {status}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"🔄 Terakhir cek: {datetime.now().strftime('%H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"💡 Tunggu sebentar dan coba lagi.\n"
                f"⏰ OTP biasanya masuk 1-5 menit.\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )

        # ============================================
        # ~ KEYBOARD
        # ============================================
        keyboard = [
            [InlineKeyboardButton("🔄 Cek Ulang", callback_data=f"nokos_status_{order_id}")],
            [InlineKeyboardButton("❌ Batalkan", callback_data=f"nokos_cancel_{order_id}")],
            [InlineKeyboardButton("🔙 Menu Nokos", callback_data="nokos_menu")]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='HTML'
        )

    except Exception as e:
        print(f"❌ Error di nokos_status: {e}")
        import traceback
        traceback.print_exc()
        try:
            await query.edit_message_text(
                f"❌ Terjadi error!\n\n"
                f"Detail: {str(e)[:200]}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Menu Nokos", callback_data="nokos_menu")]
                ])
            )
        except:
            pass

async def nokos_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Batalkan order + refund (HANYA jika belum dapat OTP)"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        order_id = query.data.replace("nokos_cancel_", "")
        user_id = query.from_user.id

        # ~ AMBIL DATA TRANSAKSI
        trx = get_nokos_transaction(user_id, order_id)
        if not trx:
            await query.edit_message_text("❌ Order tidak ditemukan.")
            return

        if trx.get("status") in ["canceled", "expired", "completed"]:
            await query.edit_message_text("⚠️ Order ini sudah tidak aktif.")
            return

        # ~ CEK STATUS KE RUMAHOTP
        result = rumahotp_check_order(order_id)
        if result.get("success"):
            order_data = result.get("data", {})
            otp_code = order_data.get("otp_code")
            status_rumahotp = order_data.get("status", "")

            # ~ JIKA SUDAH COMPLETED ATAU DAPAT OTP, TIDAK BISA DIBATALKAN
            if status_rumahotp.lower() == "completed" or (otp_code and str(otp_code).strip() not in ["", "-", "None"]):
                await query.edit_message_text(
                    f"❌ Order ini sudah selesai (OTP sudah diterima).\n"
                    f"🔑 Kode OTP: <code>{otp_code}</code>\n\n"
                    f"Tidak bisa dibatalkan lagi.",
                    parse_mode='HTML'
                )
                return

        # ~ BATALKAN ORDER DI RUMAHOTP
        cancel_result = rumahotp_set_status(order_id, "cancel")

        if cancel_result.get("success"):
            price = trx.get("price", 0)

            # ~ REFUND SALDO (HANYA JIKA BELUM DAPAT OTP)
            if price > 0 and not trx.get("refunded", False):
                # ~ CEK LAGI APAKAH SUDAH DAPAT OTP SEBELUM REFUND
                check_result = rumahotp_check_order(order_id)
                if check_result.get("success"):
                    check_data = check_result.get("data", {})
                    otp_code = check_data.get("otp_code")
                    if otp_code and str(otp_code).strip() not in ["", "-", "None"]:
                        # ~ SUDAH DAPAT OTP, TIDAK REFUND
                        trx["status"] = "canceled"
                        save_nokos_transaction(user_id, order_id, trx)
                        await query.edit_message_text(
                            f"❌ Order <code>{order_id}</code> sudah selesai (OTP diterima).\n"
                            f"Tidak bisa refund.",
                            parse_mode='HTML'
                        )
                        return

                # ~ REFUND AMAN
                refund_balance(user_id, price)
                trx["refunded"] = True
                trx["refunded_at"] = datetime.now().isoformat()

            trx["status"] = "canceled"
            save_nokos_transaction(user_id, order_id, trx)

            await query.answer("✅ Order berhasil dibatalkan!", show_alert=True)
            await query.edit_message_text(
                f"✅ Order berhasil dibatalkan.\n"
                f"💰 Saldo dikembalikan: Rp {price:,.0f}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Menu OTP", callback_data="otp_menu")]
                ]),
                parse_mode='HTML'
            )
        else:
            await query.edit_message_text(f"❌ Gagal batalkan: {cancel_result.get('error')}")

    except Exception as e:
        print(f"❌ Error di nokos_cancel: {e}")


async def show_provider_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Fungsi inti untuk menampilkan daftar provider dengan pagination + Flat Fee
    Dipanggil oleh nokos_select_country, prev, dan next
    """
    try:
        query = update.callback_query
        if query:
            await query.answer()

        # Ambil data dari context
        number_id = context.user_data.get('nokos_number_id')
        service_id = context.user_data.get('nokos_service_id')
        service_name = context.user_data.get('nokos_service_name', 'OTP')

        if not number_id or not service_id:
            text = "❌ Data hilang. Silakan pilih layanan dari awal."
            if query:
                await query.edit_message_text(text)
            return

        # Ambil country detail
        countries = rumahotp_countries(service_id)
        country_detail = None
        all_pricelist = []

        if countries.get("success"):
            for c in countries.get("data", []):
                if c.get("number_id") == number_id:
                    country_detail = c
                    all_pricelist = c.get("pricelist", [])
                    break

        # Filter & sort
        available_pricelist = [p for p in all_pricelist if p.get("available", False) and p.get("stock", 0) > 0]
        available_pricelist.sort(key=lambda x: x.get("price", 0))

        if not available_pricelist:
            text = "❌ Tidak ada provider tersedia untuk negara ini."
            keyboard = [[InlineKeyboardButton("🔙 Kembali", callback_data="nokos_menu")]]
            if query:
                await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
            return

        # Pagination
        page = context.user_data.get('nokos_provider_page', 0)
        items_per_page = 10
        total_items = len(available_pricelist)
        total_pages = (total_items + items_per_page - 1) // items_per_page if total_items > 0 else 1

        if page >= total_pages:
            page = total_pages - 1
            context.user_data['nokos_provider_page'] = page

        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, total_items)
        current_items = available_pricelist[start_idx:end_idx]

        country_name = country_detail.get("name", "Unknown") if country_detail else "Unknown"

        text = (
            f"📱 *Pilih Provider*\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Layanan: {service_name}\n"
            f"🌍 Negara : {country_name}\n"
            f"📋 Halaman {page + 1}/{total_pages} · {total_items} provider\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
        )

        # ✅ BUAT TOMBOL PROVIDER DENGAN 3 DATA (number_id, provider_id, price)
        keyboard = []
        row = []

        for idx, pl in enumerate(current_items, start=1):
            nomor = start_idx + idx
            provider_id = pl.get("provider_id")
            price_modal = pl.get("price", 0)
            price_jual = get_nokos_price(price_modal)

            # ✅ TAMPILKAN HARGA
            text += f"[ {nomor:02d} ] = Rp{price_jual:>6,}\n"

            # ✅ TOMBOL DENGAN 3 DATA: number_id, provider_id, price
            row.append(InlineKeyboardButton(
                f"{nomor:02d}",
                callback_data=f"nokos_provider_{number_id}_{provider_id}_{int(price_jual)}"
            ))

            if len(row) == 5 or idx == len(current_items):
                keyboard.append(row)
                row = []

        text += f"━━━━━━━━━━━━━━━━━━━━━\n"
        text += f"\nKetuk nomor di bawah untuk memesan:"

        # NAVIGASI
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Kembali", callback_data="nokos_provider_prev"))
        if end_idx < total_items:
            nav.append(InlineKeyboardButton("Lanjut ➡️", callback_data="nokos_provider_next"))
        if nav:
            keyboard.append(nav)

        keyboard.append([InlineKeyboardButton("🔙 Menu Utama", callback_data="nokos_menu")])

        if query:
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )

    except Exception as e:
        print(f"❌ Error di show_provider_list: {e}")
        if query:
            await query.edit_message_text(f"❌ Terjadi kesalahan: {str(e)[:100]}")


async def nokos_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['nokos_page'] = max(0, context.user_data.get('nokos_page', 0) - 1)
    await nokos_menu(update, context)

async def nokos_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['nokos_page'] = context.user_data.get('nokos_page', 0) + 1
    await nokos_menu(update, context)

async def nokos_provider_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman sebelumnya untuk daftar provider"""
    try:
        # Ambil data dari context
        number_id = context.user_data.get('nokos_number_id')
        service_id = context.user_data.get('nokos_service_id')

        if not number_id or not service_id:
            query = update.callback_query
            if query:
                await query.answer()
                await query.edit_message_text("❌ Data hilang. Silakan pilih layanan dari awal.")
            return

        # Kurangi halaman
        page = context.user_data.get('nokos_provider_page', 0)
        if page > 0:
            context.user_data['nokos_provider_page'] = page - 1

        # Panggil ulang tampilan
        await show_provider_list(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_provider_prev_page: {e}")

async def nokos_provider_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman selanjutnya untuk daftar provider"""
    try:
        # Ambil data dari context
        number_id = context.user_data.get('nokos_number_id')
        service_id = context.user_data.get('nokos_service_id')

        if not number_id or not service_id:
            query = update.callback_query
            if query:
                await query.answer()
                await query.edit_message_text("❌ Data hilang. Silakan pilih layanan dari awal.")
            return

        # Tambah halaman
        page = context.user_data.get('nokos_provider_page', 0)
        context.user_data['nokos_provider_page'] = page + 1

        # Panggil ulang tampilan
        await show_provider_list(update, context)

    except Exception as e:
        print(f"❌ Error di nokos_provider_next_page: {e}")

async def otp_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu utama OTP dengan pilihan lebih detail"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        context.user_data['nokos_search_keyword'] = ""
        context.user_data['nokos_service_page'] = 0

        user_id = query.from_user.id
        balance = get_balance(user_id)

        # ~ CEK ORDER AKTIF
        active_order = get_user_active_nokos(user_id)

        # ~ HITUNG TOTAL ORDER USER
        trx_data = load_nokos_transactions()
        user_trx = trx_data.get(str(user_id), {})
        total_order = len(user_trx)

        # ~ HITUNG ORDER SUKSES (yang sudah dapat OTP)
        total_success = 0
        for order_id, data in user_trx.items():
            if data.get("status") == "completed" or data.get("otp_code"):
                total_success += 1

        # ~ CEK ORDER AKTIF
        active_text = ""
        if active_order:
            active_text = f"\n✅ Ada 1 order aktif"
        else:
            active_text = f"\n📭 Tidak ada order aktif"

        text = (
            f"📞 <b>MENU VIRTUAL OTP</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"🏧 <code>Saldo Kamu: Rp {balance:,.0f}</code>\n"
            f"📊 <code>Total Order: {total_order}</code>\n"
            f"✅ <code>Order Selesai: {total_success}</code>\n"
            f"{active_text}\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Pilih menu di bawah ini:"
        )

        keyboard = [
            [InlineKeyboardButton("🆕 Order OTP Baru", callback_data="nokos_menu", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton("📋 Riwayat Order", callback_data="otp_riwayat", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton("📊 Order Aktif", callback_data="otp_aktif", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton("🛍️ Favorit OTP", callback_data="nokos_favorit", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton("❌ Batalkan Order", callback_data="otp_batal", api_kwargs={"style": "danger"})],
            [InlineKeyboardButton("🔙 Kembali ke Menu Utama", callback_data="menu", api_kwargs={"style": "success"})]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='HTML'
        )

    except Exception as e:
        print(f"❌ Error di otp_menu: {e}")

async def otp_riwayat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan riwayat order OTP user (terbaru di atas)"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        trx_data = load_nokos_transactions()
        user_trx = trx_data.get(str(user_id), {})

        if not user_trx:
            await query.edit_message_text(
                "📭 Belum ada riwayat order OTP.\n\n"
                "Silakan order OTP baru melalui menu OTP.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali ke Menu OTP", callback_data="otp_menu")]
                ]),
                parse_mode=None
            )
            return

        # ~ URUTKAN DATA TERBARU DI ATAS (DESCENDING)
        order_items = sorted(
            user_trx.items(),
            key=lambda x: x[1].get('created_at', ''),
            reverse=True  # ~ TERBARU DULUAN
        )

        # ~ PAGINATION
        page = context.user_data.get('otp_riwayat_page', 0)
        items_per_page = 5
        total_items = len(order_items)
        total_pages = (total_items + items_per_page - 1) // items_per_page if total_items > 0 else 1

        if page >= total_pages:
            page = total_pages - 1
            context.user_data['otp_riwayat_page'] = page
        if page < 0:
            page = 0
            context.user_data['otp_riwayat_page'] = page

        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, total_items)
        current_orders = order_items[start_idx:end_idx]

        text = (
            f"📋 RIWAYAT ORDER OTP\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"📋 Halaman {page + 1}/{total_pages} · {total_items} order\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
        )

        for idx, (order_id, data) in enumerate(current_orders, start=1):
            nomor = start_idx + idx
            service = data.get("service_name", "Unknown")
            phone = data.get("phone", "-")
            status = data.get("status", "unknown")
            price = data.get("price", 0)
            created_at = data.get("created_at", "Unknown")

            # ~ FORMAT WAKTU
            time_formatted = format_waktu(created_at)

            # ~ ICON STATUS
            if status == "completed" or data.get("otp_code"):
                status_icon = "✅ Selesai"
            elif status == "canceled":
                status_icon = "❌ Dibatalkan"
            elif status == "expired":
                status_icon = "⏰ Expired"
            elif status == "ordered":
                status_icon = "⏳ Aktif"
            else:
                status_icon = status

            text += (
                f"{nomor:02d}. {service}\n"
                f"   📞 {phone}\n"
                f"   💰 Rp{price:,} · {status_icon}\n"
                f"   🕒 {time_formatted}\n\n"
            )

        # ~ NAVIGASI
        keyboard = []
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Kembali", callback_data="otp_riwayat_prev"))
        if end_idx < total_items:
            nav.append(InlineKeyboardButton("Lanjut ➡️", callback_data="otp_riwayat_next"))
        if nav:
            keyboard.append(nav)

        keyboard.append([InlineKeyboardButton("🔙 Kembali ke Menu OTP", callback_data="otp_menu")])

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di otp_riwayat: {e}")

async def otp_aktif(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan order aktif user"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        active_order = get_user_active_nokos(user_id)

        if not active_order:
            await query.edit_message_text(
                "📭 Tidak ada order aktif.\n\n"
                "Silakan order OTP baru melalui menu OTP.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali ke Menu OTP", callback_data="otp_menu")]
                ])
            )
            return

        order_id = active_order.get("order_id")
        service_name = active_order.get("service_name", "Unknown")
        phone = active_order.get("phone", "-")
        price = active_order.get("price", 0)
        status = active_order.get("status", "unknown")
        expired_at = active_order.get("expired_at")

        # ~ FORMAT EXPIRED
        time_str = format_expired_time(expired_at)

        text = (
            f"📊 *ORDER AKTIF*\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Layanan : {service_name}\n"
            f"📞 Nomor   : <code>{phone}</code>\n"
            f"💰 Harga   : Rp{price:,}\n"
            f"📊 Status  : {status}\n"
            f"⏳ Expired : {time_str}\n"
            f"🆔 Order ID: <code>{order_id}</code>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
        )

        keyboard = [
            [InlineKeyboardButton("🔍 Cek OTP", callback_data=f"nokos_status_{order_id}")],
            [InlineKeyboardButton("❌ Batalkan Order", callback_data=f"nokos_cancel_{order_id}")],
            [InlineKeyboardButton("🔙 Kembali ke Menu OTP", callback_data="otp_menu")]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='HTML'
        )

    except Exception as e:
        print(f"❌ Error di otp_aktif: {e}")

async def otp_batal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu batalkan order"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        active_order = get_user_active_nokos(user_id)

        if not active_order:
            await query.edit_message_text(
                "📭 Tidak ada order aktif yang bisa dibatalkan.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Kembali ke Menu OTP", callback_data="otp_menu")]
                ])
            )
            return

        order_id = active_order.get("order_id")
        service_name = active_order.get("service_name", "Unknown")
        phone = active_order.get("phone", "-")
        price = active_order.get("price", 0)

        text = (
            f"❌ *BATALKAN ORDER*\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Layanan : {service_name}\n"
            f"📞 Nomor   : <code>{phone}</code>\n"
            f"💰 Harga   : Rp{price:,}\n"
            f"🆔 Order ID: <code>{order_id}</code>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"⚠️ Yakin ingin membatalkan order ini?\n"
            f"Saldo akan dikembalikan."
        )

        keyboard = [
            [InlineKeyboardButton("✅ Ya, Batalkan", callback_data=f"nokos_cancel_{order_id}")],
            [InlineKeyboardButton("❌ Tidak, Kembali", callback_data="otp_menu")]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='HTML'
        )

    except Exception as e:
        print(f"❌ Error di otp_batal: {e}")

async def otp_riwayat_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman sebelumnya riwayat order"""
    try:
        query = update.callback_query
        if query:
            await query.answer()

        page = context.user_data.get('otp_riwayat_page', 0)
        if page > 0:
            context.user_data['otp_riwayat_page'] = page - 1

        await otp_riwayat(update, context)

    except Exception as e:
        print(f"❌ Error di otp_riwayat_prev_page: {e}")

async def otp_riwayat_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Halaman selanjutnya riwayat order"""
    try:
        query = update.callback_query
        if query:
            await query.answer()

        trx_data = load_nokos_transactions()
        user_id = query.from_user.id
        user_trx = trx_data.get(str(user_id), {})
        max_page = (len(user_trx) + 4) // 5 - 1 if user_trx else 0
        page = context.user_data.get('otp_riwayat_page', 0)

        if page < max_page:
            context.user_data['otp_riwayat_page'] = page + 1

        await otp_riwayat(update, context)

    except Exception as e:
        print(f"❌ Error di otp_riwayat_next_page: {e}")

# ==================== EDIT PRODUK ====================
async def admin_edit_product_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu pilih produk yang akan diedit
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        products = load_admin_products()

        if not products:
            text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"📭  TIDAK ADA PRODUK\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"Belum ada produk yang bisa diedit."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
                ])
            )
            return

        # Simpan daftar produk ke user_data
        product_list = list(products.items())
        context.user_data['edit_product_list'] = product_list
        context.user_data['edit_product_page'] = 0

        await show_edit_product_page(update, context)

    except Exception as e:
        print(f"❌ Error di admin_edit_product_menu: {e}")

async def show_edit_product_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Tampilkan daftar produk dengan tombol edit
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        product_list = context.user_data.get('edit_product_list', [])
        page = context.user_data.get('edit_product_page', 0)

        if not product_list:
            text = "📭 Tidak ada produk."
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
                ])
            )
            return

        items_per_page = 5
        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, len(product_list))
        current_products = product_list[start_idx:end_idx]
        total_pages = (len(product_list) + items_per_page - 1) // items_per_page

        lines = [
            f"✏️ 𝗘𝗗𝗜𝗧 𝗣𝗥𝗢𝗗𝗨𝗞",
            f"━━━━━━━━━━━━━━━━━━━━━",
            f"Halaman {page + 1}/{total_pages} · {len(product_list)} produk",
            ""
        ]

        keyboard = []

        for idx, (kode, info) in enumerate(current_products, start=1):
            nomor = start_idx + idx
            nama = info.get('nama', 'Unknown')[:25]
            harga = info.get('harga_jual', 0) or info.get('keuntungan', 0)
            status = info.get('status', 'aktif')

            status_icon = "🟢" if status == "aktif" else "🔴"

            lines.append(f"┌────────────────────────────┐")
            lines.append(f"│ {nomor:02d}. {status_icon} {nama}")
            lines.append(f"│    💰 Rp {harga:,.0f}")
            lines.append(f"└────────────────────────────┘")
            lines.append("")

            keyboard.append([
                InlineKeyboardButton(
                    f"✏️ Edit {nomor}. {nama[:15]}",
                    callback_data=f"edit_prod_{kode}"
                )
            ])

        # Navigasi
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Prev", callback_data="edit_prod_prev"))
        if end_idx < len(product_list):
            nav.append(InlineKeyboardButton("Next ➡️", callback_data="edit_prod_next"))
        if nav:
            keyboard.append(nav)

        keyboard.append([InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")])

        text = "\n".join(lines)
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))

    except Exception as e:
        print(f"❌ Error di show_edit_product_page: {e}")


async def edit_product_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['edit_product_page'] = max(0, context.user_data.get('edit_product_page', 0) - 1)
    await show_edit_product_page(update, context)

async def edit_product_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    product_list = context.user_data.get('edit_product_list', [])
    max_page = (len(product_list) + 4) // 5 - 1
    context.user_data['edit_product_page'] = min(max_page, context.user_data.get('edit_product_page', 0) + 1)
    await show_edit_product_page(update, context)

async def edit_product_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Pilih produk, lalu pilih field yang diedit
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        product_code = query.data.replace("edit_prod_", "")
        context.user_data['edit_product_code'] = product_code

        products = load_admin_products()
        product_info = products.get(product_code, {})

        if not product_info:
            await query.edit_message_text("❌ Produk tidak ditemukan.")
            return

        nama = product_info.get('nama', 'Unknown')
        harga = product_info.get('harga_jual', 0) or product_info.get('keuntungan', 0)
        profit = product_info.get('keuntungan', 0)
        status = product_info.get('status', 'aktif')

        text = (
            f"✏️ 𝗘𝗗𝗜𝗧 𝗣𝗥𝗢𝗗𝗨𝗞\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f" 📦 Kode   : {product_code}\n"
            f" 📦 Nama   : {nama}\n"
            f" 💰 Harga  : Rp {harga:,.0f}\n"
            f" 📈 Profit : Rp {profit:,.0f}\n"
            f" 📊 Status : {status}\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"Pilih yang ingin diedit:"
        )

        keyboard = [
            [InlineKeyboardButton("📝 Nama Produk", callback_data=f"edit_field_nama_{product_code}")],
            [InlineKeyboardButton("💰 Harga Jual", callback_data=f"edit_field_harga_{product_code}")],
            [InlineKeyboardButton("📈 Keuntungan", callback_data=f"edit_field_profit_{product_code}")],
            [InlineKeyboardButton("📊 Status (aktif/nonaktif)", callback_data=f"edit_field_status_{product_code}")],
            [InlineKeyboardButton("⬅️ Kembali ke Daftar", callback_data="admin_edit_product")],
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))

    except Exception as e:
        print(f"❌ Error di edit_product_select: {e}")

async def edit_field_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        data = query.data.replace("edit_field_", "")
        parts = data.split("_", 1)

        if len(parts) < 2:
            await query.edit_message_text("❌ Data tidak valid.")
            return ConversationHandler.END

        field = parts[0]
        product_code = parts[1]

        context.user_data['edit_field'] = field
        context.user_data['edit_product_code'] = product_code

        field_names = {
            "nama": "Nama Produk",
            "harga": "Harga Jual",
            "profit": "Keuntungan",
            "status": "Status (aktif/nonaktif)"
        }

        field_name = field_names.get(field, field)

        text = (
            f"✏️ Edit {field_name}\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"Kirimkan nilai baru untuk {field_name}.\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text)
        return WAITING_EDIT_VALUE

    except Exception as e:
        print(f"❌ Error di edit_field_prompt: {e}")
        return ConversationHandler.END

async def handle_edit_value(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle input nilai baru untuk field yang dipilih
    """
    try:
        user_input = update.message.text.strip()

        if user_input.upper() == "BATAL":
            await update.message.reply_text("❌ Edit dibatalkan.")
            return ConversationHandler.END

        product_code = context.user_data.get('edit_product_code')
        field = context.user_data.get('edit_field')

        if not product_code or not field:
            await update.message.reply_text("❌ Data edit tidak valid. Silakan mulai dari awal.")
            return ConversationHandler.END

        products = load_admin_products()

        if product_code not in products:
            await update.message.reply_text("❌ Produk tidak ditemukan.")
            return ConversationHandler.END

        # ~ PROSES PER FIELD
        if field == "nama":
            products[product_code]["nama"] = user_input
            msg = f"✅ Nama produk diubah menjadi: {user_input}"

        elif field == "profit":
            try:
                new_profit = int(user_input)
                if new_profit < 0:
                    await update.message.reply_text("❌ Profit tidak boleh negatif!")
                    return WAITING_EDIT_VALUE

                modal = products[product_code].get("harga_modal", 0)
                products[product_code]["keuntungan"] = new_profit
                products[product_code]["harga_jual"] = modal + new_profit
                msg = f"✅ Profit diubah menjadi Rp {new_profit:,.0f}\n💰 Harga jual otomatis diperbarui: Rp {modal + new_profit:,.0f}"
            except ValueError:
                await update.message.reply_text("❌ Masukkan angka yang valid!")
                return WAITING_EDIT_VALUE

        elif field == "harga":
            try:
                new_harga = int(user_input)
                if new_harga < 0:
                    await update.message.reply_text("❌ Harga tidak boleh negatif!")
                    return WAITING_EDIT_VALUE

                modal = products[product_code].get("harga_modal", 0)
                products[product_code]["harga_jual"] = new_harga
                products[product_code]["keuntungan"] = new_harga - modal
                msg = f"✅ Harga jual diubah menjadi Rp {new_harga:,.0f}\n📈 Profit otomatis diperbarui: Rp {new_harga - modal:,.0f}"
            except ValueError:
                await update.message.reply_text("❌ Masukkan angka yang valid!")
                return WAITING_EDIT_VALUE

        elif field == "status":
            if user_input.lower() not in ["aktif", "nonaktif"]:
                await update.message.reply_text("❌ Status harus 'aktif' atau 'nonaktif'!")
                return WAITING_EDIT_VALUE
            products[product_code]["status"] = user_input.lower()
            msg = f"✅ Status diubah menjadi: {user_input}"

        else:
            await update.message.reply_text("❌ Field tidak dikenal.")
            return ConversationHandler.END

        # ~ SIMPAN PERUBAHAN
        save_admin_products(products)

        # ~ HAPUS CACHE
        if os.path.exists(CACHE_FILE):
            try:
                os.remove(CACHE_FILE)
            except:
                pass

        await update.message.reply_text(
            f"{msg}\n\n"
            f"📦 Produk: {products[product_code].get('nama', product_code)}\n"
            f"🆔 Kode: {product_code}",
            parse_mode=None
        )

        keyboard = [
            [InlineKeyboardButton("✏️ Edit Lagi", callback_data=f"edit_prod_{product_code}")],
            [InlineKeyboardButton("📋 Daftar Produk", callback_data="admin_edit_product")],
            [InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel")]
        ]

        await update.message.reply_text("📌 Pilih aksi selanjutnya:", reply_markup=InlineKeyboardMarkup(keyboard))

        context.user_data.pop('edit_field', None)
        context.user_data.pop('edit_product_code', None)
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_edit_value: {e}")
        context.user_data.pop('edit_field', None)
        context.user_data.pop('edit_product_code', None)
        return ConversationHandler.END

# ==================== MASUKAN & SARAN ====================
async def feedback_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu untuk mengirim masukan & saran ke admin
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        text = (
            f"💬 𝗠𝗔𝗦𝗨𝗞𝗔𝗡 & 𝗦𝗔𝗥𝗔𝗡, masukan pesan mu :\n"
        )

        keyboard = [
            [InlineKeyboardButton("❌ BATAL", callback_data="menu")]
        ]

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        return WAITING_FEEDBACK

    except Exception as e:
        print(f"❌ Error di feedback_menu: {e}")
        return ConversationHandler.END

async def handle_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle pesan feedback dari user dan kirim ke admin
    """
    try:
        user = update.effective_user
        user_id = user.id
        username = user.username or "-"
        full_name = user.full_name or "Unknown"

        feedback_text = update.message.text.strip()

        if feedback_text.upper() == "BATAL":
            await update.message.reply_text("❌ Pengiriman feedback dibatalkan.")
            return ConversationHandler.END

        # ~ FORMAT PESAN UNTUK ADMIN
        admin_message = (
            f"💬 𝗠𝗔𝗦𝗨𝗞𝗔𝗡 & 𝗦𝗔𝗥𝗔𝗡 𝗕𝗔𝗥𝗨\n"
            f"{LINE_BOLD}\n\n"
            f"👤 Nama    : {full_name}\n"
            f"🆔 User ID : {user_id}\n"
            f"👤 Username: @{username}\n"
            f"🕒 Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"{LINE_BOLD}\n\n"
            f"📝 Pesan:\n"
            f"{feedback_text}\n\n"
            f"{LINE_BOLD}\n"
        )

        # ~ KIRIM KE SEMUA ADMIN
        for admin_id in ADMIN_IDS:
            try:
                keyboard = [
                    [InlineKeyboardButton(
                        "💬 Balas User",
                        callback_data=f"reply_feedback_{user_id}"
                    )]
                ]

                await context.bot.send_message(
                    chat_id=admin_id,
                    text=admin_message,
                    reply_markup=InlineKeyboardMarkup(keyboard),
                    parse_mode=None
                )
            except Exception as e:
                print(f"⚠️ Gagal kirim feedback ke admin {admin_id}: {e}")

        # ~ KONFIRMASI KE USER
        await update.message.reply_text(
            f"✅ Masukan & Saran Anda telah terkirim!\n\n"
            f"📝 Terima kasih atas feedback-nya. 🙏\n"
            f"Kami akan membaca dan menindaklanjuti.\n\n"
            f"🔙 Klik /start untuk kembali ke menu utama.",
            parse_mode=None
        )

        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_feedback: {e}")
        await update.message.reply_text("❌ Terjadi kesalahan. Silakan coba lagi nanti.")
        return ConversationHandler.END

# ==================== ADMIN BALAS FEEDBACK ====================
async def admin_reply_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Admin membalas feedback user
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        user_id = query.data.replace("reply_feedback_", "")
        context.user_data['reply_target_user_id'] = user_id

        text = (
            f"💬 𝗕𝗔𝗟𝗔𝗦 𝗙𝗘𝗘𝗗𝗕𝗔𝗖𝗞 𝗨𝗦𝗘𝗥\n"
            f"{LINE_BOLD}\n\n"
            f"🆔 User ID: {user_id}\n\n"
            f"✏️ Kirimkan pesan balasan Anda.\n"
            f"Pesan akan dikirim langsung ke user.\n\n"
            f"Ketik *BATAL* untuk membatalkan."
        )

        await query.edit_message_text(text, parse_mode='Markdown')
        return WAITING_REPLY_FEEDBACK

    except Exception as e:
        print(f"❌ Error di admin_reply_feedback: {e}")
        return ConversationHandler.END

async def handle_admin_reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle pesan balasan admin ke user
    """
    try:
        reply_text = update.message.text.strip()

        if reply_text.upper() == "BATAL":
            await update.message.reply_text("❌ Balasan dibatalkan.")
            return ConversationHandler.END

        target_user_id = context.user_data.get('reply_target_user_id')

        if not target_user_id:
            await update.message.reply_text("❌ Data user tidak ditemukan.")
            return ConversationHandler.END

        # Ambil data user untuk identitas admin
        admin = update.effective_user
        admin_name = admin.full_name or "Admin"
        admin_username = admin.username or "-"

        # ~ KIRIM PESAN KE USER
        try:
            await context.bot.send_message(
                chat_id=int(target_user_id),
                text=(
                    f"💬 𝗕𝗔𝗟𝗔𝗦𝗔𝗡 𝗗𝗔𝗥𝗜 𝗔𝗗𝗠𝗜𝗡\n"
                    f"{LINE_BOLD}\n\n"
                    f"📝 {reply_text}\n\n"
                    f"{LINE_BOLD}\n"
                    f"Jika ada pertanyaan lanjutan, silakan hubungi admin."
                ),
                parse_mode=None
            )
            user_status = "✅ Berhasil"
        except Exception as e:
            print(f"⚠️ Gagal kirim balasan ke {target_user_id}: {e}")
            user_status = f"❌ Gagal (user mungkin memblokir bot)"

        # ~ KONFIRMASI KE ADMIN
        await update.message.reply_text(
            f"✅ Balasan terkirim!\n\n"
            f"🆔 User ID: {target_user_id}\n"
            f"📊 Status: {user_status}\n\n"
            f"📝 Pesan yang dikirim:\n"
            f"{reply_text}",
            parse_mode=None
        )

        context.user_data.pop('reply_target_user_id', None)
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_admin_reply: {e}")
        return ConversationHandler.END

async def user_minus_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu minus saldo user
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        # Cek apakah ada user_id dari callback (dari detail user)
        callback_data = query.data
        if callback_data.startswith("user_minus_"):
            user_id = callback_data.replace("user_minus_", "")
            context.user_data['target_user_id'] = user_id
            await query.edit_message_text(
                f"{LINE_BOLD}\n"
                f"➖ 𝗠𝗜𝗡𝗨𝗦 𝗦𝗔𝗟𝗗𝗢 𝗨𝗦𝗘𝗥\n"
                f"{LINE_BOLD}\n\n"
                f"User ID: `{user_id}`\n\n"
                f"Kirimkan nominal yang akan dikurangi.\n"
                f"Contoh: `25000`\n\n"
                f"Ketik BATAL untuk membatalkan."
            )
            return WAITING_MANAGE_USER_MINUS

        text = (
            f"{LINE_BOLD}\n"
            f"➖ 𝗠𝗜𝗡𝗨𝗦 𝗦𝗔𝗟𝗗𝗢 𝗨𝗦𝗘𝗥\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan User ID dan nominal pengurangan.\n"
            f"Format: `user_id nominal`\n"
            f"Contoh: `1668998643 25000`\n\n"
            f"Untuk mengurangi saldo user secara langsung.\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text, parse_mode='Markdown')
        return WAITING_MANAGE_USER_MINUS

    except Exception as e:
        print(f"❌ Error di user_minus_menu: {e}")
        return ConversationHandler.END

async def handle_user_minus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle input minus saldo user
    """
    try:
        text = update.message.text.strip()

        if text.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.")
            return ConversationHandler.END

        # Cek apakah user_id sudah tersimpan di context (dari detail user)
        target_user_id = context.user_data.get('target_user_id')

        if target_user_id:
            # Mode: dari detail user (hanya kirim nominal)
            try:
                amount = int(text)
            except ValueError:
                await update.message.reply_text("❌ Nominal harus berupa angka!")
                return WAITING_MANAGE_USER_MINUS

            user_id = int(target_user_id)

        else:
            # Mode: kirim "user_id nominal"
            parts = text.split()
            if len(parts) != 2:
                await update.message.reply_text(
                    "❌ Format salah! Gunakan: `user_id nominal`\n"
                    "Contoh: `1668998643 25000`\n\n"
                    "Atau jika dari detail user, kirim nominal saja.",
                    parse_mode='Markdown'
                )
                return WAITING_MANAGE_USER_MINUS

            try:
                user_id = int(parts[0])
                amount = int(parts[1])
            except ValueError:
                await update.message.reply_text("❌ User ID dan nominal harus berupa angka!")
                return WAITING_MANAGE_USER_MINUS

        if amount <= 0:
            await update.message.reply_text("❌ Nominal pengurangan harus lebih dari 0!")
            return WAITING_MANAGE_USER_MINUS

        # Cek apakah user terdaftar
        user_data = load_user_data()
        if str(user_id) not in user_data.get("users", {}):
            await update.message.reply_text(f"❌ User dengan ID `{user_id}` tidak ditemukan.", parse_mode='Markdown')
            return WAITING_MANAGE_USER_MINUS

        # Cek saldo saat ini
        current_balance = get_balance(user_id)
        if current_balance < amount:
            await update.message.reply_text(
                f"❌ Saldo user tidak mencukupi!\n\n"
                f"💰 Saldo saat ini: Rp {current_balance:,.0f}\n"
                f"➖ Pengurangan: Rp {amount:,.0f}\n"
                f"🔴 Kekurangan: Rp {amount - current_balance:,.0f}",
                parse_mode='Markdown'
            )
            return WAITING_MANAGE_USER_MINUS

        # Kurangi saldo
        deduct_balance(user_id, amount)
        new_balance = get_balance(user_id)

        # Cek blacklist
        is_blacklisted = is_user_blacklisted(user_id)
        status = "🚫 BLACKLIST" if is_blacklisted else "✅ AKTIF"

        # Ambil nama user
        user_info = user_data.get("users", {}).get(str(user_id), {})
        full_name = user_info.get("full_name") or "Unknown"

        text = (
            f"✅ Pengurangan saldo berhasil!\n\n"
            f"👤 User   : {full_name}\n"
            f"🆔 ID     : {user_id}\n"
            f"📊 Status : {status}\n"
            f"➖ Dikurangi : Rp {amount:,.0f}\n"
            f"💰 Sisa Saldo : Rp {new_balance:,.0f}"
        )

        keyboard = [
            [InlineKeyboardButton("➖ Minus Lagi", callback_data=f"user_minus_{user_id}")],
            [InlineKeyboardButton("📊 Detail User", callback_data=f"user_detail_{user_id}")],
            [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_user_management")]
        ]

        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

        # Kirim notifikasi ke user
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=f"🔔 *NOTIFIKASI PENGURANGAN SALDO*\n\n"
                     f"➖ Saldo Anda dikurangi Rp {amount:,.0f}\n"
                     f"💳 Sisa saldo: Rp {new_balance:,.0f}\n\n"
                     f"Jika ada pertanyaan, silakan hubungi admin.",
                parse_mode='Markdown'
            )
        except Exception as e:
            print(f"⚠️ Gagal kirim notifikasi ke {user_id}: {e}")
            await update.message.reply_text(f"⚠️ Notifikasi gagal dikirim (user mungkin memblokir bot).")

        # Bersihkan context
        context.user_data.pop('target_user_id', None)
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_user_minus: {e}")
        context.user_data.pop('target_user_id', None)
        return ConversationHandler.END

async def user_search_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Prompt untuk mencari user berdasarkan ID atau Username
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        text = (
            f"{LINE_BOLD}\n"
            f"🔍 𝗖𝗔𝗥𝗜 𝗨𝗦𝗘𝗥\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan User ID atau Username yang ingin dicari.\n"
            f"Contoh: `1668998643` atau `@username`\n\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text, parse_mode='Markdown')
        return WAITING_MANAGE_USER_SEARCH

    except Exception as e:
        print(f"❌ Error di user_search_prompt: {e}")
        return ConversationHandler.END

async def admin_user_management(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu utama management user
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        # Hitung total user
        user_data = load_user_data()
        total_users = len(user_data.get("users", {}))
        blacklist_data = load_blacklist()
        total_blacklisted = len(blacklist_data.get("users", []))

        text = (
            f"╔═══════════════════════════╗\n"
            f"║              👥 𝗨𝗦𝗘𝗥 𝗠𝗔𝗡𝗔𝗚𝗘𝗠𝗘𝗡𝗧               ║\n"
            f"╚═══════════════════════════╝\n\n"
            f" 👤 Total User  : {total_users}\n"
            f" 🚫 Blacklist   : {total_blacklisted}\n"
            f" ✅ Aktif       : {total_users - total_blacklisted}\n\n"
            f"📂 Pilih aksi di bawah ini:"
        )

        keyboard = [
            [InlineKeyboardButton("📋 Daftar User", callback_data="user_list")],
            [InlineKeyboardButton("🔍 Cari User", callback_data="user_search")],
            [InlineKeyboardButton("💳 TopUp Saldo User", callback_data="user_topup")],
            [InlineKeyboardButton("⚠️ Minus Saldo User", callback_data="user_minus")],
            [InlineKeyboardButton("🚫 Blacklist / Unblacklist", callback_data="admin_blacklist")],  # ~ LANGSUNG KE BLACKLIST MENU
            [InlineKeyboardButton("⬅️ Kembali ke Admin Panel", callback_data="admin_panel")],
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

    except Exception as e:
        print(f"❌ Error di admin_user_management: {e}")

async def user_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan daftar user dengan pagination
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        user_data = load_user_data()
        users = list(user_data.get("users", {}).items())

        if not users:
            text = "📭 Belum ada user yang terdaftar."
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_user_management")]
                ])
            )
            return

        # Pagination
        items_per_page = 5
        page = context.user_data.get('user_page', 0)
        total_pages = (len(users) + items_per_page - 1) // items_per_page

        if page >= total_pages:
            page = 0
            context.user_data['user_page'] = 0

        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, len(users))
        current_users = users[start_idx:end_idx]

        lines = [
            f"👥 𝗗𝗔𝗙𝗧𝗔𝗥 𝗨𝗦𝗘𝗥 Halaman {page + 1}/{total_pages}",
            ""
        ]

        keyboard = []

        for idx, (uid, info) in enumerate(current_users, start=1):
            nomor = start_idx + idx
            username = info.get("username") or "-"
            full_name = info.get("full_name") or "Unknown"
            first_seen = info.get("first_seen", "")[:10]

            # Cek blacklist
            is_blacklisted = is_user_blacklisted(int(uid))
            status = "🚫" if is_blacklisted else "✅"

            lines.append(f"┌───────────────────────────┐")
            lines.append(f"│{nomor:02d}. {status} {full_name}")
            lines.append(f"│ 🆔 {uid}")
            lines.append(f"│ 👤 @{username}")
            lines.append(f"│ 📅 {first_seen}")
            lines.append(f"└───────────────────────────┘")
            lines.append("")

            keyboard.append([
                InlineKeyboardButton(
                    f"📊 Detail {nomor}",
                    callback_data=f"user_detail_{uid}"
                )
            ])

        # Navigasi
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Prev", callback_data="user_prev"))
        if end_idx < len(users):
            nav.append(InlineKeyboardButton("Next ➡️", callback_data="user_next"))
        if nav:
            keyboard.append(nav)

        keyboard.append([
            InlineKeyboardButton("🔍 Cari User", callback_data="user_search"),
            InlineKeyboardButton("⬅️ Kembali", callback_data="admin_user_management")
        ])

        text = "\n".join(lines)
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

    except Exception as e:
        print(f"❌ Error di user_list: {e}")

async def user_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['user_page'] = max(0, context.user_data.get('user_page', 0) - 1)
    await user_list(update, context)

async def user_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = load_user_data()
    users = list(user_data.get("users", {}).items())
    max_page = (len(users) + 4) // 5 - 1
    context.user_data['user_page'] = min(max_page, context.user_data.get('user_page', 0) + 1)
    await user_list(update, context)

async def user_detail(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan detail user tertentu
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        user_id = query.data.replace("user_detail_", "")
        uid = str(user_id)

        user_data = load_user_data()
        user_info = user_data.get("users", {}).get(uid, {})

        if not user_info:
            await query.edit_message_text(f"❌ User dengan ID {user_id} tidak ditemukan.")
            return

        balance = get_balance(int(user_id))
        total_trx = get_user_trx_count(int(user_id))
        is_blacklisted = is_user_blacklisted(int(user_id))

        username = user_info.get("username") or "-"
        full_name = user_info.get("full_name") or "Unknown"
        first_seen = user_info.get("first_seen", "Unknown")
        last_active = user_info.get("last_active", "Unknown")

        status = "🚫 BLACKLIST" if is_blacklisted else "✅ AKTIF"

        text = (
            f"╔════════════════════════════╗\n"
            f"║                       👤 𝗗𝗘𝗧𝗔𝗜𝗟 𝗨𝗦𝗘𝗥                         ║\n"
            f"╚════════════════════════════╝\n\n"
            f"┌────────────────────────────┐\n"
            f"│  🆔 ID       : {user_id}\n"
            f"│  📌 Nama     : {full_name}\n"
            f"│  👤 Username : @{username}\n"
            f"│  📊 Status   : {status}\n"
            f"│  💰 Saldo    : Rp {balance:,.0f}\n"
            f"│  🧾 Transaksi : {total_trx} kali\n"
            f"├────────────────────────────┤\n"
            f"│  📅 Bergabung : {first_seen}\n"
            f"│  🔄 Terakhir  : {last_active}\n"
            f"└────────────────────────────┘\n"
        )

        # Ambil 3 transaksi terakhir
        logs = load_logs().get(uid, [])
        if logs:
            text += f"\n📜 3 Transaksi Terakhir:\n"
            text += f"──────────────────────────────\n"
            for log in reversed(logs[-3:]):
                stat_icon = "✅" if log["status"] == "Sukses" else "❌"
                text += f"  {stat_icon} {log['produk']}\n"
                text += f"     Rp {log['harga']:,.0f} · {log['waktu']}\n"
        else:
            text += f"\n📜 Belum ada transaksi.\n"

        text += f"\n──────────────────────────────"

        keyboard = [
            [InlineKeyboardButton("⬅️ Kembali ke Daftar User", callback_data="user_list")]
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

    except Exception as e:
        print(f"❌ Error di user_detail: {e}")

async def user_topup_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu topup saldo user
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        text = (
            f"{LINE_BOLD}\n"
            f"💰 𝗧𝗢𝗣𝗨𝗣 𝗦𝗔𝗟𝗗𝗢 𝗨𝗦𝗘𝗥\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan User ID dan nominal topup.\n"
            f"Format: `user_id nominal`\n"
            f"Contoh: `1668998643 50000`\n\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text, parse_mode='Markdown')
        return WAITING_MANAGE_USER_TOPUP

    except Exception as e:
        print(f"❌ Error di user_topup_menu: {e}")
        return ConversationHandler.END

async def handle_user_topup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle input topup user
    """
    try:
        text = update.message.text.strip()

        if text.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.")
            return ConversationHandler.END

        parts = text.split()
        if len(parts) != 2:
            await update.message.reply_text(
                "❌ Format salah! Gunakan: `user_id nominal`\n"
                "Contoh: `1668998643 50000`",
                parse_mode='Markdown'
            )
            return WAITING_MANAGE_USER_TOPUP

        try:
            user_id = int(parts[0])
            amount = int(parts[1])
        except ValueError:
            await update.message.reply_text("❌ User ID dan nominal harus berupa angka!")
            return WAITING_MANAGE_USER_TOPUP

        if amount <= 0:
            await update.message.reply_text("❌ Nominal topup harus lebih dari 0!")
            return WAITING_MANAGE_USER_TOPUP

        # Cek apakah user terdaftar
        user_data = load_user_data()
        if str(user_id) not in user_data.get("users", {}):
            await update.message.reply_text(f"❌ User dengan ID `{user_id}` tidak ditemukan.", parse_mode='Markdown')
            return WAITING_MANAGE_USER_TOPUP

        # Tambah saldo
        add_balance(user_id, amount)
        new_balance = get_balance(user_id)

        # Cek blacklist
        is_blacklisted = is_user_blacklisted(user_id)
        status = "🚫 BLACKLIST" if is_blacklisted else "✅ AKTIF"

        # Ambil nama user
        user_info = user_data.get("users", {}).get(str(user_id), {})
        full_name = user_info.get("full_name") or "Unknown"

        text = (
            f"✅ Topup berhasil!\n\n"
            f"👤 User   : {full_name}\n"
            f"🆔 ID     : {user_id}\n"
            f"📊 Status : {status}\n"
            f"💰 Nominal : Rp {amount:,.0f}\n"
            f"💳 Saldo  : Rp {new_balance:,.0f}"
        )

        keyboard = [
            [InlineKeyboardButton("💰 Topup Lagi", callback_data="user_topup")],
            [InlineKeyboardButton("📊 Detail User", callback_data=f"user_detail_{user_id}")],
            [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_user_management")]
        ]

        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

        # Kirim notifikasi ke user
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=f"🔔 *NOTIFIKASI TOPUP*\n\n"
                     f"💰 Saldo Anda bertambah Rp {amount:,.0f}\n"
                     f"💳 Total saldo: Rp {new_balance:,.0f}\n\n"
                     f"Gunakan /start untuk mulai belanja.",
                parse_mode='Markdown'
            )
        except Exception as e:
            print(f"⚠️ Gagal kirim notifikasi ke {user_id}: {e}")
            await update.message.reply_text(f"⚠️ Notifikasi gagal dikirim (user mungkin memblokir bot).")

        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_user_topup: {e}")
        return ConversationHandler.END

async def admin_add_all_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu pilih kategori untuk Tambah All
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return WAITING_ADD_ALL_CATEGORY

        text = (
            f"──────────────────────────\n"
            f"📂 Pilih Kategori Produk:\n"
            f"──────────────────────────"
        )

        keyboard = [
            [InlineKeyboardButton("📱 PULSA", callback_data="add_all_cat_pulsa")],
            [InlineKeyboardButton("📶 PAKET DATA", callback_data="add_all_cat_data")],
            [InlineKeyboardButton("⚡ TOKEN PLN", callback_data="add_all_cat_pln")],
            [InlineKeyboardButton("🎮 VOUCHER GAME", callback_data="add_all_cat_game")],
            [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_add_options")],
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        return WAITING_ADD_ALL_CATEGORY

    except Exception as e:
        print(f"❌ Error di admin_add_all_category: {e}")
        return WAITING_ADD_ALL_CATEGORY

async def add_all_select_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan provider berdasarkan kategori yang dipilih
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return WAITING_ADD_ALL_PROVIDER

        # Ambil kategori dari callback
        kategori = query.data.replace("add_all_cat_", "")
        context.user_data['add_all_category'] = kategori

        # Ambil daftar provider untuk kategori ini
        providers = get_all_providers(kategori)

        if not providers:
            text = (
                f"❌ Tidak ada provider untuk kategori {kategori.upper()}\n\n"
                f"Silakan tambahkan produk manual terlebih dahulu."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_add_all")]
                ]),
                parse_mode=None
            )
            return WAITING_ADD_ALL_PROVIDER

        category_names = {
            "pulsa": "📱 PULSA",
            "data": "📶 PAKET DATA",
            "pln": "⚡ TOKEN PLN",
            "game": "🎮 VOUCHER GAME",
            "emoney": "💳 E-WALLET"
        }

        text = (
            f"──────────────────────────\n"
            f"📦 𝗧𝗔𝗠𝗕𝗔𝗛 𝗔𝗟𝗟 - {category_names.get(kategori, kategori.upper())}\n"
            f"📂 Pilih Provider / Operator:\n"
            f"──────────────────────────"
        )

        keyboard = []
        for provider in providers:
            keyboard.append([
                InlineKeyboardButton(
                    f"{provider}",
                    callback_data=f"add_all_prov_{kategori}_{provider}"
                )
            ])

        keyboard.append([InlineKeyboardButton("⬅️ Kembali", callback_data="admin_add_all_category")])

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        return WAITING_ADD_ALL_PROVIDER

    except Exception as e:
        print(f"❌ Error di add_all_select_category: {e}")
        return WAITING_ADD_ALL_PROVIDER

async def add_all_select_provider(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Memproses Tambah All berdasarkan kategori dan provider yang dipilih
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        # Ambil data dari callback
        data = query.data.replace("add_all_prov_", "")
        parts = data.split("_", 1)
        if len(parts) < 2:
            await query.edit_message_text("❌ Data tidak valid.")
            return WAITING_ADD_ALL_PROFIT

        kategori = parts[0]
        provider = parts[1]

        context.user_data['add_all_category'] = kategori
        context.user_data['add_all_provider'] = provider

        # Ambil produk dari Digiflazz
        result = fetch_digiflazz_products("prepaid")

        if not result.get("success"):
            text = (
                f"❌ Gagal mengambil produk dari Digiflazz\n\n"
                f"Error: {result.get('error', 'Unknown error')}"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_add_all")]
                ])
            )
            return WAITING_ADD_ALL_PROVIDER

        all_products = result.get("products", [])

        # ~ FILTER berdasarkan kategori dan provider
        filtered_products = []
        for p in all_products:
            p_kategori = p.get("category", "").lower()
            p_provider = p.get("brand", "").upper()

            # Cek apakah produk termasuk kategori yang dipilih
            is_match = False
            if kategori == "pulsa" and "pulsa" in p_kategori:
                is_match = True
            elif kategori == "data" and ("data" in p_kategori or "paket" in p_kategori):
                is_match = True
            elif kategori == "pln" and ("pln" in p_kategori or "listrik" in p_kategori):
                is_match = True
            elif kategori == "game" and "game" in p_kategori:
                is_match = True
            elif kategori == "emoney" and ("emoney" in p_kategori or "ewallet" in p_kategori):
                is_match = True

            # Cek provider
            if is_match and p_provider == provider.upper():
                # Cek apakah produk sudah aktif di bot
                existing_products = load_admin_products()
                if p.get("buyer_sku_code") not in existing_products:
                    filtered_products.append(p)

        if not filtered_products:
            category_names = {
                "pulsa": "PULSA",
                "data": "PAKET DATA",
                "pln": "TOKEN PLN",
                "game": "VOUCHER GAME",
                "emoney": "E-WALLET"
            }
            text = (
                f"❌ Tidak ada produk *{category_names.get(kategori, kategori.upper())}*\n"
                f"dari provider *{provider.upper()}* yang bisa ditambahkan.\n\n"
                f"-- Kemungkinan:\n"
                f"• Semua produk sudah aktif di bot\n"
                f"• Tidak ada produk untuk kombinasi ini"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Pilih Provider Lain", callback_data=f"add_all_cat_{kategori}")],
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_add_all")]
                ]),
                parse_mode='Markdown'
            )
            return WAITING_ADD_ALL_PROVIDER

        # Simpan produk yang sudah difilter ke context
        context.user_data['add_all_products'] = filtered_products
        context.user_data['add_all_count'] = len(filtered_products)

        category_names = {
            "pulsa": "PULSA",
            "data": "PAKET DATA",
            "pln": "TOKEN PLN",
            "game": "VOUCHER GAME",
            "emoney": "E-WALLET"
        }

        text = (
            f"──────────────────────────\n"
            f"📦 𝗧𝗔𝗠𝗕𝗔𝗛 𝗔𝗟𝗟 - {category_names.get(kategori, kategori.upper())}\n"
            f"──────────────────────────\n"
            f"📊 Provider : {provider.upper()}\n"
            f"📦 Produk   : {len(filtered_products)} produk baru\n"
            f"──────────────────────────\n"
            f"✏️ Masukkan nominal KEUNTUNGAN (profit) untuk SEMUA produk:\n"
            f"Contoh: 1500\n\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text, parse_mode=None)
        return WAITING_ADD_ALL_PROFIT

    except Exception as e:
        print(f"❌ Error di add_all_select_provider: {e}")
        return WAITING_ADD_ALL_PROVIDER

async def admin_list_digiflazz(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        await query.edit_message_text("⏳ Mengambil daftar produk...")

        result = fetch_digiflazz_products("prepaid")

        if not result.get("success"):
            error_msg = result.get('error', 'Unknown error')
            text = (
                f"❌ Gagal mengambil produk dari Digiflazz\n\n"
                f"Error: {error_msg}\n\n"
                f"-- Tips:\n"
                f"• Pastikan koneksi internet stabil\n"
                f"• Coba refresh beberapa saat lagi"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Coba Lagi", callback_data="admin_list_digiflazz")],
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
                ])
            )
            return

        products = result.get("products", [])
        available_products = [p for p in products if p.get("is_available", True)]
        existing_products = [p for p in products if not p.get("is_available", True)]

        context.user_data['digiflazz_products'] = available_products
        context.user_data['digiflazz_page'] = 0

        total_available = len(available_products)
        total_existing = len(existing_products)

        # ~ STATUS CACHE
        from_cache = result.get("from_cache", False)
        cache_remaining = result.get("cache_remaining", 0)

        if from_cache:
            minutes = int(cache_remaining // 60)
            seconds = int(cache_remaining % 60)
            cache_status = f"📌 Data dari CACHE\n⏳ Refresh dalam {minutes}m {seconds}d"
        else:
            cache_status = "📌 Data terbaru dari Digiflazz"

        # Jika tidak ada produk sama sekali
        if total_available == 0 and total_existing == 0:
            text = (
                f"{cache_status}\n\n"
                f"📭 Tidak ada produk ditemukan di Digiflazz.\n\n"
            )
            keyboard = [
                [InlineKeyboardButton("🔄 Refresh", callback_data="admin_list_digiflazz"),
                InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
            return

        text = (
            f"{cache_status}\n\n"
            f"📊 Status:\n"
            f"🗳️ Belum Ditambahkan : {total_available}\n"
            f"🛍️ Produk Di Bot  : {total_existing}\n\n"
            f"Klik tombol di bawah untuk melihat\n"
            f"produk yang bisa ditambahkan."
        )

        keyboard = [
            [InlineKeyboardButton("📋 Lihat Produk Tersedia", callback_data="digiflazz_list_show")],
            [InlineKeyboardButton("🔄 Refresh", callback_data="admin_list_digiflazz"),
            InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    except Exception as e:
        print(f"❌ Error: {e}")
        await query.edit_message_text(f"❌ Error: {e}")

async def digiflazz_list_show(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # 1. Ambil data mentah produk Digiflazz dari user_data
        raw_products = context.user_data.get('digiflazz_products', [])

        # 2. Ambil produk yang SUDAH tersimpan di database lokal admin
        admin_products = load_admin_products()
        saved_codes = set(admin_products.keys())  # Kumpulan kode yang sudah aktif/ditambahkan

        # 3. FILTER: Hanya ambil produk yang BELUM ada di database lokal
        products = [
            p for p in raw_products
            if p.get("buyer_sku_code") not in saved_codes
        ]

        page = context.user_data.get('digiflazz_page', 0)

        # Jika semua produk sudah ditambahkan (list kosong)
        if not products:
            text = (
                f"PRODUK SUDAH DITAMBAHKAN SEMUA ⚠️"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
                ])
            )
            return

        # Pencegahan index error jika halaman melebihi total data setelah ter-filter
        items_per_page = 5
        total_pages = (len(products) + items_per_page - 1) // items_per_page
        if page >= total_pages:
            page = max(0, total_pages - 1)
            context.user_data['digiflazz_page'] = page

        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, len(products))
        current_products = products[start_idx:end_idx]

        lines = [
            f"𝗣𝗥𝗢𝗗𝗨𝗞 𝗗𝗔𝗥𝗜 𝗗𝗜𝗚𝗜𝗙𝗟𝗔𝗭𝗭 Halaman {page + 1}/{total_pages}",
            ""
        ]

        keyboard = []

        for idx, product in enumerate(current_products, start=1):
            code = product.get("buyer_sku_code", "")
            name = product.get("product_name", "Unknown")
            price = product.get("price", 0)
            brand = product.get("brand", "Unknown")

            lines.append(f"│🆔 Kode  : {code}")
            lines.append(f"│📦 Nama  : {name[:30]}")
            lines.append(f"│💰 Harga : Rp {price:,.0f}")
            lines.append(f"│🏷️ Brand : {brand}")
            lines.append("")

            # Tombol langsung Add karena yang tersisa di list HANYA yang belum ditambahkan
            keyboard.append([
                InlineKeyboardButton(f"✅ Add {code}", callback_data=f"digiflazz_add_{code}")
            ])

        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Prev", callback_data="digiflazz_prev"))
        if end_idx < len(products):
            nav.append(InlineKeyboardButton("Next ➡️", callback_data="digiflazz_next"))
        if nav:
            keyboard.append(nav)

            keyboard.append([
                 InlineKeyboardButton("🔄 Refresh", callback_data="digiflazz_refresh"),
                 InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")
            ])

        text = "\n".join(lines)
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    except Exception as e:
        print(f"❌ Error: {e}")
        await query.edit_message_text(f"❌ Error: {e}")


# ==================== DIGIFLAZZ ADD PRODUCT ====================
async def digiflazz_add_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        product_code = query.data.replace("digiflazz_add_", "")
        product = get_product_from_api(product_code)

        if not product:
            await query.edit_message_text(f"❌ Produk {product_code} tidak ditemukan di Digiflazz.")
            return

        context.user_data['temp_product'] = {
            "kode": product_code,
            "nama": product.get("product_name"),
            "harga_modal": product.get("price", 0),
            "provider": product.get("brand", "Unknown"),
            "kategori": product.get("category", "").lower()
        }

        text = (
            f"│🆔 Kode  : {product_code}\n"
            f"│📦 Nama  : {product.get('product_name')}\n"
            f"│💰 Modal : Rp {product.get('price', 0):,.0f}\n"
            f"│🏷️ Brand : {product.get('brand', 'Unknown')}\n"
            f"│📂 Kategori : {product.get('category', 'Unknown')}\n\n"
            f"✏️ Kirim nominal KEUNTUNGAN (profit):\n"
            f"Contoh: 1500\n\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text, parse_mode=None)
        return WAITING_DIGIFLAZZ_PROFIT
    except Exception as e:
        print(f"❌ Error di digiflazz_add_product: {e}")
        return ConversationHandler.END

async def handle_digiflazz_profit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        profit_input = update.message.text.strip()

        if profit_input.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.", parse_mode=None)
            context.user_data.pop('temp_product', None) # Jangan clear seluruh user_data
            return ConversationHandler.END

        try:
            keuntungan = int(profit_input)
            if keuntungan < 0:
                await update.message.reply_text("❌ Keuntungan tidak boleh bernilai negatif!", parse_mode=None)
                return WAITING_DIGIFLAZZ_PROFIT
        except ValueError:
            await update.message.reply_text("❌ Input salah! Gunakan format angka saja.", parse_mode=None)
            return WAITING_DIGIFLAZZ_PROFIT

        temp = context.user_data.get('temp_product', {})
        product_code = temp.get('kode')
        product_name = temp.get('nama')
        harga_modal = temp.get('harga_modal')
        provider = temp.get('provider', 'UNKNOWN')
        kategori = str(temp.get('kategori', 'pulsa')).lower() # Pakai .lower()

        if "pulsa" in kategori:
            kategori_fix = "pulsa"
        elif "data" in kategori or "paket" in kategori:
            kategori_fix = "data"
        elif "pln" in kategori or "listrik" in kategori:
            kategori_fix = "pln"
        elif "game" in kategori:
            kategori_fix = "game"
        else:
            kategori_fix = kategori # Fallback ke kategori asli jika tidak cocok

        products = load_admin_products()
        products[product_code] = {
            "kode": product_code,
            "nama": product_name,
            "harga_modal": harga_modal,
            "keuntungan": keuntungan,
            "harga_jual": harga_modal + keuntungan,
            "kategori": kategori_fix,
            "provider": provider.upper(),
            "status": "aktif",
            "added_at": datetime.now().isoformat()
        }
        save_admin_products(products)

        text = (
            f"𝗣𝗥𝗢𝗗𝗨𝗞 𝗕𝗘𝗥𝗛𝗔𝗦𝗜𝗟 𝗗𝗜𝗧𝗔𝗠𝗕𝗔𝗛𝗞𝗔𝗡\n\n"
            f"│📦 Nama       : {product_name}\n"
            f"│💰 Harga Jual : Rp {harga_modal + keuntungan:,.0f}\n"
            f"│📈 Profit     : Rp {keuntungan:,.0f}\n"
            f"│📂 Grup       : {kategori_fix.upper()}\n"
        )

        keyboard = [
            [InlineKeyboardButton("Tambah Lagi", callback_data="digiflazz_list_show")]
        ]
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

        # HAPUS temp_product SAJA, bukan seluruh context.user_data
        context.user_data.pop('temp_product', None)
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_digiflazz_profit: {e}")
        context.user_data.pop('temp_product', None)
        return ConversationHandler.END


# ==================== DIGIFLAZZ NAVIGATION ====================
async def digiflazz_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['digiflazz_page'] = max(0, context.user_data.get('digiflazz_page', 0) - 1)
    await digiflazz_list_show(update, context)

async def digiflazz_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    products = context.user_data.get('digiflazz_products', [])
    max_page = (len(products) + 4) // 5 - 1
    context.user_data['digiflazz_page'] = min(max_page, context.user_data.get('digiflazz_page', 0) + 1)
    await digiflazz_list_show(update, context)

async def digiflazz_refresh(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await admin_list_digiflazz(update, context)

async def group_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Prompt tambah group baru"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        text = (
            f"➕ 𝗧𝗔𝗠𝗕𝗔𝗛 𝗚𝗥𝗢𝗨𝗣 𝗕𝗔𝗥𝗨\n"
            f"{LINE_BOLD}\n\n"
            f"Masukkan nama group baru.\n"
            f"Contoh: COMBO SAKTI, FLASH, KETENGAN\n\n"
            f"⚠️ Nama group akan muncul di menu user.\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text)
        return WAITING_GROUP_NAME_NEW

    except Exception as e:
        print(f"❌ Error di group_add: {e}")
        return ConversationHandler.END

async def handle_group_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input group baru"""
    try:
        group_name = update.message.text.strip()

        if group_name.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.")
            return ConversationHandler.END

        if not group_name:
            await update.message.reply_text("❌ Nama group tidak boleh kosong!")
            return WAITING_GROUP_NAME_NEW

        if add_group(group_name):
            await update.message.reply_text(f"✅ Group `{group_name.upper()}` berhasil ditambahkan!")
        else:
            await update.message.reply_text(f"⚠️ Group `{group_name.upper()}` sudah ada!")

        # Kembali ke menu manage groups
        keyboard = [
            [InlineKeyboardButton("📂 Kelola Group", callback_data="admin_manage_groups")],
            [InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel")]
        ]
        await update.message.reply_text("📌 Pilih aksi selanjutnya:", reply_markup=InlineKeyboardMarkup(keyboard))
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_group_new: {e}")
        return ConversationHandler.END

async def group_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu hapus group"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        groups = load_groups()
        if not groups:
            await query.edit_message_text("❌ Belum ada group yang bisa dihapus.")
            return

        text = (
            f"🗑️ 𝗛𝗔𝗣𝗨𝗦 𝗚𝗥𝗢𝗨𝗣\n"
            f"{LINE_BOLD}\n\n"
            f"Pilih group yang ingin dihapus:\n"
        )

        keyboard = []
        for group in groups:
            products = get_products_by_group(group)
            keyboard.append([
                InlineKeyboardButton(
                    f"{group} ({len(products)} produk)",
                    callback_data=f"group_del_{group}"
                )
            ])

        keyboard.append([InlineKeyboardButton("❌ BATAL", callback_data="admin_manage_groups")])

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        return WAITING_GROUP_DELETE

    except Exception as e:
        print(f"❌ Error di group_delete: {e}")
        return ConversationHandler.END

async def handle_group_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle hapus group"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        group_name = query.data.replace("group_del_", "")

        # Hapus group
        if remove_group(group_name):
            await query.answer(f"✅ Group {group_name} berhasil dihapus!", show_alert=True)
        else:
            await query.answer(f"⚠️ Group {group_name} tidak ditemukan!", show_alert=True)

        # Refresh menu manage groups
        await admin_manage_groups(update, context)

    except Exception as e:
        print(f"❌ Error di handle_group_delete: {e}")

# ==================== FUNGSI WELCOME ====================
async def startku(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Fungsi welcome yang menampilkan detail pengguna
    Dipanggil saat user pertama kali /start atau join group
    """
    try:
        user = update.effective_user
        if not user:
            return

        user_id = user.id
        user_name = user.full_name or "Pengguna"
        username = user.username or "-"

        # ~ CEK APAKAH USER BARU
        user_data = load_user_data()
        uid = str(user_id)
        is_new = uid not in user_data.get("users", {})

        # Register user
        register_user(user_id, user.username, user.full_name)
        update_user_activity(user_id)

        # ~ AMBIL DETAIL USER
        balance = get_balance(user_id)
        total_user = get_total_users()
        total_products = get_total_products_active()
        favorit_count = len(get_user_favorit(user_id))

        # ~ AMBIL STATISTIK USER
        total_trx_user = get_user_trx_count(user_id)
        spent_today = get_user_today_spent(user_id)
        spent_month = get_user_month_spent(user_id)

        # ~ TOTAL TRANSAKSI GLOBAL
        total_trx_global = get_total_transactions_global()
        total_success = get_total_success_transactions()

        # ~ WELCOME TEXT
        if is_new:
            welcome_title = "🎉 Selamat Datang!"
            welcome_msg = "Terima kasih telah bergabung dengan layanan kami"
        else:
            welcome_title = "👋 Selamat Datang Kembali!"
            welcome_msg = "Gunakan terus layanan kami ya"

        text = (
            f"{welcome_title}\n"
            f"{welcome_msg}\n\n"
            f"┌─ 👤 𝗣𝗥𝗢𝗙𝗜𝗟𝗘 𝗔𝗡𝗗𝗔\n"
            f"│  🏷️ Nama    : {user_name}\n"
            f"│  🆔 User ID : {user_id}\n"
            f"│  👤 Username: @{username}\n"
            f"├──────────────────────\n"
            f"├─ 🌐 𝗦𝗧𝗔𝗧𝗜𝗦𝗧𝗜𝗞 𝗚𝗟𝗢𝗕𝗔𝗟\n"
            f"│  👥 <code>Pengguna  : {total_user}</code>\n"
            f"│  📦 <code>Produk    : {total_products}</code>\n"
            f"│  📊 <code>Transaksi : {total_trx_global}</code>\n"
            f"│  ✅ <code>Sukses    : {total_success}</code>\n"
            f"├──────────────────────\n"
            f"├─ 💬 𝗦𝗔𝗟𝗨𝗥𝗔𝗡 𝗞𝗔𝗠𝗜\n"
            f"│  🔗 @wnstore_vip\n"
            f"│  🔗 @info_wnstore\n"
            f"└──────────────────────\n\n"
        )

        # ~ KEYBOARD DENGAN TOMBOL MASUK MENU
        keyboard = [
            [
                InlineKeyboardButton("MASUK KE MENU", callback_data="menu", api_kwargs={"style": "success"})
            ],
        ]

        # ~ KIRIM WELCOME DENGAN TOMBOL
        if update.callback_query:
            query = update.callback_query
            await query.answer()
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='HTML'
            )
        else:
            await update.effective_chat.send_message(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='HTML'
            )

        # ~ LOG USER BARU KE ADMIN
        if is_new:
            for admin_id in ADMIN_IDS:
                try:
                    await context.bot.send_message(
                        chat_id=admin_id,
                        text=(
                            f"🆕 *USER BARU BERGABUNG!*\n\n"
                            f"👤 Nama    : {user_name}\n"
                            f"🆔 User ID : {user_id}\n"
                            f"👤 Username: @{username}\n"
                            f"🕒 Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                        ),
                        parse_mode='Markdown'
                    )
                except:
                    pass

    except Exception as e:
        print(f"❌ Error di welcome_user: {e}")

async def menuku(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Main menu handler dengan clean, readable text format.
    Design: Bold & Trustworthy aesthetic dengan Emerald + Cyan colors.
    """
    try:
        user = update.effective_user
        if not user:
            return

        user_id = user.id
        favorit_count = len(get_user_favorit(user_id))
        register_user(user_id, user.username, user.full_name)
        update_user_activity(user_id)
        for admin_id in ADMIN_IDS:
            register_user(admin_id, "admin", "Admin Bot")

        # Get user data
        balance = get_balance(user_id)
        tus = get_total_users()
        prod = get_total_products_active()
        full_name = user.full_name or "User"

        spent_today = get_user_today_spent(user_id)
        spent_month = get_user_month_spent(user_id)
        uptime = get_uptime()

        # Clean, readable text format (no unicode mess)
        text = (
            f"🌐 𝗟𝗔𝗬𝗔𝗡𝗔𝗡 𝗧𝗘𝗥𝗦𝗘𝗗𝗜𝗔\n"
            f"├ <code>Pulsa All Operator</code>\n"
            f"├ <code>Kuota All Operator</code>\n"
            f"├ <code>Voucher & Game</code>\n"
            f"├ <code>Pembayaran Tagihan</code>\n"
            f"├ <code>Token Listrik</code>\n"
            f"├ <code>Nomor Virtual OTP</code>\n"
            f"└ <code>VPN Premium</code>\n"
            f"\n"
            f"📊 𝗣𝗘𝗡𝗚𝗘𝗟𝗨𝗔𝗥𝗔𝗡 𝗔𝗡𝗗𝗔\n"
            f"├ <code>Bulan ini: Rp {spent_month:,.0f}</code>\n"
            f"└ <code>Hari ini: Rp {spent_today:,.0f}</code>\n"
            f"\n"
            f"🏧 𝗦𝗔𝗟𝗗𝗢 𝗧𝗘𝗥𝗦𝗘𝗗𝗜𝗔\n"
            f"└ <code>Rp {balance:,.0f}</code>\n"
            f"\n"
            f"📈 𝗦𝗧𝗔𝗧𝗜𝗦𝗧𝗜𝗞 & 𝗜𝗡𝗙𝗢 \n"
            f"├ <code>Pengguna: {tus}</code>\n"
            f"├ <code>Produk PPOB: {prod}</code>\n"
            f"└ <code>Uptime: {uptime}</code>\n"
            f"\n"
            f"🔄 𝗞𝗢𝗡𝗧𝗔𝗞 𝗔𝗗𝗠𝗜𝗡 𝗛𝗨𝗕𝗨𝗡𝗚𝗜 ( @awan_yz )"
        )

        # Clean button layout dengan api_kwargs untuk parameter style
        keyboard = [
            [
                InlineKeyboardButton("Menu PPOB", callback_data="ppob_menu", api_kwargs={"style": "primary"}),
                InlineKeyboardButton(f"Favorit ({favorit_count})", callback_data="favorit_menu", api_kwargs={"style": "primary"})
            ],
            [
                InlineKeyboardButton("Profile", callback_data="view_profile", api_kwargs={"style": "primary"}),
                InlineKeyboardButton("Masukan", callback_data="feedback_menu", api_kwargs={"style": "primary"})
            ],
            [
                InlineKeyboardButton("Nokos OTP", callback_data="otp_menu"),
                InlineKeyboardButton("Panel VPN", callback_data="vpn_menu")
            ],
            [
                InlineKeyboardButton("TopUp Via QRIS", callback_data="deposit_menu", api_kwargs={"style": "success"})
            ],
        ]

        if is_admin(user_id):
            keyboard.append([InlineKeyboardButton("👑 Admin Panel", callback_data="admin_panel", api_kwargs={"style": "danger"})])

        reply_markup = InlineKeyboardMarkup(keyboard)

        if update.callback_query:
            query = update.callback_query
            await query.answer()
            await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="HTML")
        else:
            await update.effective_chat.send_message(text, reply_markup=reply_markup, parse_mode="HTML")

    except Exception as e:
        print(f"❌ Error di start: {e}")



async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await menuku(update, context)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await startku(update, context)

async def ppob_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        user = update.effective_user
        if not query:
            return
        user_id = user.id
        await query.answer()
        balance = get_balance(user_id)
        product = get_total_products_active()
        total_trx = get_total_transactions_global()
        total_success = get_total_success_transactions()

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"            🥳 𝙎𝙚𝙡𝙖𝙢𝙖𝙩 𝘽𝙚𝙧𝙗𝙚𝙡𝙖𝙣𝙟𝙖 🥳\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f" ✅ Transaksi otomatis\n"
            f" ✅ Proses hitungan detik\n"
            f" ✅ Mudah dan fleksibel\n"
            f" ✅ Produk resmi dan aman\n"
            f" ✅ Harga sangat terjangkau\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f" 💳 Saldo: Rp{balance:,.0f}\n"
            f" 🛍️ Produk: {product} Tersedia\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f" 🔄 Total Transaksi: {total_trx}\n"
            f" 📊 Transaksi Sukses: {total_success}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f" 👥 Admin: @awan_yz\n"
            f" 💬 Channel: @wnstore_vip"
        )

        keyboard = [
            [InlineKeyboardButton(" 📳 𝗣𝗨𝗟𝗦𝗔 𝗥𝗘𝗚𝗨𝗟𝗘𝗥 ", callback_data="cat_pulsa", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton(" 🌐️ 𝗣𝗔𝗞𝗘𝗧 𝗗𝗔𝗧𝗔", callback_data="cat_data", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton(" 🔋️ 𝗧𝗢𝗞𝗘𝗡 𝗣𝗟𝗡", callback_data="cat_pln", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton(" 🎮️ 𝗧𝗼𝗽𝗨𝗽 𝗚𝗮𝗺𝗲", callback_data="cat_game", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton(" 📠️️ 𝗕𝗮𝘆𝗮𝗿 𝗧𝗮𝗴𝗶𝗵𝗮𝗻 ", callback_data="cat_postpaid", api_kwargs={"style": "primary"})],
            [InlineKeyboardButton("‹  Menu Utama", callback_data="menu", api_kwargs={"style": "success"})],
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
    except Exception as e:
        print(f"❌ Error di ppob_menu: {e}")

async def handle_add_all_profit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle input profit untuk ADD ALL PRODUK
    """
    try:
        profit_input = update.message.text.strip()

        if profit_input.upper() == "BATAL":
            await update.message.reply_text("❌ Proses dibatalkan.", parse_mode=None)
            context.user_data.clear()
            return ConversationHandler.END

        try:
            keuntungan = int(profit_input)
            if keuntungan < 0:
                await update.message.reply_text("❌ Keuntungan tidak boleh bernilai negatif!", parse_mode=None)
                return WAITING_ADD_ALL_PROFIT
        except ValueError:
            await update.message.reply_text("❌ Input salah! Gunakan format angka saja.", parse_mode=None)
            return WAITING_ADD_ALL_PROFIT

        # Ambil daftar produk dari context
        products = context.user_data.get('add_all_products', [])
        total_products = len(products)

        if not products:
            await update.message.reply_text("❌ Tidak ada produk yang akan ditambahkan.")
            context.user_data.clear()
            return ConversationHandler.END

        # Kirim pesan loading
        status_msg = await update.message.reply_text(
            f"⏳ Sedang menambahkan {total_products} produk...\n"
            f"Mohon tunggu, ini mungkin memakan waktu beberapa saat."
        )

        # Proses add semua produk
        success_count = 0
        failed_count = 0
        failed_products = []

        for product in products:
            try:
                product_code = product.get("buyer_sku_code", "")
                product_name = product.get("product_name", "Unknown")
                harga_modal = product.get("price", 0)
                provider = product.get("brand", "UNKNOWN")
                kategori = product.get("category", "").lower()

                # Map kategori
                if "pulsa" in kategori:
                    kategori_fix = "pulsa"
                elif "data" in kategori or "paket" in kategori:
                    kategori_fix = "data"
                elif "pln" in kategori or "listrik" in kategori:
                    kategori_fix = "pln"
                elif "game" in kategori:
                    kategori_fix = "game"
                else:
                    kategori_fix = "pulsa"

                # Simpan ke database
                all_products = load_admin_products()

                # Cek apakah produk sudah ada (skip jika sudah)
                if product_code in all_products:
                    continue

                all_products[product_code] = {
                    "kode": product_code,
                    "nama": product_name,
                    "harga_modal": harga_modal,
                    "keuntungan": keuntungan,
                    "harga_jual": harga_modal + keuntungan,
                    "kategori": kategori_fix,
                    "provider": provider.upper(),
                    "status": "aktif",
                    "added_at": datetime.now().isoformat()
                }
                save_admin_products(all_products)
                success_count += 1

                # Delay kecil agar tidak overload
                await asyncio.sleep(0.05)

            except Exception as e:
                failed_count += 1
                failed_products.append(f"{product_code}: {str(e)[:30]}")
                print(f"❌ Gagal tambah {product_code}: {e}")

        # Update status pesan
        text = (
            f"📊 Status:\n"
            f"✅ Berhasil : {success_count} produk\n"
            f"🗳️ Sudah ada : {total_products - success_count - failed_count} produk (di-skip)\n"
            f"❌ Gagal    : {failed_count} produk\n\n"
            f"💰 Profit per produk: Rp {keuntungan:,.0f}\n"
        )

        if failed_products:
            text += f"\n⚠️ Gagal untuk:\n"
            for fp in failed_products[:5]:
                text += f"   • {fp}\n"
            if len(failed_products) > 5:
                text += f"   • dan {len(failed_products) - 5} lainnya...\n"

        keyboard = [
            [InlineKeyboardButton("📋 Lihat Produk", callback_data="digiflazz_list_show"),
            InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
        ]

        await status_msg.edit_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

        # PENTING: Clear user_data dan return END
        context.user_data.clear()
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_add_all_profit: {e}")
        import traceback
        traceback.print_exc()

        try:
            await update.message.reply_text(f"❌ Terjadi kesalahan: {str(e)[:100]}")
        except:
            pass

        context.user_data.clear()
        return ConversationHandler.END

async def admin_add_all_products(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan prompt untuk memasukkan profit semua produk dari Digiflazz
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        # Ambil daftar produk dari Digiflazz
        result = fetch_digiflazz_products("prepaid")

        if not result.get("success"):
            text = (
                f"❌ Gagal mengambil produk dari Digiflazz\n\n"
                f"Error: {result.get('error', 'Unknown error')}"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
                ]),
                parse_mode=None
            )
            return

        products = result.get("products", [])
        available_products = [p for p in products if p.get("is_available", True)]

        if not available_products:
            text = (
                f"⚠️ SEMUA PRODUK SUDAH DI TAMBAHKAN"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
                ]),
                parse_mode=None
            )
            return

        # Simpan daftar produk ke context
        context.user_data['add_all_products'] = available_products
        context.user_data['add_all_count'] = len(available_products)

        text = (
            f"📊 Produk yang akan ditambahkan: {len(available_products)} produk\n\n"
            f"✏️ Masukkan nominal KEUNTUNGAN (profit) untuk SEMUA produk:\n"
            f"Contoh: 1500\n\n"
            f"⚠️ Produk yang sudah ada di bot akan dilewati.\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text, parse_mode=None)
        return WAITING_ADD_ALL_PROFIT

    except Exception as e:
        print(f"❌ Error di admin_add_all_products: {e}")
        await query.edit_message_text(f"❌ Error: {e}")
        return ConversationHandler.END

async def admin_blacklist_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu manajemen blacklist
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        blacklist_data = load_blacklist()
        users = blacklist_data.get("users", [])

        text = (
            f"╔══════════════════════════╗\n"
            f"║                 🚫 𝗕𝗟𝗔𝗖𝗞𝗟𝗜𝗦𝗧 𝗨𝗦𝗘𝗥                 ║\n"
            f"╚══════════════════════════╝\n\n"
        )

        if users:
            text += f"📋 {len(users)} user di-blacklist:\n"
            text += f"{LINE_BOLD}\n\n"
            for uid in users[:10]:
                user_data = load_user_data()
                user_info = user_data.get("users", {}).get(uid, {})
                nama = user_info.get("full_name") or user_info.get("username") or "Unknown"
                text += f"  🆔 {uid}\n"
                text += f"     👤 {nama}\n\n"
            if len(users) > 10:
                text += f"  ... dan {len(users) - 10} lainnya\n"
        else:
            text += "✅ Belum ada user yang di-blacklist.\n"

        text += f"\n{LINE_BOLD}\n\n"
        text += "📝 Pilih aksi di bawah ini:"

        keyboard = [
            [InlineKeyboardButton("Tambah Blacklist", callback_data="blacklist_add")],
            [InlineKeyboardButton("Hapus Blacklist", callback_data="blacklist_remove")],
            [InlineKeyboardButton("Lihat Semua Blacklist", callback_data="blacklist_list")],
            [InlineKeyboardButton("⬅️ Kembali ke Admin Panel", callback_data="admin_panel")],
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

    except Exception as e:
        print(f"❌ Error di admin_blacklist_menu: {e}")

# ==================== TAMBAH BLACKLIST ====================
async def blacklist_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Prompt untuk memasukkan User ID yang akan di-blacklist
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        text = (
            f"{LINE_BOLD}\n"
            f"➕ 𝗧𝗔𝗠𝗕𝗔𝗛 𝗨𝗦𝗘𝗥 𝗞𝗘 𝗕𝗟𝗔𝗖𝗞𝗟𝗜𝗦𝗧\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan User ID yang ingin diblokir.\n"
            f"Contoh: 1668998643\n\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text, parse_mode=None)
        return WAITING_ADD_BLACKLIST

    except Exception as e:
        print(f"❌ Error di blacklist_add: {e}")
        return ConversationHandler.END

async def handle_add_blacklist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle input User ID untuk blacklist
    """
    try:
        user_input = update.message.text.strip()

        if user_input.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.", parse_mode=None)
            return ConversationHandler.END

        try:
            target_user_id = int(user_input)
        except ValueError:
            await update.message.reply_text("❌ User ID harus berupa angka!\nContoh: 1668998643")
            return WAITING_ADD_BLACKLIST

        if is_user_blacklisted(target_user_id):
            await update.message.reply_text(f"⚠️ User ID `{target_user_id}` sudah ada di blacklist.", parse_mode='Markdown')
            return ConversationHandler.END

        add_user_to_blacklist(target_user_id)

        user_data = load_user_data()
        user_info = user_data.get("users", {}).get(str(target_user_id), {})
        nama = user_info.get("full_name") or user_info.get("username") or "Unknown"

        text = (
            f"✅ User berhasil ditambahkan ke blacklist!\n\n"
            f"🆔 User ID : `{target_user_id}`\n"
            f"👤 Nama    : {nama}\n\n"
            f"⚠️ User ini tidak akan bisa mengakses bot."
        )

        keyboard = [
            [InlineKeyboardButton("➕ Tambah Lagi", callback_data="blacklist_add")],
            [InlineKeyboardButton("⬅️ Kembali ke Blacklist Menu", callback_data="admin_blacklist")]
        ]

        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_add_blacklist: {e}")
        return ConversationHandler.END

# ==================== HAPUS BLACKLIST ====================
async def blacklist_remove(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu untuk menghapus user dari blacklist
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        blacklist_data = load_blacklist()
        users = blacklist_data.get("users", [])

        if not users:
            text = (
                f"{LINE_BOLD}\n"
                f"📭  TIDAK ADA USER DI BLACKLIST\n"
                f"{LINE_BOLD}\n\n"
                f"Belum ada user yang di-blacklist."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_blacklist")]
                ]),
                parse_mode=None
            )
            return

        text = (
            f"{LINE_BOLD}\n"
            f"➖ 𝗛𝗔𝗣𝗨𝗦 𝗨𝗦𝗘𝗥 𝗗𝗔𝗥𝗜 𝗕𝗟𝗔𝗖𝗞𝗟𝗜𝗦𝗧\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan User ID yang ingin dihapus dari blacklist.\n"
            f"Contoh: 1668998643\n\n"
            f"📋 Daftar user di blacklist:\n"
        )

        for uid in users[:10]:
            user_data = load_user_data()
            user_info = user_data.get("users", {}).get(uid, {})
            nama = user_info.get("full_name") or user_info.get("username") or "Unknown"
            text += f"  • {uid} - {nama}\n"
        if len(users) > 10:
            text += f"  • dan {len(users) - 10} lainnya...\n"

        text += f"\nKetik BATAL untuk membatalkan."

        await query.edit_message_text(text, parse_mode=None)
        return WAITING_REMOVE_BLACKLIST

    except Exception as e:
        print(f"❌ Error di blacklist_remove: {e}")
        return ConversationHandler.END

async def handle_remove_blacklist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle input User ID untuk hapus dari blacklist
    """
    try:
        user_input = update.message.text.strip()

        if user_input.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.", parse_mode=None)
            return ConversationHandler.END

        try:
            target_user_id = int(user_input)
        except ValueError:
            await update.message.reply_text("❌ User ID harus berupa angka!\nContoh: 1668998643")
            return WAITING_REMOVE_BLACKLIST

        if not is_user_blacklisted(target_user_id):
            await update.message.reply_text(f"⚠️ User ID `{target_user_id}` tidak ada di blacklist.", parse_mode='Markdown')
            return ConversationHandler.END

        remove_user_from_blacklist(target_user_id)

        user_data = load_user_data()
        user_info = user_data.get("users", {}).get(str(target_user_id), {})
        nama = user_info.get("full_name") or user_info.get("username") or "Unknown"

        text = (
            f"✅ User berhasil dihapus dari blacklist!\n\n"
            f"🆔 User ID : `{target_user_id}`\n"
            f"👤 Nama    : {nama}\n\n"
            f"User ini sekarang bisa mengakses bot kembali."
        )

        keyboard = [
            [InlineKeyboardButton("➖ Hapus Lagi", callback_data="blacklist_remove")],
            [InlineKeyboardButton("⬅️ Kembali ke Blacklist Menu", callback_data="admin_blacklist")]
        ]

        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_remove_blacklist: {e}")
        return ConversationHandler.END

# ==================== LIST BLACKLIST ====================
async def blacklist_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan semua user di blacklist dengan pagination
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        blacklist_data = load_blacklist()
        users = blacklist_data.get("users", [])

        if not users:
            text = "✅ Belum ada user yang di-blacklist."
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_blacklist")]
                ]),
                parse_mode=None
            )
            return

        user_data = load_user_data()
        text = (
            f"╔═════════════════════════╗\n"
            f"║             🚫 𝗗𝗔𝗙𝗧𝗔𝗥 𝗕𝗟𝗔𝗖𝗞𝗟𝗜𝗦𝗧              ║\n"
            f"╚═════════════════════════╝\n\n"
            f"📋 Total: {len(users)} user\n"
            f"{LINE_BOLD}\n\n"
        )

        for uid in users:
            user_info = user_data.get("users", {}).get(uid, {})
            nama = user_info.get("full_name") or user_info.get("username") or "Unknown"
            first_seen = user_info.get("first_seen", "Unknown")[:10]
            text += f"🆔 {uid}\n"
            text += f"👤 {nama}\n"
            text += f"📅 Bergabung: {first_seen}\n\n"

        keyboard = [
            [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_blacklist"),
            InlineKeyboardButton("🏠 Menu Admin", callback_data="admin_panel")]
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

    except Exception as e:
        print(f"❌ Error di blacklist_list: {e}")



# ==================== TAMPIL PRODUK POSTPAID ====================
async def show_postpaid_products(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        all_products = load_admin_products()
        postpaid_products = {}

        for kode, info in all_products.items():
            if info.get('type') == 'postpaid' and info.get('status') == 'aktif':
                postpaid_products[kode] = info

        if not postpaid_products:
            text = (
                f"{LINE_BOLD}\n"
                f"📋  TAGIHAN POSTPAID\n"
                f"{LINE_BOLD}\n\n"
                f"Belum ada produk postpaid yang tersedia saat ini.\n"
                f"Silakan cek kembali beberapa saat lagi."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("‹  Kembali", callback_data="ppob_menu")]
                ]),
                parse_mode=None
            )
            return

        context.user_data['postpaid_products'] = list(postpaid_products.items())
        context.user_data['postpaid_page'] = 0

        await show_postpaid_page(update, context)
    except Exception as e:
        print(f"❌ Error di show_postpaid_products: {e}")

async def show_postpaid_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        items = context.user_data.get('postpaid_products', [])
        page = context.user_data.get('postpaid_page', 0)

        start = page * 5
        end = start + 5
        current = items[start:end]
        total = len(items)
        total_pages = (total + 4) // 5 if total > 0 else 1

        lines = [
            LINE_BOLD,
            f"📋  TAGIHAN POSTPAID",
            LINE_BOLD,
            f"Halaman {page + 1}/{total_pages} · {total} produk",
            ""
        ]

        keyboard = []

        for idx, (kode, info) in enumerate(current, 1):
            nomor = start + idx
            nama = info.get('nama', '?')
            provider = info.get('provider', 'Unknown')

            lines.append(f"{nomor:02d}. {nama}")
            lines.append(f"     📡 {provider}")
            lines.append("")

            keyboard.append([InlineKeyboardButton(
                f"{nomor}. {nama[:25]}",
                callback_data=f"postpaid_{kode}"
            )])

        lines.append("Ketuk produk di bawah untuk cek & bayar tagihan.")
        text = "\n".join(lines)

        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("‹ Sebelumnya", callback_data="postpaid_prev"))
        if end < total:
            nav.append(InlineKeyboardButton("Selanjutnya ›", callback_data="postpaid_next"))
        if nav:
            keyboard.append(nav)

        keyboard.append([InlineKeyboardButton("‹  Kembali", callback_data="ppob_menu")])

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )
    except Exception as e:
        print(f"❌ Error di show_postpaid_page: {e}")

async def postpaid_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['postpaid_page'] = max(0, context.user_data.get('postpaid_page', 0) - 1)
    await show_postpaid_page(update, context)

async def postpaid_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    items = context.user_data.get('postpaid_products', [])
    max_page = (len(items) + 4) // 5 - 1
    context.user_data['postpaid_page'] = min(max_page, context.user_data.get('postpaid_page', 0) + 1)
    await show_postpaid_page(update, context)

async def postpaid_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        product_code = query.data.replace("postpaid_", "")

        products = load_admin_products()
        product_info = products.get(product_code, {})
        product_name = product_info.get("nama", "Produk Postpaid")
        provider = product_info.get("provider", "Unknown")
        profit = product_info.get("keuntungan", 0)

        context.user_data['postpaid_code'] = product_code
        context.user_data['postpaid_name'] = product_name
        context.user_data['postpaid_profit'] = profit
        context.user_data['postpaid_provider'] = provider

        text = (
            f"{LINE_BOLD}\n"
            f"📋  {provider.upper()} · {product_name}\n"
            f"{LINE_BOLD}\n\n"
            f"Masukkan ID Pelanggan / Nomor Pelanggan:\n"
            f"Contoh: 123456789012\n\n"
        )

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("❌  Batal", callback_data="ppob_menu")]
            ]),
            parse_mode=None
        )
        return WAITING_POSTPAID_ID
    except Exception as e:
        print(f"❌ Error di postpaid_select: {e}")
        return ConversationHandler.END

async def handle_postpaid_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        customer_id = update.message.text.strip()

        if customer_id.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.", parse_mode=None)
            return ConversationHandler.END

        if not customer_id.isdigit() or len(customer_id) < 10:
            await update.message.reply_text(
                "❌ ID Pelanggan tidak valid! (minimal 10 digit angka)\n"
                "Contoh ID PLN: 123456789012",
                parse_mode=None
            )
            return WAITING_POSTPAID_ID

        product_code = context.user_data.get('postpaid_code')
        product_name = context.user_data.get('postpaid_name')
        profit = context.user_data.get('postpaid_profit', 0)
        provider = context.user_data.get('postpaid_provider', 'Unknown')

        loading_msg = await update.message.reply_text(
            f"🔍 Mengecek tagihan untuk ID: {customer_id}\n⏳ Mohon tunggu...",
            parse_mode=None
        )

        result = cek_tagihan_postpaid(product_code, customer_id)

        await loading_msg.delete()

        if result.get("success"):
            customer_name = result.get("nama", "Unknown")
            tagihan = result.get("tagihan", 0)
            admin_fee = result.get("admin_fee", 0)
            total = result.get("total", tagihan + admin_fee) + profit
            periode = result.get("periode", "")

            if total <= 0:
                await update.message.reply_text(
                    f"❌ Tagihan tidak valid atau sudah lunas.\n"
                    f"ID: {customer_id}\n"
                    f"Silakan cek kembali ID pelanggan Anda."
                )
                return WAITING_POSTPAID_ID

            context.user_data['postpaid_customer_id'] = customer_id
            context.user_data['postpaid_ref_id'] = result.get('ref_id')
            context.user_data['postpaid_tagihan'] = tagihan
            context.user_data['postpaid_admin_fee'] = admin_fee
            context.user_data['postpaid_total'] = total
            context.user_data['postpaid_nama'] = customer_name
            context.user_data['postpaid_periode'] = periode

            periode_line = f"📅 Periode   : {periode}\n" if periode else ""
            text = (
                f"{LINE_BOLD}\n"
                f"📋  DETAIL TAGIHAN {provider.upper()}\n"
                f"{LINE_BOLD}\n\n"
                f"👤 Nama      : {customer_name}\n"
                f"🆔 ID        : {customer_id}\n"
                f"{periode_line}"
                f"\n"
                f"💰 Total Bayar : Rp {total:,.0f}\n"
                f"{LINE_BOLD}\n\n"
                f"Lanjutkan pembayaran tagihan ini?"
            )

            keyboard = [
                [InlineKeyboardButton("✅  Ya, Bayar Sekarang", callback_data="postpaid_bayar")],
                [InlineKeyboardButton("❌  Batalkan", callback_data="ppob_menu")],
            ]
            await update.message.reply_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
            return WAITING_POSTPAID_CONFIRM
        else:
            error_msg = result.get("error", "Unknown error")
            text = (
                f"{LINE_BOLD}\n"
                f"❌  GAGAL CEK TAGIHAN\n"
                f"{LINE_BOLD}\n\n"
                f"🆔 ID     : {customer_id}\n"
                f"⚠️ Alasan : {error_msg}\n\n"
                f"-- Tips:\n"
                f"• Pastikan ID Pelanggan benar\n"
                f"• Gunakan ID tanpa spasi\n"
                f"• Hubungi admin jika masalah berlanjut"
            )
            await update.message.reply_text(text, parse_mode=None)
            return WAITING_POSTPAID_ID

    except Exception as e:
        print(f"❌ Error di handle_postpaid_id: {e}")
        await update.message.reply_text("❌ Terjadi kesalahan. Silakan coba lagi nanti.")
        return ConversationHandler.END

async def postpaid_bayar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id
        customer_id = context.user_data.get('postpaid_customer_id')
        total = context.user_data.get('postpaid_total', 0)
        product_code = context.user_data.get('postpaid_code')
        product_name = context.user_data.get('postpaid_name')
        provider = context.user_data.get('postpaid_provider', 'Unknown')
        profit = context.user_data.get('postpaid_profit', 0)
        tagihan = context.user_data.get('postpaid_tagihan', 0)

        if not customer_id or total <= 0:
            await query.edit_message_text("❌ Data transaksi tidak valid. Silakan mulai dari awal.")
            context.user_data.clear()
            return ConversationHandler.END

        balance = get_balance(user_id)

        if balance < total:
            text = (
                f"{LINE_BOLD}\n"
                f"⚠️  SALDO TIDAK MENCUKUPI\n"
                f"{LINE_BOLD}\n\n"
                f"💰 Total Tagihan : Rp {total:,.0f}\n"
                f"💳 Saldo Anda    : Rp {balance:,.0f}\n"
                f"🔻 Kekurangan    : Rp {total - balance:,.0f}\n\n"
                f"Silakan topup saldo terlebih dahulu."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕  Topup Saldo", callback_data="deposit_menu")],
                    [InlineKeyboardButton("‹  Kembali", callback_data="ppob_menu")]
                ]),
                parse_mode=None
            )
            context.user_data.clear()
            return ConversationHandler.END

        await query.edit_message_text("⏳  Memproses pembayaran tagihan...", parse_mode=None)

        ref_id = context.user_data.get('postpaid_ref_id') or f"POST_{int(time.time())}_{user_id}"
        result = bayar_tagihan(product_code, customer_id, ref_id)

        if result.get("data", {}).get("status") == "Sukses":
            deduct_balance(user_id, total)
            new_balance = get_balance(user_id)
            save_log(user_id, product_name, total, customer_id, "Sukses")

            text = (
                f"{LINE_BOLD}\n"
                f"✅  PEMBAYARAN BERHASIL\n"
                f"{LINE_BOLD}\n\n"
                f"📋 Produk  : {provider.upper()} - {product_name}\n"
                f"👤 Nama    : {context.user_data.get('postpaid_nama', 'Unknown')}\n"
                f"🆔 ID      : {customer_id}\n"
                f"💰 Total   : Rp {total:,.0f}\n"
                f"🧾 Ref ID  : {ref_id}\n\n"
                f"{LINE_BOLD}\n"
                f"🙏 Terima kasih telah bertransaksi!"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]
                ]),
                parse_mode=None
            )

            log_text = (
                f"{LINE_BOLD}\n"
                f"🛒  LOG TRANSAKSI SUKSES (POSTPAID)\n"
                f"{LINE_BOLD}\n\n"
                f"🆔 User ID : {user_id}\n"
                f"📋 Produk  : {provider.upper()} - {product_name}\n"
                f"👤 Nama    : {context.user_data.get('postpaid_nama', 'Unknown')}\n"
                f"🆔 ID Plgn : {customer_id}\n"
                f"💰 Total   : Rp {total:,.0f}\n"
                f"🧾 Ref ID  : {ref_id}\n"
                f"🕒 Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
            await kirim_log_channel(context.bot, log_text)
        else:
            error_msg = result.get("data", {}).get("message", "Unknown error")
            save_log(user_id, product_name, total, customer_id, "Gagal", error_msg)

            text = (
                f"{LINE_BOLD}\n"
                f"❌  PEMBAYARAN GAGAL\n"
                f"{LINE_BOLD}\n\n"
                f"⚠️ Alasan : {error_msg}\n\n"
                f"Saldo Anda tidak terpotong.\n"
                f"Silakan coba lagi atau hubungi admin."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄  Coba Lagi", callback_data="postpaid_bayar")],
                    [InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]
                ]),
                parse_mode=None
            )

        context.user_data.clear()
        return ConversationHandler.END
    except Exception as e:
        print(f"❌ Error di postpaid_bayar: {e}")
        context.user_data.clear()
        return ConversationHandler.END

# ==================== CEK SALDO ====================
async def cek_saldo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id
        balance = get_balance(user_id)

        lines = [
            LINE_BOLD,
            "💳  SALDO ANDA",
            LINE_BOLD,
            "",
            f"Rp {balance:,.0f}",
        ]
        if is_admin(user_id):
            result = cek_saldo_digiflazz()
            lines.append("")
            lines.append(LINE)
            if result["success"]:
                lines.append(f"🏦 Saldo H2H Digiflazz : Rp {result['balance']:,.0f}")
            else:
                lines.append(f"⚠️ H2H Digiflazz : {result.get('error', 'Error')}")
        lines.append(LINE_BOLD)

        text = "\n".join(lines)
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("➕  Topup Saldo", callback_data="deposit_menu")],
                [InlineKeyboardButton("‹  Menu Utama", callback_data="menu")]
            ]),
            parse_mode=None
        )
    except Exception as e:
        print(f"❌ Error di cek_saldo: {e}")

# ==================== HANDLE DISPLAY NAME ====================

async def handle_display_name_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input display name"""
    try:
        display_name = update.message.text.strip()

        if display_name.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.")
            context.user_data.clear()
            return ConversationHandler.END

        # Ambil data dari context
        product_code = context.user_data.get('temp_product', {}).get('kode')
        product_name = context.user_data.get('temp_product', {}).get('nama')
        harga_modal = context.user_data.get('temp_product', {}).get('harga_modal')
        keuntungan = context.user_data.get('temp_product', {}).get('keuntungan')
        provider = context.user_data.get('temp_product', {}).get('provider', 'UNKNOWN')
        kategori = context.user_data.get('temp_product', {}).get('kategori', 'pulsa')

        if not product_code:
            await update.message.reply_text("❌ Data produk hilang. Mulai dari awal.")
            context.user_data.clear()
            return ConversationHandler.END

        # Simpan produk ke database
        products = load_admin_products()
        products[product_code] = {
            "kode": product_code,
            "nama": product_name,
            "display_name": display_name,
            "harga_modal": harga_modal,
            "keuntungan": keuntungan,
            "harga_jual": harga_modal + keuntungan,
            "kategori": kategori,
            "provider": provider.upper(),
            "status": "aktif",
            "added_at": datetime.now().isoformat()
        }
        save_admin_products(products)

        # Hapus cache
        if os.path.exists(CACHE_FILE):
            try:
                os.remove(CACHE_FILE)
            except:
                pass

        text = (
            f"✅ 𝗣𝗥𝗢𝗗𝗨𝗞 𝗕𝗘𝗥𝗛𝗔𝗦𝗜𝗟 𝗗𝗜𝗧𝗔𝗠𝗕𝗔𝗛𝗞𝗔𝗡\n"
            f"{LINE_BOLD}\n\n"
            f"📦 Produk    : {product_name}\n"
            f"🏷️ Tampilan  : {display_name}\n"
            f"💰 Harga Jual: Rp {harga_modal + keuntungan:,.0f}\n"
            f"📈 Profit    : Rp {keuntungan:,.0f}\n"
            f"📂 Kategori  : {kategori.upper()}"
        )

        keyboard = [
            [InlineKeyboardButton("➕ Tambah Lagi", callback_data="admin_add")],
            [InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel")]
        ]

        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        context.user_data.clear()
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_display_name_new: {e}")
        import traceback
        traceback.print_exc()
        context.user_data.clear()
        return ConversationHandler.END

async def handle_user_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        text = update.message.text.strip()

        if text.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.")
            return ConversationHandler.END

        query_str = text.replace("@", "")
        user_data = load_user_data()
        found = None
        found_id = None

        for uid, info in user_data.get("users", {}).items():
            if uid == query_str or (info.get("username") and info.get("username") == query_str):
                found = info
                found_id = uid
                break

        if not found:
            await update.message.reply_text(f"❌ User dengan ID/Username `{text}` tidak ditemukan.", parse_mode='Markdown')
            return WAITING_MANAGE_USER_SEARCH

        balance = get_balance(int(found_id))
        is_blacklisted = is_user_blacklisted(int(found_id))
        status = "🚫 BLACKLIST" if is_blacklisted else "✅ AKTIF"

        text_out = (
            f"✅ User ditemukan!\n\n"
            f"🆔 ID     : {found_id}\n"
            f"👤 Nama   : {found.get('full_name', 'Unknown')}\n"
            f"📊 Status : {status}\n"
            f"💰 Saldo  : Rp {balance:,.0f}"
        )

        keyboard = [
            [InlineKeyboardButton("📊 Detail Lengkap", callback_data=f"user_detail_{found_id}")],
            [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_user_management")]
        ]
        await update.message.reply_text(text_out, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di handle_user_search: {e}")
        return ConversationHandler.END

# ==================== PROFIL USER ====================
async def view_profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user = query.from_user
        balance = get_balance(user.id)
        total_trx = get_user_trx_count(user.id)
        level = "👑 VIP Admin" if is_admin(user.id) else "✨ Premium Member"

        lines = [
            LINE_BOLD,
            "👤  PROFIL PELANGGAN",
            LINE_BOLD,
            "",
            f"🆔 ID User   : {user.id}",
            f"📌 Nama      : {user.full_name}",
            f"🏷️ Level     : {level}",
            f"💳 Saldo     : Rp {balance:,.0f}",
            f"🧾 Transaksi : {total_trx} kali",
            "",
            LINE,
            "📜  5 Transaksi Terakhir",
            LINE,
        ]
        logs = load_logs().get(str(user.id), [])
        if not logs:
            lines.append("Belum ada riwayat transaksi.")
        else:
            for log in reversed(logs[-5:]):
                stat_icon = "✅" if log["status"] == "Sukses" else "❌"
                lines.append(f"{stat_icon} {log['produk']}")
                lines.append(f"     {log['waktu']} · {log['tujuan']}")
                if log.get("error"):
                    lines.append(f"     ⚠️ {log['error'][:30]}...")

        text = "\n".join(lines)
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("‹  Menu Utama", callback_data="menu")]]),
            parse_mode=None
        )
    except Exception as e:
        print(f"❌ Error di view_profile: {e}")

# ==================== GLOBAL LOG TRANSAKSI ====================
async def view_log_transaksi(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan log transaksi global dengan pagination
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # Ambil semua log transaksi
        logs = load_logs()

        # Flatten semua log dari semua user
        all_transactions = []
        for uid, user_logs in logs.items():
            for log in user_logs:
                all_transactions.append({
                    "user_id": uid,
                    "waktu": log.get("waktu", "Unknown"),
                    "nama": log.get("nama", "Unknown"),
                    "produk": log.get("produk", "Unknown"),
                    "harga": log.get("harga", 0),
                    "tujuan": log.get("tujuan", "-"),
                    "status": log.get("status", "Unknown"),
                    "error": log.get("error", "")
                })

        # Sort by waktu (descending - terbaru dulu)
        all_transactions.sort(
            key=lambda x: datetime.strptime(x["waktu"], "%Y-%m-%d %H:%M:%S") if x["waktu"] != "Unknown" else datetime.min,
            reverse=True
        )

        if not all_transactions:
            text = (
                f"{LINE_BOLD}\n"
                f"📋 LOG TRANSAKSI GLOBAL\n"
                f"{LINE_BOLD}\n\n"
                f"📭 Belum ada transaksi dalam sistem.\n\n"
                f"Mulai transaksi sekarang untuk melihat log di sini."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
                ]),
                parse_mode=None
            )
            return

        # Simpan ke context untuk pagination
        context.user_data['log_transaksi'] = all_transactions
        context.user_data['log_page'] = 0

        await show_log_transaksi_page(update, context)

    except Exception as e:
        print(f"❌ Error di view_log_transaksi: {e}")

async def show_log_transaksi_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan halaman log transaksi dengan pagination
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        all_transactions = context.user_data.get('log_transaksi', [])
        page = context.user_data.get('log_page', 0)

        if not all_transactions:
            await query.edit_message_text("📭 Tidak ada transaksi.")
            return

        # Pagination: 10 item per halaman
        items_per_page = 3
        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, len(all_transactions))
        current_page = all_transactions[start_idx:end_idx]
        total_pages = (len(all_transactions) + items_per_page - 1) // items_per_page

        # Format text
        lines = [
            f"━━━━━━━━━━━━━━━━━━━━━━━━━",
            f"📋 LOG TRANSAKSI GLOBAL",
            f"━━━━━━━━━━━━━━━━━━━━━━━━━",
            f"Halaman {page + 1}/{total_pages}",
            f"Total: {len(all_transactions)} transaksi",
            ""
        ]

        # Filter by status
        total_sukses = sum(1 for t in all_transactions if t["status"] == "Sukses")
        total_gagal = sum(1 for t in all_transactions if t["status"] == "Gagal")
        total_pending = sum(1 for t in all_transactions if t["status"] == "Pending")

        lines.append(f"✅ Sukses: {total_sukses} | ❌ Gagal: {total_gagal} | ⏳ Pending: {total_pending}")
        lines.append(f"━━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("")

        # Tampilkan transaksi di halaman ini
        for idx, trx in enumerate(current_page, start=1):
            nomor = trx.get("tujuan", "-")
            # ~ SENSOR NOMOR
            nomor_sensor = sensor_nomor(nomor)

            waktu = trx.get("waktu", "Unknown")
            nama = trx.get("nama", "Unknown")[:15]
            produk = trx.get("produk", "Unknown")[:20]
            harga = trx.get("harga", 0)
            status = trx.get("status", "Unknown")

            # Icon status
            if status == "Sukses":
                status_icon = "✅"
            elif status == "Gagal":
                status_icon = "❌"
            elif status == "Pending":
                status_icon = "⏳"
            else:
                status_icon = "❓"

            lines.append(f"┌────────────────────────┐")
            lines.append(f"│ {idx:02d}. {status_icon} {status}")
            lines.append(f"│ 🔄 Waktu: {waktu}")
            lines.append(f"│ 👤 Nama: {nama}")
            lines.append(f"│ 🛍️ Produk: {produk}")
            lines.append(f"│ 💳 Harga: Rp {harga:,.0f}")
            lines.append(f"│ 🏷️ Tujuan: {nomor_sensor}")
            if trx.get("error"):
                lines.append(f"│ ⚠️ {trx.get('error')[:25]}...")
            lines.append(f"└────────────────────────┘")
            lines.append("")

        text = "\n".join(lines)

        # Pagination buttons
        keyboard = []

        # Previous / Next
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Sebelumnya", callback_data="log_prev"))
        if end_idx < len(all_transactions):
            nav.append(InlineKeyboardButton("Berikutnya ➡️", callback_data="log_next"))
        if nav:
            keyboard.append(nav)

        # Filter buttons
        keyboard.append([
            InlineKeyboardButton("✅ Sukses", callback_data="log_filter_sukses"),
            InlineKeyboardButton("❌ Gagal", callback_data="log_filter_gagal")
        ])

        # Back button
        keyboard.append([
            InlineKeyboardButton("🏠 Menu Utama", callback_data="menu"),
            InlineKeyboardButton("🔄 Refresh", callback_data="view_log_transaksi")
        ])

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di show_log_transaksi_page: {e}")

async def log_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Navigation: halaman sebelumnya"""
    context.user_data['log_page'] = max(0, context.user_data.get('log_page', 0) - 1)
    await show_log_transaksi_page(update, context)


async def log_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Navigation: halaman berikutnya"""
    all_transactions = context.user_data.get('log_transaksi', [])
    max_page = (len(all_transactions) + 9) // 10 - 1
    context.user_data['log_page'] = min(max_page, context.user_data.get('log_page', 0) + 1)
    await show_log_transaksi_page(update, context)


async def log_filter_sukses(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Filter: hanya transaksi sukses"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        all_transactions = context.user_data.get('log_transaksi', [])
        sukses_only = [t for t in all_transactions if t["status"] == "Sukses"]

        if not sukses_only:
            await query.edit_message_text("✅ Tidak ada transaksi sukses.")
            return

        context.user_data['log_transaksi'] = sukses_only
        context.user_data['log_page'] = 0

        await show_log_transaksi_page(update, context)

    except Exception as e:
        print(f"❌ Error di log_filter_sukses: {e}")


async def log_filter_gagal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Filter: hanya transaksi gagal"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        all_transactions = context.user_data.get('log_transaksi', [])
        gagal_only = [t for t in all_transactions if t["status"] == "Gagal"]

        if not gagal_only:
            await query.edit_message_text("❌ Tidak ada transaksi gagal.")
            return

        context.user_data['log_transaksi'] = gagal_only
        context.user_data['log_page'] = 0

        await show_log_transaksi_page(update, context)

    except Exception as e:
        print(f"❌ Error di log_filter_gagal: {e}")

async def show_category(update: Update, context: ContextTypes.DEFAULT_TYPE, kategori: str):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        category_names = {
            "pulsa": "📳 PULSA",
            "data": "🌐 PAKET DATA",
            "pln": "🔋 TOKEN PLN",
            "game": "🎮 VOUCHER GAME",
            "emoney": "💳 E-WALLET"
        }

        context.user_data['selected_category'] = kategori
        providers = get_all_providers(kategori)

        if not providers:
            text = (
                f"{LINE_BOLD}\n"
                f"🗂️  {category_names.get(kategori, kategori)}\n"
                f"{LINE_BOLD}\n\n"
                f"Belum ada produk aktif pada kategori ini.\n"
                f"Silakan cek kembali beberapa saat lagi.\n\n"
                f"{LINE_BOLD}"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("‹  Kembali", callback_data="ppob_menu")]])
            )
            return

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{category_names.get(kategori, kategori)} {len(providers)} provider tersedia\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        )

        keyboard = []
        for provider in providers:
            products = get_products_by_provider(kategori, provider)
            count = len(products)
            keyboard.append([InlineKeyboardButton(
                f"{provider}   ·   {count} produk",
                callback_data=f"prov_{kategori}_{provider}"
            )])

        keyboard.append([InlineKeyboardButton("‹  Kembali", callback_data="ppob_menu")])
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))

    except Exception as e:
        print(f"❌ Error di show_category: {e}")

async def show_products_by_provider(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        data = query.data.replace("prov_", "")
        parts = data.split("_", 1)
        if len(parts) < 2:
            await query.edit_message_text("❌ Data tidak valid.")
            return

        kategori = parts[0]
        provider = parts[1]

        context.user_data['selected_category'] = kategori
        context.user_data['selected_provider'] = provider

        products_dict = get_products_by_provider(kategori, provider)
        products = list(products_dict.values())

        if not products:
            text = (
                f"{LINE_BOLD}\n"
                f"❌  TIDAK ADA PRODUK\n"
                f"{LINE_BOLD}\n\n"
                f"Produk untuk operator {provider} sedang kosong."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("‹  Kembali", callback_data=f"cat_{kategori}")]])
            )
            return

        products.sort(key=lambda x: x.get('harga_jual', 0))

        context.user_data['current_products'] = products
        context.user_data['current_provider'] = provider
        context.user_data['page'] = 0

        await show_product_page(update, context)

    except Exception as e:
        print(f"❌ Error di show_products_by_provider: {e}")

async def show_products_by_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Tampilkan produk dalam group yang dipilih
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        data = query.data.replace("group_", "")
        parts = data.split("_", 2)  # group_{kategori}_{provider}_{group}
        if len(parts) < 3:
            await query.edit_message_text("❌ Data tidak valid.")
            return

        kategori = parts[0]
        provider = parts[1]
        group_name = parts[2]

        context.user_data['selected_category'] = kategori
        context.user_data['selected_provider'] = provider
        context.user_data['selected_group'] = group_name

        # ~ AMBIL PRODUK DARI GROUP + PROVIDER + KATEGORI
        products = get_products_by_provider(kategori, provider)
        group_products = []
        for kode, info in products.items():
            if info.get('group', '').upper() == group_name.upper():
                group_products.append(info)

        if not group_products:
            text = (
                f"{LINE_BOLD}\n"
                f"❌  TIDAK ADA PRODUK\n"
                f"{LINE_BOLD}\n\n"
                f"Group {group_name} belum memiliki produk."
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("‹  Kembali", callback_data=f"prov_{kategori}_{provider}")]
                ])
            )
            return

        # Sort by price
        group_products.sort(key=lambda x: x.get('harga_jual', 0))

        context.user_data['current_products'] = group_products
        context.user_data['current_provider'] = provider
        context.user_data['current_group'] = group_name
        context.user_data['page'] = 0

        await show_product_page(update, context)

    except Exception as e:
        print(f"❌ Error di show_products_by_group: {e}")


async def show_product_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        products = context.user_data.get('current_products', [])
        page = context.user_data.get('page', 0)
        provider = context.user_data.get('current_provider', '')
        kategori = context.user_data.get('selected_category', 'pulsa')
        tampilkan_harga = (kategori != "pln")

        if not products:
            text = (
                f"{LINE_BOLD}\n"
                f"Belum ada produk untuk provider ini.\n"
                f"{LINE_BOLD}"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("‹  Pilih Provider", callback_data=f"cat_{kategori}")]])
            )
            return

        start_idx = page * 5
        end_idx = start_idx + 5
        current = products[start_idx:end_idx]
        total = len(products)
        total_pages = (total + 4) // 5

        lines = [
            LINE_BOLD,
            f"🛍️ {provider.upper()}",
            LINE_BOLD,
            f"Halaman {page + 1}/{total_pages} · {total} produk",
            ""
        ]

        # ~ SIMPAN PRODUK KE CONTEXT UNTUK TOMBOL FAVORIT
        context.user_data['current_products_list'] = current

        for i, p in enumerate(current, 1):
            nomor = start_idx + i
            nama = p.get('nama', '?')
            harga = p.get('harga_jual', 0)
            kode = p.get('kode', '')

            # ~ CEK FAVORIT USER
            user_id = query.from_user.id
            is_fav = is_user_favorit(user_id, kode)
            fav_icon = "✅️" if is_fav else "☑️"

            lines.append(f"{nomor:02d}. {nama}")
            if tampilkan_harga:
                lines.append(f"     🏷️ Harga: Rp {harga:,.0f}")
            lines.append("")

        if tampilkan_harga:
            lines.append("📌 Ketuk nomor produk di bawah untuk order")
            lines.append(f"{fav_icon} Centang produk untuk tambah favorit")
        else:
            lines.append("Harga akan ditampilkan setelah Anda memilih nomor produk.")

        text = "\n".join(lines)

        keyboard_buttons = []
        row = []
        for i, p in enumerate(current, 1):
            nomor = start_idx + i
            kode = p.get('kode', '')
            harga = p.get('harga_jual', 0)
            row.append(InlineKeyboardButton(f"{nomor}", callback_data=f"buy_{kode}_{harga}"))
            if len(row) == 5 or i == len(current):
                keyboard_buttons.append(row)
                row = []

        # ~ TOMBOL FAVORIT UNTUK SETIAP PRODUK DI HALAMAN INI
        fav_row = []
        for p in current:
            kode = p.get('kode', '')
            is_fav = is_user_favorit(query.from_user.id, kode)
            fav_icon = "✅️" if is_fav else "☑️"
            fav_row.append(
                InlineKeyboardButton(
                    fav_icon,
                    callback_data=f"favorit_toggle_{kode}"
                )
            )
        if fav_row:
            keyboard_buttons.append(fav_row)

        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("‹ Sebelumnya", callback_data="prev_page"))
        if end_idx < total:
            nav.append(InlineKeyboardButton("Selanjutnya ›", callback_data="next_page"))
        if nav:
            keyboard_buttons.append(nav)

        keyboard_buttons.append([InlineKeyboardButton("‹  Pilih Provider", callback_data=f"cat_{kategori}")])
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard_buttons)
        )
    except Exception as e:
        print(f"❌ Error di show_product_page: {e}")

async def prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['page'] = max(0, context.user_data.get('page', 0) - 1)
    await show_product_page(update, context)

async def next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    products = context.user_data.get('current_products', [])
    max_page = (len(products) + 4) // 5 - 1
    context.user_data['page'] = min(max_page, context.user_data.get('page', 0) + 1)
    await show_product_page(update, context)

# ==================== TOGGLE FAVORIT ====================
async def favorit_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Toggle favorit produk untuk user (tambah/hapus dari favorit)
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id
        product_code = query.data.replace("favorit_toggle_", "")

        if is_user_favorit(user_id, product_code):
            remove_user_favorit(user_id, product_code)
            status = "dihapus dari"
            icon = "☑️"
        else:
            add_user_favorit(user_id, product_code)
            status = "ditambahkan ke"
            icon = "✅️"

        # Ambil nama produk
        products = load_admin_products()
        product_name = products.get(product_code, {}).get("nama", product_code)

        await query.answer(f"✅ {product_name} {status} favorit!", show_alert=True)

        # Refresh halaman produk
        await show_product_page(update, context)

    except Exception as e:
        print(f"❌ Error di favorit_toggle: {e}")

# ==================== TRANSAKSI PREPAID ====================
async def buy_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        data = query.data.replace("buy_", "")
        parts = data.split("_", 1)
        if len(parts) < 2:
            await query.edit_message_text("❌ Data produk tidak valid.")
            return

        product_code = parts[0]
        product_price = int(parts[1])

        products = context.user_data.get('current_products', [])
        product_name = "Produk"
        for p in products:
            if p.get('kode') == product_code:
                product_name = p.get('nama', 'Produk')
                break

        context.user_data['product_code'] = product_code
        context.user_data['product_name'] = product_name
        context.user_data['product_price'] = product_price

        kategori = context.user_data.get('selected_category', 'pulsa')

        if kategori == "pln":
            instruksi = "Silakan masukkan ID Pelanggan PLN Anda:"
        elif kategori == "game":
            instruksi = "Silakan masukkan User ID / Game ID Anda:"
        else:
            instruksi = "Silakan masukkan Nomor Tujuan / HP Anda:"

        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🛒 PRODUK BERHASIL DIPILH\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🛍️ {product_name}\n"
            f"💳 Rp {product_price:,.0f}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{instruksi}\n\n"
        )
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌  Batalkan", callback_data="cancel")]]),
            parse_mode=None
        )
        return WAITING_NUMBER
    except Exception as e:
        print(f"❌ Error di buy_product: {e}")
        return ConversationHandler.END

async def confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id
        user_name = query.from_user.full_name or "Unknown"

        product_code = context.user_data.get('product_code')
        product_name = context.user_data.get('product_name', 'Produk')
        product_price = context.user_data.get('product_price', 0)
        customer_number = context.user_data.get('customer_number', '')

        if not product_code or not customer_number:
            await query.edit_message_text("❌ Data transaksi tidak valid. Silakan mulai dari awal.")
            context.user_data.clear()
            return ConversationHandler.END

        try:
            await query.edit_message_text("⏳ Transaksi Sedang Diproses....")
        except Exception as e:
            print(f"⚠️ Gagal edit pesan: {e}")
            await context.bot.send_message(
                chat_id=user_id,
                text="⏳ Transaksi Sedang Diproses...."
            )

        # ~ CEK SALDO USER
        if get_balance(user_id) < product_price:
            error_msg = "Saldo akun tidak mencukupi"
            save_log(user_id, product_name, product_price, customer_number, "Gagal", error_msg, user_name)

            # ~ KIRIM LOG GAGAL KE CHANNEL
            log_text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"❌ TRANSAKSI GAGAL\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Nama    : {user_name}\n"
                f" ❐ User ID : {user_id}\n"
                f" ❐ Produk  : {product_name}\n"
                f" ❐ Tujuan  : {sensor_nomor(customer_number)}\n"
                f" ❐ Harga   : Rp {product_price:,.0f}\n"
                f" ❐ Alasan  : {error_msg}\n"
                f" ❐ Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await kirim_log_channel(context.bot, log_text)

            text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"❌ TRANSAKSI GAGAL\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Produk : {product_name}\n"
                f" ❐ Harga  : Rp {product_price:,.0f}\n"
                f" ❐ Saldo  : Rp {get_balance(user_id):,.0f}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"⚠️ {error_msg}\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕  Topup Saldo", callback_data="deposit_menu")],
                    [InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]
                ]),
                parse_mode=None
            )
            context.user_data.clear()
            return ConversationHandler.END

        # ~ CEK SALDO DIGIFLAZZ
        saldo_digi = cek_saldo_digiflazz()
        if saldo_digi["success"] and saldo_digi["balance"] < product_price:
            error_msg = "Saldo Digiflazz tidak mencukupi"
            save_log(user_id, product_name, product_price, customer_number, "Gagal", error_msg, user_name)

            # ~ KIRIM LOG GAGAL KE CHANNEL
            log_text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"❌ TRANSAKSI GAGAL\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Nama    : {user_name}\n"
                f" ❐ User ID : {user_id}\n"
                f" ❐ Produk  : {product_name}\n"
                f" ❐ Tujuan  : {sensor_nomor(customer_number)}\n"
                f" ❐ Harga   : Rp {product_price:,.0f}\n"
                f" ❐ Alasan  : {error_msg}\n"
                f" ❐ Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await kirim_log_channel(context.bot, log_text)

            for admin_id in ADMIN_IDS:
                try:
                    await context.bot.send_message(
                        chat_id=admin_id,
                        text=(
                            f"━━━━━━━━━━━━━━━━━━━━━\n"
                            f"⚠️ ALERT: SALDO DIGIFLAZZ HABIS\n"
                            f"━━━━━━━━━━━━━━━━━━━━━\n"
                            f" ❐ User     : {user_name}\n"
                            f" ❐ User ID  : {user_id}\n"
                            f" ❐ Produk   : {product_name}\n"
                            f" ❐ Dibutuhkan: Rp {product_price:,.0f}\n"
                            f" ❐ Saldo H2H: Rp {saldo_digi.get('balance', 0):,.0f}\n"
                            f"━━━━━━━━━━━━━━━━━━━━━\n"
                            f"Segera isi ulang saldo Digiflazz!"
                        ),
                        parse_mode=None
                    )
                except:
                    pass

            text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"❌ TRANSAKSI GAGAL\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Produk : {product_name}\n"
                f" ❐ Harga  : Rp {product_price:,.0f}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"⚠️ {error_msg}\n"
                f"✅ Hubungi Admin Segera...\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]]),
                parse_mode=None
            )
            context.user_data.clear()
            return ConversationHandler.END

        # ~ PROSES TRANSAKSI KE DIGIFLAZZ
        await query.edit_message_text("⏳  Sedang memproses transaksi Anda ke provider, mohon tunggu...", parse_mode=None)

        ref_id = f"TRX_{int(time.time())}_{user_id}"
        result = topup(product_code, customer_number, ref_id)

        # ~ JIKA STATUS SUKSES
        if result.get("data", {}).get("status") == "Sukses":
            deduct_balance(user_id, product_price)
            new_balance = get_balance(user_id)

            # ~ SAVE LOG DENGAN NAMA USER
            logs = load_logs()
            uid = str(user_id)
            if uid not in logs:
                logs[uid] = []
            logs[uid].append({
                "waktu": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "nama": user_name,
                "produk": product_name,
                "harga": product_price,
                "tujuan": customer_number,
                "status": "Sukses",
                "error": "",
                "ref_id": ref_id
            })
            logs[uid] = logs[uid][-20:]
            with open(LOG_TRX_FILE, 'w') as f:
                json.dump(logs, f, indent=2)

            text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"✅ TRANSAKSI BERHASIL\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Produk  : {product_name}\n"
                f" ❐ Tujuan  : {customer_number}\n"
                f" ❐ Nominal : Rp {product_price:,.0f}\n"
                f" ❐ Sisa    : Rp {new_balance:,.0f}\n"
                f" ❐ Ref ID  : {ref_id}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"🥳 Terimakasih sudah order\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]]),
                parse_mode=None
            )

            log_text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"✅ TRANSAKSI BERHASIL\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Nama    : {user_name}\n"
                f" ❐ User ID : {user_id}\n"
                f" ❐ Produk  : {product_name}\n"
                f" ❐ Tujuan  : {sensor_nomor(customer_number)}\n"
                f" ❐ harga   : Rp {product_price:,.0f}\n"
                f" ❐ Ref ID  : {ref_id}\n"
                f" ❐ Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await kirim_log_channel(context.bot, log_text)

            context.user_data.clear()
            return ConversationHandler.END

        # ~ JIKA STATUS PENDING
        elif result.get("data", {}).get("status") == "Pending":
            # ~ SAVE LOG PENDING
            logs = load_logs()
            uid = str(user_id)
            if uid not in logs:
                logs[uid] = []
            logs[uid].append({
                "waktu": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "nama": user_name,
                "produk": product_name,
                "harga": product_price,
                "tujuan": customer_number,
                "status": "Pending",
                "error": "",
                "ref_id": ref_id
            })
            logs[uid] = logs[uid][-20:]
            with open(LOG_TRX_FILE, 'w') as f:
                json.dump(logs, f, indent=2)

            # ~ KIRIM PESAN PENDING
            pending_text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏳ TRANSAKSI PENDING\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Produk : {product_name}\n"
                f" ❐ Tujuan : {customer_number}\n"
                f" ❐ Ref ID : {ref_id}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"🔄 Sedang memproses...\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await query.edit_message_text(
                pending_text,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]]),
                parse_mode=None
            )

            # ~ CEK STATUS SETIAP 5 DETIK, MAKS 20 KALI (100 DETIK)
            for attempt in range(20):
                await asyncio.sleep(5)

                status_result = cek_status_transaksi(ref_id)
                status = status_result.get("data", {}).get("status")

                if status == "Sukses":
                    # ~ TRANSAKSI BERHASIL! POTONG SALDO
                    deduct_balance(user_id, product_price)
                    new_balance = get_balance(user_id)

                    # ~ UPDATE LOG
                    logs = load_logs()
                    uid = str(user_id)
                    if uid in logs:
                        for log in logs[uid]:
                            if log.get("ref_id") == ref_id:
                                log["status"] = "Sukses"
                                log["error"] = ""
                                break
                        with open(LOG_TRX_FILE, 'w') as f:
                            json.dump(logs, f, indent=2)

                    # ~ KIRIM PESAN SUKSES
                    success_text = (
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f"✅  TRANSAKSI BERHASIL\n"
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f" ❐ Produk  : {product_name}\n"
                        f" ❐ Tujuan  : {customer_number}\n"
                        f" ❐ Nominal : Rp {product_price:,.0f}\n"
                        f" ❐ Sisa    : Rp {new_balance:,.0f}\n"
                        f" ❐ Ref ID  : {ref_id}\n"
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f"🥳 Terimakasih sudah order\n"
                        f"━━━━━━━━━━━━━━━━━━━━━"
                    )
                    await context.bot.send_message(
                        chat_id=user_id,
                        text=success_text,
                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]]),
                        parse_mode=None
                    )

                    # ~ LOG KE CHANNEL
                    log_text = (
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f"✅ TRANSAKSI BERHASIL\n"
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f" ❐ Nama    : {user_name}\n"
                        f" ❐ User ID : {user_id}\n"
                        f" ❐ Produk  : {product_name}\n"
                        f" ❐ Tujuan  : {sensor_nomor(customer_number)}\n"
                        f" ❐ Nominal : Rp {product_price:,.0f}\n"
                        f" ❐ Ref ID  : {ref_id}\n"
                        f" ❐ Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                        f"━━━━━━━━━━━━━━━━━━━━━"
                    )
                    await kirim_log_channel(context.bot, log_text)

                    context.user_data.clear()
                    return ConversationHandler.END

                elif status == "Gagal":
                    # ~ TRANSAKSI GAGAL, SALDO TIDAK DIPOTONG
                    error_msg = status_result.get("data", {}).get("message", "Transaksi gagal")

                    # ~ UPDATE LOG
                    logs = load_logs()
                    uid = str(user_id)
                    if uid in logs:
                        for log in logs[uid]:
                            if log.get("ref_id") == ref_id:
                                log["status"] = "Gagal"
                                log["error"] = error_msg
                                break
                        with open(LOG_TRX_FILE, 'w') as f:
                            json.dump(logs, f, indent=2)

                    # ~ KIRIM LOG GAGAL KE CHANNEL
                    log_text = (
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f"❌ TRANSAKSI GAGAL\n"
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f" ❐ Nama    : {user_name}\n"
                        f" ❐ User ID : {user_id}\n"
                        f" ❐ Produk  : {product_name}\n"
                        f" ❐ Tujuan  : {sensor_nomor(customer_number)}\n"
                        f" ❐ Harga   : Rp {product_price:,.0f}\n"
                        f" ❐ Alasan  : {error_msg}\n"
                        f" ❐ Ref ID  : {ref_id}\n"
                        f" ❐ Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                        f"━━━━━━━━━━━━━━━━━━━━━"
                    )
                    await kirim_log_channel(context.bot, log_text)

                    # ~ KIRIM PESAN GAGAL
                    failed_text = (
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f"❌  TRANSAKSI GAGAL\n"
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f" ❐ Produk : {product_name}\n"
                        f" ❐ Tujuan : {customer_number}\n"
                        f" ❐ Ref ID : {ref_id}\n"
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f"⚠️ {error_msg}\n"
                        f"Saldo Anda TIDAK terpotong.\n"
                        f"━━━━━━━━━━━━━━━━━━━━━"
                    )
                    await context.bot.send_message(
                        chat_id=user_id,
                        text=failed_text,
                        reply_markup=InlineKeyboardMarkup([
                            [InlineKeyboardButton("🔄  Coba Lagi", callback_data=f"cat_{context.user_data.get('selected_category', 'pulsa')}")],
                            [InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]
                        ]),
                        parse_mode=None
                    )

                    context.user_data.clear()
                    return ConversationHandler.END

            # ~ JIKA SETELAH 20 KALI CEK MASIH PENDING
            timeout_text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏳ TRANSAKSI MASIH PENDING\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Ref ID : {ref_id}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"Transaksi masih diproses oleh provider.\n"
                f"Silakan cek status secara berkala.\n"
                f"Saldo akan terpotong jika sukses.\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await context.bot.send_message(
                chat_id=user_id,
                text=timeout_text,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]]),
                parse_mode=None
            )

            context.user_data.clear()
            return ConversationHandler.END

        # ~ JIKA STATUS ERROR / GAGAL (LANGSUNG)
        else:
            error_msg = result.get("data", {}).get("message", "Unknown error")
            rc = result.get("data", {}).get("rc", "")

            logs = load_logs()
            uid = str(user_id)
            if uid not in logs:
                logs[uid] = []
            logs[uid].append({
                "waktu": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "nama": user_name,
                "produk": product_name,
                "harga": product_price,
                "tujuan": customer_number,
                "status": "Gagal",
                "error": f"{error_msg} (rc: {rc})",
                "ref_id": ref_id
            })
            logs[uid] = logs[uid][-20:]
            with open(LOG_TRX_FILE, 'w') as f:
                json.dump(logs, f, indent=2)

            # ~ KIRIM LOG GAGAL KE CHANNEL
            log_text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"❌ TRANSAKSI GAGAL\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Nama    : {user_name}\n"
                f" ❐ User ID : {user_id}\n"
                f" ❐ Produk  : {product_name}\n"
                f" ❐ Tujuan  : {sensor_nomor(customer_number)}\n"
                f" ❐ Harga   : Rp {product_price:,.0f}\n"
                f" ❐ Alasan  : {error_msg} (rc: {rc})\n"
                f" ❐ Waktu   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await kirim_log_channel(context.bot, log_text)

            text = (
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"❌ TRANSAKSI GAGAL\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Produk : {product_name}\n"
                f" ❐ Tujuan : {customer_number}\n"
                f" ❐ Harga  : Rp {product_price:,.0f}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"⚠️ {error_msg}\n"
                f"📋 Kode : {rc if rc else '-'}\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"Saldo Anda TIDAK terpotong.\n"
                f"Silakan coba lagi.\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄  Coba Lagi", callback_data=f"cat_{context.user_data.get('selected_category', 'pulsa')}")],
                    [InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]
                ]),
                parse_mode=None
            )

        context.user_data.clear()
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di confirm: {e}")
        context.user_data.clear()
        return ConversationHandler.END

async def cancel_direct(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        text = (
            f"{LINE_BOLD}\n"
            f"❌  DIBATALKAN\n"
            f"{LINE_BOLD}\n\n"
            f"Transaksi telah dibatalkan."
        )
        await query.edit_message_text(text, parse_mode=None)
        context.user_data.clear()
        return ConversationHandler.END
    except Exception as e:
        print(f"❌ Error di cancel_direct: {e}")
        context.user_data.clear()
        return ConversationHandler.END

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        text = (
            f"{LINE_BOLD}\n"
            f"❌  DIBATALKAN\n"
            f"{LINE_BOLD}\n\n"
            f"Transaksi telah dibatalkan."
        )
        await query.edit_message_text(text, parse_mode=None)
        context.user_data.clear()
        return ConversationHandler.END
    except Exception as e:
        print(f"❌ Error di cancel: {e}")
        context.user_data.clear()
        return ConversationHandler.END

async def buy_direct(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        raw_data = query.data.replace("buy_direct_", "")

        if "|" in raw_data:
            product_code = raw_data.split("|")[0]
        elif "_" in raw_data:
            product_code = raw_data.split("_")[0]
        else:
            product_code = raw_data

        product_code = product_code.strip()

        products = load_admin_products()
        real_key = next((k for k in products.keys() if k.lower() == product_code.lower()), None)

        if not real_key:
            await query.edit_message_text("❌ Produk tidak ditemukan di database admin.")
            return ConversationHandler.END

        context.user_data['product_code'] = real_key
        context.user_data['selected_product'] = real_key

        product_info = products[real_key]
        product_name = product_info.get('nama', real_key)
        product_price = product_info.get('harga_jual', 0)
        kategori = product_info.get('kategori', 'pulsa')

        if kategori == "pln":
            instruksi = "Silakan masukkan ID Pelanggan PLN Anda:"
        elif kategori == "game":
            instruksi = "Silakan masukkan User ID / Game ID Anda:"
        else:
            instruksi = "Silakan masukkan Nomor Tujuan / HP Anda:"

        text = (
            f"{LINE_BOLD}\n"
            f"🛒  PRODUK DIPILIH\n"
            f"{LINE_BOLD}\n\n"
            f"📦 {product_name}\n"
            f"💰 Rp {product_price:,.0f}\n\n"
            f"{instruksi}\n\n"
        )
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌  Batalkan", callback_data="cancel_direct")]]),
            parse_mode=None
        )

        return WAITING_NUMBER

    except Exception as e:
        print(f"❌ Error di buy_direct: {e}")
        return ConversationHandler.END

async def handle_number(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_number = update.message.text.strip()

    if user_number.upper() == "BATAL":
        await update.message.reply_text("❌ Pesanan dibatalkan.")
        return ConversationHandler.END

    code = context.user_data.get('selected_product') or context.user_data.get('product_code')

    if not code:
        await update.message.reply_text("❌ Data transaksi tidak valid. Silakan mulai dari awal.")
        return ConversationHandler.END

    products = load_admin_products()
    real_key = next((k for k in products.keys() if k.lower() == str(code).lower()), None)

    if not real_key:
        await update.message.reply_text("❌ Produk tidak ditemukan di database admin.")
        return ConversationHandler.END

    product_info = products[real_key]

    context.user_data['customer_number'] = user_number
    context.user_data['product_name'] = product_info.get('nama')
    context.user_data['product_price'] = product_info.get('harga_jual')

    keyboard = [
        [
            InlineKeyboardButton("✅  Ya, Lanjut", callback_data="confirm"),
            InlineKeyboardButton("❌  Batal", callback_data="cancel_direct")
        ]
    ]

    nama_produk = product_info.get('nama', real_key)
    harga_jual = product_info.get('harga_jual', 0)

    text = (
        f"{LINE_BOLD}\n"
        f"📋 KONFIRMASI TRANSAKSI\n"
        f"{LINE_BOLD}\n\n"
        f"🛍️ Produk : {nama_produk}\n"
        f"📲 Tujuan : {user_number}\n"
        f"💰 Total  : Rp {harga_jual:,.0f}\n"
        f"{LINE_BOLD}\n\n"
        f"Apakah data transaksi di atas sudah benar?"
    )
    await update.message.reply_text(
        text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=None
    )

    return WAITING_CONFIRM

# ==================== OPSI TAMBAH PRODUK ====================
async def admin_add_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menu opsi tambah produk
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        text = (
            f"╔══════════════════════════╗\n"
            f"║             ️ 𝗢𝗣𝗦𝗜 𝗧𝗔𝗠𝗕𝗔𝗛 𝗣𝗥𝗢𝗗𝗨𝗞             ║\n"
            f"╚══════════════════════════╝\n\n"
            f" 🧩 List Produk Via API\n"
            f"    → Lihat & pilih produk dari Digiflazz\n\n"
            f" 🧩 Tambah Manual\n"
            f"    → Masukkan SKU produk secara manual\n\n"
            f" 🧩 Tambah All\n"
            f"    → Tambahkan SEMUA produk dari Digiflazz\n\n"
            f" 🧩 Tambah + Broadcast\n"
            f"    → Tambah produk & kirim notifikasi ke user\n\n"
            f" 🧩 Tambah Pascabayar\n"
            f"    → Tambah produk tagihan (postpaid)\n"
            f"────────────────────────────"
        )

        keyboard = [
            [InlineKeyboardButton("List Produk Via API", callback_data="admin_list_digiflazz")],
            [InlineKeyboardButton("Tambah Manual", callback_data="admin_add"),
            InlineKeyboardButton("Tambah All", callback_data="admin_add_all_category")],
            [InlineKeyboardButton("Tambah + Broadcast", callback_data="admin_add_broadcast")],
            [InlineKeyboardButton("Tambah Pascabayar", callback_data="admin_add_postpaid")],
            [InlineKeyboardButton("⬅️ Kembali ke Admin Panel", callback_data="admin_panel")],
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

    except Exception as e:
        print(f"❌ Error di admin_add_options: {e}")

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        # ===== INFO DIGIFLAZZ =====
        config = load_config()
        digi_username = config.get("digiflazz", {}).get("username", "Tidak diisi")
        digi_api_key = config.get("digiflazz", {}).get("api_key", "")
        digi_api_masked = digi_api_key[:10] + "..." + digi_api_key[-5:] if len(digi_api_key) > 15 else "Tidak diisi"

        saldo_result = cek_saldo_digiflazz()
        if saldo_result.get("success"):
            saldo_text = f"Rp {saldo_result['balance']:,.0f}"
        else:
            saldo_text = f"⚠️ {saldo_result.get('error', 'Gagal cek saldo')[:30]}"

        # ===== INFO PAYMENT GATEWAY (PAKASIR) =====
        pakasir_config = load_pakasir_config() if PAKASIR_AVAILABLE else {}
        pakasir_api_key = pakasir_config.get("api_key", "") if PAKASIR_AVAILABLE else ""
        pakasir_api_masked = pakasir_api_key[:10] + "..." + pakasir_api_key[-5:] if len(pakasir_api_key) > 15 else "Tidak diisi"
        pakasir_merchant = pakasir_config.get("merchant_id", "Tidak diisi") if PAKASIR_AVAILABLE else "❌ Tidak tersedia"
        pakasir_status = "Aktif" if PAKASIR_AVAILABLE and pakasir_api_key else "Tidak aktif"

        # ===== TOTAL PRODUK =====
        total_produk = len(load_admin_products())

        # ===== KEUANGAN ADMIN =====
        income_today = get_admin_today_income()
        income_month = get_admin_month_income()
        income_total = get_admin_total_income()

        text = (
            f"╔════════════════════════════╗\n"
            f"║                   𝗔𝗞𝗦𝗘𝗦 𝗣𝗔𝗡𝗘𝗟 𝗔𝗗𝗠𝗜𝗡                  ║\n"
            f"╚════════════════════════════╝\n\n"
            f"┌─🌐 𝗜𝗡𝗙𝗢 𝗗𝗜𝗚𝗜𝗙𝗟𝗔𝗭𝗭 𝗛2𝗛\n"
            f"│  ❐ Username : {digi_username}\n"
            f"│  ❐ API Key  : {digi_api_masked}\n"
            f"│  ❐ Saldo    : {saldo_text}\n"
            f"├────────────────────────────\n"
            f"├─💳 𝗣𝗔𝗬𝗠𝗘𝗡𝗧 𝗚𝗔𝗧𝗘𝗪𝗔𝗬\n"
            f"│  ❐ Merchant : {pakasir_merchant}\n"
            f"│  ❐ API Key  : {pakasir_api_masked}\n"
            f"│  ❐ Status   : {pakasir_status}\n"
            f"├────────────────────────────\n"
            f"├─📚 𝗞𝗘𝗨𝗔𝗡𝗚𝗔𝗡 𝗔𝗗𝗠𝗜𝗡\n"
            f"│  ❐ Hari Ini   : Rp {income_today:,.0f}\n"
            f"│  ❐ Bulan Ini  : Rp {income_month:,.0f}\n"
            f"│  ❐ Total      : Rp {income_total:,.0f}\n"
            f"└────────────────────────────\n\n"
            f"📂 Pilih menu manajemen di bawah ini:"
        )

        keyboard = [
            [InlineKeyboardButton("Kelola Produk", callback_data="admin_add_options")],
            [InlineKeyboardButton("Hapus Produk", callback_data="admin_delete"),
             InlineKeyboardButton("Daftar Produk", callback_data="admin_list")],
            [InlineKeyboardButton("Broadcast Pesan", callback_data="admin_broadcast")],
            [InlineKeyboardButton("User Management", callback_data="admin_user_management")],
            [InlineKeyboardButton("Edit Prdouk", callback_data="admin_edit_product")],
            [InlineKeyboardButton("🔄 Refresh Data", callback_data="refresh_saldo"),
             InlineKeyboardButton("⬅️ Menu Utama", callback_data="menu")],
        ]

        # TAMBAHKAN TRY-EXCEPT INI
        try:
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
        except BadRequest as e:
            if "Message is not modified" in str(e):
                print("ℹ️ Pesan tidak berubah, skip edit")
                return
            else:
                raise

    except Exception as e:
        print(f"❌ Error di admin_panel: {e}")

async def refresh_saldo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Refresh tampilan admin panel (untuk update saldo & pendapatan)
    """
    try:
        query = update.callback_query
        if not query:
            return

        await query.answer("🔄 Sedang update data...", show_alert=False)

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        # Panggil ulang admin_panel
        await admin_panel(update, context)

    except Exception as e:
        print(f"❌ Error di refresh_saldo: {e}")

# ==================== ADMIN TAMBAH PRODUK PREPAID ====================
async def admin_add_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        text = (
            f"{LINE_BOLD}\n"
            f"📝  TAMBAH PRODUK PREPAID\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan kode SKU produk dari Digiflazz.\n"
            f"Contoh: ax10, byu10, pln20\n\n"
            f"Ketik BATAL untuk membatalkan."
        )
        await query.edit_message_text(text, parse_mode=None)
        return WAITING_ADD_CODE
    except Exception as e:
        print(f"❌ Error di admin_add_menu: {e}")
        return ConversationHandler.END

async def handle_add_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        product_code = update.message.text.strip()

        if product_code.upper() == "BATAL":
            await update.message.reply_text("❌ Proses penambahan dibatalkan.", parse_mode=None)
            context.user_data.clear()
            return ConversationHandler.END

        await update.message.reply_text(f"🔍 Mengecek kode SKU {product_code} di server Digiflazz...", parse_mode=None)

        product = get_product_from_api(product_code)

        if not product:
            text = (
                f"{LINE_BOLD}\n"
                f"❌  KODE SKU TIDAK DITEMUKAN\n"
                f"{LINE_BOLD}\n\n"
                f"Pastikan kode SKU \"{product_code}\" sesuai dengan\n"
                f"price list Digiflazz Anda."
            )
            await update.message.reply_text(text, parse_mode=None)
            return WAITING_ADD_CODE

        context.user_data['temp_product'] = {
            "kode": product_code,
            "nama": product.get("product_name"),
            "harga_modal": product.get("price", 0),
            "provider": product.get("brand", "Unknown"),
            "kategori": product.get("category", "").lower()
        }

        text = (
            f"{LINE_BOLD}\n"
            f"✅  PRODUK DITEMUKAN\n"
            f"{LINE_BOLD}\n\n"
            f"📦 Nama     : {product.get('product_name')}\n"
            f"💰 Modal    : Rp {product.get('price', 0):,.0f}\n"
            f"📂 Kategori : {product.get('category', 'Unknown')}\n\n"
            f"Kirim nominal KEUNTUNGAN (profit) yang diinginkan.\n"
            f"Contoh: 1500"
        )
        await update.message.reply_text(text, parse_mode=None)
        return WAITING_ADD_PROFIT
    except Exception as e:
        print(f"❌ Error di handle_add_code: {e}")
        return ConversationHandler.END

async def handle_add_profit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        profit_input = update.message.text.strip()

        if profit_input.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.", parse_mode=None)
            context.user_data.clear()
            return ConversationHandler.END

        try:
            keuntungan = int(profit_input)
            if keuntungan < 0:
                await update.message.reply_text("❌ Keuntungan tidak boleh bernilai negatif!", parse_mode=None)
                return WAITING_ADD_PROFIT
        except ValueError:
            await update.message.reply_text("❌ Input salah! Gunakan format angka saja.", parse_mode=None)
            return WAITING_ADD_PROFIT

        temp = context.user_data.get('temp_product', {})
        product_code = temp.get('kode')
        product_name = temp.get('nama')
        harga_modal = temp.get('harga_modal')
        provider = temp.get('provider', 'UNKNOWN')
        kategori = temp.get('kategori', 'pulsa')

        if "pulsa" in kategori:
            kategori_fix = "pulsa"
        elif "data" in kategori or "paket" in kategori:
            kategori_fix = "data"
        elif "pln" in kategori or "listrik" in kategori:
            kategori_fix = "pln"
        elif "game" in kategori:
            kategori_fix = "game"
        else:
            kategori_fix = "pulsa"

        products = load_admin_products()
        products[product_code] = {
            "kode": product_code,
            "nama": product_name,
            "harga_modal": harga_modal,
            "keuntungan": keuntungan,
            "harga_jual": harga_modal + keuntungan,
            "kategori": kategori_fix,
            "provider": provider.upper(),
            "status": "aktif",
            "added_at": datetime.now().isoformat()
        }
        save_admin_products(products)

        # ~ HAPUS CACHE
        if os.path.exists(CACHE_FILE):
            os.remove(CACHE_FILE)
            print("🗑️ Cache dihapus setelah tambah produk")

        text = (
            f"{LINE_BOLD}\n"
            f"✅  PRODUK BERHASIL DISIMPAN\n"
            f"{LINE_BOLD}\n\n"
            f"📦 Nama       : {product_name}\n"
            f"💰 Harga Jual : Rp {harga_modal + keuntungan:,.0f}\n"
            f"📈 Profit     : Rp {keuntungan:,.0f}\n"
            f"📂 Grup       : {kategori_fix.upper()} · {provider.upper()}"
        )
        keyboard = [
            [InlineKeyboardButton("➕  Tambah Lagi", callback_data="admin_add")],
            [InlineKeyboardButton("‹  Admin Panel", callback_data="admin_panel")]
        ]
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        context.user_data.clear()
        return ConversationHandler.END
    except Exception as e:
        print(f"❌ Error di handle_add_profit: {e}")
        context.user_data.clear()
        return ConversationHandler.END


async def handle_product_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle pilihan group saat tambah produk"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        group_name = query.data.replace("prod_group_", "")
        await save_product_with_group(update, context, group_name)

    except Exception as e:
        print(f"❌ Error di handle_product_group: {e}")

async def handle_product_group_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Prompt buat group baru saat tambah produk"""
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        text = (
            f"➕ 𝗕𝗨𝗔𝗧 𝗚𝗥𝗢𝗨𝗣 𝗕𝗔𝗥𝗨\n"
            f"{LINE_BOLD}\n\n"
            f"Masukkan nama group baru untuk produk ini.\n"
            f"Contoh: COMBO SAKTI, FLASH, KETENGAN\n\n"
            f"Ketik BATAL untuk membatalkan."
        )

        await query.edit_message_text(text)
        return WAITING_GROUP_NAME

    except Exception as e:
        print(f"❌ Error di handle_product_group_new: {e}")
        return ConversationHandler.END

async def handle_group_name_for_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle input group baru saat tambah produk"""
    try:
        group_name = update.message.text.strip()

        if group_name.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.")
            context.user_data.clear()
            return ConversationHandler.END

        if not group_name:
            await update.message.reply_text("❌ Nama group tidak boleh kosong!")
            return WAITING_GROUP_NAME

        # Tambahkan group baru
        add_group(group_name)

        # Simpan produk dengan group baru
        await save_product_with_group(update, context, group_name.upper())

    except Exception as e:
        print(f"❌ Error di handle_group_name_for_product: {e}")
        return ConversationHandler.END

async def save_product_with_group(update, context, group_name):
    """Fungsi helper untuk menyimpan produk dengan group"""
    try:
        temp = context.user_data.get('temp_product', {})
        product_code = temp.get('kode')
        product_name = temp.get('nama')
        harga_modal = temp.get('harga_modal')
        keuntungan = temp.get('keuntungan')
        provider = temp.get('provider', 'UNKNOWN')
        kategori = temp.get('kategori', 'pulsa')

        if not product_code:
            await update.message.reply_text("❌ Data produk hilang. Silakan tambah ulang.")
            context.user_data.clear()
            return ConversationHandler.END

        # ~ SIMPAN PRODUK DENGAN GROUP
        products = load_admin_products()
        products[product_code] = {
            "kode": product_code,
            "nama": product_name,
            "group": group_name.upper(),
            "harga_modal": harga_modal,
            "keuntungan": keuntungan,
            "harga_jual": harga_modal + keuntungan,
            "kategori": kategori,
            "provider": provider.upper(),
            "status": "aktif",
            "added_at": datetime.now().isoformat()
        }
        save_admin_products(products)

        # ~ HAPUS CACHE
        if os.path.exists(CACHE_FILE):
            os.remove(CACHE_FILE)
            print("🗑️ Cache dihapus setelah tambah produk")

        text = (
            f"✅ 𝗣𝗥𝗢𝗗𝗨𝗞 𝗕𝗘𝗥𝗛𝗔𝗦𝗜𝗟 𝗗𝗜𝗧𝗔𝗠𝗕𝗔𝗛𝗞𝗔𝗡\n"
            f"{LINE_BOLD}\n\n"
            f"📦 Produk    : {product_name}\n"
            f"📂 Group     : {group_name.upper()}\n"
            f"💰 Harga Jual: Rp {harga_modal + keuntungan:,.0f}\n"
            f"📈 Profit    : Rp {keuntungan:,.0f}\n"
            f"📂 Kategori  : {kategori.upper()}"
        )

        keyboard = [
            [InlineKeyboardButton("➕ Tambah Lagi", callback_data="admin_add")],
            [InlineKeyboardButton("📂 Kelola Group", callback_data="admin_manage_groups")],
            [InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel")]
        ]

        # Cek apakah update dari callback atau message
        if hasattr(update, 'callback_query') and update.callback_query:
            await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        else:
            await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))

        context.user_data.clear()
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di save_product_with_group: {e}")
        context.user_data.clear()
        return ConversationHandler.END

# ==================== ADMIN TAMBAH POSTPAID ====================
async def admin_add_postpaid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        text = (
            f"{LINE_BOLD}\n"
            f"📝  TAMBAH PRODUK POSTPAID\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan kode SKU produk postpaid dari Digiflazz.\n"
            f"Contoh: pln (PLN Bulanan), pdam, bpjs, dll.\n\n"
            f"ℹ️ Produk postpaid akan muncul di menu terpisah.\n"
            f"Ketik BATAL untuk membatalkan."
        )
        await query.edit_message_text(text, parse_mode=None)
        return WAITING_ADD_POSTPAID_CODE
    except Exception as e:
        print(f"❌ Error di admin_add_postpaid: {e}")
        return ConversationHandler.END

async def handle_add_postpaid_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        product_code = update.message.text.strip()

        if product_code.upper() == "BATAL":
            await update.message.reply_text("❌ Proses penambahan dibatalkan.", parse_mode=None)
            context.user_data.clear()
            return ConversationHandler.END

        await update.message.reply_text(f"🔍 Mengecek kode SKU Postpaid {product_code} di server Digiflazz...", parse_mode=None)

        product = get_postpaid_product(product_code)

        if not product:
            text = (
                f"{LINE_BOLD}\n"
                f"❌  KODE SKU TIDAK DITEMUKAN\n"
                f"{LINE_BOLD}\n\n"
                f"Pastikan kode SKU \"{product_code}\" sesuai dengan\n"
                f"price list postpaid Digiflazz."
            )
            await update.message.reply_text(text, parse_mode=None)
            return WAITING_ADD_POSTPAID_CODE

        context.user_data['temp_postpaid'] = {
            "kode": product_code,
            "nama": product.get("product_name"),
            "provider": product.get("brand", "PLN"),
            "kategori": "postpaid"
        }

        text = (
            f"{LINE_BOLD}\n"
            f"✅  PRODUK POSTPAID DITEMUKAN\n"
            f"{LINE_BOLD}\n\n"
            f"📦 Nama     : {product.get('product_name')}\n"
            f"🏷️ Provider : {product.get('brand', 'PLN')}\n\n"
            f"Kirim nominal KEUNTUNGAN (profit) yang diinginkan.\n"
            f"Contoh: 1500 (akan ditambahkan ke biaya admin)"
        )
        await update.message.reply_text(text, parse_mode=None)
        return WAITING_ADD_POSTPAID_PROFIT
    except Exception as e:
        print(f"❌ Error di handle_add_postpaid_code: {e}")
        return ConversationHandler.END

async def handle_add_postpaid_profit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        profit_input = update.message.text.strip()

        if profit_input.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.", parse_mode=None)
            context.user_data.clear()
            return ConversationHandler.END

        try:
            keuntungan = int(profit_input)
            if keuntungan < 0:
                await update.message.reply_text("❌ Keuntungan tidak boleh bernilai negatif!", parse_mode=None)
                return WAITING_ADD_POSTPAID_PROFIT
        except ValueError:
            await update.message.reply_text("❌ Input salah! Gunakan format angka saja.", parse_mode=None)
            return WAITING_ADD_POSTPAID_PROFIT

        temp = context.user_data.get('temp_postpaid', {})
        product_code = temp.get('kode')
        product_name = temp.get('nama')
        provider = temp.get('provider', 'PLN')

        products = load_admin_products()
        products[product_code] = {
            "kode": product_code,
            "nama": product_name,
            "keuntungan": keuntungan,
            "kategori": "postpaid",
            "provider": provider.upper(),
            "status": "aktif",
            "type": "postpaid",
            "added_at": datetime.now().isoformat()
        }
        save_admin_products(products)

        text = (
            f"{LINE_BOLD}\n"
            f"✅  PRODUK POSTPAID DISIMPAN\n"
            f"{LINE_BOLD}\n\n"
            f"📦 Nama     : {product_name}\n"
            f"📈 Profit   : Rp {keuntungan:,.0f}\n"
            f"🏷️ Provider : {provider.upper()}\n\n"
            f"ℹ️ Produk muncul di menu Postpaid terpisah."
        )
        keyboard = [
            [InlineKeyboardButton("➕  Tambah Postpaid Lagi", callback_data="admin_add_postpaid")],
            [InlineKeyboardButton("‹  Admin Panel", callback_data="admin_panel")]
        ]
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        context.user_data.clear()
        return ConversationHandler.END
    except Exception as e:
        print(f"❌ Error di handle_add_postpaid_profit: {e}")
        context.user_data.clear()
        return ConversationHandler.END

# ==================== TAMBAH PRODUK + BROADCAST ====================
async def admin_add_broadcast_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            context.user_data.clear()
            return ConversationHandler.END

        context.user_data['broadcast_mode'] = True

        text = (
            f"{LINE_BOLD}\n"
            f"📢  TAMBAH PRODUK + BROADCAST\n"
            f"{LINE_BOLD}\n\n"
            f"Kirimkan kode SKU produk dari Digiflazz.\n"
            f"Contoh: ax10, byu10, pln20\n\n"
            f"ℹ️ Produk akan otomatis di-broadcast ke semua user.\n"
            f"Ketik BATAL untuk membatalkan."
        )
        await query.edit_message_text(text, parse_mode=None)
        return WAITING_ADD_BROADCAST_CODE
    except Exception as e:
        print(f"❌ Error di admin_add_broadcast_menu: {e}")
        return ConversationHandler.END

async def handle_add_broadcast_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        product_code = update.message.text.strip()

        if product_code.upper() == "BATAL":
            await update.message.reply_text("❌ Proses penambahan dibatalkan.", parse_mode=None)
            context.user_data.clear()
            return ConversationHandler.END

        await update.message.reply_text(f"🔍 Mengecek kode SKU {product_code} di server Digiflazz...", parse_mode=None)

        product = get_product_from_api(product_code)

        if not product:
            text = (
                f"{LINE_BOLD}\n"
                f"❌  KODE SKU TIDAK DITEMUKAN\n"
                f"{LINE_BOLD}\n\n"
                f"Pastikan kode SKU \"{product_code}\" sesuai dengan\n"
                f"price list Digiflazz Anda."
            )
            await update.message.reply_text(text, parse_mode=None)
            return WAITING_ADD_BROADCAST_CODE

        context.user_data['temp_product'] = {
            "kode": product_code,
            "nama": product.get("product_name"),
            "harga_modal": product.get("price", 0),
            "provider": product.get("brand", "Unknown"),
            "kategori": product.get("category", "").lower()
        }

        text = (
            f"{LINE_BOLD}\n"
            f"✅  PRODUK DITEMUKAN\n"
            f"{LINE_BOLD}\n\n"
            f"📦 Nama     : {product.get('product_name')}\n"
            f"💰 Modal    : Rp {product.get('price', 0):,.0f}\n"
            f"📂 Kategori : {product.get('category', 'Unknown')}\n\n"
            f"Kirim nominal KEUNTUNGAN (profit) yang diinginkan.\n"
            f"Contoh: 1500\n\n"
            f"ℹ️ Setelah ini, produk akan di-broadcast ke semua user."
        )
        await update.message.reply_text(text, parse_mode=None)
        return WAITING_ADD_BROADCAST_PROFIT
    except Exception as e:
        print(f"❌ Error di handle_add_broadcast_code: {e}")
        return ConversationHandler.END

async def handle_add_broadcast_profit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        profit_input = update.message.text.strip()

        if profit_input.upper() == "BATAL":
            await update.message.reply_text("❌ Dibatalkan.", parse_mode=None)
            context.user_data.clear()
            return ConversationHandler.END

        try:
            keuntungan = int(profit_input)
            if keuntungan < 0:
                await update.message.reply_text("❌ Keuntungan tidak boleh bernilai negatif!", parse_mode=None)
                return WAITING_ADD_BROADCAST_PROFIT
        except ValueError:
            await update.message.reply_text("❌ Input salah! Gunakan format angka saja.", parse_mode=None)
            return WAITING_ADD_BROADCAST_PROFIT

        temp = context.user_data.get('temp_product', {})
        product_code = temp.get('kode')
        product_name = temp.get('nama')
        harga_modal = temp.get('harga_modal')
        provider = temp.get('provider', 'UNKNOWN')
        kategori = temp.get('kategori', 'pulsa')

        if "pulsa" in kategori:
            kategori_fix = "pulsa"
        elif "data" in kategori or "paket" in kategori:
            kategori_fix = "data"
        elif "pln" in kategori or "listrik" in kategori:
            kategori_fix = "pln"
        elif "game" in kategori:
            kategori_fix = "game"
        else:
            kategori_fix = "pulsa"

        products = load_admin_products()
        products[product_code] = {
            "kode": product_code,
            "nama": product_name,
            "harga_modal": harga_modal,
            "keuntungan": keuntungan,
            "harga_jual": harga_modal + keuntungan,
            "kategori": kategori_fix,
            "provider": provider.upper(),
            "status": "aktif",
            "added_at": datetime.now().isoformat()
        }
        save_admin_products(products)

        broadcast_result = await broadcast_new_product(
            product_name,
            product_code,
            harga_modal + keuntungan,
            kategori_fix,
            context
        )

        text = (
            f"{LINE_BOLD}\n"
            f"✅  PRODUK DISIMPAN & DI-BROADCAST\n"
            f"{LINE_BOLD}\n\n"
            f"📦 Nama       : {product_name}\n"
            f"💰 Harga Jual : Rp {harga_modal + keuntungan:,.0f}\n"
            f"📈 Profit     : Rp {keuntungan:,.0f}\n"
            f"📂 Grup       : {kategori_fix.upper()} · {provider.upper()}\n\n"
            f"📢 Status Broadcast\n"
            f"   ✅ Berhasil : {broadcast_result['success']}\n"
            f"   ❌ Gagal    : {broadcast_result['failed']}"
        )
        keyboard = [
            [InlineKeyboardButton("➕  Tambah + Broadcast Lagi", callback_data="admin_add_broadcast")],
            [InlineKeyboardButton("📢  Lihat Produk", callback_data=f"cat_{kategori_fix}")],
            [InlineKeyboardButton("‹  Admin Panel", callback_data="admin_panel")],
        ]
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        context.user_data.clear()
        return ConversationHandler.END
    except Exception as e:
        print(f"❌ Error di handle_add_broadcast_profit: {e}")
        context.user_data.clear()
        return ConversationHandler.END

# ==================== DAFTAR PRODUK (ADMIN) ====================
async def admin_list_products(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        products = load_admin_products()

        if not products:
            text = (
                f"{LINE_BOLD}\n"
                f"📭  DATABASE PRODUK KOSONG\n"
                f"{LINE_BOLD}"
            )
            await query.edit_message_text(text, parse_mode=None)
            return

        category_order = ["pulsa", "data", "pln", "game", "emoney", "postpaid", "lainnya"]
        category_names = {
            "pulsa": "📱 Pulsa",
            "data": "📶 Paket Data",
            "pln": "⚡ Token PLN",
            "game": "🎮 Voucher Game",
            "emoney": "💳 E-Wallet",
            "postpaid": "📋 Postpaid",
            "lainnya": "📦 Lainnya"
        }

        categories = {}
        for kode, info in products.items():
            kategori = info.get('kategori', 'lainnya')
            if kategori not in categories:
                categories[kategori] = []
            categories[kategori].append((kode, info))

        lines = [LINE_BOLD, "📋  DAFTAR SKU PRODUK", LINE_BOLD]

        for kategori in category_order:
            if kategori not in categories:
                continue

            items = categories[kategori]
            cat_name = category_names.get(kategori, kategori.upper())
            items_sorted = sorted(items, key=lambda x: x[1].get('harga_jual', 0) if x[1].get('harga_jual') else 0)

            lines.append("")
            lines.append(cat_name)
            lines.append(LINE)

            for kode, info in items_sorted:
                status = "🟢" if info.get("status") == "aktif" else "🔴"
                nama = info.get('nama', 'Unknown')
                harga = info.get('harga_jual', 0) if info.get('harga_jual') else info.get('keuntungan', 0)
                label = "Profit" if info.get('type') == 'postpaid' else "Harga"

                lines.append(f"{status} {kode} — {nama}")
                lines.append(f"     {label}: Rp {harga:,.0f}")

        text = "\n".join(lines)
        keyboard = [
            [InlineKeyboardButton("‹  Admin Panel", callback_data="admin_panel")],
            [InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]
        ]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
    except Exception as e:
        print(f"❌ Error di admin_list_products: {e}")

async def admin_delete_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan daftar produk dengan tombol centang untuk dihapus
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        if not is_admin(query.from_user.id):
            await query.edit_message_text("⛔ Akses ditolak!")
            return

        products = load_admin_products()

        if not products:
            text = (
                f"{LINE_BOLD}\n"
                f"📭  TIDAK ADA PRODUK UNTUK DIHAPUS\n"
                f"{LINE_BOLD}"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
                ]),
                parse_mode=None
            )
            return

        # Simpan daftar produk ke user_data untuk pagination
        product_list = list(products.items())
        context.user_data['delete_products'] = product_list
        context.user_data['delete_page'] = 0
        context.user_data['delete_selected'] = []  # Untuk menyimpan produk yang dipilih

        await show_delete_page(update, context)

    except Exception as e:
        print(f"❌ Error di admin_delete_menu: {e}")
        await query.edit_message_text(f"❌ Error: {e}")

async def show_delete_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan halaman daftar produk dengan tombol centang
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        product_list = context.user_data.get('delete_products', [])
        page = context.user_data.get('delete_page', 0)
        selected = context.user_data.get('delete_selected', [])

        if not product_list:
            text = (
                f"{LINE_BOLD}\n"
                f"📭  TIDAK ADA PRODUK\n"
                f"{LINE_BOLD}"
            )
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
                ]),
                parse_mode=None
            )
            return

        items_per_page = 5
        start_idx = page * items_per_page
        end_idx = min(start_idx + items_per_page, len(product_list))
        current_products = product_list[start_idx:end_idx]
        total_pages = (len(product_list) + items_per_page - 1) // items_per_page

        lines = [
            f"╔══════════════════════════╗",
            f"       🗑️ 𝗛𝗔𝗣𝗨𝗦 𝗣𝗥𝗢𝗗𝗨𝗞 Halaman {page + 1}/{total_pages}",
            f"╚══════════════════════════╝",
            f"📦 {len(product_list)} produk total",
            f"✅ {len(selected)} produk dipilih",
        ]

        keyboard = []

        for idx, (kode, info) in enumerate(current_products, start=1):
            nomor = start_idx + idx
            nama = info.get('nama', 'Unknown')[:25]
            harga = info.get('harga_jual', 0) or info.get('keuntungan', 0)
            status = info.get('status', 'aktif')

            # Cek apakah produk sudah dipilih
            is_selected = kode in selected
            checkbox = "☑️" if is_selected else "⬜"

            # Tampilkan produk
            lines.append(f"┌──────────────────────────┐")
            lines.append(f"│  {checkbox} {nomor:02d}. {nama}")
            lines.append(f"│     💰 Rp {harga:,.0f}  ·  {status}")
            lines.append(f"└──────────────────────────┘")
            lines.append("")

            # Tombol toggle pilih
            keyboard.append([
                InlineKeyboardButton(
                    f"{checkbox} {nomor}. {nama[:20]}",
                    callback_data=f"delete_toggle_{kode}"
                )
            ])

        # Navigasi pagination
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Prev", callback_data="delete_prev"))
        if end_idx < len(product_list):
            nav.append(InlineKeyboardButton("Next ➡️", callback_data="delete_next"))
        if nav:
            keyboard.append(nav)

        # Tombol aksi
        action_buttons = []
        if selected:
            action_buttons.append(
                InlineKeyboardButton(f"🗑️ Hapus {len(selected)} Produk", callback_data="delete_confirm")
            )
        action_buttons.append(InlineKeyboardButton("❌ Batal", callback_data="admin_panel"))
        keyboard.append(action_buttons)

        text = "\n".join(lines)
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di show_delete_page: {e}")
        await query.edit_message_text(f"❌ Error: {e}")

async def delete_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Toggle pilihan produk (centang / hilangkan centang)
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        product_code = query.data.replace("delete_toggle_", "")
        selected = context.user_data.get('delete_selected', [])

        if product_code in selected:
            selected.remove(product_code)
        else:
            selected.append(product_code)

        context.user_data['delete_selected'] = selected

        # Refresh halaman
        await show_delete_page(update, context)

    except Exception as e:
        print(f"❌ Error di delete_toggle: {e}")
        await query.edit_message_text(f"❌ Error: {e}")

async def delete_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Konfirmasi dan hapus produk yang dipilih
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        selected = context.user_data.get('delete_selected', [])

        if not selected:
            await query.edit_message_text("❌ Tidak ada produk yang dipilih.")
            return

        products = load_admin_products()
        deleted = []
        not_found = []

        for kode in selected:
            if kode in products:
                deleted.append(f"{kode} - {products[kode].get('nama', 'Unknown')}")
                del products[kode]
            else:
                not_found.append(kode)

        save_admin_products(products)

        # Bersihkan selected
        context.user_data['delete_selected'] = []

        text = (
            f"✅ {len(deleted)} produk berhasil dihapus:\n"
        )

        for item in deleted[:10]:
            text += f"   • {item}\n"
        if len(deleted) > 10:
            text += f"   • dan {len(deleted) - 10} lainnya...\n"

        if not_found:
            text += f"\n⚠️ {len(not_found)} produk tidak ditemukan..."

        keyboard = [
            [InlineKeyboardButton("🗑️ Hapus Lagi", callback_data="admin_delete"),
            InlineKeyboardButton("⬅️ Kembali", callback_data="admin_panel")]
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)

    except Exception as e:
        print(f"❌ Error di delete_confirm: {e}")
        await query.edit_message_text(f"❌ Error: {e}")

async def delete_prev_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['delete_page'] = max(0, context.user_data.get('delete_page', 0) - 1)
    await show_delete_page(update, context)

async def delete_next_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    product_list = context.user_data.get('delete_products', [])
    max_page = (len(product_list) + 4) // 5 - 1
    context.user_data['delete_page'] = min(max_page, context.user_data.get('delete_page', 0) + 1)
    await show_delete_page(update, context)

async def handle_delete_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        product_code = update.message.text.strip()

        if product_code.upper() == "BATAL":
            await update.message.reply_text("❌ Proses penghapusan dibatalkan.", parse_mode=None)
            context.user_data.clear()
            return ConversationHandler.END

        products = load_admin_products()
        if product_code not in products:
            text = (
                f"{LINE_BOLD}\n"
                f"❌  KODE SKU TIDAK TERDAFTAR\n"
                f"{LINE_BOLD}\n\n"
                f"Kode \"{product_code}\" tidak ditemukan di database bot."
            )
            await update.message.reply_text(text, parse_mode=None)
            return WAITING_DELETE_CODE

        product_name = products[product_code].get("nama", "Produk")
        del products[product_code]
        save_admin_products(products)

        text = (
            f"{LINE_BOLD}\n"
            f"✅  PRODUK DIHAPUS\n"
            f"{LINE_BOLD}\n\n"
            f"🆔 Kode : {product_code}\n"
            f"📦 Nama : {product_name}"
        )
        keyboard = [
            [InlineKeyboardButton("Hapus Lagi", callback_data="admin_delete"),
            InlineKeyboardButton("Admin Panel", callback_data="admin_panel")]
        ]
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        context.user_data.clear()
        return ConversationHandler.END
    except Exception as e:
        print(f"❌ Error di handle_delete_code: {e}")
        context.user_data.clear()
        return ConversationHandler.END


# ==================== ADMIN DEPOSIT ====================
async def admin_deposit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not is_admin(user_id):
        await update.message.reply_text("⛔ Akses ditolak!")
        return

    try:
        args = context.args
        if len(args) < 2:
            await update.message.reply_text("📝 Format salah! Gunakan:\n/deposit [user_id] [amount]")
            return

        target_user_id = int(args[0])
        amount = int(args[1])

        if amount <= 0:
            await update.message.reply_text("❌ Nominal top up harus lebih besar dari Rp 0")
            return

        add_balance(target_user_id, amount)
        new_balance = get_balance(target_user_id)

        text = (
            f"{LINE_BOLD}\n"
            f"✅  TOPUP BERHASIL (ADMIN)\n"
            f"{LINE_BOLD}\n\n"
            f"👤 ID Target : {target_user_id}\n"
            f"💰 Dana Masuk : Rp {amount:,.0f}\n"
            f"💳 Saldo Baru : Rp {new_balance:,.0f}\n"
            f"{LINE_BOLD}"
        )
        await update.message.reply_text(text, parse_mode=None)

        log_text = (
            f"{LINE_BOLD}\n"
            f" ✅ TopUp Berhasil By Admin\n"
            f"{LINE_BOLD}\n"
            f"🆔 User ID   : {target_user_id}\n"
            f"💵 Nominal   : Rp {amount:,.0f}\n"
            f"💳 Saldo Baru : Rp {new_balance:,.0f}\n"
            f"🕒 Waktu     : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"{LINE_BOLD}"
        )
        await kirim_log_channel(context.bot, log_text)

        try:
            notif_text = (
                f"{LINE_BOLD}\n"
                f"🔔  DEPOSIT MASUK\n"
                f"{LINE_BOLD}\n\n"
                f"💰 Nominal      : Rp {amount:,.0f}\n"
                f"💳 Total Saldo  : Rp {new_balance:,.0f}\n\n"
                f"Gunakan /start untuk mulai belanja produk."
            )
            await context.bot.send_message(
                chat_id=target_user_id,
                text=notif_text,
                parse_mode=None
            )
        except Exception as e:
            print(f"⚠️ Tidak bisa kirim notifikasi ke user {target_user_id}: {e}")
    except ValueError:
        await update.message.reply_text("❌ Input error! Parameter harus kombinasi angka.")
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")

# ==================== BATAL TOPUP ====================
async def canc_topup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle tombol batal topup, kembali ke menu utama
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        # ~ AKHIRI CONVERSATION
        await start(update, context)

        # ~ RETURN END UNTUK MENGAKHIRI STATE
        return ConversationHandler.END

    except Exception as e:
        print(f"❌ Error di batal_topup: {e}")
        await query.edit_message_text("❌ Terjadi kesalahan. Silakan coba lagi.")
        return ConversationHandler.END

async def deposit_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not PAKASIR_AVAILABLE:
        query = update.callback_query
        if query:
            await query.answer()
            await query.edit_message_text(
                "❌ Fitur deposit QRIS sedang tidak tersedia.\nHubungi admin untuk topup saldo."
            )
        return ConversationHandler.END

    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        user_id = query.from_user.id

        # ~ CEK SEMUA TRANSAKSI PENDING
        pending_list = get_user_pending_deposit(user_id)

        if pending_list:
            # ~ TAMPILKAN SEMUA PENDING
            text = (
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"⚠️ PERINGATAN TOPUP\n"
                f"⚠️ Ada {len(pending_list)} pembayaran belum selesai\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
            )

            for idx, pending in enumerate(pending_list, 1):
                order_id = pending.get("order_id")
                amount = pending.get("amount", 0)
                total_payment = pending.get("total_payment", 0)
                fee = pending.get("fee", 0)

                # Format expired time
                expired_at = pending.get("expired_at")
                if expired_at:
                    try:
                        if isinstance(expired_at, (int, float)):
                            expired_dt = datetime.fromtimestamp(expired_at / 1000)
                        else:
                            expired_dt = datetime.fromisoformat(expired_at.replace('Z', '+00:00'))
                        remaining = (expired_dt - datetime.now()).total_seconds()
                        minutes = max(0, int(remaining // 60))
                        seconds = max(0, int(remaining % 60))
                        time_str = f"{minutes}m {seconds}d" if minutes > 0 else f"{seconds}d"
                    except:
                        time_str = "beberapa saat"
                else:
                    time_str = "beberapa saat"

                text += (
                    f"\n━━━━━━━━━━━━━━━━━━━━\n"
                    f" 💳 Nominal    : Rp {amount:,.0f}\n"
                    f" 🏷️ Total Bayar : Rp {total_payment:,.0f}\n"
                    f" 🛍️ Order ID   : {order_id}\n"
                )

            text += (
                f"\n━━━━━━━━━━━━━━━━━━━━\n"
                f"Selesaikan pembayaran di atas\n"
                f"atau batalkan yang tidak jadi.\n"
                f"━━━━━━━━━━━━━━━━━━━━"
            )

            # ~ TOMBOL UNTUK SETIAP ORDER
            keyboard = []
            for pending in pending_list[:5]:  # Maksimal 5
                order_id = pending.get("order_id")
                keyboard.append([
                    InlineKeyboardButton(
                        f"🔄 Lihat QRIS #{pending_list.index(pending)+1}",
                        callback_data=f"view_qris_{order_id}"
                    )
                ])
                keyboard.append([
                    InlineKeyboardButton(
                        f"❌ Batalkan #{pending_list.index(pending)+1}",
                        callback_data=f"batal_deposit_{order_id}"
                    )
                ])

            keyboard.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")])

            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
            return

        # ~ TIDAK ADA PENDING, LANJUT KE INPUT NOMINAL
        text = (
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f" 🛍️ QRIS TOPUP OTOMATIS\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f" 💳 Minimal : 1000 = {MIN_DEPOSIT:,}\n"
            f" 🏷️ Silahkan masukan jumlah TopUp\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Ketik BATAL untuk membatalkan"
        )

        # ~ TANPA KEYBOARD
        await query.edit_message_text(
            text,
            parse_mode=None
        )
        return WAITING_DEPOSIT_AMOUNT

    except Exception as e:
        print(f"❌ Error di deposit_menu: {e}")
        return ConversationHandler.END

async def view_qris(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Menampilkan kembali QRIS yang sudah dibuat (tanpa membuat baru)
    """
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        order_id = query.data.replace("view_qris_", "")

        trx = get_pakasir_transaction(order_id)
        if not trx:
            await query.edit_message_text("❌ Transaksi tidak ditemukan.")
            return

        amount = trx.get("amount", 0)
        fee = trx.get("fee", 0)
        total_payment = trx.get("total_payment", amount)
        expired_at = trx.get("expired_at")
        payment_number = trx.get("payment_number")

        # Format expired time
        if expired_at:
            try:
                if isinstance(expired_at, (int, float)):
                    expired_dt = datetime.fromtimestamp(expired_at / 1000)
                else:
                    expired_dt = datetime.fromisoformat(expired_at.replace('Z', '+00:00'))
                remaining = (expired_dt - datetime.now()).total_seconds()
                minutes = max(0, int(remaining // 60))
                seconds = max(0, int(remaining % 60))
                time_str = f"{minutes}m {seconds}d" if minutes > 0 else f"{seconds}d"
            except:
                time_str = "beberapa saat"
        else:
            time_str = "beberapa saat"

        # Generate QR code
        qr_image = None
        if payment_number:
            qr_image = generate_qr_image(payment_number)

        if qr_image:
            caption = (
                f"🛍️ SESI TOPUP SEBELUMNYA\n"
                f"✅ Silahkan selesaikan pembayaran\n"
                f"💳 Scan QRIS di atas untuk pembayaran"
            )

            await query.delete_message()
            await query.message.reply_photo(
                photo=qr_image,
                caption=caption,
                parse_mode=None
            )
        else:
            text = (
                f"❌ QRIS tidak dapat ditampilkan.\n"
                f"Silakan buat deposit baru."
            )
            await query.edit_message_text(text, parse_mode=None)

    except Exception as e:
        print(f"❌ Error di view_qris: {e}")
        await query.edit_message_text(f"❌ Error: {e}")

# ==================== AUTO-EXPIRE INVOICE ====================
async def schedule_invoice_expired(context: ContextTypes.DEFAULT_TYPE):
    """
    Callback otomatis untuk update invoice expired setelah 10 menit
    """
    try:
        data = context.job.data
        user_id = data['user_id']
        order_id = data['order_id']
        qr_msg_id = data.get('qr_msg_id')
        buttons_msg_id = data.get('buttons_msg_id')

        print(f"⏰ Invoice {order_id} expired untuk user {user_id}")

        # ~ HAPUS QR MESSAGE
        if qr_msg_id:
            try:
                await context.bot.delete_message(
                    chat_id=user_id,
                    message_id=qr_msg_id
                )
                print(f"✅ QR message dihapus")
            except Exception as e:
                print(f"⚠️ Gagal hapus QR: {e}")

        # ~ UPDATE TOMBOL MESSAGE KE EXPIRED
        if buttons_msg_id:
            try:
                expired_text = (
                    f"❌ QR CODE EXPIRED\n"
                )

                await context.bot.edit_message_text(
                    chat_id=user_id,
                    message_id=buttons_msg_id,
                    text=expired_text,
                    parse_mode=None
                )
                print(f"✅ Tombol message diupdate ke expired")
            except Exception as e:
                print(f"⚠️ Gagal update buttons: {e}")

        # ~ KIRIM NOTIFIKASI EXPIRED
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=(
                    f"{LINE_BOLD}\n"
                    f"⚠️ WAKTU PEMBAYARAN HABIS\n"
                    f"{LINE_BOLD}\n"
                    f"🧾 Order ID : {order_id}\n"
                    f"{LINE_BOLD}\n"
                    f"Silahkan melakukan TopUp ulang"
                ),
                parse_mode=None
            )
        except Exception as e:
            print(f"⚠️ Gagal kirim notifikasi: {e}")

    except Exception as e:
        print(f"❌ Error di schedule_invoice_expired: {e}")

async def handle_deposit_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        text = update.message.text.strip()

        if text.upper() == "BATAL":
            await update.message.reply_text("❌ Deposit dibatalkan.")
            return ConversationHandler.END

        try:
            amount = int(text)
            if amount < MIN_DEPOSIT:
                await update.message.reply_text(f"❌ Minimal deposit Rp {MIN_DEPOSIT:,}!")
                return WAITING_DEPOSIT_AMOUNT
            if amount > MAX_DEPOSIT:
                await update.message.reply_text(f"❌ Maksimal deposit Rp {MAX_DEPOSIT:,}!")
                return WAITING_DEPOSIT_AMOUNT
        except ValueError:
            await update.message.reply_text("❌ Masukkan angka yang valid \ncontoh 10000 / 1000 / 20000 \n jangan pakai tanda koma atau titik")
            return WAITING_DEPOSIT_AMOUNT

        user_id = update.effective_user.id
        username = update.effective_user.full_name or "Customer"

        order_id = f"TRX-{''.join(str(random.randint(0, 9)) for _ in range(13))}"

        await update.message.reply_text(f"⏳ Membuat invoice QRIS untuk Rp {amount:,.0f}...")

        pakasir = get_pakasir()
        if pakasir is None:
            await update.message.reply_text("❌ Payment gateway belum siap. Hubungi admin.")
            return ConversationHandler.END

        result = await pakasir.create_deposit(
            user_id=user_id,
            amount=amount,
            custom_order_id=order_id,
            username=username
        )

        print(f"🔍 CREATE Response: {result}")

        if not result.get("success"):
            text = (
                f"{LINE_BOLD}\n"
                f"❌  GAGAL MEMBUAT INVOICE\n"
                f"{LINE_BOLD}\n\n"
                f"Error: {result.get('error', 'Unknown error')}\n\n"
                f"Silakan coba lagi atau hubungi admin."
            )
            await update.message.reply_text(text, parse_mode=None)
            return ConversationHandler.END

        payment_number = result.get("payment_number", "")
        total_payment = result.get("total_payment", amount)
        fee = result.get("fee", 0)
        expired_time = result.get("expired_time", 10)

        # ~ SIMPAN WAKTU PEMBUATAN INVOICE
        creation_time = datetime.now()
        context.user_data['invoice_created_at'] = creation_time.isoformat()
        context.user_data['order_id'] = order_id
        context.user_data['expired_minutes'] = expired_time

        qr_image = None
        if payment_number:
            qr_image = generate_qr_image(payment_number)
            if qr_image:
                print("✅ QR Image generated successfully")
            else:
                print("❌ Failed to generate QR image")
        else:
            print("❌ Payment number is empty!")

        if qr_image:
            caption = (
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f" ✅ PEMBAYARAN VIA QRIS\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"💳 Nominal      : Rp {amount:,.0f}\n"
                f"🏷️ Kode Unik    : Rp {fee:,.0f}\n"
                f"💵 Total Bayar  : Rp {total_payment:,.0f}\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"🛍️ Order ID     : {order_id}\n"
                f"⛔️ Batas Waktu  : {expired_time} menit\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"💬 Scan QRIS untuk pembayaran\n"
                f"🟢 Saldo otomatis masuk\n"
                f"━━━━━━━━━━━━━━━━━━━━"

            )
            photo_msg = await update.message.reply_photo(
                photo=qr_image,
                caption=caption,
                parse_mode=None
            )
            # ~ SIMPAN MESSAGE ID UNTUK AUTO-UPDATE
            context.user_data['qr_message_id'] = photo_msg.message_id
        else:
            text = (
                f"{LINE_BOLD}\n"
                f"💳 INVOICE TOPUP QRIS\n"
                f"{LINE_BOLD}\n\n"
                f"💰 Nominal      : Rp {amount:,.0f}\n"
                f"📋 Kode Unik    : Rp {fee:,.0f}\n"
                f"💵 Total Bayar  : Rp {total_payment:,.0f}\n"
                f"🧾 Order ID     : {order_id}\n"
                f"⏱️ Batas Waktu  : {expired_time} menit\n"
                f"{LINE_BOLD}\n\n"
                f"⚠️ QRIS tidak dapat ditampilkan.\n"
                f"Error: Payment number tidak ditemukan dari API.\n\n"
                f"Silakan coba lagi atau hubungi admin."
            )
            await update.message.reply_text(text, parse_mode=None)

        keyboard = generate_deposit_keyboard(order_id)
        buttons_msg = await update.message.reply_text(
            "💳 Cek Status Pembayaran",
            reply_markup=keyboard,
            parse_mode=None
        )
        # ~ SIMPAN MESSAGE ID TOMBOL
        context.user_data['buttons_message_id'] = buttons_msg.message_id

        # ~ SCHEDULE AUTO-UPDATE SETELAH EXPIRE (FIX INDENTASI)
        job_queue = context.application.job_queue
        if job_queue:
            job_queue.run_once(
                schedule_invoice_expired,
                when=expired_time * 60,  # Konversi ke detik
                data={
                    'user_id': user_id,
                    'order_id': order_id,
                    'qr_msg_id': context.user_data.get('qr_message_id'),
                    'buttons_msg_id': context.user_data.get('buttons_message_id')
                }
            )
            print(f"✅ Job expired invoice dijadwalkan untuk {expired_time} menit")
        else:
            print("⚠️ JobQueue tidak tersedia, invoice tidak akan auto-expired")

        if pakasir is not None:
            asyncio.create_task(pakasir.start_polling(
                order_id=order_id,
                user_id=user_id,
                on_completed=on_deposit_complete,
                on_expired=on_deposit_expired,
                on_failed=on_deposit_failed
            ))
            print(f"✅ Polling untuk {order_id}")

        context.user_data.clear()
        return ConversationHandler.END
    except Exception as e:
        print(f"❌ Error di handle_deposit_amount: {e}")
        import traceback
        traceback.print_exc()
        return ConversationHandler.END

async def on_deposit_complete(user_id: int, amount: int, order_id: str):
    """
    ⚠️ Saldo SUDAH ditambahkan oleh credit_callback di init_pakasir.
    Fungsi ini hanya untuk fallback — JANGAN tambah saldo lagi!
    """
    print(f"ℹ️ on_deposit_complete: {order_id} (saldo sudah ditangani credit_callback)")
    # ~ NO-OP — biarkan credit_callback yang handle
    pass

async def on_deposit_expired(user_id: int, order_id: str):
    """Dipanggil saat pembayaran expired/canceled"""
    try:
        # ~ CEK ANTI-DUPLIKAT
        trx = get_pakasir_transaction(order_id)
        if not trx:
            return

        if trx.get("credited", False):
            print(f"ℹ️ {order_id} sudah dibayar, skip notif expired")
            return

        if trx.get("expired_notified", False):
            print(f"ℹ️ {order_id} sudah dinotif expired")
            return

        # ~ TANDAI
        trx["expired_notified"] = True
        trx["status"] = "expired"
        save_pakasir_transaction(order_id, trx)

        pakasir = get_pakasir()
        if pakasir and pakasir.bot and user_id:
            text = (
                f"{LINE_BOLD}\n"
                f"⏰  DEPOSIT KADALUARSA\n"
                f"{LINE_BOLD}\n\n"
                f"🧾 Order ID : {order_id}\n\n"
                f"Waktu pembayaran telah habis.\n"
                f"Silakan buat deposit baru jika masih ingin topup saldo."
            )
            await pakasir.bot.send_message(
                chat_id=user_id,
                text=text,
                parse_mode=None
            )
    except Exception as e:
        print(f"⚠️ Gagal kirim notifikasi expired: {e}")


async def on_deposit_failed(user_id: int, order_id: str):
    """Dipanggil saat pembayaran gagal"""
    await on_deposit_expired(user_id, order_id)

async def credit_saldo_callback(user_id: int, amount: int, order_id: str, bonus: int = 0):
    """
    Callback saat pembayaran sukses — tambah saldo user otomatis.
    Fungsi GLOBAL yang dipanggil Pakasir saat pembayaran terdeteksi.
    """
    try:
        # ~ CEK ANTI-DOUBLE-CREDIT
        trx = get_pakasir_transaction(order_id)
        if trx and trx.get("credited", False):
            print(f"⚠️ Order {order_id} sudah pernah dikreditkan, skip")
            return

        total_credit = amount + bonus
        add_balance(user_id, total_credit)
        new_balance = get_balance(user_id)

        # ~ TANDAI SUDAH DIKREDIT
        if trx:
            trx["credited"] = True
            trx["credited_at"] = datetime.now().isoformat()
            trx["credited_amount"] = total_credit
            trx["status"] = "completed"
            save_pakasir_transaction(order_id, trx)

        print(f"✅ Saldo user {user_id} +Rp {total_credit:,.0f} (order: {order_id})")

        # ~ AMBIL DATA USER
        user_data = load_user_data()
        user_info = user_data.get("users", {}).get(str(user_id), {})
        user_name = user_info.get("full_name") or user_info.get("username") or "Unknown"

        # ~ KIRIM NOTIFIKASI KE USER
        pakasir = get_pakasir()
        if pakasir and pakasir.bot:
            text = (
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f" ✅ TOPUP BERHASIL\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f" 💳 Saldo Masuk : Rp {total_credit:,.0f}\n"
                f" 🏷️ Sisa Saldo  : Rp {new_balance:,.0f}\n"
                f" 🛍️ Order ID    : {order_id}\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"Nikmati transaksi dengan mudah\n"
                f"Proses cepat dan efisien\n"
                f"━━━━━━━━━━━━━━━━━━━━"
            )
            try:
                await pakasir.bot.send_message(chat_id=user_id, text=text, parse_mode=None)
                print(f"📧 Notifikasi topup terkirim ke {user_id}")
            except Exception as e:
                print(f"⚠️ Gagal kirim notifikasi ke {user_id}: {e}")

            # ~ LOG KE CHANNEL
            log_text = (
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"✅ TOPUP BERHASIL (QRIS V2)\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f" ❐ Nama      : {user_name}\n"
                f" ❐ User ID   : {user_id}\n"
                f" ❐ Nominal   : Rp {amount:,.0f}\n"
                f" ❐ Saldo Baru: Rp {new_balance:,.0f}\n"
                f" ❐ Order ID  : {order_id}\n"
                f" ❐ Waktu     : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━"
            )
            await kirim_log_channel(pakasir.bot, log_text)

    except Exception as e:
        print(f"❌ Error credit_saldo_callback: {e}")
        import traceback
        traceback.print_exc()


async def cek_payment_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        order_id = query.data.replace("cek_payment_", "")

        trx = get_pakasir_transaction(order_id)
        if not trx:
            await query.edit_message_text("❌ Transaksi tidak ditemukan.")
            return

        # ~ CEK APAKAH SUDAH EXPIRED
        created_at = trx.get("created_at")
        if created_at:
            created_time = datetime.fromisoformat(created_at)
            elapsed = (datetime.now() - created_time).total_seconds() / 60  # Dalam menit
            if elapsed > 10:
                text = (
                    f"{LINE_BOLD}\n"
                    f"⏰ INVOICE EXPIRED\n"
                    f"{LINE_BOLD}\n\n"
                    f"🧾 Order ID : {order_id}\n\n"
                    f"Waktu pembayaran telah habis (10 menit).\n"
                    f"Silakan buat deposit baru jika masih ingin topup saldo."
                )
                await query.edit_message_text(text, parse_mode=None)
                return

        pakasir = get_pakasir()
        if pakasir is None:
            await query.edit_message_text("❌ Payment gateway tidak tersedia.")
            return

        await query.edit_message_text("⏳ Sedang mengecek status pembayaran...")

        result = await pakasir.check_status(order_id)

        if not result.get("success"):
            await query.edit_message_text(f"❌ Gagal cek status: {result.get('error')}")
            return

        status = result.get("status", "unknown")
        amount = trx.get("amount", 0)

        status_text = {
            "pending": "⏳ Menunggu Pembayaran",
            "completed": "✅ Selesai (Sudah Dibayar)",
            "expired": "⏰ Kadaluarsa",
            "failed": "❌ Gagal",
            "timeout": "⏰ Timeout"
        }

        text = (
            f"{LINE_BOLD}\n"
            f"🔄  STATUS PEMBAYARAN\n"
            f"{LINE_BOLD}\n\n"
            f"🧾 Order ID : {order_id}\n"
            f"📊 Status   : {status_text.get(status, status)}\n"
            f"💰 Nominal  : Rp {amount:,.0f}\n"
        )

        if status == "completed":
            text += "\n✅ Pembayaran berhasil! Saldo Anda sudah bertambah."
        elif status == "pending":
            text += "\n⏳ Silakan selesaikan pembayaran.\nBot akan otomatis mendeteksi pembayaran Anda."
        elif status in ["expired", "timeout"]:
            text += "\n⏰ Waktu pembayaran telah habis.\nSilakan buat deposit baru untuk topup saldo."
        elif status == "failed":
            text += "\n❌ Pembayaran gagal diproses.\nSilakan coba lagi atau hubungi admin."

        text += f"\n\n{LINE_BOLD}\nJika sudah bayar tapi status belum berubah,\nsilakan tunggu 1-3 menit."

        if status in ["completed", "expired", "failed", "timeout"]:
            keyboard = [[InlineKeyboardButton("🏠  Menu Utama", callback_data="menu")]]
        else:
            keyboard = [
                [InlineKeyboardButton("🔄  Cek Lagi", callback_data=f"cek_payment_{order_id}")],
                [InlineKeyboardButton("❌  Batal", callback_data=f"batal_deposit_{order_id}")]
            ]

        reply_markup = InlineKeyboardMarkup(keyboard)

        try:
            await query.message.delete()
        except:
            pass

        await query.message.reply_text(
            text,
            reply_markup=reply_markup,
            parse_mode=None
        )

    except Exception as e:
        print(f"❌ Error di cek_payment_status: {e}")
        import traceback
        traceback.print_exc()
        try:
            await query.edit_message_text("❌ Terjadi kesalahan saat cek status. Silakan coba lagi.")
        except:
            await query.message.reply_text("❌ Terjadi kesalahan saat cek status. Silakan coba lagi.")


async def batal_deposit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        if not query:
            return
        await query.answer()

        order_id = query.data.replace("batal_deposit_", "")

        # Cek apakah transaksi ada
        trx = get_pakasir_transaction(order_id)
        if not trx:
            await query.edit_message_text("❌ Transaksi tidak ditemukan.")
            return

        # Hapus transaksi dari database
        delete_pakasir_transaction(order_id)

        # Hapus pesan QRIS jika ada
        message_id = trx.get("message_id")
        chat_id = trx.get("chat_id")
        if message_id and chat_id:
            try:
                await context.bot.delete_message(
                    chat_id=chat_id,
                    message_id=message_id
                )
            except:
                pass

        text = (
            f"{LINE_BOLD}\n"
            f"❌ TOPUP DIBATALKAN\n"
            f"{LINE_BOLD}\n\n"
            f"🧾 Order ID : `{order_id}`\n\n"
        )

        keyboard = [
            [InlineKeyboardButton("💰 Buat TopUp Baru", callback_data="deposit_menu")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu")]
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

    except Exception as e:
        print(f"❌ Error di batal_deposit: {e}")
        await query.edit_message_text("❌ Gagal membatalkan deposit.")

# ==================== ERROR HANDLER ====================
async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    print(f"❌ Error: {context.error}")
    if update and update.effective_user:
        try:
            await context.bot.send_message(
                chat_id=update.effective_user.id,
                text="❌ Terjadi kesalahan sistem. Silakan coba lagi nanti."
            )
        except:
            pass

# ==================== MAIN ====================
def main():
    print("\n" + "="*50)
    print("🤖 BOT PPOB PREMIUM - V2 REFACTORED")
    print("="*50)

    config = load_config()
    bot_token = config["telegram"]["bot_token"]

    if not bot_token:
        print("\n⚠️ Edit config.json dan isi bot_token!\n")
        return

    print("🔍 Testing koneksi Digiflazz...")
    saldo = cek_saldo_digiflazz()
    if saldo["success"]:
        print(f"✅ Saldo Digiflazz: Rp {saldo['balance']:,.0f}")
    else:
        print(f"⚠️ Gagal cek saldo: {saldo.get('error', 'Unknown')}")

    products = load_admin_products()
    print(f"📦 Produk admin: {len(products)} produk")

    if PAKASIR_AVAILABLE:
        print("✅ Pakasir Payment Gateway available")
    else:
        print("⚠️ Pakasir Payment Gateway disabled")

    print("\n✅ BOT BERJALAN! Ketik /start di Telegram\n")

    app = Application.builder().token(bot_token).build()

    if PAKASIR_AVAILABLE:
        init_pakasir(app.bot, credit_callback=credit_saldo_callback)
        print("✅ Pakasir initialized dengan auto-credit saldo")

    # ==================== CONVERSATION HANDLERS ====================

    transaksi_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(buy_direct, pattern='^buy_direct_'),
            CallbackQueryHandler(buy_product, pattern='^buy_(?!direct_)'),
        ],
        states={
            WAITING_NUMBER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_number)
            ],
            WAITING_CONFIRM: [
                CallbackQueryHandler(confirm, pattern='^confirm$'),
                CallbackQueryHandler(cancel, pattern='^cancel$'),
                CallbackQueryHandler(cancel_direct, pattern='^cancel_direct$'),
            ]
        },
        fallbacks=[
            CallbackQueryHandler(cancel, pattern='^cancel$'),
            CallbackQueryHandler(cancel_direct, pattern='^cancel_direct$'),
            CommandHandler('start', start)
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )

    add_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(admin_add_menu, pattern='^admin_add$')],
        states={
            WAITING_ADD_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_code)],
            WAITING_ADD_PROFIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_profit)],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$')
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )

    add_postpaid_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(admin_add_postpaid, pattern='^admin_add_postpaid$')],
        states={
            WAITING_ADD_POSTPAID_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_postpaid_code)],
            WAITING_ADD_POSTPAID_PROFIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_postpaid_profit)],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$')
        ]
    )

    add_broadcast_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(admin_add_broadcast_menu, pattern='^admin_add_broadcast$')],
        states={
            WAITING_ADD_BROADCAST_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_broadcast_code)],
            WAITING_ADD_BROADCAST_PROFIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_broadcast_profit)],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$')
        ]
    )

    delete_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(admin_delete_menu, pattern='^admin_delete$')],
        states={
            WAITING_DELETE_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_delete_code)],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$')
        ]
    )

    broadcast_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(broadcast, pattern='^admin_broadcast$')],
        states={
            WAITING_BROADCAST: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_broadcast),
                MessageHandler(filters.PHOTO, handle_broadcast),
                MessageHandler(filters.VIDEO, handle_broadcast),
                MessageHandler(filters.Sticker.ALL, handle_broadcast),
                MessageHandler(filters.Document.ALL, handle_broadcast),
                MessageHandler(filters.ANIMATION, handle_broadcast),
                MessageHandler(filters.VOICE, handle_broadcast),
                MessageHandler(filters.AUDIO, handle_broadcast),
            ]
        },
        fallbacks=[
            CommandHandler('start', start)
        ]
    )

    postpaid_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(postpaid_select, pattern='^postpaid_')
        ],
        states={
            WAITING_POSTPAID_ID: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_postpaid_id)
            ],
            WAITING_POSTPAID_CONFIRM: [
                CallbackQueryHandler(postpaid_bayar, pattern='^postpaid_bayar$'),
                CallbackQueryHandler(cancel, pattern='^cancel$')
            ]
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(ppob_menu, pattern='^ppob_menu$'),
            CallbackQueryHandler(cancel, pattern='^cancel$')
        ]
    )

    if PAKASIR_AVAILABLE:
        deposit_conv = ConversationHandler(
            entry_points=[CallbackQueryHandler(deposit_menu, pattern='^deposit_menu$')],
            states={
                WAITING_DEPOSIT_AMOUNT: [
                    MessageHandler(filters.TEXT & ~filters.COMMAND, handle_deposit_amount)
                ],
            },
            fallbacks=[
                CommandHandler('start', start),
                CallbackQueryHandler(menu, pattern='^menu$'),
                CallbackQueryHandler(ppob_menu, pattern='^ppob_menu$'),
                CallbackQueryHandler(cancel, pattern='^cancel$'),
                CallbackQueryHandler(canc_topup, pattern='^canc_topup$')
            ]
        )

    # ~ Conversation khusus Digiflazz
    digiflazz_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(digiflazz_add_product, pattern='^digiflazz_add_')
        ],
        states={
            WAITING_DIGIFLAZZ_PROFIT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_digiflazz_profit)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$')
        ]
    )

    add_all_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(admin_add_all_category, pattern='^admin_add_all_category$'),
        ],
        states={
            WAITING_ADD_ALL_CATEGORY: [
                CallbackQueryHandler(add_all_select_category, pattern='^add_all_cat_'),
            ],
            WAITING_ADD_ALL_PROVIDER: [
                CallbackQueryHandler(add_all_select_provider, pattern='^add_all_prov_'),
            ],
            WAITING_ADD_ALL_PROFIT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_all_profit),
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CommandHandler('menu', menu),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$'),
            CallbackQueryHandler(admin_add_options, pattern='^admin_add_options$'),
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )

    user_topup_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(user_topup_menu, pattern='^user_topup$'),
            CallbackQueryHandler(user_topup_menu, pattern='^user_topup_'),
        ],
        states={
            WAITING_MANAGE_USER_TOPUP: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_user_topup)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_user_management, pattern='^admin_user_management$')
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )

    # Conversation: Tambah Blacklist
    add_blacklist_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(blacklist_add, pattern='^blacklist_add$')
        ],
        states={
            WAITING_ADD_BLACKLIST: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_blacklist)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_blacklist_menu, pattern='^admin_blacklist$')
        ]
    )

# Conversation: Hapus Blacklist
    remove_blacklist_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(blacklist_remove, pattern='^blacklist_remove$')
        ],
        states={
            WAITING_REMOVE_BLACKLIST: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_remove_blacklist)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_blacklist_menu, pattern='^admin_blacklist$')
        ]
    )

    user_search_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(user_search_prompt, pattern='^user_search$'),
        ],
        states={
            WAITING_MANAGE_USER_SEARCH: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_user_search)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_user_management, pattern='^admin_user_management$')
        ]
    )
    # Conversation: Minus Saldo
    user_minus_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(user_minus_menu, pattern='^user_minus$'),
            CallbackQueryHandler(user_minus_menu, pattern='^user_minus_'),
        ],
        states={
            WAITING_MANAGE_USER_MINUS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_user_minus)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_user_management, pattern='^admin_user_management$')
        ]
    )

    # Conversation: Feedback User
    feedback_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(feedback_menu, pattern='^feedback_menu$')
        ],
        states={
            WAITING_FEEDBACK: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_feedback)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(menu, pattern='^menu$')
        ]
    )

# Conversation: Admin Reply Feedback
    admin_reply_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(admin_reply_feedback, pattern='^reply_feedback_')
        ],
        states={
            WAITING_REPLY_FEEDBACK: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_admin_reply)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$')
        ]
    )

    group_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(group_add, pattern='^group_add$'),
            CallbackQueryHandler(handle_product_group_new, pattern='^prod_group_new$'),
        ],
        states={
            WAITING_GROUP_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_group_name_for_product)
            ],
            WAITING_GROUP_NAME_NEW: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_group_new)
            ],
            WAITING_PRODUCT_GROUP: [
            # Ini hanya untuk callback, tidak perlu MessageHandler
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$')
        ]
    )

    edit_product_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(edit_field_prompt, pattern='^edit_field_')
        ],
        states={
            WAITING_EDIT_VALUE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_edit_value)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CommandHandler('menu', start),
            CallbackQueryHandler(admin_panel, pattern='^admin_panel$'),
            CallbackQueryHandler(admin_edit_product_menu, pattern='^admin_edit_product$'),
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )

    nokos_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(nokos_menu, pattern='^nokos_menu$'),
        ],
        states={
            WAITING_NOKOS_SERVICE: [
                CallbackQueryHandler(nokos_select_service, pattern='^nokos_service_'),
            ],
            WAITING_NOKOS_COUNTRY: [
                CallbackQueryHandler(nokos_select_country, pattern='^nokos_country_'),
            ],
            WAITING_NOKOS_OPERATOR: [
                CallbackQueryHandler(nokos_order_execute, pattern='^nokos_op_'),
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CommandHandler('menu', start),
            CallbackQueryHandler(menu, pattern='^menu$'),
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )

    nokos_search_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(nokos_search_prompt, pattern='^nokos_search_prompt$')
        ],
        states={
            WAITING_NOKOS_SEARCH: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, nokos_search_handle)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CommandHandler('menu', start),
            CallbackQueryHandler(menu, pattern='^menu$'),
            CallbackQueryHandler(otp_menu, pattern='^otp_menu$'),
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )

    # ==================== RECOVERY CONVERSATION ====================
    recovery_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(recovery_menu, pattern='^recovery_menu$')
        ],
        states={
            WAITING_RECOVERY_USERNAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, recovery_handle_username)
            ],
            WAITING_RECOVERY_DURATION: [
                CallbackQueryHandler(recovery_select_account, pattern='^recovery_select_'),
                CallbackQueryHandler(menu, pattern='^menu$'),
            ],
            WAITING_RECOVERY_CONFIRM: [
                CallbackQueryHandler(recovery_execute, pattern='^recovery_duration_'),
                CallbackQueryHandler(menu, pattern='^menu$'),
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CommandHandler('menu', menuku),
            CallbackQueryHandler(menu, pattern='^menu$'),
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )

    # Auto Renew Custom Duration
    auto_renew_custom_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(auto_renew_custom, pattern='^auto_renew_custom_'),
        ],
        states={
            WAITING_AUTO_RENEW_CUSTOM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_auto_renew_custom)
            ],
        },
        fallbacks=[
            CommandHandler('start', start),
            CallbackQueryHandler(menu, pattern='^menu$'),
        ],
        per_user=True,
        per_chat=True,
        per_message=False
    )


    app.add_handler(MessageHandler(filters.ALL, blacklist_interceptor), group=-1)
    app.add_handler(CallbackQueryHandler(blacklist_interceptor, pattern='.*'), group=-1)
    # ==================== COMMAND HANDLERS ====================
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("menu", menuku))
    app.add_handler(CommandHandler("deposit", admin_deposit))

    # ==================== CALLBACK HANDLERS ====================
    app.add_handler(CallbackQueryHandler(menu, pattern='^menu$'))
    app.add_handler(CallbackQueryHandler(ppob_menu, pattern='^ppob_menu$'))
    app.add_handler(CallbackQueryHandler(cek_saldo, pattern='^cek_saldo$'))
    app.add_handler(CallbackQueryHandler(view_profile, pattern='^view_profile$'))
    app.add_handler(CallbackQueryHandler(view_log_transaksi, pattern='^view_log_transaksi$'))
    app.add_handler(CallbackQueryHandler(log_prev_page, pattern='^log_prev$'))
    app.add_handler(CallbackQueryHandler(log_next_page, pattern='^log_next$'))
    app.add_handler(CallbackQueryHandler(log_filter_sukses, pattern='^log_filter_sukses$'))
    app.add_handler(CallbackQueryHandler(log_filter_gagal, pattern='^log_filter_gagal$'))
    app.add_handler(CallbackQueryHandler(admin_panel, pattern='^admin_panel$'))
    app.add_handler(CallbackQueryHandler(admin_list_products, pattern='^admin_list$'))
    app.add_handler(CallbackQueryHandler(show_postpaid_products, pattern='^cat_postpaid$'))
    app.add_handler(CallbackQueryHandler(postpaid_prev_page, pattern='^postpaid_prev$'))
    app.add_handler(CallbackQueryHandler(postpaid_next_page, pattern='^postpaid_next$'))

    app.add_handler(CallbackQueryHandler(lambda u,c: show_category(u,c,"pulsa"), pattern='^cat_pulsa$'))
    app.add_handler(CallbackQueryHandler(lambda u,c: show_category(u,c,"data"), pattern='^cat_data$'))
    app.add_handler(CallbackQueryHandler(lambda u,c: show_category(u,c,"pln"), pattern='^cat_pln$'))
    app.add_handler(CallbackQueryHandler(lambda u,c: show_category(u,c,"game"), pattern='^cat_game$'))
    app.add_handler(CallbackQueryHandler(lambda u,c: show_category(u,c,"emoney"), pattern='^cat_emoney$'))

    app.add_handler(CallbackQueryHandler(admin_edit_product_menu, pattern='^admin_edit_product$'))
    app.add_handler(CallbackQueryHandler(edit_product_select, pattern='^edit_prod_'))
    app.add_handler(CallbackQueryHandler(edit_product_prev_page, pattern='^edit_prod_prev$'))
    app.add_handler(CallbackQueryHandler(edit_product_next_page, pattern='^edit_prod_next$'))

    app.add_handler(CallbackQueryHandler(otp_menu, pattern='^otp_menu$'))
    app.add_handler(CallbackQueryHandler(otp_riwayat, pattern='^otp_riwayat$'))
    app.add_handler(CallbackQueryHandler(otp_riwayat_prev_page, pattern='^otp_riwayat_prev$'))
    app.add_handler(CallbackQueryHandler(otp_riwayat_next_page, pattern='^otp_riwayat_next$'))
    app.add_handler(CallbackQueryHandler(otp_aktif, pattern='^otp_aktif$'))
    app.add_handler(CallbackQueryHandler(otp_batal, pattern='^otp_batal$'))

    app.add_handler(CallbackQueryHandler(nokos_menu, pattern='^nokos_menu$'))
    app.add_handler(CallbackQueryHandler(nokos_select_service, pattern=r'^nokos_service_\d+$'))
    app.add_handler(CallbackQueryHandler(nokos_select_country, pattern=r'^nokos_country_\d+$'))
    app.add_handler(CallbackQueryHandler(nokos_status, pattern='^nokos_status_'))
    app.add_handler(CallbackQueryHandler(nokos_cancel, pattern='^nokos_cancel_'))

    app.add_handler(CallbackQueryHandler(nokos_service_prev_page, pattern='^nokos_service_prev$'))
    app.add_handler(CallbackQueryHandler(nokos_service_next_page, pattern='^nokos_service_next$'))
    app.add_handler(CallbackQueryHandler(nokos_country_prev_page, pattern='^nokos_country_prev$'))
    app.add_handler(CallbackQueryHandler(nokos_country_next_page, pattern='^nokos_country_next$'))

    app.add_handler(CallbackQueryHandler(nokos_provider_prev_page, pattern='^nokos_provider_prev$'))
    app.add_handler(CallbackQueryHandler(nokos_provider_next_page, pattern='^nokos_provider_next$'))
    app.add_handler(CallbackQueryHandler(nokos_order_execute, pattern=r'^nokos_provider_\d+_\d+$'))
    app.add_handler(CallbackQueryHandler(nokos_prev_page, pattern='^nokos_prev_page$'))
    app.add_handler(CallbackQueryHandler(nokos_next_page, pattern='^nokos_next_page$'))
    app.add_handler(CallbackQueryHandler(nokos_order_execute, pattern='^nokos_provider_'))

# Auto Renew
    app.add_handler(CallbackQueryHandler(auto_renew_list, pattern='^auto_renew_list_'))
    app.add_handler(CallbackQueryHandler(auto_renew_menu, pattern='^auto_renew_menu_'))
    app.add_handler(CallbackQueryHandler(auto_renew_enable, pattern='^auto_renew_enable_'))
    app.add_handler(CallbackQueryHandler(auto_renew_set, pattern='^auto_renew_set_'))
    app.add_handler(CallbackQueryHandler(auto_renew_disable, pattern='^auto_renew_disable_'))
    app.add_handler(CallbackQueryHandler(auto_renew_disable_confirm, pattern='^auto_renew_doconfirm_'))

    app.add_handler(CommandHandler("vnstat", vnstat_command))

    app.add_handler(CallbackQueryHandler(vpn_menu, pattern='^vpn_menu$'))
    app.add_handler(CallbackQueryHandler(vpn_menu_protocol, pattern='^vpn_menu_(vmess|vless|trojan|ssh)$'))
    app.add_handler(CallbackQueryHandler(vpn_info, pattern='^vpn_info$'))
    app.add_handler(CallbackQueryHandler(vpn_list, pattern='^vpn_list$'))
    app.add_handler(CallbackQueryHandler(vpn_detail, pattern='^vpn_detail_'))
    app.add_handler(CallbackQueryHandler(vpn_trial, pattern='^vpn_trial_(vmess|vless|trojan|ssh)$'))
    app.add_handler(CallbackQueryHandler(vpn_extend, pattern='^vpn_extend_(vmess|vless|trojan|ssh)$'))
    app.add_handler(CallbackQueryHandler(vpn_extend_execute, pattern='^vpn_extend_execute_'))
    app.add_handler(CallbackQueryHandler(vpn_auto_random, pattern='^vpn_auto_random$'))
    app.add_handler(CallbackQueryHandler(vpn_auto_telegram, pattern='^vpn_auto_telegram$'))
    app.add_handler(CallbackQueryHandler(vpn_cancel_create, pattern='^vpn_cancel_create$'))
    app.add_handler(CallbackQueryHandler(vpn_extend_select, pattern='^vpn_extend_select_'))
    app.add_handler(CallbackQueryHandler(vpn_extend_handle_digit, pattern='^vpn_extend_digit_'))
    app.add_handler(CallbackQueryHandler(vpn_extend_execute, pattern='^vpn_extend_confirm_'))
    app.add_handler(CallbackQueryHandler(vpn_auto_username, pattern='^vpn_auto_username$'))
    app.add_handler(CallbackQueryHandler(vpn_cancel_create, pattern='^vpn_cancel_create$'))
    app.add_handler(CallbackQueryHandler(vpn_create_custom_start, pattern='^vpn_create_custom_'))
    app.add_handler(CallbackQueryHandler(vpn_handle_digit, pattern='^vpn_digit_'))
    app.add_handler(CallbackQueryHandler(vpn_confirm, pattern='^vpn_confirm_'))
    app.add_handler(CallbackQueryHandler(vpn_list_prev_page, pattern='^vpn_list_prev$'))
    app.add_handler(CallbackQueryHandler(vpn_list_next_page, pattern='^vpn_list_next$'))
    app.add_handler(CallbackQueryHandler(nokos_favorit, pattern='^nokos_favorit$'))
    app.add_handler(CallbackQueryHandler(nokos_favorit_toggle, pattern='^nokos_favorit_toggle_'))
    app.add_handler(CallbackQueryHandler(nokos_favorit_clear, pattern='^nokos_favorit_clear$'))
    app.add_handler(CallbackQueryHandler(nokos_favorit_clear_confirm, pattern='^nokos_favorit_clear_confirm$'))
    app.add_handler(CallbackQueryHandler(nokos_search_reset, pattern='^nokos_search_reset$'))
    app.add_handler(CallbackQueryHandler(admin_list_digiflazz, pattern='^admin_list_digiflazz$'))
    app.add_handler(CallbackQueryHandler(digiflazz_list_show, pattern='^digiflazz_list_show$'))
    app.add_handler(CallbackQueryHandler(digiflazz_prev_page, pattern='^digiflazz_prev$'))
    app.add_handler(CallbackQueryHandler(digiflazz_next_page, pattern='^digiflazz_next$'))
    app.add_handler(CallbackQueryHandler(digiflazz_refresh, pattern='^digiflazz_refresh$'))
    app.add_handler(CallbackQueryHandler(admin_user_management, pattern='^admin_user_management$'))
    app.add_handler(CallbackQueryHandler(user_list, pattern='^user_list$'))
    app.add_handler(CallbackQueryHandler(user_prev_page, pattern='^user_prev$'))
    app.add_handler(CallbackQueryHandler(user_next_page, pattern='^user_next$'))
    app.add_handler(CallbackQueryHandler(user_detail, pattern='^user_detail_'))
    app.add_handler(CallbackQueryHandler(canc_topup, pattern='^canc_topup$'))
    app.add_handler(CallbackQueryHandler(admin_blacklist_menu, pattern='^admin_blacklist$'))
    app.add_handler(CallbackQueryHandler(blacklist_list, pattern='^blacklist_list$'))
    app.add_handler(CallbackQueryHandler(favorit_menu, pattern='^favorit_menu$'))
    app.add_handler(CallbackQueryHandler(favorit_toggle, pattern='^favorit_toggle_'))
    app.add_handler(CallbackQueryHandler(favorit_clear, pattern='^favorit_clear$'))
    app.add_handler(CallbackQueryHandler(admin_list_digiflazz, pattern='^admin_list_digiflazz(_refresh)?$'))
    app.add_handler(CallbackQueryHandler(admin_add_options, pattern='^admin_add_options$'))
    app.add_handler(CallbackQueryHandler(refresh_saldo, pattern='^refresh_saldo$'))
    app.add_handler(CallbackQueryHandler(admin_delete_menu, pattern='^admin_delete$'))
    app.add_handler(CallbackQueryHandler(delete_toggle, pattern='^delete_toggle_'))
    app.add_handler(CallbackQueryHandler(delete_confirm, pattern='^delete_confirm$'))
    app.add_handler(CallbackQueryHandler(delete_prev_page, pattern='^delete_prev$'))
    app.add_handler(CallbackQueryHandler(delete_next_page, pattern='^delete_next$'))
    app.add_handler(CallbackQueryHandler(view_qris, pattern='^view_qris_'))
    app.add_handler(CallbackQueryHandler(show_products_by_provider, pattern='^prov_'))
    app.add_handler(CallbackQueryHandler(prev_page, pattern='^prev_page$'))
    app.add_handler(CallbackQueryHandler(next_page, pattern='^next_page$'))
    app.add_handler(CallbackQueryHandler(cancel, pattern='^cancel$'))
    app.add_handler(CallbackQueryHandler(cek_payment_status, pattern='^cek_payment_'))
    app.add_handler(CallbackQueryHandler(batal_deposit, pattern='^batal_deposit_'))


    app.add_handler(transaksi_conv)
    app.add_handler(add_conv)
    app.add_handler(add_postpaid_conv)
    app.add_handler(add_broadcast_conv)
    app.add_handler(delete_conv)
    app.add_handler(broadcast_conv)
    app.add_handler(postpaid_conv)
    if PAKASIR_AVAILABLE:
        app.add_handler(deposit_conv)
    app.add_handler(digiflazz_conv)
    app.add_handler(add_all_conv)
    app.add_handler(user_topup_conv)
    app.add_handler(add_blacklist_conv)
    app.add_handler(remove_blacklist_conv)
    app.add_handler(user_search_conv)
    app.add_handler(user_minus_conv)
    app.add_handler(feedback_conv)
    app.add_handler(admin_reply_conv)
    app.add_handler(group_conv)
    app.add_handler(edit_product_conv)
    app.add_handler(nokos_conv)
    app.add_handler(nokos_search_conv)
    app.add_handler(recovery_conv)
    app.add_handler(auto_renew_custom_conv)

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, vpn_handle_username))

    app.add_error_handler(error_handler)

    schedule_daily_reset_jobqueue(app)
    
    WIB_VNSTAT = pytz.timezone("Asia/Jakarta")
    now_vnstat = datetime.now(WIB_VNSTAT)

    next_vnstat = now_vnstat.replace(
        hour=VNSTAT_REPORT_HOUR,
        minute=VNSTAT_REPORT_MINUTE,
        second=0,
        microsecond=0
    )

    if next_vnstat <= now_vnstat:
        next_vnstat += timedelta(days=1)

    vnstat_wait = (next_vnstat - now_vnstat).total_seconds()

    print(f"📊 VNStat report dijadwalkan: {next_vnstat.strftime('%Y-%m-%d %H:%M:%S')} WIB")
    print(f"⏳ First VNStat report in {vnstat_wait/3600:.2f} hours")

    app.job_queue.run_once(vnstat_report_loop, when=vnstat_wait, name="vnstat_report_first")
    app.job_queue.run_repeating(vnstat_report_loop, interval=86400, first=vnstat_wait + 86400, name="vnstat_report_repeating")

    app.job_queue.run_repeating(auto_renew_loop, interval=AUTO_RENEW_CHECK_INTERVAL, first=60)
    print(f"✅ Auto-renew loop started (every {AUTO_RENEW_CHECK_INTERVAL} seconds)")

    if app.job_queue:
        app.job_queue.run_repeating(auto_delete_trial_loop, interval=60, first=10)
        print("✅ Auto-delete trial loop started (every 60 seconds)")
    
        app.job_queue.run_repeating(check_expired_accounts_loop, interval=EXPIRED_CHECK_INTERVAL, first=30)
        print(f"✅ Expired accounts check loop started (every {EXPIRED_CHECK_INTERVAL} seconds)")
    else:
        print("⚠️ JobQueue not available, expired notifications disabled")

    if app.job_queue:
        app.job_queue.run_repeating(auto_refund_loop, interval=30, first=10)
        print("✅ Auto-refund loop started (every 30 seconds)")
    else:
        print("⚠️ JobQueue not available, auto-refund disabled")

    app.run_polling()

if __name__ == "__main__":
    main()