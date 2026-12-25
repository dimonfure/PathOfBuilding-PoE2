; Builds a per-user installer for the Russian edition: ISCC.exe installer\PoB-PoE2-RU.iss
; Layout matches the repository and the official PoB install: runtime\ + src\ + tools\guide_sync.
#define AppName "Path of Building PoE2 (RU)"
#define AppVersion "0.28.1-ru"
; Inno treats {space} as a constant. "{{" emits a literal "{", so the installed file stays Path{space}of{space}Building-PoE2.exe.
#define AppExe "runtime\Path{{space}of{{space}Building-PoE2.exe"
#define Src ".."

[Setup]
AppId={{D03A2642-05E7-47B3-82CB-B97C181CA0B5}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher="Path of Building Community + русская локализация"
DefaultDirName={autopf}\PoB-PoE2-RU
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist\installer
OutputBaseFilename=PoB-PoE2-RU-Setup-{#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
CloseApplications=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Ship the repository layout. User guides, API keys and caches stay in Documents.
; src\* includes src\L10n\ru_exact.tsv, ru_stats.tsv and guide_translation_instructions.txt (LLM rules for guide_sync).
Source: "{#Src}\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs; \
  Excludes: "imgui.ini,*.log,.git,.git\*"
Source: "{#Src}\src\*"; DestDir: "{app}\src"; Flags: ignoreversion recursesubdirs createallsubdirs; \
  Excludes: "\Export,\Export\*,\Builds,\Builds\*,\poe_api_response.json,Settings.xml,_SimpleGraphic.def.lua,HeadlessWrapper.lua,luacov.stats.out,\Data\Guides\*,.git,.git\*"
Source: "{#Src}\manifest.xml"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\changelog.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\help.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\LICENSE.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Src}\tools\guide_sync\*"; DestDir: "{app}\tools\guide_sync"; Flags: ignoreversion recursesubdirs createallsubdirs; \
  Excludes: "config.json,guides.json,translation_cache.json,.progress.txt,.paste.txt,sync.log,*.bak,__pycache__,__pycache__\*,tests,tests\*,*.pyc,.git,.git\*,\browser_extension,\browser_extension\*,\browser_profile,\browser_profile\*"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}\runtime"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}\runtime"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; WorkingDir: "{app}\runtime"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\runtime\imgui.ini"
Type: files; Name: "{app}\src\poe_api_response.json"
