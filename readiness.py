"""Go-live readiness check, per feed (paper only; never turns anything live by itself).

For each feed: settled picks >= 30, up after fees, beats the scanner's plain picks over the same
window, no both-sides / duplicate entries (since the safety rules started), and for the Polymarket
feed the share of its paper-traded picks that have a matching Kalshi market.
Status: Not ready / Close / Ready - needs Noel's OK. Ready only means "ask Noel".
"""
from __future__ import annotations

from lib import (FEEDS, FEED_LABEL, POLY_FEED, FRESH_START_TS, PAPER_STAKE, SAFETY_START_TS, pt_day, pt_str, trade_pnl,
                 safety_audit)

MIN_SETTLED = 30
MIN_MATCH_SHARE = 0.90
MIN_MATCH_TRADES = 5
CLOSE_MIN_SETTLED = 15
READY = "Ready - needs Noel's OK"


def plain_baseline(rows, feed, fill_for):
    """Taking EVERY scanner pick of this feed at $4 (no learner screening, no safety rules), same window:
    picks first seen since the fresh start and before their game, with a Kalshi market and price, one per
    market+side+day, filled by the same rule the paper book uses (ask within 2c of the signal, else estimated)."""
    seen, picks, n, w, pnl, open_n = set(), 0, 0, 0, 0.0, 0
    for r in sorted(rows, key=lambda x: (x.get("firstTs") or 0, x["id"])):
        if r.get("feed") != feed or r.get("backfilled") or (r.get("firstTs") or 0) < FRESH_START_TS:
            continue
        if not r.get("mapped") or r.get("combo") or not r.get("price") or not r.get("ticker"):
            continue
        if not r.get("startTs") or r["firstTs"] >= r["startTs"]:
            continue
        key = (r["ticker"], r["side"], pt_day(r["firstTs"]))
        if key in seen:
            continue
        seen.add(key)
        ok, price, _ = fill_for(r)
        if not ok:
            continue
        picks += 1
        if r.get("result") in ("W", "L"):
            n += 1; w += r["result"] == "W"
            pnl += trade_pnl(price, r["result"] == "W")[3]
        else:
            open_n += 1
    return {"picks": picks, "settled": n, "w": w, "l": n - w, "open": open_n, "pnl": round(pnl, 2),
            "perPick": round(pnl / n, 3) if n else None}


def feed_check(feed, trades, rows, fill_for, audit, now):
    fills = [t for t in trades if t.get("feed") == feed and t.get("filled")]
    settled = [t for t in fills if t.get("result") in ("W", "L")]
    n = len(settled)
    w = sum(1 for t in settled if t["result"] == "W")
    pnl = round(sum(t.get("pnl") or 0 for t in settled), 2)
    base = plain_baseline(rows, feed, fill_for)
    au = audit[feed]
    checks = [
        {"id": "settled", "name": f"{MIN_SETTLED}+ settled picks", "ok": n >= MIN_SETTLED, "value": f"{n} of {MIN_SETTLED} settled ({w}–{n - w})"},
        {"id": "profit", "name": "Up after fees", "ok": n > 0 and pnl > 0, "value": f"{'+' if pnl >= 0 else '-'}${abs(pnl):.2f} on {n} settled at ${PAPER_STAKE:.0f}"},
        {"id": "beats", "name": "Beats the scanner's plain picks (same window)", "ok": bool(n > 0 and base["settled"] > 0 and pnl > base["pnl"]),
         "value": (f"learner {'+' if pnl >= 0 else '-'}${abs(pnl):.2f} ({n}) vs plain {'+' if base['pnl'] >= 0 else '-'}${abs(base['pnl']):.2f} "
                   f"({base['settled']} settled of {base['picks']} picks)")},
        {"id": "rules", "name": "No both-sides or duplicate entries", "ok": au["new"] == 0,
         "value": f"{au['new']} since the safety rules" + (f" · {au['legacy']} legacy {'entry' if au['legacy'] == 1 else 'entries'} flagged (before the rules)" if au["legacy"] else "")},
    ]
    km = None
    if feed == POLY_FEED:
        tr = [t for t in trades if t.get("feed") == feed]
        yes_tr = sum(1 for t in tr if t.get("kalshi_match") == "yes")
        picks = [r for r in rows if r.get("feed") == feed and not r.get("backfilled") and (r.get("firstTs") or 0) >= FRESH_START_TS]
        checked = [r for r in picks if r.get("kalshi_match") in ("yes", "no") and r.get("kalshi_match_checked", True)]
        yes_all = sum(1 for r in checked if r["kalshi_match"] == "yes")
        share = (yes_tr / len(tr)) if tr else None
        km = {"tradedPicks": len(tr), "tradedWithMatch": yes_tr, "tradedShare": round(share, 3) if share is not None else None,
              "allPicks": len(picks), "checked": len(checked), "withMatch": yes_all,
              "allShare": round(yes_all / len(checked), 3) if checked else None, "unchecked": len(picks) - len(checked)}
        checks.append({"id": "kalshi", "name": f"Picks it trades have a matching Kalshi market ({MIN_MATCH_SHARE:.0%}+)",
                       "ok": bool(share is not None and len(tr) >= MIN_MATCH_TRADES and share >= MIN_MATCH_SHARE),
                       "value": (f"{yes_tr} of {len(tr)} paper trades ({share:.0%})" + ("" if len(tr) >= MIN_MATCH_TRADES else f", needs {MIN_MATCH_TRADES}+ to judge") if tr else "no paper trades yet")
                                + (f" · all scanner picks: {yes_all} of {len(checked)} ({yes_all / len(checked):.0%})" if checked else "")})
    passed = sum(1 for c in checks if c["ok"])
    if passed == len(checks):
        status = READY
    elif au["new"] == 0 and pnl > 0 and n >= CLOSE_MIN_SETTLED:
        status = "Close"
    else:
        status = "Not ready"
    return {"feed": feed, "label": FEED_LABEL[feed], "status": status, "passed": passed, "total": len(checks), "checks": checks,
            "settled": n, "w": w, "l": n - w, "pnl": pnl, "baseline": base,
            "safety": {"new": au["new"], "legacy": au["legacy"], "items": au["items"][:10]}, "kalshiMatch": km,
            "next": ("All checks pass. Live stays locked until Noel says yes." if status == READY else
                     "Still learning on paper: " + "; ".join(c["name"] for c in checks if not c["ok"]))}


def build(trades, rows, now, fill_for):
    audit = safety_audit([t for t in trades if (t.get("ts") or 0) >= FRESH_START_TS], SAFETY_START_TS)
    return {"updatedPt": pt_str(now), "updatedTs": now, "safetyRulesSince": pt_str(SAFETY_START_TS),
            "note": "Paper only. 'Ready' only means every check passes and Noel should be asked; nothing ever turns live by itself.",
            "feeds": {f: feed_check(f, trades, rows, fill_for, audit, now) for f in FEEDS}}
