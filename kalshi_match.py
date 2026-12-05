"""Does a Polymarket Scanner pick have a matching Kalshi market (same game and same side)?

Paper only, public data only: reads Kalshi's public, unauthenticated market list (no API key).
The series tables below are the Polymarket-league -> Kalshi-series names (public information,
copied from the Polymarket Scanner's mapping, never imported from it). The matcher is
deliberately conservative: when it cannot tell, the answer is "no" with a reason, never a guess.

match_pick(row, get_series) -> {"match": "yes"|"no", "ticker", "side", "reason", "src"}
"""
from __future__ import annotations

import datetime as dt
import re
import time
import unicodedata

from lib import KALSHI, http_json

SERIES = {'acb': ('KXACBGAME', 'KXACBTOTAL', 'KXACBSPREAD'),
 'afcq': ('KXAFCONGAME', None, None),
 'afl': ('KXAFLGAME', None, None),
 'ahl': ('KXAHLGAME', None, None),
 'arg': ('KXARGPREMDIVGAME', 'KXARGPREMDIVTOTAL', 'KXARGPREMDIVSPREAD'),
 'argpn': ('KXARGNACBGAME', None, None),
 'atp': ('KXATPMATCH', None, None),
 'aus': ('KXALEAGUEGAME', 'KXALEAGUETOTAL', 'KXALEAGUESPREAD'),
 'bel': ('KXBELGIANPLGAME', 'KXBELGIANPLTOTAL', 'KXBELGIANPLSPREAD'),
 'bkaba': ('KXABAGAME', 'KXABATOTAL', 'KXABASPREAD'),
 'bkarg': ('KXARGLNBGAME', None, None),
 'bkbbl': ('KXBBLGAME', None, None),
 'bkbsl': ('KXBSLGAME', 'KXBSLTOTAL', 'KXBSLSPREAD'),
 'bkcba': ('KXCBAGAME', 'KXCBATOTAL', 'KXCBASPREAD'),
 'bkfr1': ('KXLNBELITEGAME', 'KXLNBELITETOTAL', 'KXLNBELITESPREAD'),
 'bkjpn': ('KXJBLEAGUEGAME', None, None),
 'bkkbl': ('KXKBLGAME', 'KXKBLTOTAL', 'KXKBLSPREAD'),
 'bkligend': ('KXACBGAME', 'KXACBTOTAL', 'KXACBSPREAD'),
 'bknbb': ('KXNBBGAME', None, None),
 'bknbl': ('KXNBLGAME', 'KXNBLTOTAL', 'KXNBLSPREAD'),
 'bkvtb': ('KXVTBGAME', 'KXVTBTOTAL', 'KXVTBSPREAD'),
 'bl2': ('KXBUNDESLIGA2GAME', 'KXBUNDESLIGA2TOTAL', 'KXBUNDESLIGA2SPREAD'),
 'bol1': ('KXBOLPDIVGAME', None, None),
 'box': ('KXBOXINGFIGHT', None, None),
 'bra': ('KXBRASILEIROGAME', 'KXBRASILEIROTOTAL', 'KXBRASILEIROSPREAD'),
 'bun': ('KXBUNDESLIGAGAME', 'KXBUNDESLIGATOTAL', 'KXBUNDESLIGASPREAD'),
 'cba': ('KXCBAGAME', 'KXCBATOTAL', 'KXCBASPREAD'),
 'cbb': ('KXNCAAMBGAME', 'KXNCAAMBTOTAL', 'KXNCAAMBSPREAD'),
 'cdr': ('KXCOPADELREYGAME', 'KXCOPADELREYTOTAL', 'KXCOPADELREYSPREAD'),
 'cfb': ('KXNCAAFGAME', 'KXNCAAFTOTAL', 'KXNCAAFSPREAD'),
 'cfl': ('KXCFLGAME', 'KXCFLTOTAL', 'KXCFLSPREAD'),
 'chi': ('KXCHNSLGAME', None, None),
 'chi1': ('KXCHNL1GAME', None, None),
 'cod': ('KXCODGAME', None, None),
 'cof': ('KXCOUPEDEFRANCEGAME', 'KXCOUPEDEFRANCETOTAL', 'KXCOUPEDEFRANCESPREAD'),
 'conl': ('KXCONCACAFNLGAME', None, None),
 'cricipl': ('KXIPLGAME', None, None),
 'cs2': ('KXCS2GAME', None, None),
 'cwbb': ('KXNCAAWBGAME', 'KXNCAAWBTOTAL', 'KXNCAAWBSPREAD'),
 'darts': ('KXDARTSMATCH', None, None),
 'den': ('KXDENSUPERLIGAGAME', 'KXDENSUPERLIGATOTAL', 'KXDENSUPERLIGASPREAD'),
 'dfb': ('KXDFBPOKALGAME', 'KXDFBPOKALTOTAL', 'KXDFBPOKALSPREAD'),
 'dota2': ('KXDOTA2GAME', None, None),
 'ecu1': ('KXECULPGAME', None, None),
 'efa': ('KXFACUPGAME', 'KXFACUPTOTAL', 'KXFACUPSPREAD'),
 'efl': ('KXEFLCHAMPIONSHIPGAME', 'KXEFLCHAMPIONSHIPTOTAL', 'KXEFLCHAMPIONSHIPSPREAD'),
 'el1': ('KXEFLL1GAME', None, None),
 'el2': ('KXEFLL2GAME', None, None),
 'elc': ('KXEFLCHAMPIONSHIPGAME', 'KXEFLCHAMPIONSHIPTOTAL', 'KXEFLCHAMPIONSHIPSPREAD'),
 'epl': ('KXEPLGAME', 'KXEPLTOTAL', 'KXEPLSPREAD'),
 'ere': ('KXEREDIVISIEGAME', 'KXEREDIVISIETOTAL', 'KXEREDIVISIESPREAD'),
 'es2': ('KXLALIGA2GAME', 'KXLALIGA2TOTAL', 'KXLALIGA2SPREAD'),
 'euro': ('KXEUROLEAGUEGAME', 'KXEUROLEAGUETOTAL', 'KXEUROLEAGUESPREAD'),
 'euroleague': ('KXEUROLEAGUEGAME', 'KXEUROLEAGUETOTAL', 'KXEUROLEAGUESPREAD'),
 'f1': ('KXF1H2H', None, None),
 'facup': ('KXFACUPGAME', 'KXFACUPTOTAL', 'KXFACUPSPREAD'),
 'fif': ('KXFIFAGAME', 'KXFIFATOTAL', 'KXFIFASPREAD'),
 'fl1': ('KXLIGUE1GAME', 'KXLIGUE1TOTAL', 'KXLIGUE1SPREAD'),
 'fl2': ('KXLIGUE2GAME', 'KXLIGUE2TOTAL', 'KXLIGUE2SPREAD'),
 'golf': ('KXGOLFTOURN', None, None),
 'hr1': ('KXHNLGAME', None, None),
 'ifr': ('KXINTLFRIENDLYGAME', None, None),
 'indy': ('KXINDYCARRACE', None, None),
 'indycar': ('KXINDYCARRACE', None, None),
 'itb': ('KXSERIEBGAME', 'KXSERIEBTOTAL', 'KXSERIEBSPREAD'),
 'itc': ('KXCOPPAITALIAGAME', 'KXCOPPAITALIATOTAL', 'KXCOPPAITALIASPREAD'),
 'itf': ('KXITFMATCH', None, None),
 'ja2': ('KXJ2LEAGUEGAME', None, None),
 'ja3': ('KXJ3LEAGUEGAME', None, None),
 'jap': ('KXJLEAGUEGAME', 'KXJLEAGUETOTAL', 'KXJLEAGUESPREAD'),
 'kbo': ('KXKBOGAME', 'KXKBOTOTAL', 'KXKBOSPREAD'),
 'khl': ('KXKHLGAME', None, None),
 'kor': ('KXKLEAGUEGAME', 'KXKLEAGUETOTAL', 'KXKLEAGUESPREAD'),
 'lal': ('KXLALIGAGAME', 'KXLALIGATOTAL', 'KXLALIGASPREAD'),
 'lcup': ('KXEFLCUPGAME', 'KXEFLCUPTOTAL', 'KXEFLCUPSPREAD'),
 'lib': ('KXCONMEBOLLIBGAME', 'KXCONMEBOLLIBTOTAL', 'KXCONMEBOLLIBSPREAD'),
 'liiga': ('KXLIIGAGAME', None, None),
 'lol': ('KXLOLGAME', None, None),
 'lpga': ('KXLPGATOUR', None, None),
 'lva1': ('KXLVAVIRGAME', None, None),
 'mex': ('KXLIGAMXGAME', 'KXLIGAMXTOTAL', 'KXLIGAMXSPREAD'),
 'mlb': ('KXMLBGAME', 'KXMLBTOTAL', 'KXMLBSPREAD'),
 'mls': ('KXMLSGAME', 'KXMLSTOTAL', 'KXMLSSPREAD'),
 'mma': ('KXMMAFIGHT', None, None),
 'motogp': ('KXMOTOGPRACE', None, None),
 'nascar': ('KXNASCARRACE', None, None),
 'nba': ('KXNBAGAME', 'KXNBATOTAL', 'KXNBASPREAD'),
 'nbl': ('KXNBLGAME', 'KXNBLTOTAL', 'KXNBLSPREAD'),
 'ned2': ('KXEERSTEDIVGAME', None, None),
 'nfl': ('KXNFLGAME', 'KXNFLTOTAL', 'KXNFLSPREAD'),
 'nhl': ('KXNHLGAME', 'KXNHLTOTAL', 'KXNHLSPREAD'),
 'nor': ('KXELITESERIENGAME', 'KXELITESERIENTOTAL', 'KXELITESERIENSPREAD'),
 'npb': ('KXNPBGAME', 'KXNPBTOTAL', 'KXNPBSPREAD'),
 'nrl': ('KXRUGBYNRLMATCH', None, None),
 'nwsl': ('KXNWSLGAME', 'KXNWSLTOTAL', 'KXNWSLSPREAD'),
 'ow': ('KXOWGAME', None, None),
 'per1': ('KXPERLIGA1GAME', None, None),
 'pga': ('KXGOLFTOURN', None, None),
 'por': ('KXLIGAPORTUGALGAME', 'KXLIGAPORTUGALTOTAL', 'KXLIGAPORTUGALSPREAD'),
 'r6siege': ('KXR6GAME', None, None),
 'rl': ('KXROCKETLEAGUEGAME', None, None),
 'sco': ('KXSCOTTISHPREMGAME', 'KXSCOTTISHPREMTOTAL', 'KXSCOTTISHPREMSPREAD'),
 'sea': ('KXSERIEAGAME', 'KXSERIEATOTAL', 'KXSERIEASPREAD'),
 'shl': ('KXSHLGAME', None, None),
 'spl': ('KXSAUDIPLGAME', 'KXSAUDIPLTOTAL', 'KXSAUDIPLSPREAD'),
 'sud': ('KXCONMEBOLSUDGAME', 'KXCONMEBOLSUDTOTAL', 'KXCONMEBOLSUDSPREAD'),
 'swe': ('KXALLSVENSKANGAME', 'KXALLSVENSKANTOTAL', 'KXALLSVENSKANSPREAD'),
 'tur': ('KXSUPERLIGGAME', 'KXSUPERLIGTOTAL', 'KXSUPERLIGSPREAD'),
 'ucl': ('KXUCLGAME', 'KXUCLTOTAL', 'KXUCLSPREAD'),
 'uecl': ('KXUECLGAME', 'KXUECLTOTAL', 'KXUECLSPREAD'),
 'uel': ('KXUELGAME', 'KXUELTOTAL', 'KXUELSPREAD'),
 'ufc': ('KXUFCFIGHT', None, None),
 'unl': ('KXUEFANLGAME', 'KXUEFANLTOTAL', 'KXUEFANLSPREAD'),
 'uru1': ('KXURYPDGAME', None, None),
 'uslc': ('KXUSLGAME', None, None),
 'uwcl': ('KXUCLWGAME', None, None),
 'val': ('KXVALORANTGAME', None, None),
 'wnba': ('KXWNBAGAME', 'KXWNBATOTAL', 'KXWNBASPREAD'),
 'wta': ('KXWTAMATCH', None, None)}
