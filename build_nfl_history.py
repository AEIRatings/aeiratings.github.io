"""
Builds the NFL weekly rating history shown on leagues/nfl.html.

For every season it replays the season's games, in order, through the same
AEI update the daily job uses (elo_updater_nfl.calculate_new_elo's formula),
with every team starting the season at 1000, exactly like data/nfl.csv is
reset before each season. After each week it records every team's rating and
record, and the week's results.

Output: data/nfl_history/<season>.json, one per season, and
data/nfl_history/index.json, the list of seasons.

Sources
  1999 to now   nflverse schedule/results (week numbers and playoff rounds)
                https://github.com/nflverse/nfldata  data/games.csv
  1920 to 1998  FiveThirtyEight's NFL game file (NFL, plus the AAFC 1946-49
                and the AFL 1960-69, which it carries as well)
                https://github.com/fivethirtyeight/nfl-elo-game  data/nfl_games.csv
  Before 1999 there are no official week numbers in the source, so weeks
  run Tuesday to Monday and are numbered in order.

    python build_nfl_history.py                 # every season
    python build_nfl_history.py --seasons 2025,2026  # just these seasons
    python build_nfl_history.py --seasons current    # latest season (the daily job)
"""
import argparse
import csv
import io
import json
import os
from collections import defaultdict
from datetime import date, timedelta

import requests

NFLVERSE_URL = 'https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv'
FTE_URL = 'https://raw.githubusercontent.com/fivethirtyeight/nfl-elo-game/master/data/nfl_games.csv'
OUT_DIR = 'data/nfl_history'
NFLVERSE_FIRST = 1999


def calculate_new_elo(AElo, HElo, ascore, hscore):
    """AEI update, identical to elo_updater_nfl.py. Returns (away, home)."""
    if ascore > hscore:
        ex = 1 / (1 + 10 ** ((HElo - AElo) / 400))
    else:
        ex = 1 / (1 + 10 ** ((AElo - HElo) / 400))
    diff = ascore - hscore
    act = abs(diff + 1) ** 0.42 * (1 if diff > 0 else -1 if diff < 0 else 0)
    gap = HElo - AElo
    AElo_new = (AElo + 4 * (act / (ex + 0.1))) * abs(gap) ** ((1 if gap > 0 else -1 if gap < 0 else 0) / 1000)
    return AElo_new, HElo - (AElo_new - AElo)


