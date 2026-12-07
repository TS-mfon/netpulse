"""Run one read-only validator round against the two registered miners on localhost."""

import json
import re
import signal
import subprocess
import sys
from argparse import ArgumentParser
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".local/state/netpulse/testnet"
LISTENER = re.compile(r"^Listening on 127\.0\.0\.1:(\d+)$", re.MULTILINE)
CLI = (sys.executable, "-m", "netpulse")


def stop(worker):
    if worker.poll() is None:
        worker.terminate()
        try:
            worker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait()


def start_miner(stack, directory, miner, validator_hotkey):
    kind = miner["kind"]
    log = directory / f"{kind}.log"
    with log.open("w", encoding="utf-8") as stderr:
        worker = subprocess.Popen(
            (
                *CLI,
                "miner",
                "--kind",
                kind,
                "--wallet",
                f"netpulse-{kind}",
                "--hotkey",
                "miner",
                "--validator-hotkey",
                validator_hotkey,
                "--host",
                "127.0.0.1",
                "--port",
                "0",
            ),
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=stderr,
        )
    stack.callback(stop, worker)
    deadline = monotonic() + 8
    while worker.poll() is None and monotonic() < deadline:
        match = LISTENER.search(log.read_text(encoding="utf-8"))
        if match:
            return f"{miner['uid']},{miner['hotkey']},http://127.0.0.1:{match[1]}"
        sleep(0.05)
    raise RuntimeError(f"{kind} miner could not start. {log.read_text(encoding='utf-8').strip()}")


def run_round(receipt, seed, report):
    miners = receipt["deployment"]["miners"]
    with ExitStack() as stack:
        directory = Path(stack.enter_context(TemporaryDirectory(prefix="netpulse-tcp-")))
        arguments = [
            *CLI,
            "validator",
            "--network",
            "test",
            "--netuid",
            str(receipt["netuid"]),
            "--wallet",
            "netpulse-owner",
            "--hotkey",
            "validator",
            "--seed-file",
            str(seed),
            "--timeout",
            "1",
            "--report",
            str(report),
        ]
        for miner in miners:
            arguments.extend(
                ("--miner", start_miner(stack, directory, miner, receipt["validator_hotkey"]))
            )
        completed = subprocess.run(
            arguments, cwd=ROOT, capture_output=True, text=True, timeout=160, check=False
        )
        if completed.returncode:
            raise RuntimeError(
                f"Validator exited {completed.returncode}. {completed.stderr.strip()}"
            )
    summary = json.loads(completed.stdout)
    received = {row["uid"]: row["responses"] for row in summary["miners"]}
    if summary["cases"] != 50 or received != {miner["uid"]: 50 for miner in miners}:
        raise RuntimeError(f"Expected 50 authenticated responses per miner. See {report}")
    return summary


def interrupted(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    signal.signal(signal.SIGTERM, interrupted)
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--seed-file", type=Path, default=STATE / "validator.seed")
    parser.add_argument("--report", type=Path, default=STATE / "tcp-round-679.json")
    args = parser.parse_args()
    seed, report = args.seed_file.expanduser().resolve(), args.report.expanduser().resolve()
    try:
        seed_number = int(seed.read_text(encoding="utf-8"))
        if seed_number < 0 or seed == report:
            raise ValueError("Use a nonnegative private seed and a separate report path")
        report.parent.mkdir(parents=True, exist_ok=True)
        receipt = json.loads(
            (ROOT / "docs/testnet-weight-receipt.json").read_text(encoding="utf-8")
        )
        summary = run_round(receipt, seed, report)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"NetPulse localhost check failed. {exc}\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
