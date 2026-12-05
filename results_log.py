"""
Keeps data/<league>_results.csv: every completed game this season with the
Elo ratings both teams carried into it, so the predictions pages can show
what AEI predicted and whether it was right.

Daily (run in each league's workflow after the score fetch and BEFORE the
Elo updater, so the ratings are still the pre-game ones):

    python results_log.py --league wvb

Backfill (replays the season from data/<league>_preseason.csv with the same
fetch code and Elo formula as the daily jobs, and rewrites the results file):

    python results_log.py --league cfb --backfill 2026-08-20 [--end 2026-12-04]

Leagues: wvb, cfb, nfl, mcbb, wcbb.
"""
import argparse
import csv
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

LEAGUES = ('wvb', 'cfb', 'nfl', 'mcbb', 'wcbb')
HEADER = ['date', 'away team', 'home team', 'away elo', 'home elo', 'away score', 'home score']
DATE_FMT = '%Y-%m-%d'
PACIFIC = ZoneInfo('America/Los_Angeles')


def results_file(league):
    return f'data/{league}_results.csv'


def scores_file(league):
    return f'{league}_scores_previous_day.csv'


def load_ratings(path):
    df = pd.read_csv(path)
    df['Elo'] = pd.to_numeric(df['Elo'], errors='coerce')
    return df.set_index('Team')['Elo'].to_dict()


def read_results(league):
    if not os.path.exists(results_file(league)):
        return []
    with open(results_file(league), newline='', encoding='utf-8') as f:
        return [r for r in csv.reader(f)][1:]