ALT = {'atp': ('KXATPCHALLENGERMATCH',),
 'bkjpn': ('KXBLEAGUEONEGAME',),
 'cs2': ('KXCSGOGAME',),
 'f1': ('KXF1RACE',),
 'golf': ('KXGOLFTOURN',),
 'itf': ('KXITFWMATCH',),
 'lol': ('KXLOLLONGGAME', 'KXLOLSHORTGAME'),
 'lpga': ('KXLPGATOUR',),
 'pga': ('KXGOLFTOURN',),
 'rl': ('KXRLGAME',),
 'ufc': ('KXMMAFIGHT',),
 'wta': ('KXWTACHALLENGERMATCH',)}
NAME_ONLY = ('atp', 'wta', 'itf', 'ufc', 'mma', 'box', 'pga', 'golf', 'lpga', 'f1', 'nascar', 'indycar', 'indy', 'darts', 'motogp')

MON = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
GENERIC = {"esports", "esport", "gaming", "team", "teams", "club", "the", "fc", "cf", "sc", "afc", "ac", "as", "and", "sports",
           "org", "gg", "official", "al", "club", "los", "angeles", "new", "york", "san", "st", "de", "la", "las", "saint", "of", "vs"}
SRC = "public Kalshi market data"


# ---------------------------------------------------------------- Kalshi reads (public, no key)

