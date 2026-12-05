"""Strategy pool for the Learning Bot (paper only), one pool per feed.

Modeled on the BTC learner's idea of competing strategy versions, but fully separate from it.
Each feed (kalshi_scanner / polymarket_scanner) has its OWN pool:

  * one CHAMPION: the rules that actually drive that feed's paper trades (strategy_config.json);
  * up to POOL_CAP CHALLENGERS: shadow paper books. Each challenger is replayed over that feed's
    own pre-screened picks since the 8:15 AM PT fresh start (same $4 stake, same fees, same fill
    rules). Nothing is ever traded by a challenger and nothing is shared across feeds.
  * candidates are generated every 30-minute run: named rule ideas, single tweaks of the champion,
    crossovers of the best pool members and seeded random mutations, all built from fields that
    feed's picks really carry.
  * scoring: per-trade return shrunk toward the feed's own average (K=15), so a few lucky trades
    cannot rank high.
  * PROMOTION needs everything the old learner needed (15+ replayed trades, 5+ unseen, unseen P&L
    gate, margin over the champion on unseen, drawdown cap, at most one change an hour) PLUS:
    the shrunk score must beat the champion's by 0.02 and be positive, the challenger must have
    been in the pool for 3+ hours, and its shadow record since it joined (picks it never saw
    before joining) must have 5+ settled trades and no loss.
  * RETIREMENT: proven losers, clear losers, behavior duplicates, and strategies that never trade.
  * Version history per feed in data/strategies.json (and the existing learning_log versions).

The learner's rules never feed back into the scanners.
"""
from __future__ import annotations

import copy
import json
import random
from collections import defaultdict
from datetime import datetime

from lib import (PT, FEED_DEFAULTS, FEEDS, KALSHI_FEED, POLY_FEED, FEED_LABEL, SHRINK_K, PAPER_STAKE,
                 load_json, save_json, path, pt_str, pt_day, trade_pnl, FRESH_START_TS, PositionBook)

POOL_CAP = 8                 # challengers per feed
MIN_AGE_PROMOTE = 3 * 3600   # a challenger must have shadowed for 3h+ before it can be champion
SCORE_MARGIN = 0.02          # shrunk-score lead needed over the champion
MIN_FWD_TRADES = 5           # settled trades since joining the pool (true out-of-sample shadow record)
SWAP_MIN_AGE = 12 * 3600     # a full pool only swaps out members that have shadowed 12h+
SWAP_MARGIN = 0.05
MIN_GAP_BETWEEN_CHANGES = 55 * 60  # at most one champion change an hour, measured in time (runs are every 30 min)
MIN_TRADES_ADMIT = 3         # a generated candidate needs 3+ replayed trades to join the pool
MAX_ADMIT_PER_RUN = 2        # per run (runs are every 30 minutes)
HISTORY_KEEP = 300
RETIRED_KEEP = 60
PREFIX = {KALSHI_FEED: "K", POLY_FEED: "P"}

PROMOTION_RULES = [
    "15+ replayed trades overall and 5+ on the unseen (newest 30%) slice (week-one bar; 30 and 10 afterward)",
    "Unseen P&L must not be negative, and must beat the champion's unseen P&L by the bar's margin",
    "Shrunk score (per-trade return pulled toward the feed's average, K=15) must beat the champion's by 0.02 and be above zero",
    "Shadow record since joining the pool: 5+ settled trades and no loss (picks it never saw before joining)",
    "Drawdown under 25%, loses no money overall, in the pool 3+ hours, at most one champion change an hour (time-based, runs are every 30 min)",
    "Paper only: stake stays $4, no Kalshi key, rules never feed back into the scanners",
]
RETIRE_RULES = [
    "Proven loser: 15+ trades, shrunk score 0.03+ below the champion and negative P&L",
    "Clear loser: 10+ trades and shrunk score at or below -0.10",
    "Behaves like a better-ranked strategy (same trades): the lower one retires",
    "Never trades (under 3 picks after 36 hours): too narrow to learn from",
    "Swapped out when the pool is full and a new candidate scores 0.05+ better than the weakest one (12h+ in pool)",
]

