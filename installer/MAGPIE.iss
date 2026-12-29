; The installer (Inno Setup). Run through installer/build.py, which passes the version.
; For the current user only, so Windows asks for no administrator password.
#ifndef Version
  #define Version "1.1.0"
#endif

[Setup]
AppId={{6D1B7C52-3E0B-4B57-9C0D-7A4C2E5F9A10}
AppName=MAGPIE
AppVersion={#Version}
AppVerName=MAGPIE {#Version}
AppPublisher=moonexe
VersionInfoVersion=1.1.0.0
VersionInfoDescription=MAGPIE Setup
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\MAGPIE
; Asked the first time only: an update goes where MAGPIE already is.
DisableDirPage=auto
DisableProgramGroupPage=yes
DisableReadyPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=yes
RestartApplications=no
SetupIconFile=..\backend\magpie\assets\magpie.ico
UninstallDisplayIcon={app}\MAGPIE.exe
UninstallDisplayName=MAGPIE
WizardStyle=modern
OutputDir=..\release
OutputBaseFilename=MAGPIE-Setup
; ffmpeg.exe and ffprobe.exe are nearly the same 231 MB: a window bigger than that stores them once.
Compression=lzma2/max
LZMADictionarySize=262144
LZMAUseSeparateProcess=yes
SolidCompression=yes

[Tasks]
Name: desktopicon; Description: "Put a MAGPIE icon on the desktop"

[InstallDelete]
; An update replaces the program completely (settings and history live elsewhere).
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\release\MAGPIE\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\MAGPIE"; Filename: "{app}\MAGPIE.exe"; AppUserModelID: "MAGPIE.App"
Name: "{userdesktop}\MAGPIE"; Filename: "{app}\MAGPIE.exe"; AppUserModelID: "MAGPIE.App"; Tasks: desktopicon

[Run]
Filename: "{app}\MAGPIE.exe"; Description: "Start MAGPIE"; Flags: nowait postinstall skipifsilent

[Code]
{ MAGPIE installs without administrator rights, so say early when the chosen folder needs them. }
function NextButtonClick(CurPageID: Integer): Boolean;
var
  Dir, Existing, Probe: String;
begin
  Result := True;
  if CurPageID <> wpSelectDir then exit;
  Dir := RemoveBackslashUnlessRoot(WizardDirValue);
  Existing := Dir;
  while (Existing <> '') and not DirExists(Existing) and (ExtractFileDir(Existing) <> Existing) do
    Existing := ExtractFileDir(Existing);
  Probe := AddBackslash(Existing) + 'magpie-setup-test.tmp';
  Result := SaveStringToFile(Probe, '', False);
  if Result then
    DeleteFile(Probe)
  else
    SuppressibleMsgBox('MAGPIE can''t be installed there: Windows doesn''t allow writing to that folder without administrator rights.' #13#10#13#10 'Please choose another folder.',
                       mbError, MB_OK, IDOK);
end;

{ Uninstalling asks about the settings and history; saved videos and pictures are never touched. }
procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usPostUninstall) and DirExists(ExpandConstant('{localappdata}\MAGPIE')) then
    if SuppressibleMsgBox('Also delete MAGPIE''s settings and history?' #13#10#13#10 'Your downloaded and saved files stay either way.',
                          mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(ExpandConstant('{localappdata}\MAGPIE'), True, True, True);
end;
