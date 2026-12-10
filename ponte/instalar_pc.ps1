# Instala o agente da Ponte no PC (Windows). Rode no PowerShell como Administrador:
#   cd <pasta do repositório>\ponte ; .\instalar_pc.ps1
# ou, sem clonar:
#   irm https://raw.githubusercontent.com/rolandinhobr/kit-render-mac-pc/main/ponte/instalar_pc.ps1 | iex
# No fim ele imprime o IP e o token que o Mac usa em `pc conectar`.
$ErrorActionPreference = 'Stop'
$Porta = 17851
$Raw = 'https://raw.githubusercontent.com/rolandinhobr/kit-render-mac-pc/main/ponte'
$Dest = Join-Path $env:LOCALAPPDATA 'PonteKit'
New-Item -ItemType Directory -Force -Path $Dest | Out-Null

function Atualiza-Path {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

# 1. Python
$py = (Get-Command python -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*WindowsApps*' } | Select-Object -First 1).Source
if (-not $py) {
  Write-Host 'Instalando Python 3.12 (winget)...'
  winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements --silent | Out-Null
  Atualiza-Path
  $py = (Get-Command python -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*WindowsApps*' } | Select-Object -First 1).Source
  if (-not $py) { $py = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe' }
}
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
Write-Host "Python: $py"

# 2. FFmpeg com NVENC (build completo do Gyan)
$ff = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source
if (-not $ff) {
  Write-Host 'Instalando FFmpeg (winget Gyan.FFmpeg, com NVENC)...'
  winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements --silent | Out-Null
  Atualiza-Path
  $ff = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source
  if (-not $ff) { $ff = (Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1).FullName }
}
if ($ff) {
  Set-Content -Path (Join-Path $Dest 'ffmpeg_dir.txt') -Value (Split-Path $ff) -Encoding ascii
  $nv = & $ff -hide_banner -encoders 2>$null | Select-String 'nvenc'
  Write-Host "FFmpeg: $ff  (NVENC: $(if ($nv) { 'sim' } else { 'NAO - confira o driver NVIDIA' }))"
} else { Write-Warning 'FFmpeg não encontrado depois da instalação. Instale à mão e rode este script de novo.' }

# 3. GPU
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($smi) { & nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader } else { Write-Warning 'nvidia-smi não encontrado: placa NVIDIA sem driver? A Ponte roda, mas sem medir a GPU.' }

# 4. Agente
$local = if ($PSScriptRoot) { Join-Path $PSScriptRoot 'agente.py' } else { $null }
if ($local -and (Test-Path $local)) { Copy-Item $local (Join-Path $Dest 'agente.py') -Force }
else { Invoke-WebRequest "$Raw/agente.py" -OutFile (Join-Path $Dest 'agente.py') -UseBasicParsing }
$tokArq = Join-Path $Dest 'token.txt'
if (-not (Test-Path $tokArq)) { -join ((1..24) | ForEach-Object { '{0:x2}' -f (Get-Random -Max 256) }) | Set-Content $tokArq -Encoding ascii }
$token = (Get-Content $tokArq -Raw).Trim()

# o agente põe o FFmpeg no PATH dos jobs
$lanc = Join-Path $Dest 'iniciar.cmd'
@"
@echo off
for /f "usebackq delims=" %%d in ("$Dest\ffmpeg_dir.txt") do set "PATH=%%d;%PATH%"
cd /d "$Dest"
"$pyw" "$Dest\agente.py" --porta $Porta
"@ | Set-Content $lanc -Encoding ascii

# 5. Firewall (rede privada) e inicialização no logon
try {
  if (-not (Get-NetFirewallRule -DisplayName 'PonteKit Agente' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName 'PonteKit Agente' -Direction Inbound -Protocol TCP -LocalPort $Porta -Action Allow -Profile Private,Domain | Out-Null
  }
} catch { Write-Warning "Sem permissão para o firewall (rode como Administrador): libere a porta TCP $Porta." }
$acao = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$lanc`""
$gat = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$conf = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'PonteKit Agente' -Action $acao -Trigger $gat -Settings $conf -Force | Out-Null
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like '*PonteKit*agente.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-ScheduledTask -TaskName 'PonteKit Agente'
Start-Sleep 3

# rede da casa como Privada (senão o firewall bloqueia)
Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Public' } | ForEach-Object {
  try { Set-NetConnectionProfile -InterfaceIndex $_.InterfaceIndex -NetworkCategory Private } catch {}
}

$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254*' -and $_.PrefixOrigin -ne 'WellKnown' } |
  Sort-Object { if ($_.InterfaceAlias -like '*Ethernet*') { 0 } else { 1 } } | Select-Object -First 1).IPAddress
try { $ok = (Invoke-RestMethod "http://127.0.0.1:$Porta/saude" -TimeoutSec 5).ok } catch { $ok = $false }
Write-Host ''
Write-Host "Agente rodando: $ok"
Write-Host "No Mac, rode:   pc conectar $ip $token"
