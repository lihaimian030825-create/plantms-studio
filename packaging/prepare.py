from pathlib import Path
import csv,hashlib,json,os,shutil,sys

B=Path(__file__).resolve().parent
OUT=B.parents[1]/'outputs'
SRC=B.parent
INSTALL=Path(os.getenv('PLANTMS_INSTALL_DIR') or Path(os.getenv('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'Programs' / 'PlantMS Studio')
KB=Path(os.environ['PLANTMS_KB_DIR'])
RUNTIME=B/'runtime';DATA=B/'library_seed'
RUNTIME.mkdir(exist_ok=True);DATA.mkdir(exist_ok=True);OUT.mkdir(exist_ok=True)
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
manifest=json.loads((INSTALL/'release-manifest.json').read_text(encoding='utf-8'))
assert manifest['version']=='0.14.44'
for row in manifest['files']:
    rel=Path(row['path'])
    if len(rel.parts)==1 and rel.name.startswith('unins'):continue
    source=INSTALL/rel;assert digest(source)==row['sha256'],f'Changed runtime: {rel}'
    target=RUNTIME/rel;target.parent.mkdir(parents=True,exist_ok=True)
    if not target.exists():os.link(source,target)
    assert digest(target)==row['sha256']
sys.path.insert(0,str(SRC/'app'))
from plantms_agent.release_manifest import build_release_manifest
clean_manifest=build_release_manifest(RUNTIME,'0.14.44')

LIB='MassBank_plant_phenolics-af4252c7ede9'
library=KB/'spectral_libraries'
record=json.loads((library/(LIB+'.library.json')).read_text(encoding='utf-8'))
assert digest(library/(LIB+'.mgf'))==record['sha256']
with (library/(LIB+'.mgf')).open(encoding='utf-8-sig') as f:
    assert sum(line.strip()=='BEGIN IONS' for line in f)==600
for name in [LIB+'.mgf','original/'+LIB+'.mgf',
             'provenance/'+LIB+'/massbank_plant_phenolics_source_records.json',
             'provenance/'+LIB+'/MASSBANK_ATTRIBUTION.txt']:
    target=DATA/name;target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(library/name,target)
record.update(normalized_mgf='__LIBRARY_ROOT__\\'+LIB+'.mgf',
              original_file='__LIBRARY_ROOT__\\original\\'+LIB+'.mgf',
              source_manifest='__LIBRARY_ROOT__\\provenance\\'+LIB+'\\massbank_plant_phenolics_source_records.json',
              attribution_file='__LIBRARY_ROOT__\\provenance\\'+LIB+'\\MASSBANK_ATTRIBUTION.txt')
(DATA/'entry.template').write_text(json.dumps(record,ensure_ascii=True,indent=2),encoding='ascii')
(DATA/'catalog.template').write_text(json.dumps(dict(status='complete_library_catalog',library_count=1,libraries=[record]),ensure_ascii=True,indent=2),encoding='ascii')
literature=RUNTIME/'_internal/skill/resources/literature_ms_evidence_v4/literature_ms_evidence.csv'
sys.path.insert(0,str(RUNTIME/'_internal/skill/scripts'))
from literature_screening_policy import check_library_snapshot,literature_gate_reason
check_library_snapshot(literature,require_manifest=True)
with literature.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
assert len(rows)==403 and all(not literature_gate_reason(row) for row in rows)
inventory=dict(application_version='0.14.44',reference_spectra=600,positive_spectra=342,negative_spectra=258,
    active_literature_screening_rows=403,private_literature_included=False,user_experiments_included=False,
    api_credentials_included=False,third_party_wiff_converter_included=False,
    runtime_files=clean_manifest['file_count'],spectrum_sha256=record['sha256'],
    literature_sha256=digest(literature))
(DATA/'BUNDLED_LIBRARIES.json').write_text(json.dumps(inventory,ensure_ascii=True,indent=2),encoding='ascii')
(B/'library_inventory.json').write_text(json.dumps(inventory,ensure_ascii=False,indent=2),encoding='utf-8')
readme='''PlantMS Studio 0.14.44 - 公开库预填版

新用户安装后自带：600条实验参考谱（正离子342、负离子258），以及403条通过来源核查的文献筛查记录。
记录数不等于不同物质数；这些是当前公开参考库，并不覆盖全部物质。

不包含：开发者的9255条本机私有文献记录、个人实验数据、历史任务、API密钥及活性预测模型。
因此它不是开发者本机全部知识库的复制版。

使用步骤：新建分析 → 数据与样品 → 分析内容 → 核对并启动。
WIFF 转换需要在使用电脑安装或配置 ProteoWizard。高级仪器接口及外部结构工具需按选用功能配置。
联网功能需要用户自行设置连接；本地筛查不需要开发者的账号或密钥。

参考谱自动放在当前用户数据目录的 knowledge_base/spectral_libraries 中。
已有用户的配置、自定义库目录和库目录中的现有文件不会被覆盖；自定义库仍按原配置使用。
实验参考谱的来源和署名文件保留在库目录的 provenance 子目录。
软件卸载不主动删除用户数据目录。
'''
(OUT/'PlantMS-0.14.44-安装与库说明.txt').write_text(readme,encoding='utf-8-sig')
(DATA/'README.txt').write_text(readme,encoding='utf-8-sig')
iss=r'''#define Version "0.14.44"
#define Runtime "__RUNTIME__"
#define Seed "__SEED__"
#ifdef VerificationBuild
  #define AppGuid "{{7915BCD1-0C91-47A2-B8B9-E268FB8E5542}"
  #define PackageName "PlantMS-Setup-QA"
  #define Destination "__QAINSTALL__"
  #define SeedKB "__QAKB__"
  #define PackageOutput "__WORK__"
#else
  #define AppGuid "{{8B4CD56C-1B45-4DD7-937B-9F2B722804B0}"
  #define PackageName "PlantMS-Studio-Setup-0.14.44-PublicLibraries"
  #define Destination "{localappdata}\Programs\PlantMS Studio"
  #define SeedKB "{localappdata}\PlantMS Studio\knowledge_base"
  #define PackageOutput "__OUT__"
#endif
[Setup]
AppId={#AppGuid}
AppName=PlantMS Studio
AppVersion={#Version}
AppPublisher=PlantMS
DefaultDirName={#Destination}
DefaultGroupName=PlantMS Studio
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#PackageOutput}
OutputBaseFilename={#PackageName}
SetupIconFile=__ICON__
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\PlantMS-Studio.exe
VersionInfoVersion=0.14.44.0
VersionInfoProductVersion=0.14.44
InfoBeforeFile={#Seed}\README.txt
#ifdef VerificationBuild
Uninstallable=no
CreateUninstallRegKey=no
#endif
[Tasks]
Name: "desktopicon"; Description: "Create desktop shortcut"; Flags: checkedonce
[Files]
Source: "{#Runtime}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Seed}\*.mgf"; DestDir: "{code:LibraryRoot}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#Seed}\original\*"; DestDir: "{code:LibraryRoot}\original"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#Seed}\provenance\*"; DestDir: "{code:LibraryRoot}\provenance"; Flags: recursesubdirs createallsubdirs onlyifdoesntexist uninsneveruninstall
Source: "{#Seed}\BUNDLED_LIBRARIES.json"; DestDir: "{code:LibraryRoot}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#Seed}\README.txt"; DestDir: "{app}"; DestName: "LIBRARIES-README.txt"; Flags: ignoreversion
Source: "{#Seed}\catalog.template"; Flags: dontcopy
Source: "{#Seed}\entry.template"; Flags: dontcopy
[Icons]
#ifndef VerificationBuild
Name: "{group}\PlantMS Studio"; Filename: "{app}\PlantMS-Studio.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\PlantMS Studio"; Filename: "{app}\PlantMS-Studio.exe"; WorkingDir: "{app}"; Tasks: desktopicon
#endif
[Run]
Filename: "{app}\PlantMS-Studio.exe"; Description: "Launch PlantMS Studio"; Flags: nowait postinstall skipifsilent
[Code]
function LibraryRoot(Param: String): String;
begin
  Result := ExpandConstant('{#SeedKB}') + '\spectral_libraries';
end;

function JsonEscape(Value: String): String;
begin
  StringChangeEx(Value, '\', '\\', True);
  StringChangeEx(Value, '"', '\"', True);
  Result := Value;
end;

procedure WriteCatalog(TemplateName, DestinationName: String);
var
  Text: AnsiString;
  Contents, Target: String;
begin
  Target := LibraryRoot('') + '\' + DestinationName;
  if FileExists(Target) then exit;
  ExtractTemporaryFile(TemplateName);
  if not LoadStringFromFile(ExpandConstant('{tmp}\') + TemplateName, Text) then
    RaiseException('Unable to load reference-library catalog');
  Contents := String(Text);
  StringChangeEx(Contents, '__LIBRARY_ROOT__', JsonEscape(LibraryRoot('')), True);
  if not SaveStringToFile(Target, UTF8Encode(Contents), False) then
    RaiseException('Unable to save reference-library catalog');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then begin
    WriteCatalog('catalog.template', 'spectral_library_catalog.json');
    WriteCatalog('entry.template', 'MassBank_plant_phenolics-af4252c7ede9.library.json');
  end;
end;
'''
for k,v in {'__RUNTIME__':RUNTIME,'__SEED__':DATA,'__QAINSTALL__':B/'qa-install',
            '__QAKB__':B/'qa-profile/knowledge_base','__WORK__':B,'__OUT__':OUT,
            '__ICON__':SRC/'app/assets/plantms-agent.ico'}.items():iss=iss.replace(k,str(v))
(B/'PlantMS-PublicLibraries.iss').write_text(iss,encoding='utf-8-sig')
print(json.dumps(inventory,ensure_ascii=False))
