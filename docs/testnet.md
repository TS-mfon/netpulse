# Run NetPulse on Bittensor Testnet

The live NetPulse subnet is **NetUID 679**. For this subnet, skip wallet creation, subnet registration, activation, and miner registration. The validator is UID 0 and the rules and model miners are UIDs 1 and 2. The first weight commitment used an in-process test, and the revealed weights matched finalized Testnet state. [Testnet receipt](testnet-weight-receipt.json)

## Test the registered miners on the same device

From this repository, use a terminal with access to loopback and the Testnet RPC. Install `.[testnet]` into `.venv` if the SDK is missing. The command uses the existing registered hotkeys and private seed. It starts two miners on temporary loopback ports, runs a read-only validator round, and stops both miners on exit.

```sh
.venv/bin/python deploy/check-local.py
```

A successful run reports 50 authenticated responses per miner. The full report goes to `~/.local/state/netpulse/testnet/tcp-round-679.json` by default. Use `--seed-file` and `--report` to select alternative paths. Publish public miner endpoints only for a validator running on a different host.

On December 7, batch `dd63b8b269cb4d2f8a2271f1fda380cf` passed the localhost TCP check. The validator read the registrations of all three hotkeys on finalized Testnet state and authenticated 50 responses from each miner, with zero timeouts or rejections. The rules miner scored 100% and the model miner scored 96%. [Benchmark](benchmark.md)

### Publish weights from a localhost round

Use the same two TCP miners to run an evaluation and submit its measured weights on Testnet. The validator requires a permit and 50 accepted responses from each miner before it signs. Each submission saves its full report and any receipt to a new file under `~/.local/state/netpulse/testnet/` by default. The command prints the path in its `report` field.

```bash
.venv/bin/python deploy/check-local.py --submit-weights
```

If the finalized commitment has status `pending_reveal`, set `NETPULSE_ROUND_REPORT` to the path printed by the check and read the receipt after the reveal. A `matched` result confirms that the finalized on-chain weight row matches the round's expected weights.

```bash
.venv/bin/python -m netpulse.chain <(
  jq -e '.receipt | objects' "$NETPULSE_ROUND_REPORT"
)
```

## Prepare a new deployment

Use a Linux host for the miner processes and the validator. A funded Testnet operator wallet pays subnet registration. Allocate additional testTAO for miner registrations, fees, and any validator stake the chain requires.

Open the TaoSwap faucet, enter your public Testnet owner coldkey address, and complete the verification challenge. TaoSwap offered a 1 testTAO claim without a wallet in event mode on December 5, 2026. Availability and limits can change. The separate 10 testTAO claim requires a message signed by a wallet holding at least 0.1 TAO on mainnet, free or staked. For a faucet issue or a top-up, use TaoSwap support or ask the hackathon organizers. Keep the recovery phrase and keyfiles in the owner's custody. [TaoSwap faucet](https://taoswap.org/testnet-faucet) · [Live faucet status](https://api.taoswap.org/testnet-faucet/) · [TaoSwap support](https://discord.gg/kusanagi-ventures) · [Hackathon Telegram](https://t.me/+duYu3Ym-dNIwMzFl)

## 1. Create and fund the wallets

Use distinct coldkeys for the owner and both miners. The owner's hotkey serves as the first validator. These commands create standard sr25519 accounts and print recovery phrases to the terminal. Store those phrases privately and keep coldkeys off the running worker hosts.

Skip wallet creation if the named wallets already exist. Match the live registration quote against the owner's available balance and leave a margin for the transaction fee. A balance equal to the quote cannot pay the full transaction.

```bash
python -m pip install 'bittensor==11.3.8'
btcli wallet new-coldkey --network test -w netpulse-owner --type standard
btcli wallet new-hotkey --network test -w netpulse-owner -H validator --type standard
btcli wallet new-coldkey --network test -w netpulse-rules --type standard
btcli wallet new-hotkey --network test -w netpulse-rules -H miner --type standard
btcli wallet new-coldkey --network test -w netpulse-model --type standard
btcli wallet new-hotkey --network test -w netpulse-model -H miner --type standard
btcli query subnet-registration-cost --network test --json
btcli wallet balance --network test -w netpulse-owner
```

## 2. Register and activate the subnet

After funding, use the live registration quote and dry run. Save the resulting transaction reference and use the NetUID returned by `register-subnet`, which may wait for subnet creation if the request was queued.

```bash
btcli tx register-subnet --network test -w netpulse-owner -H validator --dry-run
btcli tx register-subnet --network test -w netpulse-owner -H validator --json
# Set NETPULSE_NETUID to the NetUID in the registration result.
btcli query subnet-start-schedule --network test --netuid "$NETPULSE_NETUID" --json
btcli tx start-call --network test --netuid "$NETPULSE_NETUID" -w netpulse-owner -H validator
btcli query subnet-state --network test --netuid "$NETPULSE_NETUID" --json
btcli query uid --network test --netuid "$NETPULSE_NETUID" --hotkey netpulse-owner/validator --json
```

