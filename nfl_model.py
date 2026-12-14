"""
NFL win probabilities for the predictions page (data/nfl_model.csv).

The AEI ratings shown on the site (data/nfl.csv, reset to 1000 every season)
are NOT changed by this script. It only produces the pick and win % for each
game this season, from a separate, hidden copy of the same AEI formula that:

  * carries 61% of each team's rating over from the previous season instead
    of resetting to 1000,
  * adds home-field advantage (0 at neutral sites),
  * adjusts for the starting quarterback: each QB is rated by his EPA per
    play, and a team starting someone better or worse than its usual starter
    moves the line,
  * adjusts for rest days and coming off a bye.

All settings were fit on 2002-2025 games only (see the backtest in the
project files, aei-backtest/nfl). In that walk-forward backtest this picked
65.0% of 2015-2026 games (Brier 0.2177) against 62.7% (0.2321) for the plain
season-reset ratings.

Data: nflverse games.csv (schedule, scores, rest, starting QBs, neutral
sites) and nflverse weekly player stats (QB EPA), 1999 to now.

Probabilities for games before today (Pacific) that are already in
data/nfl_model.csv are kept as they were, so a past pick never changes.

    python nfl_model.py
"""
import csv
import gzip
import io
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from build_nfl_history import team_name

GAMES_URL = 'https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv'
PLAYER_URL = 'https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_{}.csv.gz'
OUT = 'data/nfl_model.csv'
FIRST = 1999
PACIFIC = ZoneInfo('America/Los_Angeles')

# Fit on 2002-2025 (walk-forward backtest, log loss).
CARRY = 0.6102      # share of last season's rating kept (deviation from 1000)
HFA = 41.0455       # home-field advantage, AEI points
SCALE = 318.8745    # logistic scale: P(home) = 1 / (1 + 10 ** (-diff / SCALE))
ADJ = 20.4307       # AEI points per point of QB / rest adjustment
# QB and rest model (points), fit on 2002-2014.
QB_W = 0.4309       # weight on (starter EPA/play - team's usual QB EPA/play), x35 plays
QB_PRIOR = -0.2858  # EPA/play a QB with no history is assumed to have
QB_N0 = 300         # plays of weight on that prior
QB_DECAY = 0.7      # share of a QB's past plays kept each new season
QB_LAM = 0.048      # how fast a team's "usual QB" level follows its starters
REST = 0.1073       # points per day of rest advantage (capped at 7 days)
BYE = 0.4843        # extra points for coming off a bye (13+ days rest)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def fetch_text(url):
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    return r.content


def load_games():
    rows = list(csv.DictReader(io.StringIO(fetch_text(GAMES_URL).decode('utf-8'))))
    rows = [r for r in rows if int(r['season']) >= FIRST]
    rows.sort(key=lambda r: (r['gameday'], r['game_id']))
    return rows


def load_qb_games(seasons):
    """{(player_id, game_id): (epa, plays)} for quarterbacks."""
    out = {}
    for s in seasons:
        try:
            raw = fetch_text(PLAYER_URL.format(s))
        except requests.RequestException as e:
            print(f'Player stats {s} unavailable ({e}); QB values skip that season.')
            continue
        for r in csv.DictReader(io.StringIO(gzip.decompress(raw).decode('utf-8'))):
            if r.get('position') != 'QB':
                continue
            plays = num(r['attempts']) + num(r['sacks_suffered']) + num(r['carries'])
            epa = num(r['passing_epa']) + num(r['rushing_epa'])
            k = (r['player_id'], r['game_id'])
            e0, p0 = out.get(k, (0.0, 0.0))
            out[k] = (e0 + epa, p0 + plays)
    return out


def aei_update(A, H, a, h):
    """The site's AEI formula (same as elo_updater_nfl.py). Returns (away, home)."""
    if a > h:
        ex = 1 / (1 + 10 ** ((H - A) / 400))
    else:
        ex = 1 / (1 + 10 ** ((A - H) / 400))
    diff = a - h
    sign = 1 if diff > 0 else -1 if diff < 0 else 0
    act = abs(diff + 1) ** 0.42 * sign
    gap = H - A
    gs = 1 if gap > 0 else -1 if gap < 0 else 0
    An = (A + 4 * (act / (ex + 0.1))) * abs(gap) ** (gs / 1000)
    return An, H - (An - A)


