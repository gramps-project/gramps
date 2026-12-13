$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$output = New-Item -ItemType Directory -Path 'dist/Gramps-R28-Update' -Force
if ($output.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Redirected output' }
$original = '76d64e510fb6a34737ac7d63776dd4a2b24f6bb7'
$updated = 'beef71c87ce693e50956dbc7ba8e44b51c6d26cf'
foreach ($revision in $original, $updated) {
    git -c core.autocrlf=true archive --format=zip -o "$output/$revision.zip" $revision -- gramps Gramps.py scripts/portable_desktop.py data/workspace.css
    if ($LASTEXITCODE) { throw 'Source archive failed' }
}
C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe /platform:x64 /win32icon:aio\gramps.ico `
    /r:System.Windows.Forms.dll /r:System.IO.Compression.dll /r:System.Web.Extensions.dll `
    "/resource:$output\$original.zip,original" "/resource:$output\$updated.zip,updated" `
    "/out:$output\Gramps-7.0.0-R28-Update-Setup.exe" scripts\r28_update.cs
if ($LASTEXITCODE) { throw 'Update setup compilation failed' }
