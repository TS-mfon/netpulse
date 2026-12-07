"""A fixed endpoint for authenticated miner challenges and responses."""

import json
import logging
import sys
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .protocol import Challenge, Diagnosis

PATH = "/v1/diagnose"
MAX_BODY = 65_536
_LOG = logging.getLogger(__name__)


class AuthenticationError(ValueError):
    pass


class BittensorAuth:
    def __init__(self, wallet, hotkey, *, response_age=15.0, wallet_path=None):
        try:
            import bittensor as bt
        except ImportError as exc:
            raise RuntimeError('Install the Bittensor SDK with pip install ".[testnet]"') from exc
        self._bt = bt
        path = {"path": wallet_path} if wallet_path is not None else {}
        self._wallet = bt.Wallet(name=wallet, hotkey=hotkey, **path)
        self._address = self._wallet.hotkey.ss58_address
        self._nonce_store = bt.http_auth.InMemoryNonceStore()
        self._response_age = response_age

    @property
    def address(self):
        return self._address

    def sign(self, body, peer):
        return self._bt.http_auth.sign(
            self._wallet, method="POST", path=PATH, body=body, receiver_ss58=peer
        )

    def verify(self, headers, body, peer):
        try:
            caller = self._bt.http_auth.verify(
                headers,
                body,
                method="POST",
                path=PATH,
                self_hotkey_ss58=self._address,
                expected_crypto_type=self._bt.CRYPTO_SR25519,
                max_age=self._response_age,
                nonce_store=self._nonce_store,
            )
        except self._bt.http_auth.AuthError as exc:
            raise AuthenticationError("Invalid or expired hotkey signature") from exc
        if caller.hotkey_ss58 != peer:
            raise AuthenticationError("Hotkey does not match the configured peer")


def _encode(payload):
    return json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()


@dataclass(frozen=True, slots=True)
class WireResponse:
    status: int
    headers: dict[str, str]
    body: bytes


def _failure(status):
    return WireResponse(status, {}, _encode({"error": HTTPStatus(status).phrase}))


@dataclass(frozen=True, slots=True)
class MinerApplication:
    predict: object
    auth: object
    validator_hotkey: str

    def handle(self, headers, body):
        if len(body) > MAX_BODY:
            return _failure(413)
        try:
            self.auth.verify(headers, body, self.validator_hotkey)
        except AuthenticationError:
            return _failure(401)
        try:
            challenge = Challenge.from_dict(json.loads(body))
        except (UnicodeError, ValueError):
            return _failure(400)
        try:
            diagnosis = self.predict(challenge)
            response = _encode(diagnosis.to_dict())
            return WireResponse(200, self.auth.sign(response, self.validator_hotkey), response)
        except (TypeError, RuntimeError, ValueError):
            _LOG.exception("Failed to generate diagnosis for %s", challenge.case_id)
            return _failure(500)


@dataclass(frozen=True, slots=True)
class SignedClient:
    auth: object
    miner_hotkey: str
    exchange: object

    def __call__(self, challenge):
        body = _encode(challenge.to_dict())
        response = self.exchange(self.auth.sign(body, self.miner_hotkey), body)
        if response.status != 200:
            raise ValueError(f"Miner returned HTTP {response.status}")
        if len(response.body) > MAX_BODY:
            raise ValueError("Miner response exceeds the size limit")
        self.auth.verify(response.headers, response.body, self.miner_hotkey)
        return Diagnosis.from_dict(json.loads(response.body))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_exchange(endpoint, timeout):
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
    ):
        raise ValueError("Miner endpoint must be an HTTP(S) origin, with no path or credentials")
    opener = build_opener(_NoRedirect())
    target = endpoint.rstrip("/") + PATH

    def exchange(headers, body):
        request = Request(target, data=body, headers=headers | {"Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=timeout) as response:
                return WireResponse(
                    response.status, dict(response.headers), response.read(MAX_BODY + 1)
                )
        except URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise TimeoutError("Miner request timed out") from exc
            raise OSError(str(exc)) from exc
        except HTTPException as exc:
            raise OSError("Miner returned an incomplete or invalid HTTP response") from exc

    return exchange


class _Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, app, **kwargs):
        self.app = app
        super().__init__(*args, **kwargs)

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def do_POST(self):
        result = self._request()
        self.send_response(result.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(result.body)))
        for name, value in result.headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(result.body)

    def _request(self):
        if self.path != PATH:
            return _failure(404)
        lengths = self.headers.get_all("Content-Length", [])
        if (
            len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdigit()
            or len(lengths[0]) > 9
        ):
            return _failure(400)
        size = int(lengths[0])
        if not 0 < size <= MAX_BODY:
            return _failure(413)
        try:
            body = self.rfile.read(size)
        except TimeoutError:
            return _failure(408)
        if len(body) != size:
            return _failure(400)
        return self.app.handle(dict(self.headers), body)


def serve(host, port, app):
    with ThreadingHTTPServer((host, port), partial(_Handler, app=app)) as server:
        print(f"Listening on {host}:{server.server_port}", file=sys.stderr, flush=True)
        server.serve_forever()