# ---------------------------------------------------------------- team names
# (code, first season, last season, name). A code can change names over time.
NAMES = [
    # current franchises (FiveThirtyEight and nflverse codes)
    ('ARI', 1920, 1959, 'Chicago Cardinals'), ('ARI', 1960, 1987, 'St. Louis Cardinals'),
    ('ARI', 1988, 1993, 'Phoenix Cardinals'), ('ARI', 1994, 9999, 'Arizona Cardinals'),
    ('ATL', 0, 9999, 'Atlanta Falcons'), ('BAL', 0, 9999, 'Baltimore Ravens'),
    ('BUF', 0, 9999, 'Buffalo Bills'), ('CAR', 0, 9999, 'Carolina Panthers'),
    ('CHI', 1920, 1920, 'Decatur Staleys'), ('CHI', 1921, 1921, 'Chicago Staleys'),
    ('CHI', 1922, 9999, 'Chicago Bears'), ('CIN', 0, 9999, 'Cincinnati Bengals'),
    ('CLE', 0, 9999, 'Cleveland Browns'), ('DAL', 0, 9999, 'Dallas Cowboys'),
    ('DEN', 0, 9999, 'Denver Broncos'),
    ('DET', 1930, 1933, 'Portsmouth Spartans'), ('DET', 1934, 9999, 'Detroit Lions'),
    ('GB', 0, 9999, 'Green Bay Packers'), ('HOU', 0, 9999, 'Houston Texans'),
    ('IND', 1953, 1983, 'Baltimore Colts'), ('IND', 1984, 9999, 'Indianapolis Colts'),
    ('JAX', 0, 9999, 'Jacksonville Jaguars'),
    ('KC', 1960, 1962, 'Dallas Texans'), ('KC', 1963, 9999, 'Kansas City Chiefs'),
    ('LAC', 1960, 1960, 'Los Angeles Chargers'), ('LAC', 1961, 2016, 'San Diego Chargers'),
    ('LAC', 2017, 9999, 'Los Angeles Chargers'), ('SD', 0, 9999, 'San Diego Chargers'),
    ('LAR', 1937, 1945, 'Cleveland Rams'), ('LAR', 1946, 1994, 'Los Angeles Rams'),
    ('LAR', 1995, 2015, 'St. Louis Rams'), ('LAR', 2016, 9999, 'Los Angeles Rams'),
    ('STL', 0, 9999, 'St. Louis Rams'), ('LA', 0, 9999, 'Los Angeles Rams'),
    ('MIA', 0, 9999, 'Miami Dolphins'), ('MIN', 0, 9999, 'Minnesota Vikings'),
    ('NE', 1960, 1970, 'Boston Patriots'), ('NE', 1971, 9999, 'New England Patriots'),
    ('NO', 0, 9999, 'New Orleans Saints'), ('NYG', 0, 9999, 'New York Giants'),
    ('NYJ', 1960, 1962, 'New York Titans'), ('NYJ', 1963, 9999, 'New York Jets'),
    ('OAK', 1960, 1981, 'Oakland Raiders'), ('OAK', 1982, 1994, 'Los Angeles Raiders'),
    ('OAK', 1995, 2019, 'Oakland Raiders'), ('OAK', 2020, 9999, 'Las Vegas Raiders'),
    ('LV', 0, 9999, 'Las Vegas Raiders'),
    ('PHI', 0, 9999, 'Philadelphia Eagles'),
    ('PIT', 1933, 1939, 'Pittsburgh Pirates'), ('PIT', 1940, 9999, 'Pittsburgh Steelers'),
    ('SEA', 0, 9999, 'Seattle Seahawks'), ('SF', 0, 9999, 'San Francisco 49ers'),
    ('TB', 0, 9999, 'Tampa Bay Buccaneers'),
    ('TEN', 1960, 1996, 'Houston Oilers'), ('TEN', 1997, 1998, 'Tennessee Oilers'),
    ('TEN', 1999, 9999, 'Tennessee Titans'),
    ('WSH', 1932, 1932, 'Boston Braves'), ('WSH', 1933, 1936, 'Boston Redskins'),
    ('WSH', 1937, 2019, 'Washington Redskins'), ('WSH', 2020, 2021, 'Washington Football Team'),
    ('WSH', 2022, 9999, 'Washington Commanders'),
    ('WAS', 0, 2019, 'Washington Redskins'), ('WAS', 2020, 2021, 'Washington Football Team'),
    ('WAS', 2022, 9999, 'Washington Commanders'),
    # former teams
    ('AKR', 1920, 1925, 'Akron Pros'), ('AKR', 1926, 1926, 'Akron Indians'),
    ('BFF', 1920, 1923, 'Buffalo All-Americans'), ('BFF', 1924, 1925, 'Buffalo Bisons'),
    ('BFF', 1926, 1926, 'Buffalo Rangers'), ('BFF', 1927, 1929, 'Buffalo Bisons'),
    ('CBD', 0, 9999, 'Canton Bulldogs'), ('CHT', 0, 9999, 'Chicago Tigers'),
    ('CTI', 1920, 1920, 'Cleveland Tigers'), ('CTI', 1921, 1921, 'Cleveland Indians'),
    ('COL', 1920, 1922, 'Columbus Panhandles'), ('COL', 1923, 1926, 'Columbus Tigers'),
    ('DAY', 0, 9999, 'Dayton Triangles'), ('DHR', 0, 9999, 'Detroit Heralds'),
    ('HAM', 0, 9999, 'Hammond Pros'), ('MUN', 0, 9999, 'Muncie Flyers'),
    ('RCH', 0, 9999, 'Rochester Jeffersons'), ('RII', 0, 9999, 'Rock Island Independents'),
    ('CCL', 0, 9999, 'Cincinnati Celts'), ('DTI', 0, 9999, 'Detroit Tigers'),
    ('ECG', 0, 9999, 'Evansville Crimson Giants'),
    ('LOU', 1921, 1923, 'Louisville Brecks'), ('LOU', 1926, 1926, 'Louisville Colonels'),
    ('MNN', 1921, 1924, 'Minneapolis Marines'), ('MNN', 1929, 1930, 'Minneapolis Red Jackets'),
    ('NG1', 0, 9999, 'New York Brickley Giants'), ('SEN', 0, 9999, 'Washington Senators'),
    ('TON', 0, 9999, 'Tonawanda Kardex'),
    ('MIL', 0, 9999, 'Milwaukee Badgers'), ('OOR', 0, 9999, 'Oorang Indians'),
    ('RAC', 1922, 1924, 'Racine Legion'), ('RAC', 1926, 1926, 'Racine Tigers'),
    ('TOL', 0, 9999, 'Toledo Maroons'),
    ('CIB', 1923, 1923, 'Cleveland Indians'), ('CIB', 1924, 1927, 'Cleveland Bulldogs'),
    ('DUL', 1923, 1925, 'Duluth Kelleys'), ('DUL', 1926, 1927, 'Duluth Eskimos'),
    ('SLA', 0, 9999, 'St. Louis All-Stars'), ('FYJ', 0, 9999, 'Frankford Yellow Jackets'),
    ('KCB', 1924, 1924, 'Kansas City Blues'), ('KCB', 1925, 1926, 'Kansas City Cowboys'),
    ('KEN', 0, 9999, 'Kenosha Maroons'), ('DPN', 0, 9999, 'Detroit Panthers'),
    ('PRV', 0, 9999, 'Providence Steam Roller'), ('PTB', 0, 9999, 'Pottsville Maroons'),
    ('BRL', 0, 9999, 'Brooklyn Lions'), ('HRT', 0, 9999, 'Hartford Blues'),
    ('LAB', 0, 9999, 'Los Angeles Buccaneers'), ('NYA', 0, 9999, 'New York Yankees'),
    ('DWL', 0, 9999, 'Detroit Wolverines'), ('SIS', 0, 9999, 'Staten Island Stapletons'),
    ('TOR', 1929, 1929, 'Orange Tornadoes'), ('TOR', 1930, 1930, 'Newark Tornadoes'),
    ('BKN', 1930, 1943, 'Brooklyn Dodgers'), ('BKN', 1944, 1944, 'Brooklyn Tigers'),
    ('CLI', 0, 9999, 'Cleveland Indians'), ('RED', 0, 9999, 'Cincinnati Reds'),
    ('GUN', 0, 9999, 'St. Louis Gunners'), ('STG', 0, 9999, 'Phil-Pitt Steagles'),
    ('CRP', 0, 9999, 'Card-Pitt'), ('BYK', 0, 9999, 'Boston Yanks'),
    ('BBA', 1946, 1946, 'Buffalo Bisons'), ('BBA', 1947, 1949, 'Buffalo Bills'),
    ('BCL', 0, 9999, 'Baltimore Colts'), ('BDA', 0, 9999, 'Brooklyn Dodgers'),
    ('CRA', 1946, 1948, 'Chicago Rockets'), ('CRA', 1949, 1949, 'Chicago Hornets'),
    ('LDA', 0, 9999, 'Los Angeles Dons'), ('MSA', 0, 9999, 'Miami Seahawks'),
    ('NAA', 0, 9999, 'New York Yankees'),
    ('NYY', 1949, 1949, 'New York Bulldogs'), ('NYY', 1950, 1951, 'New York Yanks'),
    ('DTX', 0, 9999, 'Dallas Texans'),
]
# AAFC (1946-49) and AFL (1960-69) teams, tagged so the page can say which league.
AAFC = {'BBA', 'BCL', 'BDA', 'CRA', 'LDA', 'MSA', 'NAA', 'CLE', 'SF'}
AFL = {'BUF', 'DEN', 'KC', 'LAC', 'NE', 'NYJ', 'OAK', 'TEN', 'MIA', 'CIN'}


