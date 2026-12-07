import json
import sys
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from .benchmark import Miner, evaluate
from .lab import generate_cases
from .miners import constant_miner, model_miner, rules_miner
from .transport import BittensorAuth, MinerApplication, SignedClient, http_exchange, serve


def _output(payload, destination=None):
    data = json.dumps(payload, indent=2, allow_nan=False) + "\n"
    if destination is None:
        sys.stdout.write(data)
        return
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=destination.parent, delete=False
    ) as output:
        temporary = Path(output.name)
        try:
            output.write(data)
            output.close()
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def _summary(report, destination):
    if destination is None:
        _output(report)
        return
    _output(report, destination)
    _output(
        report
        | {
            "miners": [
                {key: value for key, value in miner.items() if key != "cases"}
                for miner in report["miners"]
            ],
            "report": str(destination),
        }
    )


def _cases(args):
    cases = generate_cases("public", transport=args.lab_transport)
    _output({"cases": [case.challenge.to_dict() for case in cases]}, args.report)


def _demo(args):
    miners = (
        Miner(0, "rules", rules_miner),
        Miner(1, "trained classifier", model_miner(generate_cases("public"))),
        Miner(2, "constant guess", constant_miner),
    )
    cases = generate_cases("heldout", seed=args.seed, transport=args.lab_transport)
    if args.signed:
        with TemporaryDirectory(prefix="netpulse-demo-") as directory:
            report = evaluate(cases, _signed_demo_miners(miners, directory), timeout=1.0)
        transport = "bittensor-signed-in-process"
    else:
        report = evaluate(cases, miners, timeout=1.0)
        transport = "in-process"
    _summary(report | {"chain_status": "local", "transport": transport}, args.report)


def _signed_demo_miners(miners, directory):
    try:
        import bittensor as bt
    except ImportError as exc:
        raise RuntimeError('Install the Bittensor SDK with pip install ".[testnet]"') from exc

    def signer(name):
        wallet = bt.Wallet(name=name, hotkey="demo", path=directory)
        wallet.create_new_hotkey(suppress=True)
        return BittensorAuth(name, "demo", wallet_path=directory)

    validator = signer("validator")
    for miner in miners:
        auth = signer(f"miner-{miner.uid}")
        app = MinerApplication(miner.diagnose, auth, validator.address)
        yield Miner(miner.uid, miner.name, SignedClient(validator, auth.address, app.handle))


def _miner(args):
    auth = BittensorAuth(args.wallet, args.hotkey)
    prediction = rules_miner if args.kind == "rules" else model_miner(generate_cases("public"))
    serve(args.host, args.port, MinerApplication(prediction, auth, args.validator_hotkey))


def _miner_endpoint(value):
    items = value.split(",", 2)
    if len(items) != 3 or not items[0].isdigit() or not all(items[1:]):
        raise ValueError("Expected a miner as UID,SS58,URL")
    uid, hotkey, endpoint = items
    return int(uid), hotkey, endpoint


def _check_neurons(args, endpoints):
    import bittensor as bt

    client = bt.Subtensor(network=args.network)
    try:
        snapshot = client.at(client.finalized_block)
        if not snapshot.query(("SubtensorModule", "NetworksAdded"), [args.netuid]):
            raise ValueError(f"NetUID {args.netuid} does not exist on {args.network}")

        for uid, hotkey, _ in endpoints:
            registered_uid = snapshot.query(("SubtensorModule", "Uids"), [args.netuid, hotkey])
            if registered_uid != uid:
                raise ValueError(f"Miner UID {uid} does not match its registered hotkey")

        validator = bt.Wallet(name=args.wallet, hotkey=args.hotkey).hotkey.ss58_address
        validator_uid = snapshot.query(("SubtensorModule", "Uids"), [args.netuid, validator])
        if validator_uid is None:
            raise ValueError("Validator hotkey is not registered on the selected subnet")

        if args.submit_weights:
            permits = snapshot.query(("SubtensorModule", "ValidatorPermit"), [args.netuid])
            if not permits or validator_uid >= len(permits) or not permits[validator_uid]:
                raise ValueError("Validator hotkey does not hold a permit on this subnet")

        if any(hotkey == validator for _, hotkey, _ in endpoints):
            raise ValueError("A validator must use separate hotkeys for its miners")
    except bt.BittensorError as exc:
        raise RuntimeError(f"Could not read {args.network} subnet registrations: {exc}") from exc
    finally:
        client.close()


