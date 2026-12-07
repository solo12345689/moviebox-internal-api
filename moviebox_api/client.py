import requests
import json
import logging
import time
from typing import Optional, Dict, Any
from urllib.parse import urlencode, urlparse
from .utils import (
    generate_tr_signature,
    md5_hex,
    GATEWAY_SECRET_ONLINE,
    get_default_client_info,
    get_user_agent_from_client_info,
    generate_client_token,
    generate_x_client_build,
    random_spoofed_ip,
)
from .auth import MovieBoxAuth

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

HOST_POOL = [
    "https://apig.inmoviebox.com",
    "https://api6.aoneroom.com",
    "https://api5.aoneroom.com",
    "https://api4.aoneroom.com",
    "https://api4sg.aoneroom.com",
    "https://api3.aoneroom.com",
    "https://api6sg.aoneroom.com",
    "https://api.inmoviebox.com",
]
RETRY_STATUS_CODES = {403, 406, 407, 429, 500, 502, 503, 504}

class MovieBoxClient:
    BASE_URL = HOST_POOL[0]

    def __init__(self, auth: Optional[MovieBoxAuth] = None):
        if auth is None:
            auth = MovieBoxAuth()
        self.auth = auth
        self._active_host_idx = 0
        self._spoofed_ip = random_spoofed_ip()
        self.session = requests.Session()
        # Android app headers
        self.session.headers.update({
            "User-Agent": "okhttp/4.11.0",
            "Accept-Encoding": "gzip",
            "Content-Type": "application/json;charset=UTF-8",
            "Connection": "Keep-Alive"
        })

    def get_auth_headers(self, timestamp: str, base_url: Optional[str] = None) -> Dict[str, str]:
        """Provides consistent headers matching the MovieBox app's security model."""
        ts_int = int(timestamp) if timestamp.isdigit() else int(time.time() * 1000)
        build_tag = generate_x_client_build(ts_int)
        raw_info = self.auth.client_info or get_default_client_info()
        ua = get_user_agent_from_client_info(raw_info)
        client_info = {k: v for k, v in raw_info.items() if not k.startswith("_")}
        client_info["X-Client-Build"] = build_tag

        headers = {
            "User-Agent": ua,
            "Accept": "application/json",
            "X-M-Version": str(client_info.get("version_name", "4.0.01.0813.03")),
            "Referer": f"{base_url or self.BASE_URL}/",
            "X-Sign-Version": "2.0",
            "X-Client-Token": generate_client_token(),
            "X-Client-Build": build_tag,
            "X-Client-Info": json.dumps(client_info, separators=(",", ":")),
            "X-Client-Status": "0",
            "X-Play-Mode": "2",
            "X-Forwarded-For": self._spoofed_ip,
        }
        # Fixed appid to match gateway_sdk initialization parameter and removed appkey (which causes 440)
        headers["appid"] = "4U01pxRu278GqCZKY9"
        headers["region"] = "IN"
        headers["lang"] = "en"
        headers["os"] = "android"
        headers["X-Timestamp"] = timestamp
        return headers

    def request_otp(self, account: str, auth_type: int = 1, type: int = 1):
        """
        Requests an OTP for login or registration.
        POST /wefeed-mobile-bff/user-api/get-sms-code
        type: 1 = Register, 2 = Login, 3 = Reset Password
        """
        payload = {
            "package_name": "com.community.oneroom",
            "authType": auth_type, # 1=Mail, 0=Phone
            "type": type 
        }
        if "@" in account:
            payload["mail"] = account
            payload["authType"] = 1
        else:
            payload["phone"] = account
            payload["authType"] = 0
            
        res = self.request("POST", "/wefeed-mobile-bff/user-api/get-sms-code", data=payload)
        logger.info(f"OTP Response: {res}")
        
        # API might return code 0 or 200 for success
        if res.get("code") in [200, 0]:
            return {"status": "success", "msg": res.get("msg") or "OTP Sent"}
        
        return {"status": "error", "message": res.get("msg") or "Failed to send OTP", "res": res}

    def visitor_login(self) -> Dict[str, Any]:
        """
        Dynamically authenticates as guest via official visitor-login.
        POST /wefeed-mobile-bff/user-api/visitor-login
        """
        res = self.request("POST", "/wefeed-mobile-bff/user-api/visitor-login", data={})
        if res.get("code") == 0 and "data" in res:
            data = res["data"]
            token = data.get("token")
            user_id = str(data.get("userId") or data.get("uid") or "")
            if token:
                self.auth.update_session(token, user_id=user_id)
                logger.info(f"Dynamic visitor-login acquired fresh token for user: {user_id}")
                return {"status": "success", "token": token, "user_id": user_id}
        return {"status": "error", "message": res.get("msg") or res.get("message") or "visitor-login failed", "res": res}

    def login(self, account: str, password: str, auth_type: int = 1):
        hashed_pwd = md5_hex(password)
        payload = {
            "password": hashed_pwd,
            "package_name": "com.community.oneroom",
            "authType": auth_type,
            "type": 0
        }
        
        if "@" in account:
            payload["mail"] = account
            payload["authType"] = 1
        else:
            payload["phone"] = account
            payload["authType"] = 0
            
        res = self.request("POST", "/wefeed-mobile-bff/user-api/login", data=payload)
        logger.info(f"Login Response: {res}")
        
        if res.get("code") in [200, 0] and "data" in res:
            data = res["data"]
            token = data.get("token")
            user_id = data.get("userId")
            if token:
                self.auth.update_session(token, user_id, data)
                self.auth.is_guest_mode = False
                return {"status": "success", "user": data}
            
        msg = res.get("msg") or "Unknown API Error"
        return {"status": "error", "message": msg, "res": res}

    def register(self, account: str, password: str, otp: str, auth_type: int = 1):
        """
        Official Register Flow with OTP:
        POST /wefeed-mobile-bff/user-api/register
        """
        hashed_pwd = md5_hex(password)
        payload = {
            "password": hashed_pwd,
            "verificationCode": otp,
            "package_name": "com.community.oneroom",
            "authType": auth_type,
            "type": 1 # For register, type is likely 1
        }
        
        if "@" in account:
            payload["mail"] = account
            payload["authType"] = 1
        else:
            payload["phone"] = account
            payload["authType"] = 0
            
        res = self.request("POST", "/wefeed-mobile-bff/user-api/register", data=payload)
        logger.info(f"Register Response: {res}")
        
        if res.get("code") in [200, 0] and "data" in res:
            data = res["data"]
            token = data.get("token")
            user_id = data.get("userId")
            if token:
                 self.auth.update_session(token, user_id, data)
            self.auth.is_guest_mode = False
            return {"status": "success", "user": data}
            
        msg = res.get("msg") or "Registration Failed"
        return {"status": "error", "message": msg, "res": res}

    def logout(self):
        self.auth.login_guest()
        return {"status": "success"}

    def convert_domains(self, domains=None):
        """
        Uses the Global Server Load Balancer (GSLB) to find working mirrors.
        This is the "Phase 5" ultimate failover.
        """
        if domains is None:
            domains = [urlparse(self.BASE_URL).netloc]
            
        from .utils import generate_gslb_sign, sha256_hex
        
        # Pin device info for GSLB stability
        package_name = "com.community.oneroom"
        device_id = "868203051234567" # Match test script
        key = sha256_hex(device_id)
        
        # Build payload in exact Smali order
        payload = {
            "appId": package_name,
            "key": key,
            "oldKey": "",
            "domains": domains,
            "mcc": "404",
            "locale": "IN",
            "language": "en",
            "model": "SM-S918B"
        }
        
        headers = {
            "accept": "*/*",
            "Content-Type": "application/json",
            "X-Gslb-Sign": generate_gslb_sign(package_name, device_id),
            "User-Agent": "okhttp/4.11.0"
        }
        
        # Official app uses compact JSON for GSLB
        body = json.dumps(payload, separators=(',', ':'))
        
        try:
            url = "https://gslb.shalltry.com/gslb/domain/convert"
            logger.info(f"Pinging GSLB for domains: {domains}")
            res = requests.post(url, data=body, headers=headers, timeout=10)
            data = res.json()
            if data.get("code") == 0 and "data" in data:
                # Return the map of original -> converted domains
                conv_map = data["data"]
                logger.info(f"GSLB Conversion Result: {conv_map}")
                return conv_map
            else:
                logger.error(f"GSLB API Error: {data}")
        except Exception as e:
            logger.error(f"GSLB Conversion failed: {e}")
            if 'res' in locals():
                 logger.error(f"Raw Response: {res.text}")
            
        return {}

    def _send_to_host(
        self,
        base_url: str,
        method: str,
        endpoint: str,
        params: Dict,
        body_str: str,
        timeout: int,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> requests.Response:
        parsed_base = urlparse(base_url)
        req_params = dict(params)
        if "host" not in req_params:
            req_params["host"] = parsed_base.netloc

        url = f"{base_url}{endpoint}"
        timestamp = int(time.time() * 1000)
        headers = self.get_auth_headers(str(timestamp), base_url=base_url)
        # Merge with auth class (token/client status), preserving X-Client-Build inside X-Client-Info
        auth_headers = self.auth.get_auth_headers()
        build_client_info = headers.get("X-Client-Info")
        headers.update(auth_headers)
        if build_client_info:
            headers["X-Client-Info"] = build_client_info
        if extra_headers:
            headers.update(extra_headers)

        headers["Content-Type"] = "application/json;charset=UTF-8"
        headers["Host"] = parsed_base.netloc

        sorted_keys = sorted(req_params.keys())
        query_str = "&".join([f"{k}={req_params[k]}" for k in sorted_keys])
        sig_url = f"{url}?{query_str}"

        headers["x-tr-signature"] = generate_tr_signature(method, sig_url, body_str, timestamp=timestamp)
        if body_str:
            headers["Content-Length"] = str(len(body_str.encode("utf-8")))

        response = self.session.request(
            method=method,
            url=url,
            params=req_params,
            data=body_str if method.upper() in ["POST", "PUT"] else None,
            headers=headers,
            timeout=timeout,
        )

        # --- SMART PATH HEALING ---
        # If we get a 404, we might be using the wrong prefix for this specific edge node
        if response.status_code == 404 or "404 page not found" in response.text:
            if "/wefeed-mobile-bff" in endpoint:
                alt_endpoint = endpoint.replace("/wefeed-mobile-bff", "")
            else:
                alt_endpoint = "/wefeed-mobile-bff" + endpoint

            if alt_endpoint:
                logger.info(f"Retrying with HEALED path: {alt_endpoint}")
                url_alt = f"{base_url}{alt_endpoint}"
                headers_alt = headers.copy()
                headers_alt["x-tr-signature"] = generate_tr_signature(
                    method, f"{url_alt}?{query_str}", body_str, timestamp=timestamp
                )
                response = self.session.request(
                    method=method,
                    url=url_alt,
                    params=req_params,
                    data=body_str if method.upper() in ["POST", "PUT"] else None,
                    headers=headers_alt,
                    timeout=timeout,
                )

        return response

    def request(self, method: str, endpoint: str, params: Optional[Dict] = None, data: Any = None, **kwargs) -> Dict:
        if params is None:
            params = {}

        body_str = ""
        if data is not None:
            body_str = json.dumps(data, separators=(',', ':'))

        timeout = kwargs.get("timeout", 15)
        extra_headers = kwargs.get("headers")
        start_idx = self._active_host_idx
        last_error: Optional[Exception] = None
        response: Optional[requests.Response] = None

        for offset in range(len(HOST_POOL)):
            idx = (start_idx + offset) % len(HOST_POOL)
            base_url = HOST_POOL[idx]
            try:
                resp = self._send_to_host(
                    base_url, method, endpoint, params, body_str, timeout, extra_headers=extra_headers
                )

                # Dynamic Token Refresh via x-user header (allocates guest/refreshed tokens)
                for k, v in resp.headers.items():
                    if k.lower() == "x-user":
                        try:
                            user_data = json.loads(v)
                            token = user_data.get("token")
                            user_id = user_data.get("userId")
                            if token:
                                logger.info(f"Dynamically updated session token from response header: {token[:30]}... UID: {user_id}")
                                self.auth.update_session(token, user_id, user_data)
                        except Exception as ex:
                            logger.error(f"Failed to parse x-user header: {ex}")
                        break

                if resp.status_code in RETRY_STATUS_CODES:
                    logger.warning(f"Host {base_url} returned {resp.status_code} for {endpoint}; failing over...")
                    self._active_host_idx = (idx + 1) % len(HOST_POOL)
                    if resp.status_code == 429:
                        retry_after = resp.headers.get("Retry-After", "")
                        delay = min(float(retry_after), 3.0) if retry_after.isdigit() else 0.4
                        time.sleep(delay)
                    response = resp
                    continue

                self._active_host_idx = idx
                self.BASE_URL = base_url
                response = resp
                break
            except Exception as e:
                logger.warning(f"Host {base_url} request exception for {endpoint}: {e}")
                self._active_host_idx = (idx + 1) % len(HOST_POOL)
                last_error = e

        if response is None:
            logger.error(f"All hosts exhausted for {endpoint}: {last_error}")
            return {"code": 500, "msg": str(last_error) if last_error else "All hosts exhausted"}

        # Auto-refresh guest session once on 401/403 (excluding visitor-login itself)
        if (
            response.status_code in (401, 403)
            and self.auth.is_guest_mode
            and "visitor-login" not in endpoint
            and not kwargs.get("_retried_auth")
        ):
            logger.info("Refreshing guest session via visitor-login after 401/403...")
            if self.visitor_login().get("status") == "success":
                return self.request(method, endpoint, params=params, data=data, _retried_auth=True, **kwargs)

        # Gracefully handle non-JSON responses (e.g. "ok")
        try:
            return response.json()
        except json.JSONDecodeError:
            text = response.text
            logger.error(f"Failed to decode JSON from {endpoint}. Status: {response.status_code}. Text: {text[:500]}")
            if text.lower() == "ok":
                return {"code": 0, "msg": "ok", "data": {}}
            return {"code": 1, "msg": f"Server Error: {text[:50]}", "data": {}}
