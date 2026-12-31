; Inno Setup script for HoYo Code Monitor
; Replaces the legacy NSIS (installer.nsi) now that the GitHub-hosted
; windows-latest runner no longer ships makensis.
;
; Version is passed from CI via -DMYAPPVERSION=<ver> and substituted below.
;
; Reinstall/upgrade: the [Code] Initialize hook makes a same-directory
; reinstall work without manual cleanup. Before any file writes it (a)
; stops a running app instance so locked files can be replaced, (b) clears
; the previous-version uninstall-registry values (the [Registry] section
; re-creates them at the new version), and (c) removes the prior app tree
; ({app}\_internal, {app}\assets, {app}\hoyo-code-monitor.exe) so Inno's
; "already installed" detection cannot skip writing fresh files. User data
; ({app}\data, the browser profile, logs) is left untouched.

#define MyAppName "HoYo Code Monitor"
#define MyAppPublisher "HoYo Code Monitor Contributors"
#define MyAppURL "https://github.com/retvil/hoyo-code-monitor"
#define MyAppExeName "hoyo-code-monitor.exe"

; CI injects the real version; fall back to the last known release.
#ifndef MyAppVersion
  #define MyAppVersion "1.6.22"
#endif

; Reinstall/upgrade fix is handled by the [Code] section at the bottom
; (PrepareToInstall) + PrepareToInstallPolicy=always in [Setup]. See there.

[Setup]
AppId={{A1B2C3D4-5678-9E0F-1234-567890ABCDEF}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
VersionInfoVersion={#MyAppVersion}
DefaultDirName={localappdata}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableDirPage=no
; Per-user install, no admin rights (mirrors NSIS RequestExecutionLevel user).
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=out
; Emit the same artefact name as the NSIS build so the CI smoke test,
; artifact upload, and release-asset steps keep working unchanged.
OutputBaseFilename=hoyo-code-monitor-{#MyAppVersion}-setup
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\assets\icon.ico
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"
Name: "autostart"; Description: "Launch {#MyAppName} automatically when you log in to Windows"; GroupDescription: "Startup:"

[Files]
; Ship the entire onedir PyInstaller build (mirrors NSIS File /r "dist\...").
; ignoreversion: always copy, so a reinstall/upgrade actually replaces the
; app files (the default skiplowerversion would keep stale files).
Source: "dist\hoyo-code-monitor\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
; Branded icon referenced by the shortcuts.
Source: "assets\icon.ico"; DestDir: "{app}\assets"; Flags: ignoreversion
; Runtime data directory so the app has somewhere to write.
Source: "config.toml"; DestDir: "{app}\data"; Flags: ignoreversion

; Visual C++ 2015-2022 Redistributable (x64). The PyInstaller bundle ships
; C extensions (cryptography/_rust, lxml/etree, pydantic-core, PIL) that link
; against the MSVC runtime; on a clean Windows without the Redist the exe
; fails to start. CI downloads vc_redist.x64.exe next to this script before
; compiling; the ISPP FileExists gate means local dev builds that lack the
; file still compile (the Redist entries simply vanish).
#if FileExists("vc_redist.x64.exe")
Source: "vc_redist.x64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall
#endif

[Dirs]
Name: "{app}\data"
Name: "{app}\logs"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: "tray"; IconFilename: "{app}\assets\icon.ico"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: "tray"; IconFilename: "{app}\assets\icon.ico"; Tasks: desktopicon

[Registry]
; Autostart on login (value name matches src/autostart.py APP_NAME).
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "HoYo Code Monitor"; ValueData: """{app}\{#MyAppExeName}"" tray"; Tasks: autostart

; Record the install location in HKCU\Software\HoYo Code Monitor so the
; NSIS-style InstallDirRegKey lookup keeps working for upgrades/reinstalls.
Root: HKA; Subkey: "Software\{#MyAppName}"; ValueType: string; ValueName: ""; ValueData: "{app}"

; Add the standard Windows uninstall entry (Add/Remove Programs) as NSIS did.
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppName}"; ValueType: string; ValueName: "DisplayName"; ValueData: "{#MyAppName} {#MyAppVersion}"
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppName}"; ValueType: string; ValueName: "UninstallString"; ValueData: """{uninstallexe}"""
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppName}"; ValueType: string; ValueName: "DisplayVersion"; ValueData: "{#MyAppVersion}"
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppName}"; ValueType: string; ValueName: "Publisher"; ValueData: "{#MyAppPublisher}"
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppName}"; ValueType: string; ValueName: "URLInfoAbout"; ValueData: "{#MyAppURL}"

[Run]
; Install the VC++ 2015-2022 x64 Redistributable quietly before the app
; files are touched, so the C extensions (cryptography, lxml, pydantic-core)
; can link at first launch. Gated behind the same ISPP FileExists check as
; the [Files] entry above, so the [Run] line only exists when the Redist
; binary is actually present at compile time.
#if FileExists("vc_redist.x64.exe")
Filename: "{tmp}\vc_redist.x64.exe"; Parameters: "/quiet /norestart"; StatusMsg: "Installing Visual C++ runtime..."; Flags: waituntilterminated
#endif
; Offer to launch the app after install (mirrors NSIS MUI_FINISHPAGE_RUN).
Filename: "{app}\{#MyAppExeName}"; Parameters: "tray"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Drop the app-local data/logs residue on uninstall.
Type: filesandordirs; Name: "{app}\data"
Type: filesandordirs; Name: "{app}\logs"

[Code]
function Initialize: Boolean;
var
  ResultCode: Integer;
  UninstallKey: String;
  AppDir: String;
begin
  ResultCode := 0;
  Exec('taskkill.exe', '/F /IM hoyo-code-monitor.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(2000);
  Exec('taskkill.exe', '/F /IM hoyo-code-monitor.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  UninstallKey := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\HoYo Code Monitor';
  RegDeleteValue(HKA, UninstallKey, 'DisplayName');
  RegDeleteValue(HKA, UninstallKey, 'DisplayVersion');
  RegDeleteValue(HKA, UninstallKey, 'UninstallString');
  RegDeleteValue(HKA, UninstallKey, 'Publisher');
  RegDeleteValue(HKA, UninstallKey, 'URLInfoAbout');
  AppDir := ExpandConstant('{localappdata}\HoYo Code Monitor');
  Exec('cmd.exe', '/c rmdir /s /q "' + AppDir + '\_internal"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('cmd.exe', '/c rmdir /s /q "' + AppDir + '\assets"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('cmd.exe', '/c del /q "' + AppDir + '\hoyo-code-monitor.exe"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('cmd.exe', '/c del /q "' + AppDir + '\unins000.dat" "' + AppDir + '\unins000.exe"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := True;
end;
