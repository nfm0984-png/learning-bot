"""Synthetic end-to-end test of the per-feed strategy pools (run: python3 tests/test_strategies.py)."""
import json, os, random, shutil, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import lib

T0 = lib.FRESH_START_TS


def make_rows(n, seed, edge=True):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        feed = lib.KALSHI_FEED if i % 2 == 0 else lib.POLY_FEED
        ts = T0 + 600 + i * (36 * 3600 // n)
        price = round(rng.uniform(0.35, 0.75), 2)
        side = rng.choice(["YES", "NO"])
        nb = rng.choice([1, 2, 3])
        # hidden edge: NO side with 2+ backers/agree wins far more often than its price implies
        p_win = price + (0.30 if (edge and side == "NO" and nb >= 2) else -0.04)
        won = rng.random() < p_win
        r = {"id": f"{feed[:2]}|{i}", "feed": feed, "src": feed, "firstTs": ts, "price": price, "maxPay": round(price + 0.05, 2),
             "ask": None if feed == lib.POLY_FEED else price, "side": side, "ticker": f"KXT{i % 40}-{i}", "mapped": True, "combo": False,
             "kind": rng.choice(["moneyline", "spread", "total"]), "league": rng.choice(["NBA", "NHL", "ATP"]), "nb": nb,
             "tab": "feed", "onSlate": rng.random() < 0.5, "startTs": ts + rng.choice([3, 8, 20]) * 3600,
             "golden": rng.random() < 0.7, "verdict": "GOOD" if feed == lib.KALSHI_FEED else "GOLDEN", "backfilled": False,
             "backers": [] if feed == lib.KALSHI_FEED else [["0xw%d" % k, "w%d" % k, 2000 * (k + 1), price - 0.02, 100, False] for k in range(nb)],
             "result": "W" if won else "L", "settledTs": ts + 4 * 3600, "label": "x", "q": "q"}
        rows.append(r)
    return rows


def run(rows, hours, tmp):
    import learn, strategies, build_site
    lib.DATA = tmp
    import importlib
    out = []
    for h in range(hours):
        now = T0 + 2 * 3600 + h * 1800
        vis = []
        for r in rows:
            if r["firstTs"] > now:
                continue
            r = dict(r)
            if r["settledTs"] > now:
                r["result"] = None; r["settledTs"] = None
            vis.append(r)
        with open(os.path.join(tmp, "picks.jsonl"), "w") as f:
            for r in vis:
                f.write(json.dumps(r) + "\n")
        learn.main(now)
        out.append(now)
    return out


def main():
    import io, contextlib
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp), exist_ok=True)
    rows = make_rows(600, 1)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        times = run(rows, 68, tmp)
    st = json.load(open(os.path.join(tmp, "strategies.json")))
    cfg = json.load(open(os.path.join(tmp, "strategy_config.json")))
    log = json.load(open(os.path.join(tmp, "learning_log.json")))
    keys = {f: set(lib.FEED_DEFAULTS[f]) for f in lib.FEEDS}
    promos = {}
    for f in lib.FEEDS:
        ps = st["feeds"][f]
        # 1) no cross-feed rules, ever
        other = set(lib.FEED_DEFAULTS[[x for x in lib.FEEDS if x != f][0]]) - keys[f]
        for m in ps["pool"] + ps["retired"]:
            assert set(m["params"]) <= keys[f], (f, m["id"], set(m["params"]) - keys[f])
            assert not (set(m["params"]) & other)
        # 2) pool cap and one champion
        ch = [m for m in ps["pool"] if m["role"] == "champion"]
        assert len(ch) == 1
        assert sum(1 for m in ps["pool"] if m["role"] != "champion") <= strategies_cap(), f
        # 3) champion in pool == live settings
        assert ch[0]["params"] == lib.FEED_DEFAULTS[f] | {k: v for k, v in cfg["feeds"][f]["params"].items()}, f
        promos[f] = [h for h in ps["history"] if h["kind"] == "promoted"]
        # 4) every promotion: 3h+ in pool, 15+ trades, 5+ unseen, version history written
        for v in log["feeds"][f]["versions"][1:]:
            o, va = v["metrics"]["overall"], v["metrics"]["val"]
            assert o["trade_count"] >= 15 and va["trade_count"] >= 5, v
            assert va["net_pnl"] >= 0, v
        # 5) ids unique
        ids = [m["id"] for m in ps["pool"]] + [m["id"] for m in ps["retired"]]
        assert len(ids) == len(set(ids))
    # 6) learning improved something: at least one feed promoted, something was retired
    print("promotions:", {f: len(p) for f, p in promos.items()})
    print("retired:", {f: len(st["feeds"][f]["retired"]) for f in lib.FEEDS})
    assert any(promos.values()), "expected a promotion given the planted edge"
    assert any(st["feeds"][f]["retired"] for f in lib.FEEDS), "expected a retirement"
    # 7) small samples can't win: only 10 settled trades -> no promotion
    tmp2 = tempfile.mkdtemp()
    small = make_rows(40, 2)
    with contextlib.redirect_stdout(io.StringIO()):
        run(small, 16, tmp2)
    st2 = json.load(open(os.path.join(tmp2, "strategies.json")))
    for f in lib.FEEDS:
        assert not [h for h in st2["feeds"][f]["history"] if h["kind"] == "promoted"], f
    # 8) site payload builds
    import strategies
    for f in lib.FEEDS:
        v = strategies.public_view(f, st["feeds"][f], cfg["feeds"][f])
        assert v["champion"] and "0x" not in json.dumps(v)
    print("ALL OK")


def strategies_cap():
    import strategies
    return strategies.POOL_CAP + 1  # a demoted champion can briefly exceed the cap by one


if __name__ == "__main__":
    main()
