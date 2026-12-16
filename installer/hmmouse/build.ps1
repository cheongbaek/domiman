<#
  HmMouse 빌드 — 자체 포함 단일 exe + 배포 zip (명세 C:\web\design\domiman 설치 구현 명세.md §6)

    powershell -ExecutionPolicy Bypass -File C:\web\apps\domiman\installer\hmmouse\build.ps1 [-NoTrim] [-NoReadyToRun] [-HIDMaestroDir DIR] [-CacheDir DIR]

  결과  publish\HmMouse.exe                 dotnet publish 결과(자체 포함 단일 파일 — 대상 PC 에 .NET 불필요)
        out\hmmouse-<판>.zip               HmMouse.exe + HIDMaestro·.NET 라이선스 고지 (매니페스트 helper 항목)
        out\hmmouse-<판>.zip.sha256
  판은 HmMouse.csproj 의 <Version>. bin\ obj\ publish\ out\ 은 git 에서 뺀다(.gitignore).

  HIDMaestro.Core.dll 은 리포(Public)에 넣지 않는다. -HIDMaestroDir(기본 C:\web\tools\hidmaestro\HIDMaestro-v2.4.2)에 없으면
  공식 릴리스 zip 을 리포 밖 캐시(-CacheDir, 기본 %LOCALAPPDATA%\domiman-build\hidmaestro)에 받아 SHA-256 을 확인하고 쓴다.
  어느 쪽이든 DLL 의 SHA-256 을 고정값과 대조한다.

  트리밍(기본 켬): 트리밍·단일 파일 분석기 경고(IL….)가 하나라도 나오면 멈춘다 — 그때는 -NoTrim 으로 빌드한다.
  ReadyToRun(기본 켬): 트리밍하면 프레임워크의 미리 컴파일된 코드가 빠져 시작이 느려진다(HIDMaestro README 도 같은 말).
    R2R 로 다시 미리 컴파일하면 exe 는 커지지만 시작이 빨라진다. 2026-12-16 이 PC 에서 잰 값(--install-driver = 프로필 344개
    싣기 + 드라이버 확인): 트리밍만 1248 ms · 트리밍+R2R 264 ms · 트리밍 없음 694 ms. 끄려면 -NoReadyToRun.

  ★이 파일은 UTF-8 BOM 으로 저장한다★ (Windows PowerShell 5.1 은 BOM 없는 UTF-8 을 ANSI 로 읽어 한글에서 구문이 깨진다)
#>
[CmdletBinding()]
param(
    [string]$HIDMaestroDir = 'C:\web\tools\hidmaestro\HIDMaestro-v2.4.2',
    [string]$CacheDir = (Join-Path $env:LOCALAPPDATA 'domiman-build\hidmaestro'),
    [switch]$NoTrim,
    [switch]$NoReadyToRun
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

# ── HIDMaestro 고정 판(공식 GitHub 릴리스) ─────────────────────────────────────────────
$HmTag     = 'v2.4.2'
$HmZipName = 'HIDMaestro-v2.4.2.zip'
$HmZipUrl  = "https://github.com/hifihedgehog/HIDMaestro/releases/download/$HmTag/$HmZipName"
$HmZipSha  = '3ad70c8e93a8984eb340faab3cbc72549432971cb8677b9c5eae5faa51a15f36'
$HmDllSha  = 'ad4ca788f37a29cc4ef23e4d43e71f7352712cf7593afeee69580c2ead6072b0'   # 그 zip 맨 위의 HIDMaestro.Core.dll
$HmFiles   = @('HIDMaestro.Core.dll', 'LICENSE', 'THIRD-PARTY-NOTICES.txt')

$Here    = $PSScriptRoot
$Proj    = Join-Path $Here 'HmMouse.csproj'
$Publish = Join-Path $Here 'publish'
$OutDir  = Join-Path $Here 'out'

function Get-Sha256([string]$Path) { (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant() }
function Say([string]$Msg) { Write-Host "[build] $Msg" }

Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem

# ── 1) HIDMaestro.Core.dll ─────────────────────────────────────────────────────────────
$dll = Join-Path $HIDMaestroDir 'HIDMaestro.Core.dll'
if (-not (Test-Path -LiteralPath $dll)) {
    Say "HIDMaestro.Core.dll 이 없다: $HIDMaestroDir — 공식 릴리스 $HmTag 를 캐시로 받는다"
    $HIDMaestroDir = Join-Path $CacheDir "HIDMaestro-$HmTag"
    $dll = Join-Path $HIDMaestroDir 'HIDMaestro.Core.dll'
    if (-not (Test-Path -LiteralPath $dll) -or (Get-Sha256 $dll) -ne $HmDllSha) {
        New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null
        $zip = Join-Path $CacheDir $HmZipName
        if (-not (Test-Path -LiteralPath $zip) -or (Get-Sha256 $zip) -ne $HmZipSha) {
            $part = "$zip.part"
            Say "받는 중: $HmZipUrl"
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $oldProgress = $ProgressPreference
            $ProgressPreference = 'SilentlyContinue'   # PS 5.1 의 진행 표시줄은 내려받기를 몇 배 느리게 한다
            try { Invoke-WebRequest -Uri $HmZipUrl -OutFile $part -UseBasicParsing }
            finally { $ProgressPreference = $oldProgress }
            $got = Get-Sha256 $part
            if ($got -ne $HmZipSha) {
                Remove-Item -LiteralPath $part -Force
                throw "HIDMaestro zip 해시가 다르다: $got (기대 $HmZipSha)"
            }
            Move-Item -LiteralPath $part -Destination $zip -Force
        }
        Say "zip SHA-256 확인: $HmZipSha"
        # 확인한 zip 에서 필요한 세 파일만 새 빈 폴더로 꺼낸다(맨 위 항목만 — 하위 폴더의 같은 이름은 안 쓴다)
        if (Test-Path -LiteralPath $HIDMaestroDir) { Remove-Item -LiteralPath $HIDMaestroDir -Recurse -Force }
        New-Item -ItemType Directory -Force -Path $HIDMaestroDir | Out-Null
        $za = [IO.Compression.ZipFile]::OpenRead($zip)
        try {
            foreach ($name in $HmFiles) {
                $entry = $za.GetEntry($name)
                if ($null -eq $entry) { throw "zip 에 $name 이 없다" }
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $HIDMaestroDir $name), $true)
            }
        }
        finally { $za.Dispose() }
    }
}
$got = Get-Sha256 $dll
if ($got -ne $HmDllSha) { throw "HIDMaestro.Core.dll 해시가 다르다: $got (기대 $HmDllSha — HIDMaestro $HmTag 공식 릴리스의 것)" }
foreach ($name in 'LICENSE', 'THIRD-PARTY-NOTICES.txt') {
    if (-not (Test-Path -LiteralPath (Join-Path $HIDMaestroDir $name))) { throw "$HIDMaestroDir 에 $name 이 없다" }
}
Say "HIDMaestro $HmTag : $HIDMaestroDir (DLL SHA-256 확인)"