def fetch_series(series: str, pages: int = 8) -> list:
    """All open markets of one Kalshi series (public endpoint)."""
    out, cur = [], None
    for _ in range(pages):
        url = f"{KALSHI}/markets?series_ticker={series}&status=open&limit=1000" + (f"&cursor={cur}" if cur else "")
        try:
            d = http_json(url, timeout=30)
        except Exception as e:  # noqa: BLE001
            print("kalshi series fetch failed:", series, e)
            return out
        out += d.get("markets", [])
        cur = d.get("cursor")
        if not cur:
            break
        time.sleep(0.2)
    time.sleep(0.2)
    return out


# ---------------------------------------------------------------- text helpers

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("ß", "ss").replace("ø", "o").replace("æ", "ae")
    return re.sub(r"[^a-z0-9 ]+", " ", s)


def toks(s: str) -> list:
    return [t for t in _norm(s).split() if t not in GENERIC and not t.isdigit() and len(t) >= 2]


def name_score(name: str, text: str) -> float:
    """Share of the name's distinctive words found in text (0 when no word of 4+ letters hit)."""
    tn = toks(name)
    if not tn:
        return 0.0
    words = set(_norm(text).split())
    hits = [t for t in tn if t in words]
    if not hits or max(len(t) for t in hits) < 4:
        return 0.0
    return len(hits) / len(tn)


