"""The miner wire format and the validator-only answer key."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import isclose, isfinite
from types import MappingProxyType

CAUSES = (
    "resolver_timeout",
    "stale_cache",
    "missing_record",
    "split_horizon",
    "insufficient_evidence",
)
CHECKS = (
    "query_configured_resolver",
    "compare_authoritative",
    "query_authoritative",
    "compare_resolvers",
    "collect_more_evidence",
)


def _object(value, fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError(f"Expected an object with fields {', '.join(fields)}")
    return value


def _string(value, limit=256):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Expected a non-empty string of at most {limit} characters")
    return value


@dataclass(frozen=True, slots=True)
class Evidence:
    id: str
    source: str
    observation: str
    value: str

    def to_dict(self):
        return {
            "id": self.id,
            "source": self.source,
            "observation": self.observation,
            "value": self.value,
        }

    @classmethod
    def from_dict(cls, payload):
        row = _object(payload, ("id", "source", "observation", "value"))
        return cls(
            _string(row["id"], 64),
            _string(row["source"], 64),
            _string(row["observation"], 64),
            _string(row["value"]),
        )


@dataclass(frozen=True, slots=True)
class Challenge:
    case_id: str
    evidence: tuple[Evidence, ...]

    def to_dict(self):
        return {"case_id": self.case_id, "evidence": [row.to_dict() for row in self.evidence]}

    @classmethod
    def from_dict(cls, payload):
        row = _object(payload, ("case_id", "evidence"))
        if not isinstance(row["evidence"], list) or not 1 <= len(row["evidence"]) <= 32:
            raise ValueError("Expected between 1 and 32 evidence records")
        evidence = tuple(Evidence.from_dict(item) for item in row["evidence"])
        if len({item.id for item in evidence}) != len(evidence):
            raise ValueError("Evidence IDs must be unique")
        return cls(_string(row["case_id"], 128), evidence)


@dataclass(frozen=True, slots=True)
class Case:
    challenge: Challenge
    cause: str
    evidence_ids: tuple[str, ...]
    useful_checks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Diagnosis:
    case_id: str
    probabilities: Mapping[str, float]
    evidence_ids: tuple[str, ...]
    next_check: str

    def __post_init__(self):
        object.__setattr__(self, "probabilities", MappingProxyType(dict(self.probabilities)))

    @property
    def cause(self):
        return max(CAUSES, key=self.probabilities.__getitem__)

    def to_dict(self):
        return {
            "case_id": self.case_id,
            "probabilities": dict(self.probabilities),
            "evidence_ids": list(self.evidence_ids),
            "next_check": self.next_check,
        }

    @classmethod
    def from_dict(cls, payload):
        row = _object(payload, ("case_id", "probabilities", "evidence_ids", "next_check"))
        probabilities = _object(row["probabilities"], CAUSES)
        if any(
            type(value) not in (int, float) or not 0 <= value <= 1 or not isfinite(value)
            for value in probabilities.values()
        ):
            raise ValueError("Expected finite probabilities between 0 and 1")
        if not isclose(sum(probabilities.values()), 1.0, abs_tol=1e-6):
            raise ValueError("Probabilities must sum to 1")
        citations = row["evidence_ids"]
        if not isinstance(citations, list) or len(citations) > 3:
            raise ValueError("Expected up to three evidence IDs")
        ids = tuple(_string(citation, 64) for citation in citations)
        if len(set(ids)) != len(ids):
            raise ValueError("Evidence IDs must be unique")
        if row["next_check"] not in CHECKS:
            raise ValueError("Unknown diagnostic check")
        return cls(_string(row["case_id"], 128), probabilities, ids, row["next_check"])
