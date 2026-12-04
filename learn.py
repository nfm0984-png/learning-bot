"""Hourly learner, modeled on btc-paper-bot/learn.py.

TWO SEPARATE FEEDS. The Kalshi Scanner feed and the Polymarket Scanner feed are never
merged. Each feed has its own capper board (scored only on that feed's own pick results),
its own settings section (strategy_config.json -> feeds.<feed>), its own candidate grid,
its own promotion decision and its own version number. Neither feed's results train the
other's rules or scores. FRESH START (Dec 4, 2026, 8:15 AM PT): there are no cross-feed
lookups at all. Kalshi Scanner picks carry no wallet names, so the Kalshi learner uses only
Kalshi-feed fields (verdict, agree count, price, market type, league, timing). Nothing first
seen before 8:15 AM PT is used (no seed, no inherited capper books or settings).

1. Rebuild capper scores walk-forward (only results known before each pick),
   shrunk toward the average for small samples, with Hot/Cooling/Cold form.
2. Build ~60 candidate rule sets, each a single tweak of the current rules.
3. Replay every candidate over recorded history: tune on the oldest 70%,
   validate on the newest 30% (unseen).
4. Promote at most one new version per hour, only if it clears the bar.
   Week one uses the looser bar Noel approved; it reverts after 7 days.
Stakes, caps, daily stop and the on/off switch are never learned.
"""
from __future__ import annotations

import copy
import json
from collections import defaultdict, deque

from lib import (FRESH_START_TS, FRESH_START_PT, FEED_DEFAULTS, FEEDS, FEED_LABEL, KALSHI_FEED, POLY_FEED, load_feed_cfgs, SHRINK_K, COPY_MIN_N, COPY_SCORE, SKIP_SCORE, RECENT_N, RECENT_DAYS,
                 SLIP_LIMIT, BACKFILL_SLIP, load_picks, load_json, save_json, path, now_ts, pt_str,
                 pt_day, trade_pnl, http_json, RAW_WHALE)

NORMAL_BAR = {"margin": 1.50, "val_pnl_min_exclusive": 0.0, "min_trades": 30, "min_val_trades": 10, "dd_cap": 25.0, "name": "normal"}
LOOSE_BAR = {"margin": 0.25, "val_pnl_min_inclusive": 0.0, "min_trades": 15, "min_val_trades": 5, "dd_cap": 25.0, "name": "week-one loose"}
LOOSE_DAYS = 7
PINNED = {"0x67542c3219b37fd1610aad290676ff91cdbfe3bc": "gmpm2", "0xaa6c296af0ceea224b56fb7ee1e9cab1ccabe2d0": "ax2026"}
SETTLE_LAG = 4 * 3600
LOOKBACK_DAYS = 14  # like the BTC bot: replay the last ~2 weeks


def unit(price, won):
    p = min(0.97, max(0.03, float(price)))
    return min(3.0, (1 - p) / p) if won else -1.0  # clip longshot payouts so one hit can't dominate


# ------------------------------------------------------------------ capper model

class CapperBook:
    def __init__(self, prior=0.0):
        self.prior = prior
        self.s = defaultdict(lambda: {"n": 0, "w": 0, "sum": 0.0, "recent": deque(maxlen=RECENT_N), "name": ""})

    def add(self, wallet, name, won, price, ts):
        d = self.s[wallet]
        d["n"] += 1; d["w"] += int(won)
        u = unit(price, won)
        d["sum"] += u
        d["recent"].append((ts, u, int(won)))
        if name:
            d["name"] = name

    def score(self, wallet):
        d = self.s.get(wallet)
        if not d:
            return self.prior, 0
        return (d["sum"] + SHRINK_K * self.prior) / (d["n"] + SHRINK_K), d["n"]

    def form(self, wallet, now):
        d = self.s.get(wallet)
        if not d or d["n"] < 5:
            return "—", None
        rec = [x for x in d["recent"] if x[0] >= now - RECENT_DAYS * 86400] or list(d["recent"])[-10:]
        if len(rec) < 5:
            return "—", None
        r = sum(x[1] for x in rec) / len(rec)
        long, _ = self.score(wallet)
        if r >= long + 0.10 and r > 0:
            return "Hot", r
        if r <= long - 0.15 and r < 0:
            return "Cold", r
        if r < long - 0.05:
            return "Cooling", r
        return "Steady", r

    def status(self, wallet, now=None):
        sc, n = self.score(wallet)
        if n >= COPY_MIN_N and sc >= COPY_SCORE:
            return "copy"
        if n >= COPY_MIN_N and sc <= SKIP_SCORE:
            return "skip"
        return "watch"