Run `start-call` at or after `earliest_start_block`. Check the owner hotkey's validator permit and confirm the subnet hyperparameters. If needed, make sure the minimum number of nonzero weights fits the demo's registered miners and the maximum weight ratio leaves room for their scores to differ. Keep commit-reveal on if enabled and budget time for the reveal. [Subnet lifecycle](https://www.bittensor.com/docs/guides/subnets) · [Validator guide](https://www.bittensor.com/docs/guides/validating)

## 3. Register and start the miners

Confirm each coldkey has enough testTAO at the current miner registration price.

```bash
btcli query burn --network test --netuid "$NETPULSE_NETUID" --json
btcli tx burned-register --network test --netuid "$NETPULSE_NETUID" -w netpulse-rules -H miner
btcli tx burned-register --network test --netuid "$NETPULSE_NETUID" -w netpulse-model -H miner
btcli wallet registrations --network test -w netpulse-rules
btcli wallet registrations --network test -w netpulse-model
```

Run each command in its own terminal or service. Use the validator's public hotkey address for `NETPULSE_VALIDATOR_SS58`. The model miner trains a categorical naive Bayes classifier locally on the public cases at startup.

```bash
python -m netpulse miner --kind rules --wallet netpulse-rules --hotkey miner \
  --validator-hotkey "$NETPULSE_VALIDATOR_SS58" --host 0.0.0.0 --port 8091
python -m netpulse miner --kind model --wallet netpulse-model --hotkey miner \
  --validator-hotkey "$NETPULSE_VALIDATOR_SS58" --host 0.0.0.0 --port 8092
```

Use public miner IP addresses and map the ports before advertising endpoints. On a public host, restrict connectivity to the validator where practical. The demo sends only generated DNS cases over the subnet protocol. [Mining guide](https://www.bittensor.com/docs/guides/mining) · [Signed HTTP](https://www.bittensor.com/docs/guides/signed-requests)

```bash
btcli tx serve-axon --network test --netuid "$NETPULSE_NETUID" \
  --ip "$NETPULSE_RULES_IP" --port 8091 -w netpulse-rules -H miner
btcli tx serve-axon --network test --netuid "$NETPULSE_NETUID" \
  --ip "$NETPULSE_MODEL_IP" --port 8092 -w netpulse-model -H miner
```

### Keep the miners running

On a Linux host with a systemd user manager, place this checkout at `~/netpulse`. Each service needs its own miner hotkey file at `~/.bittensor/wallets/<wallet>/hotkeys/miner`. Install the environment and service template as the worker user. Set `NETPULSE_VALIDATOR_SS58` to the validator's public hotkey before running these commands.

```bash
cd ~/netpulse
python3 -m venv .venv
.venv/bin/python -m pip install '.[testnet]'
install -d -m 0700 ~/.config/netpulse ~/.config/systemd/user
install -m 0644 deploy/netpulse-miner@.service ~/.config/systemd/user/
(
  umask 077
  for kind in rules model; do
    port=8091
    [ "$kind" = model ] && port=8092
    printf 'NETPULSE_WALLET=netpulse-%s\nNETPULSE_VALIDATOR_SS58=%s\nNETPULSE_BIND=0.0.0.0\nNETPULSE_PORT=%s\n' \
      "$kind" "${NETPULSE_VALIDATOR_SS58:?Set the validator public hotkey}" "$port" \
      > "${HOME}/.config/netpulse/miner-${kind}.env"
  done
)
systemctl --user daemon-reload
systemctl --user enable --now netpulse-miner@rules.service netpulse-miner@model.service
systemctl --user status netpulse-miner@rules.service netpulse-miner@model.service
```

Enable lingering for the worker user on a dedicated deployment host so the user manager keeps the miners running after logout. Check logs with `journalctl --user -u 'netpulse-miner@*.service'`.

## 4. Score the round and keep the chain receipt

Create a private seed file on the validator, outside the project directory. The following command creates a new file with mode `0600` and one decimal 256-bit seed. Use each miner's public hotkey to query its UID, then set `NETPULSE_RULES_UID` and `NETPULSE_MODEL_UID` to the results. Set the two `*_URL` variables to the miner addresses reachable by the validator, for example `http://192.0.2.1:8091`. Run the validator without `--submit-weights` to check reachability and rankings first. Run it with the flag to sign and wait for finalization.

```bash
btcli query uid --network test --netuid "$NETPULSE_NETUID" --hotkey "$NETPULSE_RULES_SS58" --json
btcli query uid --network test --netuid "$NETPULSE_NETUID" --hotkey "$NETPULSE_MODEL_SS58" --json

NETPULSE_SEED_FILE="$HOME/.config/netpulse/validator-seed"
mkdir -p "$(dirname "$NETPULSE_SEED_FILE")"
(umask 077 && set -C && python -c 'import secrets; print(secrets.randbits(256))' > "$NETPULSE_SEED_FILE")

python -m netpulse validator --network test --wallet netpulse-owner --hotkey validator \
  --netuid "$NETPULSE_NETUID" \
  --miner "$NETPULSE_RULES_UID,$NETPULSE_RULES_SS58,$NETPULSE_RULES_URL" \
  --miner "$NETPULSE_MODEL_UID,$NETPULSE_MODEL_SS58,$NETPULSE_MODEL_URL" \
  --seed-file "$NETPULSE_SEED_FILE" --report round.json --submit-weights
```

If the receipt is `pending_reveal`, rerun the readback once the chain reveals the committed weights. The read-only command takes the `receipt` object from the validator's round report. A `matched` receipt records a finalized block with the expected weight row. A mismatch or read failure still preserves the transaction reference. Inspect it before retrying a submission.

```bash
jq '.receipt' round.json > receipt.json
python -m netpulse.chain receipt.json
btcli query timelocked-weight-commits --network test --netuid "$NETPULSE_NETUID" --json
btcli query weights --network test --netuid "$NETPULSE_NETUID" --json
```

Include the NetUID, both responding miner UIDs, validator UID, submission reference, and matched readback block in the demo and report. [Set weights](https://www.bittensor.com/docs/tx/set-weights) · [Read weights](https://www.bittensor.com/docs/query/weights)
