"""Tests for the paper safety rules, the Kalshi match tag and the go-live readiness check.
Run: python3 tests/test_safety.py   (no network, no Kalshi key)"""
import json, os, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import lib, kalshi_match as K, readiness, learn, strategies

T0 = lib.FRESH_START_TS


def rt(p):
    with open(p) as f:
        return f.read()


def rj(p):
    return json.loads(rt(p))


VIL_ML = "KXLALIGAGAME-26DEC05VILRSO-VIL"
VIL_TOT = "KXLALIGATOTAL-26DEC05VILRSO-3"


class PositionBookTests(unittest.TestCase):
    def test_game_key_shared_across_markets(self):
        self.assertEqual(lib.game_key(VIL_ML), "26DEC05VILRSO")
        self.assertEqual(lib.game_key(VIL_TOT), lib.game_key(VIL_ML))
        self.assertEqual(lib.game_key("KXNBASPREAD-26DEC04PHIATL-ATL2"), lib.game_key("KXNBAGAME-26DEC04PHIATL-ATL"))

    def test_rules(self):
        b = lib.PositionBook()
        self.assertIsNone(b.block("kalshi_scanner", VIL_ML, "NO"))
        b.add("kalshi_scanner", VIL_ML, "NO")
        self.assertIn("duplicate", b.block("kalshi_scanner", VIL_ML, "NO"))
        self.assertIn("both sides", b.block("kalshi_scanner", VIL_ML, "YES"))
        self.assertIn("one position per game", b.block("kalshi_scanner", VIL_TOT, "YES"))
        self.assertIn("one position per game", b.block("kalshi_scanner", "KXLALIGAGAME-26DEC05VILRSO-RSO", "YES"))
        # another feed and another game are independent
        self.assertIsNone(b.block("polymarket_scanner", VIL_ML, "YES"))
        self.assertIsNone(b.block("kalshi_scanner", "KXNBAGAME-26DEC05BOSDET-BOS", "YES"))

    def test_unfilled_trades_hold_nothing(self):
        trades = [{"feed": "kalshi_scanner", "ticker": VIL_ML, "side": "NO", "filled": False, "ts": 1},
                  {"feed": "kalshi_scanner", "ticker": VIL_TOT, "side": "YES", "filled": True, "ts": 2}]
        b = lib.PositionBook.from_trades(trades)
        self.assertIn("one position per game", b.block("kalshi_scanner", VIL_ML, "YES"))
        self.assertEqual(len(b.pos[("kalshi_scanner", "26DEC05VILRSO")]), 1)


def tr(feed, ticker, side, ts, filled=True, game="Villarreal vs Real Sociedad"):
    return {"key": f"{feed}|{ticker}|{side}|d", "feed": feed, "ticker": ticker, "side": side, "ts": ts, "tsPt": lib.pt_str(ts),
            "filled": filled, "game": game, "result": None, "pnl": None}


class LegacyAuditTests(unittest.TestCase):
    def setUp(self):
        self.since = T0 + 100000
        self.trades = [tr("kalshi_scanner", VIL_ML, "NO", T0 + 100), tr("kalshi_scanner", VIL_ML, "YES", T0 + 200),
                       tr("kalshi_scanner", "KXNBAGAME-26DEC05BOSDET-BOS", "YES", T0 + 300, game="Boston vs Detroit")]

    def test_villarreal_pair_is_flagged_not_changed(self):
        n = lib.flag_legacy(self.trades, self.since)
        self.assertEqual(n, 2)
        self.assertIn("holds both NO", self.trades[0]["safetyNote"])
        self.assertIn("holds both NO", self.trades[1]["safetyNote"])
        self.assertNotIn("safetyNote", self.trades[2])
        self.assertTrue(all(t["filled"] for t in self.trades[:2]))          # still open
        self.assertEqual(lib.flag_legacy(self.trades, self.since), 0)        # idempotent

    def test_audit_counts_legacy_vs_new(self):
        a = lib.safety_audit(self.trades, self.since)
        self.assertEqual((a["kalshi_scanner"]["legacy"], a["kalshi_scanner"]["new"]), (1, 0))
        self.assertEqual(a["kalshi_scanner"]["items"][0]["kind"], "both-sides")
        a = lib.safety_audit(self.trades, T0)   # same trades but after the rules began = new violations
        self.assertEqual((a["kalshi_scanner"]["legacy"], a["kalshi_scanner"]["new"]), (0, 1))
        self.assertEqual(a["polymarket_scanner"]["new"], 0)


