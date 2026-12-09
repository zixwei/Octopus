; Agent Fleet Windows installer (Inno Setup 6).
; All relative paths below are resolved against the directory of this
; .iss file (flutter-app/windows/).
; Compile:  ISCC.exe flutter-app\windows\installer.iss
; Output:   flutter-app\build\installer\agent-fleet-setup-0.1.0.exe
; Per-user install into %LOCALAPPDATA%, no UAC prompt.

[Setup]
; AppId must stay constant across versions so updates install in place.
AppId={{E54AA968-F2DB-4527-B17F-E579CC0E69CE}
AppName=Agent Fleet
AppVersion=0.1.0
AppPublisher=Agent Fleet
DefaultDirName={localappdata}\Agent Fleet
DefaultGroupName=Agent Fleet
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
Uninstallable=yes
UninstallDisplayName=Agent Fleet
UninstallDisplayIcon={app}\agent_fleet.exe
SetupIconFile=runner\resources\app_icon.ico
OutputDir=..\build\installer
OutputBaseFilename=agent-fleet-setup-0.1.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Files]
Source: "..\build\windows\x64\runner\Release\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Agent Fleet"; Filename: "{app}\agent_fleet.exe"
Name: "{autodesktop}\Agent Fleet"; Filename: "{app}\agent_fleet.exe"

[Run]
Filename: "{app}\agent_fleet.exe"; Description: "Launch Agent Fleet"; Flags: nowait postinstall skipifsilent