# ---------------------------------------------------------------- rule idea library (per feed)
# (name, overrides, why). Overrides are applied on top of the base rules; keys are feed-specific.
IDEAS = {
    KALSHI_FEED: [
        ("Strong only", {"kalshi_verdicts": ["STRONG"]}, "only the scanner's top verdict"),
        ("Agree 2+", {"kalshi_min_agree": 2}, "needs two or more signals agreeing"),
        ("Favorites 50–80¢", {"min_price": 0.50}, "back the market favorite"),
        ("Underdogs 30–50¢", {"max_price": 0.50}, "bigger payout per win"),
        ("Moneyline only", {"kinds": ["moneyline"]}, "skip spreads and totals"),
        ("Early look (6h+ before)", {"min_hours_before": 6}, "enter well before the game"),
        ("Day-of (under 12h)", {"max_hours_before": 12}, "only picks close to the game"),
        ("On the slate only", {"kalshi_require_slate": True}, "only picks on the scanner's slate"),
        ("YES side only", {"sides": ["YES"]}, "back the named team only"),
        ("NO side only", {"sides": ["NO"]}, "fade side only"),
        ("Evening picks (4–10 PM)", {"pt_hours": [16, 22]}, "picks first seen late afternoon to evening PT"),
    ],
    POLY_FEED: [
        ("Crowd 2+ backers", {"poly_min_backers": 2}, "two or more wallets on the same side"),
        ("Big money $5k+", {"poly_min_total_stake": 5000}, "backers' total stake at least $5,000"),
        ("Whale size 2× usual", {"min_stake_ratio": 2.0}, "a backer betting 2× their usual size"),
        ("No chasing", {"poly_max_chase": 0.03}, "price within 3¢ of the backers' entry"),
        ("Better than backers", {"poly_max_chase": 0.0}, "price at or below the backers' entry"),
        ("Any tier, 40–75¢", {"poly_require_golden": False, "min_price": 0.40, "max_price": 0.75}, "not only Golden picks"),
        ("Moneyline favorites", {"kinds": ["moneyline"], "min_price": 0.55, "max_price": 0.85}, "favorites in moneylines"),
        ("On the slate only", {"poly_slate_only": True}, "only picks on the scanner's slate"),
        ("Biggest backer $3k+", {"poly_min_top_stake": 3000}, "one backer with $3,000+"),
        ("YES side only", {"sides": ["YES"]}, "back the named side only"),
        ("Early look (6h+ before)", {"min_hours_before": 6}, "enter well before the game"),
    ],
}

# mutation menus (random mutation draws from these; per feed so no cross-feed keys appear)
_COMMON_MUT = {
    "min_price": [0.2, 0.3, 0.4, 0.5, 0.6],
    "max_price": [0.6, 0.7, 0.8, 0.9],
    "kinds": [["moneyline"], ["moneyline", "spread"], ["moneyline", "total"], ["moneyline", "spread", "total"]],
    "sides": [None, ["YES"], ["NO"]],
    "min_hours_before": [None, 1, 3, 6, 12],
    "max_hours_before": [None, 6, 12, 24, 48],
    "pt_hours": [None, [6, 12], [12, 18], [16, 22], [18, 24]],
}
MUTATIONS = {
    KALSHI_FEED: {**_COMMON_MUT, "kalshi_verdicts": [["STRONG"], ["STRONG", "GOOD"], ["STRONG", "GOOD", "LEAN"]],
                  "kalshi_min_agree": [0, 1, 2, 3, 4], "kalshi_require_slate": [False, True]},
    POLY_FEED: {**_COMMON_MUT, "poly_require_golden": [True, False], "poly_slate_only": [False, True],
                "poly_min_backers": [1, 2, 3, 4], "poly_min_total_stake": [0, 1000, 2500, 5000, 10000],
                "poly_min_top_stake": [0, 1000, 3000], "poly_max_chase": [None, 0.0, 0.03, 0.06],
                "min_stake_ratio": [0.0, 1.0, 2.0, 3.0], "exclude_skip_top": [True, False],
                "require_copy_backer": [False, True]},
}


def feed_keys(feed):
    return set(FEED_DEFAULTS[feed])


def full_params(feed, p):
    return {**FEED_DEFAULTS[feed], **{k: v for k, v in (p or {}).items() if k in FEED_DEFAULTS[feed]}}


