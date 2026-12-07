# Local benchmark · December 5, 2026

NetPulse evaluated 50 held-out synthetic incidents, ten for each outcome. All 150 model responses were authenticated with ephemeral Bittensor SDK v11 hotkeys. The classifier trained only on the ten public cases. The recorded run used in-memory DNS packets and local signature verification.

| Miner | Top-1 accuracy | Mean Brier ↓ | Evidence precision | Mean score | p95 latency | Timeout rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules | 100% | 0.008 | 100% | 0.998 | 3.92 ms | 0% |
| Trained classifier | 96% | 0.177 | 100% | 0.941 | 4.27 ms | 0% |
| Constant guess | 20% | 1.600 | 0% | 0.150 | 4.03 ms | 0% |

Evidence precision measures the fraction of references that support the confirmed incident. Empty references receive zero. The separate evidence F1 component also penalizes missing references. Latency includes local signing, verification, serialization, and inference. Internet latency and Testnet confirmation time were outside the measurement.

The rules miner won this controlled benchmark. The classifier misclassified both held-out stale negative-cache incidents, where the configured resolver says NXDOMAIN while the intended authoritative server resolves. Both miners scored substantially higher than the constant baseline. The resulting candidate weights were 47.77%, 45.05%, and 7.18%. This is a demonstration of the scoring mechanism on synthetic data.

```sh
python -m pip install '.[testnet]'
python -m netpulse demo --signed --report benchmark.json
```

[Recorded per-case results](local-benchmark.json) · [Testnet verification](testnet.md)

## Localhost TCP run · December 7, 2026

Two separate miner processes served 50 held-out cases each over localhost. The validator verified the three registrations on public Testnet NetUID 679 before scoring. All 100 signed responses were accepted, with zero timeouts or rejections. Scoring took 0.30 seconds.

| Miner | UID | Accuracy | Mean score | p95 response latency |
| --- | ---: | ---: | ---: | ---: |
| Rules | 1 | 100% | 0.9976 | 3.43 ms |
| Trained classifier | 2 | 96% | 0.9409 | 3.24 ms |

The TCP run was read-only. Its candidate weights were 51.46% and 48.54%. The existing Testnet receipt records the earlier commitment and matching finalized row. [Localhost command](testnet.md#test-the-registered-miners-on-the-same-device) · [Finalized Testnet receipt](testnet-weight-receipt.json)