def franchise(code):
    return {'STL': 'LA', 'SD': 'LAC', 'OAK': 'LV'}.get(code, code)


def run(games, qb_games, season):
    """Replays every game; returns [(row, away_win_prob)] for `season`."""
    R, S, NQ, L, last_qb = {}, {}, {}, {}, {}
    cur, out = None, []

    def qb_value(q):
        return (S.get(q, 0.0) + QB_PRIOR * QB_N0) / (NQ.get(q, 0.0) + QB_N0)

    for g in games:
        s = int(g['season'])
        if s != cur:
            cur = s
            R = {t: 1000 + CARRY * (v - 1000) for t, v in R.items()}
            S = {q: v * QB_DECAY for q, v in S.items()}
            NQ = {q: v * QB_DECAY for q, v in NQ.items()}
        a, h = franchise(g['away_team']), franchise(g['home_team'])
        A, H = R.setdefault(a, 1000.0), R.setdefault(h, 1000.0)
        played = g['home_score'] not in ('', 'NA') and g['away_score'] not in ('', 'NA')
        # Before kickoff nflverse may not list the starter yet: assume last week's.
        qb = {'a': g['away_qb_id'] if g['away_qb_id'] not in ('', 'NA') else (None if played else last_qb.get(a)),
              'h': g['home_qb_id'] if g['home_qb_id'] not in ('', 'NA') else (None if played else last_qb.get(h))}
        adj = {}
        for side, team in (('a', a), ('h', h)):
            q = qb[side]
            if q:
                v = qb_value(q)
                adj[side] = QB_W * (v - L.get(team, v)) * 35
            else:
                adj[side] = 0.0
        neutral = g['location'] == 'Neutral'
        ar, hr = int(num(g['away_rest']) or 7), int(num(g['home_rest']) or 7)
        ctx = REST * max(-7, min(7, hr - ar)) + BYE * ((hr >= 13) - (ar >= 13))
        d = H - A + (0 if neutral else HFA) + ADJ * (adj['h'] - adj['a'] + ctx)
        p_home = 1 / (1 + 10 ** (-d / SCALE))
        if s == season:
            out.append((g, 1 - p_home))
        if not played:
            continue
        R[a], R[h] = aei_update(A, H, int(g['away_score']), int(g['home_score']))
        for side, team in (('a', a), ('h', h)):
            q = g[('away' if side == 'a' else 'home') + '_qb_id']
            if q in ('', 'NA'):
                continue
            st = qb_games.get((q, g['game_id']))
            if st and st[1] > 0:
                S[q] = S.get(q, 0.0) + st[0]
                NQ[q] = NQ.get(q, 0.0) + st[1]
            v = qb_value(q)
            L[team] = v if team not in L else (1 - QB_LAM) * L[team] + QB_LAM * v
            last_qb[team] = q
    return out


def main():
    games = load_games()
    season = max(int(g['season']) for g in games if g['home_score'] not in ('', 'NA'))
    qb_games = load_qb_games(range(FIRST, season + 1))
    preds = run(games, qb_games, season)

    today = datetime.now(PACIFIC).strftime('%Y-%m-%d')
    kept = {}
    if os.path.exists(OUT):
        with open(OUT, newline='', encoding='utf-8') as f:
            for r in csv.DictReader(f):
                if r['season'] == str(season) and r['date'] < today:
                    kept[(r['date'], r['away team'], r['home team'])] = r['away prob']

    rows = []
    for g, p in preds:
        key = (g['gameday'], team_name(g['away_team'], season), team_name(g['home_team'], season))
        rows.append([season, *key, kept.get(key, f'{p:.4f}')])
    with open(OUT, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['season', 'date', 'away team', 'home team', 'away prob'])
        w.writerows(rows)
    print(f'Wrote {len(rows)} {season} game(s) to {OUT} ({len(kept)} past pick(s) kept as they were).')


if __name__ == '__main__':
    main()
