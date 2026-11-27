// 工作区：列在 /work 里的文件，像 MATLAB 的 Current Folder 一样工作。
//
// 右侧停靠面板；列表、筛选、排序、预览、下载、删除的数据来自 workspace/store.ts。
// 选择规则与桌面文件管理器一致：单击选中并取焦点，Ctrl/⌘ 单击切换，Shift 单击扩展范围，
// 方向键移动，Ctrl/⌘+A 全选，Ctrl/⌘+C 复制路径，Enter 打开/查看，Delete 删除。
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { formatSize, formatTime, WORKSPACE_ROOT, type WorkspaceFile } from '../api/workspaceFiles'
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

/** One entry in the context menu; `null` is a separator. */
type MenuItem = {
  id: string
  label: string
  hint?: string
  icon?: MenuIconName
  disabled?: boolean
  danger?: boolean
  run: () => void
} | null

export function WorkspacePanel({ docked = false, active = true }: { docked?: boolean; active?: boolean }) {
  const t = useWorkspaceText()
  const persistence = useWorkspacePersistence((s) => s.state)
  const persistenceError = useWorkspacePersistence((s) => s.error)
  const open = useWorkspaceFiles((s) => s.open)
  const close = useWorkspaceFiles((s) => s.close)
  const files = useWorkspaceFiles((s) => s.files)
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
  const [selected, setSelected] = useState<ReadonlySet<string>>(() => new Set())
  const [renaming, setRenaming] = useState<{ path: string; value: string } | null>(null)
  const [focused, setFocused] = useState<string | null>(null)
  const [menu, setMenu] = useState<{ x: number; y: number; paths: string[] } | null>(null)
  const resize = useRef<{ x: number; width: number } | null>(null)
  const anchor = useRef<string | null>(null)
  const rowEls = useRef(new Map<string, HTMLDivElement>())
  const listRef = useRef<HTMLDivElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)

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

  const descending = useWorkspaceFiles((s) => s.descending)
  const sortLabel = (key: 'name' | 'size' | 'time', label: string) =>
    `${label}, ${t(sort === key ? (descending ? 'descending' : 'ascending') : 'unsorted')}`
  const shown = useMemo(() => visibleFiles({ files, query, sort, descending }), [files, query, sort, descending])
  // Drop selections of files that are gone (deleted here or by a script).
  useEffect(() => {
    const present = new Set(shown.map((f) => f.path))
    setSelected((old) => {
      const next = new Set([...old].filter((path) => present.has(path)))
      return next.size === old.size ? old : next
    })
    setFocused((path) => (path && present.has(path) ? path : null))
  }, [shown])

  useEffect(() => {
    if (!menu) return
    const dismiss = () => setMenu(null)
    window.addEventListener('pointerdown', dismiss)
    window.addEventListener('blur', dismiss)
    return () => {
      window.removeEventListener('pointerdown', dismiss)
      window.removeEventListener('blur', dismiss)
    }
  }, [menu])

  // Keep the menu inside the window, and give it the keyboard when it opens.
  useLayoutEffect(() => {
    const el = menuRef.current
    if (!el || !menu) return
    const box = el.getBoundingClientRect()
    const x = Math.min(menu.x, window.innerWidth - box.width - 6)
    const y = Math.min(menu.y, window.innerHeight - box.height - 6)
    if (x !== menu.x || y !== menu.y) setMenu({ ...menu, x: Math.max(6, x), y: Math.max(6, y) })
  }, [menu])
  useEffect(() => {
    if (!menu) return
    const first = menuRef.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')
    first?.focus()
  }, [menu])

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
  const focusRow = (path: string) => {
    rowEls.current.get(path)?.focus()
    rowEls.current.get(path)?.scrollIntoView({ block: 'nearest' })
  }
  /** Apply one click's selection rule and remember where a Shift range starts. */
  const pick = (file: WorkspaceFile, change: { shift?: boolean; toggle?: boolean }) => {
    const index = shown.findIndex((f) => f.path === file.path)
    if (change.shift && anchor.current) {
      const from = shown.findIndex((f) => f.path === anchor.current)
      if (from >= 0) {
        const [lo, hi] = from <= index ? [from, index] : [index, from]
        setSelected(new Set(shown.slice(lo, hi + 1).map((f) => f.path)))
        setFocused(file.path)
        return
      }
    }
    if (change.toggle) {
      const next = new Set(selected)
      if (next.has(file.path)) next.delete(file.path)
      else next.add(file.path)
      setSelected(next)
      anchor.current = file.path
    } else {
      setSelected(new Set([file.path]))
      anchor.current = file.path
    }
    setFocused(file.path)
  }
  const selectAll = () => {
    setSelected(new Set(shown.map((f) => f.path)))
    setFocused((path) => path ?? shown[0]?.path ?? null)
    anchor.current = shown[0]?.path ?? null
  }
  const openMenu = (x: number, y: number, paths: string[]) => {
    if (paths.length) setMenu({ x, y, paths })
  }
  const onListKeyDown = (e: ReactKeyboardEvent) => {
    const current = focused ? shown.findIndex((f) => f.path === focused) : -1
    const move = (to: number, extend: boolean) => {
      const target = shown[Math.max(0, Math.min(shown.length - 1, to))]
      if (!target) return
      if (extend && anchor.current) {
        const from = shown.findIndex((f) => f.path === anchor.current)
        if (from >= 0) {
          const [lo, hi] = from <= to ? [from, to] : [to, from]
          setSelected(new Set(shown.slice(lo, hi + 1).map((f) => f.path)))
        }
      } else {
        setSelected(new Set([target.path]))
        anchor.current = target.path
      }
      setFocused(target.path)
      focusRow(target.path)
    }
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
  const runMenuItem = (item: Exclude<MenuItem, null>) => {
    setMenu(null)
    item.run()
  }
  const onMenuKeyDown = (e: ReactKeyboardEvent) => {
    const items = [...(menuRef.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])]
    const index = items.indexOf(document.activeElement as HTMLButtonElement)
    if (e.key === 'Escape') {
      e.preventDefault()
      setMenu(null)
      const target = focusedRow()
      if (target) focusRow(target.path)
      else listRef.current?.focus()
      return
    }
    if (e.key === 'ArrowDown') { e.preventDefault(); items[(index + 1) % items.length]?.focus(); return }
    if (e.key === 'ArrowUp') { e.preventDefault(); items[(index - 1 + items.length) % items.length]?.focus(); return }
    if (e.key === 'Home') { e.preventDefault(); items[0]?.focus(); return }
    if (e.key === 'End') { e.preventDefault(); items[items.length - 1]?.focus(); return }
  }

  const rows = shown.map((file) => (
    <div
      key={file.path}
      ref={(el) => { if (el) rowEls.current.set(file.path, el); else rowEls.current.delete(file.path) }}
      className={'ws-row' + (selected.has(file.path) ? ' selected' : '') + (focused === file.path ? ' focused' : '')}
      data-testid={`ws-row-${file.name}`}
      data-path={file.path}
      role="row"
      aria-selected={selected.has(file.path)}
      tabIndex={focused === file.path || (!focused && file === shown[0]) ? 0 : -1}
      onFocus={() => setFocused(file.path)}
      onMouseDown={(e) => {
        // Right-click keeps the selection; the context menu decides what to act on.
        if (e.button !== 0 || (e.target as HTMLElement).closest('button')) return
        e.preventDefault()
        rowEls.current.get(file.path)?.focus()
        pick(file, { shift: e.shiftKey, toggle: e.ctrlKey || e.metaKey })
      }}
      onDoubleClick={(e) => { if (!(e.target as HTMLElement).closest('button')) viewFile(file) }}
      onContextMenu={(e) => {
        e.preventDefault()
        const targets = selected.has(file.path) ? [...selected] : [file.path]
        if (!selected.has(file.path)) setSelected(new Set([file.path]))
        setFocused(file.path)
        anchor.current = file.path
        openMenu(e.clientX, e.clientY, targets)
      }}
    >
      <span className={`ws-icon ws-kind-${file.kind}`}>{file.isDir ? '▥' : glyph(file.kind)}</span>
      {renaming?.path === file.path ? (
        <input
          className="ws-name ws-rename"
          data-testid="ws-rename-input"
          autoFocus
          onFocus={(e) => e.currentTarget.select()}
          value={renaming.value}
          aria-label={t('rename')}
          onChange={(e) => setRenaming({ path: file.path, value: e.target.value })}
          onMouseDown={(e) => e.stopPropagation()}
          onClick={(e) => e.stopPropagation()}
          onBlur={() => setRenaming(null)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') { e.preventDefault(); void commitRename() }
            else if (e.key === 'Escape') { e.preventDefault(); setRenaming(null) }
            e.stopPropagation()
          }}
        />
      ) : (
        <span className="ws-name" title={file.rel}>{file.path.slice(root.length + 1)}{file.path === associatedPath && <span className="ws-current"> {t('current')}</span>}</span>
      )}
      <span className="ws-size">{formatSize(file.size)}</span>
      <span className="ws-time">{formatTime(file.mtime)}</span>
      <span className="ws-ops" onMouseDown={(e) => e.stopPropagation()}>
        <button className="ghost ws-action" aria-label={`${viewLabel(file)} ${file.name}`} title={viewLabel(file)} onClick={() => viewFile(file)}><Icon name="view" /></button>
        {!file.isDir && <button className="ghost ws-action" aria-label={`${t('download')} ${file.name}`} title={t('download')} disabled={actionBusy} onClick={() => void download(file)}><Icon name="download" /></button>}
        <button className="ghost ws-action" aria-label={`${t('delete')} ${file.name}`} title={t('delete')} disabled={writeDisabled} onClick={() => setPendingDelete([file])}><Icon name="delete" /></button>
      </span>
    </div>
  ))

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

        <div className="ws-path" data-testid="ws-path">
          {root !== WORKSPACE_ROOT && (
            <button className="ws-up" title={`${t('up')} (Backspace)`} aria-label={t('up')} onClick={() => void up()}>↑ {t('up')}</button>
          )}
          {root === WORKSPACE_ROOT
            ? <span className="ws-crumb ws-crumb-here" aria-current="page">{t('title')}</span>
            : <button className="ws-crumb" onClick={() => void enter(WORKSPACE_ROOT)}>{t('title')}</button>}
          {root.slice(WORKSPACE_ROOT.length + 1).split('/').filter(Boolean).map((segment, index, parts) => {
            const path = `${WORKSPACE_ROOT}/${parts.slice(0, index + 1).join('/')}`
            const current = index === parts.length - 1
            return <span key={path} className="ws-crumb-seg"><span className="ws-crumb-sep">/</span>
              {current
                ? <span className="ws-crumb ws-crumb-here" aria-current="page">{segment}</span>
                : <button className="ws-crumb" onClick={() => void enter(path)}>{segment}</button>}
            </span>
          })}
          {docked && <span className="ws-count" data-testid="ws-count">{t('files', { count: files.filter((file) => !file.isDir).length })}</span>}
        </div>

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
          {rows}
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

      {menu && (
        <div
          className="ws-menu"
          ref={menuRef}
          style={{ left: menu.x, top: menu.y }}
          role="menu"
          aria-label={menuFiles.length > 1 ? t('filesSelected', { count: menuFiles.length }) : menuFiles[0]?.rel ?? t('title')}
          onPointerDown={(e) => e.stopPropagation()}
          onKeyDown={onMenuKeyDown}
        >
          {menuFiles.length > 0 && <div className="ws-menu-title">{menuFiles.length > 1 ? t('filesSelected', { count: menuFiles.length }) : menuFiles[0].rel}</div>}
          {menuItems().map((item, index) => item === null
            ? <div key={`sep-${index}`} className="ws-menu-sep" role="separator" />
            : (
              <button
                key={item.id}
                data-testid={`ws-menu-${item.id}`}
                role="menuitem"
                className={item.danger ? 'danger' : undefined}
                disabled={item.disabled}
                onClick={() => runMenuItem(item)}
              >
                <span className="ws-menu-icon">{item.icon ? <Icon name={item.icon} /> : null}</span>
                <span className="ws-menu-label">{item.label}</span>
                {item.hint && <span className="ws-menu-hint">{item.hint}</span>}
              </button>
            ))}
        </div>
      )}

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

