param(
  [int]$Port = 8090,
  [string]$Archive = '',
  [string]$Platform = 'linux/amd64',
  [string]$Image = 'webvsp:local',
  [switch]$NoBuild,
  [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).ProviderPath
Set-Location $root

$containerName = 'webvsp'
$volumeName = 'webvsp-data'

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  throw '未找到 docker。请先安装并启动 Docker Desktop。'
}
$osType = (& docker info --format '{{.OSType}}')
if ($LASTEXITCODE -ne 0 -or $osType.Trim() -ne 'linux') {
  throw 'Docker Desktop 必须使用 Linux containers；请在托盘菜单切换到 Linux containers 后重试。'
}

if ($Archive) {
  $archivePath = (Resolve-Path $Archive).ProviderPath
  Write-Host "导入离线镜像归档（与内网容器云同源产物）：$archivePath"
  $loadOutput = & docker load -i $archivePath
  if ($LASTEXITCODE -ne 0) { throw 'docker load 失败；请检查镜像归档是否完整。' }
  $loadedImage = ''
  foreach ($line in $loadOutput) {
    Write-Host $line
    if ($line -match '^Loaded image:\s*(.+)$') {
      $loadedImage = $Matches[1].Trim()
    }
  }
  if (-not $loadedImage) {
    throw '未能从 docker load 输出中识别镜像标签；请确认归档由 build-cloud-arm64.sh 或 docker save 导出。'
  }
  $Image = $loadedImage
} elseif (-not $NoBuild) {
  Write-Host "构建单容器镜像 $Image ($Platform，与内网容器云同一 Dockerfile 与构建参数)..."
  $buildArgs = @(
    'buildx', 'build',
    '--platform', $Platform,
    '--provenance=false',
    '--sbom=false',
    '--load',
    '-f', 'deploy/docker/Dockerfile',
    '-t', $Image
  )
  foreach ($proxyVar in @('HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy')) {
    $val = [Environment]::GetEnvironmentVariable($proxyVar)
    if ($val) {
      if ($proxyVar -notmatch '^no_proxy$') {
        $val = $val -replace '(?i)^(https?://)(localhost|127\.0\.0\.1)(?=[:/]|$)', '${1}host.docker.internal'
      }
      $buildArgs += @('--build-arg', "${proxyVar}=${val}")
    }
  }
  $buildArgs += '.'
  & docker @buildArgs
  if ($LASTEXITCODE -ne 0) { throw 'docker buildx build 失败；请查看上方构建日志。' }
}

$imagePlatform = (& docker image inspect $Image --format '{{.Os}}/{{.Architecture}}').Trim()
if ($LASTEXITCODE -ne 0 -or -not $imagePlatform) {
  throw "未找到本地镜像：$Image"
}

& docker volume create $volumeName | Out-Null
if ($LASTEXITCODE -ne 0) { throw "创建数据卷 $volumeName 失败。" }

$existing = (& docker ps -a --filter "name=^/${containerName}$" --format '{{.Names}}')
if ($existing -and $existing.Trim() -eq $containerName) {
  Write-Host "替换旧容器 $containerName（保留数据卷 $volumeName）..."
  & docker rm -f $containerName | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "移除旧容器 $containerName 失败。" }
}

$runArgs = @(
  'run', '-d',
  '--name', $containerName,
  '--platform', $imagePlatform,
  '--restart', 'unless-stopped',
  '-p', "${Port}:8000",
  '-v', "${volumeName}:/data",
  $Image
)

Write-Host "启动单容器 $containerName ($imagePlatform，端口 ${Port}->8000，挂载 ${volumeName}->/data，零必填环境变量)..."
& docker @runArgs | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'docker run 失败；请检查端口是否被占用。' }

$url = "http://localhost:$Port/"
$healthUrl = "http://127.0.0.1:$Port/api/health"
$entryUrl = "http://127.0.0.1:$Port/"
Write-Host '等待 SQLite 初始化与服务就绪...'
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
  Start-Sleep -Seconds 2
  $status = (& docker inspect --format '{{.State.Status}}' $containerName).Trim()
  $restarts = [int](& docker inspect --format '{{.RestartCount}}' $containerName).Trim()
  if ($status -ne 'running' -or $restarts -gt 0) {
    & docker logs --tail 80 $containerName
    throw "容器 $containerName 启动失败（状态：$status，重启次数：$restarts），请查看上方日志。"
  }
  try {
    $healthResp = Invoke-WebRequest -UseBasicParsing -Uri $healthUrl -TimeoutSec 3
    $entryResp = Invoke-WebRequest -UseBasicParsing -Uri $entryUrl -TimeoutSec 3
    if ($healthResp.StatusCode -eq 200 -and $healthResp.Content -match 'ok' -and $entryResp.StatusCode -eq 200) {
      $ready = $true
      break
    }
  } catch {
  }
}
if (-not $ready) {
  & docker logs --tail 80 $containerName
  throw '服务未在 120 秒内就绪。'
}

Write-Host "WebVSP 已就绪：$url （镜像：$Image，架构：$imagePlatform）"
if (-not $NoBrowser) { Start-Process $url }
