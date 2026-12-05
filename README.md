# Learning Bot (paper only)

Reads the **Kalshi Scanner** (`precision-scanner`) and **Polymarket Scanner** public files, learns which picks and cappers to trust, and paper-trades the best ones on the **Pick Trading** tab.

- `collect.py` (every 10 min): snapshots both scanners' published picks, reads the public Kalshi ask for new mapped picks, runs the Pick Trading paper book (flat $4, fill only if ask ≤ signal + 2¢ and ≤ max pay, Kalshi fees, one trade per ticker+side+PT day, moneylines/spreads/totals only, no combos).
- `grade.py` (hourly :20): settles picks and paper trades from public Kalshi results; Polymarket-only picks (training only) use the scanner's published grade.
- `learn.py` (every 30 min, :07 and :37): walk-forward capper scores (shrunk toward average, Hot/Cooling/Cold), candidate rule grid, tune on oldest 70% / validate on newest 30% of the last 14 days, versioned `data/strategy_config.json` + `data/learning_log.json`. Week-one loose bar ($0.25 margin, unseen P&L ≥ break-even, half the minimum trades, 25% drawdown cap, max one version/hour) reverts to the normal bar ($1.50, positive unseen P&L) after 7 days.
- `tools/seed.py`, `tools/seed_remote.py`: one-off backfill from the scanners' git history (rows marked `backfilled`, fills estimated, excluded from the trial's fill pass mark).

**No Kalshi key, no order code.** Live trading stays locked until the 48-hour trial passes and Noel approves.

## Two separate feeds (Dec 3, 2026 update)

The Kalshi Scanner and the Polymarket Scanner are **two distinct feeds that are never merged**.

- **Tag:** every pick row (`feed`, plus the existing `src`), paper trade (`feed`), capper-board entry (`feed`), learner version and learner run (`feed`) carries `kalshi_scanner` or `polymarket_scanner`. If both scanners surface the same ticker+side, that is two rows and, if both qualify, two separate $4 paper trades (trade key = feed|ticker|side|day).
- **Capper boards:** one per feed. The Kalshi board is scored **only on Kalshi Scanner picks' results**; the Polymarket board **only on Polymarket Scanner rows** (including training-only picks with no Kalshi market). Kalshi Scanner picks carry no wallet names, so for the same ticker+side the backer *identity* (wallet, name, stake size) is looked up from the Polymarket Scanner's public data. Only identity is borrowed; results and scores never cross feeds.
- **Learner:** `data/strategy_config.json -> feeds.<feed>` holds separate settings, version and promotion decision per feed; `learning_log.json -> feeds.<feed>` holds each feed's versions and runs. Candidate grids are feed-specific (Kalshi: verdict sets; Polymarket: Golden, slate-only, min backers) plus shared price/market/hours/league/capper filters. Neither feed's data trains the other's rules. The old combined v1-v2 settings were carried over to the Polymarket feed (flagged `preSplit`) and the Kalshi feed started at its own v1.
- **Trial:** unchanged clock and pass marks, judged on the combined paper book; the site also shows the per-feed split.

## Fresh start (Dec 4, 2026, 8:15 AM PT)

Both feeds restarted from scratch at **Dec 4, 2026, 8:15 AM PT**:

- **No inherited data.** The 13,374-pick seed and every pick first seen before 8:15 AM PT were dropped (`data/pre_reset_keys.json` is only an exclusion list of their ids so they are never re-collected as new). Nothing is looked up across feeds: Kalshi Scanner picks have no backer names, so the Kalshi learner uses only Kalshi-feed fields (verdict, agree count, price, market type, league, timing). Wallet "usual stake" medians for the Polymarket bet-size filter are built only from Polymarket Scanner picks since the fresh start.
- **Each feed:** v1 default rules, empty capper book, empty paper record, own pre-screening log (`data/screen_log.json`: every pick seen, passed/skipped + reason). Promotion rules unchanged (week-one loose bar from 8:15 AM PT); small samples mean no promotions until 15+ replayed trades.
- **Trial clock:** Dec 4, 8:15 AM PT → Dec 6, 8:15 AM PT, same pass marks, paper only, no Kalshi key.
- **Scoreboard feed:** `docs/record.json` (per-feed screening counts and paper W–L/P&L, no capper names).
- **Backup:** the full pre-reset data is in `backup/2026-12-04/`, AES-256-GCM encrypted with the scanner passcode (same scheme as the scanners). It is not on the site and is never read by the jobs. Never delete it.

## Strategy pools (Dec 4, 2026)

Each feed has its own pool in `data/strategies.json` (`strategies.py`): one champion (the rules that drive that feed's paper trades) plus up to 8 shadow challengers replayed over that feed's own pre-screened picks since 8:15 AM PT. Candidates come from named rule ideas, single tweaks, crossovers and seeded mutations, built from fields that feed's picks carry (verdict, agree count, side, tab, slate, price band, lead time, time of day, league; Polymarket also backer count, total/top stake, stake ratio, price vs the backers' entry). Scores are shrunk toward the feed's own average (K=15). Promotion needs the existing bar (15+ trades, 5+ unseen) plus a 0.02 shrunk-score lead, 3h+ in the pool, and a shadow record since joining of 5+ settled trades with no loss; at most one champion change an hour. Losers retire (proven, clear, duplicate, never-trading, swapped out). Learner runs every 30 min. Paper only; no cross-feed data; rules never feed back into the scanners. Test: `python3 tests/test_strategies.py`.


## Safety rules + go-live readiness (Dec 4, 2026, late evening; paper only)

Noel approved preparing the learner for an eventual live stage. Nothing here turns anything live: no Kalshi key, no order code.

- **One position per game, per feed** (`lib.PositionBook`, `game_key`): the moneyline, spread and total of one game count as one game (ticker event id). A new paper entry is skipped, with the reason in the screen log (`data/screen_log.json`), if that feed already holds a *filled* position in the game: opposite side of the same market ("both sides blocked"), an identical position ("duplicate"), or any other market/side of the game ("one position per game"). A missed (unfilled) order holds nothing. Strategy-pool replays and `learn.evaluate` use the same rule. Entries made before `SAFETY_START_TS` are "legacy": left open, flagged with `safetyNote` in `data/paper.json` (e.g. the Villarreal NO then YES pair), and not counted as new violations.
- **Polymarket → Kalshi match** (`kalshi_match.py`, public Kalshi market list only): every Polymarket Scanner pick row carries `kalshi_match` yes/no, `kalshi_match_ticker`, `kalshi_match_side`, `kalshi_match_reason`; its paper trades carry `kalshi_match` too. Picks the scanner already mapped are "yes"; others are looked up by game slug/teams/line. Conservative: unsure means "no" with a reason. Paper trades continue regardless.
- **Ready for live? card** (`readiness.py` → `docs/readiness.json` and `docs/data.json -> readiness`, shown on the Live and Learner tabs): per feed, 30+ settled picks, up after fees, beats the plain scanner picks at $4 over the same window (baseline = every mapped, non-combo pick the feed showed before its game, one per market+side+day, same fill rule), no new both-sides/duplicate entries, and (Polymarket) 90%+ of paper-traded picks have a Kalshi match. Status: Not ready / Close / Ready - needs Noel's OK.
- Tests: `python3 tests/test_safety.py` and `python3 tests/test_strategies.py`.
