; Установщик Kul.PDF.STUDIO (Inno Setup 6).
; Тихая установка для GPO/SCCM/Intune/образов:  KulPDFStudio-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS
; Тихое удаление:  "C:\Program Files\Kul.PDF.STUDIO\unins000.exe" /VERYSILENT
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
[Setup]
AppId={{6F3E2C1A-9B7D-4E5F-A1C2-KULPDFSTUDIO01}
AppName=Kul.PDF.STUDIO
AppVersion={#AppVersion}
AppPublisher=Kul.PDF.STUDIO
DefaultDirName={autopf}\Kul.PDF.STUDIO
DefaultGroupName=Kul.PDF.STUDIO
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\release
OutputBaseFilename=KulPDFStudio-{#AppVersion}-Setup
SetupIconFile=..\..\assets\icon.ico
UninstallDisplayIcon={app}\KulPDFStudio.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Ярлык на Рабочем столе"; Flags: checkedonce
Name: "assoc"; Description: "Открывать PDF-файлы в Kul.PDF.STUDIO по умолчанию"; Flags: unchecked

[Files]
Source: "..\..\dist\KulPDFStudio\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Kul.PDF.STUDIO"; Filename: "{app}\KulPDFStudio.exe"
Name: "{commondesktop}\Kul.PDF.STUDIO"; Filename: "{app}\KulPDFStudio.exe"; Tasks: desktopicon

[Registry]
; «Открыть с помощью» — всегда; «по умолчанию» — только если выбрано
Root: HKLM; Subkey: "Software\Classes\KulKulPDFStudio.Document"; ValueType: string; ValueData: "Документ PDF"; Flags: uninsdeletekey
Root: HKLM; Subkey: "Software\Classes\KulKulPDFStudio.Document\DefaultIcon"; ValueType: string; ValueData: "{app}\KulPDFStudio.exe,0"
Root: HKLM; Subkey: "Software\Classes\KulKulPDFStudio.Document\shell\open\command"; ValueType: string; ValueData: """{app}\KulPDFStudio.exe"" ""%1"""
Root: HKLM; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "KulKulPDFStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.pdf"; ValueType: string; ValueData: "KulKulPDFStudio.Document"; Tasks: assoc; Flags: uninsdeletevalue

[Run]
Filename: "{app}\KulPDFStudio.exe"; Description: "Запустить Kul.PDF.STUDIO"; Flags: nowait postinstall skipifsilent
