param(
    [string[]]$TestModule = @("gramps.gui.test.recordworkspace_test"),
    [string[]]$PythonFile,
    [switch]$BlackCheck,
    [string]$ResourcePath = "build/share"
)

$ErrorActionPreference = "Stop"
$repository = (Resolve-Path (Join-Path $PSScriptRoot ".." )).Path
$runtime = Join-Path $repository ".venv-gtk\env"
$python = Join-Path $runtime "python.exe"
$black = Join-Path $runtime "Scripts\black.exe"
$libraryBin = Join-Path $runtime "Library\bin"
$giTypelib = Join-Path $runtime "Library\lib\girepository-1.0"
$resources = Join-Path $repository $ResourcePath

foreach ($requiredPath in @($python, $libraryBin, $giTypelib, $resources)) {
    if (-not (Test-Path -LiteralPath $requiredPath)) {
        throw "Required GTK test path is missing: $requiredPath"
    }
}
if ($BlackCheck -and -not (Test-Path -LiteralPath $black)) {
    throw "Black is missing from the isolated GTK environment: $black"
}

$env:PATH = "$libraryBin;$(Join-Path $runtime 'Scripts');$env:PATH"
$env:GI_TYPELIB_PATH = $giTypelib
$env:GRAMPS_RESOURCES = $resources
$env:LANGUAGE = ""
$env:LANG = "en_US.utf-8"
Set-Location $repository

if ($BlackCheck) {
    if (-not $PythonFile -or $PythonFile.Count -eq 0) {
        throw "Pass one or more changed Python files with -PythonFile."
    }
    & $black --check @PythonFile
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

& $python -m unittest @TestModule
exit $LASTEXITCODE
