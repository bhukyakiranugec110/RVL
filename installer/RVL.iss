; Inno Setup 6 Script for RVL
#define MyAppName "RVL"
#define MyAppVersion "0.10.0"
#define MyAppPublisher "RVL Contributors"
#define MyAppExeName "RVL.exe"

[Setup]
AppId={{9E8B2D41-7A6C-4F12-9B3E-442D1C88A019}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\RVL
DefaultGroupName=RVL
AllowNoIcons=yes
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=RVL-Setup-x64
SetupIconFile=..\assets\icons\rvl.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce
Name: "assoc_video"; Description: "Associate common video formats (.mkv, .mp4, .avi, .mov, .webm, .ts, .m2ts, .wmv)"; GroupDescription: "File Associations:"; Flags: checkedonce
Name: "assoc_audio"; Description: "Associate lossless & audio formats (.flac, .wav, .alac, .ape, .wv, .mp3, .opus, .m4a, .dsf)"; GroupDescription: "File Associations:"; Flags: unchecked
Name: "assoc_disc"; Description: "Associate disc images & playlists (.iso, .m3u, .m3u8, .cue)"; GroupDescription: "File Associations:"; Flags: unchecked
Name: "ctx_explorer"; Description: "Add Explorer right-click menu ('Play with RVL', 'Add to RVL playlist')"; GroupDescription: "Windows Explorer Integration:"; Flags: checkedonce

[Files]
Source: "..\dist\RVL\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
; Video associations
Root: HKCU; Subkey: "Software\Classes\.mkv"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video
Root: HKCU; Subkey: "Software\Classes\.mp4"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video
Root: HKCU; Subkey: "Software\Classes\.m4v"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video
Root: HKCU; Subkey: "Software\Classes\.mov"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video
Root: HKCU; Subkey: "Software\Classes\.avi"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video
Root: HKCU; Subkey: "Software\Classes\.webm"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video
Root: HKCU; Subkey: "Software\Classes\.ts"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video
Root: HKCU; Subkey: "Software\Classes\.m2ts"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video
Root: HKCU; Subkey: "Software\Classes\.wmv"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_video

; Audio associations
Root: HKCU; Subkey: "Software\Classes\.flac"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio
Root: HKCU; Subkey: "Software\Classes\.wav"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio
Root: HKCU; Subkey: "Software\Classes\.alac"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio
Root: HKCU; Subkey: "Software\Classes\.ape"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio
Root: HKCU; Subkey: "Software\Classes\.wv"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio
Root: HKCU; Subkey: "Software\Classes\.mp3"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio
Root: HKCU; Subkey: "Software\Classes\.opus"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio
Root: HKCU; Subkey: "Software\Classes\.m4a"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio
Root: HKCU; Subkey: "Software\Classes\.dsf"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_audio

; Disc & Playlist associations
Root: HKCU; Subkey: "Software\Classes\.iso"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_disc
Root: HKCU; Subkey: "Software\Classes\.m3u"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_disc
Root: HKCU; Subkey: "Software\Classes\.m3u8"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_disc
Root: HKCU; Subkey: "Software\Classes\.cue"; ValueType: string; ValueName: ""; ValueData: "RVL.Media"; Flags: uninsdeletevalue; Tasks: assoc_disc

; ProgID definition
Root: HKCU; Subkey: "Software\Classes\RVL.Media"; ValueType: string; ValueName: ""; ValueData: "RVL Media File"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\RVL.Media\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#MyAppExeName},0"
Root: HKCU; Subkey: "Software\Classes\RVL.Media\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""

; Classic Windows Explorer Context Menu verbs for video/audio SystemFileAssociations (Win 11 shows under Show more options)
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\video\shell\RVLPlay"; ValueType: string; ValueName: ""; ValueData: "Play with RVL"; Flags: uninsdeletekey; Tasks: ctx_explorer
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\video\shell\RVLPlay"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#MyAppExeName},0"; Tasks: ctx_explorer
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\video\shell\RVLPlay\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: ctx_explorer

Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\video\shell\RVLQueue"; ValueType: string; ValueName: ""; ValueData: "Add to RVL playlist"; Flags: uninsdeletekey; Tasks: ctx_explorer
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\video\shell\RVLQueue"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#MyAppExeName},0"; Tasks: ctx_explorer
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\video\shell\RVLQueue\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" --enqueue ""%1"""; Tasks: ctx_explorer

Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\audio\shell\RVLPlay"; ValueType: string; ValueName: ""; ValueData: "Play with RVL"; Flags: uninsdeletekey; Tasks: ctx_explorer
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\audio\shell\RVLPlay"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#MyAppExeName},0"; Tasks: ctx_explorer
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\audio\shell\RVLPlay\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: ctx_explorer

Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\audio\shell\RVLQueue"; ValueType: string; ValueName: ""; ValueData: "Add to RVL playlist"; Flags: uninsdeletekey; Tasks: ctx_explorer
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\audio\shell\RVLQueue"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#MyAppExeName},0"; Tasks: ctx_explorer
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\audio\shell\RVLQueue\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" --enqueue ""%1"""; Tasks: ctx_explorer

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
