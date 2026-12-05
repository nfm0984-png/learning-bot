"""Shared helpers for the Learning Bot (paper only).

No Kalshi key, no order placement. Only public, unauthenticated Kalshi
market-data reads and the scanners' public published files.
"""
from __future__ import annotations

import json
import math
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")
ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
DOCS = os.path.join(ROOT, "docs")

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
RAW_PRECISION = "https://raw.githubusercontent.com/nfm0984-png/precision-scanner/main"
RAW_WHALE = "https://raw.githubusercontent.com/nfm0984-png/whale-scanner-kexg2auz/main"

PAPER_STAKE = 4.00
SLIP_LIMIT = 0.02
TRADE_KINDS = ("moneyline", "spread", "total")
BACKFILL_SLIP = 0.01  # estimated fill = signal + 1c for backfilled rows (no saved ask)
TRIAL_HOURS = 48

# Fresh start (Noel, Dec 4, 2026): both feeds restart from scratch at 8:15 AM PT. Nothing first
# seen before this moment is used: no seed, no inherited capper books, no cross-feed lookups.
# The pre-reset data is kept only as an encrypted backup in backup/2026-12-04/ (never read here).
FRESH_START_TS = int(datetime(2026, 12, 4, 8, 15, tzinfo=ZoneInfo("America/Los_Angeles")).timestamp())
FRESH_START_PT = "Dec 4, 2026, 8:15 AM PT"

# Two separate feeds. They are never merged: every pick, paper trade, capper score and
# learner record carries one of these tags, and each feed has its own settings and board.
KALSHI_FEED = "kalshi_scanner"
POLY_FEED = "polymarket_scanner"
FEEDS = (KALSHI_FEED, POLY_FEED)
FEED_LABEL = {KALSHI_FEED: "Kalshi Scanner", POLY_FEED: "Polymarket Scanner"}

# ---------------------------------------------------------------- io

def path(name: str) -> str:
    return os.path.join(DATA, name)


def load_json(p: str, default):
    try:
        with open(p) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(p: str, obj, indent=1) -> None:
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=indent, sort_keys=False)
        f.write("\n")
    os.replace(tmp, p)


def load_picks() -> dict:
    out = {}
    try:
        with open(path("picks.jsonl")) as f:
            for line in f:
                line = line.strip()
                if line:
                    r = json.loads(line)
                    r.setdefault("feed", r.get("src"))
                    out[r["id"]] = r
    except FileNotFoundError:
        pass
    return out


def save_picks(picks: dict) -> None:
    tmp = path("picks.jsonl.tmp")
    with open(tmp, "w") as f:
        for k in sorted(picks):
            f.write(json.dumps(picks[k], separators=(",", ":"), sort_keys=True) + "\n")
    os.replace(tmp, path("picks.jsonl"))