def _validator(args):
    auth = BittensorAuth(args.wallet, args.hotkey, response_age=max(15, args.timeout + 5))
    endpoints = tuple(_miner_endpoint(value) for value in args.miner)
    if len(endpoints) < 2:
        raise ValueError("Configure at least two distinct miners")
    _check_neurons(args, endpoints)
    miners = tuple(
        Miner(uid, f"miner-{uid}", SignedClient(auth, hotkey, http_exchange(url, args.timeout)))
        for uid, hotkey, url in endpoints
    )
    seed = int(args.seed_file.read_text(encoding="utf-8").strip())
    batch_id = uuid4().hex
    batch_seed = int.from_bytes(sha256(f"{seed}:{batch_id}".encode()).digest(), "big")
    start = perf_counter()
    result = evaluate(
        generate_cases("heldout", seed=batch_seed, transport=args.lab_transport),
        miners,
        timeout=args.timeout,
    ) | {"chain_status": "local"}
    elapsed = perf_counter() - start
    report = result | {
        "batch_id": batch_id,
        "elapsed_seconds": elapsed,
        "netuid": args.netuid,
        "network": args.network,
    }
    if args.require_complete_batch and any(
        miner["responses"] != report["cases"] for miner in report["miners"]
    ):
        _summary(report | {"chain_status": "incomplete_batch"}, args.report)
        return 1
    if not args.submit_weights:
        _summary(report, args.report)
        return 0
    if sum(miner["responses"] > 0 for miner in report["miners"]) < 2:
        _summary(report | {"chain_status": "insufficient_miner_responses"}, args.report)
        return 1

    if args.report is not None:
        _output(report | {"chain_status": "awaiting_submission"}, args.report)
    _check_neurons(args, endpoints)

    from .chain import publish_weights

    try:
        receipt = publish_weights(
            report["weights"],
            network=args.network,
            netuid=args.netuid,
            wallet=args.wallet,
            hotkey=args.hotkey,
        )
    except Exception:
        _summary(report | {"chain_status": "submission_unverified"}, args.report)
        raise
    finalized_report = report | {"chain_status": receipt["status"], "receipt": receipt}
    try:
        _summary(finalized_report, args.report)
    except OSError as exc:
        print(f"Could not save report to {args.report}: {exc}. Receipt follows.", file=sys.stderr)
        _output(finalized_report)
    return 0 if receipt["status"] in {"matched", "pending_reveal"} else 1


def _parser():
    parser = ArgumentParser(prog="netpulse", description="Evidence-grounded DNS diagnosis")
    commands = parser.add_subparsers(dest="command", required=True)
    cases = commands.add_parser("cases", help="Export ten public challenges")
    demo = commands.add_parser("demo", help="Evaluate two local miners and one baseline")
    validator = commands.add_parser("validator", help="Evaluate registered live miners")
    miner = commands.add_parser("miner", help="Serve signed DNS diagnosis requests")
    for command in (cases, demo, validator):
        command.add_argument("--lab-transport", choices=("memory", "udp"), default="memory")
        command.add_argument("--report", type=Path)
    for command in (miner, validator):
        command.add_argument("--wallet", required=True)
        command.add_argument("--hotkey", required=True)
    cases.set_defaults(run=_cases)
    demo.add_argument("--seed", type=int, default=20261205)
    demo.add_argument("--signed", action="store_true", help="Use ephemeral Bittensor hotkeys")
    demo.set_defaults(run=_demo)
    miner.add_argument("--kind", required=True, choices=("rules", "model"))
    miner.add_argument("--validator-hotkey", required=True)
    miner.add_argument("--host", default="127.0.0.1")
    miner.add_argument("--port", type=int, default=8100)
    miner.set_defaults(run=_miner)
    validator.add_argument("--network", choices=("local", "test"), default="test")
    validator.add_argument("--netuid", type=int, required=True)
    validator.add_argument("--miner", action="append", required=True, metavar="UID,SS58,URL")
    validator.add_argument("--seed-file", type=Path, required=True)
    validator.add_argument("--timeout", type=float, default=2.0)
    validator.add_argument("--submit-weights", action="store_true")
    validator.add_argument(
        "--require-complete-batch",
        action="store_true",
        help="Require an accepted response to every challenge from each miner",
    )
    validator.set_defaults(run=_validator)
    return parser


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"netpulse: {exc}\n")


if __name__ == "__main__":
    sys.exit(main())
