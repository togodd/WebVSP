import type { Dispatch, SetStateAction, RefObject } from 'react'
import {
  formatSize,
  formatTime,
  type WorkspaceFile,
} from '../api/workspaceFiles'
import type { useWorkspaceText } from './i18n'
import { Icon, glyph } from './icons'
interface FileRowProps {
  file: WorkspaceFile
  rowEls: RefObject<Map<string, HTMLDivElement>>
  selected: ReadonlySet<string>
  focused: string | null
  shown: WorkspaceFile[]
  setFocused: Dispatch<SetStateAction<string | null>>
  pick: (
    file: WorkspaceFile,
    change: { shift?: boolean; toggle?: boolean },
  ) => void
  viewFile: (file: WorkspaceFile) => void
  setSelected: Dispatch<SetStateAction<ReadonlySet<string>>>
  anchor: RefObject<string | null>
  openMenu: (x: number, y: number, paths: string[]) => void
  renaming: { path: string; value: string } | null
  t: ReturnType<typeof useWorkspaceText>
  setRenaming: Dispatch<SetStateAction<{ path: string; value: string } | null>>
  commitRename: () => Promise<void>
  root: string
  associatedPath: string | null
  recent: boolean
  viewLabel: (file: WorkspaceFile) => string
  actionBusy: boolean
  download: (file: WorkspaceFile) => Promise<void>
  writeDisabled: boolean
  setPendingDelete: Dispatch<SetStateAction<WorkspaceFile[] | null>>
}

export function FileRow({
  file,
  rowEls,
  selected,
  focused,
  shown,
  setFocused,
  pick,
  viewFile,
  setSelected,
  anchor,
  openMenu,
  renaming,
  t,
  setRenaming,
  commitRename,
  root,
  associatedPath,
  recent,
  viewLabel,
  actionBusy,
  download,
  writeDisabled,
  setPendingDelete,
}: FileRowProps) {
  return (
    <div
      key={file.path}
      ref={(el) => {
        if (el) rowEls.current.set(file.path, el)
        else rowEls.current.delete(file.path)
      }}
      className={
        'ws-row' +
        (selected.has(file.path) ? ' selected' : '') +
        (focused === file.path ? ' focused' : '')
      }
      data-testid={`ws-row-${file.name}`}
      data-path={file.path}
      data-recent={recent || undefined}
      role="row"
      aria-selected={selected.has(file.path)}
      tabIndex={
        focused === file.path || (!focused && file === shown[0]) ? 0 : -1
      }
      onFocus={() => setFocused(file.path)}
      onMouseDown={(e) => {
        // Right-click keeps the selection; the context menu decides what to act on.
        if (e.button !== 0 || (e.target as HTMLElement).closest('button'))
          return
        e.preventDefault()
        rowEls.current.get(file.path)?.focus()
        pick(file, { shift: e.shiftKey, toggle: e.ctrlKey || e.metaKey })
      }}
      onDoubleClick={(e) => {
        if (!(e.target as HTMLElement).closest('button')) viewFile(file)
      }}
      onContextMenu={(e) => {
        e.preventDefault()
        const targets = selected.has(file.path) ? [...selected] : [file.path]
        if (!selected.has(file.path)) setSelected(new Set([file.path]))
        setFocused(file.path)
        anchor.current = file.path
        openMenu(e.clientX, e.clientY, targets)
      }}
    >
      <span className={`ws-icon ws-kind-${file.kind}`}>
        {file.isDir ? '▥' : glyph(file.kind)}
      </span>
      {renaming?.path === file.path ? (
        <input
          className="ws-name ws-rename"
          data-testid="ws-rename-input"
          autoFocus
          onFocus={(e) => e.currentTarget.select()}
          value={renaming.value}
          aria-label={t('rename')}
          onChange={(e) =>
            setRenaming({ path: file.path, value: e.target.value })
          }
          onMouseDown={(e) => e.stopPropagation()}
          onClick={(e) => e.stopPropagation()}
          onBlur={() => setRenaming(null)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              void commitRename()
            } else if (e.key === 'Escape') {
              e.preventDefault()
              setRenaming(null)
            }
            e.stopPropagation()
          }}
        />
      ) : (
        <span className="ws-name" title={file.rel}>
          {file.path.slice(root.length + 1)}
          {file.path === associatedPath && (
            <span className="ws-current"> {t('current')}</span>
          )}
        </span>
      )}
      <span className="ws-size">{formatSize(file.size)}</span>
      <span className="ws-time">{formatTime(file.mtime)}</span>
      <span className="ws-ops" onMouseDown={(e) => e.stopPropagation()}>
        <button
          className="ghost ws-action"
          aria-label={`${viewLabel(file)} ${file.name}`}
          title={viewLabel(file)}
          onClick={() => viewFile(file)}
        >
          <Icon name="view" />
        </button>
        {!file.isDir && (
          <button
            className="ghost ws-action"
            aria-label={`${t('download')} ${file.name}`}
            title={t('download')}
            disabled={actionBusy}
            onClick={() => void download(file)}
          >
            <Icon name="download" />
          </button>
        )}
        <button
          className="ghost ws-action"
          aria-label={`${t('delete')} ${file.name}`}
          title={t('delete')}
          disabled={writeDisabled}
          onClick={() => setPendingDelete([file])}
        >
          <Icon name="delete" />
        </button>
      </span>
    </div>
  )
}
