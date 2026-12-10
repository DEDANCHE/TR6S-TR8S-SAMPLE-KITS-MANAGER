; Inno Setup Script for Roland TR-8S (.t8k) & TR-6S (.t6k) Sample & Kits Manager
; Builds dist\TR6S-TR8S-Sample-Kits-Manager-Setup-Windows-x64.exe

#define MyAppName "Roland TR-8S & TR-6S Sample & Kits Manager"
#define MyAppShortName "TR-6S & TR-8S Sample Manager"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "DEDANCHE"
#define MyAppURL "https://github.com/DEDANCHE/TR6S-TR8S-SAMPLE-KITS-MANAGER"
#define MyAppExeName "TR6S-TR8S-Sample-Kits-Manager-Windows-x64.exe"

[Setup]
AppId={{8F6D4A92-5C7E-4D1B-9A3E-7E2F1B8C9042}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\TR6S-TR8S-Sample-Kits-Manager
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=TR6S-TR8S-Sample-Kits-Manager-Setup-Windows-x64
SetupIconFile=..\tr_manager\assets\tr_manager.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "associate_t8k"; Description: "Associate .t8k files (Roland TR-8S Drum Kits)"; GroupDescription: "File Associations:"
Name: "associate_t6k"; Description: "Associate .t6k files (Roland TR-6S Drum Kits)"; GroupDescription: "File Associations:"

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\tr_manager\assets\tr_manager.ico"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppShortName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\tr_manager.ico"; Comment: "Manage Roland TR-8S (.t8k) and TR-6S (.t6k) Sample Kits"
Name: "{autodesktop}\{#MyAppShortName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\tr_manager.ico"; Tasks: desktopicon; Comment: "Manage Roland TR-8S (.t8k) and TR-6S (.t6k) Sample Kits"

[Registry]
; Roland TR-8S (.t8k) file association
Root: HKA; Subkey: "Software\Classes\.t8k"; ValueType: string; ValueName: ""; ValueData: "RolandTR8SKit.t8k"; Flags: uninsdeletevalue; Tasks: associate_t8k
Root: HKA; Subkey: "Software\Classes\RolandTR8SKit.t8k"; ValueType: string; ValueName: ""; ValueData: "Roland TR-8S Sample Kit (.t8k)"; Flags: uninsdeletekey; Tasks: associate_t8k
Root: HKA; Subkey: "Software\Classes\RolandTR8SKit.t8k\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\assets\tr_manager.ico,0"; Tasks: associate_t8k
Root: HKA; Subkey: "Software\Classes\RolandTR8SKit.t8k\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: associate_t8k

; Roland TR-6S (.t6k) file association
Root: HKA; Subkey: "Software\Classes\.t6k"; ValueType: string; ValueName: ""; ValueData: "RolandTR6SKit.t6k"; Flags: uninsdeletevalue; Tasks: associate_t6k
Root: HKA; Subkey: "Software\Classes\RolandTR6SKit.t6k"; ValueType: string; ValueName: ""; ValueData: "Roland TR-6S Sample Kit (.t6k)"; Flags: uninsdeletekey; Tasks: associate_t6k
Root: HKA; Subkey: "Software\Classes\RolandTR6SKit.t6k\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\assets\tr_manager.ico,0"; Tasks: associate_t6k
Root: HKA; Subkey: "Software\Classes\RolandTR6SKit.t6k\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: associate_t6k

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