# ── 2) 판 ──────────────────────────────────────────────────────────────────────────────
[xml]$csproj = Get-Content -LiteralPath $Proj -Raw -Encoding UTF8
$verNode = $csproj.SelectSingleNode('/Project/PropertyGroup/Version')
if ($null -eq $verNode -or -not $verNode.InnerText) { throw "HmMouse.csproj 에 <Version> 이 없다" }
$Version = $verNode.InnerText.Trim()
$Id = "hmmouse-$Version"

# ── 3) dotnet publish ─────────────────────────────────────────────────────────────────
$trim = -not $NoTrim
$r2r = -not $NoReadyToRun
if (Test-Path -LiteralPath $Publish) { Remove-Item -LiteralPath $Publish -Recurse -Force }
$dotnetArgs = @(
    'publish', $Proj, '-c', 'Release', '-r', 'win-x64', '--self-contained', 'true',
    '-p:PublishSingleFile=true', '-p:IncludeNativeLibrariesForSelfExtract=true',
    "-p:PublishTrimmed=$(if ($trim) { 'true' } else { 'false' })",
    "-p:PublishReadyToRun=$(if ($r2r) { 'true' } else { 'false' })",
    "-p:HIDMaestroDir=$HIDMaestroDir",
    '-o', $Publish, '-nologo'
)
Say ('dotnet ' + ($dotnetArgs -join ' '))
$prevEap = $ErrorActionPreference
$ErrorActionPreference = 'Continue'      # dotnet 이 stderr 에 쓴 줄 때문에 멈추지 않게(종료 코드로 판단)
$log = @(& dotnet @dotnetArgs 2>&1 | ForEach-Object { "$_" })
$code = $LASTEXITCODE
$ErrorActionPreference = $prevEap
$log | ForEach-Object { Write-Host $_ }
if ($code -ne 0) { throw "dotnet publish 실패(종료 코드 $code)" }
$ilWarn = @($log | Where-Object { $_ -match 'warning IL\d{4}' } | ForEach-Object { $_.Trim() } | Sort-Object -Unique)
if ($ilWarn.Count -gt 0) {
    throw "트리밍/단일 파일 분석기 경고 $($ilWarn.Count)건 — 이 exe 는 믿을 수 없다. -NoTrim 으로 다시 빌드할 것"
}

$exe = Join-Path $Publish 'HmMouse.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw "publish 결과에 HmMouse.exe 가 없다" }
$extra = @(Get-ChildItem -LiteralPath $Publish -File | Where-Object { $_.Name -notin @('HmMouse.exe', 'HmMouse.pdb') })
if ($extra.Count -gt 0) { throw "단일 파일이 아니다 — publish 에 다른 파일: $(($extra | ForEach-Object { $_.Name }) -join ', ')" }

