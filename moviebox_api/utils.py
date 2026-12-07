import hashlib
import hmac
import base64
import time
import json
import random
from typing import Union, Optional
from urllib.parse import urlparse, parse_qsl, urlencode, quote
import logging
logger = logging.getLogger(__name__)

GATEWAY_SECRET_ONLINE = "76iRl07s0xSN9jqmEWAt79EBJZulIQIsV64FZr2O"
STOCK_CERT_SHA256 = "03d4b741632d136bc23e2de4c6adcdb7712f1980b619c183221801730bbd0410"
BUILD_TAG_SALT = "oneroom"
SIGNATURE_BODY_MAX_BYTES = 102_400

def md5_hex(data: Union[str, bytes]) -> str:
    """Calculates MD5 hash of string or bytes and returns hex string."""
    if not data:
        return ""
    if isinstance(data, str):
        data = data.encode('utf-8')
    return hashlib.md5(data).hexdigest()

def sha256_hex(data: Union[str, bytes]) -> str:
    """Calculates SHA256 hash of string or bytes and returns hex string."""
    if not data:
        return ""
    if isinstance(data, str):
        data = data.encode('utf-8')
    return hashlib.sha256(data).hexdigest()

def generate_client_token() -> str:
    """
    Generates the X-Client-Token used for anonymous requests.
    Format: <timestamp>,<md5(reversed_timestamp)>
    """
    ts = str(int(time.time() * 1000))
    reversed_ts = ts[::-1]
    return f"{ts},{md5_hex(reversed_ts)}"

def generate_x_client_build(timestamp: Optional[int] = None) -> str:
    """
    Generates the X-Client-Build header/field matching the official app's cert-salted stamp.
    Format: <stamp>.<md5(cert_sha256 + "oneroom" + stamp)>
    """
    if timestamp is None:
        timestamp = int(time.time() * 1000)
    rand_part = random.randint(0, 999)
    stamp = f"{timestamp // 1000}{timestamp % 1000:03d}000{rand_part}"
    tag_hash = md5_hex(f"{STOCK_CERT_SHA256}{BUILD_TAG_SALT}{stamp}")
    return f"{stamp}.{tag_hash}"

def random_spoofed_ip() -> str:
    """Returns a randomized IPv4 address for X-Forwarded-For."""
    prefixes = [
        "103.241", "49.36", "117.195", "106.198", "122.162",
        "157.32", "182.70", "103.58", "27.60", "59.90",
    ]
    prefix = random.choice(prefixes)
    return f"{prefix}.{random.randint(1, 253)}.{random.randint(1, 253)}"

def generate_tr_signature(method: str, url: str, body_data: str = "", timestamp: int = None) -> str:
    """
    Generates the x-tr-signature for the MovieBox API Gateway.
    
    Canonical String Format:
    METHOD\nAccept\nContent-Type\nContent-Length\ntimestamp\nbodyMD5\npath?sorted_query
    """
    if timestamp is None:
        timestamp = int(time.time() * 1000)
    
    parsed_url = urlparse(url)
    path = parsed_url.path
    
    # Extract and sort query parameters
    query_params = parse_qsl(parsed_url.query, keep_blank_values=True)
    if query_params:
        # GatewayInterceptor decodes keys/values and sorts by key
        query_params.sort(key=lambda x: x[0])
        # Manually join with '=' and '&' without encoding (app does this after decoding)
        query_string = "&".join([f"{k}={v}" for k, v in query_params])
        resource = f"{path}?{query_string}"
    else:
        resource = path
        
    # Truncate body at 0x19000 (102400) bytes for MD5, using byte length for Content-Length
    body_bytes = body_data.encode('utf-8') if body_data else b""
    body_for_md5 = body_bytes[:SIGNATURE_BODY_MAX_BYTES]
    body_md5 = md5_hex(body_for_md5) if body_bytes else ""
    
    # Standard headers for canonical string
    accept = "application/json"
    content_type = "application/json;charset=UTF-8"
    content_length = str(len(body_bytes)) if body_bytes else ""
    
    canonical_list = [
        method.upper(),
        accept,
        content_type,
        content_length,
        str(timestamp),
        body_md5,
        resource
    ]
    canonical_string = "\n".join(canonical_list)
    logger.info(f"CANONICAL STRING:\n{canonical_string}")
    
    # App base64 decodes the secret key (Online Secret)
    key = base64.b64decode(GATEWAY_SECRET_ONLINE)
    h = hmac.new(key, canonical_string.encode('utf-8'), hashlib.md5)
    
    # App base64 encodes the binary signature result
    signature_b64 = base64.b64encode(h.digest()).decode('utf-8')
    
    return f"{timestamp}|2|{signature_b64}"