def load_wallet_medians(picks=None):
    """Each wallet's usual stake, from Polymarket Scanner picks first seen since the fresh start
    only (own feed, no outside backfill). Needs 3+ stakes per wallet; used for the bet-size filter."""
    import statistics
    stakes = defaultdict(list)
    for r in (picks or {}).values():
        if r.get("feed") != POLY_FEED or r.get("backfilled") or (r.get("firstTs") or 0) < FRESH_START_TS:
            continue
        for b in r.get("backers") or []:
            if b[0] and b[2]:
                stakes[b[0]].append(float(b[2]))
    return {w: round(statistics.median(v), 2) for w, v in stakes.items() if len(v) >= 3}


def build_features(picks, medians):
    """Walk-forward capper features for every row, one capper book per feed.

    Returns (rows, feats, books, names) with books = {feed: CapperBook}. A row is only ever
    scored against its own feed's book, and a book only learns from its own feed's results.
    """
    rows = sorted(picks.values(), key=lambda r: (r.get("firstTs") or 0, r["id"]))
    names = {}
    for r in rows:
        for b in r.get("backers") or []:
            if b[1]:
                names[b[0]] = b[1]
    feats, books = {}, {}
    for feed in FEEDS:
        frows = [r for r in rows if r["feed"] == feed and not r.get("backfilled")
                 and (r.get("firstTs") or 0) >= FRESH_START_TS]

        def backers_of(r, feed=feed):
            # own feed's backers only (Kalshi Scanner rows have none; no lookup from the other feed)
            return r.get("backers") or []

        settled = [r for r in frows if r.get("result") in ("W", "L") and r.get("price")]
        all_units = [unit(r["price"], r["result"] == "W") for r in settled]
        prior = sum(all_units) / len(all_units) if all_units else 0.0
        prior = max(-0.15, min(0.05, prior))
        ev = sorted(settled, key=lambda r: (r.get("settledTs") or ((r.get("startTs") or r["firstTs"]) + SETTLE_LAG)))
        book = CapperBook(prior)
        j = 0
        for r in frows:
            t = r.get("firstTs") or 0
            while j < len(ev):
                e = ev[j]
                ets = e.get("settledTs") or ((e.get("startTs") or e["firstTs"]) + SETTLE_LAG)
                if ets > t:
                    break
                for b in backers_of(e):
                    book.add(b[0], b[1], e["result"] == "W", e["price"], ets)
                j += 1
            backers = backers_of(r)
            best, best_n, any_copy, hot, top_skip, ratio = None, 0, False, 0, False, 0.0
            for i, b in enumerate(backers):
                sc, n = book.score(b[0])
                if best is None or sc > best:
                    best, best_n = sc, n
                stt = book.status(b[0])
                if stt == "copy":
                    any_copy = True
                if i == 0 and stt == "skip" and b[0] not in PINNED:
                    top_skip = True
                if book.form(b[0], t)[0] == "Hot":
                    hot += 1
                med = medians.get(b[0])
                if med and b[2]:
                    ratio = max(ratio, b[2] / med)
            feats[r["id"]] = {"cap": round(best, 4) if best is not None else None, "capN": best_n, "copy": any_copy,
                              "hot": hot, "topSkip": top_skip, "ratio": round(ratio, 2), "nbk": len(backers),
                              "backers": [b[1] or b[0][:8] for b in backers[:3]]}
        # finish applying all of this feed's events for its current board
        while j < len(ev):
            e = ev[j]
            ets = e.get("settledTs") or ((e.get("startTs") or e["firstTs"]) + SETTLE_LAG)
            for b in backers_of(e):
                book.add(b[0], b[1], e["result"] == "W", e["price"], ets)
            j += 1
        books[feed] = book
    return rows, feats, books, names