# 장치를 만들지 않는 확인 하나(--version)
$verOut = (& $exe --version | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $verOut -notlike "HmMouse $Version *") { throw "HmMouse.exe --version 이 이상하다: $verOut" }
Say "실행 확인: $verOut"

# ── 4) 배포 zip ───────────────────────────────────────────────────────────────────────
$items = [ordered]@{
    'HmMouse.exe'                        = $exe
    'HIDMaestro-LICENSE.txt'             = (Join-Path $HIDMaestroDir 'LICENSE')
    'HIDMaestro-THIRD-PARTY-NOTICES.txt' = (Join-Path $HIDMaestroDir 'THIRD-PARTY-NOTICES.txt')
}
# exe 안에 든 .NET 런타임의 고지 — publish 가 쓴 런타임 팩에서, 없으면 dotnet 설치 폴더에서
$rtDir = $null
$assets = Join-Path $Here 'obj\project.assets.json'
if (Test-Path -LiteralPath $assets) {
    $m = [regex]::Match((Get-Content -LiteralPath $assets -Raw), '"name":\s*"Microsoft\.NETCore\.App\.Runtime\.win-x64",\s*"version":\s*"\[([^,\]]+)')
    if ($m.Success) {
        $pkgRoot = if ($env:NUGET_PACKAGES) { $env:NUGET_PACKAGES } else { Join-Path $env:USERPROFILE '.nuget\packages' }
        $cand = Join-Path $pkgRoot ('microsoft.netcore.app.runtime.win-x64\' + $m.Groups[1].Value)
        if (Test-Path -LiteralPath (Join-Path $cand 'LICENSE.TXT')) { $rtDir = $cand }
    }
}
if ($rtDir) {
    $items['dotnet-LICENSE.txt'] = Join-Path $rtDir 'LICENSE.TXT'
    $items['dotnet-THIRD-PARTY-NOTICES.txt'] = Join-Path $rtDir 'THIRD-PARTY-NOTICES.TXT'
}
else {
    $dotnetRoot = Split-Path -Parent (Get-Command dotnet).Source
    $items['dotnet-LICENSE.txt'] = Join-Path $dotnetRoot 'LICENSE.txt'
    $items['dotnet-THIRD-PARTY-NOTICES.txt'] = Join-Path $dotnetRoot 'ThirdPartyNotices.txt'
}
foreach ($k in @($items.Keys)) {
    if (-not (Test-Path -LiteralPath $items[$k])) { throw "zip 에 넣을 파일이 없다: $($items[$k])" }
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$zipOut = Join-Path $OutDir "$Id.zip"
if (Test-Path -LiteralPath $zipOut) { Remove-Item -LiteralPath $zipOut -Force }
# 항목 시각을 고정한다 — exe 가 같으면 zip 도 바이트까지 같게(다시 빌드할 때마다 해시가 바뀌지 않게)
$fixedTime = New-Object DateTimeOffset(2026, 1, 1, 0, 0, 0, [TimeSpan]::Zero)
$za = [IO.Compression.ZipFile]::Open($zipOut, [IO.Compression.ZipArchiveMode]::Create)
try {
    foreach ($k in $items.Keys) {
        $entry = $za.CreateEntry($k, [IO.Compression.CompressionLevel]::Optimal)
        $entry.LastWriteTime = $fixedTime          # Create 모드에서는 쓰기 전에만 바꿀 수 있다
        $dst = $entry.Open()
        try {
            $src = [IO.File]::OpenRead($items[$k])
            try { $src.CopyTo($dst) } finally { $src.Dispose() }
        }
        finally { $dst.Dispose() }
    }
}
finally { $za.Dispose() }

$exeSize = (Get-Item -LiteralPath $exe).Length
$exeSha  = Get-Sha256 $exe
$zipSize = (Get-Item -LiteralPath $zipOut).Length
$zipSha  = Get-Sha256 $zipOut
[IO.File]::WriteAllText("$zipOut.sha256", "$zipSha  $Id.zip`n", (New-Object Text.UTF8Encoding($false)))

Write-Host ''
Say ("트리밍     : " + $(if ($trim) { '예 (PublishTrimmed=true, 분석기 경고 0)' } else { '아니오 (-NoTrim)' }))
Say ("ReadyToRun : " + $(if ($r2r) { '예 (PublishReadyToRun=true)' } else { '아니오 (-NoReadyToRun)' }))
Say ("HmMouse.exe: {0:N0} 바이트  sha256 {1}" -f $exeSize, $exeSha)
Say ("{0}.zip: {1:N0} 바이트  sha256 {2}" -f $Id, $zipSize, $zipSha)
Say "zip 내용   : $(@($items.Keys) -join ', ')"
Say "zip 경로   : $zipOut"
Write-Host ''
Write-Host '매니페스트 helper 항목(url 은 올린 뒤 채운다):'
Write-Host ('  "helper": {"id": "' + $Id + '", "url": "", "sha256": "' + $zipSha + '", "size": ' + $zipSize + ', "exe": "HmMouse.exe"}')
