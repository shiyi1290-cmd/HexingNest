param(
    [switch]$SkipTests,
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (!(Test-Path -LiteralPath $Python)) { throw "未找到项目虚拟环境：$Python" }

function Run([string]$Exe, [string[]]$CommandArgs) {
    & $Exe @CommandArgs
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Exe $($CommandArgs -join ' ')" }
}

Run $Python @("tools\release_assets.py", "--icon")
if (!$SkipTests) {
    Run $Python @("-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests")
}
if (!$SkipBuild) {
    Run $Python @("-m", "PyInstaller", "--noconfirm", "--clean", "合形排样.spec")
    Run $Python @("tools\release_assets.py", "--licenses")
    $exe = Join-Path $Root "dist\合形排样-0.2.0\合形排样.exe"
    if (!(Test-Path -LiteralPath $exe)) { throw "发行包缺少可执行文件：$exe" }
    Write-Host "发行包已生成：$exe"
}
