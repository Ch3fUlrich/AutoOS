# local-stack.ps1 — dot-sourced by the setup scripts: find the LOCAL Omnigraph stack.
#
# The PowerShell twin of local-stack.sh. Names come from ..\local-stack.env (one place);
# the container is looked up under its current name first, then under the legacy one, and
# the docker network always comes from `docker inspect` of whichever answers.
#
#   $ls = Get-LocalStack          # .Name .Net .Found .Port .Url
# .Url is the API URL a CONTAINER on that network uses (the container name, never localhost).

# The folder of THIS file, taken once when it is dot-sourced: $PSScriptRoot inside a function
# is read at call time and must not decide where local-stack.env is looked for.
$script:LocalStackDir = $PSScriptRoot

function Get-LocalStackSetting {
  param([string]$Key)
  $cur = [Environment]::GetEnvironmentVariable($Key)
  if ($cur) { return $cur }
  $file = Join-Path (Split-Path -Parent $script:LocalStackDir) 'local-stack.env'
  if (-not (Test-Path -LiteralPath $file)) { return '' }
  $val = ''
  foreach ($line in [System.IO.File]::ReadAllLines($file)) {
    if ($line -match "^\s*$([regex]::Escape($Key))\s*=\s*([^#\s]*)") { $val = $Matches[1] }
  }
  return $val
}

function Get-LocalStack {
  $cont   = Get-LocalStackSetting 'LOCAL_SERVER_CONTAINER'
  $legacy = Get-LocalStackSetting 'LOCAL_SERVER_LEGACY_CONTAINER'
  $port   = Get-LocalStackSetting 'LOCAL_SERVER_PORT'
  $net    = Get-LocalStackSetting 'LOCAL_NET_DEFAULT'
  $found  = $false; $name = $cont
  if (Get-Command docker -ErrorAction SilentlyContinue) {
    $fmt = '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}'
    foreach ($n in @($cont, $legacy)) {
      if (-not $n) { continue }
      $got = $null
      # 'Continue' per candidate: 5.1 turns a native command's stderr into a terminating
      # error under Stop, which would end the lookup before the legacy name is tried.
      $prevEap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
      try { $got = (& docker inspect $n --format $fmt 2>$null | Where-Object { $_ } | Select-Object -First 1) } catch { $got = $null }
      finally { $ErrorActionPreference = $prevEap }
      if ($got) { $name = $n; $net = "$got".Trim(); $found = $true; break }
    }
  }
  [pscustomobject]@{ Name = $name; Net = $net; Found = $found; Port = $port; Url = "http://${name}:${port}" }
}