def diff(base, new):
    return {k: new[k] for k in new if new[k] != base.get(k)}


def nice_name(feed, p):
    """Short human name for a rule set, from how it differs from the feed's v1 defaults."""
    base = FEED_DEFAULTS[feed]
    d = diff(base, p)
    parts = []
    def has(k): return k in d
    if has("sides"): parts.append((d["sides"] and "+".join(d["sides"]) + " side") or "either side")
    if has("kalshi_verdicts"): parts.append("+".join(d["kalshi_verdicts"]).title())
    if has("kalshi_min_agree") and d["kalshi_min_agree"]: parts.append(f"agree {d['kalshi_min_agree']}+")
    if has("poly_min_backers") and d["poly_min_backers"] > 1: parts.append(f"{d['poly_min_backers']}+ backers")
    if has("poly_require_golden") and not d["poly_require_golden"]: parts.append("any tier")
    if has("poly_slate_only") or has("kalshi_require_slate"): parts.append("slate only" if (d.get("poly_slate_only") or d.get("kalshi_require_slate")) else "off-slate ok")
    if has("poly_min_total_stake") and d["poly_min_total_stake"]: parts.append(f"${d['poly_min_total_stake']/1000:g}k+ total")
    if has("poly_min_top_stake") and d["poly_min_top_stake"]: parts.append(f"top backer ${d['poly_min_top_stake']/1000:g}k+")
    if has("poly_max_chase"): parts.append("no chase" if d["poly_max_chase"] is not None else "chase ok")
    if has("min_stake_ratio") and d["min_stake_ratio"]: parts.append(f"{d['min_stake_ratio']:g}× usual stake")
    if has("min_price") or has("max_price"):
        parts.append(f"{round(100*p['min_price'])}–{round(100*p['max_price'])}¢")
    if has("kinds"): parts.append("+".join(k[:4] for k in d["kinds"]))
    if has("min_hours_before") and d["min_hours_before"]: parts.append(f"{d['min_hours_before']}h+ ahead")
    if has("max_hours_before") and d["max_hours_before"]: parts.append(f"≤{d['max_hours_before']}h ahead")
    if has("pt_hours") and d["pt_hours"]: parts.append(f"{d['pt_hours'][0]}–{d['pt_hours'][1]}h PT")
    if has("only_leagues") and d["only_leagues"]: parts.append("/".join(d["only_leagues"]))
    if has("blocked_leagues") and d["blocked_leagues"]: parts.append("no " + "/".join(d["blocked_leagues"]))
    if has("tabs") and d["tabs"]: parts.append("tab " + "/".join(d["tabs"]))
    if has("min_cap_score") or has("require_copy_backer") or has("exclude_skip_top"): parts.append("capper filter")
    return " · ".join(parts[:4]) or "v1 rules"


def label_diff(base, new):
    d = diff(base, new)
    return "; ".join(f"{k}: {base.get(k)} → {v}" for k, v in d.items()) or "same rules as the champion"


# ---------------------------------------------------------------- shadow paper book

def replay(feed, rows, feats, p, cut_ts, eligible, fill_for):
    """Replay one rule set over the feed's own pre-screened picks. Returns the shadow book.

    Same trade identity as the live paper book: one trade per (feed, market, side, PT day),
    one position per game (PositionBook), $4 stake, Kalshi fees, same fill rules. Open (ungraded) picks count as open trades.
    """
    seen = set()
    book = PositionBook()   # safety rules: one position per game, never both sides, no duplicates
    trades = []
    for r in rows:
        if r["feed"] != feed:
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
        if book.block(r["feed"], r["ticker"], r["side"]):
            continue
        book.add(r["feed"], r["ticker"], r["side"])
        res = r.get("result")
        if res in ("W", "L"):
            pnl = trade_pnl(price, res == "W")[3]
        else:
            pnl = None
        trades.append({"id": r["id"], "ts": r["firstTs"], "label": (r.get("label") or "")[:40], "league": r.get("league"),
                       "price": round(price, 2), "result": res if res in ("W", "L") else None, "pnl": pnl})
    return trades


