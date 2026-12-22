"""Bounded public-metadata discovery. Never downloads publisher full text."""
from __future__ import annotations
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date

SPECIES = {
    'blueberry': ('蓝莓', '(blueberry OR blueberries OR "Vaccinium corymbosum" OR "Vaccinium angustifolium")'),
    'raspberry': ('树莓', '(raspberry OR raspberries OR "Rubus idaeus")'),
    'strawberry': ('草莓', '(strawberry OR strawberries OR Fragaria)'),
    'blackberry': ('黑莓', '(blackberry OR blackberries OR "Rubus fruticosus")'),
    'cranberry': ('蔓越莓', '(cranberry OR cranberries OR "Vaccinium macrocarpon")'),
    'blackcurrant': ('黑加仑', '(blackcurrant OR "black currant" OR "Ribes nigrum")'),
}
MS_TERMS = '("mass spectrometry" OR "LC-MS" OR "UHPLC" OR "HPLC-MS" OR "MS/MS" OR metabolomics)'
FRUIT_TERMS = '(fruit OR fruits OR berry OR berries OR peel OR pulp OR seed OR seeds OR pomace)'


class HumanActionRequired(RuntimeError):
    pass


def fetch_metadata(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'PlantMS-Literature-Discovery/1.0', 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=18) as response:
            content = response.read(8_000_001)
            if len(content) > 8_000_000:
                raise ValueError('metadata_response_too_large')
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 429):
            raise HumanActionRequired(f'HTTP {exc.code}: {url}') from exc
        raise
    lowered = content[:4000].lower()
    if any(token in lowered for token in (b'recaptcha', b'captcha', b'cloudflare', b'verify you are human')):
        raise HumanActionRequired(url)
    return json.loads(content)


def normalize_doi(value):
    return re.sub(r'^https?://(?:dx\.)?doi\.org/', '', str(value or '').strip(), flags=re.I).lower()


def discover(provider, limit=30):
    rows, queries, errors = [], [], []
    stopped = False
    for species, (label, expression) in SPECIES.items():
        if stopped:
            break
        query = f'{expression} AND {FRUIT_TERMS} AND {MS_TERMS}'
        if provider == 'Europe PMC':
            params = {'query': query + f' AND FIRST_PDATE:[1900-01-01 TO {date.today().isoformat()}]', 'format': 'json', 'resultType': 'core', 'pageSize': limit}
            url = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search?' + urllib.parse.urlencode(params)
        else:
            query = f'{species} fruit LC-MS MS/MS metabolite identification'
            params = {'query.bibliographic': query, 'rows': limit, 'filter': f'type:journal-article,until-pub-date:{date.today().isoformat()}'}
            url = 'https://api.crossref.org/works?' + urllib.parse.urlencode(params)
        try:
            result = fetch_metadata(url)
            hits = result.get('resultList', {}).get('result', []) if provider == 'Europe PMC' else result['message']['items']
            queries.append({'provider': provider, 'species': species, 'query': query, 'url': url, 'returned': len(hits), 'total_hits': result.get('hitCount') if provider == 'Europe PMC' else result['message'].get('total-results')})
            for hit in hits:
                if provider == 'Europe PMC':
                    doi = normalize_doi(hit.get('doi'))
                    title = hit.get('title', '')
                    journal = hit.get('journalInfo', {}).get('journal', {}).get('title', '')
                    year = hit.get('pubYear', '')
                    pmcid = hit.get('pmcid', '')
                    authors = hit.get('authorString', '')
                    abstract = hit.get('abstractText', '')
                    oa = hit.get('isOpenAccess') == 'Y'
                    access = 'open_access_metadata_flag' if oa else 'institution_or_manual_review'
                else:
                    doi = normalize_doi(hit.get('DOI'))
                    title = '; '.join(hit.get('title', []))
                    journal = '; '.join(hit.get('container-title', []))
                    dates = hit.get('published', {}).get('date-parts', [[]])[0]
                    year = dates[0] if dates else ''
                    pmcid = ''
                    authors = '; '.join((a.get('given', '') + ' ' + a.get('family', '')).strip() for a in hit.get('author', []))
                    abstract = hit.get('abstract', '')
                    access = 'license_and_institution_check_required'
                if not title:
                    continue
                rows.append({'record_id': hashlib.sha256((doi or title.lower()).encode()).hexdigest()[:24], 'doi': doi, 'title': title, 'journal': journal, 'year': year, 'authors': authors, 'pmcid': pmcid, 'abstract': abstract, 'species': label, 'query_species': species, 'providers': provider, 'access_status': access, 'review_status': 'metadata_candidate_not_ms_evidence', 'reference_url': 'https://doi.org/' + doi if doi else ('https://europepmc.org/article/MED/' + str(hit.get('id', '')) if provider == 'Europe PMC' and hit.get('source') == 'MED' else ''), 'source_query_url': url})
        except HumanActionRequired as exc:
            errors.append({'provider': provider, 'species': species, 'status': 'paused_human_action_required', 'detail': str(exc)})
            stopped = True  # No retry, alternate endpoint or provider used to bypass this block.
        except (OSError, ValueError, KeyError) as exc:
            errors.append({'provider': provider, 'species': species, 'status': 'metadata_request_failed', 'detail': str(exc)})
        time.sleep(1.0)
    return rows, queries, errors


def discover_berries(output_path, limit=30):
    if not 1 <= limit <= 100:
        raise ValueError('page_size_out_of_bounds')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda name: discover(name, limit), ['Europe PMC', 'Crossref']))
    combined, queries, errors = {}, [], []
    for rows, source_queries, source_errors in results:
        queries.extend(source_queries)
        errors.extend(source_errors)
        for row in rows:
            key = row['doi'] or row['record_id']
            if key not in combined:
                combined[key] = row
            else:
                existing = combined[key]
                for field in ('species', 'query_species', 'providers'):
                    existing[field] = '; '.join(sorted(set(existing[field].split('; ') + row[field].split('; '))))
                for field in ('abstract', 'pmcid'):
                    if not existing[field]:
                        existing[field] = row[field]
    records = list(combined.values())
    payload = {'version': 1, 'created_at': datetime.now().isoformat(timespec='seconds'), 'records': records, 'queries': queries, 'errors': errors, 'candidate_count': len(records), 'new_ms_evidence_rows': 0, 'fulltext_downloads': 0, 'institution_downloads': 0, 'pagination_complete': False, 'scope': 'fruit-related metadata discovery; species relevance and MS table content not yet verified'}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix('.tmp')
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(output_path)
    return payload
