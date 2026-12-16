; 도미맨 새 설치 프로그램 (Inno Setup 7) — 2026-12-16
; 설계: C:\web\design\domiman 설치 갱신 설계.md · 구현 명세: C:\web\design\domiman 설치 구현 명세.md (§8)
;
; 얇은 부트스트랩이다. 이 설치 파일에는 uv.exe 와 boot\*.py 만 들어 있고, 나머지(파이썬 3.14.11·패키지·
; GitHub 최신 domiman·OCR 모델·HIDMaestro 가상 마우스 도우미와 드라이버)는 설치 중에 내려받는다(uv → updater.py — 설치 단계의 [Code]).
; 옛 PyInstaller 판(AppId '도미맨')과는 호환하지 않는다(사용자 2026-12-16) — 있으면 그 제거기를 먼저 돌린다(설정·로그인 정보는 남는다).
;
; 빌드: "C:\Users\windo\AppData\Local\Programs\Inno Setup 7\ISCC.exe" installer\domiman-setup.iss
;       시험판(다른 AppId·C:\Program Files\domiman-test): ISCC /DTEST "/DMANIFEST_URL=https://…/manifest.json" installer\domiman-setup.iss
; ※ 재부팅하지 않는다(HIDMaestro 는 UMDF2 사용자 모드 드라이버 — 재부팅 불필요).

#define MyAppName "도미맨"
#define SetupVersion "1.0.0"
#define UvDir "C:\web\tools\uv\0.13.16"
#define PyVer "3.14.11"
#define PyDir "cpython-3.14.11-windows-x86_64-none"

#ifdef TEST
  #define MyAppId "{{7DD719E7-8602-4876-9D5E-BB3F5C981259}"
  #define MyDirName "domiman-test"
  #define MyOutName "도미맨_설치_시험"
  #define MyShortcut "도미맨(시험)"
#else
  #define MyAppId "{{7D9C5F17-DB49-4B79-BD79-BAB372FC5181}"
  #define MyDirName "domiman"
  #define MyOutName "도미맨_설치"
  #define MyShortcut "도미맨"
#endif
#ifndef MANIFEST_URL
  #define MANIFEST_URL ""
#endif
; 시험용: 매니페스트·자산을 GitHub 대신 로컬 폴더에서(ISCC /DTEST "/DOFFLINE_DIR=C:\…\assets")
#ifndef OFFLINE_DIR
  #define OFFLINE_DIR ""
