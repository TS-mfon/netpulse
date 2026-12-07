import unittest

from netpulse.lab import generate_cases
from netpulse.miners import rules_miner
from netpulse.transport import (
    AuthenticationError,
    MinerApplication,
    SignedClient,
    WireResponse,
)


class Authentication:
    """A test double which binds the exact request bytes and asserts peer identity."""

    def __init__(self, key):
        self.key = key

    def sign(self, body, peer):
        return {"sender": self.key, "receiver": peer, "body": body.hex()}

    def verify(self, headers, body, peer):
        expected = {"sender": peer, "receiver": self.key, "body": body.hex()}
        if any(headers.get(key) != value for key, value in expected.items()):
            raise AuthenticationError("bad signature")


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.case = generate_cases("public")[0]
        self.miner = MinerApplication(rules_miner, Authentication("miner"), "validator")

    def test_signed_challenge_roundtrip(self):
        client = SignedClient(Authentication("validator"), "miner", self.miner.handle)
        self.assertEqual(client(self.case.challenge).cause, self.case.cause)

    def test_invalid_sender_is_refused(self):
        client = SignedClient(Authentication("intruder"), "miner", self.miner.handle)
        with self.assertRaisesRegex(ValueError, "401"):
            client(self.case.challenge)

    def test_response_bytes_are_verified_before_parsing(self):
        def exchange(headers, body):
            valid = self.miner.handle(headers, body)
            return WireResponse(valid.status, valid.headers, b"{}")

        with self.assertRaises(AuthenticationError):
            SignedClient(Authentication("validator"), "miner", exchange)(self.case.challenge)

    def test_authenticated_invalid_challenge_is_refused(self):
        body = b"{}"
        result = self.miner.handle(Authentication("validator").sign(body, "miner"), body)
        self.assertEqual(result.status, 400)

    def test_miner_client_limit(self):
        body = b" " * 65_537
        result = self.miner.handle(Authentication("validator").sign(body, "miner"), body)
        self.assertEqual(result.status, 413)

    def test_http_bridge_consumes_signed_body_and_returns_valid_framing(self):
        from io import BytesIO
        from types import SimpleNamespace

        from netpulse.transport import PATH, _Handler

        def exchange(signature, body):
            class MemoryConnection:
                def __init__(self, raw):
                    self.read = BytesIO(raw)
                    self.output = bytearray()

                def settimeout(self, timeout):
                    self.timeout = timeout

                def makefile(self, _mode, _bufsize):
                    return self.read

                def sendall(self, data):
                    self.output.extend(data)

            request_headers = {"Content-Length": str(len(body))} | signature
            lines = [f"POST {PATH} HTTP/1.1"] + [
                f"{name}: {value}" for name, value in request_headers.items()
            ]
            raw = ("\r\n".join(lines) + "\r\n\r\n").encode() + body
            connection = MemoryConnection(raw)
            _Handler(connection, ("local", 0), SimpleNamespace(), app=self.miner)
            head, body = bytes(connection.output).split(b"\r\n\r\n", 1)
            status, *raw_headers = head.decode().split("\r\n")
            headers = dict(line.split(": ", 1) for line in raw_headers)
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertEqual(int(headers["Content-Length"]), len(body))
            return WireResponse(int(status.split()[1]), headers, body)

        result = SignedClient(Authentication("validator"), "miner", exchange)(self.case.challenge)
        self.assertEqual(result.cause, self.case.cause)

    def test_http_client_validates_absolute_origin_and_does_not_follow_redirects(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch

        from netpulse.transport import PATH, http_exchange

        for invalid in ("file:///tmp/demo", "https://a/x", "http://user@example.test/"):
            with self.assertRaises(ValueError):
                http_exchange(invalid, 1)
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = SimpleNamespace(
            status=200, headers={"Content-Type": "application/json"}, read=lambda _: b"{}"
        )
        with patch("netpulse.transport.build_opener", return_value=opener) as create:
            response = http_exchange("https://miner.example.test/", 0.5)({}, b"{}")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://miner.example.test" + PATH)
        self.assertEqual(request.get_method(), "POST")
        self.assertIsNone(
            create.call_args.args[0].redirect_request(None, None, None, None, None, None)
        )
        self.assertEqual(response.body, b"{}")

    def test_real_sr25519_signatures_and_replay_from_installed_sdk(self):
        import tempfile
        from unittest.mock import patch

        from netpulse.transport import BittensorAuth

        try:
            import bittensor as bt
        except ImportError:
            self.skipTest("Bittensor SDK is an optional dependency")

        with tempfile.TemporaryDirectory() as directory:
            wallet = bt.Wallet
            sender_key = wallet(name="sender", hotkey="demo", path=directory).create_new_hotkey(
                suppress=True
            )
            target_key = wallet(name="target", hotkey="demo", path=directory).create_new_hotkey(
                suppress=True
            )
            with patch.object(bt, "Wallet", side_effect=[sender_key, target_key]):
                sender = BittensorAuth("sender", "demo")
                target = BittensorAuth("target", "demo")
            source = sender_key.hotkey.ss58_address
            receiver = target_key.hotkey.ss58_address
            payload = b'{"example":true}'
            headers = sender.sign(payload, receiver)
            with self.assertRaises(AuthenticationError):
                target.verify(headers, b'{"example":false}', source)
            target.verify(headers, payload, source)
            with self.assertRaises(AuthenticationError):
                target.verify(headers, payload, source)

    def test_truncated_http_response_is_a_rejected_miner_response(self):
        from http.client import IncompleteRead
        from types import SimpleNamespace
        from unittest.mock import MagicMock, Mock, patch

        from netpulse.transport import http_exchange

        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = SimpleNamespace(
            status=200, headers={}, read=Mock(side_effect=IncompleteRead(b"{}"))
        )
        with (
            patch("netpulse.transport.build_opener", return_value=opener),
            self.assertRaises(OSError),
        ):
            http_exchange("https://miner.example.test", 1)({}, b"{}")
