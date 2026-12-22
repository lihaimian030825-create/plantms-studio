from pathlib import Path
import csv,hashlib,json,os,subprocess,sys,sqlite3

B=Path(__file__).resolve().parent
MAIN=Path(os.getenv('PLANTMS_INSTALL_DIR') or Path(os.getenv('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'Programs' / 'PlantMS Studio')
CONFIG=Path(os.getenv('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'PlantMS Studio' / 'config.json'
CATALOG=Path(os.environ['PLANTMS_KB_DIR']) / 'spectral_libraries' / 'spectral_library_catalog.json'
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
protected={str(p):digest(p) for p in [MAIN/'PlantMS-Studio.exe',CONFIG,CATALOG]}
root=B/'qa-install';profile=B/'qa-profile'
assert not root.exists() and not profile.exists(),'Use a fresh QA directory'
command=[str(B/'PlantMS-Setup-QA.exe'),'/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-',
         '/TASKS=', '/DIR='+str(root),'/LOG='+str(B/'qa-install.log')]
p=subprocess.run(command,timeout=180)
assert p.returncode==0,f'Installer failed: {p.returncode}'
library=profile/'knowledge_base/spectral_libraries'
catalog=json.loads((library/'spectral_library_catalog.json').read_text(encoding='utf-8'))
assert catalog['library_count']==1 and catalog['libraries'][0]['usable_spectra']==600
entry=catalog['libraries'][0]
assert digest(Path(entry['normalized_mgf']))==entry['sha256']
assert all(Path(entry[k]).is_file() for k in ['original_file','source_manifest','attribution_file'])
assert '__LIBRARY_ROOT__' not in json.dumps(catalog)
smoke=profile/'result.json'
env={k:v for k,v in os.environ.items() if not k.startswith(('PLANTMS_','OPENAI_'))}
env.update(PLANTMS_APP_DIR=str(profile),QT_QPA_PLATFORM='offscreen',PYTHONUTF8='1')
with (B/'qa-smoke.log').open('w',encoding='utf-8') as log:
    p=subprocess.run([str(root/'PlantMS-Studio.exe'),'--smoke-test',str(smoke),
        '--smoke-test-gui','--smoke-test-product-flow'],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=180)
assert p.returncode==0,f'First launch failed: {p.returncode}'
result=json.loads(smoke.read_text(encoding='utf-8'))
assert result['application_version']=='0.14.44' and result['product_workflow']['analysis_source_first']
checker=B/'check_installed_libraries.py'
checker.write_text('''from pathlib import Path
import sys,json
root=Path(sys.argv[1]);lib=Path(sys.argv[2]);out=Path(sys.argv[3])
sys.path.insert(0,str(root/'_internal/skill/scripts'))
from run_group_ms_screening import load_references,match_rows,polarity
refs,sources=load_references(list(lib.glob('*.mgf')),[root/'_internal/skill/resources/literature_ms_evidence_v4/literature_ms_evidence.csv'])
counts={r['kind']:r['usable_rows'] for r in sources}
assert counts==dict(public=600,literature=403),counts
for mode in ['POS','NEG']:
 ref=next(r for r in refs if r['match_source']=='public' and polarity(r.get('polarity'))==mode)
 feature=dict(feature_id='TEST_'+mode,feature_mz=str(ref['precursor_mz']),feature_rt='1',mgf_link_status='linked_ms2',top_ms2_fragments=';'.join(str(m)+':100' for m in ref['fragment_masses']),polarity=mode)
 rows=match_rows([feature],refs,10,.06,mode)[0]
 assert any(r['reference_id']==ref['reference_id'] and r['match_source']=='public' for r in rows)
out.write_text(json.dumps(dict(status='passed',usable_library_rows=counts,synthetic_positive_and_negative_match=True,actual_raw_experiment_processed=False),indent=2),encoding='utf-8')
''',encoding='utf-8')
p=subprocess.run([str(root/'PlantMS-Worker.exe'),str(checker),str(root),str(library),str(B/'library_matching_check.json')],
    env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=120)
assert p.returncode==0,p.stdout+'\n'+p.stderr
runtime=json.loads((root/'release-manifest.json').read_text(encoding='utf-8'))
assert all(digest(root/r['path'])==r['sha256'] for r in runtime['files'])
assert protected=={name:digest(Path(name)) for name in protected},'Main user state changed'
database=profile/'knowledge_base/plantms_evidence.sqlite'
with sqlite3.connect(database) as connection:
    assert connection.execute('SELECT COUNT(*) FROM compounds').fetchone()[0]==0
receipt=dict(status='passed',application_version='0.14.44',fresh_profile_install=True,gui_and_workflow_passed=True,
    public_reference_spectra=600,active_literature_rows=403,personal_evidence_database_initially_empty=True,
    private_literature_included=False,main_user_configuration_preserved=True,
    runtime_hashes_verified=True,library_matching_check=json.loads((B/'library_matching_check.json').read_text()))
(B/'INSTALLER_VERIFICATION.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(receipt,ensure_ascii=False))
