# Windows installer
$ErrorActionPreference = "Stop"
$App = Join-Path $env:LOCALAPPDATA "iqchain"
$Bin = Join-Path $App "bin"
Write-Host "iqchain - Module Launcher"
$ans = Read-Host "Accept? [y/N]"
if ($ans -notmatch "^(y|yes)$") { exit 0 }
$PY = $null
try { $PY = & python -c "import sys; print(sys.executable)" } catch {}
if (-not $PY) { try { $PY = & py -3 -c "import sys; print(sys.executable)" } catch {} }
if (-not $PY) {
    Write-Host "Python not found. Run: winget install Python.Python.3.12  then run this again."
    exit 1
}
$Tpl = Join-Path $App "app\mods\template"
$Keep = $null
if (Test-Path $Tpl) {
    $Keep = Join-Path $env:TEMP ("iqchain-" + [guid]::NewGuid())
    Copy-Item $Tpl $Keep -Recurse
}
$Old = Join-Path $env:LOCALAPPDATA "iqchan"
if (-not $Keep -and (Test-Path (Join-Path $Old "app\mods\template"))) {
    $Keep = Join-Path $env:TEMP ("iqchain-" + [guid]::NewGuid())
    Copy-Item (Join-Path $Old "app\mods\template") $Keep -Recurse
}
if (Test-Path $App) { Remove-Item $App -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Bin | Out-Null
Copy-Item (Join-Path $PSScriptRoot "app") (Join-Path $App "app") -Recurse
New-Item -ItemType Directory -Force -Path (Join-Path $Tpl "data_sets") | Out-Null
if ($Keep) {
    Copy-Item (Join-Path $Keep "*") $Tpl -Recurse -Force
    Remove-Item $Keep -Recurse -Force
}
$Cmd = "@echo off`r`n`"$PY`" `"$(Join-Path $App 'app\launcher.py')`" %*"
Set-Content (Join-Path $Bin "iqchain.cmd") $Cmd -Encoding Default
Set-Content (Join-Path $App "command.txt") (Join-Path $Bin "iqchain.cmd") -Encoding UTF8
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (($UserPath -split ";") -notcontains $Bin) {
    [Environment]::SetEnvironmentVariable("Path", "$UserPath;$Bin", "User")
}
if (Test-Path $Old) { Remove-Item $Old -Recurse -Force }  # old misspelled install
Write-Host "Done. Open a new terminal and run: iqchain"
Write-Host "Template folder: $Tpl"
