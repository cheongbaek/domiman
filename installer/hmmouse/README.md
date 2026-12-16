# HmMouse — HIDMaestro 가상 USB 마우스 도우미

domiman 이 살림망 회수 루틴에서 쓰는 가상 마우스(HIDMaestro v2.4.2, 프로필 `logitech-usb-optical-mouse`).
정본 약속은 `C:\web\design\domiman 설치 구현 명세.md` §6 — 명령·형식을 바꾸려면 명세부터 고친다.

## 파일

| 파일 | 내용 |
|---|---|
| `Program.cs` | 도우미 본체(C#/.NET 10) |
| `HmMouse.csproj` | 판(`<Version>`)·`HIDMaestroDir`(HIDMaestro.Core.dll 폴더, 기본 `C:\web\tools\hidmaestro\HIDMaestro-v2.4.2`) |
| `nuget.config` | 이 폴더에서만 nuget.org 를 쓴다(전역 NuGet 설정은 건드리지 않는다) |
| `build.ps1` | 자체 포함 단일 exe + 배포 zip (UTF-8 BOM 으로 저장) |
| `test_protocol.py` | 규약 시험(`--dry-run` 만) |

**HIDMaestro.Core.dll 등 바이너리는 이 리포(Public)에 넣지 않는다.** `bin\ obj\ publish\ out\` 은 `.gitignore` 에 있다.

## 빌드

```
powershell -ExecutionPolicy Bypass -File C:\web\apps\domiman\installer\hmmouse\build.ps1 [-NoTrim] [-NoReadyToRun] [-HIDMaestroDir DIR] [-CacheDir DIR]
```

- 필요한 것: .NET 10 SDK. `HIDMaestroDir` 에 DLL 이 없으면 공식 릴리스
  `https://github.com/hifihedgehog/HIDMaestro/releases/download/v2.4.2/HIDMaestro-v2.4.2.zip` 을
  리포 밖 캐시(기본 `%LOCALAPPDATA%\domiman-build\hidmaestro`)에 받아 SHA-256 을 확인한다. DLL 해시도 늘 대조한다.
- 하는 일: `dotnet publish -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true
  -p:IncludeNativeLibrariesForSelfExtract=true -p:PublishTrimmed=true -p:PublishReadyToRun=true` →
  `publish\HmMouse.exe` → `out\hmmouse-<판>.zip`(+ `.sha256`) → 크기·SHA-256 과 매니페스트 `helper` 항목을 찍는다.
- zip 안(모두 맨 위): `HmMouse.exe`, `HIDMaestro-LICENSE.txt`, `HIDMaestro-THIRD-PARTY-NOTICES.txt`,
  `dotnet-LICENSE.txt`, `dotnet-THIRD-PARTY-NOTICES.txt`. 항목 시각을 고정해 exe 가 같으면 zip 도 같다.
- 트리밍: 분석기 경고(IL…)가 하나라도 나오면 빌드를 멈춘다(그때는 `-NoTrim`). HIDMaestro 2.x 는 트리밍·단일 파일 안전하다고 밝히고, 이 빌드도 경고 0.
- ReadyToRun: 트리밍하면 미리 컴파일된 코드가 빠져 시작이 느려져서 다시 미리 컴파일한다. 2026-12-16 이 PC 측정:

  | 빌드 | exe | zip | `--install-driver`(프로필 344개 + 드라이버 확인) | dry-run 시작→ready |
  |---|---|---|---|---|
  | 트리밍 + R2R (기본) | 34.9 MB | 15.0 MB | 286 ms | 97 ms |
  | 트리밍만 | 19.4 MB | 8.1 MB | 1248 ms | 320 ms |
  | 트리밍 없음 | 78.4 MB | 33.6 MB | 694 ms | 95 ms |

판을 올리면(`HmMouse.csproj` 의 `<Version>`) zip 이름과 매니페스트 helper id(`hmmouse-<판>`)가 같이 바뀐다.

## 시험

```
C:\Users\windo\AppData\Local\Programs\Python\Python313\python.exe C:\web\apps\domiman\installer\hmmouse\test_protocol.py [--with-install-driver 3]
```

`--stdio`/`--port` 는 **늘 `--dry-run`** 으로만 띄운다(스크립트가 막는다). 이 PC 는 Interception 필터가 마우스가 붙을 때마다
장치 번호를 하나씩 써서, 실제 가상 마우스 생성은 아껴야 한다 — 실제 장치 시험은 사람이 한다.
`--with-install-driver N` 은 `--install-driver` 를 N번 돌려 시간을 잰다(드라이버 확인만, 장치는 안 만든다, 관리자 필요).

## 규약 요약

- `HmMouse.exe --install-driver [--profile ID]` → stdout 마지막 줄 `RESULT Installed|AlreadyCurrent|Upgraded|KeptNewer`(종료 0)
  또는 `RESULT fail <이유>`(종료 1). 프로필 목록을 싣고 `--profile`(기본 마우스 프로필)이 있는지도 본다 — 없으면 실패
- `HmMouse.exe --stdio [--profile ID] [--id KEY] [--parent-pid P] [--dry-run] [--verbose]`
  - 첫 줄 `ready ver=1.0.0 hidmaestro=2.4.2 dry=0 profile=… id=… backend=Umdf2 driver=2.4.2 … pid=… elevated=1 hmcore=1`
    또는 `fail <이유>`(종료 2)
  - 명령 한 줄 → 답 한 줄: `m <dx> <dy>`(±32767, 눌린 버튼 유지 = 끌기) `d` `u` `rd` `ru` `r` → `ok` · `ping` → `ok pong` ·
    `info` → `ok k=v …` · `quit` → `ok bye` 후 종료 0. 틀리면 `err unknown|usage|range|empty|too-long|fail …`
  - stdin EOF → 눌린 버튼을 떼고 장치를 지우고 종료 0. 정리가 5초를 넘기면 종료 3
  - `--parent-pid P`: P 가 끝나면 같은 정리 후 종료 0(stdin EOF 에 더한 안전망)
- stdout 은 규약 줄만(ASCII, `\n`). `Console.Out`·`Console.Error` 는 로그로, 프로세스의 STD_OUTPUT_HANDLE 은 stderr 로 돌려 두어
  라이브러리·네이티브 코드가 찍는 것도 stdout 에 섞이지 않는다. 표준 핸들은 자식 프로세스에 물려주지 않는다
- 로그는 stderr(파이프·파일이면 UTF-8). **로그가 답을 막지 않는다** — 큐에 넣기만 하고 별도 스레드가 쓴다. stderr 가 막히면
  줄을 버리고 "(… 로그 N줄을 버렸다)" 로 센다. 끝날 때 남은 로그는 최대 0.5초만 기다린다. `--verbose` = 명령·답을 하나하나 로그에
- domiman 은 `HmMouse.exe --stdio --profile logitech-usb-optical-mouse` 로 띄우고(stdin·stdout 파이프, stderr 는 로그 파일 덧붙이기)
  ready 를 30초, 명령 답을 3초 기다린다 — 시험 `domiman 실행 모양` 이 같은 모양을 `--dry-run` 으로 확인한다
- `--port N` 은 시험 전용 — 로컬 TCP 는 관리자 아닌 프로그램도 붙어 하드웨어 입력을 낼 수 있다. 배포 domiman 은 `--stdio` 만
- 가상 장치·드라이버에는 관리자 권한이 필요하다. 장치는 처음 쓸 때 한 번 만들고 domiman 이 끝날 때까지 유지한다(명세 §7)

domiman 쪽 예(파이썬):

```python
p = subprocess.Popen([helper_exe, "--stdio", "--parent-pid", str(os.getpid())],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log_file,
                     creationflags=0x08000000)              # CREATE_NO_WINDOW
first = p.stdout.readline()                                  # b"ready ..." 또는 b"fail ..."
p.stdin.write(b"m 3 -1\n"); p.stdin.flush(); p.stdout.readline()   # b"ok\n"
p.stdin.close()                                              # 끝: 버튼 떼고 장치 지움
```
