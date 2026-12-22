#define Version "0.14.44"
#define Runtime "<REVIEW_WORKSPACE>\work\distribution_01444\runtime"
#define Seed "<REVIEW_WORKSPACE>\work\distribution_01444\library_seed"
#ifdef VerificationBuild
  #define AppGuid "{{7915BCD1-0C91-47A2-B8B9-E268FB8E5542}"
  #define PackageName "PlantMS-Setup-QA"
  #define Destination "<REVIEW_WORKSPACE>\work\distribution_01444\qa-install"
  #define SeedKB "<REVIEW_WORKSPACE>\work\distribution_01444\qa-profile\knowledge_base"
  #define PackageOutput "<REVIEW_WORKSPACE>\work\distribution_01444"
#else
  #define AppGuid "{{8B4CD56C-1B45-4DD7-937B-9F2B722804B0}"
  #define PackageName "PlantMS-Studio-Setup-0.14.44-PublicLibraries"
  #define Destination "{localappdata}\Programs\PlantMS Studio"
  #define SeedKB "{localappdata}\PlantMS Studio\knowledge_base"
  #define PackageOutput "<REVIEW_WORKSPACE>\outputs"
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
SetupIconFile=<SOURCE_ROOT>\app\assets\plantms-agent.ico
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
