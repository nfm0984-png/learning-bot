"""Build docs/data.json for the Learning Bot site (no secrets, paper only)."""
from collections import defaultdict
from lib import FEEDS, FEED_LABEL, load_paper, load_json, save_json, path, load_picks, now_ts, pt_str, pt_day, DOCS, TRIAL_HOURS, PAPER_STAKE
import os
from lib import load_feed_cfgs, FRESH_START_TS, FRESH_START_PT
from learn import migrate_log, fill_for
import readiness
import strategies

PASS = {"min_wr": 60.0, "min_fill": 60.0, "max_slip_c": 2.0, "min_trades": 20, "max_day_share": 50.0}


def group(trades, keyf):
    g = defaultdict(lambda: {"n": 0, "w": 0, "l": 0, "pnl": 0.0, "open": 0, "miss": 0})
    for t in trades:
        for k in keyf(t):
            d = g[k]
            if not t.get("filled"):
                d["miss"] += 1; continue
            d["n"] += 1
            if t.get("result") == "W":
                d["w"] += 1
            elif t.get("result") == "L":
                d["l"] += 1
            else:
                d["open"] += 1
            d["pnl"] += t.get("pnl") or 0
    return sorted([{"key": k, **{**v, "pnl": round(v["pnl"], 2)}} for k, v in g.items()], key=lambda x: -x["pnl"])


def feed_split(trades):
    """Record per feed plus a combined total, over the given paper trades."""
    def one(tt):
        fills = [t for t in tt if t.get("filled")]
        settled = [t for t in fills if t.get("result") in ("W", "L")]
        w = sum(1 for t in settled if t["result"] == "W")
        n = len(settled)
        return {"attempts": len(tt), "fills": len(fills), "misses": len(tt) - len(fills), "settled": n, "w": w, "l": n - w,
                "open": len(fills) - n, "pnl": round(sum(t["pnl"] for t in settled), 2),
                "winRate": round(100 * w / n, 1) if n else None,
                "fillRate": round(100 * len(fills) / len(tt), 1) if tt else None,
                "avgSlip": round(100 * sum(t.get("slip") or 0 for t in fills) / len(fills), 2) if fills else None}
    out = {f: one([t for t in trades if t["feed"] == f]) for f in FEEDS}
    out["combined"] = one(trades)
    return out


def trial_summary(trades, trial, now):
    start = trial["startTs"]
    end = start + TRIAL_HOURS * 3600
    tt = [t for t in trades if t["ts"] >= start]
    fills = [t for t in tt if t.get("filled")]
    settled = [t for t in fills if t.get("result") in ("W", "L")]
    w = sum(1 for t in settled if t["result"] == "W")
    n = len(settled)
    wr = 100 * w / n if n else None
    avg_px = 100 * sum(t["fillPrice"] for t in settled) / n if n else None
    pnl = round(sum(t["pnl"] for t in settled), 2)
    attempts = len(tt)
    fill_rate = 100 * len(fills) / attempts if attempts else None
    slip = 100 * sum(t.get("slip") or 0 for t in fills) / len(fills) if fills else None
    days = defaultdict(float)
    for t in settled:
        days[pt_day(t["ts"])] += t["pnl"]
    day_share = 100 * max(days.values()) / pnl if (pnl > 0 and days) else None
    checks = [
        {"name": "Win rate ≥ 60% and above avg price paid", "ok": bool(wr is not None and wr >= PASS["min_wr"] and wr > (avg_px or 100)),
         "value": f"{wr:.1f}% vs {avg_px:.1f}¢ avg" if wr is not None else "—"},
        {"name": "P&L after fees positive", "ok": n > 0 and pnl > 0, "value": f"${pnl:+.2f}"},
        {"name": "Fill rate ≥ 60%", "ok": bool(fill_rate is not None and fill_rate >= PASS["min_fill"]),
         "value": f"{fill_rate:.0f}% ({len(fills)}/{attempts})" if fill_rate is not None else "—"},
        {"name": "Avg slippage ≤ 2¢", "ok": bool(slip is not None and slip <= PASS["max_slip_c"]), "value": f"{slip:.2f}¢" if slip is not None else "—"},
        {"name": "At least 20 settled trades", "ok": n >= PASS["min_trades"], "value": f"{n}/20"},
        {"name": "No single day > 50% of profit", "ok": bool(pnl > 0 and day_share is not None and day_share <= PASS["max_day_share"]),
         "value": f"{day_share:.0f}%" if day_share is not None else "—"},
    ]
    passed = sum(1 for c in checks if c["ok"])
    if now < end:
        status = "Running"
    elif n < PASS["min_trades"]:
        status = "Extended: waiting for 20 settled trades"
    elif passed == len(checks):
        status = "Passed: waiting for Noel's approval (never goes live by itself)"
    else:
        status = "Did not pass: stays on paper and keeps learning"
    time_pct = min(100.0, 100 * (now - start) / (end - start))
    return {"startPt": pt_str(start), "endPt": pt_str(end), "status": status, "hoursIn": round((now - start) / 3600, 1),
            "timePct": round(time_pct, 1), "checks": checks, "passed": passed, "total": len(checks),
            "meterPct": round(0.5 * time_pct + 50 * passed / len(checks), 1), "w": w, "l": n - w, "n": n,
            "open": len(fills) - n, "misses": attempts - len(fills), "pnl": pnl, "winRate": round(wr, 1) if wr is not None else None,
            "avgPrice": round(avg_px, 1) if avg_px is not None else None, "fillRate": round(fill_rate, 1) if fill_rate is not None else None,
            "avgSlip": round(slip, 2) if slip is not None else None, "byFeed": feed_split(tt), "days": {k: round(v, 2) for k, v in sorted(days.items())}}


