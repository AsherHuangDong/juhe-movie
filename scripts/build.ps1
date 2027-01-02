#requires -Version 7.0
<#
  聚合影库 Windows 便携版构建脚本。

  用法：
      pwsh -File scripts\build.ps1
      pwsh -File scripts\build.ps1 -Python "C:\...\python.exe"

  产物：
      release\juhe-movie-<version>-win64.exe
      release\juhe-movie-<version>-win64.exe.sha256
      release\juhe-movie-<version>-win64.zip
      release\juhe-movie-<version>-win64.zip.sha256
#>
param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root

# 固定 Python 哈希种子，避免 PyInstaller 归档顺序随进程随机化；
# 固定 SOURCE_DATE_EPOCH，避免 PE 头/归档时间戳随构建时刻变化。
$env:PYTHONHASHSEED = "0"
if (-not $env:SOURCE_DATE_EPOCH) {
    $epoch = (& git show -s --format=%ct HEAD 2>$null)
    if ($LASTEXITCODE -eq 0 -and $epoch) {
        $env:SOURCE_DATE_EPOCH = "$epoch".Trim()
    }
}

function Test-Python($exe, [string[]]$prefix = @()) {
    try {
        $callArgs = @($prefix) + @("-c", "import PyInstaller, PySide6; print('ok')")
        $out = & $exe @callArgs 2>$null
        return ($LASTEXITCODE -eq 0 -and "$out".Trim() -eq "ok")
    } catch {
        return $false
    }
}

if (-not $Python) {
    if ($env:JUHE_PYTHON) { $Python = $env:JUHE_PYTHON }
}
if (-not $Python) {
    $candidates = @()
    # 仓库内虚拟环境优先：构建依赖与运行时依赖以 requirements*.txt 为准，
    # 不再借开发机全局 site-packages（全局包可能被其他工具升级/降级）。
    $candidates += (Join-Path $Root ".venv\Scripts\python.exe")
    $candidates += (Join-Path $Root ".venv-build\Scripts\python.exe")
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        $resolved = & $py.Source -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $resolved) { $candidates += [string]$resolved }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $candidates += $cmd.Source }
    $candidates += (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe")
    foreach ($cand in $candidates | Select-Object -Unique) {
        if ($cand -and (Test-Path -LiteralPath $cand) -and (Test-Python $cand)) {
            $Python = $cand
            break
        }
    }
}
if (-not $Python -or -not (Test-Path -LiteralPath $Python)) {
    throw "找不到带 PyInstaller/PySide6 的 Python，请先 pip install -r requirements-dev.txt，或用 -Python 指定 python.exe"
}

$Version = (& $Python -c "from juhe.version import VERSION; print(VERSION)").Trim()
if (-not $Version) { throw "读取版本号失败" }

Write-Host "== 聚合影库 $Version 构建 ==" -ForegroundColor Cyan
& $Python -c "import sys, PySide6, requests, Crypto, urllib3, certifi; from importlib.metadata import version; print('构建依赖：Python %s / PySide6 %s / requests %s / urllib3 %s / certifi %s / pycryptodome %s' % (sys.version.split()[0], PySide6.__version__, requests.__version__, urllib3.__version__, version('certifi'), Crypto.__version__))"
& $Python -m compileall -q juhe tests
if ($LASTEXITCODE -ne 0) { throw "compileall 失败" }
& $Python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw "单元测试失败" }

$Dist = Join-Path $Root "dist"
$Build = Join-Path $Root "build"
$Release = Join-Path $Root "release"
foreach ($path in @($Dist, $Build)) {
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force }
}

& $Python -m PyInstaller --noconfirm --clean juhe.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败" }

$AppDir = Join-Path $Dist "聚合影库"
$Exe = Join-Path $AppDir "聚合影库.exe"
if (-not (Test-Path -LiteralPath $Exe)) { throw "没有生成 exe：$Exe" }

# 打包后的真实启动自检：核心模块、数据目录可写、Qt 媒体后端加载。
$p = Start-Process -FilePath $Exe -ArgumentList "--self-test" -WorkingDirectory $AppDir -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "打包产物自检失败，退出码 $($p.ExitCode)" }

