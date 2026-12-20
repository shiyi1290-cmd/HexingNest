param([string]$OutputDirectory)
# Build the GUI-only launcher with the Windows .NET Framework compiler.
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (!$OutputDirectory) { $OutputDirectory = $project }
$exe = Join-Path $OutputDirectory 'HexingNest.exe'
$icon = Join-Path $project 'assets\hexing.ico'
$source = Join-Path $PSScriptRoot 'HexingNest.cs'
& $compiler /nologo /target:winexe /platform:anycpu /optimize+ /codepage:65001 /warnaserror+ "/out:$exe" "/win32icon:$icon" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:Microsoft.CSharp.dll $source
if ($LASTEXITCODE -ne 0) { throw "Launcher build failed: $LASTEXITCODE" }
Get-Item -LiteralPath $exe | Select-Object FullName, Length
