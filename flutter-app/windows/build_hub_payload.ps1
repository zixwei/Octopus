<#
.SYNOPSIS
  Build the embedded Hub payload that the Windows installer ships.

.DESCRIPTION
  Produces <OutDir> (CI: flutter-app\build\windows\x64\runner\Release\hub, so
  both the windows-client artifact and the installer carry it):

    python\                     CPython embeddable runtime, pinned version + SHA-256
    python\python3XX._pth       import path: stdlib zip, site-packages, ..\fleet-kit, ..
    python\Lib\site-packages\   wheels for fleet-kit\requirements.txt (minus $Excluded)
    fleet-kit\                  app\, scripts\gen_keys.py, start_hub.py, embedded_hub.py,
                                mcp_server.py (stdio MCP facade for external hosts)
    octopus\                    repo-root P0 package (app\_p0_path.py finds it at ..\octopus)
    payload.json                versions, for support and the size report

  The ._pth file puts the runtime in isolated mode: PYTHONPATH / PYTHONHOME and
  any Python the user has installed are ignored. Everything is compiled to
  .pyc here; the app runs the Hub with -B, so nothing is written into the
  install directory at runtime.

  Needs a host CPython of the same minor version on PATH for pip (CI:
  actions/setup-python 3.12). Wheels only (--only-binary=:all:).
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)] [string] $OutDir,
  [string] $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path,
  [string] $PythonVersion = '3.12.10',
  # SHA-256 of python-3.12.10-embed-amd64.zip (python.org; its published MD5
  # fe8ef205f2e9c3ba44d0cf9954e1abd3 matches the same file).
  [string] $PythonSha256 = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3',
  [string] $HostPython = 'python',
  # 远程连接隧道 (docs/tunnel-connect.md): Cloudflare Quick Tunnel 客户端,
  # 固定版本 + SHA-256 校验 (digest 与 GitHub release 资产一致)。
  [string] $CloudflaredVersion = '2026.12.0',
  [string] $CloudflaredSha256 = 'd0e5ea55d46d0d28e5b55029f5a960b08751594634eb75e43652aeeb0082bcba'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# Not shipped:
# - pytest: tests only.
# mcp IS shipped: the facade (fleet-kit\mcp_server.py) runs on this same
# embedded interpreter, so an MCP host config can point at
# <install>\hub\python\python.exe + <install>\hub\fleet-kit\mcp_server.py
# with no repo checkout and no system Python. On Windows mcp pulls pywin32
# (mcp/__init__ imports the stdio client, which imports win32api), and
# pywin32 wires its DLLs through a site .pth hook -- hence 'import site'
# in the ._pth file below, which makes the isolated runtime process
# site-packages .pth files. The import check at the end proves the chain.
$Excluded = @('pytest')

function Invoke-Checked([string] $What, [scriptblock] $Block) {
  & $Block
  if ($LASTEXITCODE -ne 0) { throw "$What failed with exit code $LASTEXITCODE" }
}

$v = $PythonVersion.Split('.')
$tag = "$($v[0])$($v[1])"           # 312
$minor = "$($v[0]).$($v[1])"        # 3.12

