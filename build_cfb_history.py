"""
Builds the college football weekly rating history shown on leagues/cfb.html,
for every season of the FBS (Division I-A) era, 1978 to now.

Each season starts the way data/cfb_preseason.csv does: FBS teams at 1000,
FCS teams at 700. Games then run in order through the same AEI update as
elo_updater_cfb.py, and after every week the script records each team's
rating and record, and the week's results.

Output: data/cfb_history/<season>.json, one per season, and
data/cfb_history/index.json, the list of seasons.

Sources
  2001 to now   ESPN's scoreboard, FBS and FCS, matched to team names
                through data/cfb_espn_aliases.csv as the daily job does.
                A team counts as Division I if it played six or more games
                against Division I teams; FBS if most were FBS games.
  1978 to 2000  James Howell's FBS historical scores (jhowell.net). These
                list every game an FBS team played, but not games between
                two non-FBS teams, so in these seasons only FBS teams are
                ranked; their non-FBS opponents start at 700 and still count.
  Conferences   James Howell's pages for FBS teams; data/cfb.csv for the
                current season.

    python build_cfb_history.py                    # every season (scrapes ~300 pages)
    python build_cfb_history.py --seasons current  # latest season only (the daily job)
"""
import argparse
import csv
import html
import json
import os
import re
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import requests

OUT_DIR = 'data/cfb_history'
FIRST_SEASON = 1978
ESPN_FIRST = 2001
ESPN = 'https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard'
HOWELL = 'https://www.jhowell.net/cf/scores/'
SESSION = requests.Session()


def calculate_new_elo(AElo, HElo, ascore, hscore):
    """AEI update, identical to elo_updater_cfb.py. Returns (away, home)."""
    if ascore > hscore:
        ex = 1 / (1 + 10 ** ((HElo - AElo) / 400))
    else:
        ex = 1 / (1 + 10 ** ((AElo - HElo) / 400))
    diff = ascore - hscore
    act = abs(diff + 1) ** 0.42 * (1 if diff > 0 else -1 if diff < 0 else 0)
    gap = HElo - AElo
    AElo_new = (AElo + 4 * (act / (ex + 0.1))) * abs(gap) ** ((1 if gap > 0 else -1 if gap < 0 else 0) / 1000)
    return AElo_new, HElo - (AElo_new - AElo)


