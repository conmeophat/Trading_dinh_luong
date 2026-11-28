# Reinforcement model checkpoint

The bot writes `active.json` here only after a Rust DQN model passes the
chronological walk-forward promotion gates in `src/quant_okx/reinforcement_learning.py`.

The checkpoint contains neural-network weights and aggregate validation metrics
trained from public OKX OHLCV. It must not contain personal balances, quantities,
entry prices, API keys, or per-position records.

Publishing requires a Fine-grained GitHub token with Contents read/write access
to this private repository, supplied to the running bot as `GITHUB_TOKEN`.
