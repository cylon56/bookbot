"""The manifests of the connector plugins that bookbot ships (bookbot.plugins.BUILTIN). Their connectors keep their bare
names in sources.yaml (`connector: simplefin`, `csv`, `ofx`, `qif`, `evm`, `prices`).

  simplefin, csv, ofx, qif   On in each repo, unless books.yaml says `plugins: {<name>: {enabled: false}}`.
  evm                        Experimental: off until books.yaml lists it (`plugins: {evm: {}}`). See BUILTIN_OFF.
  prices                     Off until books.yaml lists it (`plugins: {prices: {}}`): it sends currency names to
                             a public service (Frankfurter, the ECB rates).

This module is a manifest: strings and calls, no IO. The operations and the connectors load when the plugin does.
"""

from bookbot.plugins import API_VERSION, Capabilities, Plugin

PLUGIN = Plugin(
    name="simplefin",
    api=API_VERSION,
    summary="SimpleFIN Bridge: bank and card lines for a step of the pipeline, and the operations to set it up.",
    ops=("bookbot.connectors.ops",),
    connectors={"simplefin": "bookbot.connectors.simplefin:SimpleFIN"},
    # Its operations that make a request or read a secret from the terminal are command line only (cli_only).
    capabilities=Capabilities(writes=True, network=("beta-bridge.simplefin.org", "bridge.simplefin.org"), secrets=True),
)
SIMPLEFIN = PLUGIN

# The file connectors read files of the repo (or that the step names) and need no network and no secret. They have no
# operations: the step of the pipeline writes the ledger files, with its checks and undo.
CSV = Plugin(
    name="csv",
    api=API_VERSION,
    summary="CSV exports of a bank, a card or an app (a column map, or a preset such as chase-card, venmo or ynab).",
    connectors={"csv": "bookbot.connectors.csvfile:CsvFile"},
)

OFX = Plugin(
    name="ofx",
    api=API_VERSION,
    summary="OFX and QFX statement files (the download of most banks and cards).",
    connectors={"ofx": "bookbot.connectors.ofx:Ofx"},
)

QIF = Plugin(
    name="qif",
    api=API_VERSION,
    summary="QIF files (Quicken Interchange Format) of Quicken, Microsoft Money, GnuCash and many banks.",
    connectors={"qif": "bookbot.connectors.qif:Qif"},
)

# Prices: an opt-in network connector. It writes `price` entries only (its own posting), with no key and no secret.
PRICES = Plugin(
    name="prices",
    api=API_VERSION,
    summary="Daily exchange rates of the European Central Bank (through Frankfurter) as price entries. No API key.",
    connectors={"prices": "bookbot.connectors.prices:Prices"},
    capabilities=Capabilities(network=("api.frankfurter.dev",)),
)

EVM = Plugin(
    name="evm",
    api=API_VERSION,
    summary="Experimental. Public EVM wallet addresses through an explorer API (Etherscan V2 or a Blockscout).",
    connectors={"evm": "bookbot.connectors.evm:Evm"},
    # Etherscan V2 by default; a step can name a Blockscout explorer (`base_url`). Etherscan needs a key (`secret`).
    capabilities=Capabilities(network=("api.etherscan.io", "a Blockscout host of the step (base_url)"), secrets=True),
)