# ------------------------------------------------------------------ rule evaluation

def screen(r, f, p):
    """Pre-screen one pick against its own feed's settings p. Returns (passed, reason)."""
    if (r.get("firstTs") or 0) < FRESH_START_TS:
        return False, "first seen before the fresh start"
    if not r.get("mapped"):
        return False, "no Kalshi market (training only)"
    if r.get("combo"):
        return False, "combo (not traded)"
    if not r.get("price"):
        return False, "no price"
    if r.get("kind") not in p["kinds"]:
        return False, f"market type {r.get('kind')} not allowed"
    if r["feed"] not in FEEDS:
        return False, "unknown feed"
    if r.get("startTs") and r.get("firstTs") and r["firstTs"] >= r["startTs"]:
        return False, "game already started"
    if r["feed"] == KALSHI_FEED:
        if r.get("verdict") not in p["kalshi_verdicts"]:
            return False, f"verdict {r.get('verdict') or '?'} not in {'+'.join(p['kalshi_verdicts'])}"
        if p.get("kalshi_min_agree") and (r.get("nb") or 0) < p["kalshi_min_agree"]:
            return False, f"agree count {r.get('nb') or 0} under {p['kalshi_min_agree']}"
    else:
        if (r.get("nb") or 0) < p["poly_min_backers"]:
            return False, f"{r.get('nb') or 0} backer(s), need {p['poly_min_backers']}"
        if p["poly_require_golden"] and not r.get("golden"):
            return False, "not Golden"
        if p["poly_slate_only"] and not r.get("onSlate"):
            return False, "not on the slate"
    if not (p["min_price"] <= r["price"] <= p["max_price"]):
        return False, f"price {r['price']*100:.0f}¢ outside {p['min_price']*100:.0f}–{p['max_price']*100:.0f}¢"
    if p.get("min_cap_score") is not None:
        if f.get("cap") is None or f["cap"] < p["min_cap_score"]:
            return False, "capper score under the minimum"
    if p.get("require_copy_backer") and not f.get("copy"):
        return False, "no copy-list capper"
    if p.get("exclude_skip_top") and f.get("topSkip"):
        return False, "led by a skip-list capper"
    if p.get("min_stake_ratio") and (f.get("ratio") or 0) < p["min_stake_ratio"]:
        return False, f"bet size {f.get('ratio') or 0:.1f}× usual, need {p['min_stake_ratio']:.1f}×"
    if p.get("max_hours_before") and r.get("startTs") and r.get("firstTs"):
        if (r["startTs"] - r["firstTs"]) / 3600 > p["max_hours_before"]:
            return False, f"more than {p['max_hours_before']}h before the game"
    if r.get("league") in (p.get("blocked_leagues") or []):
        return False, f"league {r.get('league')} blocked"
    return True, "passed"


def eligible(r, f, p):
    """p is the settings section of r's own feed."""
    return screen(r, f, p)[0]


def fill_for(r):
    """Return (filled, fill_price, observed)."""
    ask = r.get("ask")
    if ask is not None:
        ok = ask <= r["price"] + SLIP_LIMIT + 1e-9 and (r.get("maxPay") is None or ask <= r["maxPay"] + 1e-9)
        return ok, ask, True
    est = round(min(0.97, r["price"] + BACKFILL_SLIP), 2)
    ok = r.get("maxPay") is None or est <= r["maxPay"] + 1e-9
    return ok, est, False


