# Learning Bot (paper only)

Reads the **Kalshi Scanner** (`precision-scanner`) and **Polymarket Scanner** public files, learns which picks and cappers to trust, and paper-trades the best ones on the **Pick Trading** tab.

- `collect.py` (every 10 min): snapshots both scanners' published picks, reads the public Kalshi ask for new mapped picks, runs the Pick Trading paper book (flat $4, fill only if ask ≤ signal + 2¢ and ≤ max pay, Kalshi fees, one trade per ticker+side+PT day, moneylines/spreads/totals only, no combos).
- `grade.py` (hourly :20): settles picks and paper trades from public Kalshi results; Polymarket-only picks (training only) use the scanner's published grade.
- `learn.py` (hourly :40): walk-forward capper scores (shrunk toward average, Hot/Cooling/Cold), candidate rule grid, tune on oldest 70% / validate on newest 30% of the last 14 days, versioned `data/strategy_config.json` + `data/learning_log.json`. Week-one loose bar ($0.25 margin, unseen P&L ≥ break-even, half the minimum trades, 25% drawdown cap, max one version/hour) reverts to the normal bar ($1.50, positive unseen P&L) after 7 days.
- `tools/seed.py`, `tools/seed_remote.py`: one-off backfill from the scanners' git history (rows marked `backfilled`, fills estimated, excluded from the trial's fill pass mark).

**No Kalshi key, no order code.** Live trading stays locked until the 48-hour trial passes and Noel approves.

## Two separate feeds (Dec 3, 2026 update)

The Kalshi Scanner and the Polymarket Scanner are **two distinct feeds that are never merged**.

- **Tag:** every pick row (`feed`, plus the existing `src`), paper trade (`feed`), capper-board entry (`feed`), learner version and learner run (`feed`) carries `kalshi_scanner` or `polymarket_scanner`. If both scanners surface the same ticker+side, that is two rows and, if both qualify, two separate $4 paper trades (trade key = feed|ticker|side|day).
- **Capper boards:** one per feed. The Kalshi board is scored **only on Kalshi Scanner picks' results**; the Polymarket board **only on Polymarket Scanner rows** (including training-only picks with no Kalshi market). Kalshi Scanner picks carry no wallet names, so for the same ticker+side the backer *identity* (wallet, name, stake size) is looked up from the Polymarket Scanner's public data. Only identity is borrowed; results and scores never cross feeds.
- **Learner:** `data/strategy_config.json -> feeds.<feed>` holds separate settings, version and promotion decision per feed; `learning_log.json -> feeds.<feed>` holds each feed's versions and runs. Candidate grids are feed-specific (Kalshi: verdict sets; Polymarket: Golden, slate-only, min backers) plus shared price/market/hours/league/capper filters. Neither feed's data trains the other's rules. The old combined v1-v2 settings were carried over to the Polymarket feed (flagged `preSplit`) and the Kalshi feed started at its own v1.
- **Trial:** unchanged clock and pass marks, judged on the combined paper book; the site also shows the per-feed split.
