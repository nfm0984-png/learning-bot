"""Top up the backfill with remote commits newer than the box's local clones
(read-only: GitHub API commit list + raw file reads at those SHAs)."""
import json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lib import load_picks, save_picks, http_json, path, load_json, save_json  # noqa: E402
from feeds import whale_row, precision_rec_row, precision_slate_row  # noqa: E402


def remote_commits(repo, f, since_iso):
    out = subprocess.run(["gh", "api", "--paginate", f"repos/nfm0984-png/{repo}/commits?path={f}&since={since_iso}&per_page=100",
                          "--jq", ".[] | .sha + \" \" + .commit.committer.date"], capture_output=True, text=True, check=True).stdout
    from datetime import datetime
    rows = []
    for l in out.strip().splitlines():
        sha, d = l.split()
        rows.append((sha, int(datetime.fromisoformat(d.replace("Z", "+00:00")).timestamp())))
    return sorted(rows, key=lambda x: x[1])


def main():
    picks = load_picks(); before = len(picks)
    since = sys.argv[1]
    cs = remote_commits("whale-scanner-kexg2auz", "scanner/capper_history.json", since)
    sel, last = [], 0
    for h, t in cs:
        if t - last >= 3600:
            sel.append((h, t)); last = t
    if cs and sel[-1] != cs[-1]:
        sel.append(cs[-1])
    print("whale remote commits", len(cs), "sampled", len(sel))
    for h, t in sel:
        d = http_json(f"https://raw.githubusercontent.com/nfm0984-png/whale-scanner-kexg2auz/{h}/scanner/capper_history.json", timeout=120)
        for pid, p in (d.get("picks") or {}).items():
            rid = "pm|" + pid
            if rid not in picks:
                row = whale_row(p, t, True)
                if row:
                    picks[rid] = row
            else:
                old = picks[rid]
                if p.get("result") in ("W", "L") and not old.get("result"):
                    old["result"] = p["result"]; old["resSrc"] = "scanner"; old["settledTs"] = p.get("graded")
                nr = whale_row(p, old["firstTs"], True)
                if nr and nr["nb"] >= old["nb"]:
                    old["backers"], old["nb"], old["golden"] = nr["backers"], nr["nb"], nr["golden"]
                    if old["golden"]:
                        old["verdict"] = "GOLDEN"
    for f in ("public_slate.json", "data/precision_record.json"):
        for h, t in remote_commits("precision-scanner", f, since):
            d = http_json(f"https://raw.githubusercontent.com/nfm0984-png/precision-scanner/{h}/{f}")
            if f == "public_slate.json":
                for p in d.get("picks") or []:
                    row = precision_slate_row(p, int(d.get("ts") or t), True)
                    if row and row["id"] not in picks:
                        picks[row["id"]] = row
            else:
                for k, r in (d.get("picks") or {}).items():
                    row = precision_rec_row(k, r, True)
                    if row and row["id"] not in picks:
                        picks[row["id"]] = row
                    elif row and row.get("result"):
                        o = picks[row["id"]]
                        o["result"], o["resSrc"], o["settledTs"] = row["result"], "scanner", row["settledTs"]
    for h, t in remote_commits("whale-scanner-kexg2auz", "public_slate.json", since):
        d = http_json(f"https://raw.githubusercontent.com/nfm0984-png/whale-scanner-kexg2auz/{h}/public_slate.json")
        keys = {(p.get("ticker"), (p.get("yesNo") or "").upper()) for p in d.get("picks") or []}
        for r in picks.values():
            if r["src"] == "polymarket_scanner" and r.get("mapped") and (r["ticker"], r["side"]) in keys:
                r["onSlate"] = True
    save_picks(picks)
    m = load_json(path("seed_meta.json"), {})
    m["remoteTopUp"] = len(picks) - before
    m["rows"] = len(picks)
    m["kalshiScanner"] = sum(1 for r in picks.values() if r["src"] == "kalshi_scanner")
    m["polymarketScanner"] = sum(1 for r in picks.values() if r["src"] == "polymarket_scanner")
    m["polyMapped"] = sum(1 for r in picks.values() if r["src"] == "polymarket_scanner" and r["mapped"])
    m["polyUnmapped"] = m["polymarketScanner"] - m["polyMapped"]
    m["settled"] = sum(1 for r in picks.values() if r.get("result"))
    save_json(path("seed_meta.json"), m)
    print(json.dumps(m))


if __name__ == "__main__":
    main()
