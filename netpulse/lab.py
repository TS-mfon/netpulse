"""Reproduce DNS faults against isolated DNS fixtures and verify recovery."""

import hashlib
import socket
from dataclasses import dataclass, replace
from ipaddress import IPv4Address
from random import Random
from struct import Struct

from .protocol import Case, Challenge, Evidence

_HEADER = Struct("!6H")
_QUESTION_TYPE = Struct("!HH")
_A_RECORD = Struct("!HHHIH")
_CONFIGURED = "configured-resolver"
_AUTHORITY = "authoritative"
_ALTERNATE = "alternate-resolver"
_DNS_ANSWER = "dns_answer"
_CAUSE_CHECKS = {
    "resolver_timeout": "query_configured_resolver",
    "stale_cache": "compare_authoritative",
    "missing_record": "query_authoritative",
    "split_horizon": "compare_resolvers",
    "insufficient_evidence": "collect_more_evidence",
}


@dataclass(frozen=True)
class _Template:
    topology: str
    view: str
    has_alternate: bool
    other_view_has_record: bool = True
    caches_missing_record: bool = False


_TEMPLATES = {
    "public": (
        _Template("office-lan", "private", False),
        _Template("guest-lan", "public", True),
    ),
    "heldout": (
        _Template("remote-vpn", "private", True, other_view_has_record=False),
        _Template("regional-branch", "private", False),
        _Template("failover-site", "public", True),
        _Template("dual-isp-edge", "public", False, caches_missing_record=True),
        _Template("satellite-office", "private", True),
    ),
}


@dataclass(frozen=True)
class _DnsState:
    required_view: str
    resolver_view: str
    intended_record: str | None
    other_record: str | None
    cached_record: str | None = None
    use_cache: bool = False
    resolver_offline: bool = False

    def answer(self, source: str, packet: bytes) -> bytes | None:
        if source != _CONFIGURED:
            return _answer(packet, self.intended_record, authoritative=source == _AUTHORITY)
        if self.resolver_offline:
            return None
        if self.resolver_view != self.required_view:
            return _answer(packet, self.other_record)
        address = self.cached_record if self.use_cache else self.intended_record
        return _answer(packet, address)


def _question(name: str, transaction_id: int) -> bytes:
    labels = tuple(label.encode("ascii") for label in name.split("."))
    wire_name = b"".join(bytes([len(label)]) + label for label in labels) + b"\0"
    return _HEADER.pack(transaction_id, 0x0100, 1, 0, 0, 0) + wire_name + _QUESTION_TYPE.pack(1, 1)


def _answer(question: bytes, address: str | None, *, authoritative: bool = False) -> bytes:
    transaction_id, query_flags, _, _, _, _ = _HEADER.unpack_from(question)
    response_flags = 0x8000 | (query_flags & 0x0100) | (0x0400 if authoritative else 0x0080)
    if address is None:
        return (
            _HEADER.pack(transaction_id, response_flags | 3, 1, 0, 0, 0) + question[_HEADER.size :]
        )
    answer_record = _A_RECORD.pack(0xC00C, 1, 1, 60, 4) + IPv4Address(address).packed
    return (
        _HEADER.pack(transaction_id, response_flags, 1, 1, 0, 0)
        + question[_HEADER.size :]
        + answer_record
    )


def _wire_exchange(state: _DnsState, source: str, packet: bytes, transport: str) -> bytes | None:
    if transport == "memory":
        return state.answer(source, packet)
    loopback = ("127.0.0.1", 0)
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client,
    ):
        server.settimeout(1.0)
        client.settimeout(0.1)
        server.bind(loopback)
        client.sendto(packet, server.getsockname())
        request, address = server.recvfrom(512)
        answer = state.answer(source, request)
        if answer is not None:
            server.sendto(answer, address)
        try:
            return client.recvfrom(512)[0]
        except TimeoutError:
            if answer is not None:
                raise
            return None


def _observe(state: _DnsState, source: str, packet: bytes, transport: str) -> str:
    reply = _wire_exchange(state, source, packet, transport)
    if reply is None:
        return "TIMEOUT"
    transaction_id, flags, questions, answers, _, _ = _HEADER.unpack_from(reply)
    if transaction_id != _HEADER.unpack_from(packet)[0] or not flags & 0x8000 or questions != 1:
        raise RuntimeError("DNS fixture returned an invalid response header")
    if (flags & 0xF, answers) == (3, 0):
        return "NXDOMAIN"
    if (flags & 0xF, answers) == (0, 1):
        return f"NOERROR {IPv4Address(reply[-4:])}"
    raise RuntimeError("DNS fixture returned an unexpected answer")


