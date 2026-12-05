"""Collector + Pick Trading paper book (runs ~every 10 minutes).

Reads only the scanners' published public files and public Kalshi prices.
No Kalshi key. No order placement. Paper only.
"""
from __future__ import annotations

import re
from lib import (FRESH_START_TS, FRESH_START_PT, RAW_PRECISION, RAW_WHALE, SLIP_LIMIT, PAPER_STAKE, TRIAL_HOURS, load_picks, save_picks,
                 load_json, save_json, path, http_json, fetch_markets, side_ask, now_ts, pt_str, pt_day,
                 contracts_for, kalshi_fee, load_feed_cfgs, load_paper, FEED_DEFAULTS, FEEDS, FEED_LABEL, KALSHI_FEED, POLY_FEED,
                 PositionBook, flag_legacy, SAFETY_START_TS)
import kalshi_match
from feeds import whale_row, precision_slate_row, precision_rec_row
import learn

SCREEN_KEEP = 2000  # newest pre-screening entries kept per feed (totals are never trimmed)


def fresh_reset(picks):
    """Fresh start (Dec 4, 8:15 AM PT): drop every pick first seen before it (seed + old collects).
    Their ids / Kalshi ticker+side keys go on an exclusion list so they are never re-collected
    as if new. The dropped rows live only in the encrypted backup/2026-12-04/."""
    pre = load_json(path("pre_reset_keys.json"), None)
    old = [k for k, r in picks.items() if r.get("backfilled") or (r.get("firstTs") or 0) < FRESH_START_TS]
    if pre is None:
        pre = {"fresh_start_ts": FRESH_START_TS, "fresh_start_pt": FRESH_START_PT,
               "note": "Exclusion list only (ids of picks first seen before the fresh start). No results or scores.",
               "ids": [], "kalshiKeys": []}
    ids, kk = set(pre["ids"]), set(pre["kalshiKeys"])
    for k in old:
        r = picks.pop(k)
        ids.add(k)
        if r.get("feed") == KALSHI_FEED and r.get("ticker"):
            kk.add(f"{r['ticker']}|{r.get('side')}")
    pre["ids"], pre["kalshiKeys"] = sorted(ids), sorted(kk)
    if old or not __import__("os").path.exists(path("pre_reset_keys.json")):
        save_json(path("pre_reset_keys.json"), pre, indent=None)
    return ids, kk


def reason_key(reason):
    return re.sub(r"\d+(?:\.\d+)?", "#", reason or "")


def log_screen(screen_log, r, passed, reason, now, extra=None):
    f = screen_log["feeds"].setdefault(r["feed"], {"screened": 0, "passed": 0, "skipped": 0, "reasons": {}, "entries": []})
    f["screened"] += 1
    f["passed" if passed else "skipped"] += 1
    if not passed:
        k = reason_key(reason)
        f["reasons"][k] = f["reasons"].get(k, 0) + 1
    e = {"id": r["id"], "ts": now, "tsPt": pt_str(now), "label": r.get("label"), "game": r.get("q"), "league": r.get("league"),
         "kind": r.get("kind"), "verdict": r.get("verdict"), "price": r.get("price"), "nb": r.get("nb"),
         "pass": passed, "reason": reason}
    if extra:
        e.update(extra)
    f["entries"].append(e)
    f["entries"] = f["entries"][-SCREEN_KEEP:]


PERMANENT_NO = ("Kalshi does not list", "market type Kalshi does not list", "Kalshi has no ")
RECHECK_SECS = 3000       # a 'no' is looked at again about hourly while the game has not started
RECHECK_WINDOW = 48 * 3600


def update_kalshi_matches(picks, now):
    """Polymarket Scanner picks: is there a Kalshi market for the same game and side? Tag each pick
    kalshi_match yes/no (+ ticker/side/reason). Public Kalshi data only, no key. Never raises."""
    cache = {}

    def get_series(s):
        if s not in cache:
            cache[s] = kalshi_match.fetch_series(s)
        return cache[s]

    n_new = n_yes = 0
    try:
        for r in picks.values():
            if r.get("feed") != POLY_FEED or r.get("backfilled") or (r.get("firstTs") or 0) < FRESH_START_TS:
                continue
            if r.get("mapped") and r.get("ticker"):
                if r.get("kalshi_match") != "yes":
                    r.update(kalshi_match="yes", kalshi_match_ticker=r["ticker"], kalshi_match_side=r["side"],
                             kalshi_match_reason="the Polymarket Scanner already mapped it to this Kalshi market",
                             kalshi_match_src="scanner mapping (public Kalshi market)", kalshi_match_ts=now)
                    n_new += 1; n_yes += 1
                continue
            prev = r.get("kalshi_match")
            if prev == "yes":
                continue
            if prev == "no":
                reason = r.get("kalshi_match_reason") or ""
                st = r.get("startTs") or 0
                if reason.startswith("no league/game detail"):
                    recheck = bool(r.get("slug"))  # the game slug showed up later: look again
                else:
                    recheck = (not reason.startswith(PERMANENT_NO) and now - (r.get("kalshi_match_ts") or 0) >= RECHECK_SECS
                               and not (st and st <= now) and now - (r.get("firstTs") or now) <= RECHECK_WINDOW)
                if not recheck:
                    continue
            m = kalshi_match.match_pick(r, get_series)
            r.update(kalshi_match=m["match"], kalshi_match_ticker=m["ticker"], kalshi_match_side=m["side"],
                     kalshi_match_reason=m["reason"], kalshi_match_src=m["src"], kalshi_match_ts=now,
                     kalshi_match_checked=not m["reason"].startswith("no league/game detail"))
            n_new += prev is None; n_yes += m["match"] == "yes"
    except Exception as e:  # noqa: BLE001  (never let the match lookup stop the collector)
        print("kalshi match lookup error:", e)
    return n_new, n_yes


