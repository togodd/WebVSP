param(
  [string]$Output = ''
)

$ErrorActionPreference = 'Stop'
$containerName = 'webvsp'
$volumeName = 'webvsp-data'

if (-not $Output) {
  $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
  $Output = Join-Path $PSScriptRoot "webvsp-data-$stamp.tar.gz"
}
$Output = [System.IO.Path]::GetFullPath($Output)
$dir = Split-Path -Parent $Output
if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
$name = Split-Path -Leaf $Output

$image = 'webvsp:local'
$wasRunning = $false
$existing = (& docker ps -a --filter "name=^/${containerName}$" --format '{{.Names}}')
if ($existing -and $existing.Trim() -eq $containerName) {
  $cfgImage = (& docker inspect --format '{{.Config.Image}}' $containerName).Trim()
  if ($cfgImage) { $image = $cfgImage }
  $wasRunning = ((& docker inspect --format '{{.State.Running}}' $containerName).Trim() -eq 'true')
}

$imagePlatform = (& docker image inspect $image --format '{{.Os}}/{{.Architecture}}').Trim()
if ($LASTEXITCODE -ne 0 -or -not $imagePlatform) {
  throw "未找到可用于备份的本地镜像：$image"
}

if ($wasRunning) {
  Write-Host '停止应用写入，生成一致性备份...'
  & docker stop $containerName | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "停止容器 $containerName 失败。" }
}
try {
  & docker run --rm --platform $imagePlatform --user 0:0 --entrypoint /bin/sh `
    -v "${volumeName}:/data:ro" -v "${dir}:/backup" $image `
    -c 'tar czf "/backup/$1" -C /data .' _ $name
  if ($LASTEXITCODE -ne 0) { throw '备份归档失败。' }
} finally {
  if ($wasRunning) {
    & docker start $containerName | Out-Null
  }
}
Write-Host "备份完成：$Output"
