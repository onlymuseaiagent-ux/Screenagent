"""Desktop public-client OAuth with PKCE, loopback callback and verified OIDC identity."""

import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
import secrets
from time import monotonic, time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request
import uuid
import webbrowser

from .transport import ProviderError, send
from .vault import Vault, verify_signature

SERVICES = {"chatgpt": "ChatGPT", "vertex": "Google Cloud"}
RESOURCE = "https://api.openai.com/v1"
PLAN = "chatgpt.tokens.use.direct"
CLOUD = "https://www.googleapis.com/auth/cloud-platform"
DYNAMIC = "dynamic_agent_client"
AUTH = {"chatgpt": "https://auth.openai.com/api/accounts/authorize",
        "vertex": "https://accounts.google.com/o/oauth2/v2/auth"}
TOKEN = {"chatgpt": "https://auth.openai.com/api/accounts/oauth/token",
         "vertex": "https://oauth2.googleapis.com/token"}
REVOKE = {"chatgpt": "https://auth.openai.com/api/accounts/oauth/revoke",
          "vertex": "https://oauth2.googleapis.com/revoke"}
JWKS = {"chatgpt": "https://auth.openai.com/.well-known/jwks.json",
        "vertex": "https://www.googleapis.com/oauth2/v3/certs"}
ISSUER = {"chatgpt": ("https://auth.openai.com",),
          "vertex": ("https://accounts.google.com", "accounts.google.com")}


def google_config(path):
    try:
        with open(path, "rb") as file:
            config = json.loads(file.read(65536))["installed"]
        client, project, secret = (config[k] for k in ("client_id", "project_id", "client_secret"))
        if (re.fullmatch(r"[\w.-]+\.apps\.googleusercontent\.com", client, re.ASCII)
                and re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project)
                and isinstance(secret, str) and secret):
            return {"client": client, "project": project, "secret": secret}
    except (OSError, KeyError, ValueError, TypeError):
        pass
    raise ProviderError("Google Cloud 데스크톱 앱용 OAuth JSON 파일을 확인하세요.")


def _decode(value):
    if not re.fullmatch("[A-Za-z0-9_-]+", value):
        raise ValueError
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def identity(provider, token, client, nonce, cancel):
    try:
        header, claims, signature = token.split(".")
        meta = json.loads(_decode(header))
        if meta["alg"] != "RS256" or not meta["kid"] or meta.get("crit"):
            raise ValueError
        keys = send(SERVICES[provider], Request(JWKS[provider]), cancel)["keys"]
        key, = [k for k in keys if k["kid"] == meta["kid"] and k["kty"] == "RSA"
                and k.get("use", "sig") == "sig" and k.get("alg", "RS256") == "RS256"]
        digest = hashlib.sha256((header + "." + claims).encode("ascii")).digest()
        if not verify_signature(_decode(key["n"]), _decode(key["e"]), digest, _decode(signature)):
            raise ValueError
        info = json.loads(_decode(claims))
        aud = info["aud"]
        audiences = [aud] if isinstance(aud, str) else aud
        if (info["iss"] not in ISSUER[provider] or not isinstance(audiences, list)
                or client not in audiences or info.get("azp", client) != client
                or (len(audiences) > 1 and info.get("azp") != client)
                or not isinstance(info["exp"], int) or info["exp"] <= time()
                or info.get("iat", 0) > time() + 60 or info.get("nbf", 0) > time() + 60
                or not hmac.compare_digest(info["nonce"], nonce)
                or not isinstance(info["sub"], str) or not info["sub"]):
            raise ValueError
        return info["sub"], str(info.get("email") or "계정")[:128]
    except (TypeError, ValueError, IndexError, AttributeError, KeyError):
        raise ProviderError("로그인 서명이나 계정 정보를 확인할 수 없습니다.") from None


def callback(query, state, client):
    fields = parse_qs(query, keep_blank_values=True, max_num_fields=25)
    if fields.get("state") != [state]:
        return None
    if "error" in fields:
        raise ProviderError("로그인 요청이 거절되었거나 취소되었습니다.")
    codes = fields.get("code", [])
    clients = fields.get("client_id", [client])
    if (len(codes) != 1 or not codes[0] or len(clients) != 1 or clients[0] == DYNAMIC
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,512}", clients[0])
            or client != DYNAMIC and clients[0] != client):
        raise ProviderError("로그인 응답의 앱 ID 또는 승인 코드가 올바르지 않습니다.")
    return codes[0], clients[0]


