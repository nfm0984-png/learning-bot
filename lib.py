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


# ---------------------------------------------------------------- default strategy (v1 seed)

DEFAULT_PARAMS = {
    "sources": ["kalshi_scanner", "polymarket_scanner"],
    "kalshi_verdicts": ["STRONG", "GOOD"],
    "poly_require_golden": True,
    "poly_slate_only": False,
    "poly_min_backers": 1,
    "min_price": 0.30,
    "max_price": 0.80,
    "kinds": ["moneyline", "spread", "total"],
    "min_cap_score": None,
    "require_copy_backer": False,
    "exclude_skip_top": True,
    "min_stake_ratio": 0.0,
    "max_hours_before": None,
    "blocked_leagues": [],
}

# capper scoring constants
SHRINK_K = 15.0
COPY_MIN_N = 15
COPY_SCORE = 0.05
SKIP_SCORE = -0.05
RECENT_N = 20
RECENT_DAYS = 7
