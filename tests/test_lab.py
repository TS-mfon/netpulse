import os
import socket
import unittest
from collections import Counter

from netpulse.lab import generate_cases


class DnsLabTest(unittest.TestCase):
    def test_curated_splits_are_balanced_and_reproducible(self):
        public = tuple(generate_cases("public"))
        heldout = tuple(generate_cases("heldout", seed=30))
        self.assertEqual(
            Counter(case.cause for case in public),
            {
                "resolver_timeout": 2,
                "stale_cache": 2,
                "missing_record": 2,
                "split_horizon": 2,
                "insufficient_evidence": 2,
            },
        )
        self.assertEqual(
            Counter(case.cause for case in heldout),
            {name: 10 for name in {case.cause for case in public}},
        )
        self.assertEqual(heldout, tuple(generate_cases("heldout", seed=30)))
        self.assertNotEqual(heldout, tuple(generate_cases("heldout", seed=31)))
        self.assertEqual(len({case.challenge.case_id for case in public + heldout}), 60)

        def topologies(cases):
            return {
                row.value
                for case in cases
                for row in case.challenge.evidence
                if row.observation == "topology"
            }

        self.assertTrue(topologies(public).isdisjoint(topologies(heldout)))

    def test_cases_expose_dns_observations_and_grounded_citations(self):
        cases = tuple(generate_cases("public"))
        for case in cases:
            rows = {row.id: row for row in case.challenge.evidence}
            self.assertEqual(len(rows), len(case.challenge.evidence))
            self.assertTrue(set(case.evidence_ids).issubset(rows))
            self.assertTrue(case.useful_checks)
            self.assertNotIn(case.cause, case.challenge.case_id)
            self.assertNotIn(case.cause, {row.value for row in rows.values()})
            answers = {
                row.source: row.value for row in rows.values() if row.observation == "dns_answer"
            }
            if case.cause == "resolver_timeout":
                self.assertEqual(answers["configured-resolver"], "TIMEOUT")
                self.assertTrue(answers["authoritative"].startswith("NOERROR "))
            elif case.cause == "missing_record":
                self.assertEqual(answers["configured-resolver"], "NXDOMAIN")
                self.assertEqual(answers["authoritative"], "NXDOMAIN")
            elif case.cause == "insufficient_evidence":
                self.assertEqual(answers, {"configured-resolver": "NXDOMAIN"})
            else:
                self.assertTrue(answers["configured-resolver"].startswith("NOERROR "))
                self.assertNotEqual(answers["configured-resolver"], answers["authoritative"])
                views = {
                    row.observation: row.value
                    for row in rows.values()
                    if row.observation in {"required_view", "resolver_view"}
                }
                self.assertEqual(
                    views["required_view"] == views["resolver_view"],
                    case.cause == "stale_cache",
                )

    def test_loopback_transport_produces_same_observations(self):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(("127.0.0.1", 0))
        except OSError as error:
            if os.environ.get("NETPULSE_REQUIRE_UDP") == "1":
                raise
            self.skipTest(f"Loopback UDP is unavailable: {error}")
        self.assertEqual(
            tuple(generate_cases("public")),
            tuple(generate_cases("public", transport="udp")),
        )
        self.assertEqual(
            tuple(generate_cases("heldout", seed=30)),
            tuple(generate_cases("heldout", seed=30, transport="udp")),
        )

    def test_heldout_cases_distinguish_two_causes_of_a_negative_answer(self):
        cases = tuple(generate_cases("heldout", seed=123))
        negative_answers = {}
        for case in cases:
            facts = {(row.source, row.observation): row.value for row in case.challenge.evidence}
            authoritative = facts.get(("authoritative", "dns_answer"), "")
            if facts[
                ("configured-resolver", "dns_answer")
            ] == "NXDOMAIN" and authoritative.startswith("NOERROR "):
                view_matches = (
                    facts[("client", "required_view")]
                    == facts[("configured-resolver", "resolver_view")]
                )
                negative_answers.setdefault(case.cause, set()).add(view_matches)
        self.assertEqual(negative_answers, {"split_horizon": {False}, "stale_cache": {True}})

    def test_rejects_unknown_split(self):
        with self.assertRaisesRegex(ValueError, "split"):
            tuple(generate_cases("eval"))