def _teams_of(s: str) -> list:
    parts = re.split(r"\s+vs\.?\s+", s.strip(), maxsplit=1, flags=re.I)
    return [p.strip() for p in parts] if len(parts) == 2 else []


# ---------------------------------------------------------------- parse a Polymarket pick

def parse_pick(row: dict) -> dict:
    """Pull league, date, market type, teams, line and the backed outcome out of a pick row."""
    q = (row.get("q") or "").strip()
    label = (row.get("label") or "").strip()
    slug = (row.get("slug") or "").lower()
    p = {"league": None, "codes": [], "date": None, "suffix": "", "kind": None, "teams": [], "line": None,
         "label": label, "backed": None, "why": None}
    m = re.match(r"^([a-z0-9]+)-(.+?)-(\d{4}-\d{2}-\d{2})(?:-(.*))?$", slug)
    if m:
        p["league"], p["date"], p["suffix"] = m.group(1), m.group(3), m.group(4) or ""
        p["codes"] = [c for c in m.group(2).split("-") if c]
    else:
        dm = re.search(r"(\d{4}-\d{2}-\d{2})", q)
        p["date"] = dm.group(1) if dm else None
    if not p["league"]:
        p["why"] = "no league/game detail kept for this pick"
        return p
    mt = re.match(r"^(?:.*?:\s*)?(.+?)\s*:\s*O/U\s*([\d.]+)\s*$", q, re.I)
    ms = re.match(r"^Spread:\s*(.+?)\s*\(([+-]?[\d.]+)\)\s*$", q, re.I)
    mw = re.match(r"^Will (.+?) win on \d{4}-\d{2}-\d{2}\?$", q, re.I)
    if mt and re.search(r"\bvs\.?\b", mt.group(1), re.I) and label.upper() in ("OVER", "UNDER"):
        p.update(kind="total", teams=_teams_of(mt.group(1)), line=float(mt.group(2)), backed=label.upper())
    elif ms:
        team, line = ms.group(1).strip(), float(ms.group(2))
        other = bool(re.search(r"other side", label, re.I))
        p.update(kind="spread", teams=[team], line=line, backed="other" if other else "team")
    elif mw and not p["suffix"].count("-") and (p["suffix"] in ("",) or p["suffix"] in p["codes"] or len(p["suffix"]) <= 6):
        notwin = bool(re.search(r"NOT TO WIN", label, re.I))
        p.update(kind="teamwin", teams=[mw.group(1).strip()], backed="NO" if notwin else "YES",
                 team_code=p["suffix"] or None)
    elif " vs" in q.lower() and not p["suffix"] and not re.search(r"O/U|spread|both teams|halftime|btts|handicap|exact|total", q, re.I):
        body = re.sub(r"\s+-\s+.*$", "", q)             # drop " - Event name"
        body = re.sub(r"\s*\((?:BO\d|Bo\d)\)\s*$", "", body)
        body = body.split(": ", 1)[1] if ": " in body else body  # drop "Counter-Strike: " / "Angers: " prefix
        teams = _teams_of(body)
        if len(teams) == 2:
            idx = None
            for i, t in enumerate(teams):
                same = _norm(t).strip() == _norm(label).strip()
                if same or (name_score(label, t) >= 0.999 and name_score(t, label) >= 0.999):
                    idx = i
            p.update(kind="moneyline", teams=teams, backed=idx)
            if idx is None:
                p["why"] = "backed team not found in the matchup"
    if not p["kind"]:
        p["why"] = "market type Kalshi does not list (halftime, both-teams-to-score, map, prop...)"
    return p


