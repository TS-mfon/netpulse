from dataclasses import dataclass

from netpulse.protocol import CAUSES, Case, Diagnosis


@dataclass(frozen=True, slots=True)
class Score:
    calibration: float = 0.0
    evidence: float = 0.0
    next_check: float = 0.0
    evidence_precision: float = 0.0
    accepted: bool = False

    @property
    def total(self):
        return 0.60 * self.calibration + 0.25 * self.evidence + 0.15 * self.next_check


def grade(case: Case, diagnosis: Diagnosis | None, *, late: bool = False) -> Score:
    if late or diagnosis is None or diagnosis.case_id != case.challenge.case_id:
        return Score()

    try:
        diagnosis = Diagnosis.from_dict(diagnosis.to_dict())
    except (TypeError, ValueError):
        return Score()
    calibration = max(
        0.0,
        1
        - 0.5
        * sum((diagnosis.probabilities[cause] - int(case.cause == cause)) ** 2 for cause in CAUSES),
    )

    cited = set(diagnosis.evidence_ids)
    expected = set(case.evidence_ids)
    available = {item.id for item in case.challenge.evidence}
    correct = len(cited & expected) if cited <= available else 0
    precision = correct / len(cited) if cited else 0.0
    evidence = 2 * correct / (len(cited) + len(expected)) if cited or expected else 1.0
    next_check = float(diagnosis.next_check in case.useful_checks)
    return Score(calibration, evidence, next_check, precision, accepted=True)