def write_results(league, rows):
    seen, out = set(), []
    for r in rows:
        key = (r[0], r[1], r[2])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    out.sort(key=lambda r: r[0])
    with open(results_file(league), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(HEADER)
        w.writerows(out)
    return len(out)


def row(day, away, home, a_elo, h_elo, a_score, h_score):
    return [day, away, home, f'{a_elo:.2f}', f'{h_elo:.2f}', int(a_score), int(h_score)]


def pacific_day(start_time, fallback):
    try:
        dt = datetime.strptime(start_time, '%Y-%m-%dT%H:%MZ').replace(tzinfo=timezone.utc)
        return dt.astimezone(PACIFIC).strftime(DATE_FMT)
    except Exception:
        return fallback


def sets_won(sets):
    a = sum(1 for x, y in sets if x > y)
    return a, len(sets) - a


# ---------------------------------------------------------------- daily log

def log_daily(league):
    """
    Appends the games in <league>_scores_previous_day.csv, each with the
    ratings both teams carried into it. The file can hold several days when
    a job catches up after a missed run, so the days are replayed in order
    (the same way the updater applies them): each day's games get that day's
    starting ratings, as in --backfill. Volleyball's file is always one day.
    """
    from elo_updater_wvb import calculate_new_elo  # same formula as every league; needs only pandas
    if not os.path.exists(scores_file(league)):
        print(f'{scores_file(league)} not found; nothing to log.')
        return
    ratings = load_ratings(f'data/{league}.csv')
    scores = pd.read_csv(scores_file(league), dtype=str).fillna('')
    yesterday = (datetime.now() - timedelta(days=1)).strftime(DATE_FMT)
    new = []
    if league == 'wvb':
        matches = []
        for _, sets in scores.groupby('match_id', sort=False):
            sets = sets.sort_values('set', key=lambda s: s.astype(int))
            matches.append((sets.iloc[0]['start_time'], sets))
        matches.sort(key=lambda m: (not m[0], m[0]))
        start_of_day = dict(ratings)  # the scores file holds one day: yesterday
        for start_time, sets in matches:
            away, home = sets.iloc[0]['away team'], sets.iloc[0]['home team']
            if away not in ratings or home not in ratings:
                continue
            pts = [(int(x), int(y)) for x, y in zip(sets['away score'], sets['home score'])]
            a, h = sets_won(pts)
            new.append(row(yesterday, away, home, start_of_day[away], start_of_day[home], a, h))
    else:
        if 'date' not in scores.columns:
            scores['date'] = yesterday
        scores['date'] = scores['date'].replace('', yesterday)
        for day in sorted(scores['date'].unique()):
            start_of_day = dict(ratings)
            for _, g in scores[scores['date'] == day].iterrows():
                away, home = g['away team'], g['home team']
                if away not in ratings or home not in ratings or g['away score'] == '' or g['home score'] == '':
                    continue
                a, h = int(g['away score']), int(g['home score'])
                new.append(row(day, away, home, start_of_day[away], start_of_day[home], a, h))
                ratings[away], ratings[home] = calculate_new_elo(ratings[away], ratings[home], a, h)
    total = write_results(league, read_results(league) + new)
    print(f'Logged {len(new)} game(s); {results_file(league)} now has {total}.')


# ---------------------------------------------------------------- backfill

def nfl_games_for_date(day, valid):
    import requests
    from getNFLscores import clean_team_name, normalize_name, event_date_eastern
    url = f"http://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates={day:%Y%m%d}"
    data = requests.get(url, timeout=20).json()
    games, want = [], day.strftime(DATE_FMT)
    for ev in data.get('events', []):
        if (ev.get('season') or {}).get('type') == 1:
            continue
        if ev.get('date') and event_date_eastern(ev['date']) != want:
            continue
        comp = (ev.get('competitions') or [{}])[0]
        if comp.get('status', {}).get('type', {}).get('state') != 'post':
            continue
        t = {}
        for c in comp.get('competitors', []):
            t[c.get('homeAway')] = (clean_team_name(normalize_name(c['team'].get('displayName')), valid),
                                    int(c.get('score') or 0))
        if t.get('away', (None,))[0] and t.get('home', (None,))[0]:
            games.append((t['away'][0], t['home'][0], t['away'][1], t['home'][1]))
    return games


def backfill(league, start, end):
    from elo_pipeline import calculate_new_elo
    pre = f'data/{league}_preseason.csv'
    if os.path.exists(pre):
        ratings = load_ratings(pre)
    else:  # NFL: every team starts the season at 1000
        ratings = {t: 1000.0 for t in load_ratings(f'data/{league}.csv')}
    rows = []
    day = start
    if league in ('mcbb', 'wcbb'):
        from espn_common import load_name_lookup, fetch_final_games
        lookup, seen = load_name_lookup(league), set()
    elif league == 'cfb':
        from getCFBscores import load_team_names, fetch_games_for_date
        aliases = load_team_names()
    elif league == 'nfl':
        from getNFLscores import load_team_names
        valid = load_team_names('data/nfl.csv')
    elif league == 'wvb':
        from getWVBscores import fetch_matches_for_date, load_team_names
        from elo_updater_wvb import STARTING_ELO
        valid = load_team_names('data/wvb.csv') | set(ratings)

    while day <= end:
        d = day.strftime(DATE_FMT)
        if league == 'wvb':
            matches = fetch_matches_for_date(day, valid)
            matches.sort(key=lambda m: (not m.get('start_time'), m.get('start_time') or ''))
            for m in matches:
                for t in (m['away_team'], m['home_team']):
                    ratings.setdefault(t, STARTING_ELO)
            # Every match of the day gets the ratings from the start of the
            # day, as the predictions page showed them, even when a team
            # plays twice that day.
            start_of_day = dict(ratings)
            for m in matches:
                away, home = m['away_team'], m['home_team']
                a, h = sets_won(m['sets'])
                if m['sets']:
                    rows.append(row(d, away, home, start_of_day[away], start_of_day[home], a, h))
                for x, y in m['sets']:
                    ratings[away], ratings[home] = calculate_new_elo(ratings[away], ratings[home], x, y)
            n = len(matches)
        else:
            if league in ('mcbb', 'wcbb'):
                games = [g[1:] for g in (fetch_final_games(league, day, lookup, seen) or [])]
            elif league == 'cfb':
                games = fetch_games_for_date(day, aliases)
            else:
                games = nfl_games_for_date(day, valid)
            # Same-day games all use the ratings from the start of the day,
            # as the predictions page showed them.
            start_of_day = dict(ratings)
            n = 0
            for away, home, a, h in games:
                if away not in ratings or home not in ratings:
                    continue
                rows.append(row(d, away, home, start_of_day[away], start_of_day[home], a, h))
                ratings[away], ratings[home] = calculate_new_elo(ratings[away], ratings[home], int(a), int(h))
                n += 1
        print(f'{d}: {n} game(s)')
        day += timedelta(days=1)

    total = write_results(league, rows)
    print(f'Wrote {total} game(s) to {results_file(league)}.')
    # Report how close the replay ends up to the live ratings.
    live = load_ratings(f'data/{league}.csv')
    diffs = [abs(live[t] - ratings[t]) for t in live if t in ratings and pd.notna(live[t])]
    if diffs:
        print(f'Replay vs live ratings: mean abs diff {sum(diffs) / len(diffs):.2f}, max {max(diffs):.2f}')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--league', required=True, choices=LEAGUES)
    p.add_argument('--backfill', metavar='START', help='Replay the season from this date, YYYY-MM-DD')
    p.add_argument('--end', help='Last date to replay (default: yesterday)')
    a = p.parse_args()
    if a.backfill:
        end = datetime.strptime(a.end, DATE_FMT) if a.end else datetime.now() - timedelta(days=1)
        backfill(a.league, datetime.strptime(a.backfill, DATE_FMT), datetime(end.year, end.month, end.day))
    else:
        log_daily(a.league)