def screening_view(screen, trades):
    """Per-feed pre-screening log: every pick seen since the fresh start, passed or skipped with the reason."""
    out = {"updatedPt": screen.get("updatedPt"), "feeds": {}}
    for f in FEEDS:
        d = (screen.get("feeds") or {}).get(f) or {}
        reasons = sorted((d.get("reasons") or {}).items(), key=lambda kv: -kv[1])
        out["feeds"][f] = {"screened": d.get("screened", 0), "passed": d.get("passed", 0), "skipped": d.get("skipped", 0),
                           "reasons": [{"reason": k, "n": v} for k, v in reasons[:12]],
                           "entries": list(reversed((d.get("entries") or [])[-150:]))}
    return out


def public_record(out, cfg, now):
    """Small public summary for the Scoreboard (no capper names): per-feed screening and paper record."""
    rec = {"source": "learning-bot", "generatedPt": out["generatedPt"], "generatedTs": now,
           "freshStartTs": FRESH_START_TS, "freshStartPt": FRESH_START_PT, "unit": f"${PAPER_STAKE:.0f} paper per passed pick",
           "trial": {k: (out.get("trial") or {}).get(k) for k in ("startPt", "endPt", "status", "passed", "total")},
           "feeds": {}}
    for f in FEEDS:
        sc = out["screening"]["feeds"][f]
        b = out["byFeed"][f]
        rec["feeds"][f] = {"label": FEED_LABEL[f], "screened": sc["screened"], "passed": sc["passed"], "skipped": sc["skipped"],
                           "topSkip": sc["reasons"][0] if sc["reasons"] else None,
                           "w": b["w"], "l": b["l"], "open": b["open"], "pnl": b["pnl"], "fills": b["fills"], "misses": b["misses"],
                           "winRate": b["winRate"], "version": cfg["feeds"][f].get("version", 1)}
    for f in FEEDS:
        rd = (out.get("readiness") or {}).get("feeds", {}).get(f)
        if rd:
            rec["feeds"][f]["readiness"] = {"status": rd["status"], "passed": rd["passed"], "total": rd["total"]}
    c = out["byFeed"]["combined"]
    rec["combined"] = {"w": c["w"], "l": c["l"], "open": c["open"], "pnl": c["pnl"], "fills": c["fills"], "misses": c["misses"]}
    return rec


def strategies_view(cfg):
    """Per-feed strategy pools (champion, shadow challengers, retired, history). No wallets, no secrets."""
    st = load_json(path("strategies.json"), {"feeds": {}})
    out = {"updatedPt": st.get("updated_pt"), "feeds": {},
           "rules": {"promotion": strategies.PROMOTION_RULES, "retire": strategies.RETIRE_RULES, "poolCap": strategies.POOL_CAP}}
    for f in FEEDS:
        if f in st.get("feeds", {}):
            out["feeds"][f] = strategies.public_view(f, st["feeds"][f], cfg["feeds"][f])
    return out


