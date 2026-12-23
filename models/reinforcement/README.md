# Reinforcement model checkpoint

This directory is the repository destination for a promoted **Dueling Double DQN v2** checkpoint.

The native Rust model uses:
- 16 causal 1H OHLCV features covering 1h, 4h, 24h and 168h market context.
- A 64-64-32 ReLU shared network with separate dueling value and advantage heads.
- Double DQN target calculation, prioritized replay, Huber loss, gradient clipping and a periodically synchronized target network.

The bot writes `active.json` only after chronological holdout validation. If a v2 champion already exists, a challenger must also outperform it on the same holdout: mean incremental reward must be at least +0.02 percentage points and the one-sided 95% paired-bootstrap lower bound must be positive.

The checkpoint contains neural-network weights and aggregate validation metrics trained from public OKX OHLCV. It must not contain private balances, quantities, entry prices, portfolio records, API keys, or per-position history. Local portfolio and learning-state files are ignored by Git.

Legacy schema-v1 checkpoints are incompatible with the v2 architecture and are not loaded into the new network. The inference adapter fails closed if no valid v2 checkpoint is available.

Publishing requires a fine-grained GitHub token with Contents read/write access to this repository, supplied to the running bot as `GITHUB_TOKEN`. This repository is public, so published model weights and aggregate validation metrics are public; do not publish secrets, account data or private position records. Never commit the token.
