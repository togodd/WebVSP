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
  const persistState = useWorkspacePersistence((s) => s.state)
  const persistError = useWorkspacePersistence((s) => s.error)
  const associatedPath = useModelAssociation((s) => s.path)
  const run = useStore((s) => s.run)
  const uploadInput = useRef<HTMLInputElement>(null)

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

  useEffect(() => {
    return () => {
      if (preview?.kind === 'image') URL.revokeObjectURL(preview.content)
    }
  }, [preview])

  const shown = useMemo(
    () => visibleFiles({ files, query: filter, sort, descending }),
    [files, filter, sort, descending],
  )

  const openFile = (file: WorkspaceFile) => {
    if (file.isDir) {
      void enter(file.path)
      return
    }
    if (file.ext === 'vsp3') {
      void run(async () => {
        await openWorkspaceModel(file.path)
        useCandidateApply.getState().clearUndo()
        useCandidateView.getState().clear()
      })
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
          setPreview({ name: file.name, kind: 'image', content: url })
        } else {
          const res = await readTextPreview(file.path)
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
      await uploadWorkspaceFiles(Array.from(list))
    } catch {
      // Persistence store already records conflict/checkpoint errors for both Topbar and Files banners.
    } finally {
      void refresh(true)
    }
  }

  const statusMsg = renderWorkspaceMessage(message)

  return (
    <>
      <div className="files-bar">
        <span className="files-path" title={root}>
          {root === WORKSPACE_ROOT ? '/work' : root}
        </span>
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
          onChange={(e) => {
            void handleUpload(e.target.files)
            e.target.value = ''
          }}
        />
      </div>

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
          return (
            <div
              key={file.path}
              className={`file-row${isCurrent ? ' is-current' : ''}${isRecent ? ' is-recent' : ''}`}
              title={`${file.path} · ${file.isDir ? (zh ? '文件夹' : 'Folder') : formatSize(file.size)}`}
              onClick={() => openFile(file)}
            >
              <span className="geom-glyph" aria-hidden="true">
                {glyph}
              </span>
              <span className="file-name">{file.name}</span>
              {!file.isDir && <span className="file-meta">{formatSize(file.size)}</span>}
              <span className="file-actions" onClick={(e) => e.stopPropagation()}>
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
                  onClick={() => void remove(file)}
                >
                  ×
                </button>
              </span>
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
