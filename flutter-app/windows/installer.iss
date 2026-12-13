; Octopus Windows installer (Inno Setup 6).
; All relative paths below are resolved against the directory of this
; .iss file (flutter-app/windows/).
; Compile:  ISCC.exe flutter-app\windows\installer.iss
; Output:   flutter-app\build\installer\agent-fleet-setup-<version>.exe
; Per-user install into %LOCALAPPDATA%, no UAC prompt.
;
; Built-in Hub: the Release folder contains hub\ (embedded CPython + Hub code,
; built by build_hub_payload.ps1), so [Files] below ships it as-is. The app
; starts it from {app}\hub; its data (keys, database, logs) lives in
; %APPDATA%\Octopus\hub, never in {app}.

; 版本号唯一来源: pubspec.yaml 的 version。
; CI 用 /DAppVersion=<version> /DOutputBaseFilename=agent-fleet-setup-<version> 传入;
; 不传时用下面的 #ifndef 默认值, 本地直接 ISCC 也能编。
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef OutputBaseFilename
  #define OutputBaseFilename "agent-fleet-setup-0.1.0"
#endif

[Setup]
; AppId must stay constant across versions so updates install in place.
AppId={{E54AA968-F2DB-4527-B17F-E579CC0E69CE}
AppName=Octopus
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
AppPublisher=Octopus
DefaultDirName={localappdata}\Octopus
DefaultGroupName=Octopus
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
; 预期行为: 卸载不删 flutter_secure_storage 里的设置和凭据 (远程 Hub 的 tenant key、hub_url 等),
; 也不删内置 Hub 的数据目录 %APPDATA%\Octopus\hub (密钥、数据库、日志), 重装后沿用, 所以不加 [UninstallDelete]。
; {app}\hub 里的文件 (含预编译的 __pycache__) 都是安装器装的, 卸载时照常删除。
Uninstallable=yes
UninstallDisplayName=Octopus
UninstallDisplayIcon={app}\agent_fleet.exe
SetupIconFile=runner\resources\app_icon.ico
OutputDir=..\build\installer
OutputBaseFilename={#OutputBaseFilename}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
; 默认只查 *.exe,*.dll,*.chm; 内置 Hub 的 pythonw.exe 还占着 hub\python 下的 .pyd。
CloseApplicationsFilter=*.exe,*.dll,*.chm,*.pyd
AppMutex=AgentFleetMutex
UsePreviousTasks=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
Type: files; Name: "{app}\*.dll"
; 内置 Hub 整目录替换: 旧版本残留的包 / 模块不能被新 Hub 导入。
Type: filesandordirs; Name: "{app}\hub"

[Files]
Source: "..\build\windows\x64\runner\Release\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; 图标单独一份带版本号的文件名: Windows 图标缓存按路径钉住旧图, 同路径换图不刷新;
; 每版新文件名迫使 Explorer/任务栏重新读图标。
Source: "runner\resources\app_icon.ico"; DestDir: "{app}"; DestName: "octopus-icon-{#AppVersion}.ico"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Octopus"; Filename: "{app}\agent_fleet.exe"; IconFilename: "{app}\octopus-icon-{#AppVersion}.ico"; AppUserModelID: "AgentFleet.Desktop"
Name: "{autodesktop}\Octopus"; Filename: "{app}\agent_fleet.exe"; IconFilename: "{app}\octopus-icon-{#AppVersion}.ico"; AppUserModelID: "AgentFleet.Desktop"; Tasks: desktopicon

[Run]
; 静默更新 (/VERYSILENT) 也要在装完后自动重新打开应用, 所以不加 skipifsilent。
Filename: "{app}\agent_fleet.exe"; Description: "Launch Octopus"; Flags: nowait postinstall

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{E54AA968-F2DB-4527-B17F-E579CC0E69CE}_is1';

function NextVersionPart(var S: String): Integer;
var
  P: Integer;
  Part: String;
begin
  P := Pos('.', S);
  if P = 0 then begin
    Part := S;
    S := '';
  end else begin
    Part := Copy(S, 1, P - 1);
    Delete(S, 1, P);
  end;
  Part := Trim(Part);
  if Pos('-', Part) > 0 then
    Part := Copy(Part, 1, Pos('-', Part) - 1);
  if Pos('+', Part) > 0 then
    Part := Copy(Part, 1, Pos('+', Part) - 1);
  Result := StrToIntDef(Part, 0);
end;

function CompareVersions(A, B: String): Integer;
var
  S1, S2: String;
  N1, N2: Integer;
begin
  S1 := A;
  S2 := B;
  Result := 0;
  while (S1 <> '') or (S2 <> '') do begin
    N1 := NextVersionPart(S1);
    N2 := NextVersionPart(S2);
    if N1 > N2 then begin
      Result := 1;
      Exit;
    end;
    if N1 < N2 then begin
      Result := -1;
      Exit;
    end;
  end;
end;

function InitializeSetup(): Boolean;
var
  Installed: String;
begin
  Result := True;
  if RegQueryStringValue(HKCU, UninstallKey, 'DisplayVersion', Installed) or
     RegQueryStringValue(HKLM, UninstallKey, 'DisplayVersion', Installed) then
    if CompareVersions(Installed, '{#AppVersion}') > 0 then begin
      SuppressibleMsgBox('已安装更高版本的 Octopus (' + Installed + '), 本安装包版本为 {#AppVersion}, 不能降级安装。' +
        '如需降级, 请先卸载当前版本。', mbError, MB_OK, IDOK);
      Result := False;
    end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    { 刷新 Windows 图标缓存, 让任务栏/快捷方式立刻换新图标 (免管理员)。 }
    Exec(ExpandConstant('{sys}\ie4uinit.exe'), '-show', '', SW_HIDE,
      ewNoWait, ResultCode);
  end;
end;
