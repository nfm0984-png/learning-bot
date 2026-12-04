"""Collector + Pick Trading paper book (runs ~every 10 minutes).

Reads only the scanners' published public files and public Kalshi prices.
No Kalshi key. No order placement. Paper only.
"""
from __future__ import annotations

from lib import (RAW_PRECISION, RAW_WHALE, SLIP_LIMIT, PAPER_STAKE, TRIAL_HOURS, load_picks, save_picks,
                 load_json, save_json, path, http_json, fetch_markets, side_ask, now_ts, pt_str, pt_day,
                 contracts_for, kalshi_fee, DEFAULT_PARAMS)
from feeds import whale_row, precision_slate_row, precision_rec_row
import learn


def main():
    now = now_ts()
    picks = load_picks()
    st = load_json(path("status.json"), {})
    errors = []
    feeds = {}
    for name, url in (("whale_hist", RAW_WHALE + "/scanner/capper_history.json"),
                      ("whale_slate", RAW_WHALE + "/public_slate.json"),
                      ("prec_slate", RAW_PRECISION + "/public_slate.json"),
                      ("prec_rec", RAW_PRECISION + "/data/precision_record.json")):
        try:
            feeds[name] = http_json(url, timeout=120)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e}")
    if "whale_hist" not in feeds and "prec_slate" not in feeds:
        st["collector"] = {"lastRun": pt_str(now), "ts": now, "ok": False, "errors": errors,
                           "note": "Both feeds unreadable, so no paper trades this run (fails safe)."}
        save_json(path("status.json"), st)
        print("collector: feeds unreadable", errors)
        return
    new_ids = []
    # ---- Polymarket Scanner feed
    for pid, p in ((feeds.get("whale_hist") or {}).get("picks") or {}).items():
        rid = "pm|" + pid
        if rid not in picks:
            row = whale_row(p, now, False)
            if row:
                picks[rid] = row; new_ids.append(rid)
            continue
        old = picks[rid]
        if p.get("result") in ("W", "L") and old.get("resSrc") != "kalshi" and not old.get("result"):
            old["result"], old["resSrc"], old["settledTs"] = p["result"], "scanner", p.get("graded") or now
        nr = whale_row(p, old["firstTs"], old.get("backfilled", False))
        if nr and nr["nb"] > old["nb"]:
            old["backers"], old["nb"], old["golden"] = nr["backers"], nr["nb"], nr["golden"]
            if old["golden"]:
                old["verdict"] = "GOLDEN"
    wkeys = {(p.get("ticker"), (p.get("yesNo") or "").upper()) for p in (feeds.get("whale_slate") or {}).get("picks") or []}
    for r in picks.values():
        if r["src"] == "polymarket_scanner" and r.get("mapped") and (r["ticker"], r["side"]) in wkeys:
            r["onSlate"] = True
    # ---- Kalshi Scanner feed
    known = {(r["ticker"], r["side"]) for r in picks.values() if r["src"] == "kalshi_scanner"}
    for p in (feeds.get("prec_slate") or {}).get("picks") or []:
        row = precision_slate_row(p, now, False)
        if row and (row["ticker"], row["side"]) not in known:
            picks[row["id"]] = row; new_ids.append(row["id"]); known.add((row["ticker"], row["side"]))
    for k, r in ((feeds.get("prec_rec") or {}).get("picks") or {}).items():
        row = precision_rec_row(k, r, False)
        if row and row["id"] in picks and row.get("result") and not picks[row["id"]].get("result"):
            o = picks[row["id"]]; o["result"], o["resSrc"], o["settledTs"] = row["result"], "scanner", row["settledTs"]
    # ---- live asks: every new mapped pick (signal-time ask), and the price at game start
    want = {picks[i]["ticker"] for i in new_ids if picks[i].get("mapped") and (picks[i].get("startTs") or 0) > now}
    closers = [r for r in picks.values() if r.get("mapped") and not r.get("backfilled") and r.get("closeAsk") is None
               and r.get("startTs") and now - 900 <= r["startTs"] <= now + 600]
    want |= {r["ticker"] for r in closers}
    mk = fetch_markets(want) if want else {}
    for i in new_ids:
        r = picks[i]
        if r.get("mapped") and r["ticker"] in mk:
            r["ask"] = side_ask(mk[r["ticker"]], r["side"]); r["askTs"] = now
    for r in closers:
        if r["ticker"] in mk:
            r["closeAsk"] = side_ask(mk[r["ticker"]], r["side"])
    # ---- trial clock
    trial = load_json(path("trial.json"), None)
    if trial is None:
        trial = {"startTs": now, "startPt": pt_str(now), "hours": TRIAL_HOURS,
                 "note": "Starts at the first collector run with the paper book live and no trading key on the bot."}
        save_json(path("trial.json"), trial)
    # ---- Pick Trading paper book
    cfg = load_json(path("strategy_config.json"), {"version": 1, "params": DEFAULT_PARAMS})
    params = {**DEFAULT_PARAMS, **cfg["params"]}
    paper = load_json(path("paper.json"), {"trades": []})
    keys = {t["key"] for t in paper["trades"]}
    cand = [picks[i] for i in new_ids if picks[i].get("mapped") and (picks[i].get("startTs") or 0) > now]
    n_fill = n_miss = 0
    if cand:
        medians = load_json(path("wallet_medians.json"), {})
        _, feats, book = learn.build_features(picks, medians)
        for r in sorted(cand, key=lambda x: x["id"]):
            f = feats[r["id"]]
            if not learn.eligible(r, f, params):
                continue
            key = f"{r['ticker']}|{r['side']}|{pt_day(now)}"
            if key in keys:
                for t in paper["trades"]:
                    if t["key"] == key and r["src"] not in t["srcs"]:
                        t["srcs"].append(r["src"]); t["pickIds"].append(r["id"])
                continue
            ask = r.get("ask")
            limit = round(min(r["price"] + SLIP_LIMIT, r.get("maxPay") or 1), 4)
            filled = ask is not None and ask <= limit + 1e-9
            top = [b[1] or b[0][:8] for b in (r.get("backers") or [])[:3]]
            if r["src"] == "kalshi_scanner" and not top:
                top = [b[1] or b[0][:8] for b in next((x.get("backers") for x in picks.values() if x["src"] == "polymarket_scanner" and x.get("ticker") == r["ticker"] and x.get("side") == r["side"] and x.get("backers")), [])[:3]]
            why = []
            why.append(f"{'Kalshi Scanner ' + r['verdict'] if r['src'] == 'kalshi_scanner' else 'Polymarket Scanner ' + r['verdict'].title()}")
            why.append(f"{r.get('nb') or f['nbk']} backer(s)")
            if f.get("cap") is not None:
                why.append(f"best capper score {f['cap']*100:+.1f}% (n={f['capN']})")
            if f.get("copy"):
                why.append("copy-list backer")
            if f.get("hot"):
                why.append(f"{f['hot']} hot backer(s)")
            if f.get("ratio"):
                why.append(f"stake {f['ratio']:.1f}× usual")
            t = {"key": key, "ticker": r["ticker"], "side": r["side"], "srcs": [r["src"]], "pickIds": [r["id"]],
                 "version": cfg.get("version", 1), "ts": now, "tsPt": pt_str(now), "startTs": r.get("startTs"),
                 "game": r.get("q"), "label": r.get("label"), "league": r.get("league"), "kind": r.get("kind"),
                 "verdict": r.get("verdict"), "cappers": top, "why": "; ".join(why), "signalPrice": r["price"],
                 "maxPay": r.get("maxPay"), "limit": limit, "ask": ask, "filled": filled, "result": None, "pnl": None}
            if filled:
                c = contracts_for(ask)
                t.update(fillPrice=ask, contracts=c, fee=kalshi_fee(c, ask), cost=round(c * ask, 2),
                         slip=round(ask - r["price"], 4))
                n_fill += 1
            else:
                t.update(missReason="no live ask" if ask is None else f"ask {ask*100:.0f}¢ over limit {limit*100:.0f}¢")
                n_miss += 1
            paper["trades"].append(t); keys.add(key)
    paper["stake"] = PAPER_STAKE
    save_json(path("paper.json"), paper)
    save_picks(picks)
    st["collector"] = {"lastRun": pt_str(now), "ts": now, "ok": not errors, "errors": errors, "newPicks": len(new_ids),
                       "asksFetched": len(mk), "paperFills": n_fill, "paperMisses": n_miss}
    save_json(path("status.json"), st)
    print(f"collector: {len(new_ids)} new picks, {len(mk)} asks, {n_fill} fills, {n_miss} misses, errors={errors}")


if __name__ == "__main__":
    main()