type MenuIconName = 'view' | 'download' | 'delete' | 'copy' | 'all' | 'clear' | 'text' | 'newFolder' | 'rename'

function Icon({ name }: { name: MenuIconName }) {
  return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {name === 'view' && <><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z" /><circle cx="12" cy="12" r="2.5" /></>}
    {name === 'download' && <><path d="M12 3v12m-4-4 4 4 4-4" /><path d="M4 17v3h16v-3" /></>}
    {name === 'delete' && <><path d="M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5" /></>}
    {name === 'copy' && <><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M15 5H6a2 2 0 0 0-2 2v9" /></>}
    {name === 'all' && <><path d="M4 6h16M4 12h16M4 18h10" /><path d="M3 4v4M3 16v4" /></>}
    {name === 'newFolder' && <><path d="M3 6h6l2 2h10v11H3z" /><path d="M12 12v5m-2.5-2.5h5" /></>}
    {name === 'rename' && <><path d="M4 20h4L19 9l-4-4L4 16z" /><path d="m13 7 4 4" /></>}
    {name === 'clear' && <><path d="m5 5 14 14M19 5 5 19" /></>}
    {name === 'text' && <><path d="M4 6h16M4 12h10M4 18h7" /></>}
  </svg>
}

function glyph(kind: WorkspaceFile['kind']): string {
  switch (kind) {
    case 'model': return '▣'
    case 'mesh':
    case 'aero':
    case 'result': return '◈'
    case 'table':
    case 'text': return '▤'
    case 'image': return '▦'
    case 'script': return '◧'
    default: return '▪'
  }
}
