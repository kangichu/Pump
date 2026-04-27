; Inno Setup script for Pump — Database Migration Tool
; Requires Inno Setup 6+ (https://jrsoftware.org/isinfo.php)
;
; Prerequisites:
;   1. Run PyInstaller first:  .\venv\Scripts\pyinstaller pump.spec
;   2. The folder  dist\Pump\  must exist before compiling this script.
;   3. Open this file in the Inno Setup IDE or run:
;        iscc installer.iss

#define AppName      "Pump"
#define AppVersion   "1.0.0"
#define AppPublisher "Tandish"
#define AppURL       "https://tandish.com"
#define AppExeName   "Pump.exe"
#define BuildDir     "dist\Pump"

[Setup]
AppId={{A4F3C2D1-7B8E-4A5F-9C3D-2E1B6F7A8D9E}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
DefaultDirName={autopf}\{#AppPublisher}\{#AppName}
DefaultGroupName={#AppPublisher}\{#AppName}
AllowNoIcons=yes
; Installer output
OutputDir=installer_output
OutputBaseFilename=Pump-Setup-{#AppVersion}
; Compression
Compression=lzma2/ultra64
SolidCompression=yes
; Require admin so it installs into Program Files properly
PrivilegesRequired=admin
; Minimum Windows 10
MinVersion=10.0
; Architecture
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
WizardStyle=modern
; Uninstaller
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon";   Description: "{cm:CreateDesktopIcon}";   GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "quicklaunch";   Description: "Create a &Quick Launch shortcut"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked; OnlyBelowVersion: 6.1

[Files]
; Copy entire PyInstaller output folder
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}";                Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}";      Filename: "{uninstallexe}"
Name: "{commondesktop}\{#AppName}";        Filename: "{app}\{#AppExeName}"; Tasks: desktopicon
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: quicklaunch

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Remove any log files written by the app
Type: filesandordirs; Name: "{app}\logs"
