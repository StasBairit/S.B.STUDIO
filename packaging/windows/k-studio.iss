; Установщик K STUDIO (Inno Setup 6).
; Тихая установка для GPO/SCCM/Intune/образов:  KStudio-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS
; Тихое удаление:  "C:\Program Files\K STUDIO\unins000.exe" /VERYSILENT
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
[Setup]
AppId={{6F3E2C1A-9B7D-4E5F-A1C2-KULPDFSTUDIO01}
AppName=K STUDIO
AppVersion={#AppVersion}
AppPublisher=K STUDIO
DefaultDirName={autopf}\K STUDIO
UsePreviousAppDir=no
UsePreviousGroup=no
DefaultGroupName=K STUDIO
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\release
OutputBaseFilename=KStudio-{#AppVersion}-Setup
SetupIconFile=..\..\assets\icon.ico
UninstallDisplayIcon={app}\KStudio.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Ярлык на Рабочем столе"; Flags: checkedonce
Name: "assoc"; Description: "Открывать PDF-файлы в K STUDIO по умолчанию"; Flags: unchecked

[InstallDelete]
; прежнее название программы (Kul.PDF.STUDIO): убрать старую папку и ярлыки
Type: filesandordirs; Name: "{autopf}\Kul.PDF.STUDIO"
Type: files; Name: "{commondesktop}\Kul.PDF.STUDIO.lnk"
Type: filesandordirs; Name: "{commonprograms}\Kul.PDF.STUDIO"

[Files]
Source: "..\..\dist\KStudio\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\K STUDIO"; Filename: "{app}\KStudio.exe"
Name: "{commondesktop}\K STUDIO"; Filename: "{app}\KStudio.exe"; Tasks: desktopicon

[Registry]
; «Открыть с помощью» — всегда; «по умолчанию» — только если выбрано
Root: HKLM; Subkey: "Software\Classes\KStudio.Document"; ValueType: string; ValueData: "Документ PDF"; Flags: uninsdeletekey
Root: HKLM; Subkey: "Software\Classes\KStudio.Document\DefaultIcon"; ValueType: string; ValueData: "{app}\KStudio.exe,0"
Root: HKLM; Subkey: "Software\Classes\KStudio.Document\shell\open\command"; ValueType: string; ValueData: """{app}\KStudio.exe"" ""%1"""
Root: HKLM; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.pdf"; ValueType: string; ValueData: "KStudio.Document"; Tasks: assoc; Flags: uninsdeletevalue

[Run]
Filename: "{app}\KStudio.exe"; Description: "Запустить K STUDIO"; Flags: nowait postinstall skipifsilent
