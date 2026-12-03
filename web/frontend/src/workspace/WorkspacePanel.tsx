import { ContextMenu, type MenuItem } from './ContextMenu'
import { useWorkspaceSelection } from './useWorkspaceSelection'
import { FileRow } from './FileRow'
import { Breadcrumbs } from './Breadcrumbs'
// 工作区：列在 /work 里的文件，像 MATLAB 的 Current Folder 一样工作。
//
// 右侧停靠面板；列表、筛选、排序、预览、下载、删除的数据来自 workspace/store.ts。
// 选择规则与桌面文件管理器一致：单击选中并取焦点，Ctrl/⌘ 单击切换，Shift 单击扩展范围，
// 方向键移动，Ctrl/⌘+A 全选，Ctrl/⌘+C 复制路径，Enter 打开/查看，Delete 删除。
import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { WORKSPACE_ROOT, type WorkspaceFile } from '../api/workspaceFiles'
import { FilePreview } from './FilePreview'
import { useWorkspaceFiles, visibleFiles } from './store'
import { openWorkspaceModel } from '../api/openWorkspaceModel'
import { renameWorkspaceModelAssociation, useModelAssociation } from './modelAssociation'
import { engineMakeDir, engineRenamePath, setEngineModelFileName, uploadWorkspaceFiles } from '../api/wasmEngine'
import { useWorkspacePersistence } from '../api/workspacePersistence'
import { useWorkspaceText, renderWorkspaceMessage, workspaceError, workspaceMessage as wm } from './i18n'

const MIN_W = 300
const MAX_W = 720
const WIDTH_KEY = 'webvsp.workspace.width'
const blocksWrites = (state: ReturnType<typeof useWorkspacePersistence.getState>['state']) =>
  state === 'readonly' || state === 'loading'

