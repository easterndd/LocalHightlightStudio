; LocalHighlightStudio per-user installer. Compile through tools/build_release.py.
#ifndef MyAppVersion
  #define MyAppVersion "1.0.1"
#endif
#ifndef MyBuildNumber
  #define MyBuildNumber "1"
#endif
#ifndef SourceDir
  #error SourceDir must point to an assembled and verified release directory
#endif
#ifndef ReleaseChannel
  #define ReleaseChannel "standard"
#endif

#define MyAppName "LocalHighlightStudio"
#define MyAppExeName "LocalHighlightStudio.exe"
#define ProjectRoot AddBackslash(SourcePath) + ".."
#define AppIcon ProjectRoot + "\desktop\assets\icons\LocalHighlightStudio-Setup.ico"
#ifndef OutputDir
  #define OutputDir ProjectRoot + "\dist"
#endif

[Setup]
AppId={{8B1D1D27-05C7-4E84-A2EC-5235E1324B2A}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
VersionInfoVersion={#MyAppVersion}.{#MyBuildNumber}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=LocalHighlightStudio-{#ReleaseChannel}-Setup-{#MyAppVersion}-windows-x64
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\{#MyAppExeName}
#if FileExists(AppIcon)
SetupIconFile={#AppIcon}
#endif

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef AmdAsrDir
Source: "{#AmdAsrDir}\*"; DestDir: "{localappdata}\LocalHighlightStudio\amd-asr"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加快捷方式："; Flags: unchecked

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; User data lives under %LOCALAPPDATA%\LocalHighlightStudio and is preserved.
Type: filesandordirs; Name: "{app}"