# ---------------------------------------------------------------- event + market matching

def _event_date(ev: str, ms: list):
    mm = re.search(r"-(\d\d)([A-Z]{3})(\d\d)", ev)
    if mm and mm.group(2) in MON:
        return dt.date(2000 + int(mm.group(1)), MON[mm.group(2)], int(mm.group(3)))
    for m in ms:
        occ = m.get("occurrence_datetime")
        if occ:
            try:
                return dt.datetime.fromisoformat(occ.replace("Z", "+00:00")).date()
            except ValueError:
                pass
    return None


def _teampart(ev: str) -> str:
    parts = ev.split("-")
    if len(parts) < 2:
        return ""
    mm = re.match(r"^\d{2}[A-Z]{3}\d{2}(?:\d{4})?(.*)$", parts[1])
    return mm.group(1) if mm else ""


def _game_text(ms: list) -> str:
    """Kalshi names the game in rules_primary ('... in the Milwaukee vs Utah ... game ...')."""
    for m in ms:
        t = m.get("rules_primary") or ""
        if t:
            return t[:260]
    return " ".join((m.get("title") or "") for m in ms[:2])


def find_events(series: str, p: dict, markets: list) -> list:
    """Kalshi events of `series` that are this pick's game (date within a day; both teams or both codes)."""
    if not p["date"]:
        return []
    pd = dt.date.fromisoformat(p["date"])
    name_only = p["league"] in NAME_ONLY
    window = 4 if name_only else 1
    by_ev = {}
    for m in markets:
        by_ev.setdefault(m["event_ticker"], []).append(m)
    out = []
    codes = [c.upper() for c in p["codes"]][:2]
    names = p["teams"]
    for ev, ms in by_ev.items():
        kd = _event_date(ev, ms)
        if not kd or abs((kd - pd).days) > window:
            continue
        tp = _teampart(ev)
        code_hits = 0
        if not name_only and len(codes) == 2 and len(tp) >= 2:
            code_hits = int(any(tp.startswith(codes[a]) and tp.endswith(codes[1 - a]) and len(tp) >= len(codes[0]) + len(codes[1]) - 1 for a in (0, 1)))
            code_hits = 2 if code_hits else sum(1 for c in codes if tp.startswith(c) or tp.endswith(c))
        gt = _game_text(ms)
        scores = [name_score(t, gt) for t in names]
        # a team name counts when every distinctive word is in Kalshi's game text, or most of them and a ticker code agrees
        name_hits = sum(1 for sc in scores if sc >= 0.99 or (sc >= 0.5 and code_hits >= 1))
        need = len(names)
        ok = (code_hits == 2) or (need >= 2 and name_hits >= 2) or (need == 1 and name_hits >= 1) \
            or (code_hits >= 1 and name_hits >= 1)
        if name_only and need >= 2 and name_hits < 2:
            ok = False
        if ok:
            out.append((ev, ms, code_hits))
    best = [x for x in out if x[2] == 2]
    if len(best) == 1:
        out = best
    return [(ev, ms) for ev, ms, _ in out]


def _suffix(m: dict) -> str:
    return m["ticker"].rsplit("-", 1)[-1]


def _team_market(ms: list, name: str, code: str | None, name_only: bool):
    """The one market in the event for this team (by ticker code, else by unique best name score)."""
    ms = [m for m in ms if _suffix(m).upper() != "TIE"]
    if code and not name_only:
        hit = [m for m in ms if _suffix(m).upper() == code.upper()]
        if len(hit) == 1:
            return hit[0]
    scored = sorted(((name_score(name, (m.get("yes_sub_title") or m.get("title") or "")), m) for m in ms), key=lambda x: -x[0])
    if scored and scored[0][0] >= 0.5 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
        return scored[0][1]
    return None


