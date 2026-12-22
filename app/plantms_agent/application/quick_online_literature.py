"""Optional bounded metadata discovery, independent of scientific matching."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from .run_lock import RunBusyError, run_operation_lock
from .run_repository import RunRepository

FIELDS = ['candidate_name', 'feature_id', 'query', 'doi', 'doi_url', 'title', 'journal', 'year',
          'source', 'evidence_use', 'chemical_evidence_extracted']
MAX_QUERIES = 10
MAX_SECONDS = 90

def write_json(path, value):
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

def fetch_items(query, timeout):
    url = 'https://api.crossref.org/works?' + urllib.parse.urlencode({
        'query.bibliographic': query, 'rows': '3',
        'select': 'DOI,title,container-title,published,URL,type'})
    request = urllib.request.Request(url, headers={'User-Agent': 'PlantMS-Studio/0.14 (optional literature discovery)',
                                                 'Accept': 'application/json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content_type = str(response.headers.get('Content-Type', '')).lower()
        if 'json' not in content_type:
            raise ValueError('non_json_response_requires_manual_check')
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError('response_size_limit')
        payload = json.loads(raw)
    return payload.get('message', {}).get('items', [])

def bounded_fetch(fetch, query, timeout):
    """Bound the caller even when DNS or a trickle response defeats socket timeout.

    The read-only request thread is daemonized; a timed-out request cannot write
    project files, acquire a project lease, or schedule another request.
    """
    done = threading.Event()
    outcome = {}
    def request():
        try:
            outcome['items'] = fetch(query, timeout)
        except Exception as exc:
            outcome['exception'] = exc
        finally:
            done.set()
    threading.Thread(target=request, daemon=True, name='plantms-public-metadata-request').start()
    if not done.wait(timeout):
        raise TimeoutError('online_request_deadline')
    if 'exception' in outcome:
        raise outcome['exception']
    return outcome['items']

class QuickOnlineLiterature:
    _threads = {}
    _guard = threading.Lock()

    def __init__(self, run_root):
        self.repository = RunRepository(run_root)

    def directory(self, run_id):
        return self.repository.run_dir(run_id) / 'quick_online_literature'

    def _key(self, run_id):
        return str(self.directory(run_id).absolute())

    def is_running(self, run_id):
        with self._guard:
            thread = self._threads.get(self._key(run_id))
            return thread is not None and thread.is_alive()

    def start(self, run_id):
        with self._guard:
            key = self._key(run_id)
            previous = self._threads.get(key)
            if previous is not None and previous.is_alive():
                return False
            thread = threading.Thread(target=self.run, args=(run_id,), daemon=True,
                                      name='plantms-optional-literature')
            self._threads[key] = thread
            thread.start()
            return True

    def read_status(self, run_id):
        path = self.directory(run_id) / 'status.json'
        try:
            payload = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(payload, dict) or not isinstance(payload.get('status'), str):
                raise ValueError('invalid_online_status')
            payload['result_rows'] = max(0, int(payload.get('result_rows', 0)))
            if payload.get('status') in {'queued', 'running'} and not self.is_running(run_id):
                payload['status'] = 'interrupted'
            return payload
        except (OSError, ValueError, TypeError):
            return {'status': 'not_started'}

    def run(self, run_id, *, fetch=fetch_items, clock=time.monotonic):
        # Never mutate run status, matching CSV, final manifests or shared libraries.
        directory = self.directory(run_id)
        payload = {'status': 'running', 'result_rows': 0, 'queries_done': 0,
                   'query_limit': MAX_QUERIES, 'time_limit_seconds': MAX_SECONDS,
                   'chemical_evidence_extracted': False, 'output': '', 'errors': [],
                   'statement': '仅联网文献线索，未提取MS字段，不参与匹配或确证。'}
        owned_output = False
        try:
            self.repository._safe_archive_dir(run_id)
            with run_operation_lock(self.repository.run_dir(run_id)):
                record = self.repository.load(run_id)
                if record.status != 'complete' or record.request.analysis_profile != 'group_ms_match' or record.request.run_mode != 'final_pipeline':
                    return
                if directory.is_symlink() or (directory.exists() and getattr(directory.lstat(), 'st_file_attributes', 0) & 0x400):
                    raise ValueError('online_output_directory_is_link')
                directory.mkdir(exist_ok=True)
                owned_output = True
                write_json(directory / 'status.json', payload)
                source = Path(record.request.analysis_dir) / 'group_ms_pipeline_v1/group_ms_matches.csv'
                source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
                payload['matching_source_sha256'] = source_hash
                candidates = []
                seen = set()
                with source.open(encoding='utf-8-sig', newline='') as handle:
                    for row in csv.DictReader(handle):
                        name = str(row.get('candidate_name') or '').strip()
                        if not name or name.lower() in seen or name.lower().startswith(('unknown', 'unidentified')):
                            continue
                        seen.add(name.lower())
                        candidates.append((name[:300], row.get('feature_id', '')))
                        if len(candidates) >= MAX_QUERIES:
                            break
                if not candidates:
                    candidates = [('', '')]  # One sample-level query; never invent an annotation.
                results = []
                seen_dois = set()
                started = clock()
                terminal = 'complete'
                for name, feature in candidates:
                    remaining = MAX_SECONDS - (clock() - started)
                    if remaining <= 0:
                        terminal = 'time_limit'
                        break
                    query = ' '.join(filter(None, [name, record.request.plant[:200], record.request.plant_part[:100], 'LC-MS/MS']))
                    try:
                        items = bounded_fetch(fetch, query, min(8.0, remaining))
                    except urllib.error.HTTPError as exc:
                        terminal = 'manual_access_required' if exc.code in {401, 403} else 'rate_limited' if exc.code == 429 else 'network_unavailable'
                        payload['errors'].append({'http_status': exc.code, 'query': query})
                        break  # No CAPTCHA bypass, retry, proxy switching or automated login.
                    except (OSError, ValueError, TypeError) as exc:
                        terminal = 'manual_access_required' if str(exc) == 'non_json_response_requires_manual_check' else 'network_unavailable'
                        payload['errors'].append({'type': type(exc).__name__, 'query': query})
                        break
                    for item in items[:3]:
                        if not isinstance(item, dict):
                            continue
                        doi = str(item.get('DOI') or '').strip().lower()
                        if not doi.startswith('10.') or '/' not in doi or any(c.isspace() for c in doi) or (name, doi) in seen_dois:
                            continue
                        seen_dois.add((name, doi))
                        parts = item.get('published', {}).get('date-parts', [])
                        results.append({'candidate_name': name, 'feature_id': feature, 'query': query,
                            'doi': doi, 'doi_url': 'https://doi.org/' + doi,
                            'title': ' '.join(item.get('title') or []),
                            'journal': ' '.join(item.get('container-title') or []),
                            'year': str(parts[0][0]) if parts and parts[0] else '',
                            'source': 'Crossref', 'evidence_use': 'discovery_only_not_ms_evidence',
                            'chemical_evidence_extracted': 'false'})
                    payload.update(queries_done=payload['queries_done'] + 1, result_rows=len(results))
                    write_json(directory / 'status.json', payload)
                    if clock() - started < MAX_SECONDS:
                        time.sleep(min(0.25, max(0, MAX_SECONDS - (clock() - started))))
                if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
                    raise ValueError('matching_source_changed')
                output = directory / 'online_literature_candidates.csv'
                temporary = output.with_name(output.name + '.' + uuid.uuid4().hex + '.tmp')
                try:
                    with temporary.open('w', encoding='utf-8-sig', newline='') as handle:
                        writer = csv.DictWriter(handle, fieldnames=FIELDS)
                        writer.writeheader()
                        # Keep exported spreadsheet text inert, including external metadata.
                        writer.writerows({k: "'" + str(v) if str(v).startswith(('=', '+', '-', '@')) else v for k, v in row.items()} for row in results)
                    os.replace(temporary, output)
                finally:
                    temporary.unlink(missing_ok=True)
                payload.update(status=terminal, result_rows=len(results), output=str(output),
                               updated_at=time.time())
                write_json(directory / 'status.json', payload)
        except RunBusyError:
            return  # A different worker owns the project; never change its files.
        except Exception as exc:
            # Optional discovery cannot mark a completed local analysis failed.
            if owned_output and directory.is_dir() and not directory.is_symlink() and not getattr(directory.lstat(), 'st_file_attributes', 0) & 0x400:
                payload.update(status='failed', output='', errors=[{'type': type(exc).__name__}])
                try:
                    write_json(directory / 'status.json', payload)
                except OSError:
                    pass