def team_name(code, season):
    for c, a, b, n in NAMES:
        if c == code and a <= season <= b:
            return n
    return f'Non-league opponent ({code})'


def league_of(code, season):
    if 1946 <= season <= 1949 and code in AAFC and not (code == 'BCL' and season > 1949):
        return 'AAFC'
    if 1960 <= season <= 1969 and code in AFL:
        return 'AFL'
    return ''


# ---------------------------------------------------------------- sources
def fetch_csv(url):
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    return list(csv.DictReader(io.StringIO(r.text)))


NFLVERSE_ROUNDS = {'WC': 'Wild Card', 'DIV': 'Divisional', 'CON': 'Conference Championships', 'SB': 'Super Bowl'}


def nflverse_games(rows, seasons):
    """{season: [game]} where game = (week_key, week_label, date, away, home, as, hs)."""
    out = defaultdict(list)
    for r in rows:
        s = int(r['season'])
        if s not in seasons or r['away_score'] in ('', 'NA') or r['home_score'] in ('', 'NA'):
            continue
        gt = r['game_type']
        if gt == 'REG':
            key, label = (0, int(r['week'])), f"Week {int(r['week'])}"
        else:
            key, label = (1, list(NFLVERSE_ROUNDS).index(gt)), NFLVERSE_ROUNDS[gt]
        out[s].append((key, label, r['gameday'], r['gametime'] or '', r['away_team'], r['home_team'],
                       int(r['away_score']), int(r['home_score'])))
    return out


def tue_week(d):
    """Monday-ending week id: the Tuesday that starts it."""
    dt = date.fromisoformat(d)
    return (dt - timedelta(days=(dt.weekday() - 1) % 7)).isoformat()


