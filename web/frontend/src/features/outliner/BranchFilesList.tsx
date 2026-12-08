import { useEffect, useMemo, useRef, useState } from 'react'
import { useCandidateApply } from '../../agent/candidateApply'
import { useCandidateView } from '../../agent/candidateView'
import { openWorkspaceModel } from '../../api/openWorkspaceModel'
import { readEngineFile, uploadWorkspaceFiles } from '../../api/wasmEngine'
import {
  classify,
  formatSize,
  isPreviewable,
  readImagePreview,
  readTextPreview,
  WORKSPACE_ROOT,
  type WorkspaceFile,
} from '../../api/workspaceFiles'
import { useWorkspacePersistence } from '../../api/workspacePersistence'
import { Button } from '../../design-system/primitives'
import { useLocale } from '../../i18n'
import { useStore } from '../../store'
import { useViewer } from '../../viewer/store'
import { renderWorkspaceMessage } from '../../workspace/i18n'
import { useModelAssociation } from '../../workspace/modelAssociation'
import { useWorkspaceFiles, visibleFiles } from '../../workspace/store'

export function BranchFilesList({ filter }: { filter: string }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const root = useWorkspaceFiles((s) => s.root)
  const files = useWorkspaceFiles((s) => s.files)
  const sort = useWorkspaceFiles((s) => s.sort)
  const descending = useWorkspaceFiles((s) => s.descending)
  const message = useWorkspaceFiles((s) => s.message)
  const recentPaths = useWorkspaceFiles((s) => s.recentPaths)
  const setOpen = useWorkspaceFiles((s) => s.setOpen)
  const enter = useWorkspaceFiles((s) => s.enter)
  const up = useWorkspaceFiles((s) => s.up)
  const refresh = useWorkspaceFiles((s) => s.refresh)
  const download = useWorkspaceFiles((s) => s.download)
  const remove = useWorkspaceFiles((s) => s.remove)
  const mkdir = useWorkspaceFiles((s) => s.mkdir)
  const rename = useWorkspaceFiles((s) => s.rename)
  const persistState = useWorkspacePersistence((s) => s.state)
  const persistError = useWorkspacePersistence((s) => s.error)
  const associatedPath = useModelAssociation((s) => s.path)
  const tree = useStore((s) => s.tree)
  const run = useStore((s) => s.run)
  const uploadInput = useRef<HTMLInputElement>(null)

  const [creatingDir, setCreatingDir] = useState(false)
  const [newDirName, setNewDirName] = useState('')
  const [renamingPath, setRenamingPath] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const [confirmDeleteFile, setConfirmDeleteFile] = useState<WorkspaceFile | null>(null)
  const [confirmOpenVsp3, setConfirmOpenVsp3] = useState<WorkspaceFile | null>(null)

  const [preview, setPreview] = useState<{
    name: string
    kind: 'text' | 'image'
    content: string
    truncated?: boolean
  } | null>(null)

  useEffect(() => {
    setOpen(true)
    void refresh(true)
    return () => setOpen(false)
  }, [setOpen, refresh])

  const mountedRef = useRef(true)
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    return () => {
      if (preview?.kind === 'image') URL.revokeObjectURL(preview.content)
    }
  }, [preview])

  useEffect(() => {
    if (!preview) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        setPreview(null)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [preview])

  const shown = useMemo(
    () => visibleFiles({ files, query: filter, sort, descending }),
    [files, filter, sort, descending],
  )

  const breadcrumbs = useMemo(() => {
    const parts = root === WORKSPACE_ROOT ? [] : root.slice(WORKSPACE_ROOT.length + 1).split('/').filter(Boolean)
    const items: Array<{ label: string; path: string }> = [{ label: '/work', path: WORKSPACE_ROOT }]
    let acc = WORKSPACE_ROOT
    for (const part of parts) {
      acc = `${acc}/${part}`
      items.push({ label: part, path: acc })
    }
    return items
  }, [root])

  const doOpenVsp3 = (file: WorkspaceFile) => {
    setConfirmOpenVsp3(null)
    void run(async () => {
      useViewer.getState().close()
      await openWorkspaceModel(file.path)
      useCandidateApply.getState().clearUndo()
      useCandidateView.getState().clear()
    })
  }

  const openFile = (file: WorkspaceFile) => {
    if (file.isDir) {
      setConfirmDeleteFile(null)
      setConfirmOpenVsp3(null)
      void enter(file.path)
      return
    }
    if (file.ext === 'vsp3') {
      if (tree?.dirty && (tree.geoms.length > 0)) {
        setConfirmOpenVsp3(file)
        return
      }
      doOpenVsp3(file)
      return
    }
    if (file.ext === 'adb') {
      void run(async () => {
        const bytes = await readEngineFile(file.path)
        const base = file.path.replace(/\.adb$/i, '')
        const casesBytes = await readEngineFile(`${base}.adb.cases`).catch(() => null)
        const polarBytes = await readEngineFile(`${base}.polar`).catch(() => null)
        const dec = new TextDecoder()
        const buf = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer
        useViewer.getState().show(
          file.name,
          buf,
          casesBytes ? dec.decode(casesBytes) : '',
          polarBytes ? dec.decode(polarBytes) : '',
        )
      })
      return
    }
    if (isPreviewable(file.kind)) {
      void run(async () => {
        if (file.kind === 'image') {
          const url = await readImagePreview(file.path)
          if (!mountedRef.current) {
            URL.revokeObjectURL(url)
            return
          }
          setPreview({ name: file.name, kind: 'image', content: url })
        } else {
          const res = await readTextPreview(file.path)
          if (!mountedRef.current) return
          setPreview({ name: file.name, kind: 'text', content: res.text, truncated: res.truncated })
        }
      })
      return
    }
    void download(file)
  }

  const handleUpload = async (list: FileList | null) => {
    if (!list?.length) return
    try {
      await uploadWorkspaceFiles(Array.from(list), root)
    } catch {
      // Persistence store already records conflict/checkpoint errors for both Topbar and Files banners.
    } finally {
      void refresh(true)
    }
  }

  const handleCreateDir = async () => {
    if (!newDirName.trim()) {
      setCreatingDir(false)
      return
    }
    const ok = await mkdir(newDirName)
    if (ok) {
      setNewDirName('')
      setCreatingDir(false)
    }
  }

  const handleRenameSubmit = async (file: WorkspaceFile) => {
    if (!renameDraft.trim() || renameDraft.trim() === file.name) {
      setRenamingPath(null)
      return
    }
    const ok = await rename(file, renameDraft)
    if (ok) setRenamingPath(null)
  }

  const statusMsg = renderWorkspaceMessage(message)

  return (
    <>
      <div className="files-bar">
        <div
          className="files-path"
          data-testid="files-breadcrumbs"
          title={root}
          style={{ display: 'flex', alignItems: 'center', gap: 2, overflow: 'hidden', flex: 1, minWidth: 0 }}
        >
          {breadcrumbs.map((crumb, idx) => (
            <span key={crumb.path} style={{ display: 'inline-flex', alignItems: 'center', gap: 2, minWidth: 0 }}>
              {idx > 0 && <span style={{ opacity: 0.45 }}>/</span>}
              <button
                type="button"
                onClick={() => void enter(crumb.path)}
                style={{
                  background: 'none',
                  border: 'none',
                  color: 'inherit',
                  padding: 0,
                  cursor: 'pointer',
                  fontSize: 'inherit',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {crumb.label}
              </button>
            </span>
          ))}
        </div>
        <div className="outliner-tools">
          {root !== WORKSPACE_ROOT && (
            <button
              type="button"
              className="file-act-btn"
              title={zh ? '上一级目录' : 'Up'}
              onClick={() => void up()}
            >
              ↑
            </button>
          )}
          <button
            type="button"
            className="file-act-btn"
            data-testid="files-new-folder-btn"
            title={zh ? '新建文件夹' : 'New folder'}
            onClick={() => setCreatingDir((v) => !v)}
          >
            ⊞
          </button>
          <button
            type="button"
            className="file-act-btn"
            title={zh ? '上传到工作区' : 'Upload to workspace'}
            onClick={() => uploadInput.current?.click()}
          >
            +
          </button>
          <button
            type="button"
            className="file-act-btn"
            title={zh ? '刷新' : 'Refresh'}
            onClick={() => void refresh(false)}
          >
            ↻
          </button>
        </div>
        <input
          ref={uploadInput}
          type="file"
          multiple
          hidden
          data-testid="files-upload-input"
          onChange={(e) => {
            void handleUpload(e.target.files)
            e.target.value = ''
          }}
        />
      </div>

      {creatingDir && (
        <div style={{ display: 'flex', gap: 4, padding: '4px 8px' }}>
          <input
            type="text"
            value={newDirName}
            data-testid="files-new-folder-input"
            autoFocus
            placeholder={zh ? '新文件夹名称…' : 'Folder name…'}
            onChange={(e) => setNewDirName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void handleCreateDir()
              if (e.key === 'Escape') setCreatingDir(false)
            }}
            style={{ flex: 1, minWidth: 0, fontSize: 11, padding: '2px 5px' }}
          />
          <Button
            variant="accent"
            size="xs"
            data-testid="files-new-folder-submit"
            onClick={() => void handleCreateDir()}
          >
            ✓
          </Button>
          <Button variant="ghost" size="xs" onClick={() => setCreatingDir(false)}>
            ✕
          </Button>
        </div>
      )}

      {/* Durable checkpoint / conflict error banner (retained across live listing refreshes per AGENTS.md) */}
      {(persistState === 'error' || persistState === 'readonly') && (
        <div className="files-banner is-error" role="alert" data-testid="workspace-persist-banner">
          {persistState === 'readonly'
            ? zh
              ? '检测到多标签页工作区冲突，当前标签页已切换为只读。'
              : 'Workspace conflict detected in another tab; this tab is now read-only.'
            : persistError || (zh ? '工作区持久化检查点保存失败，请及时下载备份。' : 'Workspace checkpoint failed.')}
        </div>
      )}

      {confirmDeleteFile && (
        <div
          className="files-banner is-error"
          role="alertdialog"
          data-testid="file-delete-confirm-banner"
          style={{ display: 'flex', flexDirection: 'column', gap: 6 }}
        >
          <span>
            {zh
              ? `确认永久删除${confirmDeleteFile.isDir ? '文件夹' : '文件'}「${confirmDeleteFile.name}」？`
              : `Permanently delete ${confirmDeleteFile.isDir ? 'folder' : 'file'} "${confirmDeleteFile.name}"?`}
          </span>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 4 }}>
            <Button
              variant="ghost"
              size="xs"
              data-testid="file-delete-cancel"
              onClick={() => setConfirmDeleteFile(null)}
            >
              {zh ? '取消' : 'Cancel'}
            </Button>
            <Button
              variant="accent"
              size="xs"
              data-testid="file-delete-confirm"
              onClick={() => {
                const target = confirmDeleteFile
                setConfirmDeleteFile(null)
                void remove(target)
              }}
            >
              {zh ? '确认删除' : 'Delete'}
            </Button>
          </div>
        </div>
      )}

      {confirmOpenVsp3 && (
        <div
          className="files-banner is-error"
          role="alertdialog"
          data-testid="file-open-dirty-confirm"
          style={{ display: 'flex', flexDirection: 'column', gap: 6 }}
        >
          <span>
            {zh
              ? `当前模型有未保存更改，打开「${confirmOpenVsp3.name}」将替换当前画布。是否继续？`
              : `Current model has unsaved changes. Opening "${confirmOpenVsp3.name}" will replace it. Continue?`}
          </span>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 4 }}>
            <Button variant="ghost" size="xs" onClick={() => setConfirmOpenVsp3(null)}>
              {zh ? '取消' : 'Cancel'}
            </Button>
            <Button
              variant="accent"
              size="xs"
              data-testid="file-open-dirty-confirm-btn"
              onClick={() => doOpenVsp3(confirmOpenVsp3)}
            >
              {zh ? '继续打开' : 'Open Anyway'}
            </Button>
          </div>
        </div>
      )}

      {statusMsg && (
        <div className="files-banner" role="status">
          {statusMsg}
        </div>
      )}

      {!shown.length ? (
        <div className="outliner-empty">
          {zh ? '当前工作区暂无文件' : 'No workspace files'}
        </div>
      ) : (
        shown.map((file) => {
          const isCurrent = associatedPath === file.path
          const isRecent = recentPaths.includes(file.path)
          const glyph = file.isDir ? '▸' : classify(file.name).glyph
          const isRenaming = renamingPath === file.path
          return (
            <div
              key={file.path}
              data-testid={`file-row-${file.name}`}
              className={`file-row${isCurrent ? ' is-current' : ''}${isRecent ? ' is-recent' : ''}`}
              title={`${file.path} · ${file.isDir ? (zh ? '文件夹' : 'Folder') : formatSize(file.size)}`}
              onClick={() => !isRenaming && openFile(file)}
            >
              <span className="geom-glyph" aria-hidden="true">
                {glyph}
              </span>
              {isRenaming ? (
                <span
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flex: 1, minWidth: 0 }}
                  onClick={(e) => e.stopPropagation()}
                >
                  <input
                    type="text"
                    value={renameDraft}
                    data-testid="file-rename-input"
                    autoFocus
                    onChange={(e) => setRenameDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void handleRenameSubmit(file)
                      if (e.key === 'Escape') setRenamingPath(null)
                    }}
                    style={{ flex: 1, minWidth: 0, fontSize: 11, padding: '1px 4px' }}
                  />
                  <button
                    type="button"
                    className="file-act-btn"
                    onClick={() => void handleRenameSubmit(file)}
                  >
                    ✓
                  </button>
                  <button
                    type="button"
                    className="file-act-btn"
                    onClick={() => setRenamingPath(null)}
                  >
                    ✕
                  </button>
                </span>
              ) : (
                <>
                  <span className="file-name">{file.name}</span>
                  {!file.isDir && <span className="file-meta">{formatSize(file.size)}</span>}
                  <span className="file-actions" onClick={(e) => e.stopPropagation()}>
                    <button
                      type="button"
                      className="file-act-btn"
                      title={zh ? '重命名' : 'Rename'}
                      data-testid={`file-rename-btn-${file.name}`}
                      onClick={() => {
                        setRenamingPath(file.path)
                        setRenameDraft(file.name)
                        setConfirmDeleteFile(null)
                      }}
                    >
                      ✎
                    </button>
                    {!file.isDir && (
                      <button
                        type="button"
                        className="file-act-btn"
                        title={zh ? '下载' : 'Download'}
                        onClick={() => void download(file)}
                      >
                        ↓
                      </button>
                    )}
                    <button
                      type="button"
                      className="file-act-btn is-danger"
                      title={zh ? '删除' : 'Delete'}
                      data-testid={`file-delete-btn-${file.name}`}
                      onClick={() => setConfirmDeleteFile(file)}
                    >
                      ×
                    </button>
                  </span>
                </>
              )}
            </div>
          )
        })
      )}

      {preview && (
        <div className="studio-modal-backdrop" onPointerDown={() => setPreview(null)}>
          <div
            className="studio-modal"
            role="dialog"
            aria-modal="true"
            aria-label={preview.name}
            onPointerDown={(e) => e.stopPropagation()}
          >
            <div className="studio-modal-head">
              <h2>{preview.name}</h2>
              <Button variant="ghost" size="xs" iconOnly onClick={() => setPreview(null)}>
                ✕
              </Button>
            </div>
            <div className="studio-modal-body">
              {preview.kind === 'image' ? (
                <img src={preview.content} alt={preview.name} style={{ maxWidth: '100%', borderRadius: 4 }} />
              ) : (
                <>
                  {preview.truncated && (
                    <div className="settings-status">
                      {zh ? '文件较大，仅预览前 64 KiB。' : 'Large file: showing first 64 KiB.'}
                    </div>
                  )}
                  <pre className="files-preview-pre">{preview.content}</pre>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  )
}
