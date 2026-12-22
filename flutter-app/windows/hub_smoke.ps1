<#
.SYNOPSIS
  CI smoke test of the embedded Hub payload on Windows (build-windows job).

.DESCRIPTION
  Uses only the payload (no host Python on PATH) and a throwaway data dir:
  1. --prepare-only: keys issued, three agents seeded; hub-keys.env grants
     access to nobody but the current user and SYSTEM.
  2. A second launcher on the same data dir exits 75 and starts nothing.
  3. With port 8000 taken, the Hub serves on another port, /health is ok,
     GET /agents (tenant key) lists console / orchestrator / worker (Active),
     POST /tasks creates a task the way the app does. The key never appears
     in hub.log.
  5. The embedded MCP facade (hub\fleet-kit\mcp_server.py on the payload
     interpreter) answers initialize + tools/list + tools/call list_agents
     over stdio with an agent key -- the exact command an external MCP
     host config would use against an installed Octopus.
  4. The Hub watches its parent (this pwsh); it is stopped at the end.
  Never prints a key value.
#>
[CmdletBinding()]
param([Parameter(Mandatory = $true)] [string] $HubDir)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$HubDir = (Resolve-Path -LiteralPath $HubDir).Path
$py = Join-Path $HubDir 'python\python.exe'
$pyw = Join-Path $HubDir 'python\pythonw.exe'
$launcher = Join-Path $HubDir 'fleet-kit\embedded_hub.py'
$data = Join-Path ([IO.Path]::GetTempPath()) ("octopus-hub-smoke-" + [guid]::NewGuid())
$log = Join-Path $data 'logs\hub.log'

# Prove no host Python is involved.
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot;$env:SystemRoot\System32\WindowsPowerShell\v1.0"
Remove-Item Env:PYTHONPATH, Env:PYTHONHOME -ErrorAction SilentlyContinue

function Show-LogAndThrow([string] $Message) {
  if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log | Select-Object -Last 80 | Write-Host }
  throw $Message
}

# 1. Prepare.
& $py -B -X utf8 $launcher --data-dir $data --prepare-only
if ($LASTEXITCODE -ne 0) { Show-LogAndThrow "prepare failed with exit code $LASTEXITCODE" }
$keysFile = Join-Path $data 'hub-keys.env'
$me = [Security.Principal.WindowsIdentity]::GetCurrent().User
$system = New-Object Security.Principal.SecurityIdentifier('S-1-5-18')
foreach ($target in @($data, $keysFile)) {
  foreach ($rule in (Get-Acl -LiteralPath $target).Access) {
    $sid = $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier])
    if ($sid -ne $me -and $sid -ne $system) { throw "$target grants access to $($rule.IdentityReference)" }
  }
}
if (-not (Get-Acl -LiteralPath $data).AreAccessRulesProtected) { throw "$data still inherits permissions from its parent" }
Write-Host 'keys file and data dir: current user + SYSTEM only'

$keyLine = Select-String -LiteralPath $keysFile -Pattern '^export FLEET_API_KEY=(.+)$' | Select-Object -First 1
if ($null -eq $keyLine) { throw 'FLEET_API_KEY missing from hub-keys.env' }
$key = $keyLine.Matches[0].Groups[1].Value.Trim("'")

# 3a. Occupy 8000 so the port fallback is exercised (if it is already taken, fine too).
$blocker = $null
try {
  $blocker = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 8000)
  $blocker.Start()
} catch { $blocker = $null; Write-Host 'port 8000 already in use on this runner' }

