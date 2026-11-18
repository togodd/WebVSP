import { useLocale, type Locale } from '../i18n'

const messages = {
  title: ['工作区', 'Workspace'], close: ['关闭', 'Close'], view: ['查看', 'View'], openModel: ['打开模型', 'Open model'], download: ['下载', 'Download'], delete: ['删除', 'Delete'], cancel: ['取消', 'Cancel'],
  files: ['{count} 个文件', '{count} files'], search: ['按文件名筛选…', 'Filter by filename…'], name: ['名称', 'Name'], size: ['大小', 'Size'], time: ['修改时间', 'Modified'], actions: ['操作', 'Actions'],
  ascending: ['升序', 'Ascending'], descending: ['降序', 'Descending'], unsorted: ['未排序', 'Not sorted'],
  empty: ['工作区里还没有文件。', 'No files in the workspace yet.'], noMatches: ['没有匹配的文件。', 'No matching files.'], hint: ['单击选择，双击查看；右键更多操作', 'Click to select, double-click to view; right-click for more actions'],
  copyPath: ['复制路径', 'Copy path'], copyPaths: ['复制 {count} 个路径', 'Copy {count} paths'], selectAll: ['全选', 'Select all'],
  filesSelected: ['已选择 {count} 个文件', '{count} files selected'], downloadMany: ['下载 {count} 个文件', 'Download {count} files'], deleteMany: ['删除 {count} 个文件', 'Delete {count} files'],
  clearSelection: ['取消选择', 'Clear selection'], openItem: ['打开', 'Open'], viewItem: ['查看', 'View'],
  copies: ['已复制到剪贴板', 'Copied to the clipboard'], copyFailed: ['无法复制路径', 'Could not copy the path'],
  folder: ['文件夹', 'Folder'], newFolder: ['新建文件夹', 'New folder'], newFolderName: ['新建文件夹', 'New folder'],
  rename: ['重命名', 'Rename'], renamed: ['已重命名为 {name}', 'Renamed to {name}'],
  folderCreated: ['已新建文件夹 {name}', 'Created the folder {name}'],
  nameInvalid: ['名称不能为空，也不能包含斜杠或反斜杠', 'A name cannot be empty or contain a slash'],
  up: ['上一级', 'Up'], openFolder: ['打开文件夹', 'Open folder'],
  deleteFolderTitle: ['删除文件夹 {name}？', 'Delete the folder {name}?'],
  deleteFolderWarning: ['文件夹及其中的 {count} 个文件会从工作区删除，无法撤销。', 'The folder and its {count} files will be deleted from the workspace. This cannot be undone.'],
  current: ['当前模型', 'Current model'], resize: ['调整工作区宽度', 'Resize workspace'], pixels: ['{count} 像素', '{count} pixels'],
  openFailed: ['打开模型失败', 'Could not open model'], openFailureWarning: ['读取失败也可能已替换当前模型；请检查当前视图。', 'A failed read may still have replaced the current model. Please check the view.'],
  openConfirm: ['打开模型确认', 'Confirm opening model'], openTitle: ['打开 {name}？', 'Open {name}?'],
  openWarning: ['打开将替换当前模型，未保存的更改可能丢失。即使读取失败也可能无法恢复原模型，请先保存重要内容。', 'Opening replaces the current model. Unsaved changes may be lost, and the original model may not be recoverable even if reading fails. Save important work first.'],
  opening: ['正在打开…', 'Opening…'], continue: ['继续打开', 'Open model'], deleteFile: ['删除文件', 'Delete file'], deleteTitle: ['删除 {name}？', 'Delete {name}?'],
  deleteWarning: ['文件会从工作区删除，无法撤销。', 'The file will be deleted from the workspace. This cannot be undone.'],
  deleteManyTitle: ['删除 {count} 个文件？', 'Delete {count} files?'],
  deleteManyWarning: ['这些文件会从工作区删除，无法撤销。', 'These files will be deleted from the workspace. This cannot be undone.'],
  associatedWarning: ['这是当前模型关联的文件；删除不会清空内存中的模型，请另存模型以保留更改。', 'This file is associated with the current model. Deleting it keeps the model in memory. Save the model elsewhere to keep your changes.'],
  preview: ['预览 {name}', 'Preview {name}'], loading: ['读取中…', 'Loading…'], previewFailed: ['预览失败：{error}', 'Preview failed: {error}'],
  binary: ['二进制文件，无法在页面内预览（{size}）。下载后用桌面工具打开。', 'This binary file cannot be previewed here ({size}). Download it to open in a desktop application.'],
  truncated: ['只显示前 {limit}，原文件 {size}。', 'Showing the first {limit} of {size}.'],
  uploadFiles: ['上传文件…', 'Upload files…'], uploading: ['正在加入工作区…', 'Adding files to the workspace…'],
  uploaded: ['已将 {count} 个文件加入工作区', 'Added {count} file(s) to the workspace'],
  uploadedTo: ['已将 {count} 个文件加入 {path}', 'Added {count} file(s) to {path}'],
  uploadFailed: ['上传失败：{error}', 'Could not upload files: {error}'],
  'persistence-loading': ['正在从浏览器存储恢复工作区…', 'Restoring workspace from browser storage…'],
  'persistence-ready': ['工作区保存在此浏览器中', 'Workspace stored in this browser'],
  'persistence-saving': ['正在将工作区保存到此浏览器…', 'Saving workspace to this browser…'],
  'persistence-error': ['浏览器存储操作失败；刷新前请下载重要文件。', 'Browser storage failed. Download important files before reloading.'],
  'persistence-readonly': ['工作区只读；刷新前请下载未保存的文件。', 'Workspace is read-only. Download unsaved files before reloading.'],
  downloading: ['下载 {name}…', 'Downloading {name}…'], downloaded: ['已发起下载：{name}', 'Download started: {name}'], deleted: ['已删除 {name}', 'Deleted {name}'], operationFailed: ['操作失败：{error}', 'Operation failed: {error}'],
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
  'Expected a VSP3 file path inside /work': '请选择工作区内的 VSP3 文件路径',
  'Model was opened, but no model snapshot is available': '模型已打开，但无法获取模型快照',
  'Model open failed and the model view could not be refreshed; the previous model may have been replaced': '打开模型失败且无法刷新视图；原模型可能已被替换',
  'Model was opened, but the model view could not be refreshed': '模型已打开，但无法刷新模型视图',
  'Model file not found in the engine file system': '引擎文件系统中找不到模型文件',
  'File not found in the engine file system': '引擎文件系统中找不到文件',
  'Invalid file name': '无效的文件名', 'Open cancelled': '已取消打开', 'Save cancelled': '已取消保存',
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