def krow(i, ticker, side, price=0.5, result="W", ts=None, feed="kalshi_scanner"):
    ts = ts or T0 + 600 + i * 60
    return {"id": f"k{i}", "feed": feed, "src": feed, "firstTs": ts, "price": price, "maxPay": price + 0.05, "ask": price, "side": side,
            "ticker": ticker, "mapped": True, "combo": False, "kind": "moneyline", "league": "LALIGA", "nb": 1, "tab": "x",
            "onSlate": True, "startTs": ts + 7200, "golden": False, "verdict": "GOOD", "backfilled": False, "backers": [],
            "result": result, "settledTs": ts + 9000, "label": "x", "q": "g"}


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.rows = [krow(1, VIL_ML, "NO"), krow(2, VIL_ML, "YES", result="L"), krow(3, VIL_TOT, "YES", result="L"),
                     krow(4, "KXNBAGAME-26DEC05BOSDET-BOS", "YES")]
        self.feats = {r["id"]: {} for r in self.rows}
        self.p = lib.FEED_DEFAULTS[lib.KALSHI_FEED]
        self.p = {**self.p, "kalshi_verdicts": ["GOOD"]}

    def test_evaluate_skips_conflicting_entries(self):
        out = learn.evaluate(self.rows, self.feats, self.p, T0 + 10 ** 7)
        self.assertEqual(out["overall"]["trade_count"], 2)    # first Villarreal entry + Boston only
        self.assertEqual(out["overall"]["losses"], 0)

    def test_strategy_replay_skips_conflicting_entries(self):
        book = strategies.replay(lib.KALSHI_FEED, self.rows, self.feats, self.p, T0 + 10 ** 7, learn.eligible, learn.fill_for)
        self.assertEqual([t["id"] for t in book], ["k1", "k4"])

    def test_open_entry_still_holds_the_game(self):
        rows = [krow(1, VIL_ML, "NO", result=None), krow(2, VIL_ML, "YES", result="L")]
        feats = {r["id"]: {} for r in rows}
        out = learn.evaluate(rows, feats, self.p, T0 + 10 ** 7)
        self.assertEqual(out["overall"]["trade_count"], 0)


