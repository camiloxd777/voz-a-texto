; Separate NVIDIA CUDA installer. Shared core + stable-ts + CUDA; no Vulkan.
#define MyAppName "Subtitulos Automaticos CUDA"
#define MyAppVersion "1.7.0"
#define MyAppPublisher "masku"
#define MyAppExeName "subtitulos.exe"
#define ProjectDir ".."
#define ModelSource "{#ProjectDir}\models\faster-whisper-large-v3"

[Setup]
AppId={{C1DA0000-6B8D-4D47-9E1F-2C5C0A5B9A10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
InfoBeforeFile={#ProjectDir}\installer\requisitos-cuda.txt
OutputDir={#ProjectDir}\installer_output
OutputBaseFilename=SubtitulosAutomaticosCUDA_Setup
SetupIconFile={#ProjectDir}\assets\app_icon.ico
Compression=lzma2/max
SolidCompression=yes
DiskSpanning=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#ProjectDir}\dist\subtitulos_cuda\*"; DestDir: "{app}"; Excludes: "_internal\whisper\*,_internal\nvidia\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ProjectDir}\dist\subtitulos_cuda\_internal\nvidia\*"; DestDir: "{app}\_internal\nvidia"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ModelSource}\*"; DestDir: "{app}\models\faster-whisper-large-v3"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