def main():
    now = now_ts()
    paper = load_paper()
    trades = [t for t in paper["trades"] if (t.get("ts") or 0) >= FRESH_START_TS]  # fresh start
    trial = load_json(path("trial.json"), None)
    cfg = load_feed_cfgs(save=False)
    log = migrate_log(load_json(path("learning_log.json"), {"runs": [], "versions": []}))
    cap = load_json(path("cappers.json"), {"feeds": {}})
    st = load_json(path("status.json"), {})
    seed = load_json(path("seed_meta.json"), {})
    screen = load_json(path("screen_log.json"), {"feeds": {}})
    picks = load_picks()

    def cnt(rs):
        rs = list(rs)
        return {"total": len(rs), "backfilled": sum(1 for r in rs if r.get("backfilled")),
                "live": sum(1 for r in rs if not r.get("backfilled")),
                "mapped": sum(1 for r in rs if r.get("mapped")),
                "trainingOnly": sum(1 for r in rs if not r.get("mapped")),
                "trainingOnlySettled": sum(1 for r in rs if not r.get("mapped") and r.get("result")),
                "settled": sum(1 for r in rs if r.get("result")),
                "liveSettled": sum(1 for r in rs if r.get("result") and not r.get("backfilled"))}
    counts = {**cnt(picks.values()), "byFeed": {f: cnt(r for r in picks.values() if r["feed"] == f) for f in FEEDS}}
    fills = [t for t in trades if t.get("filled")]
    settled = [t for t in fills if t.get("result")]
    out = {
        "generatedPt": pt_str(now), "generatedTs": now, "stake": PAPER_STAKE,
        "trial": trial_summary(trades, trial, now) if trial else None,
        "book": {"attempts": len(trades), "fills": len(fills), "misses": len(trades) - len(fills), "settled": len(settled),
                 "w": sum(1 for t in settled if t["result"] == "W"), "l": sum(1 for t in settled if t["result"] == "L"),
                 "pnl": round(sum(t["pnl"] for t in settled), 2), "open": len(fills) - len(settled)},
        "trades": sorted(trades, key=lambda t: -t["ts"])[:400],
        "byFeed": feed_split(trades),
        "bySource": group(trades, lambda t: [t["feed"]]),
        "byCapper": group(trades, lambda t: [f"{FEED_LABEL[t['feed']]} · {c}" for c in (t.get("cappers") or ["(none)"])])[:60],
        "bySport": group(trades, lambda t: [f"{FEED_LABEL[t['feed']]} · {t.get('league') or '?'}"]),
        "byVersion": group(trades, lambda t: [f"{FEED_LABEL[t['feed']]} v{t['version']}"]),
        "config": {"bar": cfg.get("bar"), "loose_bar_ends_pt": cfg.get("loose_bar_ends_pt"), "feeds": cfg["feeds"]},
        "strategies": strategies_view(cfg),
        "feedLog": {f: {"versions": log["feeds"][f]["versions"][-40:][::-1], "runs": log["feeds"][f]["runs"][-24:][::-1]} for f in FEEDS},
        "cappers": {"updatedPt": cap.get("updated_pt"), "feeds": {f: {**{k: v for k, v in (cap.get("feeds", {}).get(f) or {}).items() if k not in ("board", "lists")},
                                                                 "board": ((cap.get("feeds", {}).get(f) or {}).get("board") or [])[:300]} for f in FEEDS}},
        "counts": counts, "seed": seed, "status": st,
        "freshStart": {"ts": FRESH_START_TS, "pt": FRESH_START_PT,
                       "text": "Fresh start since Dec 4, 8:15 AM PT. Each feed learns only from its own picks screened from then on."},
        "screening": screening_view(screen, trades),
        "controls": {"mode": "PAPER ONLY", "liveTrading": "Locked: waiting for Noel's approval", "kalshiKey": "Not on this bot (by design)",
                     "orderPlacement": "None. No order code is wired in.", "paperStake": PAPER_STAKE,
                     "schedule": {"collector": "every 10 min", "grader": "hourly at :20", "learner": "every 30 min (:07 and :37)"}},
    }
    out["readiness"] = readiness.build(trades, list(picks.values()), now, fill_for)   # added Dec 4: "Ready for live?" cards
    os.makedirs(DOCS, exist_ok=True)
    save_json(os.path.join(DOCS, "data.json"), out, indent=None)
    save_json(os.path.join(DOCS, "readiness.json"), out["readiness"], indent=1)
    save_json(os.path.join(DOCS, "record.json"), public_record(out, cfg, now), indent=1)
    print("site data built")


if __name__ == "__main__":
    main()
