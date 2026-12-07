# NetPulse walkthrough

[Recorded local demo](netpulse-local-demo.mp4) · [Measured results](benchmark.md)

Run from the project directory with the Testnet extra installed.

```sh
python -m netpulse cases --report public-cases.json
python -m netpulse demo --signed --report benchmark.json
```

1. Open the demo at the two NXDOMAIN examples. In both, the intended authoritative view resolves. In one, the configured resolver and client agree on the view and the cached negative response is stale. In the other, the client and resolver are on different views.
2. Show the evidence citations and recommended next check. The rules miner distinguishes the cases. Show the trained classifier's answers and the per-case score components in the report.
3. Compare the three benchmark rows. The constant-guess baseline scores 0.150 while the rules miner scores 0.998. Explain how scores become relative candidate weights.
4. Open the [Testnet receipt](testnet-weight-receipt.json) for NetUID 679. Show validator UID 0, miner UIDs 1 and 2, finalized extrinsic `8603040-7`, and the matching revealed row. Use the [localhost check](testnet.md#test-the-registered-miners-on-the-same-device) to show two miner processes serving signed requests and compare the output with the recorded 100-response benchmark.

See the [proposal](proposal.md) and [short pitch](pitch.md) for the customer and deployment roadmap.