$hostMinor = (& $HostPython -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
if ($hostMinor -ne $minor) { throw "host Python is $hostMinor, payload needs $minor (wheel ABI must match)" }

if (Test-Path -LiteralPath $OutDir) { Remove-Item -LiteralPath $OutDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path -LiteralPath $OutDir).Path
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("octopus-hub-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $tmp | Out-Null

try {
  # 1. Runtime, verified before it is unpacked.
  $zipName = "python-$PythonVersion-embed-amd64.zip"
  $zip = Join-Path $tmp $zipName
  $url = "https://www.python.org/ftp/python/$PythonVersion/$zipName"
  Write-Host "Downloading $url"
  Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
  $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant()
  if ($actual -ne $PythonSha256.ToLowerInvariant()) {
    throw "SHA-256 mismatch for ${zipName}: expected $PythonSha256, got $actual"
  }
  $py = Join-Path $OutDir 'python'
  Expand-Archive -LiteralPath $zip -DestinationPath $py
  $pyexe = Join-Path $py 'python.exe'

  # 2. Import path (relative to the python\ directory).
  # 'import site' last: process site-packages .pth hooks (pywin32's DLL
  # wiring for the MCP facade). Isolated mode still ignores PYTHONPATH /
  # PYTHONHOME and the user site; only this payload's site-packages runs.
  $pth = @("python$tag.zip", '.', 'Lib\site-packages', '..\fleet-kit', '..', 'import site')
  Set-Content -LiteralPath (Join-Path $py "python$tag._pth") -Value $pth -Encoding ascii

  # 3. Dependencies: wheels only, for this exact runtime.
  $req = Join-Path $tmp 'requirements-hub.txt'
  $lines = @(Get-Content -LiteralPath (Join-Path $RepoRoot 'fleet-kit\requirements.txt') | Where-Object {
      $line = ($_ -replace '#.*$', '').Trim()
      if ($line -eq '') { return $false }
      $name = ($line -split '[<>=!~;\[ ]')[0].Trim().ToLowerInvariant()
      -not ($Excluded -contains $name)
    })
  Set-Content -LiteralPath $req -Value $lines -Encoding ascii
  Write-Host "Hub requirements (excluded: $($Excluded -join ', ')):"
  $lines | ForEach-Object { Write-Host "  $_" }
  $site = Join-Path $py 'Lib\site-packages'
  Invoke-Checked 'pip install' {
    & $HostPython -m pip install --disable-pip-version-check --no-cache-dir --no-compile `
      --only-binary=:all: --platform win_amd64 --implementation cp --python-version $minor `
      --target $site -r $req
  }
  # Console-script launchers point at the CI interpreter: useless here.
  $bin = Join-Path $site 'bin'
  if (Test-Path -LiteralPath $bin) { Remove-Item -LiteralPath $bin -Recurse -Force }

  # 4. Hub code (no tests, demo files, databases or caches from a dev checkout).
  $fk = Join-Path $OutDir 'fleet-kit'
  New-Item -ItemType Directory -Path (Join-Path $fk 'scripts') -Force | Out-Null
  Copy-Item -LiteralPath (Join-Path $RepoRoot 'fleet-kit\app') -Destination (Join-Path $fk 'app') -Recurse
  Copy-Item -LiteralPath (Join-Path $RepoRoot 'fleet-kit\scripts\gen_keys.py') -Destination (Join-Path $fk 'scripts')
  foreach ($f in @('start_hub.py', 'embedded_hub.py', 'mcp_server.py', 'requirements.txt')) {
    Copy-Item -LiteralPath (Join-Path $RepoRoot "fleet-kit\$f") -Destination $fk
  }
  $p0 = Join-Path $OutDir 'octopus'
  Copy-Item -LiteralPath (Join-Path $RepoRoot 'octopus') -Destination $p0 -Recurse
  Get-ChildItem -LiteralPath $fk, $p0 -Recurse -Force |
    Where-Object { $_.Name -eq '__pycache__' -or $_.Extension -in '.pyc', '.db' -or $_.Name -like '.demo-*' } |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

  # 5. Precompile with the embedded interpreter itself (its own magic number).
  Invoke-Checked 'compileall' { & $pyexe -m compileall -q $site $fk $p0 }

  # 6. The runtime must import the whole Hub on its own: no host Python on
  #    PATH, a bogus PYTHONPATH, and every sys.path entry inside the payload.
  $savedPath = $env:PATH
  try {
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:PYTHONPATH = 'C:\does-not-exist'
    Push-Location $tmp
    Invoke-Checked 'import check' {
      & $pyexe -B -c "import os, sys, ssl, sqlite3, ctypes, fastapi, uvicorn, pydantic, starlette, httpx, cryptography, app.main, octopus.fleet, mcp_server; hub = os.path.dirname(os.path.dirname(sys.executable)).lower(); outside = [p for p in sys.path if not os.path.abspath(p).lower().startswith(hub)]; assert not outside, outside; print('embedded Hub + MCP facade imports OK on', sys.version.split()[0])"
    }
  } finally {
    Pop-Location
    $env:PATH = $savedPath
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
  }

  # 6b. Tunnel client (cloudflared), verified before it ships.
  $cfUrl = "https://github.com/cloudflare/cloudflared/releases/download/$CloudflaredVersion/cloudflared-windows-amd64.exe"
  $cfExe = Join-Path $OutDir 'cloudflared.exe'
  Write-Host "Downloading $cfUrl"
  Invoke-WebRequest -Uri $cfUrl -OutFile $cfExe -UseBasicParsing
  $cfActual = (Get-FileHash -Algorithm SHA256 -LiteralPath $cfExe).Hash.ToLowerInvariant()
  if ($cfActual -ne $CloudflaredSha256.ToLowerInvariant()) {
    throw "SHA-256 mismatch for cloudflared.exe: expected $CloudflaredSha256, got $cfActual"
  }

  # 7. Manifest.
  $listPy = Join-Path $tmp 'list_dists.py'
  Set-Content -LiteralPath $listPy -Encoding ascii -Value @'
import importlib.metadata as md, json
print(json.dumps(sorted(f"{d.metadata['Name']}=={d.version}" for d in md.distributions())))
'@
  $dists = (& $pyexe -B $listPy) | ConvertFrom-Json
  $commit = $env:GITHUB_SHA
  if (-not $commit) { try { $commit = (git -C $RepoRoot rev-parse HEAD) } catch { $commit = 'unknown' } }
  $files = Get-ChildItem -LiteralPath $OutDir -Recurse -File
  $bytes = ($files | Measure-Object -Sum Length).Sum
  $manifest = [ordered]@{
    python          = $PythonVersion
    cloudflared     = $CloudflaredVersion
    cloudflared_sha256 = $CloudflaredSha256
    python_sha256   = $PythonSha256
    packages        = @($dists)
    excluded        = $Excluded
    source_commit   = "$commit"
    files           = $files.Count
    unpacked_bytes  = $bytes
  }
  $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $OutDir 'payload.json') -Encoding utf8
  Write-Host ("Hub payload: {0} files, {1:N1} MB unpacked" -f $files.Count, ($bytes / 1MB))
  Write-Host "Packages: $($dists -join ', ')"
} finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