class CollectorSafetyTest(unittest.TestCase):
    """Run the real collector against fixtures: the later conflicting Villarreal entry is skipped and logged."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, "data"))
        self.old_data = lib.DATA
        lib.DATA = os.path.join(self.tmp, "data")
        import collect
        self.collect = collect
        self.clock = [T0 + 3600]
        self.slate = []
        self.asks = {}
        collect.now_ts = lambda: self.clock[0]
        collect.http_json = self._http
        collect.fetch_markets = lambda tks: {t: self.asks[t] for t in tks if t in self.asks}
        collect.kalshi_match.fetch_series = lambda s: []

    def tearDown(self):
        lib.DATA = self.old_data
        shutil.rmtree(self.tmp)

    def _http(self, url, timeout=60, tries=3):
        if "public_slate.json" in url and "precision" in url:
            return {"picks": self.slate}
        if "public_slate.json" in url:
            return {"picks": []}
        if "capper_history" in url:
            return {"picks": {}}
        return {"picks": {}}

    def pick(self, ticker, side, price=0.55):
        return {"ticker": ticker, "yesNo": side, "side": f"{side} · Villarreal", "game": "Villarreal vs Real Sociedad", "lane": "e-lead",
                "verdict": "GOOD", "price": price, "maxPay": price + 0.05, "startTs": self.clock[0] + 6 * 3600, "combo": False}

    def market(self, price):
        return {"status": "active", "yes_ask_dollars": str(price), "no_ask_dollars": str(price)}

    def run_collect(self, picks, asks):
        self.slate = picks
        self.asks = asks
        self.collect.main()
        paper = rj(os.path.join(lib.DATA, "paper.json"))
        screen = rj(os.path.join(lib.DATA, "screen_log.json"))
        return paper, screen

    def test_villarreal_scenario(self):
        paper, _ = self.run_collect([self.pick(VIL_ML, "NO")], {VIL_ML: self.market(0.55)})
        self.assertEqual([(t["side"], t["filled"]) for t in paper["trades"]], [("NO", True)])
        self.clock[0] += 3600                         # an hour later the scanner shows the other side
        paper, screen = self.run_collect([self.pick(VIL_ML, "NO"), self.pick(VIL_ML, "YES", 0.45)],
                                         {VIL_ML: self.market(0.45)})
        self.assertEqual(len(paper["trades"]), 1)     # YES Villarreal was NOT bought
        ents = screen["feeds"][lib.KALSHI_FEED]["entries"]
        skipped = [e for e in ents if not e["pass"] and "both sides" in e["reason"]]
        self.assertEqual(len(skipped), 1)
        self.clock[0] += 3600                         # another market in the same game
        total = self.pick(VIL_TOT, "YES", 0.5)
        paper, screen = self.run_collect([total], {VIL_TOT: self.market(0.5)})
        self.assertEqual(len(paper["trades"]), 1)
        self.assertTrue(any("one position per game" in e["reason"] for e in screen["feeds"][lib.KALSHI_FEED]["entries"]))

    def test_missed_fill_does_not_hold_the_game(self):
        paper, _ = self.run_collect([self.pick(VIL_ML, "NO")], {VIL_ML: self.market(0.80)})   # ask way over the limit
        self.assertEqual([t["filled"] for t in paper["trades"]], [False])
        self.clock[0] += 3600
        paper, _ = self.run_collect([self.pick(VIL_TOT, "YES", 0.5)], {VIL_TOT: self.market(0.5)})
        self.assertEqual([t["filled"] for t in paper["trades"]], [False, True])


# ---------------------------------------------------------------- Kalshi match

def mk(ticker, title, sub, strike=None, rules=""):
    return {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0], "title": title, "yes_sub_title": sub, "floor_strike": strike,
            "rules_primary": rules, "status": "active", "occurrence_datetime": "2026-12-06T01:00:00Z"}


NBA_GAME = [mk("KXNBAGAME-26DEC05SASDAL-SAS", "San Antonio wins", "San Antonio", rules="If San Antonio wins the San Antonio vs Dallas game"),
            mk("KXNBAGAME-26DEC05SASDAL-DAL", "Dallas wins", "Dallas", rules="If Dallas wins the San Antonio vs Dallas game")]
NBA_TOT = [mk("KXNBATOTAL-26DEC05SASDAL-225", "Over 224.5", "Over 224.5 points", 224.5, "If over 224.5 total points in the San Antonio vs Dallas game"),
           mk("KXNBATOTAL-26DEC05SASDAL-228", "Over 227.5", "Over 227.5 points", 227.5, "If over 227.5 total points in the San Antonio vs Dallas game")]
CFB_SPR = [mk("KXNCAAFSPREAD-26DEC05INDUCLA-IND15", "Indiana wins by over 14.5 points", "Indiana wins by over 14.5 points", 14.5, "If Indiana wins by more than 14.5 in the Indiana vs UCLA game"),
           mk("KXNCAAFSPREAD-26DEC05INDUCLA-UCLA15", "UCLA wins by over 14.5 points", "UCLA wins by over 14.5 points", 14.5, "If UCLA wins by more than 14.5 in the Indiana vs UCLA game")]


def series(s):
    return {"KXNBAGAME": NBA_GAME, "KXNBATOTAL": NBA_TOT, "KXNCAAFSPREAD": CFB_SPR}.get(s, [])


def prow(q, label, slug, side="yes"):
    return {"q": q, "label": label, "slug": slug, "pmSide": side}


class KalshiMatchTests(unittest.TestCase):
    def test_total_over_and_under(self):
        m = K.match_pick(prow("Spurs vs. Mavericks: O/U 227.5", "OVER", "nba-sas-dal-2026-12-05-total-227pt5"), series)
        self.assertEqual((m["match"], m["ticker"], m["side"]), ("yes", "KXNBATOTAL-26DEC05SASDAL-228", "YES"))
        m = K.match_pick(prow("Spurs vs. Mavericks: O/U 227.5", "UNDER", "nba-sas-dal-2026-12-05-total-227pt5", "no"), series)
        self.assertEqual((m["match"], m["side"]), ("yes", "NO"))
        m = K.match_pick(prow("Spurs vs. Mavericks: O/U 210.5", "OVER", "nba-sas-dal-2026-12-05-total-210pt5"), series)
        self.assertEqual(m["match"], "no")
        self.assertIn("no Kalshi total at 210.5", m["reason"])

    def test_moneyline_by_slug_code(self):
        m = K.match_pick(prow("Spurs vs. Mavericks", "Mavericks", "nba-sas-dal-2026-12-05"), series)
        self.assertEqual((m["match"], m["ticker"], m["side"]), ("yes", "KXNBAGAME-26DEC05SASDAL-DAL", "YES"))

    def test_spread_favorite_and_other_side(self):
        m = K.match_pick(prow("Spread: Indiana (-14.5)", "Indiana -14.5", "cfb-ind-ucla-2026-12-05-spread-away-14pt5"), series)
        self.assertEqual((m["match"], m["ticker"], m["side"]), ("yes", "KXNCAAFSPREAD-26DEC05INDUCLA-IND15", "YES"))
        m = K.match_pick(prow("Spread: Indiana (-14.5)", "Indiana +14.5 or better for the other side", "cfb-ind-ucla-2026-12-05-spread-away-14pt5", "no"), series)
        self.assertEqual((m["match"], m["side"]), ("yes", "NO"))

    def test_conservative_no_answers(self):
        self.assertEqual(K.match_pick(prow("Bologna vs. Roma: Both Teams to Score", "No", "sea-bol-rom-2026-12-04-btts", "no"), series)["match"], "no")
        m = K.match_pick({"q": "Spurs vs. Mavericks", "label": "Spurs"}, series)           # no slug kept
        self.assertEqual(m["match"], "no"); self.assertIn("no league/game detail", m["reason"])
        m = K.match_pick(prow("X vs. Y", "X", "cze1-aaa-bbb-2026-12-05"), series)
        self.assertIn("does not list", m["reason"])
        m = K.match_pick(prow("Spurs vs. Mavericks", "Mavericks", "nba-sas-dal-2026-12-20"), series)   # wrong date
        self.assertEqual(m["match"], "no")

    def test_no_key_and_public_endpoint_only(self):
        src = rt(os.path.join(ROOT, "kalshi_match.py"))
        self.assertNotIn("Authorization", src); self.assertNotIn("KALSHI-ACCESS", src)
        self.assertIn("/markets?series_ticker=", src)


# ---------------------------------------------------------------- readiness

def settled(feed, i, pnl, ts_off=0, side="YES", match=None):
    t = tr(feed, f"KXT{i}-26DEC05A{i}B-X", side, T0 + 1000 + i * 100 + ts_off, game=f"g{i}")
    t.update(result="W" if pnl > 0 else "L", pnl=pnl)
    if match is not None:
        t["kalshi_match"] = match
    return t


def prow2(i, feed, result, price=0.5):
    r = krow(i, f"KXT{i}-26DEC05A{i}B-X", "YES", price, result, T0 + 1000 + i * 100, feed)
    return r


class ReadinessTests(unittest.TestCase):
    def build(self, trades, rows, now=T0 + 10 ** 6):
        return readiness.build(trades, rows, now, learn.fill_for)

    def test_not_ready_with_small_sample(self):
        r = self.build([settled(lib.KALSHI_FEED, 1, 3.0)], [prow2(1, lib.KALSHI_FEED, "W")])
        f = r["feeds"][lib.KALSHI_FEED]
        self.assertEqual(f["status"], "Not ready")
        self.assertFalse(f["checks"][0]["ok"])                   # 1 of 30 settled
        self.assertTrue(f["checks"][1]["ok"])                    # up after fees
        self.assertEqual(len(f["checks"]), 4)
        self.assertEqual(len(r["feeds"][lib.POLY_FEED]["checks"]), 5)

    def test_ready_needs_everything_and_never_goes_live(self):
        n = 31
        trades = [settled(lib.KALSHI_FEED, i, 2.0) for i in range(1, n + 1)]
        # plain scanner picks: same 31 wins plus 31 losers the learner never traded -> learner beats the plain book
        rows = [prow2(i, lib.KALSHI_FEED, "W") for i in range(1, n + 1)] + [prow2(100 + i, lib.KALSHI_FEED, "L") for i in range(1, n + 1)]
        f = self.build(trades, rows)["feeds"][lib.KALSHI_FEED]
        self.assertTrue(all(c["ok"] for c in f["checks"]), f["checks"])
        self.assertEqual(f["status"], readiness.READY)
        self.assertIn("Noel", f["next"])
        src = rt(os.path.join(ROOT, "readiness.py"))
        self.assertNotIn("live_trading = True", src)

    def test_close_when_profitable_but_not_beating_plain_picks(self):
        trades = [settled(lib.KALSHI_FEED, i, 1.0) for i in range(1, 18)]
        rows = [prow2(i, lib.KALSHI_FEED, "W", 0.4) for i in range(1, 18)]   # plain picks win just as much at a better price
        f = self.build(trades, rows)["feeds"][lib.KALSHI_FEED]
        self.assertEqual(f["status"], "Close")

    def test_new_violation_blocks_ready_but_legacy_does_not(self):
        trades = [settled(lib.KALSHI_FEED, i, 2.0) for i in range(1, 32)]
        legacy_pair = [tr(lib.KALSHI_FEED, VIL_ML, "NO", T0 + 50), tr(lib.KALSHI_FEED, VIL_ML, "YES", T0 + 60)]
        f = self.build(trades + legacy_pair, [])["feeds"][lib.KALSHI_FEED]
        rules = next(c for c in f["checks"] if c["id"] == "rules")
        self.assertTrue(rules["ok"]); self.assertIn("1 legacy", rules["value"])
        self.assertEqual(f["safety"]["legacy"], 1)
        late = [tr(lib.KALSHI_FEED, VIL_ML, "NO", lib.SAFETY_START_TS + 5000), tr(lib.KALSHI_FEED, VIL_ML, "YES", lib.SAFETY_START_TS + 5100)]
        f = self.build(trades + late, [], now=lib.SAFETY_START_TS + 9000)["feeds"][lib.KALSHI_FEED]
        self.assertFalse(next(c for c in f["checks"] if c["id"] == "rules")["ok"])

    def test_polymarket_kalshi_match_share(self):
        trades = [settled(lib.POLY_FEED, i, 2.0, match="yes") for i in range(1, 7)] + [settled(lib.POLY_FEED, 7, -2.0, match="no")]
        rows = [{**prow2(1, lib.POLY_FEED, "W"), "kalshi_match": "yes", "kalshi_match_checked": True},
                {**prow2(2, lib.POLY_FEED, "W"), "kalshi_match": "no", "kalshi_match_checked": True},
                {**prow2(3, lib.POLY_FEED, "W"), "kalshi_match": "no", "kalshi_match_checked": False}]
        f = self.build(trades, rows)["feeds"][lib.POLY_FEED]
        km = f["kalshiMatch"]
        self.assertEqual((km["tradedPicks"], km["tradedWithMatch"]), (7, 6))
        self.assertEqual((km["checked"], km["withMatch"], km["unchecked"]), (2, 1, 1))
        self.assertFalse(next(c for c in f["checks"] if c["id"] == "kalshi")["ok"])     # 6/7 = 86% < 90%
        trades[-1]["kalshi_match"] = "yes"
        f = self.build(trades, rows)["feeds"][lib.POLY_FEED]
        self.assertTrue(next(c for c in f["checks"] if c["id"] == "kalshi")["ok"])

    def test_baseline_uses_all_scanner_picks_and_ignores_unstartable(self):
        rows = [prow2(1, lib.KALSHI_FEED, "W"), prow2(2, lib.KALSHI_FEED, "L"),
                {**prow2(3, lib.KALSHI_FEED, "W"), "startTs": T0 + 1}]               # first seen after its game started
        b = readiness.plain_baseline(rows, lib.KALSHI_FEED, learn.fill_for)
        self.assertEqual((b["picks"], b["settled"], b["w"], b["l"]), (2, 2, 1, 1))


if __name__ == "__main__":
    unittest.main(verbosity=1)