def fte_games(rows, seasons):
    raw = defaultdict(list)
    for r in rows:
        s = int(r['season'])
        if s in seasons and s < NFLVERSE_FIRST:
            raw[s].append(r)
    out = {}
    for s, games in raw.items():
        reg = sorted({tue_week(g['date']) for g in games if g['playoff'] == '0'})
        post = sorted({tue_week(g['date']) for g in games if g['playoff'] != '0'})
        lst = []
        for g in games:
            wk = tue_week(g['date'])
            if g['playoff'] == '0':
                key, label = (0, reg.index(wk) + 1), f'Week {reg.index(wk) + 1}'
            else:
                i = post.index(wk)
                if i == len(post) - 1:
                    label = 'Super Bowl' if s >= 1966 else 'Championship'
                else:
                    label = f'Playoffs, round {i + 1}' if len(post) > 2 else 'Playoffs'
                key = (1, i)
            # team1 is home in FiveThirtyEight's file
            lst.append((key, label, g['date'], '', g['team2'], g['team1'], int(g['score2']), int(g['score1'])))
        out[s] = lst
    return out


# ---------------------------------------------------------------- build
def build_season(season, games):
    games.sort(key=lambda g: (g[0], g[2], g[3]))
    codes = sorted({g[4] for g in games} | {g[5] for g in games}, key=lambda c: team_name(c, season))
    idx = {c: i for i, c in enumerate(codes)}
    elo = [1000.0] * len(codes)
    rec = [[0, 0, 0] for _ in codes]
    weeks, cur = [], None
    for key, label, d, _, a, h, as_, hs in games:
        if cur is None or cur['key'] != key:
            cur = {'key': key, 'l': label, 's': d, 'e': d, 'g': []}
            weeks.append(cur)
        cur['e'] = max(cur['e'], d)
        cur['s'] = min(cur['s'], d)
        ai, hi = idx[a], idx[h]
        elo[ai], elo[hi] = calculate_new_elo(elo[ai], elo[hi], as_, hs)
        rec[ai][0 if as_ > hs else 1 if as_ < hs else 2] += 1
        rec[hi][0 if hs > as_ else 1 if hs < as_ else 2] += 1
        cur['g'].append([ai, hi, as_, hs])
        cur['r'] = [round(x, 1) for x in elo]
        cur['w'] = [x[:] for x in rec]
    for w in weeks:
        del w['key']
    teams = [{'n': team_name(c, season), **({'lg': league_of(c, season)} if league_of(c, season) else {})}
             for c in codes]
    played = [sum(r) for r in rec]
    # 1920's source also has one-off games against non-league clubs; list
    # only teams with four or more games that year (their games still count).
    hide = [i for i, c in enumerate(codes) if season == 1920 and played[i] < 4]
    return {'season': season, 'teams': teams, 'hide': hide, 'weeks': weeks}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--seasons', help='Comma-separated seasons, or "current" (default: all)')
    ap.add_argument('--nflverse', help='Local copy of nflverse games.csv (default: download)')
    ap.add_argument('--fte', help='Local copy of FiveThirtyEight nfl_games.csv (default: download)')
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    nv = list(csv.DictReader(open(args.nflverse, encoding='utf-8'))) if args.nflverse else fetch_csv(NFLVERSE_URL)
    latest = max(int(r['season']) for r in nv if r['home_score'] not in ('', 'NA'))
    if args.seasons == 'current':
        seasons = {latest}
    elif args.seasons:
        seasons = {int(s) for s in args.seasons.split(',')}
    else:
        seasons = set(range(1920, latest + 1))
    all_games = nflverse_games(nv, seasons)
    if any(s < NFLVERSE_FIRST for s in seasons):
        fte = list(csv.DictReader(open(args.fte, encoding='utf-8'))) if args.fte else fetch_csv(FTE_URL)
        all_games.update(fte_games(fte, seasons))

    for s in sorted(seasons):
        if not all_games.get(s):
            print(f'{s}: no games yet')
            continue
        data = build_season(s, all_games[s])
        with open(f'{OUT_DIR}/{s}.json', 'w', encoding='utf-8') as f:
            json.dump(data, f, separators=(',', ':'))
        print(f"{s}: {len(data['weeks'])} weeks, {sum(len(w['g']) for w in data['weeks'])} games")

    have = sorted(int(f[:-5]) for f in os.listdir(OUT_DIR) if f[:-5].isdigit())
    with open(f'{OUT_DIR}/index.json', 'w', encoding='utf-8') as f:
        json.dump({'seasons': have}, f)


if __name__ == '__main__':
    main()