export function WorkspacePanel({ docked = false, active = true }: { docked?: boolean; active?: boolean }) {
  const t = useWorkspaceText()
  const persistence = useWorkspacePersistence((s) => s.state)
  const persistenceError = useWorkspacePersistence((s) => s.error)
  const open = useWorkspaceFiles((s) => s.open)
  const close = useWorkspaceFiles((s) => s.close)
  const files = useWorkspaceFiles((s) => s.files)
  const recentPaths = useWorkspaceFiles((s) => s.recentPaths)
  const locatedPath = useWorkspaceFiles((s) => s.locatedPath)
  const root = useWorkspaceFiles((s) => s.root)
  const enter = useWorkspaceFiles((s) => s.enter)
  const up = useWorkspaceFiles((s) => s.up)
  const query = useWorkspaceFiles((s) => s.query)
  const setQuery = useWorkspaceFiles((s) => s.setQuery)
  const sort = useWorkspaceFiles((s) => s.sort)
  const setSort = useWorkspaceFiles((s) => s.setSort)
  const busy = useWorkspaceFiles((s) => s.busy)
  const message = useWorkspaceFiles((s) => s.message)
  const download = useWorkspaceFiles((s) => s.download)
  const remove = useWorkspaceFiles((s) => s.remove)
  const associatedPath = useModelAssociation((s) => s.path)
  const [opening, setOpening] = useState(false)
  const [openError, setOpenError] = useState('')
  const [pendingOpen, setPendingOpen] = useState<WorkspaceFile | null>(null)
  const picker = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  const actionBusy = busy || uploading
  const writeDisabled = actionBusy || blocksWrites(persistence)

  const [width, setWidth] = useState(() => {
    try {
      const raw = localStorage.getItem(WIDTH_KEY)
      const saved = raw === null ? NaN : Number(raw)
      return Number.isFinite(saved) ? Math.min(MAX_W, Math.max(MIN_W, saved)) : 420
    } catch { return 420 }
  })
  const [viewportWidth, setViewportWidth] = useState(() => window.innerWidth)
  const maxWidth = Math.min(MAX_W, Math.floor(viewportWidth * (viewportWidth <= 700 ? 0.7 : 0.45)))
  const minWidth = Math.min(MIN_W, maxWidth)
  const actualWidth = Math.min(maxWidth, Math.max(minWidth, width))
  const persistWidth = (value: number) => {
    try { localStorage.setItem(WIDTH_KEY, String(value)) } catch { /* Storage can be unavailable. */ }
  }
  const widthRef = useRef(actualWidth)
  widthRef.current = actualWidth
  const [preview, setPreview] = useState<WorkspaceFile | null>(null)
  const [pendingDelete, setPendingDelete] = useState<WorkspaceFile[] | null>(null)
  const [renaming, setRenaming] = useState<{ path: string; value: string } | null>(null)
  const [menu, setMenu] = useState<{ x: number; y: number; paths: string[] } | null>(null)
  const resize = useRef<{ x: number; width: number } | null>(null)

  const descending = useWorkspaceFiles((s) => s.descending)
  const sortLabel = (key: 'name' | 'size' | 'time', label: string) =>
    `${label}, ${t(sort === key ? (descending ? 'descending' : 'ascending') : 'unsorted')}`
  const shown = useMemo(() => visibleFiles({ files, query, sort, descending }), [files, query, sort, descending])
  const { selected, setSelected, focused, setFocused, anchor, rowEls, listRef, focusRow, pick, selectAll, move } = useWorkspaceSelection(shown)

  useEffect(() => {
    if (!active || !open || !locatedPath) return
    const row = rowEls.current.get(locatedPath)
    if (!row) return
    row.scrollIntoView({ block: 'nearest' })
    useWorkspaceFiles.setState({ locatedPath: null })
  }, [active, open, locatedPath, rowEls])

  useEffect(() => {
    if (!docked) return
    useWorkspaceFiles.getState().setOpen(active)
    if (!active) setMenu(null)
    return () => useWorkspaceFiles.getState().setOpen(false)
  }, [docked, active])

  useEffect(() => {
    if (docked) return
    const onResize = () => setViewportWidth(window.innerWidth)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [docked])

  useEffect(() => {
    if (!docked && width !== actualWidth) setWidth(actualWidth)
  }, [docked, actualWidth, width])

  if (!docked && !open) return null

  const upload = async (picked: File[]) => {
    if (!picked.length || uploading || useWorkspaceFiles.getState().busy || blocksWrites(useWorkspacePersistence.getState().state)) return
    setUploading(true)
    useWorkspaceFiles.setState({ message: wm('uploading') })
    try {
      const paths = await uploadWorkspaceFiles(picked)
      useWorkspaceFiles.setState({ message: wm('uploaded', { count: paths.length }) })
      await useWorkspaceFiles.getState().refresh(true)
    } catch (error) {
      useWorkspaceFiles.setState({ message: wm('uploadFailed', { error: error instanceof Error ? error.message : String(error) }) })
    } finally {
      setUploading(false)
    }
  }
  const baseName = (path: string) => path.slice(path.lastIndexOf('/') + 1)
  const dirOf = (path: string) => path.slice(0, path.lastIndexOf('/')) || WORKSPACE_ROOT
  const viewLabel = (file: WorkspaceFile) => t(file.kind === 'model' ? 'openModel' : file.isDir ? 'openFolder' : 'view')
  const viewFile = (file: WorkspaceFile) => {
    if (file.isDir) { void enter(file.path).then(() => listRef.current?.focus()); return }
    if (file.kind === 'model') { setOpenError(''); setPendingOpen(file) }
    else setPreview(file)
  }
  const report = (error: unknown) => useWorkspaceFiles.setState({ message: wm('operationFailed', { error: error instanceof Error ? error.message : String(error) }) })
  const startRename = (file: WorkspaceFile) => {
    setSelected(new Set([file.path]))
    setFocused(file.path)
    anchor.current = file.path
    setRenaming({ path: file.path, value: baseName(file.path) })
  }
  const commitRename = async () => {
    const current = renaming
    if (!current) return
    setRenaming(null)
    const name = current.value.trim()
    if (!name || name === baseName(current.path)) return
    if (/[\\/]/.test(name) || name === '.' || name === '..') {
      useWorkspaceFiles.setState({ message: wm('nameInvalid') })
      return
    }
    const next = `${dirOf(current.path)}/${name}`
    try {
      await engineRenamePath(current.path, next)
      if (useModelAssociation.getState().path === current.path) {
        await setEngineModelFileName(next)
        renameWorkspaceModelAssociation(current.path, next)
      }
      await useWorkspaceFiles.getState().refresh(true)
      setSelected(new Set([next]))
      setFocused(next)
      anchor.current = next
      useWorkspaceFiles.setState({ message: wm('renamed', { name }) })
    } catch (error) { report(error) }
  }
  const createFolder = async (base = root) => {
    const taken = new Set(files.map((f) => f.path))
    let name = t('newFolderName')
    let path = `${base}/${name}`
    for (let n = 2; taken.has(path); n++) { name = `${t('newFolderName')} ${n}`; path = `${base}/${name}` }
    try {
      await engineMakeDir(path)
      await useWorkspaceFiles.getState().refresh(true)
      setSelected(new Set([path]))
      setFocused(path)
      anchor.current = path
      setRenaming({ path, value: name })
    } catch (error) { report(error) }
  }
  const focusedRow = () => shown.find((f) => f.path === focused) ?? null
  const selectedFiles = () => shown.filter((f) => selected.has(f.path))
  const requestDelete = (targets: WorkspaceFile[]) => {
    if (!targets.length || blocksWrites(useWorkspacePersistence.getState().state)) return
    setPendingDelete(targets)
  }
  const confirmDelete = async () => {
    const targets = pendingDelete
    if (!targets || blocksWrites(useWorkspacePersistence.getState().state)) return
    setPendingDelete(null)
    for (const file of targets) await remove(file)
  }
  const copyPaths = async (targets: WorkspaceFile[]) => {
    if (!targets.length) return
    const text = targets.map((file) => file.rel).join('\n')
    try {
      await navigator.clipboard.writeText(text)
      useWorkspaceFiles.setState({ message: wm('copies', { count: targets.length }) })
    } catch {
      useWorkspaceFiles.setState({ message: wm('copyFailed') })
    }
  }
  const openMenu = (x: number, y: number, paths: string[]) => {
    if (paths.length) setMenu({ x, y, paths })
  }
  const onListKeyDown = (e: ReactKeyboardEvent) => {
    const current = focused ? shown.findIndex((f) => f.path === focused) : -1
    const mod = e.ctrlKey || e.metaKey
    if (mod && e.shiftKey && e.key.toLowerCase() === 'n') {
      e.preventDefault()
      const only = selectedFiles()
      void createFolder(only.length === 1 && only[0].isDir ? only[0].path : root)
      return
    }
    if (e.key === 'F2') {
      const target = focusedRow()
      if (target) { e.preventDefault(); startRename(target) }
      return
    }
    if (mod && e.key.toLowerCase() === 'a') { e.preventDefault(); selectAll(); return }
    if (mod && e.key.toLowerCase() === 'c') { e.preventDefault(); void copyPaths(selectedFiles()); return }
    if (e.key === 'Escape') { setSelected(new Set()); setFocused(null); return }
    if ((e.key === 'Backspace' && !mod) || (e.altKey && e.key === 'ArrowUp')) {
      e.preventDefault()
      void up()
      return
    }
    // Leaving an empty folder must work before the row-based keys below.
    if (!shown.length) return
    if (e.key === 'ArrowDown') { e.preventDefault(); move(current + 1, e.shiftKey); return }
    if (e.key === 'ArrowUp') { e.preventDefault(); move(current <= 0 ? 0 : current - 1, e.shiftKey); return }
    if (e.key === 'Home') { e.preventDefault(); move(0, e.shiftKey); return }
    if (e.key === 'End') { e.preventDefault(); move(shown.length - 1, e.shiftKey); return }
    if (e.key === 'Enter') {
      const target = focusedRow()
      if (target) { e.preventDefault(); viewFile(target) }
      return
    }
    if (e.key === 'Delete') {
      const targets = selectedFiles()
      if (targets.length) { e.preventDefault(); requestDelete(targets) }
      return
    }
    if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
      const target = focusedRow()
      if (!target) return
      e.preventDefault()
      const box = rowEls.current.get(target.path)?.getBoundingClientRect()
      const paths = selected.has(target.path) ? [...selected] : [target.path]
      openMenu(box ? box.left + 24 : 40, box ? box.bottom : 80, paths)
    }
  }
  const menuFiles = menu ? shown.filter((f) => menu.paths.includes(f.path)) : []
  const menuItems = (): MenuItem[] => {
    const targets = menuFiles
    const single = targets.length === 1 ? targets[0] : null
    const entries: (MenuItem | false)[] = [
      single ? {
        id: 'open', label: viewLabel(single), hint: 'Enter', icon: 'view',
        run: () => viewFile(single),
      } : false,
      single ? {
        id: 'rename', label: t('rename'), hint: 'F2', icon: 'text',
        run: () => startRename(single),
      } : false,
      {
        id: 'newFolder', icon: 'newFolder', label: t('newFolder'), hint: 'Ctrl+Shift+N',
        disabled: writeDisabled,
        run: () => void createFolder(single?.isDir ? single.path : root),
      },
      {
        id: 'download', icon: 'download', disabled: actionBusy || targets.some((file) => file.isDir),
        label: targets.length > 1 ? t('downloadMany', { count: targets.length }) : t('download'),
        run: () => { for (const file of targets) void download(file) },
      },
      {
        id: 'copy', icon: 'copy',
        label: targets.length > 1 ? t('copyPaths', { count: targets.length }) : t('copyPath'),
        hint: 'Ctrl+C', run: () => void copyPaths(targets),
      },
      null,
      { id: 'all', icon: 'all', label: t('selectAll'), hint: 'Ctrl+A', run: selectAll },
      { id: 'clear', icon: 'clear', label: t('clearSelection'), disabled: selected.size === 0, run: () => { setSelected(new Set()); setFocused(null) } },
      null,
      {
        id: 'delete', icon: 'delete', danger: true, disabled: writeDisabled, hint: 'Del',
        label: targets.length > 1 ? t('deleteMany', { count: targets.length }) : t('delete'),
        run: () => requestDelete(targets),
      },
    ]
    return entries.filter((entry): entry is MenuItem => entry !== false)
  }


  return (
    <>
      <aside className={`ws-panel${docked ? ' ws-panel-docked' : ''}`} style={docked ? undefined : { width: actualWidth }} data-testid="workspace-panel">
        <div className="ws-title">
          <span>{t('title')}</span>
          <span className="results-titlebuttons">
            {!docked && <span className="ws-count" data-testid="ws-count">{t('files', { count: files.filter((file) => !file.isDir).length })}</span>}
            {!docked && <button className="ghost" title={t('close')} aria-label={t('close')} onClick={close}>✕</button>}
          </span>
        </div>

        <div className="py-console-workspace ws-toolbar">
          <button type="button" data-testid="ws-upload" disabled={writeDisabled} onClick={() => picker.current?.click()}>{t('uploadFiles')}</button>
          <button type="button" data-testid="ws-new-folder" disabled={writeDisabled} onClick={() => void createFolder(root)}>{t('newFolder')}</button>
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            disabled={writeDisabled}
            data-testid="ws-upload-input"
            onChange={(e) => {
              const input = e.currentTarget
              const picked = Array.from(input.files ?? [])
              input.value = ''
              void upload(picked)
            }}
          />
        </div>

        <div className="py-console-workspace ws-searchbar">
          <input
            className="ws-search"
            value={query}
            placeholder={t('search')} aria-label={t('search')}
            data-testid="ws-search"
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>

        <Breadcrumbs root={root} t={t} up={up} enter={enter} docked={docked} files={files} />

        <div
          className="ws-list"
          ref={listRef}
          data-testid="ws-list"
          role="grid"
          aria-multiselectable="true"
          aria-label={t('title')}
          tabIndex={-1}
          onKeyDown={onListKeyDown}
          onMouseDown={(e) => { if (e.target === e.currentTarget) { setSelected(new Set()); setFocused(null) } }}
        >
          <div className="ws-head">
            <span className="ws-icon" />
            <button className="ws-sort ws-name" aria-label={sortLabel('name', t('name'))} onClick={() => setSort('name')}>{t('name')}{sort === 'name' ? (descending ? ' ↓' : ' ↑') : ''}</button>
            <button className="ws-sort ws-size" aria-label={sortLabel('size', t('size'))} onClick={() => setSort('size')}>{t('size')}{sort === 'size' ? (descending ? ' ↓' : ' ↑') : ''}</button>
            <button className="ws-sort ws-time" aria-label={sortLabel('time', t('time'))} onClick={() => setSort('time')}>{t('time')}{sort === 'time' ? (descending ? ' ↓' : ' ↑') : ''}</button>
            <span className="ws-ops">{t('actions')}</span>
          </div>
          {shown.map(file => <FileRow key={file.path} file={file} rowEls={rowEls} selected={selected} focused={focused} shown={shown} setFocused={setFocused} pick={pick} viewFile={viewFile} setSelected={setSelected} anchor={anchor} openMenu={openMenu} renaming={renaming} t={t} setRenaming={setRenaming} commitRename={commitRename} root={root} associatedPath={associatedPath} recent={recentPaths.some(path => path === file.path || file.isDir && path.startsWith(`${file.path}/`))} viewLabel={viewLabel} actionBusy={actionBusy} download={download} writeDisabled={writeDisabled} setPendingDelete={setPendingDelete} />)}
          {shown.length === 0 && (
            <div className="ws-empty">
              {files.length === 0
                ? (root === WORKSPACE_ROOT ? t('empty') : t('emptyFolder'))
                : t('noMatches')}
            </div>
          )}
        </div>

        <div className="ws-status">
          {/* Ready needs no banner; a failed or read-only workspace must say so. */}
          {(persistence === 'error' || persistence === 'readonly') && (
            <div className="ws-error" data-testid="ws-persistence" role="status">
              {t(`persistence-${persistence}`)}{persistenceError && ` ${workspaceError(persistenceError)}`}
            </div>
          )}
          <div className="ws-hint" role="status">{selected.size > 1 ? t('filesSelected', { count: selected.size }) : renderWorkspaceMessage(message) || t('hint')}</div>
        </div>

        {!docked && <div
          className="ws-resize"
          role="separator"
          aria-label={t('resize')}
          aria-orientation="vertical"
          aria-valuemin={minWidth}
          aria-valuemax={maxWidth}
          aria-valuenow={actualWidth}
          aria-valuetext={t('pixels', { count: actualWidth })}
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
            e.preventDefault()
            setWidth((w) => {
              const next = Math.min(maxWidth, Math.max(minWidth, w + (e.key === 'ArrowLeft' ? 20 : -20)))
              persistWidth(next)
              return next
            })
          }}
          onPointerDown={(e) => {
            if (e.button !== 0) return
            e.preventDefault()
            e.currentTarget.setPointerCapture(e.pointerId)
            resize.current = { x: e.clientX, width: actualWidth }
          }}
          onPointerMove={(e) => {
            const start = resize.current
            if (start) {
              const next = Math.min(maxWidth, Math.max(minWidth, start.width + start.x - e.clientX))
              widthRef.current = next
              setWidth(next)
            }
          }}
          onPointerUp={() => { resize.current = null; persistWidth(widthRef.current) }}
          onPointerCancel={() => { resize.current = null }}
          onLostPointerCapture={() => { resize.current = null }}
        />}
      </aside>

      {menu && <ContextMenu menu={menu} setMenu={setMenu} menuFiles={menuFiles} items={menuItems()} t={t} restoreFocus={() => { const target = focusedRow(); if (target) focusRow(target.path); else listRef.current?.focus() }} />}

      {preview && <FilePreview file={preview} onClose={() => setPreview(null)} />}

      {openError && (
        <div className="ws-modal-backdrop" onPointerDown={() => setOpenError('')}>
          <div className="ws-modal" role="alertdialog" aria-label={t('openFailed')} onPointerDown={(e) => e.stopPropagation()}>
            <div className="ws-modal-title">{t('openFailed')}</div>
            <div className="ws-modal-body">{workspaceError(openError)}<p>{t('openFailureWarning')}</p></div>
            <div className="ws-modal-foot"><button onClick={() => setOpenError('')}>{t('close')}</button></div>
          </div>
        </div>
      )}
      {pendingOpen && (
        <div className="ws-modal-backdrop">
          <div className="ws-modal ws-confirm" role="dialog" aria-modal="true" aria-label={t('openConfirm')}>
            <div className="ws-modal-title">{t('openTitle', { name: pendingOpen.name })}</div>
            <div className="ws-modal-body">{t('openWarning')}</div>
            <div className="ws-modal-foot">
              <button className="ghost" disabled={opening} onClick={() => setPendingOpen(null)}>{t('cancel')}</button>
              <button disabled={opening} onClick={async () => {
                if (opening) return
                setOpening(true)
                try { await openWorkspaceModel(pendingOpen.path); setPendingOpen(null) }
                catch (error) { setPendingOpen(null); setOpenError(error instanceof Error ? error.message : String(error)) }
                finally { setOpening(false) }
              }}>{opening ? t('opening') : t('continue')}</button>
            </div>
          </div>
        </div>
      )}
      {pendingDelete && (
        <div className="ws-modal-backdrop" onPointerDown={() => setPendingDelete(null)}>
          <div className="ws-modal ws-confirm" onPointerDown={(e) => e.stopPropagation()} role="dialog" aria-label={t('deleteFile')}>
            <div className="ws-modal-title">
              <span>{pendingDelete.length > 1
                ? t('deleteManyTitle', { count: pendingDelete.length })
                : pendingDelete[0].isDir
                  ? t('deleteFolderTitle', { name: pendingDelete[0].name })
                  : t('deleteTitle', { name: pendingDelete[0].name })}</span>
            </div>
            <div className="ws-modal-body">
              <div className="ws-hint">
                {pendingDelete.length > 1
                  ? t('deleteManyWarning')
                  : pendingDelete[0].isDir
                    ? t('deleteFolderWarning', { count: files.filter((f) => f.path.startsWith(`${pendingDelete[0].path}/`)).length })
                    : t('deleteWarning')}
                {' '}{pendingDelete.some((file) => file.path === associatedPath) && t('associatedWarning')}
              </div>
            </div>
            <div className="ws-modal-foot">
              <button className="ghost" onClick={() => setPendingDelete(null)}>{t('cancel')}</button>
              <button className="danger" disabled={writeDisabled} onClick={() => void confirmDelete()}>{t('delete')}</button>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
