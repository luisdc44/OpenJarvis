"""Owner-only Microsoft Graph previews, separate from model context."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

BASE = "/v1/connectors/microsoft"
CALLBACK = BASE + "/oauth/callback"
LOGIN = "https://login.microsoftonline.com/common/oauth2/v2.0"
GRAPH = "https://graph.microsoft.com/v1.0/me"
SCOPES = "offline_access User.Read Mail.Read Calendars.Read Files.Read"
COOKIE = "__Host-oj-ms"
PRIVATE = {"Cache-Control": "no-store"}
TTL = 600


def _private(data):
    return JSONResponse(data, headers=PRIVATE)


def _owner(request: Request) -> None:
    if not getattr(request.state, "authenticated_ms_owner", False):
        raise HTTPException(403, "Solo el propietario puede consultar Microsoft.")


def _json(response: httpx.Response) -> dict:
    if response.status_code in (400, 401, 403):
        raise HTTPException(403, "Revisa los permisos o vuelve a conectar la cuenta.")
    if response.status_code == 429:
        raise HTTPException(429, "Microsoft pide esperar antes de volver a consultar.")
    if not response.is_success:
        raise HTTPException(502, "Microsoft no pudo completar la consulta.")
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid Microsoft response")
    return data


def _query(section: str):
    if section == "mail":
        return "/mailFolders/inbox/messages", {
            "$select": "subject,from,receivedDateTime,isRead",
            "$orderby": "receivedDateTime desc",
            "$top": 10,
        }
    if section == "calendar":
        now = datetime.now(timezone.utc)
        return "/calendar/calendarView", {
            "startDateTime": now.isoformat(),
            "endDateTime": (now + timedelta(days=7)).isoformat(),
            "$select": "subject,start,end,isAllDay",
            "$orderby": "start/dateTime",
            "$top": 10,
        }
    if section == "files":
        return "/drive/root/children", {
            "$select": "name,lastModifiedDateTime,folder",
            "$top": 20,
        }
    raise HTTPException(404, "Consulta no disponible.")


def _preview(section: str, item: dict) -> dict:
    if section == "mail":
        sender = (item.get("from") or {}).get("emailAddress") or {}
        return {
            "title": item.get("subject") or "(Sin asunto)",
            "detail": sender.get("address") or "",
            "date": item.get("receivedDateTime"),
            "unread": item.get("isRead") is False,
        }
    if section == "calendar":
        start = item.get("start") or {}
        # Graph defaults to UTC. Do not guess the offset for other zones.
        date = start.get("dateTime") or ""
        if date and start.get("timeZone") == "UTC" and not date.endswith("Z"):
            date = date.split(".")[0] + "Z"
        return {
            "title": item.get("subject") or "(Sin título)",
            "detail": "Todo el día" if item.get("isAllDay") else "",
            "date": date,
        }
    return {
        "title": item["name"],
        "detail": "Carpeta" if "folder" in item else "Archivo",
        "date": item.get("lastModifiedDateTime"),
    }


class Microsoft:
    """Single-process store for the server's single owner, with many logins."""

    def __init__(self, origin, client_id, secret, key, home, pem_file=""):
        from cryptography.fernet import Fernet

        parsed = urlsplit(origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or origin != "https://" + parsed.netloc
            or not all((client_id, key, home))
            or bool(secret) == bool(pem_file)
        ):
            raise ValueError("Invalid Microsoft configuration")
        self.origin = origin
        self.redirect = origin + CALLBACK
        self.client_id = client_id
        self.secret = secret
        self.certificate = None
        if pem_file:
            from openjarvis.server.microsoft_certificate import MicrosoftCertificate

            self.certificate = MicrosoftCertificate(pem_file)
        self.box = Fernet(key)
        self.directory = Path(home) / "data" / "microsoft"
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.file = self.directory / "accounts.enc"
        self.lock = threading.Lock()
        self.flow_lock = threading.Lock()
        self.pending = {}

    def begin(self):
        state = secrets.token_urlsafe(32)
        binding = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        with self.flow_lock:
            now = time.monotonic()
            self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
            if len(self.pending) >= 32:
                raise HTTPException(429, "Demasiados inicios de sesión pendientes.")
            self.pending[state] = (now + TTL, binding, verifier)
        url = (
            LOGIN
            + "/authorize?"
            + urlencode(
                {
                    "client_id": self.client_id,
                    "response_type": "code",
                    "response_mode": "form_post",
                    "redirect_uri": self.redirect,
                    "prompt": "select_account",
                    "scope": SCOPES,
                    "state": state,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
        )
        result = _private({"url": url})
        result.set_cookie(
            COOKIE, binding, max_age=TTL, secure=True, httponly=True, samesite="none"
        )
        return result

    def consume(self, state, binding):
        with self.flow_lock:
            flow = self.pending.get(state)
            if (
                not flow
                or flow[0] <= time.monotonic()
                or not secrets.compare_digest(flow[1].encode(), binding.encode())
            ):
                raise HTTPException(400, "Autorización caducada o inválida.")
            del self.pending[state]
            return flow[2]

    def load(self):
        if not self.file.exists():
            return {}
        items = json.loads(self.box.decrypt(self.file.read_bytes()))
        if not isinstance(items, dict):
            raise ValueError("Invalid account store")
        return items

    def save(self, items):
        ciphertext = self.box.encrypt(json.dumps(items).encode())
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as tmp:
            try:
                tmp.write(ciphertext)
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                os.replace(tmp.name, self.file)
            finally:
                Path(tmp.name).unlink(missing_ok=True)

    def token(self, client, **grant):
        endpoint = LOGIN + "/token"
        credentials = (
            self.certificate.credentials(self.client_id, endpoint)
            if self.certificate
            else {"client_secret": self.secret}
        )
        data = _json(
            client.post(
                endpoint,
                data={
                    "client_id": self.client_id,
                    **credentials,
                    "scope": SCOPES,
                    **grant,
                },
            )
        )
        if not data.get("access_token"):
            raise ValueError("Missing access token")
        return data

    @staticmethod
    def profile(client, access):
        profile = _json(
            client.get(
                GRAPH,
                params={"$select": "id,mail,userPrincipalName"},
                headers={"Authorization": "Bearer " + access},
            )
        )
        label = profile.get("mail") or profile.get("userPrincipalName")
        if not label or not profile.get("id"):
            raise ValueError("Missing account identity")
        return profile["id"], label

    def connect(self, code, verifier):
        with httpx.Client(timeout=15, follow_redirects=False) as client:
            data = self.token(
                client,
                grant_type="authorization_code",
                code=code,
                redirect_uri=self.redirect,
                code_verifier=verifier,
            )
            oid, label = self.profile(client, data["access_token"])
            refresh = data.get("refresh_token")
            if not refresh:
                raise ValueError("Missing refresh token")
        with self.lock:
            items = self.load()
            key = next(
                (k for k, v in items.items() if v["oid"] == oid),
                secrets.token_hex(16),
            )
            items[key] = {"oid": oid, "label": label, "refresh": refresh}
            self.save(items)

    def accounts(self):
        with self.lock:
            items = self.load()
            return [{"id": k, "label": a["label"]} for k, a in items.items()]

    def remove(self, key):
        with self.lock:
            items = self.load()
            if key not in items:
                raise HTTPException(404, "Cuenta desconocida.")
            del items[key]
            self.save(items)
            return {"removed": True}

    def read(self, key, section):
        # Validate the entire request before accessing credentials. A briefing
        # needs only one token rotation and one identity check per account.
        sections = ("mail", "calendar") if section == "summary" else (section,)
        queries = {name: _query(name) for name in sections}
        with httpx.Client(timeout=15, follow_redirects=False) as client:
            with self.lock:
                items = self.load()
                if key not in items:
                    raise HTTPException(404, "Cuenta desconocida.")
                row = items[key]
                data = self.token(
                    client, grant_type="refresh_token", refresh_token=row["refresh"]
                )
                access = data["access_token"]
                oid, _ = self.profile(client, access)
                if row["oid"] != oid:
                    raise HTTPException(403, "Cuenta distinta. Vuelve a conectar.")
                if data.get("refresh_token"):
                    row["refresh"] = data["refresh_token"]
                    self.save(items)

            def preview(name):
                path, params = queries[name]
                result = _json(
                    client.get(
                        GRAPH + path,
                        params=params,
                        headers={"Authorization": "Bearer " + access},
                    )
                )
                return [_preview(name, item) for item in result["value"]]

            if section != "summary":
                return preview(section)
            result = dict.fromkeys(sections)
            for name in sections:
                try:
                    result[name] = _guard(preview, name)
                except HTTPException as exc:
                    # Missing services are not empty inboxes or calendars.
                    if exc.status_code == 429:
                        break
            return result


def _guard(action, *args):
    try:
        return action(*args)
    except HTTPException:
        raise
    except Exception:
        # Never echo provider responses, secrets or storage details.
        raise HTTPException(502, "No se pudo consultar Microsoft.") from None


def create_microsoft_router(ms: Microsoft):
    router = APIRouter(prefix=BASE, tags=["microsoft"])

    @router.post("/oauth/start")
    def start(request: Request):
        _owner(request)
        if request.headers.get("origin") != ms.origin:
            raise HTTPException(403, "Abre JARVIS desde su URL principal.")
        return ms.begin()

    @router.post("/oauth/callback")
    async def finish(request: Request):
        # form_post keeps codes out of query strings and access logs.
        media = request.headers.get("content-type", "").split(";")[0].strip()
        if media != "application/x-www-form-urlencoded":
            raise HTTPException(415)
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 32768:
                raise HTTPException(413)
        try:
            fields = parse_qs(raw.decode(), max_num_fields=32)
        except ValueError:
            raise HTTPException(400) from None
        if len(fields.get("state", [])) != 1:
            raise HTTPException(400)
        verifier = ms.consume(fields["state"][0], request.cookies.get(COOKIE, ""))
        status = "error"
        if "error" not in fields and len(fields.get("code", [])) == 1:
            try:
                await run_in_threadpool(ms.connect, fields["code"][0], verifier)
                status = "ok"
            except Exception:
                # Do not include any part of the callback in a URL or log.
                status = "error"
        response = RedirectResponse(
            "/data-sources?microsoft=" + status, status_code=303, headers=PRIVATE
        )
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="none")
        return response

    @router.get("/accounts")
    def accounts(request: Request):
        _owner(request)
        return _private(_guard(ms.accounts))

    @router.delete("/accounts/{account}")
    def remove(request: Request, account: str):
        _owner(request)
        return _private(_guard(ms.remove, account))

    @router.get("/accounts/{account}/{section}")
    def read(request: Request, account: str, section: str):
        _owner(request)
        return _private(_guard(ms.read, account, section))

    return router


def install_microsoft(app, api_key):
    """Mount before generic connector routes. Disabled unless explicitly enabled."""
    if os.getenv("OPENJARVIS_MICROSOFT_ENABLED") != "1":
        return
    if not api_key:
        raise RuntimeError("Microsoft requires authenticated owner access")
    ms = Microsoft(
        os.getenv("OPENJARVIS_MICROSOFT_ORIGIN", ""),
        os.getenv("OPENJARVIS_MICROSOFT_CLIENT_ID", ""),
        os.getenv("OPENJARVIS_MICROSOFT_CLIENT_SECRET", ""),
        os.getenv("OPENJARVIS_MICROSOFT_CACHE_KEY", ""),
        os.getenv("OPENJARVIS_HOME", ""),
        os.getenv("OPENJARVIS_MICROSOFT_PEM_FILE", ""),
    )
    app.include_router(create_microsoft_router(ms))
    app.state.microsoft_callback = CALLBACK
