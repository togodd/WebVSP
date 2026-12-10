/**
 * Compact Workspace-Level Project Switcher for StudioTopbar:
 * Moves project scope out of the AI chat header into the topbar brand context,
 * supporting instant switching, creation, inline renaming, and archiving.
 */
import { useEffect, useState } from 'react'
import { useAgent } from '../agent/store'
import { Button, Popover } from '../design-system/primitives'
import { useAgentStore } from '../domain/agent/agentStore'
import { useT } from '../i18n'

export function TopbarProjectSwitcher() {
  const t = useT()
  const connected = useAgent((s) => s.connected)
  const projects = useAgent((s) => s.projects)
  const projectId = useAgent((s) => s.projectId)
  const selectProject = useAgent((s) => s.selectProject)
  const createProject = useAgent((s) => s.createProject)
  const renameProject = useAgent((s) => s.renameProject)
  const archiveProject = useAgent((s) => s.archiveProject)
  const runActive = useAgentStore((s) => s.runActive)

  const [open, setOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    return useAgentStore.subscribe((state, prev) => {
      if (state.runActive && !prev.runActive) {
        setOpen(false)
        setCreating(false)
        setRenamingId(null)
      }
    })
  }, [])

  if (!connected || !projectId) return null

  const effectiveOpen = open && !runActive
  const activeProjects = projects.filter((p) => p.status !== 'archived' || p.id === projectId)
  const current = activeProjects.find((p) => p.id === projectId) ?? projects.find((p) => p.id === projectId)
  const currentName = current?.name || t('copilot.defaultProjectName')

  const handleCreate = async () => {
    const trimmed = newName.trim()
    if (!trimmed || busy || runActive) return
    setBusy(true)
    try {
      await createProject(trimmed)
      setNewName('')
      setCreating(false)
      setOpen(false)
    } catch {
      /* store records error */
    } finally {
      setBusy(false)
    }
  }

  const handleRename = async (id: string) => {
    const trimmed = renameDraft.trim()
    if (!trimmed || busy || runActive) {
      setRenamingId(null)
      return
    }
    setBusy(true)
    try {
      await renameProject(id, trimmed)
      setRenamingId(null)
    } catch {
      /* store records error */
    } finally {
      setBusy(false)
    }
  }

  const handleSelect = async (id: string) => {
    if (busy || runActive) return
    if (id === projectId) {
      setOpen(false)
      return
    }
    setBusy(true)
    try {
      await selectProject(id)
      setOpen(false)
    } catch {
      /* store records error */
    } finally {
      setBusy(false)
    }
  }

  const handleArchive = async (id: string) => {
    if (busy || runActive) return
    setBusy(true)
    try {
      await archiveProject(id, true)
    } catch {
      /* store records error */
    } finally {
      setBusy(false)
    }
  }

  return (
    <Popover
      open={effectiveOpen}
      onOpenChange={(next) => {
        if (runActive && next) return
        setOpen(next)
        if (!next) {
          setCreating(false)
          setRenamingId(null)
        }
      }}
      align="left"
      trigger={
        <button
          type="button"
          className="topbar-project-btn"
          data-testid="topbar-project-switcher"
          aria-expanded={effectiveOpen}
          title={t('copilot.switchProjectAria')}
          disabled={runActive}
        >
          <span className="topbar-project-slash" aria-hidden="true">/</span>
          <span className="topbar-project-name">{currentName}</span>
          <span className="topbar-project-chev" aria-hidden="true">▾</span>
        </button>
      }
    >
      <div className="topbar-project-pop" data-testid="topbar-project-popover">
        <div className="topbar-project-pop-head">
          <span>{t('copilot.projLabel')}</span>
          <Button
            variant="ghost"
            size="xs"
            disabled={busy || runActive}
            data-testid="topbar-project-new-btn"
            onClick={() => {
              setCreating((v) => !v)
              setRenamingId(null)
            }}
          >
            + {t('menu.newProject')}
          </Button>
        </div>

        {creating && (
          <div className="topbar-project-inline">
            <input
              type="text"
              className="topbar-project-input"
              placeholder={t('menu.newProjectPlaceholder')}
              value={newName}
              autoFocus
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void handleCreate()
                if (e.key === 'Escape') {
                  e.stopPropagation()
                  setCreating(false)
                }
              }}
            />
            <Button variant="accent" size="xs" disabled={busy || runActive || !newName.trim()} onClick={() => void handleCreate()}>
              ✓
            </Button>
          </div>
        )}

        <div className="topbar-project-list">
          {activeProjects.map((p) => {
            const isCurrent = p.id === projectId
            if (renamingId === p.id) {
              return (
                <div key={p.id} className="topbar-project-inline">
                  <input
                    type="text"
                    className="topbar-project-input"
                    value={renameDraft}
                    autoFocus
                    onChange={(e) => setRenameDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void handleRename(p.id)
                      if (e.key === 'Escape') {
                        e.stopPropagation()
                        setRenamingId(null)
                      }
                    }}
                  />
                  <Button variant="accent" size="xs" disabled={busy || runActive} onClick={() => void handleRename(p.id)}>
                    ✓
                  </Button>
                </div>
              )
            }
            return (
              <div
                key={p.id}
                role="button"
                tabIndex={0}
                className={`topbar-project-row${isCurrent ? ' is-active' : ''}`}
                onClick={() => void handleSelect(p.id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    void handleSelect(p.id)
                  }
                }}
              >
                <span className="topbar-project-check" aria-hidden="true">
                  {isCurrent ? '✓' : ''}
                </span>
                <span className="topbar-project-row-name">
                  {p.name}
                  {p.status === 'archived' ? t('copilot.archivedParen') : ''}
                </span>
                <span className="topbar-project-row-actions" onClick={(e) => e.stopPropagation()}>
                  <button
                    type="button"
                    className="topbar-project-icon-btn"
                    disabled={busy || runActive}
                    title={t('menu.rename')}
                    onClick={() => {
                      setRenameDraft(p.name)
                      setRenamingId(p.id)
                      setCreating(false)
                    }}
                  >
                    ✎
                  </button>
                  {!isCurrent && activeProjects.length > 1 && p.status !== 'archived' && (
                    <button
                      type="button"
                      className="topbar-project-icon-btn"
                      disabled={busy || runActive}
                      title={t('menu.archiveProject')}
                      onClick={() => void handleArchive(p.id)}
                    >
                      ▤
                    </button>
                  )}
                </span>
              </div>
            )
          })}
        </div>
      </div>
    </Popover>
  )
}
