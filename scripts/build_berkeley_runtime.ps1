param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Inputs,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]+$')][string]$BuildName,
    [string]$PythonInclude = '.venv-gtk/env/include',
    [string]$Tools = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\2022\BuildTools"
)
$ErrorActionPreference = 'Stop'
$revision = 'defea6df0ba6b8618fa6331a34f3d808b4aa52eb'
$sourceRoot = (Resolve-Path -LiteralPath $Source).Path
$inputRoot = (Resolve-Path -LiteralPath $Inputs).Path
$headers = (Resolve-Path -LiteralPath $PythonInclude).Path
$parent = (Resolve-Path -LiteralPath "$PSScriptRoot/../build").Path
foreach ($path in $parent, $sourceRoot, $inputRoot, $headers) {
    if ((Get-Item -LiteralPath $path).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
        throw "Redirected build directory: $path"
    }
}
if ((git -C $sourceRoot rev-parse HEAD) -ne $revision -or $LASTEXITCODE) { throw 'Unexpected libdb source' }
$binding = Join-Path $inputRoot 'berkeleydb-18.1.21.tar.gz'
$python = Join-Path $inputRoot 'mingw-w64-ucrt-x86_64-python-3.14.11-1-any.pkg.tar.zst'
if ((Get-FileHash -LiteralPath $binding).Hash -ne '75699f33d1729b00f2896b0e519494d8a335b59f5ea9e421913552776d1abf87' -or
    (Get-FileHash -LiteralPath $python).Hash -ne '3c41029e2900ec9336025b83d4fbe6bdddf94e84079edb11bb04d4369711ca43') {
    throw 'Incorrect Berkeley DB or Python build input'
}
$work = (New-Item -ItemType Directory -Path (Join-Path $parent $BuildName)).FullName
$compiler = Join-Path $Tools 'VC/Tools/MSVC/14.44.35207'
$sdk = "${env:ProgramFiles(x86)}\Windows Kits\10"
$version = '10.0.26100.0'
$env:PATH = "$compiler\bin\Hostx64\x64;$Tools\MSBuild\Current\Bin;$sdk\bin\$version\x64;$env:SystemRoot\System32;$env:SystemRoot;$env:PATH"
$env:INCLUDE = "$compiler\include;$sdk\Include\$version\ucrt;$sdk\Include\$version\shared;$sdk\Include\$version\um"
$env:LIB = "$compiler\lib\x64;$sdk\Lib\$version\ucrt\x64;$sdk\Lib\$version\um\x64"
$env:CL = $env:LINK = $env:_LINK_ = ''
$env:_CL_ = '/Brepro /Gm- /guard:cf'
git -C $sourceRoot -c core.autocrlf=false archive --format=tar -o "$work/libdb.tar" $revision build_windows src lang/cxx lang/dbm lang/hsearch LICENSE LICENSES
if ($LASTEXITCODE) { throw 'Cannot export libdb sources' }
tar.exe -xf "$work/libdb.tar" -C $work
if ($LASTEXITCODE) { throw 'Cannot unpack libdb sources' }
tar.exe -xf $binding -C $work
if ($LASTEXITCODE) { throw 'Cannot unpack Python binding sources' }
tar.exe -xf $python -C $work ucrt64/bin/libpython3.14.dll
if ($LASTEXITCODE) { throw 'Cannot unpack interpreter exports' }
$native = "$work/build_windows"
MSBuild.exe "$native/VS10/db.vcxproj" /nologo /v:minimal '/p:Configuration=Static Release' /p:Platform=x64 `
    /p:PlatformToolset=v143 /p:WindowsTargetPlatformVersion=$version /p:UseEnv=false
if ($LASTEXITCODE) { throw 'Cannot build static libdb' }
$exports = dumpbin.exe /nologo /exports "$work/ucrt64/bin/libpython3.14.dll"
if ($LASTEXITCODE) { throw 'Cannot inspect Python exports' }
$symbols = foreach ($line in $exports) {
    if ($line -match '^\s*\d+\s+[A-F0-9]+\s+[A-F0-9]+\s+(\w+)\s*$') { $Matches[1] }
}
if ('PyModuleDef_Init' -notin $symbols) { throw 'Incomplete Python export list' }
@('LIBRARY libpython3.14.dll', 'EXPORTS') + $symbols | Set-Content -LiteralPath "$work/python.def" -Encoding ascii
lib.exe /nologo /machine:x64 "/def:$work/python.def" "/out:$work/python.lib"
if ($LASTEXITCODE) { throw 'Cannot create Python import library' }
$package = "$work/berkeleydb-18.1.21"
$module = "$package/src/Module"
$header = Get-Content -Raw -LiteralPath "$module/berkeleydb.h"
$selector = '#define DBVER (DB_VERSION_MAJOR * 10 + DB_VERSION_MINOR)'
if (!$header.Contains($selector)) { throw 'Unexpected API selector' }
$header.Replace($selector, '#define DBVER 53') | Set-Content -LiteralPath "$module/berkeleydb.h" -Encoding utf8NoBOM -NoNewline
$extension = '_berkeleydb.cp314-mingw_x86_64_ucrt_gnu.pyd'
$env:_CL_ = ''
Push-Location -LiteralPath $module
try {
    cl.exe /nologo /utf-8 /O2 /MT /Brepro /guard:cf /DPy_NO_LINK_LIB '/D_Thread_local=__declspec(thread)' "/I$headers" "/I$native" /LD `
        berkeleydb.c "/Fo$work/binding.obj" "$native/x64/Static Release/libdb53s.lib" `
        "$work/python.lib" ws2_32.lib advapi32.lib /link /Brepro /DYNAMICBASE /NXCOMPAT /guard:cf `
        "/IMPLIB:$work/binding.lib" "/OUT:$work/$extension"
    if ($LASTEXITCODE) { throw 'Cannot link Berkeley DB binding' }
} finally {
    Pop-Location
}
$image = [IO.File]::ReadAllBytes("$work/$extension")
foreach ($encoding in [Text.Encoding]::ASCII, [Text.Encoding]::Unicode) {
    if ($encoding.GetString($image).Contains($work, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'The native binding contains its local build path'
    }
}
$metadata = 'berkeleydb-18.1.21.dist-info'
$files = [ordered]@{
    "berkeleydb/$extension" = "$work/$extension"
    "$metadata/METADATA" = "$package/PKG-INFO"
    "$metadata/licenses/LICENSE.txt" = "$package/LICENSE.txt"
    "$metadata/licenses/licenses.txt" = "$package/licenses.txt"
    "$metadata/licenses/libdb/LICENSE" = "$work/LICENSE"
}
foreach ($name in '__init__', 'db', 'dbrecio', 'dbshelve', 'dbutils') {
    $files["berkeleydb/$name.py"] = "$package/src/berkeleydb/$name.py"
}
foreach ($name in 'BSD', 'HARVARD', 'SPL', 'CDDL', 'ASM') {
    $files["$metadata/licenses/libdb/$name.txt"] = "$work/LICENSES/$name.txt"
}
@(
    "libdb: https://github.com/berkeleydb/libdb/tree/$revision"
    'Binding: https://pypi.org/project/berkeleydb/18.1.21/#files'
    'Gramps and build recipe: https://github.com/ufo8mycow14/gramps'
    'See the git_commit in build-info.json, scripts/build_berkeley_runtime.ps1 and docs/developer_guide.rst.'
) | Set-Content -LiteralPath "$work/SOURCE.txt" -Encoding ascii
$files["$metadata/SOURCE.txt"] = "$work/SOURCE.txt"
$output = "$work/berkeleydb-18.1.21-libdb-2026.10.7.1-ucrt64.zip"
$archive = [IO.Compression.ZipFile]::Open($output, [IO.Compression.ZipArchiveMode]::Create)
try {
    foreach ($entry in $files.GetEnumerator()) {
        $item = $archive.CreateEntry($entry.Key, [IO.Compression.CompressionLevel]::NoCompression)
        $item.LastWriteTime = [datetimeoffset]'2026-10-22T00:00:00Z'
        $stream = $item.Open()
        try {
            $stream.Write([IO.File]::ReadAllBytes($entry.Value))
        } finally {
            $stream.Dispose()
        }
    }
} finally {
    $archive.Dispose()
}
Get-FileHash -LiteralPath $output