def metrics(trades):
    eq, peak, dd = 100.0, 100.0, 0.0
    w = l = 0
    pnl = 0.0
    for t in trades:
        pnl += t; eq += t
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100 if peak else 0)
        if t > 0:
            w += 1
        else:
            l += 1
    n = w + l
    return {"trade_count": n, "wins": w, "losses": l, "win_rate": round(100 * w / n, 1) if n else None,
            "net_pnl": round(pnl, 2), "max_drawdown_pct": round(dd, 2), "ending_equity": round(eq, 2)}


def evaluate(rows, feats, p, cut_ts):
    seen = set()
    tr, va = [], []
    for r in rows:
        if r.get("result") not in ("W", "L"):
            continue
        if not eligible(r, feats[r["id"]], p):
            continue
        key = (r["feed"], r["ticker"], r["side"], pt_day(r["firstTs"]))
        if key in seen:
            continue
        seen.add(key)
        ok, price, _ = fill_for(r)
        if not ok:
            continue
        _, _, _, pnl = trade_pnl(price, r["result"] == "W")
        (tr if r["firstTs"] < cut_ts else va).append(pnl)
    return {"train": metrics(tr), "val": metrics(va), "overall": metrics(tr + va)}


# ------------------------------------------------------------------ candidates

def describe(old, new):
    parts = []
    for k in new:
        if new[k] != old.get(k):
            parts.append(f"{k}: {old.get(k)} → {new[k]}")
    return "; ".join(parts) or "no change"


def candidate_grid(cur, rows, feats, cut_ts, feed):
    out = []

    def add(name, **ov):
        c = copy.deepcopy(cur); c.update(ov)
        if c != cur and all(n != name for n, _ in out):
            out.append((name, c))

    # feed-specific rules only: a Kalshi Scanner candidate never touches Polymarket settings and vice versa
    if feed == KALSHI_FEED:
        for v in (["STRONG"], ["STRONG", "GOOD"], ["STRONG", "GOOD", "LEAN"]):
            add("verdicts_" + "+".join(v), kalshi_verdicts=v)
        for n in (0, 1, 2, 3):
            add(f"min_agree_{n}", kalshi_min_agree=n)
    else:
        add("golden_toggle", poly_require_golden=not cur["poly_require_golden"])
        add("slate_only_toggle", poly_slate_only=not cur["poly_slate_only"])
        for n in (1, 2, 3, 4):
            add(f"min_backers_{n}", poly_min_backers=n)
    for d in (-0.10, -0.05, 0.05, 0.10):
        lo = round(cur["min_price"] + d, 2)
        if 0.05 <= lo < cur["max_price"] - 0.05:
            add(f"min_price_{int(lo*100)}", min_price=lo)
        hi = round(cur["max_price"] + d, 2)
        if cur["min_price"] + 0.05 < hi <= 0.95:
            add(f"max_price_{int(hi*100)}", max_price=hi)
    for s in (None, -0.05, 0.0, 0.03, 0.05, 0.10):
        add(f"min_cap_score_{s}", min_cap_score=s)
    add("copy_backer_toggle", require_copy_backer=not cur["require_copy_backer"])
    add("skip_top_toggle", exclude_skip_top=not cur["exclude_skip_top"])
    for x in (0.0, 1.0, 2.0, 3.0):
        add(f"stake_ratio_{x}", min_stake_ratio=x)
    for h in (None, 48, 24, 12, 6):
        add(f"max_hours_{h}", max_hours_before=h)
    for k in ("moneyline", "spread", "total"):
        ks = [x for x in cur["kinds"] if x != k] if k in cur["kinds"] else sorted(cur["kinds"] + [k])
        if ks:
            add(f"kinds_{'+'.join(ks)}", kinds=ks)
    # league weights: try blocking the worst-performing league on the tuning slice,
    # and unblocking any blocked one
    perf = defaultdict(lambda: [0, 0.0])
    loose = copy.deepcopy(cur); loose["blocked_leagues"] = []
    seen = set()
    for r in rows:
        if r.get("result") not in ("W", "L") or r["firstTs"] >= cut_ts or not eligible(r, feats[r["id"]], loose):
            continue
        key = (r["feed"], r["ticker"], r["side"], pt_day(r["firstTs"]))
        if key in seen:
            continue
        seen.add(key)
        ok, price, _ = fill_for(r)
        if ok:
            perf[r["league"]][0] += 1; perf[r["league"]][1] += trade_pnl(price, r["result"] == "W")[3]
    bad = sorted([(v[1], lg) for lg, v in perf.items() if v[0] >= 8 and v[1] < 0])[:3]
    for _, lg in bad:
        if lg not in cur["blocked_leagues"]:
            add(f"block_{lg}", blocked_leagues=sorted(cur["blocked_leagues"] + [lg]))
    for lg in cur["blocked_leagues"]:
        add(f"unblock_{lg}", blocked_leagues=[x for x in cur["blocked_leagues"] if x != lg])
    return out


