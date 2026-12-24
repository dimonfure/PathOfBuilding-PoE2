; Builds a per-user installer for the Russian edition: ISCC.exe installer\PoB-PoE2-RU.iss
#define AppName "Path of Building PoE2 (RU)"
#define AppVersion "0.27.0-ru"
#define AppExe "Path of Building-PoE2.exe"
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
OutputDir=..\..\..\PoB-PoE2-RU-Installer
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
; Personal data (poe_api_response.json, imgui.ini), dev tools and the original PoB uninstaller stay out of the package
Source: "{#Src}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; \
  Excludes: "\tools,\poe_api_response.json,\imgui.ini,\Uninstall.exe,\first.run,*.log"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\imgui.ini"
Type: files; Name: "{app}\poe_api_response.json"