def key(s):
    s = ''.join(c for c in unicodedata.normalize('NFKD', s or '') if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', s).strip().lower()


ALIASES = {key(r['espn_name']): r['team'] for r in csv.DictReader(open('data/cfb_espn_aliases.csv', encoding='utf-8'))}
LIVE = {r['Team']: r for r in csv.DictReader(open('data/cfb.csv', encoding='utf-8'))}

# James Howell's names -> the names used on the site.
HOWELL_NAMES = {
    'Alabama-Birmingham': 'UAB', 'Appalachian State': 'App State', 'Brigham Young': 'BYU',
    'Central Florida': 'UCF', 'Citadel': 'The Citadel', 'Connecticut': 'UConn', 'Hawaii': "Hawai'i",
    'Louisiana State': 'LSU', 'Louisiana-Monroe': 'UL Monroe', 'McNeese State': 'McNeese',
    'Miami (Florida)': 'Miami', 'Miami (Ohio)': 'Miami (OH)', 'Middle Tennessee State': 'Middle Tennessee',
    'Mississippi': 'Ole Miss', 'Nevada-Las Vegas': 'UNLV', 'North Carolina State': 'NC State',
    'Southern California': 'USC', 'Southern Methodist': 'SMU', 'Southern Mississippi': 'Southern Miss',
    'Tennessee-Chattanooga': 'Chattanooga', 'Texas Christian': 'TCU', 'Texas-El Paso': 'UTEP',
    'Virginia Military Institute': 'VMI', 'Fullerton State': 'Cal State Fullerton',
    'Texas-Arlington': 'UT Arlington',
}
CONF_NAMES = {'Big Ten': 'Big 10', 'Pac 12': 'PAC 12', 'MWC': 'Mountain West', 'Independent': 'FBS Independent'}


def howell_name(n):
    n = HOWELL_NAMES.get(n, n)
    return ALIASES.get(key(n), n)


def espn_name(t):
    return ALIASES.get(key(t['name'])) or ALIASES.get(key(t['loc'])) or t['loc']


def tue_week(d):
    dt = date.fromisoformat(d)
    return (dt - timedelta(days=(dt.weekday() - 1) % 7)).isoformat()


# ---------------------------------------------------------------- ESPN, 2001 on
def espn_get(season, stype, week, group):
    if stype == 'day':  # one calendar day, YYYYMMDD in week
        url = f'{ESPN}?dates={week}&groups={group}&limit=400'
    else:
        url = f'{ESPN}?dates={season}&seasontype={stype}&week={week}&groups={group}&limit=400'
    for _ in range(4):
        try:
            r = SESSION.get(url, timeout=30)
            r.raise_for_status()
            return stype, week, group, r.json()
        except Exception as e:  # noqa: BLE001
            err = e
    print(f'  could not fetch {url}: {err}')
    return stype, week, group, {}


def espn_season(season):
    jobs = [(season, 2, w, g) for w in range(1, 18) for g in (80, 81)] + [(season, 3, 1, g) for g in (80, 81)]
    if season == 2020:
        # Most of FCS played the 2020 season in the spring of 2021.
        d0 = date(2021, 2, 1)
        jobs += [(season, 'day', (d0 + timedelta(i)).strftime('%Y%m%d'), 81) for i in range(110)]
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(lambda a: espn_get(*a), jobs))
    games = {}
    for stype, week, group, j in results:
        for ev in j.get('events', []):
            c = (ev.get('competitions') or [{}])[0]
            if not c.get('status', {}).get('type', {}).get('completed'):
                continue
            cs = c.get('competitors', [])
            try:
                a = next(x for x in cs if x['homeAway'] == 'away')
                h = next(x for x in cs if x['homeAway'] == 'home')
                sa, sh = int(float(a['score'])), int(float(h['score']))
            except (StopIteration, KeyError, TypeError, ValueError):
                continue
            t = lambda x: {'id': x['team'].get('id'), 'name': x['team'].get('displayName'), 'loc': x['team'].get('location')}
            if stype == 'day':
                if ev.get('date', '') < '2021-02-01':
                    continue
                st = (ev.get('season') or {}).get('type')
                wk = (ev.get('week') or {}).get('number')
                stype_, week_ = (5, wk) if st == 5 and wk else (6, None)
            else:
                stype_, week_ = stype, week
            g = games.setdefault(ev['id'], {'date': ev['date'], 'stype': stype_, 'week': week_,
                                            'away': t(a), 'home': t(h), 'as': sa, 'hs': sh, 'groups': set()})
            g['groups'].add(group)
    games = sorted(games.values(), key=lambda g: g['date'])
    n80, n81, info = Counter(), Counter(), {}
    for g in games:
        for side in ('away', 'home'):
            tid = g[side]['id']
            info[tid] = g[side]
            n80[tid] += 80 in g['groups']
            n81[tid] += 81 in g['groups']
    div = {tid: ('FBS' if n80[tid] > n81[tid] else 'FCS') for tid in info if n80[tid] + n81[tid] >= 6}
    names = {tid: espn_name(info[tid]) for tid in div}
    games = [g for g in games if g['away']['id'] in div and g['home']['id'] in div]
    # ESPN sometimes lists one game under two event ids, and keeps 0-0
    # placeholders for games that weren't played. Keep each matchup once per
    # week (a same-week rematch never happens) and drop 0-0 scores, which
    # can't be a real result since overtime came in.
    seen, kept = set(), []
    for g in games:
        if g['as'] == 0 and g['hs'] == 0:
            continue
        pair = tuple(sorted((g['away']['id'], g['home']['id'])))
        wk = (g['stype'], g['week']) if g['stype'] in (2, 5) and g['week'] else (g['stype'], tue_week(local_day(g['date'])))
        if (pair, wk) in seen:
            continue
        seen.add((pair, wk))
        kept.append(g)
    games = kept
    for g in games:
        if g['date'] >= '2021-02-01' and season == 2020:
            g['stype'] = 5 if g['date'] < '2021-04-22' else 6
    spring = sorted({tue_week(local_day(g['date'])) for g in games if g['stype'] == 5})
    # Postseason weeks run Tuesday to Monday.
    post = sorted({tue_week(local_day(g['date'])) for g in games if g['stype'] == 3})
    spring_post = sorted({tue_week(local_day(g['date'])) for g in games if g['stype'] == 6})
    out = []
    for g in games:
        a, h = g['away']['id'], g['home']['id']
        d = local_day(g['date'])
        if g['stype'] == 2:
            k, label = (0, g['week']), f"Week {g['week']}"
        elif g['stype'] == 3:
            i = post.index(tue_week(d))
            final = i == len(post) - 1 and (date.fromisoformat(post[-1]) + timedelta(days=6)).isoformat() >= f'{season + 1}-01-01'
            k, label = (1, i), ('Final' if final else f'Postseason, week {i + 1}')
        elif g['stype'] == 5:
            i = spring.index(tue_week(d))
            k, label = (2, i), f'Spring week {i + 1}'
        else:
            i = spring_post.index(tue_week(d))
            k, label = (3, i), f'Spring playoffs, week {i + 1}'
        out.append((k, label, g['date'], names[a], names[h], g['as'], g['hs']))
    teams = {names[t]: {'d': div[t]} for t in div}
    return out, teams