def _result(ok: bool, reason: str, ticker=None, side=None) -> dict:
    return {"match": "yes" if ok else "no", "ticker": ticker, "side": side, "reason": reason, "src": SRC}


def series_for(p: dict) -> list:
    """Kalshi series worth reading for this parsed pick."""
    if not p.get("kind") or p["league"] not in SERIES:
        return []
    g, t, s = SERIES[p["league"]]
    if p["kind"] in ("moneyline", "teamwin"):
        return [x for x in ([g] + list(ALT.get(p["league"], ()))) if x]
    return [t if p["kind"] == "total" else s] if (t if p["kind"] == "total" else s) else []


def match_pick(row: dict, get_series) -> dict:
    """get_series(series_ticker) -> list of open Kalshi markets (injected so tests need no network)."""
    p = parse_pick(row)
    if p["why"] and not p["kind"]:
        return _result(False, p["why"])
    if p["kind"] == "moneyline" and p["backed"] is None:
        return _result(False, p["why"] or "backed team not found in the matchup")
    if p["league"] not in SERIES:
        return _result(False, f"Kalshi does not list {p['league'].upper()}")
    sers = series_for(p)
    if not sers:
        return _result(False, f"Kalshi has no {p['kind']} market for {p['league'].upper()}")
    name_only = p["league"] in NAME_ONLY
    events = []
    for s in sers:
        events = find_events(s, p, get_series(s))
        if events:
            break
    if not events:
        return _result(False, "no open Kalshi market found for this game (not listed, or already started)")
    if len(events) > 1:
        return _result(False, "more than one Kalshi game fits (not guessing)")
    ev, ms = events[0]
    codes = [c.upper() for c in p["codes"]]
    if p["kind"] == "total":
        hit = [m for m in ms if m.get("floor_strike") is not None and abs(float(m["floor_strike"]) - p["line"]) < 1e-9]
        if len(hit) != 1:
            return _result(False, f"no Kalshi total at {p['line']:g}")
        return _result(True, "same game, same total line", hit[0]["ticker"], "YES" if p["backed"] == "OVER" else "NO")
    if p["kind"] == "teamwin":
        code = p.get("team_code") if p.get("team_code") in [c.lower() for c in codes] else None
        m = _team_market(ms, p["teams"][0], code, name_only)
        if not m:
            return _result(False, "Kalshi game found but the team's contract was not matched")
        return _result(True, "same game, same team", m["ticker"], p["backed"])
    if p["kind"] == "moneyline":
        i = p["backed"]
        code = codes[i] if len(codes) == 2 and len(p["teams"]) == 2 else None
        m = _team_market(ms, p["teams"][i], code, name_only)
        if not m:
            return _result(False, "Kalshi game found but the team's contract was not matched")
        # the opposite contract must resolve to a different market (guards against fuzzy double matches)
        o = _team_market(ms, p["teams"][1 - i], codes[1 - i] if code else None, name_only)
        if o is not None and o["ticker"] == m["ticker"]:
            return _result(False, "team names too similar to tell apart (not guessing)")
        return _result(True, "same game, same team", m["ticker"], "YES")
    if p["kind"] == "spread":
        qteam, line = p["teams"][0], p["line"]
        n = abs(line)
        q_is_fav = line < 0
        backed_q_team = p["backed"] == "team"
        backs_fav = (q_is_fav and backed_q_team) or ((not q_is_fav) and (not backed_q_team))
        cands = [m for m in ms if m.get("floor_strike") is not None and abs(float(m["floor_strike"]) - n) < 1e-9]
        if not cands:
            return _result(False, f"no Kalshi spread line at {n:g}")
        qm = [m for m in cands if name_score(qteam, re.sub(r"\s+wins by.*$", "", m.get("yes_sub_title") or m.get("title") or "", flags=re.I)) >= 0.5]
        if q_is_fav:
            fm = qm
        else:
            fm = [m for m in cands if m not in qm]
        if len(fm) != 1:
            return _result(False, "Kalshi spread line for that team not matched")
        return _result(True, "same game, same spread line", fm[0]["ticker"], "YES" if backs_fav else "NO")
    return _result(False, "market type Kalshi does not list")


def needed_series(row: dict) -> list:
    return series_for(parse_pick(row))
