from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from hashlib import sha256
from math import ceil, isfinite
from statistics import mean
from time import perf_counter
from uuid import uuid4

from .protocol import Case, Challenge, Diagnosis
from .scoring import grade


@dataclass(frozen=True, slots=True)
class Miner:
    uid: int
    name: str
    diagnose: Callable[[Challenge], Diagnosis | None]


def retarget(case: Case, request_id: str) -> Case:
    """Bind evidence IDs and the answer key to one evaluation request."""
    ids = {
        row.id: sha256(f"{request_id}:{row.id}".encode()).hexdigest()[:16]
        for row in case.challenge.evidence
    }
    challenge = Challenge(
        request_id, tuple(replace(row, id=ids[row.id]) for row in case.challenge.evidence)
    )
    return replace(case, challenge=challenge, evidence_ids=tuple(ids[i] for i in case.evidence_ids))


def _measure(case, miner, timeout):
    challenge = retarget(case, uuid4().hex)
    start = perf_counter()
    diagnosis, timed_out, error = None, False, None
    try:
        diagnosis = miner.diagnose(challenge.challenge)
    except TimeoutError:
        timed_out = True
    except (OSError, ValueError) as exc:
        error = str(exc)
    seconds = perf_counter() - start
    timed_out = timed_out or seconds > timeout
    result = grade(challenge, diagnosis, late=timed_out)
    return {
        "case_id": case.challenge.case_id,
        "expected": case.cause,
        "predicted": diagnosis.cause if result.accepted else None,
        "probabilities": dict(diagnosis.probabilities) if result.accepted else None,
        "accepted": result.accepted,
        "timed_out": timed_out,
        "error": error,
        "latency_ms": seconds * 1000,
        "score": result.total,
        "calibration": result.calibration,
        "evidence_score": result.evidence,
        "evidence_precision": result.evidence_precision,
        "next_check_score": result.next_check,
    }


def _summarize(miner, case_results):
    latencies = sorted(row["latency_ms"] for row in case_results if row["accepted"])
    size = len(case_results)
    responses = sum(row["accepted"] for row in case_results)
    timeouts = sum(row["timed_out"] for row in case_results)
    return {
        "uid": miner.uid,
        "name": miner.name,
        "accuracy": sum(row["expected"] == row["predicted"] for row in case_results) / size,
        "mean_score": mean(row["score"] for row in case_results),
        "mean_brier": mean(2 * (1 - row["calibration"]) for row in case_results if row["accepted"])
        if responses
        else None,
        "evidence_precision": mean(row["evidence_precision"] for row in case_results),
        "p95_latency_ms": latencies[ceil(0.95 * len(latencies)) - 1] if latencies else None,
        "responses": responses,
        "timeouts": timeouts,
        "timeout_rate": timeouts / size,
        "rejected": size - responses - timeouts,
        "cases": case_results,
    }


def evaluate(cases: Iterable[Case], miners: Iterable[Miner], *, timeout: float):
    batch = tuple(cases)
    participants = tuple(miners)
    if not batch or not participants:
        raise ValueError("A batch must contain cases and miners")
    if not isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout must be finite and positive")
    if len({miner.uid for miner in participants}) != len(participants):
        raise ValueError("Miner UIDs must be unique")

    reports = tuple(
        _summarize(miner, [_measure(case, miner, timeout) for case in batch])
        for miner in participants
    )
    total = sum(report["mean_score"] for report in reports)
    return {
        "cases": len(batch),
        "outcomes": dict(Counter(case.cause for case in batch)),
        "miners": list(reports),
        "weights": {report["uid"]: report["mean_score"] / total for report in reports}
        if total
        else {},
    }
