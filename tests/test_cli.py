import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CLITests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "netpulse", *args], check=True, capture_output=True, text=True
        )

    def test_public_export_and_monitoring_report(self):
        exported = json.loads(self.run_cli("cases").stdout)
        self.assertEqual(len(exported["cases"]), 10)
        self.assertEqual(set(exported["cases"][0]), {"case_id", "evidence"})
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "benchmark.json"
            summary = json.loads(self.run_cli("demo", "--report", str(report)).stdout)
            full = json.loads(report.read_text())
        self.assertEqual(full["cases"], 50)
        self.assertEqual(summary["cases"], 50)
        self.assertEqual(len(summary["miners"]), 3)
        self.assertNotIn("cases", summary["miners"][0])
        self.assertEqual(full["chain_status"], "local")

    def test_miner_reports_ready_only_after_binding(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch

        from netpulse.__main__ import main

        stderr = StringIO()
        with (
            patch("netpulse.__main__.BittensorAuth"),
            patch("netpulse.transport.ThreadingHTTPServer", side_effect=PermissionError("denied")),
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as stopped,
        ):
            main(
                [
                    "miner",
                    "--kind",
                    "rules",
                    "--wallet",
                    "rules",
                    "--hotkey",
                    "miner",
                    "--validator-hotkey",
                    "validator",
                    "--port",
                    "0",
                ]
            )
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("denied", stderr.getvalue())
        self.assertNotIn("Listening on", stderr.getvalue())


class ValidatorTests(unittest.TestCase):
    def run_validator(
        self,
        receipt,
        *,
        old_answer=False,
        replay_outcome=None,
        wrong_identity=False,
        uid_replaced=False,
        invalid_report=False,
        submit=True,
        validator_permit=True,
        require_complete_batch=False,
    ):
        from contextlib import redirect_stdout
        from io import StringIO
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from test_transport import Authentication

        from netpulse.__main__ import main
        from netpulse.miners import rules_miner
        from netpulse.protocol import Diagnosis
        from netpulse.transport import MinerApplication

        validator = "validator-public"
        identities = {0: validator, 1: "miner-one", 2: "miner-two"}
        if wrong_identity:
            identities[2] = "replacement"

        def snapshot(block):
            self.assertEqual(block, 1)
            if uid_replaced and at.call_count > 1:
                graph_identities = identities | {2: "new-hotkey"}
            else:
                graph_identities = identities

            def query(storage, params):
                self.assertEqual(params[0], 100)
                if storage == ("SubtensorModule", "NetworksAdded"):
                    return True
                if storage == ("SubtensorModule", "Uids"):
                    return {hotkey: uid for uid, hotkey in graph_identities.items()}.get(params[1])
                if storage == ("SubtensorModule", "ValidatorPermit"):
                    return [validator_permit, False, False]
                raise AssertionError(f"Unexpected storage entry {storage}")

            return SimpleNamespace(query=query)

        at = Mock(side_effect=snapshot)
        metagraph_call = Mock(
            side_effect=ValueError(
                "Runtime API Call 'SubnetInfoRuntimeApi.get_metagraph' not found in registry"
            )
        )
        sdk = SimpleNamespace(
            BittensorError=type("BittensorError", (Exception,), {}),
            Subtensor=Mock(
                return_value=SimpleNamespace(
                    finalized_block=1,
                    subnets=SimpleNamespace(metagraph=metagraph_call),
                    at=at,
                    close=Mock(),
                )
            ),
            Wallet=lambda **_kwargs: SimpleNamespace(
                hotkey=SimpleNamespace(ss58_address=validator)
            ),
        )

        def old_miner(challenge):
            answer = rules_miner(challenge)
            if not old_answer and answer.cause != replay_outcome:
                return answer
            return Diagnosis("old", answer.probabilities, answer.evidence_ids, answer.next_check)

        def exchange(url, _timeout):
            key = url.removeprefix("http://")
            miner = old_miner if key == "miner-two" else rules_miner
            return MinerApplication(miner, Authentication(key), validator).handle

        with tempfile.TemporaryDirectory() as directory:
            seed = Path(directory) / "seed"
            seed.write_text("20261205", encoding="utf-8")
            output = Path(directory) / "validation.json"
            if invalid_report:
                output.mkdir()
            arguments = [
                "validator",
                "--wallet",
                "test",
                "--hotkey",
                "validate",
                "--netuid",
                "100",
                "--miner",
                "1,miner-one,http://miner-one",
                "--miner",
                "2,miner-two,http://miner-two",
                "--seed-file",
                str(seed),
                "--report",
                str(output),
            ]
            if submit:
                arguments.append("--submit-weights")
            if require_complete_batch:
                arguments.append("--require-complete-batch")
            with (
                patch.dict(sys.modules, {"bittensor": sdk}),
                patch("netpulse.__main__.BittensorAuth", return_value=Authentication(validator)),
                patch("netpulse.__main__.http_exchange", side_effect=exchange),
                patch("netpulse.chain.publish_weights", return_value=receipt) as publish,
                redirect_stdout(StringIO()),
            ):
                code = main(arguments)
            return code, json.loads(output.read_text(encoding="utf-8")), publish

    def test_validator_scores_when_the_runtime_registry_has_no_metagraph(self):
        code, report, publish = self.run_validator({}, submit=False)
        self.assertEqual(code, 0)
        self.assertEqual(report["chain_status"], "local")
        self.assertEqual([miner["responses"] for miner in report["miners"]], [50, 50])
        publish.assert_not_called()

    def test_validator_needs_a_permit_to_publish(self):
        with self.assertRaises(SystemExit) as stopped:
            self.run_validator({}, validator_permit=False)
        self.assertEqual(stopped.exception.code, 1)

    def test_measured_weights_are_sent_to_chain_and_receipt_is_returned(self):
        code, report, publish = self.run_validator({"status": "matched", "block_hash": "0x123"})
        self.assertEqual(code, 0)
        self.assertEqual(report["chain_status"], "matched")
        self.assertEqual(report["receipt"]["block_hash"], "0x123")
        publish.assert_called_once_with(
            {1: 0.5, 2: 0.5}, network="test", netuid=100, wallet="test", hotkey="validate"
        )

    def test_batch_with_only_one_authenticated_miner_is_not_published(self):
        code, report, publish = self.run_validator({"status": "matched"}, old_answer=True)
        self.assertEqual(code, 1)
        self.assertEqual(report["chain_status"], "insufficient_miner_responses")
        publish.assert_not_called()

    def test_complete_batch_requirement_prevents_publishing_partial_results(self):
        code, report, publish = self.run_validator(
            {"status": "matched"},
            replay_outcome="resolver_timeout",
            require_complete_batch=True,
        )
        self.assertEqual(code, 1)
        self.assertEqual(report["chain_status"], "incomplete_batch")
        self.assertEqual([miner["responses"] for miner in report["miners"]], [50, 40])
        publish.assert_not_called()

    def test_a_mismatched_receipt_returns_failure(self):
        code, report, _ = self.run_validator({"status": "mismatched"})
        self.assertEqual(code, 1)
        self.assertEqual(report["chain_status"], "mismatched")

    def test_registration_mismatch_stops_before_evaluation(self):
        with self.assertRaises(SystemExit) as error:
            self.run_validator({"status": "matched"}, wrong_identity=True)
        self.assertEqual(error.exception.code, 1)

    def test_uid_replacement_during_evaluation_is_rejected(self):
        with self.assertRaises(SystemExit):
            self.run_validator({"status": "matched"}, uid_replaced=True)

    def test_invalid_report_destination_stops_before_publication(self):
        with self.assertRaises(SystemExit):
            self.run_validator({"status": "matched"}, invalid_report=True)


class SignedDemoTests(unittest.TestCase):
    def test_full_demo_runs_with_actual_sdk_hotkeys(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from netpulse.__main__ import main

        try:
            import bittensor  # noqa: F401
        except ImportError:
            self.skipTest("Bittensor SDK is an optional dependency")

        data = StringIO()
        with redirect_stdout(data):
            main(["demo", "--signed"])
        report = json.loads(data.getvalue())
        self.assertEqual(report["transport"], "bittensor-signed-in-process")
        self.assertTrue(all(miner["responses"] == 50 for miner in report["miners"]))
        self.assertEqual(report["chain_status"], "local")
