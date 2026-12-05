"""Normalise the scanners' public files into Learning Bot pick rows."""
from __future__ import annotations

from lib import kind_from_ticker, league_from_ticker, pt_day

MAX_BACKERS = 8


def whale_row(p: dict, seen_ts: int, backfilled: bool) -> dict | None:
    pid = p.get("id")
    if not pid:
        return None
    tk = p.get("kTicker") or ""
    act = (p.get("kAct") or "").upper().split()
    side = act[1] if len(act) == 2 and act[1] in ("YES", "NO") else None
    mapped = bool(tk and side)
    backers = []
    for b in (p.get("backers") or {}).values():
        backers.append([
            b.get("wallet"), (b.get("name") or "")[:40], round(float(b.get("cost") or 0)),
            b.get("avg"), b.get("rank"), bool(b.get("golden")),
        ])
    backers.sort(key=lambda x: -(x[2] or 0))
    nb = len(backers)
    backers = backers[:MAX_BACKERS]
    price = p.get("kprice") if mapped else None
    if price is None:
        tot = sum(b[2] for b in backers if b[3]) or 0
        price = round(sum(b[2] * b[3] for b in backers if b[3]) / tot, 3) if tot else None
    kind = kind_from_ticker(tk) if mapped else (p.get("kind") or "other")
    golden = any(b[5] for b in backers)
    res = p.get("result") if p.get("result") in ("W", "L") else None
    return {
        "id": "pm|" + pid,
        "src": "polymarket_scanner",
        "feed": "polymarket_scanner",
        "tab": p.get("tier") or "feed",
        "verdict": "GOLDEN" if golden else (p.get("tier") or "feed").upper(),
        "golden": golden,
        "ticker": tk if mapped else None,
        "side": side,
        "mapped": mapped,
        "q": (p.get("q") or "")[:120],
        "label": (p.get("kContract") or p.get("label") or "")[:80],
        "league": (p.get("league") or (league_from_ticker(tk) if tk else "?")).upper(),
        "kind": kind,
        "combo": kind == "combo",
        "startTs": p.get("startTs"),
        "firstTs": seen_ts,
        "firstTsEst": backfilled,
        "price": price,
        "maxPay": round(min(0.97, price + 0.05), 2) if (mapped and price) else None,
        "backers": backers,
        "nb": nb,
        "onSlate": False,
        "ask": None,
        "result": res,
        "resSrc": "scanner" if res else None,
        "settledTs": p.get("graded") if res else None,
        "backfilled": backfilled,
        "slug": p.get("slug"),          # Polymarket game slug + side kept so a Kalshi match can be looked up (added Dec 4)
        "pmSide": p.get("side"),
    }


def precision_rec_row(key: str, r: dict, backfilled: bool) -> dict | None:
    tk = r.get("ticker")
    side = (r.get("side") or "").upper()
    if not tk or side not in ("YES", "NO") or not r.get("firstTs"):
        return None
    res = r.get("result") if r.get("result") in ("W", "L") else None
    kind = kind_from_ticker(tk)
    return {
        "id": f"ks|{pt_day(r['firstTs'])}|{tk}|{side}",
        "src": "kalshi_scanner",
        "feed": "kalshi_scanner",
        "tab": r.get("lane") or "",
        "verdict": (r.get("verdict") or "").upper(),
        "golden": False,
        "ticker": tk,
        "side": side,
        "mapped": True,
        "q": (r.get("game") or "")[:120],
        "label": (r.get("label") or "")[:80],
        "league": (r.get("league") or league_from_ticker(tk)).upper(),
        "kind": "combo" if r.get("combo") else kind,
        "combo": bool(r.get("combo")) or kind == "combo",
        "startTs": r.get("startTs"),
        "firstTs": r.get("firstTs"),
        "firstTsEst": False,
        "price": r.get("price"),
        "maxPay": r.get("maxPay") or (round(min(0.97, r["price"] + 0.06), 2) if r.get("price") else None),
        "backers": [],
        "nb": int(r.get("agree") or 0),
        "onSlate": True,
        "ask": None,
        "result": res,
        "resSrc": "scanner" if res else None,
        "settledTs": r.get("gradedTs") if res else None,
        "backfilled": backfilled,
    }


def precision_slate_row(p: dict, seen_ts: int, backfilled: bool) -> dict | None:
    side = (p.get("yesNo") or "").upper()
    rec = {
        "ticker": p.get("ticker"), "side": side, "label": p.get("side"), "game": p.get("game"),
        "lane": p.get("lane"), "verdict": p.get("verdict"), "price": p.get("price"),
        "maxPay": p.get("maxPay"), "startTs": p.get("startTs"), "firstTs": seen_ts,
        "combo": p.get("combo"),
    }
    return precision_rec_row("", rec, backfilled)
