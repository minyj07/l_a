; NuriGuard 설치 프로그램 (Inno Setup 6)
;   ISCC.exe /DAppVersion=0.4.1 packaging\installer.iss
; 관리자 권한 없이 사용자 폴더(%LOCALAPPDATA%\Programs\NuriGuard)에 설치됩니다.
; 설치 폴더에 모델·플러그인·데이터 폴더가 함께 있어 추가 설치 없이 바로 실행됩니다.

#ifndef AppVersion
  #define AppVersion "0.4.1"
#endif
#ifndef Suffix
  #define Suffix ""
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\NuriGuard"
#endif
#ifndef OutputDir
  #define OutputDir "..\installer_output"
#endif
#define AppName "NuriGuard 불법광고 탐지기"

[Setup]
AppId={{8E1B3F0A-5C2D-4B7E-9F1A-2D3C4B5A6E7F}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=NuriGuard
DefaultDirName={localappdata}\Programs\NuriGuard
DefaultGroupName=NuriGuard
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename=NuriGuard-Setup-{#AppVersion}{#Suffix}
SetupIconFile=nuriguard.ico
UninstallDisplayIcon={app}\NuriGuard.exe
Compression=lzma2/normal
SolidCompression=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
ShowLanguageDialog=no

[Languages]
#if FileExists(AddBackslash(CompilerPath) + "Languages\Korean.isl")
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#endif
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Dirs]
Name: "{app}\data"
Name: "{app}\plugins"
Name: "{app}\models\ocr"
Name: "{app}\models\llm"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "data\*"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\NuriGuard.exe"
Name: "{autoprograms}\NuriGuard 사용 설명서"; Filename: "{app}\README.html"
; 명령줄 도구: 설치 폴더가 PATH 에 없으므로 설치 폴더에서 명령 프롬프트를 열어 줌 (nuriguard-cli audit https://… 바로 실행 가능)
Name: "{autoprograms}\NuriGuard 명령줄 (nuriguard-cli)"; Filename: "{cmd}"; Parameters: "/k cd /d ""{app}"" && nuriguard-cli --help"; WorkingDir: "{app}"; IconFilename: "{app}\nuriguard-cli.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\NuriGuard.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\NuriGuard.exe"; Description: "{cm:LaunchProgram,NuriGuard}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\data\cache.sqlite*"
Type: filesandordirs; Name: "{app}\data\logs"
