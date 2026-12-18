# ShotSet 3.0 - build script (Windows)
# Usage: powershell -ExecutionPolicy Bypass -File .\build.ps1
# Optional: -OutDir "C:\path\to\output" to put shotset-3.0.exe into another folder.
param(
    [string]$OutDir = ""
)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$pyExe = $null
$pyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    $pyExe = "py"
    $pyArgs = @("-3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $pyExe = "python"
} else {
    throw "Python 3.11+ not found. Install Python from python.org and enable 'Add Python to PATH'."
}

function Invoke-Py {
    param([string[]]$Arguments)
    & $pyExe @pyArgs @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Python command failed (exit $LASTEXITCODE): $pyExe $pyArgs $Arguments" }
}

$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $pyExe @pyArgs -c "import PyInstaller, customtkinter, PIL, mss" 2>$null
$depsOk = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = $prevEap
if (-not $depsOk) {
    throw "Dependencies are missing. Run: py -3 -m pip install -r requirements.txt pyinstaller==6.22.3"
}

$build = Join-Path $root "build"
New-Item -ItemType Directory -Path $build -Force | Out-Null
$versionFile = Join-Path $build "version.txt"
$distDir = if ($OutDir) { $OutDir } else { Join-Path $build "dist" }
New-Item -ItemType Directory -Path $distDir -Force | Out-Null

@'
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(3, 0, 0, 0),
    prodvers=(3, 0, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', 'ShotSet'),
          StringStruct('FileDescription', 'ShotSet - game screenshot reports and text templates'),
          StringStruct('FileVersion', '3.0.0.0'),
          StringStruct('InternalName', 'ShotSet'),
          StringStruct('OriginalFilename', 'shotset-3.0.exe'),
          StringStruct('ProductName', 'ShotSet 3.0'),
          StringStruct('ProductVersion', '3.0.0.0')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
'@ | Set-Content -Path $versionFile -Encoding ASCII

$assets = Join-Path $root "assets"
Invoke-Py @(
    "-m", "PyInstaller",
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "shotset-3.0",
    "--icon", (Join-Path $assets "app.ico"),
    "--add-data", "$assets;assets",
    "--version-file", $versionFile,
    "--workpath", (Join-Path $build "work"),
    "--distpath", $distDir,
    "--specpath", $build,
    (Join-Path $root "main.py")
)

$out = Join-Path $distDir "shotset-3.0.exe"
if (-not (Test-Path $out)) { throw "Build output not found: $out" }
$hash = (Get-FileHash $out -Algorithm SHA256).Hash.ToLower()
Write-Host ""
Write-Host "Built: $out"
Write-Host ("Size:  {0} bytes" -f (Get-Item $out).Length)
Write-Host "SHA-256: $hash"