# 单文件 exe：给“下载后双击即用”的用户；启动时会解包到临时目录，数据仍写 exe 同目录。
$OnefileDist = Join-Path $Dist "onefile"
$OnefileWork = Join-Path $Build "onefile"
& $Python -m PyInstaller --noconfirm --clean --distpath $OnefileDist --workpath $OnefileWork juhe_onefile.spec
if ($LASTEXITCODE -ne 0) { throw "单文件 exe 构建失败" }
$OnefileExe = Join-Path $OnefileDist "juhe-movie.exe"
if (-not (Test-Path -LiteralPath $OnefileExe)) { throw "没有生成单文件 exe：$OnefileExe" }

$SelfTestDir = Join-Path $env:TEMP "juhe-onefile-selftest-$PID"
New-Item -ItemType Directory -Force -Path $SelfTestDir | Out-Null
try {
    $SelfTestExe = Join-Path $SelfTestDir "juhe-movie.exe"
    Copy-Item -LiteralPath $OnefileExe -Destination $SelfTestExe -Force
    $q = Start-Process -FilePath $SelfTestExe -ArgumentList "--self-test" -WorkingDirectory $SelfTestDir -Wait -PassThru
    if ($q.ExitCode -ne 0) { throw "单文件 exe 自检失败，退出码 $($q.ExitCode)" }
} finally {
    Remove-Item -LiteralPath $SelfTestDir -Recurse -Force -ErrorAction SilentlyContinue
}

if (Test-Path -LiteralPath $Release) { Remove-Item -LiteralPath $Release -Recurse -Force }
New-Item -ItemType Directory -Path $Release | Out-Null
$Stage = Join-Path $Release "聚合影库-$Version-win64"
New-Item -ItemType Directory -Path $Stage | Out-Null
Copy-Item -Path (Join-Path $AppDir "*") -Destination $Stage -Recurse -Force
Copy-Item -LiteralPath (Join-Path $Root "README.md") -Destination (Join-Path $Stage "README.md") -Force
if (Test-Path -LiteralPath (Join-Path $Root "LICENSE")) {
    Copy-Item -LiteralPath (Join-Path $Root "LICENSE") -Destination (Join-Path $Stage "LICENSE") -Force
}

$Readme = @"
聚合影库 $Version（Windows x64 便携版）

启动：双击「聚合影库.exe」。
数据：设置、播放历史、内容库、片源体检、下载任务都保存在 exe 同目录下；
      首次启动会自动生成，请不要把程序放到 Program Files 等无写入权限的目录。
下载目录：可在「设置」里修改。

卸载：退出程序后删除整个文件夹即可；需要保留观看记录时保留目录内的
      juhe_history.db、juhe_content.db、juhe_settings.json、jy_sources.json。

版本自检：聚合影库.exe --self-test
"@
Set-Content -LiteralPath (Join-Path $Stage "使用说明.txt") -Value $Readme -Encoding UTF8

$Zip = Join-Path $Release "juhe-movie-$Version-win64.zip"
& $Python (Join-Path $PSScriptRoot "make_zip.py") $Stage $Zip
if ($LASTEXITCODE -ne 0) { throw "生成确定性 zip 失败" }
$Hash = (Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath "$Zip.sha256" -Value "$Hash  $(Split-Path -Leaf $Zip)" -Encoding UTF8

$SingleExe = Join-Path $Release "juhe-movie-$Version-win64.exe"
Copy-Item -LiteralPath $OnefileExe -Destination $SingleExe -Force
$SingleHash = (Get-FileHash -LiteralPath $SingleExe -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath "$SingleExe.sha256" -Value "$SingleHash  $(Split-Path -Leaf $SingleExe)" -Encoding UTF8

Write-Host ""
Write-Host "构建完成：" -ForegroundColor Green
Write-Host "  $SingleExe"
Write-Host "  SHA256 $SingleHash"
Write-Host "  $Zip"
Write-Host "  SHA256 $Hash"
Write-Host "  目录 $Stage"