def local_day(iso):
    """ESPN dates are UTC; a late kickoff in the US is still that day there."""
    dt = datetime.strptime(iso[:16], '%Y-%m-%dT%H:%M') - timedelta(hours=8)
    return dt.date().isoformat()


# ---------------------------------------------------------------- James Howell
SEC_RE = re.compile(r'name=(\d{4})>\1-(.*?) \(([^()]*)\)</a>')
ROW_RE = re.compile(r'<tr><td align="right"[^>]*>([\d/]+)</td><td[^>]*>(vs\.|@)</td><td[^>]*>(.*?)</td>'
                    r'<td[^>]*>([WLT])</td><td[^>]*>(\d+)</td><td[^>]*>(\d+)</td>(?:<td[^>]*>(.*?)</td>)?</tr>')


def howell_pages():
    idx = SESSION.get(HOWELL + 'byname.htm', timeout=60).text
    files = sorted(set(re.findall(r'href="([A-Za-z0-9&()\-]+\.htm)"', idx)) - {'ScoresIndex.htm'})

    def get(f):
        for _ in range(4):
            try:
                r = SESSION.get(HOWELL + f, timeout=60)
                r.raise_for_status()
                return r.content.decode('latin1')
            except Exception:  # noqa: BLE001
                pass
        print(f'  could not fetch {f}')
        return ''
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(get, files))


def howell_parse(pages, seasons):
    """Returns ({season: [game]}, {season: {team: conference}}) for the given seasons."""
    games, conf = defaultdict(dict), defaultdict(dict)
    for s in pages:
        parts = SEC_RE.split(s)
        for k in range(1, len(parts), 4):
            y = int(parts[k])
            if y not in seasons:
                continue
            team = howell_name(html.unescape(parts[k + 1]).strip())
            c = parts[k + 2]
            conf[y][team] = CONF_NAMES.get(c, c)
            if y >= ESPN_FIRST:
                continue
            for m in ROW_RE.finditer(parts[k + 3]):
                d, ha, opp, _, pf, pa, site = m.groups()
                o = html.unescape(re.sub(r'<[^>]*>', '', opp))
                o = re.sub(r'\s*\((non-IA|[\d-]+)\)\s*$', '', o).strip().lstrip('*').strip()
                o = howell_name(o)
                mo, da = map(int, d.split('/'))
                day = f'{y if mo >= 7 else y + 1}-{mo:02d}-{da:02d}'
                neutral = ha == 'vs.' and bool(site and site.strip().startswith('@'))
                if ha == '@':
                    a, h, sa, sh = team, o, int(pf), int(pa)
                else:
                    a, h, sa, sh = o, team, int(pa), int(pf)
                if neutral and a > h:
                    a, h, sa, sh = h, a, sh, sa
                games[y].setdefault((day, tuple(sorted((a, h)))), (day, a, h, sa, sh))
    out = {}
    for y, gs in games.items():
        gl = sorted(gs.values())
        weeks = sorted({tue_week(g[0]) for g in gl})
        first_bowl = next((w for w in weeks if w >= f'{y}-12-14'), None)
        lst = []
        for day, a, h, sa, sh in gl:
            w = tue_week(day)
            i = weeks.index(w)
            if first_bowl and w >= first_bowl:
                j = i - weeks.index(first_bowl)
                label = 'Bowls' if weeks.index(first_bowl) == len(weeks) - 1 else f'Bowls, week {j + 1}'
                k = (1, j)
            else:
                k, label = (0, i + 1), f'Week {i + 1}'
            lst.append((k, label, day, a, h, sa, sh))
        out[y] = lst
    return out, conf


