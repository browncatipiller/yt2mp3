; Inno Setup script; build.py passes in the versions and paths.
[Setup]
AppId={{6E0D9A52-3B0F-4C57-9C39-8E1B7D5A2F41}
AppName=yt2mp3
AppVersion={#AppVersion}
VersionInfoVersion={#NumericVersion}
DefaultDirName={autopf}\yt2mp3
DisableProgramGroupPage=yes
; Installs for the current user, so no administrator is needed.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\yt2mp3.exe
OutputDir={#Output}
OutputBaseFilename={#OutputName}

[InstallDelete]
; Leftovers from an older version could be loaded by mistake.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Icons]
Name: "{autoprograms}\yt2mp3"; Filename: "{app}\yt2mp3.exe"
Name: "{autodesktop}\yt2mp3"; Filename: "{app}\yt2mp3.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\yt2mp3.exe"; Description: "{cm:LaunchProgram,yt2mp3}"; Flags: nowait postinstall skipifsilent