#endif

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#SetupVersion}
AppPublisher=domiman
DefaultDirName={autopf}\{#MyDirName}
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename={#MyOutName}
SetupIconFile=..\app.ico
UninstallDisplayIcon={app}\boot\app.ico
UninstallDisplayName={#MyShortcut}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartIfNeededByRun=no

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면 아이콘 만들기"; GroupDescription: "추가 아이콘:"

[Files]
Source: "{#UvDir}\uv.exe"; DestDir: "{app}\uv"; Flags: ignoreversion
Source: "boot\boot.py"; DestDir: "{app}\boot"; Flags: ignoreversion
Source: "boot\updater.py"; DestDir: "{app}\boot"; Flags: ignoreversion
Source: "boot\ed25519.py"; DestDir: "{app}\boot"; Flags: ignoreversion
Source: "boot\pubkey.txt"; DestDir: "{app}\boot"; Flags: ignoreversion
Source: "..\app.ico"; DestDir: "{app}\boot"; Flags: ignoreversion

[Icons]
; 대상 = 파이썬 3.14.11 의 pythonw.exe(PSF 가 아닌 python-build-standalone — uv 가 해시를 확인해 받는다) + boot.py.
; 관리자 권한은 boot.py 가 스스로 올린다(UAC 창 — 예전 exe 와 같다).
Name: "{autoprograms}\{#MyShortcut}"; Filename: "{app}\python\{#PyDir}\pythonw.exe"; Parameters: """{app}\boot\boot.py"""; WorkingDir: "{app}"; IconFilename: "{app}\boot\app.ico"; AppUserModelID: "domiman"
Name: "{autodesktop}\{#MyShortcut}"; Filename: "{app}\python\{#PyDir}\pythonw.exe"; Parameters: """{app}\boot\boot.py"""; WorkingDir: "{app}"; IconFilename: "{app}\boot\app.ico"; AppUserModelID: "domiman"; Tasks: desktopicon

[UninstallDelete]
; 설치 중 내려받은 것은 설치 기록에 없으므로 여기서 지운다. 설정·로그인 정보(domiman_config.json·domiman_secrets.dat)·로그는 남긴다.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\env"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\models"
Type: filesandordirs; Name: "{app}\helper"
Type: filesandordirs; Name: "{app}\cache"
Type: filesandordirs; Name: "{app}\state"
; boot.py·updater.py 를 돌리면 파이썬이 옆에 만든다(설치 기록에 없어 boot 폴더가 남았다 — 2026-12-16 제거 시험)
Type: filesandordirs; Name: "{app}\boot\__pycache__"

[Code]
const
  OldUninstKey = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\도미맨_is1';

{ 설치 폴더 아래에서 도는 프로그램이 있는가(새 domiman = 그 아래 pythonw·HmMouse, 옛 domiman = domiman.exe) }
function RunningUnder(const Dir: string): Boolean;
var
  Locator, Service, Items: Variant;
  D: string;
begin
  Result := False;
  D := Dir;
  StringChangeEx(D, '\', '\\', True);
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    { 이름을 좁힌다 — 제거할 때는 제거기 첫 단계(unins00N.exe)가 바로 이 폴더에서 돌고 있어, 이름을 안 가리면 자기 자신을
      'domiman 실행 중'으로 보고 제거를 막는다(2026-12-16 시험 — 제거기가 종료 코드 1 로 아무것도 안 지웠다) }
    Items := Service.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE ExecutablePath LIKE ''' + D + '\\%'' AND ' +
      '(Name = ''python.exe'' OR Name = ''pythonw.exe'' OR Name = ''HmMouse.exe'' OR Name = ''uv.exe'')');
    Result := (Items.Count > 0);
  except
    Result := False;
  end;
end;

{ Smart App Control(SAC) — 켜져 있으면 서명 없는 확장 모듈(torch·opencv 의 .pyd)이 막혀 domiman 이 돌 수 없다 }
function SacState(): Cardinal;
var
  V: Cardinal;
begin
  Result := 0;
  if RegQueryDWordValue(HKLM64, 'SYSTEM\CurrentControlSet\Control\CI\Policy', 'VerifiedAndReputablePolicyState', V) then
    Result := V;
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if SacState() = 1 then
  begin
    SuppressibleMsgBox('이 PC 는 Windows 의 "스마트 앱 컨트롤"이 켜져 있습니다.' + #13#10 +
           '켜진 상태에서는 도미맨이 쓰는 OCR·영상 처리 모듈(서명 없는 파이썬 확장)이 막혀 실행할 수 없습니다.' + #13#10#13#10 +
           '설치를 멈춥니다. (Windows 보안 → 앱 및 브라우저 컨트롤 → 스마트 앱 컨트롤)', mbCriticalError, MB_OK, IDOK);
    Result := False;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Uninst: string;
  Code: Integer;
begin
  Result := '';
  if RunningUnder(ExpandConstant('{app}')) then
  begin
    Result := '도미맨이 실행 중입니다. 도미맨을 종료한 뒤 다시 설치해 주세요.';
    exit;
  end;
#ifndef TEST
  { 옛 PyInstaller 판이 있으면 먼저 지운다 — 옛 제거기는 설치 때 깐 파일만 지우므로 설정·로그인 정보·로그는 남는다 }
  if RegQueryStringValue(HKLM64, OldUninstKey, 'UninstallString', Uninst) then
  begin
    if (not WizardSilent()) and
       (SuppressibleMsgBox('예전 도미맨(exe 판)이 설치돼 있습니다. 지우고 새 도미맨을 설치합니다.' + #13#10 +
               '설정·로그인 정보는 그대로 남습니다. 계속할까요?', mbConfirmation, MB_YESNO, IDYES) <> IDYES) then
    begin
      Result := '설치를 취소했습니다.';
      exit;
    end;
    Uninst := RemoveQuotes(Uninst);
    if not Exec(Uninst, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE, ewWaitUntilTerminated, Code) then
      Result := '예전 도미맨을 지우지 못했습니다(' + SysErrorMessage(Code) + ').'
    else if Code <> 0 then
      Result := '예전 도미맨 제거기가 오류로 끝났습니다(종료 코드 ' + IntToStr(Code) + ').';
  end;
#endif
end;

{ 설치 뒤: 1) uv 로 파이썬 3.14.11  2) updater.py install — 둘 다 콘솔 창을 보여 진행률이 보인다.
  (처음엔 bootstrap.cmd 로 했으나 한글 + chcp 65001 배치가 cmd 에서 중간부터 잘못 읽혀 'The syntax of the command is incorrect' 로
   멈췄다 — 2026-12-16 시험. 배치 파일 없이 Exec 로 직접 부른다. 한글은 파이썬 콘솔 출력이라 깨지지 않는다.) }
procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
  App, Py, Args: string;
begin
  if CurStep = ssPostInstall then
  begin
    App := ExpandConstant('{app}');
    Py := App + '\python\{#PyDir}\python.exe';
    WizardForm.StatusLabel.Caption := '파이썬 {#PyVer} 설치 중…';
    { --no-bin --no-registry: 관리자 사용자 폴더(.local\bin)·HKCU 레지스트리에 흔적을 남기지 않는다(제거 때 안 지워지므로) }
    if (not Exec(App + '\uv\uv.exe', 'python install {#PyVer} --install-dir "' + App + '\python" --cache-dir "' + App +
                 '\cache\uv" --no-config --no-bin --no-registry', App, SW_SHOW, ewWaitUntilTerminated, Code))
       or (Code <> 0) or (not FileExists(Py)) then
    begin
      SuppressibleMsgBox('파이썬 {#PyVer} 을 설치하지 못했습니다(종료 코드 ' + IntToStr(Code) + ').' + #13#10 +
             '인터넷 연결을 확인하고 설치 프로그램을 다시 실행해 주세요.', mbError, MB_OK, IDOK);
      exit;
    end;
    WizardForm.StatusLabel.Caption := 'domiman 최신판·패키지·OCR 모델·가상 마우스 드라이버를 내려받아 설치하는 중… (새 창에 진행률, 처음엔 몇 분)';
    Args := '"' + App + '\boot\updater.py" install --home "' + App + '" --yes';
    if not WizardSilent() then
      Args := Args + ' --pause-on-fail';
    if '{#MANIFEST_URL}' <> '' then
      Args := Args + ' --manifest-url "{#MANIFEST_URL}"';
    if '{#OFFLINE_DIR}' <> '' then
      Args := Args + ' --offline-dir "{#OFFLINE_DIR}"';
    if not Exec(Py, Args, App, SW_SHOW, ewWaitUntilTerminated, Code) then
      SuppressibleMsgBox('설치 도구를 띄우지 못했습니다: ' + SysErrorMessage(Code), mbError, MB_OK, IDOK)
    else if Code <> 0 then
      SuppressibleMsgBox('domiman 내려받기·설치가 끝나지 않았습니다(종료 코드 ' + IntToStr(Code) + ').' + #13#10 +
             '자세한 내용: ' + App + '\state\install.log' + #13#10 +
             '인터넷 연결을 확인하고 설치 프로그램을 다시 실행하면 이어서 합니다.', mbError, MB_OK, IDOK);
  end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  if RunningUnder(ExpandConstant('{app}')) then
  begin
    SuppressibleMsgBox('도미맨이 실행 중입니다. 종료한 뒤 다시 제거해 주세요.', mbError, MB_OK, IDOK);
    Result := False;
  end;
end;
