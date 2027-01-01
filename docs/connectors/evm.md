# EVM wallets (`evm`)

The `evm` connector imports the transfers and balances of public wallet addresses on Ethereum or another EVM chain
(Base, Arbitrum, Optimism, Polygon and others). It reads an explorer API: Etherscan API V2 (one key for many
chains) or a Blockscout explorer (often no key). It needs public addresses only. Never give it a private key or a
seed phrase.

One step reads one chain. Make one step for each chain.

**Experimental.** The options and the ids may change in a minor release. If the core of bookbot becomes bank-only,
this connector moves to a `bookbot-crypto` package with no change to its steps.

The row shapes that the connector reads come from the docs of Etherscan and Blockscout. They were not checked against
a real answer. Before you rely on a step, check one answer of your explorer: run the step with `--dry-run` on a
wallet whose history you know, and compare each line (a swap gives one line for each token).

## What it writes

Amounts are in units of the coin or the token (`ETH`, `USDC`), with no price and no cost. Open the wallet accounts
with no currency list, or with the coins of the step. This fits a book that tracks units and values them with `price`
entries. It does not make lots: for cost basis, use a tax tool's export or a beangulp importer.

| Line | Leg | Text |
|---|---|---|
| Coin in or out of a transaction | `v` | `Received ETH from 0xaaaa...aaaa`, `Sent ETH to ...` |
| An internal transfer (from a contract) | `i<trace>` | `... (internal)` |
| A transfer of a token in `tokens` | `t<n>` | `Received USDC from ...` |
| The network fee of a transaction that the wallet sent, also when it failed | `fee` | `Network fee (transfer)` |

The import-id is `evm:<chain>:<address>/<tx hash>/<leg>`. A transaction hash does not change, so a second run gives
no duplicate.

- `<n>` of a token transfer is its number among the token transfers of the wallet in that transaction, sorted by
  contract, from, to and value. The Etherscan `tokentx` row has no log index, so the id does not use one.
- `<trace>` is the `traceId` of Etherscan, else the `index` of Blockscout, else the number of the transfer in the
  transaction.
- The hash is `hash`, or `transactionHash` (Blockscout internal transfers). A record with no hash is left out, with
  an alert, and the step writes no balance.
- Two different transfers with one id give an alert. The second one is left out.
 Write rules for the usual lines, for example:

```yaml
rules:
  - {id: fees, payee: "network fee", to: Expenses:Crypto:Fees}
```

## Set up a step

The `evm` plugin ships with bookbot but is off until `books.yaml` lists it (see `docs/plugins.md`):

```yaml
plugins:
  evm: {}
```

Then add the step to `sources.yaml`:

```yaml
steps:
  - id: eth
    name: Ethereum wallets
    connector: evm
    secret: keychain:etherscan-key          # an Etherscan API key; not needed for blockscout
    schedule: daily
    windowed: true
    window: {days: 14, margin: 7, catch_up_max: 365}
    feeds: [crypto-home]
    writes: ["home/sync/evm/*.beancount"]
    options:
      api: etherscan                        # or blockscout, with base_url
      chain: ethereum                       # a name for the ids
      chain_id: 1                           # Etherscan V2: 8453 Base, 42161 Arbitrum, 10 Optimism, 137 Polygon
      native: ETH
      out: "home/sync/evm/{year}.beancount"
      rules: "home/rules/crypto.yaml"
      timezone: "America/New_York"
      transfer_account: "Assets:Crypto:Transfers"
      wallets:
        "0x1111111111111111111111111111111111111111": {account: "Assets:Crypto:Main"}
        "0x2222222222222222222222222222222222222222": {account: "Assets:Crypto:Savings"}
      tokens:
        USDC: {contract: "0xcccccccccccccccccccccccccccccccccccccccc", decimals: 6}
```

For a Blockscout explorer: `api: blockscout` and `base_url: "https://eth.blockscout.com/api"`. It sends no key.

Store the key with the keychain of your system (`keychain:`) or give it in the environment (`env:`). It goes to the
explorer only, in the query. It is never in the snapshot, the output or the step report. API keys and query-string
URLs are scrubbed from raised exception messages and alerts.

## Spam and address poisoning

- Only the tokens in `tokens` are read, by contract address, with the decimals of the step. A token that is not in
  the list (spam, or a fake token with a real name) is left out and counted (`unlisted`).
- A token transfer of zero (address poisoning) is left out and counted (`zero`, or `poisoning` when matched as a
  lookalike).
- `min` (for a token) and `native_min` (for the coin) leave out small transfers symmetrically for both inbound and
  outbound events (including spoofed outbound dust where `from == address`). The balance check can then show the
  difference, so use them only for spam dust.
- Optional `4+4` hex address-poisoning lookalike detection (0.8): set `detect_poisoning: true` (and/or provide
  `known_addresses`) to check counterparties against known book and wallet addresses. Matches emit `ADDRESS POISONING`
  alerts and increment `poisoning` when dropped as zero-value or dust transfers.
- When the explorer gives other decimals for a token than the step, the step gives an `EVM TOKEN` alert.

## Transfers between your wallets

A transfer between two wallets of the step gives two lines, one for each wallet. With `transfer_account`, both lines
use that account (flag `*`, `rule: "own-wallet"`), so the two lines cancel there. A rule of the step wins over it.

## Balances

At the end of each fetch, the step reads the balance of the coin and of each token. It asserts the balance at the
start of the day of the fetch: the balance now, less the lines of today. It writes a `balance` entry only when the
book agrees, to the last digit. Otherwise it writes an `observed-balance` entry and a `BALANCE DRIFT` alert.

- The first run sees only the window. Add an opening entry for the wallet (or fetch from the first block with a large
  `--days`, up to `catch_up_max`), or the first balance is a drift.
- On OP Stack chains (Optimism, Base and others) the fee has a second part (the L1 data fee) that the explorer list
  does not show. The coin balance there shows a small drift. The token balances are exact.
- A fetch that stopped early (an error or the request budget) writes no balance.

## Requests

A retry of the runner (`--reuse-since`) posts the answer that the first try saved, and asks the explorer nothing.

Per wallet: one request for each list (normal, internal, tokens; more when a list has more than `page_size`
records), one for the coin balance and one for each token. Plus one request per run for the first block of the window.
`max_requests` (default 60) stops a run before it asks for more. `min_interval` (default 0.25 s) spaces the requests
for the free Etherscan tier (3 to 5 a second). The free tier gives at most 1000 records in one answer: keep
`page_size` at 1000.

## Alerts

- `EVM: <request>: ...`: the explorer refused a request (for example `NOTOK Invalid API Key`). The run stops.
- `EVM BUDGET`: the step used `max_requests`.
- `EVM TOKEN`: the decimals of a token differ.
- `more than N records in block B`: raise `page_size`.

Other options: `internal` and `fees` (default true), `timeout`, `raw_keep_days` (default 90).
