"""Grader: settle picks and Pick Trading paper trades from public Kalshi results.

Mapped picks settle from Kalshi's public market result. Unmapped Polymarket
picks (training only) settle from the Polymarket Scanner's published grade,
which the collector copies in.
"""
from datetime import datetime
from lib import (load_picks, save_picks, load_json, save_json, path, fetch_markets,
                 market_result, now_ts, pt_str, trade_pnl)


def iso_ts(s):
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except Exception:
        return None


def main():
    now = now_ts()
    picks = load_picks()
    paper = load_json(path("paper.json"), {"trades": []})
    need = set()
    for r in picks.values():
        if r.get("mapped") and r.get("resSrc") != "kalshi" and r.get("startTs") and r["startTs"] < now - 1800:
            need.add(r["ticker"])
    for t in paper["trades"]:
        if t.get("filled") and t.get("result") is None:
            need.add(t["ticker"])
    mk = fetch_markets(need)
    n_p = n_t = 0
    for r in picks.values():
        if r.get("ticker") in mk and r.get("resSrc") != "kalshi":
            res = market_result(mk[r["ticker"]])
            if res:
                r["result"] = "W" if res == r["side"].lower() else "L"
                r["resSrc"] = "kalshi"
                r["settledTs"] = r.get("settledTs") or iso_ts(mk[r["ticker"]].get("close_time") or "") or now
                n_p += 1
    for t in paper["trades"]:
        if t.get("filled") and t.get("result") is None and t["ticker"] in mk:
            res = market_result(mk[t["ticker"]])
            if res:
                won = res == t["side"].lower()
                c, fee, cost, pnl = trade_pnl(t["fillPrice"], won)
                t.update(result="W" if won else "L", pnl=pnl, settledTs=now, settledPt=pt_str(now))
                n_t += 1
    save_picks(picks)
    paper["gradedAt"] = pt_str(now)
    save_json(path("paper.json"), paper)
    st = load_json(path("status.json"), {})
    st["grader"] = {"lastRun": pt_str(now), "ts": now, "picksSettled": n_p, "tradesSettled": n_t, "queried": len(need)}
    save_json(path("status.json"), st)
    print(f"grader: queried {len(need)} tickers, settled {n_p} picks, {n_t} paper trades")


if __name__ == "__main__":
    main()