def beats(cand, cur, bar):
    o, v = cand["overall"], cand["val"]
    if o["trade_count"] < bar["min_trades"]:
        return False, f"only {o['trade_count']} trades (need {bar['min_trades']})"
    if v["trade_count"] < bar["min_val_trades"]:
        return False, f"only {v['trade_count']} unseen trades (need {bar['min_val_trades']})"
    if "val_pnl_min_exclusive" in bar and v["net_pnl"] <= bar["val_pnl_min_exclusive"]:
        return False, f"unseen P&L ${v['net_pnl']:.2f} not positive"
    if "val_pnl_min_inclusive" in bar and v["net_pnl"] < bar["val_pnl_min_inclusive"]:
        return False, f"unseen P&L ${v['net_pnl']:.2f} below break-even"
    gain = v["net_pnl"] - cur["val"]["net_pnl"]
    if gain < bar["margin"]:
        return False, f"beats current on unseen by only ${gain:.2f} (need ${bar['margin']:.2f})"
    if bar["name"] == "normal" and o["net_pnl"] <= 0:
        return False, "not profitable overall"
    if bar["name"] != "normal" and o["net_pnl"] < 0:
        return False, "loses money overall"
    if o["max_drawdown_pct"] > bar["dd_cap"]:
        return False, f"drawdown {o['max_drawdown_pct']:.1f}% over {bar['dd_cap']:.0f}% cap"
    return True, f"unseen P&L ${v['net_pnl']:+.2f} vs ${cur['val']['net_pnl']:+.2f} (+${gain:.2f}), {o['trade_count']} trades, drawdown {o['max_drawdown_pct']:.1f}%"


# ------------------------------------------------------------------ capper board

def capper_board(book, names, now, feed):
    board = []
    for w, d in book.s.items():
        sc, n = book.score(w)
        form, rr = book.form(w, now)
        st = book.status(w)
        pinned = w in PINNED
        note = ""
        if pinned and st == "skip":
            st = "watch"; note = "Pinned: the learner would bench, but benching pinned cappers needs Noel's OK"
        roi = d["sum"] / d["n"] if d["n"] else 0
        board.append({"feed": feed, "wallet": w, "name": names.get(w) or d["name"] or PINNED.get(w) or w[:10], "n": d["n"], "w": d["w"],
                      "l": d["n"] - d["w"], "wr": round(100 * d["w"] / d["n"], 1) if d["n"] else None,
                      "roi": round(100 * roi, 1), "score": round(100 * sc, 2), "form": form,
                      "recentRoi": round(100 * rr, 1) if rr is not None else None, "list": st, "pinned": pinned, "note": note})
    # proven samples rank first, so a 3-0 can't top a proven record
    board = [b for b in board if b["n"] >= 3]
    board.sort(key=lambda x: (x["n"] < COPY_MIN_N, -x["score"], -x["n"]))
    for i, b in enumerate(board, 1):
        b["rank"] = i
    return board


# ------------------------------------------------------------------ main