# ---------------------------------------------------------------- build
def build_season(season, games, teams):
    """teams: {name: {'d': 'FBS'|'FCS'|'NIA', 'c': conference}}; games: (key, label, date, away, home, as, hs)."""
    games.sort(key=lambda g: (g[0], g[2]))
    names = sorted(teams)
    idx = {n: i for i, n in enumerate(names)}
    elo = [1000.0 if teams[n]['d'] == 'FBS' else 700.0 for n in names]
    rec = [[0, 0, 0] for _ in names]
    weeks, cur = [], None
    for k, label, d, a, h, sa, sh in games:
        d = d[:10]
        if cur is None or cur['key'] != k:
            cur = {'key': k, 'l': label, 's': d, 'e': d, 'g': []}
            weeks.append(cur)
        cur['s'], cur['e'] = min(cur['s'], d), max(cur['e'], d)
        ai, hi = idx[a], idx[h]
        elo[ai], elo[hi] = calculate_new_elo(elo[ai], elo[hi], sa, sh)
        rec[ai][0 if sa > sh else 1 if sa < sh else 2] += 1
        rec[hi][0 if sh > sa else 1 if sh < sa else 2] += 1
        cur['g'].append([ai, hi, sa, sh])
        cur['r'] = [round(x, 1) for x in elo]
        cur['w'] = [x[:] for x in rec]
    for w in weeks:
        del w['key']
    out_teams = []
    for n in names:
        t = {'n': n, 'd': teams[n]['d']}
        if teams[n].get('c'):
            t['c'] = teams[n]['c']
        out_teams.append(t)
    hide = [i for i, n in enumerate(names) if teams[n]['d'] == 'NIA']
    return {'season': season, 'teams': out_teams, 'hide': hide, 'weeks': weeks}, [x for x in elo]


def current_season():
    today = date.today()
    return today.year if today.month >= 7 else today.year - 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--seasons', help='Comma-separated seasons, or "current" (default: all)')
    args = ap.parse_args()
    cur = current_season()
    if args.seasons == 'current':
        seasons = {cur}
    elif args.seasons:
        seasons = {int(s) for s in args.seasons.split(',')}
    else:
        seasons = set(range(FIRST_SEASON, cur + 1))
    os.makedirs(OUT_DIR, exist_ok=True)

    howell_games, howell_conf = {}, {}
    if any(s != cur for s in seasons):
        print('Reading James Howell\'s scores...')
        howell_games, howell_conf = howell_parse(howell_pages(), seasons)

    for s in sorted(seasons):
        if s < ESPN_FIRST:
            games = howell_games.get(s, [])
            teams = {n: {'d': 'FBS', 'c': c} for n, c in howell_conf.get(s, {}).items()}
            for g in games:
                for n in (g[3], g[4]):
                    teams.setdefault(n, {'d': 'NIA'})
        else:
            games, teams = espn_season(s)
            confs = howell_conf.get(s) or ({n: r['Conference'] for n, r in LIVE.items()} if s == cur else {})
            for n, t in teams.items():
                if n in confs and (t['d'] == 'FBS' or s == cur):
                    t['c'] = confs[n]
        if not games:
            print(f'{s}: no games')
            continue
        data, _ = build_season(s, games, teams)
        with open(f'{OUT_DIR}/{s}.json', 'w', encoding='utf-8') as f:
            json.dump(data, f, separators=(',', ':'))
        print(f"{s}: {len(data['weeks'])} weeks, {sum(len(w['g']) for w in data['weeks'])} games, "
              f"{sum(1 for t in data['teams'] if t['d'] == 'FBS')} FBS teams")

    have = sorted(int(f[:-5]) for f in os.listdir(OUT_DIR) if f[:-5].isdigit())
    with open(f'{OUT_DIR}/index.json', 'w', encoding='utf-8') as f:
        json.dump({'seasons': have}, f)


if __name__ == '__main__':
    main()
