import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/check-local.py"


class CheckLocalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        (self.state / "validator.seed").write_text("679\n", encoding="utf-8")
        spec = spec_from_file_location("netpulse_check_local", SCRIPT)
        self.wrapper = module_from_spec(spec)
        spec.loader.exec_module(self.wrapper)

    def run_check(self, *arguments, chain_status="local", returncode=0):
        ports = iter((8091, 8092))

        def start_process(_command, *, stderr, **_kwargs):
            stderr.write(f"Listening on 127.0.0.1:{next(ports)}\n")
            stderr.flush()
            return Mock(poll=Mock(return_value=None))

        def validate(command, **_kwargs):
            report = Path(command[command.index("--report") + 1])
            summary = {
                "cases": 50,
                "miners": [{"uid": 1, "responses": 50}, {"uid": 2, "responses": 50}],
                "chain_status": chain_status,
                "report": str(report),
            }
            if chain_status != "local":
                summary["receipt"] = {"status": chain_status, "extrinsic_id": "100-2"}
            output = json.dumps(summary)
            if returncode:
                return subprocess.CompletedProcess(
                    command, returncode, stdout=output, stderr="Could not save final report."
                )
            report.write_text(output, encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

        stdout = StringIO()
        stderr = StringIO()
        with (
            patch.object(self.wrapper, "STATE", self.state),
            patch.object(self.wrapper.signal, "signal"),
            patch.object(sys, "argv", [str(SCRIPT), *arguments]),
            patch.object(subprocess, "Popen", side_effect=start_process),
            patch.object(subprocess, "run", side_effect=validate) as validator,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            if returncode:
                with self.assertRaises(SystemExit) as stopped:
                    self.wrapper.main()
                self.assertEqual(stopped.exception.code, 1)
            else:
                self.wrapper.main()
        validator.assert_called_once()
        return validator.call_args.args[0], stdout.getvalue(), stderr.getvalue()

    def test_default_round_is_read_only(self):
        command, output, _ = self.run_check()
        summary = json.loads(output)

        self.assertNotIn("--submit-weights", command)
        self.assertEqual(summary["report"], str(self.state / "tcp-round-679.json"))

    def test_submit_weights_uses_testnet_and_preserves_read_only_report(self):
        previous = self.state / "tcp-round-679.json"
        previous.write_text("previous TCP benchmark\n", encoding="utf-8")

        command, output, _ = self.run_check("--submit-weights", chain_status="pending_reveal")
        summary = json.loads(output)

        self.assertIn("--submit-weights", command)
        self.assertIn("--require-complete-batch", command)
        self.assertEqual(command[command.index("--network") + 1], "test")
        self.assertEqual(command[command.index("--netuid") + 1], "679")
        self.assertEqual(command.count("--miner"), 2)
        self.assertEqual(summary["receipt"]["extrinsic_id"], "100-2")
        self.assertEqual(Path(summary["report"]).parent, self.state)
        self.assertEqual(previous.read_text(encoding="utf-8"), "previous TCP benchmark\n")

    def test_each_submission_keeps_its_own_report(self):
        _, first, _ = self.run_check("--submit-weights", chain_status="pending_reveal")
        _, second, _ = self.run_check("--submit-weights", chain_status="matched")
        first_report = Path(json.loads(first)["report"])
        second_report = Path(json.loads(second)["report"])

        self.assertNotEqual(first_report, second_report)
        self.assertEqual(json.loads(first_report.read_text(encoding="utf-8")), json.loads(first))

    def test_prints_the_finalized_receipt_when_the_report_cannot_be_saved(self):
        _, output, errors = self.run_check(
            "--submit-weights", chain_status="mismatched", returncode=1
        )

        self.assertEqual(output, "")
        self.assertIn('"extrinsic_id": "100-2"', errors)
        self.assertIn("Could not save final report.", errors)