def learn_feed(feed, rows_all, feats, fcfg, flog, bar, now, shared):
    """One feed's whole learning step. Touches only this feed's rows, settings, versions."""
    params = {**FEED_DEFAULTS[feed], **{k: v for k, v in fcfg["params"].items() if k in FEED_DEFAULTS[feed]}}
    lookback = now - LOOKBACK_DAYS * 86400
    lookback = max(lookback, FRESH_START_TS)  # fresh start: nothing before 8:15 AM PT Dec 4
    rows = [r for r in rows_all if r["feed"] == feed and not r.get("backfilled") and (r.get("firstTs") or 0) >= lookback]
    settled = [r for r in rows if r.get("result") in ("W", "L") and r.get("mapped")]
    cut_ts = settled[int(len(settled) * 0.70)]["firstTs"] if settled else now
    cur_m = evaluate(rows, feats, params, cut_ts)
    grid = candidate_grid(params, rows, feats, cut_ts, feed)
    results = [(n, c, evaluate(rows, feats, c, cut_ts)) for n, c in grid]
    results.sort(key=lambda x: (-x[2]["val"]["net_pnl"], -x[2]["overall"]["net_pnl"], x[2]["overall"]["max_drawdown_pct"]))
    # two-step combos of the best single tweaks (still a bounded change per version)
    top = [x for x in results if x[2]["val"]["net_pnl"] > cur_m["val"]["net_pnl"]][:8]
    combos = []
    for i in range(len(top)):
        for k in range(i + 1, len(top)):
            c = copy.deepcopy(top[i][1])
            for key, val in top[k][1].items():
                if val != params.get(key):
                    c[key] = val
            combos.append((f"{top[i][0]}+{top[k][0]}", c, evaluate(rows, feats, c, cut_ts)))
    grid_n = len(grid) + len(combos)
    results = sorted(results + combos, key=lambda x: (-x[2]["val"]["net_pnl"], -x[2]["overall"]["net_pnl"], x[2]["overall"]["max_drawdown_pct"]))
    results.sort(key=lambda x: (not beats(x[2], cur_m, bar)[0],))
    promoted = None
    reason = ""
    last_change = fcfg.get("updated_ts", 0) if fcfg.get("version", 1) > 1 else 0
    if now - last_change < 55 * 60:
        reason = "a version already changed within the last hour"
    else:
        for n, c, m in results[:40]:
            ok, why = beats(m, cur_m, bar)
            if ok:
                promoted = (n, c, m, why); break
            if not reason:
                reason = f"best candidate {n}: {why}"
    if not flog["versions"]:
        flog["versions"].append({"feed": feed, "version": 1, "t_pt": pt_str(fcfg["created_ts"]), "ts": fcfg["created_ts"],
                                 "change": "seed rules", "reason": fcfg["reason"], "bar": bar["name"], "metrics": cur_m})
    if promoted:
        n, c, m, why = promoted
        fcfg["version"] += 1
        fcfg["params"] = c
        fcfg["updated_ts"] = now; fcfg["updated_at_pt"] = pt_str(now)
        fcfg["reason"] = f"{n}: {describe(params, c)} — {why}"
        fcfg["metrics"] = m
        flog["versions"].append({"feed": feed, "version": fcfg["version"], "t_pt": pt_str(now), "ts": now, "change": describe(params, c),
                                 "candidate": n, "reason": why, "bar": bar["name"], "metrics": m})
    else:
        fcfg["params"] = params
        fcfg["metrics"] = cur_m
    fcfg["feed"] = feed
    fcfg["bar"] = bar["name"]
    fcfg["last_run_pt"] = pt_str(now); fcfg["last_run_ts"] = now
    note = f"Promoted v{fcfg['version']}: {fcfg['reason']}" if promoted else f"Kept v{fcfg['version']}: {reason}"
    unm = sum(1 for r in rows_all if r["feed"] == feed and not r.get("mapped") and r.get("result"))
    flog["runs"].append({"feed": feed, "t_pt": pt_str(now), "ts": now, "version": fcfg["version"], "bar": bar["name"],
                         "rows": len(rows), "settledMapped": len(settled), "trainingOnlySettled": unm,
                         "candidates": grid_n, "current": cur_m,
                         "best": {"name": results[0][0], "metrics": results[0][2]} if results else None,
                         "promoted": promoted[0] if promoted else None, "note": note})
    flog["runs"] = flog["runs"][-100:]
    print(f"[{FEED_LABEL[feed]}] {note}")
    print("  current:", json.dumps(cur_m["overall"]), "val:", json.dumps(cur_m["val"]))
    for n, c, m in results[:5]:
        print(f"  {n:28s} val {m['val']['net_pnl']:+8.2f} ({m['val']['trade_count']})  all {m['overall']['net_pnl']:+8.2f} ({m['overall']['trade_count']}) dd {m['overall']['max_drawdown_pct']}")
    return bool(promoted)


