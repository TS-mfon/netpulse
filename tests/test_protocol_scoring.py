import math
import unittest

from netpulse.protocol import CAUSES, Case, Challenge, Diagnosis, Evidence
from netpulse.scoring import grade


class ScorerTests(unittest.TestCase):
    def setUp(self):
        self.challenge = Challenge(
            "dns-a",
            (
                Evidence("one", "configured-resolver", "dns_answer", "TIMEOUT"),
                Evidence("two", "authoritative", "dns_answer", "NOERROR 192.0.2.1"),
                Evidence("three", "client", "query_name", "service.test"),
            ),
        )
        self.case = Case(
            self.challenge, "resolver_timeout", ("one", "two"), ("query_configured_resolver",)
        )

    def diagnosis(
        self,
        *,
        cause="resolver_timeout",
        evidence=("one", "two"),
        check="query_configured_resolver",
        case_id="dns-a",
    ):
        probabilities = {name: float(name == cause) for name in CAUSES}
        return Diagnosis(case_id, probabilities, evidence, check)

    def test_correct_supported_and_actionable_earns_full_credit(self):
        self.assertEqual(grade(self.case, self.diagnosis()).total, 1.0)

    def test_extra_evidence_costs_credit_even_when_answer_is_correct(self):
        result = grade(self.case, self.diagnosis(evidence=("one", "two", "three")))
        self.assertAlmostEqual(result.evidence, 0.8)
        self.assertAlmostEqual(result.total, 0.95)

    def test_wrong_certain_diagnosis_has_no_calibration_credit(self):
        self.assertEqual(grade(self.case, self.diagnosis(cause="stale_cache")).calibration, 0)

    def test_replayed_old_case_and_missing_response_receive_zero(self):
        self.assertEqual(grade(self.case, self.diagnosis(case_id="older")).total, 0)
        self.assertEqual(grade(self.case, None).total, 0)
        self.assertEqual(grade(self.case, self.diagnosis(), late=True).total, 0)

    def test_probability_schema_rejects_nan_and_boolean(self):
        for invalid in (math.nan, True):
            response = self.diagnosis().to_dict()
            response["probabilities"]["resolver_timeout"] = invalid
            with self.assertRaises(ValueError):
                Diagnosis.from_dict(response)

    def test_protocol_rejects_unknown_keys_and_duplicate_citations(self):
        response = self.diagnosis().to_dict()
        with self.assertRaises(ValueError):
            Diagnosis.from_dict(response | {"ground_truth": "resolver_timeout"})
        with self.assertRaises(ValueError):
            Diagnosis.from_dict(response | {"evidence_ids": ["one", "one"]})

    def test_evidence_without_a_challenge_record_receive_zero_evidence_credit(self):
        result = grade(self.case, self.diagnosis(evidence=("one", "invented")))
        self.assertEqual(result.evidence, 0)

    def test_challenge_roundtrip_contains_only_miner_visible_fields(self):
        payload = self.challenge.to_dict()
        self.assertEqual(set(payload), {"case_id", "evidence"})
        self.assertEqual(Challenge.from_dict(payload), self.challenge)
