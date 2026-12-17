; Установщик S.B.STUDIO (Inno Setup 6).
; Тихая установка для GPO/SCCM/Intune/образов:  KStudio-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS
; Тихое удаление:  "C:\Program Files\S.B.STUDIO\unins000.exe" /VERYSILENT
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
[Setup]
AppId={{6F3E2C1A-9B7D-4E5F-A1C2-KULPDFSTUDIO01}
AppName=S.B.STUDIO
AppVersion={#AppVersion}
AppPublisher=S.B.STUDIO
DefaultDirName={autopf}\S.B.STUDIO
UsePreviousAppDir=no
UsePreviousGroup=no
DefaultGroupName=S.B.STUDIO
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
#ifdef SignCmd
; подпись установщика и деинсталлятора (build.ps1 передаёт /DSignCmd и /Skstudio=... при WIN_SIGN_PFX_B64)
SignTool=kstudio
SignedUninstaller=yes
#endif

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Ярлык на Рабочем столе"; Flags: checkedonce
Name: "assoc"; Description: "Открывать PDF-файлы в S.B.STUDIO по умолчанию"; Flags: unchecked

[InstallDelete]
; прежнее название программы (Kul.PDF.STUDIO): убрать старую папку и ярлыки
Type: filesandordirs; Name: "{autopf}\Kul.PDF.STUDIO"
Type: files; Name: "{commondesktop}\Kul.PDF.STUDIO.lnk"
Type: filesandordirs; Name: "{commonprograms}\Kul.PDF.STUDIO"

[Files]
Source: "..\..\dist\KStudio\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
; окно программы рисует Microsoft Edge WebView2: в Windows 11 он есть, в Windows 10 бывает не установлен
Source: "..\..\build\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[Icons]
Name: "{group}\S.B.STUDIO"; Filename: "{app}\KStudio.exe"
Name: "{commondesktop}\S.B.STUDIO"; Filename: "{app}\KStudio.exe"; Tasks: desktopicon

[Registry]
; «Открыть с помощью» — всегда; «по умолчанию» — только если выбрано
Root: HKLM; Subkey: "Software\Classes\KStudio.Document"; ValueType: string; ValueData: "Документ PDF"; Flags: uninsdeletekey
Root: HKLM; Subkey: "Software\Classes\KStudio.Document\DefaultIcon"; ValueType: string; ValueData: "{app}\KStudio.exe,0"
Root: HKLM; Subkey: "Software\Classes\KStudio.Document\shell\open\command"; ValueType: string; ValueData: """{app}\KStudio.exe"" ""%1"""
Root: HKLM; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.pdf"; ValueType: string; ValueData: "KStudio.Document"; Tasks: assoc; Flags: uninsdeletevalue
; Word / Excel / PowerPoint — только в «Открыть с помощью», программу по умолчанию не меняем
Root: HKLM; Subkey: "Software\Classes\.docx\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.doc\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.docm\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.dotx\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.dot\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.rtf\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.odt\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.xlsx\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.xls\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.xlsm\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.xltx\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.ods\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.csv\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.pptx\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.ppt\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.pptm\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.ppsx\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.pps\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Classes\.odp\OpenWithProgids"; ValueType: string; ValueName: "KStudio.Document"; ValueData: ""; Flags: uninsdeletevalue

[Run]
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "Установка Microsoft Edge WebView2 (нужен интернет)..."; Check: NeedsWebView2; Flags: waituntilterminated
Filename: "{app}\KStudio.exe"; Description: "Запустить S.B.STUDIO"; Flags: nowait postinstall skipifsilent

[Code]
const
  WV2_KEY = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function WV2Version(Root: Integer; Key: String): String;
begin
  if not RegQueryStringValue(Root, Key, 'pv', Result) then Result := '';
end;

{ WebView2 установлен, если в реестре есть версия «pv» и она не 0.0.0.0 (проверка по документации Microsoft) }
function NeedsWebView2: Boolean;
var v: String;
begin
  v := WV2Version(HKLM32, 'SOFTWARE\' + WV2_KEY);
  if (v = '') or (v = '0.0.0.0') then v := WV2Version(HKCU, 'Software\' + WV2_KEY);
  Result := (v = '') or (v = '0.0.0.0');
end;

{ Удаление: черновики, журнал и настройки окна в %LOCALAPPDATA%\KStudio. Черновик может быть
  несохранённой работой, поэтому спрашиваем; при тихом удалении (GPO, SCCM) данные оставляем. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var d: String;
begin
  if CurUninstallStep <> usPostUninstall then Exit;
  d := ExpandConstant('{localappdata}\KStudio');
  if UninstallSilent or not DirExists(d) then Exit;
  if MsgBox('Удалить также настройки, журнал и черновики S.B.STUDIO?' + #13#10 + d + #13#10#13#10 +
            'Черновики — это несохранённые изменения документов. Если не уверены, нажмите «Нет».',
            mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    DelTree(d, True, True, True);
end;