def book_metrics(trades, cut_ts, metrics):
    settled = [t for t in trades if t["result"]]
    tr = [t["pnl"] for t in settled if t["ts"] < cut_ts]
    va = [t["pnl"] for t in settled if t["ts"] >= cut_ts]
    out = {"train": metrics(tr), "val": metrics(va), "overall": metrics(tr + va)}
    out["open"] = sum(1 for t in trades if not t["result"])
    out["picks"] = len(trades)
    return out


def shrunk_score(trades, prior):
    """Per-trade return (P&L ÷ $4 stake) pulled toward the feed's average with K=15 pseudo-trades."""
    u = [t["pnl"] / PAPER_STAKE for t in trades if t["result"]]
    return (sum(u) + SHRINK_K * prior) / (len(u) + SHRINK_K)


def signature(trades):
    return tuple(sorted(t["id"] for t in trades))


# ---------------------------------------------------------------- pool state

def new_member(feed, pstate, name, params, origin, why, now, role="challenger", parents=None):
    pstate["next_id"] += 1
    return {"id": f"{PREFIX[feed]}-{pstate['next_id']:02d}", "name": name, "params": params, "origin": origin, "why": why,
            "role": role, "parents": parents or [], "born_ts": now, "born_pt": pt_str(now), "status": "active"}


def init_pool(feed, fcfg, now):
    p = full_params(feed, fcfg["params"])
    ps = {"next_id": 0, "pool": [], "retired": [], "history": [], "created_ts": now}
    champ = new_member(feed, ps, "v1 default rules", p, "seed", fcfg.get("reason") or "fresh start default rules", fcfg.get("created_ts", now), "champion")
    ps["pool"].append(champ)
    for name, ov, why in IDEAS[feed][:POOL_CAP]:
        ps["pool"].append(new_member(feed, ps, name, full_params(feed, {**p, **ov}), "idea", why, now))
    ev(ps, now, "created", f"Pool started: champion + {POOL_CAP} shadow strategies", champ["id"])
    return ps


def ev(ps, now, kind, text, mid=None, extra=None):
    ps["history"].append({"t_pt": pt_str(now), "ts": now, "kind": kind, "id": mid, "text": text, **(extra or {})})
    ps["history"] = ps["history"][-HISTORY_KEEP:]


def load_state(now):
    st = load_json(path("strategies.json"), None)
    if not st or st.get("fresh_start_ts") != FRESH_START_TS:
        st = {"fresh_start_ts": FRESH_START_TS, "feeds": {}}
    return st


# ---------------------------------------------------------------- candidate generation

