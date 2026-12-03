; Folio PDF - Windows installer (Inno Setup 6). Built by packaging\build.ps1:
;   ISCC.exe /DAppVersion=1.0.0 /DSourceDir=<PyInstaller output>\Folio packaging\folio.iss
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "dist\Folio"
#endif
#define AppName "Folio PDF"
#define AppExe "Folio.exe"
#define RegName "Folio PDF"

[Setup]
AppId={{6C2D3F1E-8B7A-4C59-9E21-5F0A7B3C1D42}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Folio
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} Setup
; per-user install by default (no administrator rights needed); "Install for all users" is offered
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\Folio
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputBaseFilename=Folio-Setup-{#AppVersion}
SetupIconFile=build\folio.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
LicenseFile=..\LICENSE
WizardStyle=modern
WizardImageFile=build\wizard-large.bmp
WizardSmallImageFile=build\wizard-small.bmp
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
ChangesAssociations=yes
ChangesEnvironment=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
PdfAssoc=Offer Folio for opening PDF files
FileTypes=File types:
AddToPath=Add the folio-cli command-line tool to PATH
CommandLine=Command line:
ChooseDefault=Make Folio the default PDF app (opens Windows Settings)

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "pdfassoc"; Description: "{cm:PdfAssoc}"; GroupDescription: "{cm:FileTypes}"
Name: "addtopath"; Description: "{cm:AddToPath}"; GroupDescription: "{cm:CommandLine}"; Flags: unchecked

[InstallDelete]
; files of an older version that a new build no longer ships
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "Folio.PDF"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "Folio.PDF"

[Registry]
; ProgID used for "Open with" and Default apps
Root: HKA; Subkey: "Software\Classes\Folio.PDF"; ValueType: string; ValueName: ""; ValueData: "PDF Document"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Folio.PDF\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe},0"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Folio.PDF\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "Folio.PDF"; ValueData: ""; Flags: uninsdeletevalue; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#AppName}"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: pdfassoc
; registration for Settings > Apps > Default apps
Root: HKA; Subkey: "Software\Folio"; Flags: uninsdeletekeyifempty; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Folio\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "{#AppName}"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Folio\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "Fast PDF reader and editor with OCR"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Folio\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "Folio.PDF"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "{#RegName}"; ValueData: "Software\Folio\Capabilities"; Flags: uninsdeletevalue; Tasks: pdfassoc
; "Folio" in the Run dialog (Win+R)
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\{#AppExe}"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe}"; Flags: uninsdeletekey
; folio-cli on the user's PATH
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Check: NeedsAddPath(ExpandConstant('{app}')); Tasks: addtopath; Flags: preservestringtype

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; Flags: nowait skipifnotsilent runasoriginaluser; Check: WantRelaunch
Filename: "{code:DefaultAppsUri}"; Description: "{cm:ChooseDefault}"; Flags: shellexec postinstall skipifsilent unchecked nowait; Tasks: pdfassoc

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Code]
function NeedsAddPath(Dir: string): Boolean;
var
  Paths: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Paths) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(Paths) + ';') = 0;
end;

{ Folio's own updater installs silently with /RELAUNCH=1 and wants Folio back afterwards }
function WantRelaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

function DefaultAppsUri(Param: string): string;
begin
  if IsAdminInstallMode then
    Result := 'ms-settings:defaultapps?registeredAppMachine={#RegName}'
  else
    Result := 'ms-settings:defaultapps?registeredAppUser={#RegName}';
end;

procedure RemoveFromPath(Dir: string);
var
  Paths, Upper, Item: string;
  P: Integer;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Paths) then
    exit;
  Item := ';' + Uppercase(Dir);
  Upper := ';' + Uppercase(Paths);
  P := Pos(Item + ';', Upper + ';');
  if P = 0 then
    exit;
  { positions in Upper are shifted by one because of the leading ';' }
  if P = 1 then
    Delete(Paths, 1, Length(Dir) + 1)       { "<dir>;" at the start (or the whole value) }
  else
    Delete(Paths, P - 1, Length(Dir) + 1);  { ";<dir>" }
  RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Paths);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RemoveFromPath(ExpandConstant('{app}'));
end;
