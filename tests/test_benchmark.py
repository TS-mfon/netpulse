import unittest

from netpulse.benchmark import Miner, evaluate, retarget
from netpulse.lab import generate_cases
from netpulse.miners import model_miner, rules_miner, uniform_miner
from netpulse.protocol import CAUSES, Diagnosis


class BenchmarkTests(unittest.TestCase):
    def test_challenge_retargets_citations_and_keeps_grading_consistent(self):
        case = generate_cases("public")[0]
        sent = retarget(case, "new-request")
        self.assertEqual(sent.challenge.case_id, "new-request")
        self.assertTrue(set(sent.evidence_ids) <= {row.id for row in sent.challenge.evidence})
        self.assertFalse(set(sent.evidence_ids) & set(case.evidence_ids))
        self.assertEqual(rules_miner(sent.challenge).cause, case.cause)

    def test_public_and_heldout_run_produce_balanced_report_and_weights(self):
        cases = generate_cases("heldout")
        miners = (
            Miner(11, "rules", rules_miner),
            Miner(12, "model", model_miner(generate_cases("public"))),
            Miner(13, "uniform", uniform_miner),
        )
        report = evaluate(cases, miners, timeout=1.0)
        self.assertEqual(report["cases"], 50)
        self.assertEqual(set(report["outcomes"]), set(CAUSES))
        self.assertTrue(all(count == 10 for count in report["outcomes"].values()))
        self.assertGreater(report["miners"][0]["accuracy"], report["miners"][2]["accuracy"])
        self.assertGreater(report["weights"][11], report["weights"][13])
        self.assertAlmostEqual(sum(report["weights"].values()), 1)
        self.assertEqual(len(report["miners"][0]["cases"]), 50)

    def test_declines_all_failed_batch(self):
        report = evaluate(
            generate_cases("public"), (Miner(11, "offline", lambda _: None),), timeout=1.0
        )
        self.assertEqual(report["weights"], {})
        self.assertEqual(report["miners"][0]["responses"], 0)

    def test_invalid_and_timed_out_miner_responses_are_scored_zero(self):
        def unknown_case(challenge):
            result = rules_miner(challenge)
            return Diagnosis(
                "different-case", result.probabilities, result.evidence_ids, result.next_check
            )

        def timeout(_challenge):
            raise TimeoutError

        miners = (Miner(11, "old", unknown_case), Miner(12, "late", timeout))
        report = evaluate(generate_cases("public"), miners, timeout=1.0)
        self.assertEqual(report["weights"], {})
        self.assertEqual(report["miners"][0]["rejected"], 10)
        self.assertEqual(report["miners"][1]["timeouts"], 10)