def main():
    now = now_ts()
    picks = load_picks()
    pre_ids, pre_kalshi = fresh_reset(picks)
    screen_log = load_json(path("screen_log.json"), None)
    if not screen_log or screen_log.get("fresh_start_ts") != FRESH_START_TS:
        screen_log = {"fresh_start_ts": FRESH_START_TS, "fresh_start_pt": FRESH_START_PT, "feeds": {}}
    for fd in FEEDS:
        screen_log["feeds"].setdefault(fd, {"screened": 0, "passed": 0, "skipped": 0, "reasons": {}, "entries": []})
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
        if rid in pre_ids:
            continue  # first seen before the fresh start
        if rid not in picks:
            row = whale_row(p, now, False)
            if row:
                picks[rid] = row; new_ids.append(rid)
            continue
        old = picks[rid]
        if p.get("slug") and not old.get("slug"):
            old["slug"] = p["slug"]
        if p.get("side") and not old.get("pmSide"):
            old["pmSide"] = p["side"]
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
    known |= {tuple(k.split("|", 1)) for k in pre_kalshi}
    # Kalshi Scanner picks the scanner itself first showed before 8:15 AM PT are not new
    for r in ((feeds.get("prec_rec") or {}).get("picks") or {}).values():
        if r.get("ticker") and (r.get("firstTs") or 0) and r["firstTs"] < FRESH_START_TS:
            known.add((r["ticker"], (r.get("side") or "").upper()))
    for p in (feeds.get("prec_slate") or {}).get("picks") or []:
        row = precision_slate_row(p, now, False)
        if row and (row["ticker"], row["side"]) not in known:
            picks[row["id"]] = row; new_ids.append(row["id"]); known.add((row["ticker"], row["side"]))
    for k, r in ((feeds.get("prec_rec") or {}).get("picks") or {}).items():
        row = precision_rec_row(k, r, False)
        if row and row["id"] in picks and row.get("nb") and not picks[row["id"]].get("nb"):
            picks[row["id"]]["nb"] = row["nb"]  # Kalshi Scanner's own agree count (same feed)
        if row and row["id"] in picks and row.get("result") and not picks[row["id"]].get("result"):
            o = picks[row["id"]]; o["result"], o["resSrc"], o["settledTs"] = row["result"], "scanner", row["settledTs"]
    # ---- Polymarket picks: matching Kalshi market (same game and side)?
    km_new, km_yes = update_kalshi_matches(picks, now)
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
    if trial is None or trial.get("startTs") != FRESH_START_TS:
        trial = {"startTs": FRESH_START_TS, "startPt": FRESH_START_PT, "hours": TRIAL_HOURS, "freshStart": True,
                 "note": "Trial clock restarted at the fresh start (Dec 4, 2026, 8:15 AM PT). Same pass marks. Paper only, no Kalshi key."}
        save_json(path("trial.json"), trial)
    if trial is None:
        trial = {"startTs": now, "startPt": pt_str(now), "hours": TRIAL_HOURS,
                 "note": "Starts at the first collector run with the paper book live and no trading key on the bot."}
        save_json(path("trial.json"), trial)
    # ---- Pick Trading paper book. One paper book, but every trade carries its feed tag and is
    # decided by that feed's own settings. The same ticker+side in both feeds stays two separate trades.
    cfgs = load_feed_cfgs(now)
    paper = load_paper()
    keys = {t["key"] for t in paper["trades"]}
    book = PositionBook.from_trades(paper["trades"])   # filled positions: one per game per feed
    n_fill = n_miss = n_safe = 0
    if new_ids:
        medians = load_json(path("wallet_medians.json"), {})
        _, feats, books, _names = learn.build_features(picks, medians)
        for r in sorted((picks[i] for i in new_ids), key=lambda x: x["id"]):
            feed = r["feed"]
            fcfg = cfgs["feeds"][feed]
            params = {**FEED_DEFAULTS[feed], **{k: v for k, v in fcfg["params"].items() if k in FEED_DEFAULTS[feed]}}
            f = feats.get(r["id"]) or {}
            ok, reason = learn.screen(r, f, params)
            if ok and not ((r.get("startTs") or 0) > now):
                ok, reason = False, "game start unknown or already passed"
            key = f"{feed}|{r.get('ticker')}|{r.get('side')}|{pt_day(now)}"
            if ok and key in keys:
                ok, reason = False, "already traded this ticker+side today"
            if ok:
                why = book.block(feed, r["ticker"], r["side"])
                if why:
                    ok, reason = False, why
                    n_safe += 1
            extra = {"version": fcfg.get("version", 1)}
            if feed == POLY_FEED:
                extra["kalshi_match"] = r.get("kalshi_match")
            if not ok:
                log_screen(screen_log, r, False, reason, now, extra)
                continue
            ask = r.get("ask")
            limit = round(min(r["price"] + SLIP_LIMIT, r.get("maxPay") or 1), 4)
            filled = ask is not None and ask <= limit + 1e-9
            # backer names: own backers, or (Kalshi Scanner picks) identity looked up from Polymarket public data
            top = f.get("backers") or []
            why = [f"{FEED_LABEL[feed]} {r['verdict'].title() if feed == POLY_FEED else r['verdict']}"]
            why.append(f"{r.get('nb') or f['nbk']} backer(s)")
            if f.get("cap") is not None:
                why.append(f"best capper score {f['cap']*100:+.1f}% on the {FEED_LABEL[feed]} board (n={f['capN']})")
            if f.get("copy"):
                why.append("copy-list backer")
            if f.get("hot"):
                why.append(f"{f['hot']} hot backer(s)")
            if f.get("ratio"):
                why.append(f"stake {f['ratio']:.1f}× usual")
            t = {"key": key, "feed": feed, "ticker": r["ticker"], "side": r["side"], "srcs": [feed], "pickIds": [r["id"]],
                 "version": fcfg.get("version", 1), "ts": now, "tsPt": pt_str(now), "startTs": r.get("startTs"),
                 "game": r.get("q"), "label": r.get("label"), "league": r.get("league"), "kind": r.get("kind"),
                 "verdict": r.get("verdict"), "cappers": top, "why": "; ".join(why), "signalPrice": r["price"],
                 "maxPay": r.get("maxPay"), "limit": limit, "ask": ask, "filled": filled, "result": None, "pnl": None}
            if feed == POLY_FEED:
                t.update(kalshi_match=r.get("kalshi_match") or "no", kalshi_match_ticker=r.get("kalshi_match_ticker"))
            if filled:
                c = contracts_for(ask)
                t.update(fillPrice=ask, contracts=c, fee=kalshi_fee(c, ask), cost=round(c * ask, 2),
                         slip=round(ask - r["price"], 4))
                n_fill += 1
                book.add(feed, r["ticker"], r["side"])
            else:
                t.update(missReason="no live ask" if ask is None else f"ask {ask*100:.0f}¢ over limit {limit*100:.0f}¢")
                n_miss += 1
            paper["trades"].append(t); keys.add(key)
            log_screen(screen_log, r, True, "passed", now, {**extra, "filled": filled,
                                                            "fillPrice": t.get("fillPrice"), "missReason": t.get("missReason"), "tradeKey": key})
    # tag every Polymarket paper trade with its Kalshi match, flag legacy rule-breakers (left open as they were)
    for t in paper["trades"]:
        if t["feed"] == POLY_FEED:
            src = next((picks[i] for i in t.get("pickIds") or [] if i in picks), None)
            if src and src.get("kalshi_match"):
                t["kalshi_match"], t["kalshi_match_ticker"] = src["kalshi_match"], src.get("kalshi_match_ticker")
            elif "kalshi_match" not in t:
                t["kalshi_match"] = "yes" if t.get("ticker") else "no"
    flag_legacy(paper["trades"], SAFETY_START_TS)
    paper["safetyRules"] = {"since": pt_str(SAFETY_START_TS), "sinceTs": SAFETY_START_TS,
                            "rules": ["one position per game per feed (moneyline, spread and total of one game count as one game)",
                                      "never YES and NO on the same market or game", "no duplicate of an identical position"],
                            "note": "Trades entered before this moment are left open as they were and flagged (safetyNote)."}
    paper["stake"] = PAPER_STAKE
    save_json(path("paper.json"), paper)
    save_picks(picks)
    screen_log["updatedPt"] = pt_str(now); screen_log["updatedTs"] = now
    save_json(path("screen_log.json"), screen_log, indent=None)
    st["collector"] = {"lastRun": pt_str(now), "ts": now, "ok": not errors, "errors": errors, "newPicks": len(new_ids),
                       "asksFetched": len(mk), "paperFills": n_fill, "paperMisses": n_miss,
                       "safetySkips": n_safe, "kalshiMatchNew": km_new, "kalshiMatchYesNew": km_yes}
    save_json(path("status.json"), st)
    print(f"collector: {len(new_ids)} new picks, {len(mk)} asks, {n_fill} fills, {n_miss} misses, errors={errors}")


if __name__ == "__main__":
    main()
