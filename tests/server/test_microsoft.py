"""Exercise the real ASGI routes and owner middleware with fake upstream calls."""

import base64
import hashlib
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.server import microsoft as ms
from openjarvis.server.auth_middleware import AuthMiddleware

ORIGIN = "https://app.example.org"
OWNER = {"Authorization": "Bearer test-owner", "Origin": ORIGIN}
ACCOUNTS = ms.BASE + "/accounts"
START = ms.BASE + "/oauth/start"
CLIENT = httpx.Client


class MicrosoftTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "data/microsoft/accounts.enc"
        env = patch.dict(
            os.environ,
            {
                "OPENJARVIS_INTEGRATION_API_KEY": "integration",
                "OPENJARVIS_MICROSOFT_ENABLED": "1",
                "OPENJARVIS_MICROSOFT_ORIGIN": ORIGIN,
                "OPENJARVIS_MICROSOFT_CLIENT_ID": "client-id",
                "OPENJARVIS_MICROSOFT_CLIENT_SECRET": "synthetic",
                "OPENJARVIS_MICROSOFT_PEM_FILE": "",
                "OPENJARVIS_MICROSOFT_CACHE_KEY": Fernet.generate_key().decode(),
                "OPENJARVIS_HOME": tmp.name,
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.calls = []
        self.client = self.server()
        self.refreshes = []
        self.bad_identity = False
        self.fail = False
        self.calendar_status = 200
        self.mail_status = 200
        mock = patch.object(
            ms.httpx,
            "Client",
            lambda **kw: CLIENT(transport=httpx.MockTransport(self.upstream), **kw),
        )
        mock.start()
        self.addCleanup(mock.stop)

    def server(self):
        app = FastAPI()
        ms.install_microsoft(app, "test-owner")
        app.add_middleware(AuthMiddleware, api_key="test-owner")
        client = TestClient(app, base_url=ORIGIN, follow_redirects=False)
        self.addCleanup(client.close)
        return client

    def upstream(self, req):
        self.calls.append(req)
        if req.method == "POST":
            self.assertEqual(str(req.url), ms.LOGIN + "/token")
            form = parse_qs(req.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                verifier = form["code_verifier"][0]
                digest = hashlib.sha256(verifier.encode()).digest()
                challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
                self.assertEqual(challenge, self.challenge)
                self.assertEqual(form["redirect_uri"], [ORIGIN + ms.CALLBACK])
                account = form["code"][0]
            else:
                refresh = form["refresh_token"][0]
                self.refreshes.append(refresh)
                account = refresh.split(".")[0]
            return httpx.Response(
                200,
                json={
                    "access_token": "access-" + account,
                    "refresh_token": account + ".refresh-" + str(len(self.calls)),
                },
            )
        self.assertEqual(req.method, "GET")
        self.assertEqual(req.url.host, "graph.microsoft.com")
        account = req.headers["Authorization"].split("access-")[-1]
        if self.fail:
            return httpx.Response(403, json={"detail": "SENSITIVE"})
        if req.url.path.endswith("/messages") and self.mail_status != 200:
            return httpx.Response(self.mail_status, json={"error": "SENSITIVE"})
        if req.url.path.endswith("/calendarView") and self.calendar_status != 200:
            return httpx.Response(self.calendar_status, json={"error": "SENSITIVE"})
        if req.url.path == "/v1.0/me":
            return httpx.Response(
                200,
                json={
                    "id": "other" if self.bad_identity else account,
                    "mail": account + "@example.org",
                },
            )
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "subject": account,
                        "name": account,
                        "isRead": False,
                        "body": "SENSITIVE",
                        "start": {
                            "dateTime": "2026-12-30T18:00:00.0000000",
                            "timeZone": "UTC",
                        },
                    }
                ]
            },
        )

    def start(self):
        r = self.client.post(START, headers=OWNER)
        self.assertEqual(r.status_code, 200)
        self.assertIn("HttpOnly", r.headers["set-cookie"])
        self.assertIn("Secure", r.headers["set-cookie"])
        self.assertNotIn("synthetic", r.text)
        query = parse_qs(urlsplit(r.json()["url"]).query)
        self.assertEqual(query["response_mode"], ["form_post"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(
            set(query["scope"][0].split()),
            {
                "User.Read",
                "Mail.Read",
                "Files.Read",
                "Calendars.Read",
                "offline_access",
            },
        )
        self.challenge = query["code_challenge"][0]
        return query["state"][0]

    def connect(self, account="one"):
        data = {"state": self.start(), "code": account}
        response = self.client.post(ms.CALLBACK, data=data)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/data-sources?microsoft=ok")
        self.assertNotIn("refresh", response.text)
        rows = self.client.get(ACCOUNTS, headers=OWNER).json()
        return next(a["id"] for a in rows if a["label"] == account + "@example.org")

    def pem(self, *, expired=False, mismatch=False):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.now(timezone.utc)
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=2))
            .not_valid_after(now + timedelta(days=-1 if expired else 1))
            .sign(key, hashes.SHA256())
        )
        if mismatch:
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        path = Path(os.environ["OPENJARVIS_HOME"]) / "test.pem"
        path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            + cert.public_bytes(serialization.Encoding.PEM)
        )
        os.environ["OPENJARVIS_MICROSOFT_PEM_FILE"] = str(path)
        os.environ.pop("OPENJARVIS_MICROSOFT_CLIENT_SECRET", None)
        return cert

    def test_certificate_exchange_and_refresh(self):
        cert = self.pem()
        self.client = self.server()
        account = self.connect()
        r = self.client.get(f"{ACCOUNTS}/{account}/mail", headers=OWNER)
        self.assertEqual(r.status_code, 200)
        assertions = []
        for request in self.calls:
            if request.method != "POST":
                continue
            form = parse_qs(request.content.decode())
            self.assertNotIn("client_secret", form)
            self.assertNotIn("PRIVATE KEY", str(form))
            self.assertEqual(
                form["client_assertion_type"],
                ["urn:ietf:params:oauth:client-assertion-type:jwt-bearer"],
            )
            token = form["client_assertion"][0]
            thumb = base64.urlsafe_b64encode(cert.fingerprint(hashes.SHA256()))
            self.assertEqual(
                jwt.get_unverified_header(token)["x5t#S256"], thumb.decode().rstrip("=")
            )
            claims = jwt.decode(
                token,
                cert.public_key(),
                algorithms=["PS256"],
                issuer="client-id",
                audience=ms.LOGIN + "/token",
            )
            self.assertEqual(claims["sub"], "client-id")
            self.assertLessEqual(claims["exp"] - claims["nbf"], 300)
            assertions.append(claims["jti"])
        self.assertEqual(len(set(assertions)), 2)

    def test_invalid_certificates_and_ambiguous_configuration(self):
        for args in ({"expired": True}, {"mismatch": True}):
            self.pem(**args)
            with self.assertRaises(ValueError):
                self.server()
        self.pem()
        os.environ["OPENJARVIS_MICROSOFT_CLIENT_SECRET"] = "ambiguous"
        with self.assertRaises(ValueError):
            self.server()
        del os.environ["OPENJARVIS_MICROSOFT_CLIENT_SECRET"]
        path = Path(os.environ["OPENJARVIS_MICROSOFT_PEM_FILE"])
        path.write_text("SENSITIVE")
        with self.assertRaises(ValueError) as error:
            self.server()
        self.assertNotIn("SENSITIVE", str(error.exception))
        path.unlink()
        with self.assertRaises(ValueError):
            self.server()
        self.assertFalse(self.calls)

    def test_owner_only(self):
        for method, url in (
            ("POST", START),
            ("GET", ACCOUNTS),
            ("GET", ACCOUNTS + "/id/mail"),
            ("GET", ACCOUNTS + "/id/summary"),
            ("DELETE", ACCOUNTS + "/id"),
            ("GET", ms.CALLBACK),
            ("POST", "/v1/connectors/google/oauth/callback"),
        ):
            self.assertEqual(self.client.request(method, url).status_code, 401)
            r = self.client.request(
                method, url, headers={"Authorization": "Bearer integration"}
            )
            self.assertEqual(r.status_code, 403)
        self.assertEqual(
            self.client.post(
                START, headers={**OWNER, "Origin": "https://other.example.org"}
            ).status_code,
            403,
        )
        self.assertFalse(self.calls)

    def test_reject_wrong_cookie_state_and_replay(self):
        state = self.start()
        binding = self.client.cookies[ms.COOKIE]
        data = {"state": state, "code": "one"}
        self.assertEqual(
            self.client.post(
                ms.CALLBACK, data={**data, "state": "invalid"}
            ).status_code,
            400,
        )
        self.client.cookies.clear()
        self.assertEqual(self.client.post(ms.CALLBACK, data=data).status_code, 400)
        self.assertFalse(self.calls)
        for expected in (303, 400):
            self.client.cookies.set(ms.COOKIE, binding)
            self.assertEqual(
                self.client.post(ms.CALLBACK, data=data).status_code, expected
            )
            self.client.cookies.clear()
        self.assertEqual(len(self.calls), 2)

    def test_expired_and_denied(self):
        with patch.object(ms.time, "monotonic", return_value=10):
            state = self.start()
        with patch.object(ms.time, "monotonic", return_value=1000):
            r = self.client.post(ms.CALLBACK, data={"state": state, "code": "one"})
        self.assertEqual(r.status_code, 400)
        denied = self.client.post(
            ms.CALLBACK, data={"state": self.start(), "error": "SENSITIVE"}
        )
        self.assertEqual(denied.headers["location"], "/data-sources?microsoft=error")
        self.assertFalse(self.calls)

    def test_four_accounts_and_restart(self):
        ids = {a: self.connect(a) for a in ("one", "two", "three", "four")}
        self.assertEqual(ids["one"], self.connect())
        self.assertNotIn(b"example.org", self.file.read_bytes())
        self.assertNotIn(b"refresh", self.file.read_bytes())
        other = self.server()
        self.assertEqual(len(other.get(ACCOUNTS, headers=OWNER).json()), 4)
        for name, key in ids.items():
            for kind in ("mail", "calendar", "files"):
                r = other.get(f"{ACCOUNTS}/{key}/{kind}", headers=OWNER)
                self.assertEqual(r.json()[0]["title"], name)
                self.assertEqual(r.headers["cache-control"], "no-store")
                self.assertNotIn("SENSITIVE", r.text)
                self.assertNotIn("refresh", r.text)
        self.assertEqual(len(set(self.refreshes)), 12)
        path = ACCOUNTS + "/" + ids["one"]
        self.assertEqual(other.delete(path, headers=OWNER).status_code, 200)
        self.assertEqual(other.get(path + "/mail", headers=OWNER).status_code, 404)
        self.assertEqual(len(other.get(ACCOUNTS, headers=OWNER).json()), 3)

    def test_briefing_reuses_identity_and_excludes_files(self):
        path = ACCOUNTS + "/" + self.connect() + "/summary"
        self.calls.clear()
        r = self.client.get(path, headers=OWNER)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(len(self.refreshes), 1)
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(r.json()["mail"][0]["unread"])
        self.assertEqual(r.json()["calendar"][0]["date"], "2026-12-30T18:00:00Z")
        self.assertNotIn("SENSITIVE", r.text)
        self.assertNotIn("files", r.json())
        self.bad_identity = True
        self.assertEqual(self.client.get(path, headers=OWNER).status_code, 403)
        self.assertEqual(self.calls[-1].url.path, "/v1.0/me")

    def test_partial_briefing_does_not_report_empty_calendar(self):
        path = ACCOUNTS + "/" + self.connect() + "/summary"
        self.calendar_status = 403
        r = self.client.get(path, headers=OWNER)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["mail"][0]["title"], "one")
        self.assertIsNone(r.json()["calendar"])
        self.assertNotIn("SENSITIVE", r.text)

    def test_briefing_respects_throttling(self):
        path = ACCOUNTS + "/" + self.connect() + "/summary"
        self.mail_status = 429
        r = self.client.get(path, headers=OWNER)
        self.assertEqual(r.json(), {"mail": None, "calendar": None})
        self.assertTrue(self.calls[-1].url.path.endswith("/messages"))

    def test_mismatch_and_no_arbitrary_endpoints(self):
        path = ACCOUNTS + "/" + self.connect()
        count = len(self.calls)
        self.assertEqual(
            self.client.get(path + "/send", headers=OWNER).status_code, 404
        )
        self.assertEqual(len(self.calls), count)
        self.bad_identity = True
        r = self.client.get(path + "/mail", headers=OWNER)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.calls[-1].url.path, "/v1.0/me")
        self.fail = True
        r = self.client.get(path + "/files", headers=OWNER)
        self.assertNotIn("SENSITIVE", r.text)
        self.assertEqual(r.status_code, 403)

    def test_corrupt_store_fails_closed(self):
        self.connect()
        self.file.write_bytes(b"bad-store")
        r = self.client.get(ACCOUNTS, headers=OWNER)
        self.assertEqual(r.status_code, 502)
        self.assertNotIn("bad-store", r.text)
        self.assertEqual(self.file.read_bytes(), b"bad-store")

    def test_disabled_and_missing_config(self):
        with self.assertRaises(RuntimeError):
            ms.install_microsoft(FastAPI(), "")
        with patch.dict(os.environ, {"OPENJARVIS_MICROSOFT_ORIGIN": "http://test"}):
            with self.assertRaises(ValueError):
                ms.install_microsoft(FastAPI(), "owner")
        with patch.dict(os.environ, {"OPENJARVIS_MICROSOFT_ENABLED": "0"}):
            disabled = self.server()
            self.assertEqual(disabled.post(ms.CALLBACK).status_code, 401)
            self.assertEqual(disabled.get(ACCOUNTS, headers=OWNER).status_code, 404)
