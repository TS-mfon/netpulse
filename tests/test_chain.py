import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from netpulse.chain import inspect_weights, main, publish_weights


class TestnetClient:
    def __init__(self, *, reveal_round=None, row=None):
        self.finalized_block = 103
        self.reveal_round = reveal_round
        self.row = row if row is not None else [(1, 65_535), (2, 21_845)]
        self.pending = []
        self.submissions = []
        self.snapshot_blocks = []
        self.wallet = SimpleNamespace(hotkey=SimpleNamespace(ss58_address="validator"))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def at(self, block):
        self.snapshot_blocks.append(block)
        return self

    def query(self, item, *_):
        return {"WeightsVersionKey": 4, "MaxWeightsLimit": 65_535, "Weights": self.row}[item[1]]

    def read(self, name, **_):
        return {"uid": 7, "timelocked_weight_commits": {0: self.pending}}[name]

    def execute(self, intent, wallet, **options):
        self.submissions.append((intent, wallet, options))
        return SimpleNamespace(
            raise_for_failure=lambda: None,
            block_hash="0xabcd",
            extrinsic_id="102-3",
            data={} if self.reveal_round is None else {"reveal_round": self.reveal_round},
        )

    def sdk(self):
        return SimpleNamespace(
            Subtensor=lambda network: self,
            Wallet=lambda **_: self.wallet,
            SetWeights=lambda **args: args,
            intents=SimpleNamespace(
                weights=SimpleNamespace(
                    normalize=lambda uids, weights: (uids, [65_535, 21_845]),
                ),
            ),
        )


class ChainTests(unittest.TestCase):
    def publish(self, client):
        with patch("netpulse.chain._sdk", return_value=client.sdk()):
            return publish_weights(
                {1: 0.75, 2: 0.25}, network="test", netuid=45, wallet="owner", hotkey="validator"
            )

    def test_plain_weight_receipt_is_pinned_to_the_finalized_inclusion_block(self):
        client = TestnetClient()
        result = self.publish(client)
        intent, wallet, options = client.submissions[0]
        self.assertEqual(intent, {"netuid": 45, "weights": {1: 0.75, 2: 0.25}, "version_key": 4})
        self.assertIs(wallet, client.wallet)
        self.assertTrue(options["wait_for_finalization"])
        self.assertEqual(client.snapshot_blocks, [103, 102])
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["extrinsic_id"], "102-3")
        self.assertEqual(result["block_hash"], "0xabcd")
        self.assertEqual(result["observed_weights"], {1: 0.75, 2: 0.25})

    def test_mismatch_keeps_the_finalized_transaction_receipt(self):
        result = self.publish(TestnetClient(row=[(2, 65_535)]))
        self.assertEqual(result["status"], "mismatched")
        self.assertEqual(result["extrinsic_id"], "102-3")

    def test_timelock_is_pending_until_its_own_commit_is_gone(self):
        client = TestnetClient(reveal_round=456)
        client.pending = [{"hotkey": "validator", "commit_block": 102, "reveal_round": 456}]
        receipt = self.publish(client)
        self.assertEqual(receipt["status"], "pending_reveal")
        with patch("netpulse.chain._sdk", return_value=client.sdk()):
            self.assertEqual(inspect_weights(receipt)["status"], "pending_reveal")
            client.pending = [{"hotkey": "validator", "commit_block": 103, "reveal_round": 457}]
            self.assertEqual(inspect_weights(receipt)["status"], "matched")
        self.assertEqual(len(client.submissions), 1)

    def test_rpc_read_error_keeps_transaction_receipt(self):
        client = TestnetClient()
        original_query = client.query

        def broken_readback(item, *args):
            if item[1] == "Weights":
                raise TimeoutError("bad connection")
            return original_query(item, *args)

        client.query = broken_readback
        result = self.publish(client)
        self.assertEqual(result["status"], "readback_unavailable")
        self.assertEqual(result["extrinsic_id"], "102-3")

    def test_finalized_head_failure_keeps_timelock_receipt(self):
        client = TestnetClient(reveal_round=456)
        receipt = self.publish(client)

        class UnavailableHead(TestnetClient):
            @property
            def finalized_block(self):
                raise TimeoutError("bad connection")

            @finalized_block.setter
            def finalized_block(self, _):
                pass

        with patch("netpulse.chain._sdk", return_value=UnavailableHead().sdk()):
            result = inspect_weights(receipt)
        self.assertEqual(result["status"], "readback_unavailable")
        self.assertEqual(result["extrinsic_id"], "102-3")

    def test_rejects_invalid_weight_vector_before_loading_the_sdk(self):
        for weights in ({}, {1: 0}, {1: float("nan")}, {-1: 1}, {1: -1}, {True: 1}):
            with self.subTest(weights=weights), patch("netpulse.chain._sdk") as sdk:
                with self.assertRaises(ValueError):
                    publish_weights(weights, network="test", netuid=45, wallet="a", hotkey="b")
                sdk.assert_not_called()

    def test_read_only_cli_accepts_a_round_tripped_receipt(self):
        client = TestnetClient()
        receipt = self.publish(client)
        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / "receipt.json"
            filename.write_text(json.dumps(receipt), encoding="utf-8")
            output = io.StringIO()
            with (
                patch("netpulse.chain._sdk", return_value=client.sdk()),
                patch("sys.argv", ["chain", str(filename)]),
                redirect_stdout(output),
            ):
                self.assertEqual(main(), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "matched")
        self.assertEqual(len(client.submissions), 1)

    def test_missing_optional_sdk_has_an_actionable_error(self):
        with (
            patch.dict("sys.modules", {"bittensor": None}),
            self.assertRaisesRegex(RuntimeError, "pip install"),
        ):
            publish_weights({1: 1}, network="test", netuid=45, wallet="a", hotkey="b")


if __name__ == "__main__":
    unittest.main()
