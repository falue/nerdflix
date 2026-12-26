#!/usr/bin/env python3
"""
One card per film or series, whatever folders and sources its copies are in.

Title folders are grouped by TMDB id (without a match: by folder name). Movies
whose lengths differ by more than CUT_TOLERANCE are different cuts (theatrical,
director's cut) and stay separate cards side by side. A card shows its best copy,
or the one chosen on the title page; a series takes every episode from the best
copy that has it.

Identical copies (same video file names and sizes, e.g. one taken along) are one
choice: the one on the Take along drive is shown, also when its twin was chosen.

Each item says 'at_home' (on the drive Take along copies to) and 'removable_copy'
(made by Take along or in the internal folder; scripts/takealong.py).
"""

import re
from typing import Dict, List, Set

CUT_TOLERANCE = 0.05  # PAL speed-up makes a copy 4% shorter; real cuts differ more
EDITION = re.compile(r"director'?s[ ._-]cut|extended|theatrical|unrated|uncut|final[ ._-]cut|redux"
                     r"|special[ ._-]edition|ultimate[ ._-]cut", re.IGNORECASE)


def merge(items: List[Dict], preferred: Set[str]) -> List[Dict]:
    """Cards from `items` (processed library items, one per title folder). `preferred`:
    copy keys chosen on title pages. Each card is a copy of its shown item with
    'copies': all its items, best first."""
    groups = {}
    for item in items:
        groups.setdefault((item['type'], item['tmdb_kind'], item.get('tmdb_id') or item['id']), []).append(item)
    cards = []
    for members in groups.values():
        _mark_places(members)
        if members[0]['type'] == 'series':
            cards.append(_series_card(members, preferred))
            continue
        cuts = _cuts(members)
        runtime = (members[0].get('runtime') or 0) * 60
        main = min(cuts, key=lambda cut: abs(_seconds(cut[0]) - runtime)) if runtime else cuts[0]
        for cut in cuts:
            cards.append(movie_card(cut, preferred, main=cut is main, edition=len(cuts) > 1))
    return cards


def movie_card(cut: List[Dict], preferred: Set[str], main: bool = True, edition: bool = False) -> Dict:
    """Card of one cut: its best (or chosen) copy. Another cut than the main one (the
    length TMDB knows) keeps its own watch progress ("<tmdb id>-<minutes>m")."""
    copies = sorted(cut, key=_rank, reverse=True)
    chosen = {_files(c) for c in cut if c['copy'] in preferred}
    card = dict(max(copies, key=lambda item: _files(item) in chosen))
    card['copies'] = copies
    card['choices'] = _choices(copies)
    removable = [c for c in copies if c['removable_copy']]
    card['taken_along'] = any(c['at_home'] for c in copies)
    card['removable'] = bool(removable) and len(removable) < len(copies)  # another copy stays
    card['added_at'] = min((c['added_at'] for c in copies if c.get('added_at')), default=card.get('added_at'))
    minutes = round(_seconds(card) / 60)
    if not main and card.get('tmdb_id') and minutes:
        card['progress_id'] = f"{card['tmdb_id']}-{minutes}m"
    if edition:
        names = ' '.join(c['id'] + ' ' + ' '.join(vf['filename'] for vf in c['video_files']) for c in copies)
        found = EDITION.search(names)
        card['edition'] = re.sub(r'[._-]', ' ', found.group(0)).title() if found else f'{minutes} min version'
    return card


def _series_card(members: List[Dict], preferred: Set[str]) -> Dict:
    """The best (or chosen) copy of a series, with every episode from the chosen copy if
    it has it, else the best file of it; extras (season 0) from one copy, the shown one first."""
    copies = sorted(members, key=_rank, reverse=True)
    chosen = {_files(c) for c in members if c['copy'] in preferred}
    base = max(copies, key=lambda item: (_files(item) in chosen, item.get('episodes_local') or 0))
    chosen_files = set().union(*chosen)
    episodes = {}  # (season, episode) -> (rank, video file)
    home = set()  # episodes on the drive Take along copies to
    removable, elsewhere = set(), set()  # episodes with a copy Take along may remove / with another
    for copy in copies:
        for vf in copy['video_files']:
            if vf.get('season') and vf.get('episode') is not None:
                key = (vf['season'], vf['episode'])
                rank = ((vf['filename'], vf['size']) in chosen_files, vf['quality'], copy['at_home'])
                if key not in episodes or rank > episodes[key][0]:
                    episodes[key] = (rank, vf)
                (removable if copy['removable_copy'] else elsewhere).add(key)
                if copy['at_home']:
                    home.add(key)
    card = dict(base)
    card['copies'] = copies
    card['choices'] = _choices(copies)
    # Episodes Take along can copy; its copy can go if all episodes in it are elsewhere too
    card['away_episodes'] = [f'S{s:02d}E{e:02d}' for s, e in sorted(set(episodes) - home)]
    card['removable'] = bool(removable) and removable <= elsewhere
    extras = next((extras for copy in (base, *copies) if (extras := [vf for vf in copy['video_files'] if not vf.get('season')])), [])
    card['video_files'] = extras + [vf for _, (_, vf) in sorted(episodes.items())]
    card['episodes_local'] = len(episodes)
    card['added_at'] = min((c['added_at'] for c in copies if c.get('added_at')), default=card.get('added_at'))
    return card


def _files(item: Dict) -> frozenset:
    """What makes copies identical: their video files' names and sizes."""
    return frozenset((vf['filename'], vf['size']) for vf in item['video_files'])


def _rank(item: Dict) -> tuple:
    """Best copy first; of identical ones the one on the Take along drive."""
    return quality(item), item['at_home']


def _choices(copies: List[Dict]) -> List[Dict]:
    """The copies to choose from on the title page: the first (best) of each identical set."""
    picks = {}
    for copy in copies:
        picks.setdefault(_files(copy), copy)
    return list(picks.values())


def _mark_places(members: List[Dict]):
    """vf['places']: the drives and folders that have each video file (name and size)."""
    places = {}
    for copy in members:
        for vf in copy['video_files']:
            places.setdefault((vf['filename'], vf['size']), {})[copy['place']] = None
    for copy in members:
        for vf in copy['video_files']:
            vf['places'] = list(places[(vf['filename'], vf['size'])])


def quality(item: Dict) -> list:
    """Rank of a copy by its first main video: height, plays in the browser without
    converting, bitrate, audio channels."""
    vf = next((vf for vf in item['video_files'] if not vf.get('extra')), None)
    return vf['quality'] if vf else []


def _seconds(item: Dict) -> float:
    return sum(vf.get('seconds') or 0 for vf in item['video_files'] if not vf.get('extra'))


def _cuts(members: List[Dict]) -> List[List[Dict]]:
    """Copies of one film split by length; copies of unknown length join the largest cut."""
    known = sorted((m for m in members if _seconds(m)), key=_seconds)
    cuts = []
    for member in known:
        if cuts and _seconds(member) - _seconds(cuts[-1][0]) <= CUT_TOLERANCE * _seconds(member):
            cuts[-1].append(member)
        else:
            cuts.append([member])
    unknown = [m for m in members if not _seconds(m)]
    if not cuts:
        return [unknown]
    max(cuts, key=len).extend(unknown)
    return cuts
