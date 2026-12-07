# NetPulse

NetPulse scores evidence-backed DNS incident diagnosis on Bittensor. Each miner supplies five outcome probabilities, references the observations behind its answer, and recommends a next check. Validators can grade responses against reproducible DNS faults and submit the resulting weights.

**Track 1 · Build a Subnet.** NetPulse is active on public Bittensor Testnet as **NetUID 679**, with validator UID 0 and miner UIDs 1 and 2. Two separate miner processes served 100 authenticated responses over localhost TCP. The validator's first timelocked commitment finalized in block 8,603,040. Both revealed weights matched the finalized chain state. [Testnet receipt](docs/testnet-weight-receipt.json) · [Localhost test](docs/testnet.md#test-the-registered-miners-on-the-same-device)

## Run the prototype

Python 3.10 or later is enough for the local demo.

```sh
python -m netpulse cases --report public-cases.json
python -m netpulse demo --report benchmark.json
python -m unittest discover -s tests -v
```

Add `--lab-transport udp` to generate cases over isolated loopback UDP. The default uses the same DNS packet encoder and decoder in memory. The Docker recipe exercises the UDP variant without external network access.

```sh
docker build -f Dockerfile.lab -t netpulse-dns-lab .
docker run --rm --network none netpulse-dns-lab
```

Install the pinned SDK with `pip install '.[testnet]'` to run `python -m netpulse demo --signed` with real ephemeral hotkeys. For public deployment, follow the [Testnet runbook](docs/testnet.md).

## From DNS evidence to weights

1. The validator generates cases for resolver timeout, stale cache, missing authoritative record, DNS view mismatch, and insufficient evidence. It verifies the configured resolver recovers when the fault is removed. In the insufficient-evidence cases, two faults reproduce the same observations.
2. Both miners see equivalent telemetry. Each receives a fresh challenge ID and its own evidence references. The `POST /v1/diagnose` challenge contains `case_id` and `evidence`, a list of records with `id`, `source`, `observation`, and `value`. The response contains `case_id`, `probabilities`, `evidence_ids`, and `next_check`. The live workers authenticate both directions with Bittensor hotkeys.
3. Each accepted response earns **60%** from normalized multiclass Brier score, **25%** from evidence F1, and **15%** from the accepted diagnostic check. References to unknown evidence earn zero evidence credit. Responses with expired signatures, a stale challenge ID, an invalid schema, or a missed deadline score zero.
4. Mean case scores become relative miner weights. The validator reports authenticated-response counts and declines to publish a batch with fewer than two responding miners. When enabled, the Bittensor SDK submits the weights and the validator produces a readback receipt.

The lab cases use synthetic DNS data and TEST-NET addresses. The two miners and one validator demonstrate the scoring flow under team control. Broader resistance to answer sharing and the value to MSPs need independent miners and production data. Local timings include Bittensor signature verification in signed mode and omit network and chain latency.

## Submission materials

- [Checkpoint proposal](docs/proposal.md) and [short pitch](docs/pitch.md)
- [Recorded benchmark and results](docs/benchmark.md)
- [Demo walkthrough](docs/demo.md)
- [Bittensor validator docs](https://www.bittensor.com/docs/guides/validating) and [organizer rules](https://www.hackquest.io/hackathons/2026-Bittensor-Global-Hackathon)
