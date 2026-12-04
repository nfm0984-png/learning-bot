# Learning Bot (paper only)

Reads the **Kalshi Scanner** (`precision-scanner`) and **Polymarket Scanner** public files, learns which picks and cappers to trust, and paper-trades the best ones on the **Pick Trading** tab.

- `collect.py` (every 10 min): snapshots both scanners' published picks, reads the public Kalshi ask for new mapped picks, runs the Pick Trading paper book (flat $4, fill only if ask ≤ signal + 2¢ and ≤ max pay, Kalshi fees, one trade per ticker+side+PT day, moneylines/spreads/totals only, no combos).
- `grade.py` (hourly :20): settles picks and paper trades from public Kalshi results; Polymarket-only picks (training only) use the scanner's published grade.
- `learn.py` (hourly :40): walk-forward capper scores (shrunk toward average, Hot/Cooling/Cold), candidate rule grid, tune on oldest 70% / validate on newest 30% of the last 14 days, versioned `data/strategy_config.json` + `data/learning_log.json`. Week-one loose bar ($0.25 margin, unseen P&L ≥ break-even, half the minimum trades, 25% drawdown cap, max one version/hour) reverts to the normal bar ($1.50, positive unseen P&L) after 7 days.
- `tools/seed.py`, `tools/seed_remote.py`: one-off backfill from the scanners' git history (rows marked `backfilled`, fills estimated, excluded from the trial's fill pass mark).

**No Kalshi key, no order code.** Live trading stays locked until the 48-hour trial passes and Noel approves.