def http_json(url: str, timeout=60, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "learning-bot/1 (paper only)", "Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"fetch failed {url}: {last}")


# ---------------------------------------------------------------- time

def now_ts() -> int:
    return int(time.time())


def pt_str(ts) -> str:
    if not ts:
        return ""
    d = datetime.fromtimestamp(int(ts), PT)
    return d.strftime("%b %-d, %Y, %-I:%M %p PT")


def pt_day(ts) -> str:
    return datetime.fromtimestamp(int(ts), PT).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- market helpers

def kalshi_fee(contracts: int, price: float) -> float:
    """Kalshi taker fee: ceil(0.07 * C * P * (1-P)) to the cent."""
    if contracts <= 0:
        return 0.0
    raw = 0.07 * contracts * price * (1 - price)
    return math.ceil(raw * 100 - 1e-9) / 100.0


def contracts_for(price: float, stake: float = PAPER_STAKE) -> int:
    if price <= 0:
        return 0
    return int(math.floor(stake / price + 1e-9))


def trade_pnl(price: float, won: bool, stake: float = PAPER_STAKE):
    c = contracts_for(price, stake)
    fee = kalshi_fee(c, price)
    cost = round(c * price, 2)
    pnl = (c * (1 - price) if won else -c * price) - fee
    return c, fee, cost, round(pnl, 2)


def kind_from_ticker(ticker: str) -> str:
    t = (ticker or "").upper()
    series = t.split("-")[0]
    if series.startswith("KXMVE") or "MULTIGAME" in series or "PARLAY" in series:
        return "combo"
    if series.endswith("SPREAD"):
        return "spread"
    if series.endswith("TOTAL"):
        return "total"
    if series.endswith("GAME") or series.endswith("MATCH") or series.endswith("WINNER"):
        return "moneyline"
    return "other"


def league_from_ticker(ticker: str) -> str:
    s = (ticker or "").upper().split("-")[0]
    if s.startswith("KX"):
        s = s[2:]
    for suf in ("SPREAD", "TOTAL", "GAME", "MATCH", "WINNER", "MAP"):
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    return s or "?"


def fetch_markets(tickers) -> dict:
    """Public unauthenticated Kalshi market reads, batched."""
    tickers = sorted({t for t in tickers if t})
    out = {}
    for i in range(0, len(tickers), 100):
        chunk = tickers[i : i + 100]
        url = f"{KALSHI}/markets?limit=1000&tickers=" + ",".join(chunk)
        try:
            d = http_json(url, timeout=30)
        except Exception as e:  # noqa: BLE001
            print("kalshi batch failed:", e)
            continue
        for m in d.get("markets", []):
            out[m["ticker"]] = m
        time.sleep(0.25)
    return out


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def side_ask(m: dict, side: str):
    if not m:
        return None
    if (m.get("status") or "") not in ("active", "open", "initialized"):
        return None
    a = _f(m.get("yes_ask_dollars") if side == "YES" else m.get("no_ask_dollars"))
    if a is None or a <= 0 or a >= 1:
        return None
    return round(a, 4)


def market_result(m: dict):
    """Return 'yes'/'no' for finalized/settled markets, else None."""
    if not m:
        return None
    if (m.get("status") or "") not in ("finalized", "settled", "determined"):
        return None
    r = (m.get("result") or "").lower()
    return r if r in ("yes", "no") else None


# ---------------------------------------------------------------- safety rules (paper entries match what live would do)

# Dec 4, 2026 (Noel approved preparing for an eventual live stage): per feed, one position per
# game. Never hold YES and NO on the same market or the same game, never double up, and only
# one entry per game unless it is the identical position (which is a duplicate, so also skipped).
# Entries made before this moment are "legacy": left as they are, flagged, not counted as new violations.
SAFETY_START_TS = 1796455749  # Dec 4, 2026 ~11:3x PM PT: when the rules were deployed (earlier entries are 'legacy')


def game_key(ticker):
    """Game/event id from a Kalshi ticker: 'KXLALIGAGAME-26DEC05VILRSO-VIL' -> '26DEC05VILRSO'.
    Moneyline, spread and total markets of one game share it."""
    parts = (ticker or "").upper().split("-")
    return parts[1] if len(parts) >= 3 else (ticker or "").upper()


class PositionBook:
    """Filled paper positions per (feed, game). block() says why a new entry must be skipped."""

    def __init__(self):
        self.pos = {}

    def add(self, feed, ticker, side):
        self.pos.setdefault((feed, game_key(ticker)), []).append((ticker, side))

    def block(self, feed, ticker, side):
        held = self.pos.get((feed, game_key(ticker)))
        if not held:
            return None
        if (ticker, side) in held:
            return "duplicate: already hold this exact position"
        if any(t == ticker and s != side for t, s in held):
            return f"both sides blocked: already hold the opposite side ({'NO' if side == 'YES' else 'YES'}) of this market"
        return "one position per game: already in this game on another market or side"

    @classmethod
    def from_trades(cls, trades):
        b = cls()
        for t in sorted(trades, key=lambda x: (x.get("ts") or 0)):
            if t.get("filled"):
                b.add(t["feed"], t["ticker"], t["side"])
        return b


def safety_audit(trades, since_ts):
    """Violations among FILLED paper trades, per feed. Each later trade that breaks the rules counts once.
    Returns {feed: {"new": n, "legacy": n, "items": [...]}} ('new' = entered at/after since_ts)."""
    out = {f: {"new": 0, "legacy": 0, "items": []} for f in FEEDS}
    for f in FEEDS:
        book = PositionBook()
        for t in sorted((x for x in trades if x.get("feed") == f and x.get("filled")), key=lambda x: (x.get("ts") or 0)):
            why = book.block(f, t["ticker"], t["side"])
            if why:
                kind = "duplicate" if why.startswith("duplicate") else ("both-sides" if why.startswith("both") else "multi-entry game")
                new = (t.get("ts") or 0) >= since_ts
                out[f]["new" if new else "legacy"] += 1
                out[f]["items"].append({"kind": kind, "game": t.get("game"), "ticker": t["ticker"], "side": t["side"],
                                        "tsPt": t.get("tsPt"), "legacy": not new})
            book.add(f, t["ticker"], t["side"])
    return out


def flag_legacy(trades, since_ts):
    """Notes on pre-rule entries that break the rules (they stay open exactly as they were). Idempotent."""
    n = 0
    for f in FEEDS:
        book = {}
        for t in sorted((x for x in trades if x.get("feed") == f and x.get("filled") and (x.get("ts") or 0) < since_ts),
                        key=lambda x: (x.get("ts") or 0)):
            held = book.setdefault(game_key(t["ticker"]), [])
            for h in held:
                if h["ticker"] == t["ticker"] and h["side"] != t["side"]:
                    note = (f"Legacy conflict (entered before the one-position-per-game rule, left open as is): holds both "
                            f"{h['side']} ({h.get('tsPt')}) and {t['side']} ({t.get('tsPt')}) on this market.")
                elif h["ticker"] == t["ticker"]:
                    note = "Legacy duplicate (entered before the safety rules, left open as is)."
                else:
                    note = (f"Legacy: second entry in this game ({h['side']} {h['ticker'].split('-')[0]} at {h.get('tsPt')}); "
                            "entered before the one-position-per-game rule, left open as is.")
                for x in (h, t):
                    if x.get("safetyNote") != note and not x.get("safetyNote"):
                        x["safetyNote"] = note; n += 1
            held.append(t)
    return n


# ---------------------------------------------------------------- default strategy (v1 seed)

_COMMON = {
    "min_price": 0.30,
    "max_price": 0.80,
    "kinds": ["moneyline", "spread", "total"],
    "min_cap_score": None,
    "require_copy_backer": False,
    "exclude_skip_top": True,
    "min_stake_ratio": 0.0,
    "max_hours_before": None,
    "blocked_leagues": [],
    # strategy-pool rules (neutral defaults: off). Built only from fields a pick row really has.
    "sides": None,            # e.g. ["YES"] / ["NO"]
    "tabs": None,             # which scanner tab/tier the pick came from
    "min_hours_before": None, # skip picks first seen closer than this to the game
    "only_leagues": None,     # league specialist: trade only these leagues
    "pt_hours": None,         # [from, to) PT hour of day the pick was first seen
}
# Seed rules, one set per feed (each feed's learner changes only its own set).
FEED_DEFAULTS = {
    KALSHI_FEED: {**_COMMON, "kalshi_verdicts": ["STRONG", "GOOD"], "kalshi_min_agree": 0, "kalshi_require_slate": False},
    POLY_FEED: {**_COMMON, "poly_require_golden": True, "poly_slate_only": False, "poly_min_backers": 1,
                "poly_min_total_stake": 0, "poly_min_top_stake": 0, "poly_max_chase": None},
}
FEED_SEED_REASON = {
    KALSHI_FEED: "Fresh start v1 defaults (Dec 4, 8:15 AM PT): Kalshi Scanner STRONG+GOOD picks, 30–80¢, moneylines/spreads/totals. Learns only from Kalshi Scanner picks screened from 8:15 AM PT on.",
    POLY_FEED: "Fresh start v1 defaults (Dec 4, 8:15 AM PT): Polymarket Scanner Golden picks, skip picks led by a skip-list capper, 30–80¢, moneylines/spreads/totals. Learns only from Polymarket Scanner picks screened from 8:15 AM PT on.",
}
FEED_PARAM_KEYS = {f: set(FEED_DEFAULTS[f]) for f in FEEDS}


def load_feed_cfgs(now=None, save=True):
    """Per-feed learner settings: {"feeds": {feed: {version, params, ...}}, "loose_bar_start_ts": ...}.

    Migrates the old single combined config once: its v2 settings stay as the Polymarket
    Scanner feed's starting point (its Polymarket-only keys), and the Kalshi Scanner feed
    starts fresh at v1 from its own seed rules.
    """
    now = now or now_ts()
    cfg = load_json(path("strategy_config.json"), None)
    if cfg and cfg.get("fresh_start_ts") != FRESH_START_TS:
        cfg = None  # pre-reset settings are not carried over (backup only)
    if cfg is None:
        out = {"fresh_start_ts": FRESH_START_TS, "fresh_start_pt": FRESH_START_PT,
               "loose_bar_start_ts": FRESH_START_TS, "feeds": {f: _fresh_cfg(f, FRESH_START_TS) for f in FEEDS}}
        if save:
            save_json(path("strategy_config.json"), out)
        return out
    if cfg and "feeds" in cfg:
        for f in FEEDS:
            cfg["feeds"].setdefault(f, _fresh_cfg(f, now))
        return cfg
    out = {"loose_bar_start_ts": (cfg or {}).get("loose_bar_start_ts", now), "feeds": {}}
    for f in FEEDS:
        out["feeds"][f] = _fresh_cfg(f, now)
    if cfg:
        old = out["feeds"][POLY_FEED]
        keep = FEED_PARAM_KEYS[POLY_FEED]
        old.update(version=cfg.get("version", 1), created_ts=cfg.get("created_ts", now), updated_ts=cfg.get("updated_ts", now),
                   updated_at_pt=cfg.get("updated_at_pt", pt_str(now)),
                   params={**FEED_DEFAULTS[POLY_FEED], **{k: v for k, v in cfg["params"].items() if k in keep}},
                   reason=(cfg.get("reason") or "") + " [chosen before the feeds were split; carried over as the Polymarket Scanner feed's settings and re-tested on Polymarket rows only]",
                   preSplit=True)
    if save:
        save_json(path("strategy_config.json"), out)
    return out


def _fresh_cfg(feed, now):
    return {"feed": feed, "version": 1, "created_ts": now, "updated_ts": now, "updated_at_pt": pt_str(now),
            "params": dict(FEED_DEFAULTS[feed]), "reason": FEED_SEED_REASON[feed]}


def load_paper():
    """Paper book. Every trade carries one feed tag; trades are never shared across feeds."""
    paper = load_json(path("paper.json"), {"trades": []})
    for t in paper["trades"]:
        if not t.get("feed"):
            t["feed"] = (t.get("srcs") or [POLY_FEED])[0]
            t["srcs"] = [t["feed"]]
        if not t["key"].startswith(t["feed"] + "|"):
            t["key"] = t["feed"] + "|" + t["key"]
    return paper


# capper scoring constants
SHRINK_K = 15.0
COPY_MIN_N = 15
COPY_SCORE = 0.05
SKIP_SCORE = -0.05
RECENT_N = 20
RECENT_DAYS = 7