def gen_candidates(feed, champ_p, members, rows, feats, cut_ts, now, tweak_grid, eligible, fill_for):
    """Return [(name, params, origin, why, parents)] (not yet evaluated)."""
    out = []
    have = {json.dumps(m["params"], sort_keys=True) for m in members}

    def add(name, p, origin, why, parents=()):
        p = full_params(feed, p)
        k = json.dumps(p, sort_keys=True)
        if k in have:
            return
        have.add(k)
        out.append((name, p, origin, why, list(parents)))

    # 1) single tweaks of the champion (price band, agree count, verdict, league, timing ...)
    for n, c in tweak_grid:
        if feed == KALSHI_FEED and any(x in n for x in ("cap_score", "copy_backer", "skip_top", "stake_ratio")):
            continue  # Kalshi Scanner picks carry no backers, so capper rules cannot apply
        add("Tweak: " + nice_name(feed, c), c, "tweak", f"one change to the champion ({n})", ())
    # 2) named rule ideas stacked on the champion
    for name, ov, why in IDEAS[feed]:
        add(f"Champion + {name}", {**champ_p, **ov}, "idea", why + " (on top of the champion)", ())
        add(name, {**FEED_DEFAULTS[feed], **ov}, "idea", why, ())
    # 3) data-driven league specialists, from this feed's own settled trades only
    perf = defaultdict(lambda: [0, 0.0])
    loose = {**champ_p, "blocked_leagues": [], "only_leagues": None}
    for r in rows:
        if r["feed"] != feed or r.get("result") not in ("W", "L") or not eligible(r, feats[r["id"]], loose):
            continue
        ok, price, _ = fill_for(r)
        if ok:
            perf[r["league"]][0] += 1
            perf[r["league"]][1] += trade_pnl(price, r["result"] == "W")[3]
    good = sorted([(v[1], lg) for lg, v in perf.items() if v[0] >= 4 and v[1] > 0], reverse=True)[:3]
    if good:
        add("League specialists: " + "+".join(lg for _, lg in good), {**champ_p, "only_leagues": sorted(lg for _, lg in good)},
            "idea", "only the leagues this feed has been winning in", ())
    # 4) crossovers of the best members (merge each one's changes vs the feed defaults)
    ranked = sorted([m for m in members if m.get("shrunk") is not None], key=lambda m: -m["shrunk"])[:5]
    base = FEED_DEFAULTS[feed]
    for i in range(len(ranked)):
        for j in range(i + 1, len(ranked)):
            a, b = ranked[i], ranked[j]
            c = {**a["params"], **diff(base, b["params"])}
            add("Cross: " + nice_name(feed, full_params(feed, c)), c, "crossover", f"crossover of {a['id']} and {b['id']}", (a["id"], b["id"]))
    # 5) seeded random mutations (deterministic per feed + half hour so reruns are reproducible)
    rng = random.Random(f"{feed}:{now // 1800}")
    menu = MUTATIONS[feed]
    pool_p = [m["params"] for m in members] or [champ_p]
    for k in range(14):
        src = rng.choice(pool_p)
        c = copy.deepcopy(src)
        keys = rng.sample(sorted(menu), rng.choice((1, 2, 3)))
        for key in keys:
            c[key] = copy.deepcopy(rng.choice(menu[key]))
        if (c.get("min_price") or 0) + 0.1 > (c.get("max_price") or 1):
            continue
        add("Mix: " + nice_name(feed, full_params(feed, c)), c, "mutation", "random mix of " + ", ".join(keys), ())
    return out


# ---------------------------------------------------------------- one feed's learning step