$hub = $null
try {
  $hub = Start-Process -FilePath $pyw -PassThru -ArgumentList (
    "-B -X utf8 `"$launcher`" --data-dir `"$data`" --parent-pid $PID --instance ci-smoke")
  $port = $null
  $deadline = (Get-Date).AddSeconds(90)
  while ((Get-Date) -lt $deadline -and $null -eq $port) {
    if ($hub.HasExited) { Show-LogAndThrow "Hub exited early with code $($hub.ExitCode)" }
    $statePath = Join-Path $data 'hub.json'
    if (Test-Path -LiteralPath $statePath) {
      try {
        $state = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
        if ($state.instance -eq 'ci-smoke') {
          $health = Invoke-RestMethod -Uri "http://127.0.0.1:$($state.port)/health" -TimeoutSec 2
          if ($health.status -eq 'ok') { $port = [int]$state.port }
        }
      } catch { }
    }
    if ($null -eq $port) { Start-Sleep -Milliseconds 500 }
  }
  if ($null -eq $port) { Show-LogAndThrow 'Hub did not become healthy within 90 s' }
  if ($port -eq 8000) { throw 'Hub took port 8000 although it was occupied' }
  Write-Host "Hub healthy on 127.0.0.1:$port"

  # 2. No second Hub on the same data dir.
  & $py -B -X utf8 $launcher --data-dir $data --prepare-only
  if ($LASTEXITCODE -ne 75) { throw "second launcher exited $LASTEXITCODE, expected 75 (already running)" }

  # 3b. The acceptance path: three Active agents, then create a task.
  $headers = @{ 'X-API-Key' = $key }
  $agents = @(Invoke-RestMethod -Uri "http://127.0.0.1:$port/agents" -Headers $headers)
  $ids = ($agents | ForEach-Object { $_.agent_id } | Sort-Object) -join ','
  if ($ids -ne 'console,orchestrator,worker') { throw "unexpected agents: $ids" }
  if (@($agents | Where-Object { $_.status -ne 'Active' }).Count -ne 0) { throw 'not all demo agents are Active' }
  $body = @{ agent_id = 'worker'; title = 'embedded hub smoke'; body = 'hello from CI' } | ConvertTo-Json
  $task = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/tasks" -Headers $headers `
    -ContentType 'application/json' -Body $body
  if (-not $task.task_id) { throw 'task creation returned no task_id' }
  Write-Host "agents: $ids; task created"

  # 5a. The agent key in hub-keys.env names orchestrator-a, which the
  # embedded seed (console/orchestrator/worker) does not register; an
  # agent credential is live only while its agent is Active, so admit it
  # through the real flow first (register -> subscription -> verify ->
  # owner confirmation -> approve), all with the tenant key.
  $mcpAgent = 'orchestrator-a'
  $regBody = @{ agent_id = $mcpAgent; name = 'MCP smoke'; endpoint = 'http://127.0.0.1:9/mcp-smoke' } | ConvertTo-Json
  Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/agents" -Headers $headers -ContentType 'application/json' -Body $regBody | Out-Null
  $sha256 = [Security.Cryptography.SHA256]::Create()
  $refHash = ([BitConverter]::ToString($sha256.ComputeHash([Text.Encoding]::UTF8.GetBytes('hub-smoke-mcp-subscription')))).Replace('-', '').ToLower()
  $subBody = @{ vendor = 'muse'; plan_label = 'Muse Pro'; account_ref_hash = $refHash; reference = 'hub-smoke'; expires_at = '2030-01-01T00:00:00Z'; notes = 'hub smoke' } | ConvertTo-Json
  Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/agents/$mcpAgent/subscription" -Headers $headers -ContentType 'application/json' -Body $subBody | Out-Null
  $verifyBody = @{ verified_by = 'hub-smoke'; notes = 'hub smoke' } | ConvertTo-Json
  Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/agents/$mcpAgent/subscription/verify" -Headers $headers -ContentType 'application/json' -Body $verifyBody | Out-Null
  $apprBody = @{ operation = 'agent.admit'; target = $mcpAgent; reason = 'hub smoke' } | ConvertTo-Json
  $approval = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/approvals" -Headers $headers -ContentType 'application/json' -Body $apprBody
  $grantBody = @{ reason = 'hub smoke' } | ConvertTo-Json
  Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/approvals/$($approval.approval_id)/approve" -Headers $headers -ContentType 'application/json' -Body $grantBody | Out-Null
  $approveBody = @{ approval_id = $approval.approval_id } | ConvertTo-Json
  $admitted = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/agents/$mcpAgent/approve" -Headers $headers -ContentType 'application/json' -Body $approveBody
  if ($admitted.status -ne 'Active') { throw "MCP smoke agent not Active: $($admitted.status)" }
  Write-Host 'MCP smoke agent admitted Active'

  # 5. Embedded MCP facade over stdio, agent key only (never the tenant key).
  $agentKeyLine = Select-String -LiteralPath $keysFile -Pattern '^export FLEET_AGENT_A_KEY=(.+)$' | Select-Object -First 1
  if ($null -eq $agentKeyLine) { throw 'FLEET_AGENT_A_KEY missing from hub-keys.env' }
  $agentKey = $agentKeyLine.Matches[0].Groups[1].Value.Trim("'")
  $psi = [Diagnostics.ProcessStartInfo]::new()
  $psi.FileName = $py
  $psi.Arguments = "-B -X utf8 `"$HubDir\fleet-kit\mcp_server.py`""
  $psi.UseShellExecute = $false
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.Environment['FLEET_HUB_URL'] = "http://127.0.0.1:$port"
  $psi.Environment['FLEET_AGENT_API_KEY'] = $agentKey
  $psi.Environment['FLEET_AGENT_ID'] = 'orchestrator-a'
  $psi.Environment.Remove('FLEET_API_KEY') | Out-Null
  $mcp = [Diagnostics.Process]::Start($psi)
  try {
    $reqs = @(
      '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"hub-smoke","version":"0"}}}',
      '{"jsonrpc":"2.0","method":"notifications/initialized"}',
      '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}',
      '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_agents","arguments":{}}}'
    )
    # Keep stdin open until the tools/call response arrives: closing it
    # right away lets the stdio server exit on EOF before the async
    # tool call (an HTTP round-trip to the Hub) completes.
    $mcp.StandardInput.AutoFlush = $true
    foreach ($r in $reqs) { $mcp.StandardInput.WriteLine($r) }
    $outLines = @()
    $deadline = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $deadline) {
      $readTask = $mcp.StandardOutput.ReadLineAsync()
      if (-not $readTask.Wait(30000)) { throw 'embedded MCP facade did not respond within 30 s' }
      $line = $readTask.Result
      if ($null -eq $line) { break }
      if ($line.Trim()) { $outLines += $line }
      if (@($outLines | Where-Object { $_ -match '"id":3' }).Count -gt 0) { break }
    }
    $mcp.StandardInput.Close()
    if (-not $mcp.WaitForExit(30000)) { throw 'embedded MCP facade did not exit within 30 s' }
    $out = $outLines -join "`n"
    $byId = @{}
    foreach ($line in ($out -split "`n")) {
      if ($line.Trim()) { $msg = $line | ConvertFrom-Json; if ($msg.id) { $byId[[int]$msg.id] = $msg } }
    }
    foreach ($wantId in @(1, 2, 3)) {
      if (-not $byId.ContainsKey($wantId) -or $null -eq $byId[$wantId].PSObject.Properties['result']) {
        throw "MCP response $wantId missing result: $out"
      }
    }
    if ($byId[1].result.serverInfo.name -ne 'fleet-kit') { throw "MCP initialize failed: $out" }
    $toolNames = @($byId[2].result.tools | ForEach-Object { $_.name })
    foreach ($want in @('create_task', 'get_events', 'list_agents', 'list_deliveries', 'list_approvals', 'group_send')) {
      if ($toolNames -notcontains $want) { throw "MCP tools/list missing $want (got: $($toolNames -join ','))" }
    }
    $callText = $byId[3].result.content[0].text
    if ($callText -notmatch '"ok": true') { throw "MCP list_agents call failed: $callText" }
    Write-Host "embedded MCP facade: $($toolNames.Count) tools, list_agents ok"
  } finally {
    if (-not $mcp.HasExited) { $mcp.Kill() }
  }

  if ((Get-Content -Raw -LiteralPath $log).Contains($key)) { throw 'tenant key leaked into hub.log' }
  Write-Host 'embedded Hub smoke test passed'
} finally {
  if ($null -ne $hub -and -not $hub.HasExited) { Stop-Process -Id $hub.Id -Force }
  if ($null -ne $blocker) { $blocker.Stop() }
  Remove-Item -LiteralPath $data -Recurse -Force -ErrorAction SilentlyContinue
}

# The second-launcher check leaves $LASTEXITCODE=75; without this the
# pwsh step wrapper reports failure even though every check passed.
exit 0
