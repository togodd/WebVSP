param(
  [switch]$RemoveVolumes
)

$ErrorActionPreference = 'Stop'
$containerName = 'webvsp'
$volumeName = 'webvsp-data'

$existing = (& docker ps -a --filter "name=^/${containerName}$" --format '{{.Names}}')
if ($existing -and $existing.Trim() -eq $containerName) {
  & docker rm -f $containerName | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "停止并删除容器 $containerName 失败。" }
  Write-Host "已停止并移除容器 $containerName（数据卷 $volumeName 已保留）。"
} else {
  Write-Host "容器 $containerName 未运行。"
}

if ($RemoveVolumes) {
  Write-Warning "将删除 $volumeName 数据卷，项目、会话、知识库和模型供应商配置都会丢失。"
  $answer = Read-Host '输入 DELETE 确认'
  if ($answer -ne 'DELETE') { throw '已取消。' }
  $vol = (& docker volume ls --filter "name=^${volumeName}$" --format '{{.Name}}')
  if ($vol -and $vol.Trim() -eq $volumeName) {
    & docker volume rm $volumeName | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "删除数据卷 $volumeName 失败。" }
    Write-Host "已删除数据卷 $volumeName。"
  }
}
