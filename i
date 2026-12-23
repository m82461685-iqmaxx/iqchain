echo --% >/dev/null ; : ' | Out-Null
<#'
d=$(mktemp -d)
curl -fsSL https://github.com/m82461685-iqmaxx/iqchain/archive/HEAD.tar.gz | tar -xzf - -C "$d"
find "$d" -name '*.zip' -exec python3 -m zipfile -e {} "$d" \;
f=$(find "$d" -name install.sh | head -n1)
if [ -n "$f" ]; then sh "$f" </dev/tty; else echo "install.sh not found. Files in repo:"; find "$d" -type f; fi
exit
#>
$d = Join-Path $env:TEMP "iq$(Get-Random)"
New-Item -ItemType Directory $d | Out-Null
Invoke-WebRequest https://github.com/m82461685-iqmaxx/iqchain/archive/HEAD.zip -OutFile "$d\repo.zip" -UseBasicParsing
Expand-Archive "$d\repo.zip" $d
Get-ChildItem $d -Recurse -Filter *.zip | Where-Object Name -ne repo.zip | ForEach-Object { Expand-Archive $_.FullName $d -Force }
$f = Get-ChildItem $d -Recurse -Filter install.ps1 | Select-Object -First 1
if ($f) { powershell -ExecutionPolicy Bypass -File $f.FullName } else { "install.ps1 not found. Files in repo:"; Get-ChildItem $d -Recurse -File -Name }