def learn_feed_pool(feed, rows, feats, fcfg, flog, bar, now, pstate, L):
    """L is the learn module (functions: eligible, fill_for, metrics, candidate_grid, beats, describe)."""
    params = full_params(feed, fcfg["params"])
    members = pstate["pool"]
    champ = next((m for m in members if m["role"] == "champion"), None)
    if champ is None:
        champ = new_member(feed, pstate, "recovered champion", params, "seed", "rebuilt from settings", now, "champion")
        members.insert(0, champ)
    champ["params"] = params

    settled_mapped = [r for r in rows if r.get("result") in ("W", "L") and r.get("mapped")]
    cut_ts = settled_mapped[int(len(settled_mapped) * 0.70)]["firstTs"] if settled_mapped else now

    # the feed's own average: every mapped, non-combo pick with a price, no other filter
    open_p = full_params(feed, {"min_price": 0.05, "max_price": 0.95, "kinds": ["moneyline", "spread", "total"],
                                "exclude_skip_top": False, "kalshi_verdicts": ["STRONG", "GOOD", "LEAN", "WATCH"], "poly_require_golden": False})
    base_trades = replay(feed, rows, feats, open_p, cut_ts, L.eligible, L.fill_for)
    bu = [t["pnl"] / PAPER_STAKE for t in base_trades if t["result"]]
    prior = max(-0.15, min(0.05, sum(bu) / len(bu))) if bu else 0.0

    def score_member(m):
        tr = replay(feed, rows, feats, m["params"], cut_ts, L.eligible, L.fill_for)
        met = book_metrics(tr, cut_ts, L.metrics)
        n = met["overall"]["trade_count"]
        fwd = [t for t in tr if t["ts"] >= m["born_ts"]]
        fm = book_metrics(fwd, cut_ts, L.metrics)["overall"]
        m["metrics"] = met
        m["n"] = n
        m["shrunk"] = round(shrunk_score(tr, prior), 4)
        m["raw_roi"] = round(sum(t["pnl"] for t in tr if t["result"]) / (PAPER_STAKE * n), 4) if n else None
        m["fwd"] = {"trade_count": fm["trade_count"], "wins": fm["wins"], "losses": fm["losses"], "net_pnl": fm["net_pnl"]}
        m["recent"] = sorted(tr, key=lambda t: -t["ts"])[:5]
        m["sig"] = signature(tr)
        return tr

    for m in members:
        score_member(m)
    cm = champ["metrics"]
    cur_m = {"train": cm["train"], "val": cm["val"], "overall": cm["overall"]}

    # ---- retirements (challengers only, after a minimum shadow time)
    ranked = sorted(members, key=lambda m: -(m["shrunk"]))
    rank_of = {m["id"]: i for i, m in enumerate(ranked)}
    retired_now = []
    for m in list(members):
        if m["role"] == "champion" or now - m["born_ts"] < MIN_AGE_PROMOTE:
            continue
        o = m["metrics"]["overall"]
        n = o["trade_count"]
        why = None
        if n >= 15 and m["shrunk"] < champ["shrunk"] - 0.03 and o["net_pnl"] < 0:
            why = f"proven loser: {n} trades, shrunk score {m['shrunk']:+.3f} vs champion {champ['shrunk']:+.3f}, P&L ${o['net_pnl']:+.2f}"
        elif n >= 10 and m["shrunk"] <= -0.10:
            why = f"clear loser: {n} trades, shrunk score {m['shrunk']:+.3f}"
        elif now - m["born_ts"] >= 36 * 3600 and m["metrics"]["picks"] < 3:
            why = f"never trades: {m['metrics']['picks']} picks after 36 hours (too narrow to learn from)"
        elif m["sig"] and m["metrics"]["picks"] >= 3:
            better = [x for x in members if x is not m and x["sig"] == m["sig"] and
                      (rank_of[x["id"]] < rank_of[m["id"]] or x["role"] == "champion")]
            if better:
                why = f"same trades as {better[0]['id']} ({better[0]['name']}), which ranks higher"
        if why:
            retire(pstate, members, m, why, now)
            retired_now.append(m["id"])

    # ---- candidates
    L_grid = L.candidate_grid(params, rows, feats, cut_ts, feed)
    cands = gen_candidates(feed, params, members, rows, feats, cut_ts, now, L_grid, L.eligible, L.fill_for)
    scored = []
    for name, p, origin, why, parents in cands:
        tr = replay(feed, rows, feats, p, cut_ts, L.eligible, L.fill_for)
        if len(tr) < MIN_TRADES_ADMIT:
            continue
        met = book_metrics(tr, cut_ts, L.metrics)
        scored.append({"name": name, "params": p, "origin": origin, "why": why, "parents": parents, "tr": tr, "met": met,
                       "sig": signature(tr), "shrunk": round(shrunk_score(tr, prior), 4), "n": met["overall"]["trade_count"]})
    scored.sort(key=lambda c: (-c["shrunk"], -c["n"]))
    cand_n = len(cands)
    active_sigs = {m["sig"] for m in members if m["sig"]}

    admitted = []
    for c in scored:
        if len(admitted) >= MAX_ADMIT_PER_RUN:
            break
        if c["sig"] in active_sigs:
            continue
        chall = [m for m in members if m["role"] != "champion"]
        if len(chall) >= POOL_CAP:
            weak = sorted([m for m in chall if now - m["born_ts"] >= SWAP_MIN_AGE], key=lambda m: m["shrunk"])
            if not weak or c["shrunk"] <= weak[0]["shrunk"] + SWAP_MARGIN:
                continue
            retire(pstate, members, weak[0], f"swapped out: new candidate '{c['name']}' scores {c['shrunk']:+.3f} vs {weak[0]['shrunk']:+.3f}", now)
        m = new_member(feed, pstate, c["name"], c["params"], c["origin"], c["why"], now, parents=c["parents"])
        m["metrics"] = c["met"]; m["n"] = c["n"]; m["shrunk"] = c["shrunk"]; m["sig"] = c["sig"]
        m["raw_roi"] = None
        m["fwd"] = {"trade_count": 0, "wins": 0, "losses": 0, "net_pnl": 0.0}
        m["recent"] = sorted(c["tr"], key=lambda t: -t["ts"])[:5]
        members.append(m)
        active_sigs.add(c["sig"])
        admitted.append(m)
        ev(pstate, now, "admitted", f"{m['id']} '{m['name']}' joined as a shadow strategy ({m['origin']}): {m['why']}", m["id"])

    # ---- promotion
    promoted = None
    reason = ""
    last_change = fcfg.get("updated_ts", 0) if fcfg.get("version", 1) > 1 else 0
    if now - last_change < MIN_GAP_BETWEEN_CHANGES:
        reason = "a version already changed within the last hour"
    else:
        elig = []
        best_blocked = (-9.0, "")
        for m in members:
            if m["role"] == "champion" or now - m["born_ts"] < MIN_AGE_PROMOTE:
                continue
            mm = {"train": m["metrics"]["train"], "val": m["metrics"]["val"], "overall": m["metrics"]["overall"]}
            ok, why = L.beats(mm, cur_m, bar)
            if ok and not (m["shrunk"] > champ["shrunk"] + SCORE_MARGIN and m["shrunk"] > 0):
                ok, why = False, f"shrunk score {m['shrunk']:+.3f} not 0.02 above champion {champ['shrunk']:+.3f} and positive"
            fw = m.get("fwd") or {}
            if ok and (fw.get("trade_count", 0) < MIN_FWD_TRADES or fw.get("net_pnl", 0) < 0):
                ok, why = False, f"shadow record since joining: {fw.get('trade_count', 0)} trades, ${fw.get('net_pnl', 0):+.2f} (needs {MIN_FWD_TRADES}+ trades and no loss)"
            if ok:
                why += f"; shadow since joining {fw.get('wins', 0)}–{fw.get('losses', 0)}, ${fw.get('net_pnl', 0):+.2f}"
            if ok:
                elig.append((m["shrunk"], m, why, mm))
            elif m["shrunk"] > best_blocked[0]:
                best_blocked = (m["shrunk"], f"best challenger {m['id']} '{m['name']}': {why}")
        reason = best_blocked[1]
        if elig:
            elig.sort(key=lambda x: -x[0])
            _, m, why, mm = elig[0]
            promoted = (m, why, mm)
    if promoted:
        m, why, mm = promoted
        old = champ
        fcfg["version"] += 1
        newp = copy.deepcopy(m["params"])
        fcfg["params"] = newp
        fcfg["updated_ts"] = now; fcfg["updated_at_pt"] = pt_str(now)
        fcfg["reason"] = f"{m['name']} ({m['id']}): {label_diff(params, newp)} — {why}"
        fcfg["metrics"] = mm
        flog["versions"].append({"feed": feed, "version": fcfg["version"], "t_pt": pt_str(now), "ts": now,
                                 "change": label_diff(params, newp), "candidate": m["name"], "strategyId": m["id"],
                                 "reason": why, "bar": bar["name"], "metrics": mm, "dethroned": old["id"]})
        m["role"] = "champion"; m["promoted_ts"] = now; m["version"] = fcfg["version"]
        old["role"] = "challenger"; old["born_ts"] = now  # the old champion shadows from here and can return
        old["name"] = old["name"] if old["name"].startswith("Former") else f"Former champion: {old['name']}"
        ev(pstate, now, "promoted", f"{m['id']} '{m['name']}' is the new champion (v{fcfg['version']}), replacing {old['id']}. {why}", m["id"],
           {"version": fcfg["version"]})
        champ = m
        params = newp
    else:
        fcfg["params"] = params
        fcfg["metrics"] = cur_m
    if not flog["versions"]:
        flog["versions"].append({"feed": feed, "version": 1, "t_pt": pt_str(fcfg["created_ts"]), "ts": fcfg["created_ts"],
                                 "change": "seed rules", "reason": fcfg["reason"], "bar": bar["name"], "metrics": cur_m})
    champ["version"] = fcfg["version"]

    fcfg["feed"] = feed; fcfg["bar"] = bar["name"]
    fcfg["last_run_pt"] = pt_str(now); fcfg["last_run_ts"] = now
    note = f"Promoted v{fcfg['version']}: {fcfg['reason']}" if promoted else f"Kept v{fcfg['version']}: {reason or 'no challenger qualifies yet'}"
    best = max([m for m in members if m["role"] != "champion"], key=lambda m: m["shrunk"], default=None)
    unm = sum(1 for r in rows if r["feed"] == feed and not r.get("mapped") and r.get("result"))
    flog["runs"].append({"feed": feed, "t_pt": pt_str(now), "ts": now, "version": fcfg["version"], "bar": bar["name"],
                         "rows": len(rows), "settledMapped": len(settled_mapped), "trainingOnlySettled": unm,
                         "candidates": cand_n, "current": cur_m,
                         "pool": {"challengers": sum(1 for m in members if m["role"] != "champion"), "admitted": [m["id"] for m in admitted],
                                  "retired": retired_now, "prior": round(prior, 4)},
                         "best": {"name": best["name"], "metrics": best["metrics"]["overall"], "shrunk": best["shrunk"]} if best else None,
                         "promoted": promoted[0]["name"] if promoted else None, "note": note})
    flog["runs"] = flog["runs"][-100:]
    pstate["last_run_pt"] = pt_str(now); pstate["last_run_ts"] = now; pstate["prior"] = round(prior, 4); pstate["cut_ts"] = cut_ts
    print(f"[{FEED_LABEL[feed]}] {note}")
    print(f"  pool: champion {champ['id']} '{champ['name']}' shrunk {champ['shrunk']:+.3f} n={champ['n']}; "
          f"{sum(1 for m in members if m['role'] != 'champion')} challengers; admitted {len(admitted)}, retired {len(retired_now)}, candidates {cand_n}")
    for m in sorted(members, key=lambda m: -m["shrunk"])[:6]:
        o = m["metrics"]["overall"]
        print(f"  {m['id']} {m['role'][:5]:5s} {m['name'][:34]:34s} shrunk {m['shrunk']:+.3f} n={o['trade_count']} pnl {o['net_pnl']:+.2f} open {m['metrics']['open']}")
    return bool(promoted)


