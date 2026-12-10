; Script de Inno Setup para "Subtítulos automáticos" (creado por masku)
; Incluye la app (exe + dependencias) y el modelo de IA Whisper large-v3 (~3 GB).
; Muestra un aviso antes de instalar explicando el modelo y por qué se incluye.
;
; Requisitos para compilar:
;   - Inno Setup 6 (https://jrsoftware.org/isinfo.php)
;   - Haber generado la app:  .\.venv\Scripts\python.exe -m PyInstaller --noconfirm subtitulos.spec
;   - Tener el modelo en caché de Hugging Face (ruta en ModelSource abajo)

#define MyAppName "Subtitulos Automaticos"
#define MyAppVersion "1.7.0"
#define MyAppPublisher "masku"
#define MyAppExeName "subtitulos.exe"

; Carpeta del proyecto y origen del modelo.
; Coloca (o enlaza) el modelo en: <ProjectDir>\models\faster-whisper-large-v3
; (debe contener model.bin, config.json, tokenizer.json, etc.)
#define ProjectDir ".."
#define ModelSource "{#ProjectDir}\models\faster-whisper-large-v3"

[Setup]
; ID fijo para que futuras versiones actualicen la misma instalación
AppId={{D7E6A7F2-6B8D-4D47-9E1F-2C5C0A5B9A10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL=
AppSupportURL=
AppUpdatesURL=
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; Instalar solo para el usuario actual (sin opción "para todos los usuarios")
PrivilegesRequired=lowest
; Aviso con requisitos y la razón del modelo (~3 GB)
InfoBeforeFile={#ProjectDir}\installer\requisitos.txt
; Salida del instalador
OutputDir={#ProjectDir}\installer_output
OutputBaseFilename=SubtitulosAutomaticos_Setup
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

[Types]
Name: "full"; Description: "Con NVIDIA (GPU) — recomendado"
Name: "cpu"; Description: "Solo CPU"
Name: "vulkan"; Description: "Con AMD Radeon / Intel (Vulkan)"

[Components]
Name: "gpu"; Description: "Aceleración NVIDIA (CUDA) — ~1.3 GB"; Types: full
Name: "vulkan"; Description: "Aceleración AMD Radeon / Intel (Vulkan) — ~1 GB"; Types: vulkan

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; App completa (exe + _internal con Python, librerías, ffmpeg, etc.), sin CUDA ni Vulkan-Radeon
Source: "{#ProjectDir}\dist\subtitulos\*"; DestDir: "{app}"; Excludes: "_internal\nvidia\*,_internal\whisper\*"; Flags: ignoreversion recursesubdirs createallsubdirs
; Aceleración NVIDIA (CUDA/cuBLAS) — solo si se elige el tipo "full"
Source: "{#ProjectDir}\dist\subtitulos\_internal\nvidia\*"; DestDir: "{app}\_internal\nvidia"; Components: gpu; Flags: ignoreversion recursesubdirs createallsubdirs
; whisper.cpp + Vulkan + modelo (Radeon/Intel) — solo si se elige el tipo "vulkan"
Source: "{#ProjectDir}\dist\subtitulos\_internal\whisper\*"; DestDir: "{app}\_internal\whisper"; Components: vulkan; Flags: ignoreversion recursesubdirs createallsubdirs
; Modelo de IA Whisper large-v3 (~3 GB) para transcripción local sin internet
Source: "{#ModelSource}\*"; DestDir: "{app}\models\faster-whisper-large-v3"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
