; Nerdflix-Setup.exe (Inno Setup), called by build.sh. Installs for one user, without an administrator.
[Setup]
AppId=Nerdflix
AppName=Nerdflix
AppVersion={#Version}
AppPublisher=falue
AppPublisherURL=https://github.com/falue/nerdflix
DefaultDirName={localappdata}\Nerdflix
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=Nerdflix-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\icon.ico
WizardStyle=modern
SolidCompression=yes

[Files]
Source: "..\dist\image\Nerdflix\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[InstallDelete]
Type: filesandordirs; Name: "{app}\packages"

[Icons]
Name: "{userprograms}\Nerdflix"; Filename: "{app}\python\pythonw.exe"; Parameters: "scripts\tray.py"; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"

[Registry]
; Set by "Start at Login" of the tray icon
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "Nerdflix"; ValueType: none; Flags: uninsdeletevalue

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "scripts\tray.py"; WorkingDir: "{app}"; Description: "Start Nerdflix"; Flags: postinstall nowait

[UninstallRun]
Filename: "{app}\python\python.exe"; Parameters: "scripts\service.py stop --tray"; WorkingDir: "{app}"; Flags: runhidden; RunOnceId: "Stop"

[UninstallDelete]
; user (settings, watch progress, stills) and cache stay
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\scripts"
Type: filesandordirs; Name: "{app}\static"
Type: filesandordirs; Name: "{app}\packages"
Type: filesandordirs; Name: "{app}\logs"

[Code]
// The running Nerdflix keeps its files in use
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  if FileExists(ExpandConstant('{app}\scripts\service.py')) then
    Exec(ExpandConstant('{app}\python\python.exe'), 'scripts\service.py stop --tray', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;
