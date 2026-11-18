import { useLocale, type Locale } from '../i18n'

const messages = {
  title: ['工作区', 'Workspace'], close: ['关闭', 'Close'], view: ['查看', 'View'], download: ['下载', 'Download'], delete: ['删除', 'Delete'], cancel: ['取消', 'Cancel'],
  files: ['{count} 个文件', '{count} files'], search: ['按文件名筛选…', 'Filter by filename…'], name: ['名称', 'Name'], size: ['大小', 'Size'], time: ['修改时间', 'Modified'], actions: ['操作', 'Actions'],
  ascending: ['升序', 'Ascending'], descending: ['降序', 'Descending'], unsorted: ['未排序', 'Not sorted'],
  empty: ['/work 里还没有文件。', 'No files in /work yet.'], noMatches: ['没有匹配的文件。', 'No matching files.'], hint: ['双击查看，右键更多操作', 'Double-click to view; right-click for more actions'],
  current: ['当前模型', 'Current model'], resize: ['调整工作区宽度', 'Resize workspace'], pixels: ['{count} 像素', '{count} pixels'],
  openFailed: ['打开模型失败', 'Could not open model'], openFailureWarning: ['读取失败也可能已替换当前模型；请检查当前视图。', 'A failed read may still have replaced the current model. Please check the view.'],
  openConfirm: ['打开模型确认', 'Confirm opening model'], openTitle: ['打开 {name}？', 'Open {name}?'],
  openWarning: ['打开将替换当前模型，未保存的更改可能丢失。即使读取失败也可能无法恢复原模型，请先保存重要内容。', 'Opening replaces the current model. Unsaved changes may be lost, and the original model may not be recoverable even if reading fails. Save important work first.'],
  opening: ['正在打开…', 'Opening…'], continue: ['继续打开', 'Open model'], deleteFile: ['删除文件', 'Delete file'], deleteTitle: ['删除 {name}？', 'Delete {name}?'],
  deleteWarning: ['文件会从 /work 删除，无法撤销。', 'The file will be deleted from /work. This cannot be undone.'],
  associatedWarning: ['这是当前模型关联的文件；删除不会清空内存中的模型，请另存模型以保留更改。', 'This file is associated with the current model. Deleting it keeps the model in memory. Save the model elsewhere to keep your changes.'],
  preview: ['预览 {name}', 'Preview {name}'], loading: ['读取中…', 'Loading…'], previewFailed: ['预览失败：{error}', 'Preview failed: {error}'],
  binary: ['二进制文件，无法在页面内预览（{size}）。下载后用桌面工具打开。', 'This binary file cannot be previewed here ({size}). Download it to open in a desktop application.'],
  truncated: ['只显示前 {limit}，原文件 {size}。', 'Showing the first {limit} of {size}.'],
  chooseFolder: ['选择文件夹', 'Choose folder'], addFiles: ['添加文件', 'Add files'], sync: ['同步', 'Sync'],
  unmounted: ['未挂载文件夹 · 相对路径指向 /work', 'No folder mounted · Relative paths use /work'],
  mounted: ['文件夹：{name} · {count} 个文件 · {access}', 'Folder: {name} · {count} files · {access}'], writable: ['可写', 'Writable'], readOnly: ['只读', 'Read-only'],
  folderUnsupported: ['此浏览器不支持选择文件夹，请用“添加文件”', 'Folder selection is unavailable in this browser. Use “Add files” instead.'],
  cancelled: ['已取消', 'Cancelled'], folderFailed: ['选择文件夹失败：{error}', 'Could not choose folder: {error}'], addFailed: ['添加文件失败：{error}', 'Could not add files: {error}'],
  limits: ['超出数量、深度或大小上限，部分文件未载入', 'Some files were not loaded because the file count, depth or size limit was exceeded.'],
  added: ['已暂存 {count} 个文件；在工作区打开 .vsp3 文件以载入模型', 'Staged {count} files. Open a .vsp3 file in the workspace to load a model.'],
  addedLimited: ['已暂存 {count} 个文件；超出大小上限，部分文件未载入', 'Staged {count} files. Some files exceeded the size limit and were not loaded.'],
  synced: ['已同步 {count} 个文件', 'Synced {count} files'], syncPartial: ['已同步 {count} 个文件，{failed} 个失败', 'Synced {count} files; {failed} failed'], syncFailed: ['同步失败：{error}', 'Sync failed: {error}'], autoSyncFailed: ['自动同步失败：{error}', 'Automatic sync failed: {error}'],
  downloading: ['下载 {name}…', 'Downloading {name}…'], downloaded: ['已下载 {name}', 'Downloaded {name}'], deleted: ['已删除 {name}', 'Deleted {name}'], operationFailed: ['操作失败：{error}', 'Operation failed: {error}'],
} as const
export type WorkspaceKey = keyof typeof messages
export type WorkspaceParams = Record<string, string | number>
export type WorkspaceMessage = string | { key: WorkspaceKey; params?: WorkspaceParams }
/** Store keys and raw parameters, never a translated sentence. */
export function workspaceMessage(key: WorkspaceKey, params?: WorkspaceParams): WorkspaceMessage { return { key, params } }
export function wt(key: WorkspaceKey, params?: WorkspaceParams, locale: Locale = useLocale.getState().locale): string {
  let text: string = messages[key][locale === 'zh' ? 0 : 1]
  for (const [name, value] of Object.entries(params ?? {})) text = text.replaceAll(`{${name}}`, String(value))
  return text
}
export function useWorkspaceText() { useLocale((s) => s.locale); return wt }

const knownErrors: Record<string, string> = {
  'Expected a VSP3 file path inside /work': '请选择 /work 内的 VSP3 文件路径',
  'Model was opened, but no model snapshot is available': '模型已打开，但无法获取模型快照',
  'Model open failed and the model view could not be refreshed; the previous model may have been replaced': '打开模型失败且无法刷新视图；原模型可能已被替换',
  'Model was opened, but the model view could not be refreshed': '模型已打开，但无法刷新模型视图',
  'Model file not found in the engine file system': '引擎文件系统中找不到模型文件',
  'File not found in the engine file system': '引擎文件系统中找不到文件',
  'No workspace folder': '尚未选择工作区文件夹', 'Invalid file name': '无效的文件名', 'Open cancelled': '已取消打开', 'Save cancelled': '已取消保存',
}
/** Translate known API errors at render time; preserve unknown engine/browser diagnostics. */
export function workspaceError(error: string): string {
  if (useLocale.getState().locale !== 'zh') return error
  if (knownErrors[error]) return knownErrors[error]
  return error.replace(/^File not found: /, '找不到文件：')
}
export function renderWorkspaceMessage(message: WorkspaceMessage): string {
  if (typeof message === 'string') return workspaceError(message)
  const params = { ...message.params }
  if (typeof params.error === 'string') params.error = workspaceError(params.error)
  return wt(message.key, params)
}
