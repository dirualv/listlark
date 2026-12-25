; The installer for Windows (Inno Setup 6): for the user who runs it, without asking for an administrator.
; packaging/build.py runs it: ISCC /DVersion=… /DSource=… /DOutput=… packaging\listlark_windows.iss

[Setup]
AppId={{6F0B5B5E-6E0C-4C38-9D52-5E7C6B2E4A17}
AppName=Listlark
AppVersion={#Version}
AppVerName=Listlark {#Version}
AppPublisher=Listlark
AppPublisherURL=https://github.com/dirualv/listlark
AppSupportURL=https://github.com/dirualv/listlark/issues
DefaultDirName={localappdata}\Programs\Listlark
PrivilegesRequired=lowest
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
SetupIconFile=icons\icon.ico
UninstallDisplayIcon={app}\listlark.ico
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir={#Output}
OutputBaseFilename=Listlark-Windows

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[InstallDelete]
; what an older version had and this one does not
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{userprograms}\Listlark"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m listlark open"; WorkingDir: "{app}\app"; IconFilename: "{app}\listlark.ico"
Name: "{userdesktop}\Listlark"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m listlark open"; WorkingDir: "{app}\app"; IconFilename: "{app}\listlark.ico"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m listlark open"; WorkingDir: "{app}\app"; Description: "{cm:LaunchProgram,Listlark}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; ends the one in the background, and what starts it with Windows. The user's data stay
Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m listlark service uninstall"; WorkingDir: "{app}\app"; RunOnceId: "StopListlark"; Flags: waituntilterminated

[UninstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"
