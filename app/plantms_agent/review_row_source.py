"""Re-readable streaming view for large review tables; small files stay cached."""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from typing import Iterator, Callable


class ReviewRowFile:
    def __init__(self, path: Path) -> None:
        self.path = path

    def __iter__(self) -> Iterator[dict[str,str]]:
        with self.path.open("r",encoding="utf-8-sig",newline="") as handle:
            yield from csv.DictReader(handle)


def preview_rows(rows, predicate: Callable[[dict],bool], search: str, keys: tuple[str,...], limit: int = 200, offset: int = 0):
    selected, count = [], 0
    for row in rows:
        if not predicate(row) or (search and search not in " ".join(str(row.get(key) or "") for key in keys).lower()):
            continue
        count += 1
        if count > offset and len(selected) < limit:
            selected.append(row)
    return selected, count


def current_run_rows(rows, show_history=False):
    """Keep current successful results and newer/active attempts visible.

    This is only a view: it never archives, deletes, or edits a run.
    Different raw paths, polarities and plant parts stay independent.
    """
    groups=defaultdict(list)
    for row in rows:
        request=row.get('request') or {}
        raw=str(request.get('raw_file') or '').replace('\\','/').casefold()
        key=(raw,str(request.get('polarity') or '').upper(),str(request.get('plant_part') or '').casefold())
        if not raw:key=('no_source',row.get('run_id'))
        groups[key].append(row)
    current=set()
    timestamp=lambda row:float(row.get('created_at') or row.get('updated_at') or 0)
    for versions in groups.values():
        completed=[r for r in versions if r.get('status')=='complete']
        latest=max(completed,key=timestamp) if completed else None
        if latest:current.add(latest['run_id'])
        attempts=sorted(versions,key=timestamp,reverse=True)
        if attempts and (latest is None or timestamp(attempts[0])>timestamp(latest)):
            current.add(attempts[0]['run_id'])
        current.update(r['run_id'] for r in versions if r.get('status') in
                       {'created','running','paused_review','needs_user'})
    result=[]
    for row in rows:
        is_current=row.get('run_id') in current
        if show_history or is_current:
            result.append({**row,'_current_version':is_current})
    return result,len(rows)-len(current)


def group_review_peaks(rows, mode, predicate, search='', keys=()):
    """One chromatographic feature per row, with evidence kept in its detail."""
    grouped=defaultdict(list)
    for index,row in enumerate(rows):
        grouped[row.get('feature_id') or row.get('candidate_id') or ('missing_id',index)].append(row)
    result=[]
    for fid,members in grouped.items():
        eligible=[r for r in members if predicate(r)]
        if mode=='可回查峰' and not eligible:continue
        if mode=='待核峰' and eligible:continue
        if search and not any(search in ' '.join(str(r.get(k) or '') for k in keys).lower() for r in members):continue
        representative=(eligible or members)[0]
        names=sorted({str(r.get('candidate_name') or '').strip() for r in members if r.get('candidate_name')})
        result.append({**representative,'_peak_members':members,'_peak_name_count':len(names),
                       '_peak_evidence_count':len(members),'_peak_retraceable':bool(eligible),
                       '_peak_names':names})
    return result
