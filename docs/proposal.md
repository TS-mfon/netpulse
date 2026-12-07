# NetPulse · Checkpoint 1 proposal

**Track 1 — Build a Subnet**

NetPulse is a Bittensor subnet for evidence-backed DNS incident diagnosis. Miners compete to identify the most likely cause of a DNS failure, cite the observations that support it, and select the next diagnostic check. The first users are managed service provider (MSP) teams deciding whether to escalate an incident and what to collect before handing it off.

## Proposed solution

An isolated DNS lab generates reproducible cases for resolver timeouts, stale cached answers, missing authoritative records, split-horizon misconfiguration, and insufficient evidence. For each confirmed fault, the lab verifies that restoring the healthy configuration resolves the symptom. Cases with insufficient evidence deliberately leave several causes plausible from the supplied observations. A versioned case bundle includes structured DNS observations with stable IDs. Each miner submits probabilities across the five outcomes, up to three evidence IDs, and one next check from a predefined catalog.

The proof of concept will publish ten example cases and evaluate miners on fifty held-out cases drawn from separate scenario templates. It will report top-1 accuracy, probability calibration, evidence precision, timeout rate, and latency. Two similar-looking DNS failures with different causes will anchor the demo.

## Architecture and Bittensor integration

The prototype consists of a Python DNS lab, two miner implementations, and a validator. A rules-based miner supplies a transparent baseline and a model-based miner tests whether a different approach improves outcomes. Miners receive case evidence through hotkey-signed HTTP requests. The lab keeps labels and accepted evidence and diagnostic checks on the validator side. [Bittensor signed requests](https://www.bittensor.com/docs/guides/signed-requests)

The validator combines calibrated diagnosis (60%, using multiclass Brier scoring), evidence support (25%), and utility of the next check (15%). Malformed or late responses score zero. Evaluation replays cover overconfident guesses, bulk citations, and reused answers across cases. The validator converts the measured scores to relative weights and submits them using the Bittensor v11 SDK. Yuma aggregates validator weights to determine subnet incentives. A first testnet demonstration will show one team-operated validator, two registered miners, a Testnet NetUID, and finalized weight evidence. [Validator guide](https://www.bittensor.com/docs/guides/validating) · [Yuma Consensus](https://www.bittensor.com/docs/internals/consensus)

## Roadmap

- **December 6–15:** Build the lab, benchmark, scorer, and two miners. Request testTAO and check subnet registration and activation on the public Testnet. [Testnet setup](https://guides.learnbittensor.org/subnets/create-a-subnet)
- **By December 22:** Run the working prototype checkpoint demo. Target live miner responses and a finalized validator weight update.
- **By December 27:** Reproduce the benchmark from documented setup, record the demo, and finish the pitch and submission assets.
- **By January 12:** Submit the source repository, demo, pitch, and public Testnet NetUID. [Organizer schedule and requirements](https://www.hackquest.io/hackathons/2026-Bittensor-Global-Hackathon)

The post-hackathon goal is an MSP pilot comparing manual and NetPulse-assisted DNS triage. The pilot will measure time to a useful next check, correct escalation, and cost per completed diagnosis. An incident API priced per completed diagnosis is the first commercial hypothesis.