def authorize(provider, config, host, cancel):
    state, nonce, verifier = (secrets.token_urlsafe(40) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    client = config.get("client", DYNAMIC)
    result = None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def setup(self):
            self.request.settimeout(2)
            super().setup()

        def do_GET(self):
            nonlocal result
            try:
                parts = urlsplit(self.path)
                if (self.headers.get("Host") == address and parts.path == "/auth/callback"
                        and not parts.scheme and not parts.netloc and len(self.path) < 16384):
                    result = callback(parts.query, state, client)
            except ProviderError as error:
                result = error
            except ValueError:
                pass
            ok = isinstance(result, tuple)
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(("Screenagent에서 로그인 결과를 확인하세요." if ok else
                              "로그인 요청을 확인하지 못했습니다.").encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.2
        address = f"127.0.0.1:{server.server_port}"
        redirect = f"http://{address}/auth/callback"
        params = dict(client_id=client, response_type="code", redirect_uri=redirect,
                      state=state, nonce=nonce, code_challenge_method="S256", code_challenge=challenge)
        if provider == "chatgpt":
            params.update(scope=f"openid profile email offline_access resource.invoke {PLAN}",
                          resource=RESOURCE, ext_agent_host_id=host)
            if client == DYNAMIC:
                params["agent_name_hint"] = "Screenagent"
            elif config.get("session"):
                params["id_token_hint"] = config["session"]["id_token"]
        else:
            params.update(scope=f"openid email {CLOUD}", access_type="offline", prompt="select_account consent")
        if cancel.is_set() or not webbrowser.open(AUTH[provider] + "?" + urlencode(params)):
            raise ProviderError("기본 브라우저를 열 수 없습니다.")
        until = monotonic() + 180
        while result is None and monotonic() < until and not cancel.is_set():
            server.handle_request()
    if not result or cancel.is_set():
        raise ProviderError("로그인이 취소되었거나 대기 시간이 지났습니다.")
    if isinstance(result, Exception):
        raise result
    code, issued = result
    return issued, nonce, dict(grant_type="authorization_code", code=code,
                               code_verifier=verifier, redirect_uri=redirect)


def exchange(provider, config, params, cancel, previous=None):
    params = dict(params, client_id=config["client"])
    if provider == "chatgpt":
        params["resource"] = RESOURCE
    else:
        params["client_secret"] = config["secret"]
    req = Request(TOKEN[provider], data=urlencode(params).encode())
    reply = send(SERVICES[provider], req, cancel)
    old = previous or {}
    scope = reply.get("scope", old.get("scope", ""))
    needed = PLAN if provider == "chatgpt" else CLOUD
    if not isinstance(scope, str) or needed not in scope.split():
        raise ProviderError("계정에 모델 사용 권한이 없습니다. 권한을 확인한 뒤 다시 연결하세요.")
    access = reply.get("access_token")
    refresh = reply.get("refresh_token", old.get("refresh"))
    id_token = old.get("id_token") if previous else reply.get("id_token")
    lifetime = reply.get("expires_in")
    if (not all(isinstance(x, str) and x for x in (access, refresh, id_token))
            or not isinstance(lifetime, int) or lifetime <= 0
            or str(reply.get("token_type", "")).lower() != "bearer"):
        raise ProviderError("로그인 유지 권한과 계정 응답을 확인하세요.")
    return dict(access=access, refresh=refresh, id_token=id_token,
                expires=time() + lifetime, scope=scope)


class Accounts:
    def __init__(self, vault=None):
        self.vault = vault or Vault()

    def profiles(self, provider):
        with self.vault.edit() as db:
            return [(pid, f"{item['email']} · {item.get('project', '')} {pid[:6]}", bool(item.get("session")))
                    for pid, item in db["profiles"].items() if item["provider"] == provider]

    def login(self, provider, pid, config, cancel):
        with self.vault.edit() as db:
            host = db["host"]
            item = db["profiles"][pid].copy() if pid else dict(config, provider=provider)
        if item["provider"] != provider or (provider == "vertex" and not item.get("project")):
            raise ProviderError("다시 연결할 계정을 확인하세요.")
        client, nonce, params = authorize(provider, item, host, cancel)
        item["client"] = client
        session = exchange(provider, item, params, cancel)
        subject, email = identity(provider, session["id_token"], client, nonce, cancel)
        if pid and subject != item["sub"]:
            raise ProviderError("선택한 계정과 다릅니다. 새 계정으로 추가하세요.")
        with self.vault.edit() as db:
            if cancel.is_set() or (pid and db["profiles"][pid] != item):
                raise ProviderError("로그인이 중단되었습니다. 다시 시도하세요.")
            pid = pid or uuid.uuid4().hex
            item.update(session=session, sub=subject, email=email)
            db["profiles"][pid] = item
        return pid

    def access(self, provider, pid, cancel):
        with self.vault.edit() as db:
            item = db["profiles"].get(pid, {})
            session = item.get("session")
            if not session or item["provider"] != provider:
                raise ProviderError("설정에서 선택한 계정에 로그인하세요.")
            if session["expires"] < time() + 90:
                session = exchange(provider, item, dict(grant_type="refresh_token",
                                   refresh_token=session["refresh"]), cancel, session)
                item["session"] = session
            return session["access"], item.get("project")

    def logout(self, pid, cancel):
        with self.vault.edit() as db:
            item = db["profiles"][pid]
            provider = item["provider"]
            session = item.pop("session", None)
        if not session:
            return True
        data = dict(token=session["refresh"])
        if provider == "chatgpt":
            data.update(token_type_hint="refresh_token", client_id=item["client"])
        for delay in (0, 1, 2):
            if cancel.wait(delay):
                break
            try:
                send(SERVICES[provider], Request(REVOKE[provider], data=urlencode(data).encode()),
                     cancel, empty=True)
                return True
            except ProviderError:
                continue
        return False