def get_default_client_info() -> dict:
    """Returns randomized device metadata matching MovieBox-Tui's Redmi/Android profile."""
    android_versions = [
        ("9", "PQ3A.190605.03081104"),
        ("10", "QP1A.191005.007.A3"),
        ("11", "RP1A.200720.011"),
        ("12", "S1B.220414.015"),
        ("13", "TQ2A.230405.003"),
    ]
    redmi_devices = [
        ("23078RKD5C", "Redmi"),
        ("2201117TY", "Redmi"),
        ("2201117TG", "Redmi"),
        ("22101316G", "Redmi"),
        ("21121210G", "Redmi"),
        ("M2012K11AG", "Redmi"),
        ("M2007J20CG", "Redmi"),
    ]
    version_codes = [50020117, 50020118, 50020119, 50020120, 50020121]
    network_types = ["NETWORK_WIFI", "NETWORK_MOBILE"]
    timezones = [
        "Asia/Kolkata",
        "Asia/Shanghai",
        "Asia/Tokyo",
        "America/New_York",
        "Europe/London",
    ]

    os_ver, build_id = random.choice(android_versions)
    model, brand = random.choice(redmi_devices)
    version_code = random.choice(version_codes)
    device_id = "".join(random.choices("0123456789abcdef", k=32))
    gaid = (
        f"{''.join(random.choices('0123456789abcdef', k=8))}-"
        f"{''.join(random.choices('0123456789abcdef', k=4))}-"
        f"{''.join(random.choices('0123456789abcdef', k=4))}-"
        f"{''.join(random.choices('0123456789abcdef', k=4))}-"
        f"{''.join(random.choices('0123456789abcdef', k=12))}"
    )

    return {
        "package_name": "com.community.oneroom",
        "version_name": "4.0.01.0813.03",
        "version_code": version_code,
        "os": "android",
        "os_version": os_ver,
        "install_ch": "ps",
        "device_id": device_id,
        "install_store": "ps",
        "gaid": gaid,
        "brand": brand,
        "model": model,
        "system_language": "en",
        "net": random.choice(network_types),
        "region": "US",
        "timezone": random.choice(timezones),
        "sp_code": "40401",
        "X-Play-Mode": "2",
        "_build_id": build_id,
    }


def get_user_agent_from_client_info(client_info: dict) -> str:
    """Builds the Cronet User-Agent string matching MovieBox-Tui."""
    version_code = client_info.get("version_code", 50020121)
    os_ver = client_info.get("os_version", "13")
    model = client_info.get("model", "23078RKD5C")
    build_id = client_info.get("_build_id", "TQ2A.230405.003")
    return (
        f"com.community.oneroom/{version_code} "
        f"(Linux; U; Android {os_ver}; en_US; {model}; Build/{build_id}; Cronet/135.0.7012.3)"
    )

def generate_gslb_sign(package_name: str, device_id: str) -> str:
    """
    Generates the X-Gslb-Sign for the Global Server Load Balancer.
    Formula: sha256(packageName + sha256(deviceId))
    """
    key = sha256_hex(device_id)
    return sha256_hex(package_name + key)
