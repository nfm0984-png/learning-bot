"""One-off backfill from the scanners' git history (read-only git show).

Rows are marked backfilled=True; their fills are estimated and they never
count toward the trial's fill-quality pass mark.
"""
import json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lib import load_picks, save_picks, save_json, path, now_ts, pt_str  # noqa: E402
from feeds import whale_row, precision_rec_row, precision_slate_row  # noqa: E402

PREC = "/workspace/precision-scanner"
WHALE = "/workspace/whale-site"


def commits(repo, f):
    out = subprocess.run(["git", "-C", repo, "log", "--format=%H %ct", "--", f], capture_output=True, text=True, check=True).stdout
    rows = [l.split() for l in out.strip().splitlines()]
    return [(h, int(t)) for h, t in reversed(rows)]  # oldest first


def show(repo, h, f):
    r = subprocess.run(["git", "-C", repo, "show", f"{h}:{f}"], capture_output=True)
    if r.returncode:
        return None
    try:
        return json.loads(r.stdout)
    except Exception:
        return None


def sample(cs, gap):
    out, last = [], -1e18
    for h, t in cs:
        if t - last >= gap:
            out.append((h, t)); last = t
    if cs and out[-1] != cs[-1]:
        out.append(cs[-1])
    return out


def main():
    picks = load_picks()
    before = len(picks)
    # ---- Kalshi Scanner: precision_record history + public_slate history
    prec = {}
    for h, t in commits(PREC, "data/precision_record.json"):
        d = show(PREC, h, "data/precision_record.json") or {}
        for k, r in (d.get("picks") or {}).items():
            row = precision_rec_row(k, r, True)
            if row:
                old = prec.get(row["id"])
                if old is None:
                    prec[row["id"]] = row
                else:  # keep first-seen price, update result
                    for f in ("result", "resSrc", "settledTs"):
                        if row.get(f):
                            old[f] = row[f]
    slate_max = {}
    for h, t in commits(PREC, "public_slate.json"):
        d = show(PREC, h, "public_slate.json") or {}
        for p in d.get("picks") or []:
            row = precision_slate_row(p, int(d.get("ts") or t), True)
            if not row:
                continue
            key = (row["ticker"], row["side"])
            slate_max.setdefault(key, p.get("maxPay"))
            if row["id"] not in prec:
                prec[row["id"]] = row
    for r in prec.values():
        mp = slate_max.get((r["ticker"], r["side"]))
        if mp:
            r["maxPay"] = mp
    # ---- Polymarket Scanner: capper_history snapshots, every ~2h
    whale = {}
    cs = sample(commits(WHALE, "scanner/capper_history.json"), 2 * 3600)
    print("whale snapshots", len(cs))
    for i, (h, t) in enumerate(cs):
        d = show(WHALE, h, "scanner/capper_history.json") or {}
        for pid, p in (d.get("picks") or {}).items():
            rid = "pm|" + pid
            if rid not in whale:
                seen = t
                st = p.get("startTs")
                if i == 0 and st:
                    seen = min(t, st - 3600)
                row = whale_row(p, seen, True)
                if row:
                    whale[rid] = row
            else:
                old = whale[rid]
                if p.get("result") in ("W", "L") and not old.get("result"):
                    old["result"] = p["result"]; old["resSrc"] = "scanner"; old["settledTs"] = p.get("graded")
                if not old.get("startTs") and p.get("startTs"):
                    old["startTs"] = p["startTs"]
                # backers keep growing: refresh list (first-seen price is kept)
                nr = whale_row(p, old["firstTs"], True)
                if nr and nr["nb"] >= old["nb"]:
                    old["backers"], old["nb"], old["golden"] = nr["backers"], nr["nb"], nr["golden"]
                    if old["golden"]:
                        old["verdict"] = "GOLDEN"
                if not old.get("mapped") and nr and nr["mapped"]:
                    for f in ("ticker", "side", "mapped", "kind", "combo", "price", "maxPay", "label"):
                        old[f] = nr[f]
        if i % 20 == 0:
            print(i, len(whale), flush=True)
    # ---- whale public_slate history: onSlate flag
    slate = {}
    for h, t in commits(WHALE, "public_slate.json"):
        d = show(WHALE, h, "public_slate.json") or {}
        for p in d.get("picks") or []:
            k = (p.get("ticker"), (p.get("yesNo") or "").upper())
            slate[k] = max(slate.get(k, 0), int(p.get("n") or 0))
    for r in whale.values():
        if r["mapped"] and (r["ticker"], r["side"]) in slate:
            r["onSlate"] = True
    for rid, r in list(prec.items()) + list(whale.items()):
        if rid not in picks:
            picks[rid] = r
    save_picks(picks)
    n = len(picks) - before
    meta = {"seededAt": pt_str(now_ts()), "seededTs": now_ts(), "rows": n,
            "kalshiScanner": len(prec), "polymarketScanner": len(whale),
            "polyMapped": sum(1 for r in whale.values() if r["mapped"]),
            "polyUnmapped": sum(1 for r in whale.values() if not r["mapped"]),
            "settled": sum(1 for r in picks.values() if r.get("result")),
            "whaleSnapshots": len(cs)}
    save_json(path("seed_meta.json"), meta)
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
