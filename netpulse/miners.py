from collections import Counter
from collections.abc import Iterable
from math import exp, log

from .protocol import CAUSES, CHECKS, Case, Diagnosis


def _observations(challenge):
    return {(row.source, row.observation): row for row in challenge.evidence}


_CONFIGURED = ("configured-resolver", "dns_answer")
_AUTHORITATIVE = ("authoritative", "dns_answer")
_CLIENT_VIEW = ("client", "required_view")
_RESOLVER_VIEW = ("configured-resolver", "resolver_view")


def _conditions(challenge):
    rows = _observations(challenge)

    def value(key):
        return rows[key].value if key in rows else ""

    configured = value(_CONFIGURED)
    authority = value(_AUTHORITATIVE)
    views = (value(_CLIENT_VIEW), value(_RESOLVER_VIEW))
    return configured, authority, all(views) and views[0] != views[1]


def _reply(challenge, probabilities):
    cause = max(CAUSES, key=probabilities.__getitem__)
    rows = _observations(challenge)
    if cause == "split_horizon":
        supporting = (_CONFIGURED, _CLIENT_VIEW, _RESOLVER_VIEW)
    elif cause == "insufficient_evidence":
        supporting = (_CONFIGURED,)
    else:
        supporting = (_CONFIGURED, _AUTHORITATIVE)
    return Diagnosis(
        challenge.case_id,
        probabilities,
        tuple(rows[key].id for key in supporting if key in rows),
        CHECKS[CAUSES.index(cause)],
    )


def rules_miner(challenge):
    configured, authority, view_mismatch = _conditions(challenge)
    if not authority or not configured:
        cause = "insufficient_evidence"
    elif configured == "TIMEOUT" and authority.startswith("NOERROR"):
        cause = "resolver_timeout"
    elif view_mismatch:
        cause = "split_horizon"
    elif configured == authority == "NXDOMAIN":
        cause = "missing_record"
    elif configured != authority and authority.startswith("NOERROR"):
        cause = "stale_cache"
    else:
        cause = "insufficient_evidence"
    return _reply(challenge, {label: 0.92 if label == cause else 0.02 for label in CAUSES})


def _features(challenge):
    configured, authority, view_mismatch = _conditions(challenge)
    return (
        configured.split(" ", 1)[0],
        authority.split(" ", 1)[0],
        bool(authority and configured == authority),
        view_mismatch,
    )


def model_miner(training_cases: Iterable[Case]):
    """Train a categorical naive Bayes classifier on labeled public cases."""
    training = tuple((case.cause, _features(case.challenge)) for case in training_cases)
    label_count = Counter(label for label, _ in training)
    if set(label_count) != set(CAUSES):
        raise ValueError("Model training requires samples from every cause")
    feature_count = Counter(
        (label, index, value)
        for label, features in training
        for index, value in enumerate(features)
    )
    domains = tuple(
        len({values[index] for _, values in training}) + 1 for index in range(len(training[0][1]))
    )

    def predict(challenge):
        features = _features(challenge)
        scores = {}
        for label in CAUSES:
            count = label_count[label]
            scores[label] = log(count / len(training)) + sum(
                log((feature_count[label, index, value] + 1) / (count + domains[index]))
                for index, value in enumerate(features)
            )
        unnormalized = {label: exp(score - max(scores.values())) for label, score in scores.items()}
        total = sum(unnormalized.values())
        return _reply(challenge, {label: value / total for label, value in unnormalized.items()})

    return predict


def uniform_miner(challenge):
    return Diagnosis(
        challenge.case_id, dict.fromkeys(CAUSES, 1 / len(CAUSES)), (), "collect_more_evidence"
    )


def constant_miner(challenge):
    probabilities = {label: float(label == "resolver_timeout") for label in CAUSES}
    return Diagnosis(challenge.case_id, probabilities, (), "query_configured_resolver")