def migrate_log(log):
    """Per-feed learning log. Fresh start: a log from before 8:15 AM PT Dec 4 is replaced (kept only in the backup)."""
    if log.get("fresh_start_ts") != FRESH_START_TS:
        return {"fresh_start_ts": FRESH_START_TS, "fresh_start_pt": FRESH_START_PT,
                "feeds": {f: {"versions": [], "runs": []} for f in FEEDS}}
    if "feeds" in log:
        for f in FEEDS:
            log["feeds"].setdefault(f, {"versions": [], "runs": []})
        return log
    new = {"feeds": {f: {"versions": [], "runs": []} for f in FEEDS}, "preSplitRuns": (log.get("runs") or [])[-48:]}
    for v in log.get("versions") or []:
        v = {**v, "feed": POLY_FEED, "preSplit": True}
        new["feeds"][POLY_FEED]["versions"].append(v)
    return new


def main():
    now = now_ts()
    picks = load_picks()
    medians = load_wallet_medians(picks)
    save_json(path("wallet_medians.json"), medians, indent=None)
    rows, feats, books, names = build_features(picks, medians)
    cfg = load_feed_cfgs(now, save=False)
    loose = now < cfg.get("loose_bar_start_ts", now) + LOOSE_DAYS * 86400 or cfg.get("loose_bar_extended")
    bar = LOOSE_BAR if loose else NORMAL_BAR
    log = migrate_log(load_json(path("learning_log.json"), {"runs": [], "versions": []}))
    promoted = {}
    for feed in FEEDS:
        promoted[feed] = learn_feed(feed, rows, feats, cfg["feeds"][feed], log["feeds"][feed], bar, now, cfg)
    cfg["bar"] = bar["name"]
    cfg["loose_bar_ends_pt"] = pt_str(cfg.get("loose_bar_start_ts", now) + LOOSE_DAYS * 86400)
    cfg["last_run_pt"] = pt_str(now); cfg["last_run_ts"] = now
    save_json(path("strategy_config.json"), cfg)
    log["updated_pt"] = pt_str(now)
    save_json(path("learning_log.json"), log)
    out = {"updated_pt": pt_str(now), "ts": now, "shrinkK": SHRINK_K, "copyMinN": COPY_MIN_N, "feeds": {}}
    for feed in FEEDS:
        board = capper_board(books[feed], names, now, feed)
        lists = {"copy": [b["wallet"] for b in board if b["list"] == "copy"], "skip": [b["wallet"] for b in board if b["list"] == "skip"]}
        out["feeds"][feed] = {"feed": feed, "prior_pct": round(100 * books[feed].prior, 2), "scored": len(board),
                              "counts": {k: len(v) for k, v in lists.items()}, "lists": lists, "board": board[:400]}
    save_json(path("cappers.json"), out, indent=None)
    st = load_json(path("status.json"), {})
    st["learner"] = {"lastRun": pt_str(now), "ts": now, "versions": {f: cfg["feeds"][f]["version"] for f in FEEDS},
                     "promoted": {f: promoted[f] for f in FEEDS}}
    save_json(path("status.json"), st)


if __name__ == "__main__":
    main()
