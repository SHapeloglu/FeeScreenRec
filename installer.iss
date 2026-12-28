; FeeScreenRec - Inno Setup kurulum betiği
; Derleme: build.ps1 çalıştırılır (APP_VERSION değerini screen_recorder.py'den okur).

#define AppName "FeeScreenRec"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{B7E2C1A4-5D3F-4E8A-9C21-7F0A1D2B3C4E}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
DefaultDirName={autopf}\EkranSesKaydedici
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=dist
OutputBaseFilename=FeeScreenRec-Setup-{#AppVersion}
SetupIconFile=assets\icon.ico
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
; Güncellemede çalışan uygulama kapatılır; dosyalar kullanımda kalmaz.
CloseApplications=force
WizardStyle=modern
UninstallDisplayIcon={app}\screen_recorder.exe
UninstallDisplayName={#AppName}
VersionInfoVersion={#AppVersion}

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "Masaüstü simgesi oluştur"; GroupDescription: "Ek simgeler:"; Flags: unchecked

[InstallDelete]
; Önceki sürümün kütüphane klasörü temizlenir; eski dosyalar yenileriyle karışmaz.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\screen_recorder\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD_PARTY.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\screen_recorder.exe"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\screen_recorder.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\screen_recorder.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
