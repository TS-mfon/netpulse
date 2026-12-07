"""Publish a validator weight vector and verify its finalized chain readback."""

import argparse
import json
from math import isclose, isfinite
from pathlib import Path


def _sdk():
    try:
        import bittensor
    except ImportError as exc:
        raise RuntimeError(
            "Install the Testnet dependency with: pip install 'bittensor==11.3.8'"
        ) from exc
    return bittensor


def _fractions(pairs):
    positive = {int(uid): int(value) for uid, value in pairs if value}
    total = sum(positive.values())
    return {uid: value / total for uid, value in positive.items()}


def _readback(client, receipt):
    block = receipt["inclusion_block"]
    try:
        if receipt["reveal_round"] is not None:
            block = client.finalized_block
        snapshot = client.at(block)
        netuid = receipt["netuid"]
        hotkey = receipt["validator_hotkey"]
        uid = snapshot.read("uid", netuid=netuid, hotkey_ss58=hotkey)
        if uid != receipt["validator_uid"]:
            return {
                **receipt,
                "status": "mismatched",
                "readback_block": block,
                "observed_weights": {},
                "reason": "Validator UID changed or was removed",
            }
        if receipt["reveal_round"] is not None:
            pending = snapshot.read("timelocked_weight_commits", netuid=netuid)
            if any(
                entry["hotkey"] == hotkey
                and entry["commit_block"] == receipt["inclusion_block"]
                and entry["reveal_round"] == receipt["reveal_round"]
                for batch in pending.values()
                for entry in batch
            ):
                return {
                    **receipt,
                    "status": "pending_reveal",
                    "readback_block": block,
                    "observed_weights": {},
                }
        row = snapshot.query(("SubtensorModule", "Weights"), [netuid, uid])
    except Exception as exc:  # noqa: BLE001 - readback failure must preserve a finalized reference
        # Keep the finalized transaction reference so the operator can retry just the read.
        return {
            **receipt,
            "status": "readback_unavailable",
            "readback_block": block,
            "observed_weights": {},
            "reason": type(exc).__name__,
        }
    observed = _fractions(row or [])
    expected = {int(uid): value for uid, value in receipt["expected_weights"].items()}
    matches = observed.keys() == expected.keys() and all(
        isclose(value, expected[uid], abs_tol=1e-12) for uid, value in observed.items()
    )
    return {
        **receipt,
        "status": "matched" if matches else "mismatched",
        "readback_block": block,
        "observed_weights": observed,
    }


def inspect_weights(receipt):
    """Repeat readback for a previously finalized receipt without signing a transaction."""
    sdk = _sdk()
    with sdk.Subtensor(receipt["network"]) as client:
        # Clear any transient diagnostics recorded by a previous read attempt.
        return _readback(client, {key: value for key, value in receipt.items() if key != "reason"})


def publish_weights(
    weights: dict[int, float], *, network: str, netuid: int, wallet: str, hotkey: str
) -> dict:
    """Submit a positive vector, wait for finalization, and return a public receipt."""
    if type(netuid) is not int or not 0 < netuid <= 65535:
        raise ValueError("NetUID must be an integer from 1 to 65535")
    if (
        not weights
        or any(
            type(uid) is not int
            or not 0 <= uid <= 65535
            or type(value) not in (int, float)
            or not isfinite(value)
            or value < 0
            for uid, value in weights.items()
        )
        or not any(weights.values())
    ):
        raise ValueError("Weights must include a positive, finite score for at least one valid UID")

    sdk = _sdk()
    signer = sdk.Wallet(name=wallet, hotkey=hotkey)
    address = signer.hotkey.ss58_address
    with sdk.Subtensor(network) as client:
        snapshot = client.at(client.finalized_block)
        uid = snapshot.read("uid", netuid=netuid, hotkey_ss58=address)
        if uid is None:
            raise ValueError(f"Validator hotkey {address} is not registered on NetUID {netuid}")
        version = snapshot.query(("SubtensorModule", "WeightsVersionKey"), [netuid]) or 0
        limit = snapshot.query(("SubtensorModule", "MaxWeightsLimit"), [netuid])
        miner_uids, values = zip(*sorted(weights.items()))
        if limit is not None and limit < 65535 and miner_uids != (uid,):
            values = sdk.intents.weights.clip_to_max_weight(values, limit / 65535)
        normalized = sdk.intents.weights.normalize(miner_uids, values)
        expected = _fractions(zip(*normalized))
        intent = sdk.SetWeights(netuid=netuid, weights=weights, version_key=version)
        result = client.execute(intent, signer, wait_for_inclusion=True, wait_for_finalization=True)
        result.raise_for_failure()
        if not result.extrinsic_id or not result.block_hash:
            raise RuntimeError("The chain did not return a finalized weight transaction reference")

        receipt = {
            "network": network,
            "netuid": netuid,
            "validator_hotkey": address,
            "validator_uid": uid,
            "extrinsic_id": result.extrinsic_id,
            "block_hash": result.block_hash,
            "inclusion_block": int(result.extrinsic_id.split("-", 1)[0]),
            "reveal_round": result.data.get("reveal_round"),
            "expected_weights": expected,
        }
        return _readback(client, receipt)


def main():
    parser = argparse.ArgumentParser(description="Inspect a finalized NetPulse weight receipt")
    parser.add_argument("receipt", type=Path, help="Path to a JSON weight receipt")
    args = parser.parse_args()
    try:
        receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
        observed = inspect_weights(receipt)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Could not inspect receipt: {exc}\n")
    print(json.dumps(observed, indent=2, sort_keys=True))
    return 0 if observed["status"] in {"matched", "pending_reveal"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