def _faulted_states(
    healthy: _DnsState, cause: str, old_address: str | None
) -> tuple[_DnsState, _DnsState | None]:
    opposite_view = "public" if healthy.required_view == "private" else "private"
    if cause == "resolver_timeout":
        return replace(healthy, resolver_offline=True), None
    if cause == "stale_cache":
        return replace(healthy, cached_record=old_address, use_cache=True), None
    if cause == "split_horizon":
        return replace(healthy, resolver_view=opposite_view), None
    if cause == "missing_record":
        return replace(healthy, intended_record=None), None
    return (
        replace(healthy, intended_record=None),
        replace(healthy, resolver_view=opposite_view, other_record=None),
    )


def _supporting_observations(cause: str) -> set[tuple[str, str]]:
    configured_answer = (_CONFIGURED, _DNS_ANSWER)
    if cause == "split_horizon":
        return {
            configured_answer,
            (_CONFIGURED, "resolver_view"),
            ("client", "required_view"),
        }
    if cause == "insufficient_evidence":
        return {configured_answer}
    return {configured_answer, (_AUTHORITY, _DNS_ANSWER)}


def _challenge_rows(
    template: _Template,
    query: str,
    state: _DnsState,
    answer: str,
    packet: bytes,
    transport: str,
    ambiguous: bool,
) -> list[tuple[str, str, str]]:
    rows = [
        ("client", "topology", template.topology),
        ("client", "query_name", query),
        (_CONFIGURED, _DNS_ANSWER, answer),
    ]
    if ambiguous:
        return rows
    rows.extend(
        [
            ("client", "required_view", state.required_view),
            (_CONFIGURED, "resolver_view", state.resolver_view),
            (_AUTHORITY, _DNS_ANSWER, _observe(state, _AUTHORITY, packet, transport)),
        ]
    )
    if template.has_alternate:
        rows.append((_ALTERNATE, _DNS_ANSWER, _observe(state, _ALTERNATE, packet, transport)))
    return rows


def _make_case(template: _Template, cause: str, random: Random, transport: str) -> Case:
    case_id = random.getrandbits(128).to_bytes(16, "big").hex()
    name = f"app-{random.getrandbits(56):014x}.example.test"
    intended, other, old = (f"192.0.2.{host}" for host in random.sample(range(1, 255), 3))
    healthy = _DnsState(
        template.view,
        template.view,
        intended,
        other if template.other_view_has_record else None,
    )
    old_record = None if template.caches_missing_record else old
    faulted, alternate_hypothesis = _faulted_states(healthy, cause, old_record)
    packet = _question(name, random.randrange(65536))
    fault_answer = _observe(faulted, _CONFIGURED, packet, transport)
    recovered_answer = _observe(healthy, _CONFIGURED, packet, transport)
    if recovered_answer != f"NOERROR {intended}" or recovered_answer == fault_answer:
        raise RuntimeError(f"DNS fixture did not recover for case {case_id}")
    if alternate_hypothesis is not None:
        alternative_answer = _observe(alternate_hypothesis, _CONFIGURED, packet, transport)
        if fault_answer != alternative_answer:
            raise RuntimeError(f"DNS fixture is distinguishable for case {case_id}")
    rows = _challenge_rows(
        template,
        name,
        faulted,
        fault_answer,
        packet,
        transport,
        alternate_hypothesis is not None,
    )
    random.shuffle(rows)
    evidence = tuple(
        Evidence(f"e{index}", source, observation, value)
        for index, (source, observation, value) in enumerate(rows, 1)
    )
    supporting = _supporting_observations(cause)
    evidence_ids = tuple(row.id for row in evidence if (row.source, row.observation) in supporting)
    return Case(Challenge(case_id, evidence), cause, evidence_ids, (_CAUSE_CHECKS[cause],))


def generate_cases(
    split: str, *, seed: int | None = None, transport: str = "memory"
) -> tuple[Case, ...]:
    """Create balanced cases. Supply a private seed for held-out validator use."""
    if split not in _TEMPLATES:
        raise ValueError(f"Unknown DNS case split: {split!r}")
    if transport not in {"memory", "udp"}:
        raise ValueError(f"Unknown DNS transport: {transport!r}")
    seed_bytes = hashlib.sha256(f"netpulse-dns-v1:{split}:{seed}".encode()).digest()
    random = Random(int.from_bytes(seed_bytes, "big"))
    instances = 1 if split == "public" else 2
    scenarios = [
        (template, cause)
        for template in _TEMPLATES[split]
        for cause in _CAUSE_CHECKS
        for _ in range(instances)
    ]
    random.shuffle(scenarios)
    return tuple(_make_case(template, cause, random, transport) for template, cause in scenarios)