def retire(pstate, members, m, why, now):
    members.remove(m)
    rec = {k: m[k] for k in ("id", "name", "origin", "why", "born_pt", "params") if k in m}
    rec.update(retired_pt=pt_str(now), retired_ts=now, reason=why, role=m["role"],
               final={"overall": (m.get("metrics") or {}).get("overall"), "shrunk": m.get("shrunk"), "picks": (m.get("metrics") or {}).get("picks")})
    pstate["retired"].append(rec)
    pstate["retired"] = pstate["retired"][-RETIRED_KEEP:]
    ev(pstate, now, "retired", f"{m['id']} '{m['name']}' retired: {why}", m["id"])


def public_view(feed, pstate, fcfg):
    """Compact per-feed view for the site (no wallets, no secrets)."""
    def card(m):
        o = (m.get("metrics") or {}).get("overall") or {}
        v = (m.get("metrics") or {}).get("val") or {}
        return {"id": m["id"], "name": m["name"], "role": m["role"], "origin": m["origin"], "why": m.get("why"), "bornPt": m.get("born_pt"),
                "version": m.get("version"), "shrunk": m.get("shrunk"), "n": o.get("trade_count", 0), "w": o.get("wins", 0), "l": o.get("losses", 0),
                "pnl": o.get("net_pnl", 0.0), "winRate": o.get("win_rate"), "dd": o.get("max_drawdown_pct"),
                "valN": v.get("trade_count", 0), "valPnl": v.get("net_pnl", 0.0), "open": (m.get("metrics") or {}).get("open", 0),
                "picks": (m.get("metrics") or {}).get("picks", 0), "fwd": m.get("fwd"), "recent": m.get("recent") or [],
                "rules": label_diff(FEED_DEFAULTS[feed], m["params"]) if m["params"] != FEED_DEFAULTS[feed] else "v1 default rules"}
    mem = sorted(pstate["pool"], key=lambda m: (m["role"] != "champion", -(m.get("shrunk") or 0)))
    return {"feed": feed, "champion": card(mem[0]) if mem and mem[0]["role"] == "champion" else None,
            "challengers": [card(m) for m in mem if m["role"] != "champion"],
            "retired": list(reversed(pstate["retired"]))[:30], "history": list(reversed(pstate["history"]))[:60],
            "prior": pstate.get("prior"), "lastRunPt": pstate.get("last_run_pt"), "version": fcfg["version"],
            "promoted": [h for h in pstate["history"] if h["kind"] == "promoted"][-10:][::-1]}
