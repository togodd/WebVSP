import { useMemo, useState } from 'react'
import { agentBase } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { ledgerClient } from '../../agent/transport/ledgerClient'
import { Button, Popover } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useLocale, useT } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { useTaskStore } from '../../shell/taskStore'
import './menu.css'

export function WorkspaceMenu({
  onExportBundle,
  onImportBundle,
}: {
  onExportBundle?: (target?: { projectId: string; projectName?: string; requireBackend?: boolean }) => void
  onImportBundle?: () => void
} = {}) {
  const [open, setOpen] = useState(false)
  const [threadQuery, setThreadQuery] = useState('')
  const [showArchivedProjects, setShowArchivedProjects] = useState(false)
  const [creatingProject, setCreatingProject] = useState(false)
  const [newProjectName, setNewProjectName] = useState('')
  const [renamingProjectId, setRenamingProjectId] = useState<string | null>(null)
  const [projectRenameDraft, setProjectRenameDraft] = useState('')
  const [confirmArchiveProjectId, setConfirmArchiveProjectId] = useState<string | null>(null)
  const [confirmDeleteProjectId, setConfirmDeleteProjectId] = useState<string | null>(null)
  const [renamingThreadId, setRenamingThreadId] = useState<string | null>(null)
  const [threadRenameDraft, setThreadRenameDraft] = useState('')
  const [confirmDeleteThreadId, setConfirmDeleteThreadId] = useState<string | null>(null)

  const locale = useLocale((s) => s.locale)
  const setLocale = useLocale((s) => s.setLocale)
  const t = useT()

  const threads = useAgentStore((s) => s.threads)
  const activeThreadId = useAgentStore((s) => s.activeThreadId)
  const runActive = useAgentStore((s) => s.runActive)
  const selectThread = useAgentStore((s) => s.selectThread)
  const createThread = useAgentStore((s) => s.createThread)
  const renameThread = useAgentStore((s) => s.renameThread)
  const deleteThread = useAgentStore((s) => s.deleteThread)

  const agentConnected = useAgent((s) => s.connected)
  const agentError = useAgent((s) => s.error)
  const projects = useAgent((s) => s.projects)
  const projectId = useAgent((s) => s.projectId)
  const connectAgent = useAgent((s) => s.connect)
  const selectProject = useAgent((s) => s.selectProject)
  const createProject = useAgent((s) => s.createProject)
  const renameProject = useAgent((s) => s.renameProject)
  const archiveProject = useAgent((s) => s.archiveProject)
  const deleteProjectPermanent = useAgent((s) => s.deleteProjectPermanent)
  const activeTasks = useTaskStore((s) => s.tasks)

  const setSettingsOpen = useLayoutStore((s) => s.setSettingsOpen)
  const setShortcutsOpen = useLayoutStore((s) => s.setShortcutsOpen)
  const setCadExportOpen = useLayoutStore((s) => s.setCadExportOpen)
  const setDeckOpen = useLayoutStore((s) => s.setDeckOpen)

  const resetMenuDrafts = () => {
    setCreatingProject(false)
    setRenamingProjectId(null)
    setConfirmArchiveProjectId(null)
    setConfirmDeleteProjectId(null)
    setRenamingThreadId(null)
    setConfirmDeleteThreadId(null)
  }

  const closeMenu = () => {
    resetMenuDrafts()
    setOpen(false)
  }

  const visibleProjects = useMemo(
    () =>
      projects.filter(
        (p) => showArchivedProjects || p.status !== 'archived' || p.id === projectId,
      ),
    [projects, showArchivedProjects, projectId],
  )

  const filteredThreads = useMemo(() => {
    const q = threadQuery.trim().toLowerCase()
    if (!q) return threads
    return threads.filter((th) => (th.title || '').toLowerCase().includes(q) || th.id.toLowerCase().includes(q))
  }, [threads, threadQuery])

  const switchLang = () => {
    setLocale(locale === 'zh' ? 'en' : 'zh')
    closeMenu()
  }

  const exportReviewPackage = () => {
    if (!projectId) return
    const url = `${agentBase()}${ledgerClient.reviewPackageUrl(projectId)}`
    window.open(url, '_blank', 'noopener,noreferrer')
    closeMenu()
  }

  const handleCreateProject = async () => {
    const name = newProjectName.trim() || t('menu.defaultProjectName')
    await createProject(name)
    setNewProjectName('')
    setCreatingProject(false)
  }

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (!next) resetMenuDrafts()
      }}
      align="right"
      trigger={
        <Button
          variant="ghost"
          size="sm"
          iconOnly
          aria-label={t('menu.aria')}
          title={t('menu.tooltip')}
          data-testid="workspace-overflow-btn"
        >
          ···
        </Button>
      }
    >
      <div className="ws-menu-list" style={{ width: 320, maxHeight: '78vh', overflowY: 'auto' }}>
        {agentError && (
          <div
            className="files-banner is-error"
            role="alert"
            data-testid="ws-agent-error"
            style={{ margin: '4px 8px', fontSize: 11 }}
          >
            {agentError}
          </div>
        )}
        {agentConnected && projectId ? (
          <>
            {/* Multi-Project Lifecycle */}
            <div
              className="ws-menu-section"
              style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}
            >
              <span>
                {t('menu.projects')} ({visibleProjects.length})
              </span>
              <span style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                <label style={{ fontSize: 10, fontWeight: 400, display: 'inline-flex', gap: 3, cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={showArchivedProjects}
                    onChange={(e) => setShowArchivedProjects(e.target.checked)}
                  />
                  <span>{t('menu.archived')}</span>
                </label>
                <button
                  type="button"
                  className="file-act-btn"
                  data-testid="ws-project-new-btn"
                  title={t('menu.newProject')}
                  onClick={() => setCreatingProject((v) => !v)}
                >
                  +
                </button>
              </span>
            </div>

            {creatingProject && (
              <div style={{ display: 'flex', gap: 4, padding: '4px 8px' }}>
                <input
                  type="text"
                  value={newProjectName}
                  data-testid="ws-project-new-input"
                  autoFocus
                  placeholder={t('menu.newProjectPlaceholder')}
                  onChange={(e) => setNewProjectName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void handleCreateProject()
                    if (e.key === 'Escape') setCreatingProject(false)
                  }}
                  style={{ flex: 1, minWidth: 0, fontSize: 12, padding: '3px 6px' }}
                />
                <Button
                  variant="accent"
                  size="xs"
                  data-testid="ws-project-new-submit"
                  onClick={() => void handleCreateProject()}
                >
                  {t('menu.create')}
                </Button>
              </div>
            )}

            <div style={{ maxHeight: 150, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 2 }}>
              {visibleProjects.map((p) => {
                const isCurrent = p.id === projectId
                const isArchived = p.status === 'archived'
                return (
                  <div key={p.id} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                    {renamingProjectId === p.id ? (
                      <div style={{ display: 'flex', gap: 4, padding: '2px 8px' }}>
                        <input
                          type="text"
                          value={projectRenameDraft}
                          data-testid="ws-project-rename-input"
                          autoFocus
                          onChange={(e) => setProjectRenameDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                              void renameProject(p.id, projectRenameDraft).then(() => setRenamingProjectId(null))
                            }
                            if (e.key === 'Escape') setRenamingProjectId(null)
                          }}
                          style={{ flex: 1, minWidth: 0, fontSize: 12, padding: '2px 5px' }}
                        />
                        <Button
                          variant="accent"
                          size="xs"
                          onClick={() =>
                            void renameProject(p.id, projectRenameDraft).then(() => setRenamingProjectId(null))
                          }
                        >
                          ✓
                        </Button>
                      </div>
                    ) : (
                      <div
                        className={`ws-menu-item${isCurrent ? ' is-active' : ''}`}
                        data-testid={`ws-project-row-${p.id}`}
                        style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}
                      >
                        <button
                          type="button"
                          disabled={runActive}
                          onClick={() => {
                            void selectProject(p.id)
                            closeMenu()
                          }}
                          style={{
                            flex: 1,
                            minWidth: 0,
                            textAlign: 'left',
                            background: 'none',
                            border: 'none',
                            color: 'inherit',
                            cursor: 'pointer',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                            opacity: isArchived ? 0.6 : 1,
                            padding: 0,
                          }}
                        >
                          {p.name}
                          {isArchived ? t('menu.archivedTag') : ''}
                        </button>
                        {(() => {
                          const exportingThis = activeTasks.some((task) => task.kind === 'bundle' && task.projectId === p.id)
                          const lockDestructive = (isCurrent && runActive) || exportingThis
                          return (
                            <span style={{ display: 'inline-flex', gap: 2, flexShrink: 0 }}>
                              <button
                                type="button"
                                className="file-act-btn"
                                title={t('menu.renameProject')}
                                onClick={() => {
                                  setRenamingProjectId(p.id)
                                  setProjectRenameDraft(p.name)
                                  setConfirmArchiveProjectId(null)
                                  setConfirmDeleteProjectId(null)
                                }}
                              >
                                ✎
                              </button>
                              <button
                                type="button"
                                className="file-act-btn"
                                disabled={lockDestructive}
                                title={
                                  lockDestructive
                                    ? t('menu.busyArchive')
                                    : isArchived
                                      ? t('menu.unarchive')
                                      : t('menu.archiveProject')
                                }
                                onClick={() => {
                                  if (isArchived) {
                                    void archiveProject(p.id, false)
                                  } else {
                                    setConfirmDeleteProjectId(null)
                                    setConfirmArchiveProjectId((cur) => (cur === p.id ? null : p.id))
                                  }
                                }}
                              >
                                {isArchived ? '↩' : '▣'}
                              </button>
                              <button
                                type="button"
                                className="file-act-btn is-danger"
                                disabled={lockDestructive}
                                title={
                                  lockDestructive
                                    ? t('menu.busyDelete')
                                    : t('menu.deleteProject')
                                }
                                onClick={() => {
                                  setConfirmArchiveProjectId(null)
                                  setConfirmDeleteProjectId((cur) => (cur === p.id ? null : p.id))
                                }}
                              >
                                ×
                              </button>
                            </span>
                          )
                        })()}
                      </div>
                    )}
                    {confirmArchiveProjectId === p.id && (
                      <div
                        style={{
                          margin: '0 8px 4px',
                          padding: '6px 8px',
                          borderRadius: 4,
                          background: 'rgba(245, 158, 11, 0.14)',
                          fontSize: 11,
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 6,
                        }}
                      >
                        <span>
                          {t('menu.archiveConfirmMsg', { name: p.name })}
                        </span>
                        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 4, flexWrap: 'wrap' }}>
                          {onExportBundle && (
                            <Button
                              variant="ghost"
                              size="xs"
                              data-testid="ws-project-archive-export"
                              onClick={() => {
                                closeMenu()
                                onExportBundle({ projectId: p.id, projectName: p.name, requireBackend: true })
                              }}
                            >
                              {t('menu.exportFirst')}
                            </Button>
                          )}
                          <Button variant="ghost" size="xs" onClick={() => setConfirmArchiveProjectId(null)}>
                            {t('delete.cancel')}
                          </Button>
                          <Button
                            variant="accent"
                            size="xs"
                            data-testid="ws-project-archive-confirm"
                            onClick={() => {
                              void archiveProject(p.id, true).then((ok) => {
                                if (ok) setConfirmArchiveProjectId(null)
                              })
                            }}
                          >
                            {t('menu.confirmArchive')}
                          </Button>
                        </div>
                      </div>
                    )}
                    {confirmDeleteProjectId === p.id && (
                      <div
                        style={{
                          margin: '0 8px 4px',
                          padding: '6px 8px',
                          borderRadius: 4,
                          background: 'rgba(239, 68, 68, 0.14)',
                          fontSize: 11,
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 6,
                        }}
                      >
                        <span>
                          {t('menu.deleteConfirmMsg', { name: p.name })}
                        </span>
                        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 4, flexWrap: 'wrap' }}>
                          {onExportBundle && (
                            <Button
                              variant="ghost"
                              size="xs"
                              data-testid="ws-project-delete-export"
                              onClick={() => {
                                closeMenu()
                                onExportBundle({ projectId: p.id, projectName: p.name, requireBackend: true })
                              }}
                            >
                              {t('menu.exportFirst')}
                            </Button>
                          )}
                          <Button variant="ghost" size="xs" onClick={() => setConfirmDeleteProjectId(null)}>
                            {t('delete.cancel')}
                          </Button>
                          <Button
                            variant="accent"
                            size="xs"
                            data-testid="ws-project-delete-confirm"
                            onClick={() => {
                              void deleteProjectPermanent(p.id).then((ok) => {
                                if (ok) setConfirmDeleteProjectId(null)
                              })
                            }}
                          >
                            {t('menu.confirmDelete')}
                          </Button>
                        </div>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>

            <hr className="ws-menu-divider" />

            {/* Full Thread Management (no 8-item cap, searchable, rename/export/delete) */}
            <div className="ws-menu-section">
              {t('menu.threads')} ({threads.length})
            </div>

            <button
              type="button"
              className="ws-menu-item"
              data-testid="ws-thread-new-btn"
              onClick={() => {
                setOpen(false)
                void createThread(projectId).then((created) => {
                  if (created) void selectThread(created.id)
                })
              }}
            >
              <span>+ {t('menu.newThread')}</span>
            </button>

            {threads.length > 4 && (
              <div style={{ padding: '2px 8px 4px' }}>
                <input
                  type="search"
                  value={threadQuery}
                  data-testid="ws-thread-search"
                  placeholder={t('menu.searchThreads')}
                  onChange={(e) => setThreadQuery(e.target.value)}
                  style={{ width: '100%', fontSize: 11, padding: '3px 6px', borderRadius: 4 }}
                />
              </div>
            )}

            <div
              className="ws-thread-list"
              data-testid="ws-thread-list"
              style={{ maxHeight: 190, overflowY: 'auto' }}
            >
              {filteredThreads.map((th) => (
                <div key={th.id} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                  {renamingThreadId === th.id ? (
                    <div style={{ display: 'flex', gap: 4, padding: '2px 8px' }}>
                      <input
                        type="text"
                        value={threadRenameDraft}
                        data-testid="ws-thread-rename-input"
                        autoFocus
                        onChange={(e) => setThreadRenameDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            void renameThread(th.id, threadRenameDraft).then(() => setRenamingThreadId(null))
                          }
                          if (e.key === 'Escape') setRenamingThreadId(null)
                        }}
                        style={{ flex: 1, minWidth: 0, fontSize: 12, padding: '2px 5px' }}
                      />
                      <Button
                        variant="accent"
                        size="xs"
                        onClick={() =>
                          void renameThread(th.id, threadRenameDraft).then(() => setRenamingThreadId(null))
                        }
                      >
                        ✓
                      </Button>
                    </div>
                  ) : (
                    <div
                      className={`ws-menu-item${th.id === activeThreadId ? ' is-active' : ''}`}
                      style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          setOpen(false)
                          void selectThread(th.id)
                        }}
                        style={{
                          flex: 1,
                          minWidth: 0,
                          textAlign: 'left',
                          background: 'none',
                          border: 'none',
                          color: 'inherit',
                          cursor: 'pointer',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          padding: 0,
                        }}
                      >
                        {th.title || t('menu.untitledThread')}
                      </button>
                      <span style={{ display: 'inline-flex', gap: 2, flexShrink: 0 }}>
                        <button
                          type="button"
                          className="file-act-btn"
                          title={t('menu.rename')}
                          onClick={() => {
                            setRenamingThreadId(th.id)
                            setThreadRenameDraft(th.title || '')
                            setConfirmDeleteThreadId(null)
                          }}
                        >
                          ✎
                        </button>
                        <button
                          type="button"
                          className="file-act-btn"
                          title={t('menu.exportMarkdown')}
                          onClick={() =>
                            window.open(
                              `${agentBase()}/api/agent3/threads/${encodeURIComponent(th.id)}/export.md`,
                              '_blank',
                              'noopener,noreferrer',
                            )
                          }
                        >
                          ↓
                        </button>
                        <button
                          type="button"
                          className="file-act-btn is-danger"
                          disabled={runActive && th.id === activeThreadId}
                          title={t('menu.deleteThread')}
                          onClick={() =>
                            setConfirmDeleteThreadId((cur) => (cur === th.id ? null : th.id))
                          }
                        >
                          ×
                        </button>
                      </span>
                    </div>
                  )}
                  {confirmDeleteThreadId === th.id && (
                    <div
                      style={{
                        margin: '0 8px 4px',
                        padding: '4px 6px',
                        borderRadius: 4,
                        background: 'rgba(239, 68, 68, 0.14)',
                        fontSize: 11,
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                      }}
                    >
                      <span>{t('menu.deleteThreadConfirm')}</span>
                      <span style={{ display: 'inline-flex', gap: 4 }}>
                        <Button variant="ghost" size="xs" onClick={() => setConfirmDeleteThreadId(null)}>
                          {t('delete.cancel')}
                        </Button>
                        <Button
                          variant="accent"
                          size="xs"
                          onClick={() => {
                            setConfirmDeleteThreadId(null)
                            void deleteThread(th.id)
                          }}
                        >
                          {t('delete.confirm')}
                        </Button>
                      </span>
                    </div>
                  )}
                </div>
              ))}
              {filteredThreads.length === 0 && (
                <div style={{ padding: '4px 8px', fontSize: 11, color: 'var(--text-muted)' }}>
                  {t('menu.noMatchingThreads')}
                </div>
              )}
            </div>
          </>
        ) : (
          <button
            type="button"
            className="ws-menu-item"
            onClick={() => {
              setOpen(false)
              void connectAgent()
            }}
          >
            <span>{t('menu.connectBackend')}</span>
            <span className="ws-menu-item-meta">{t('menu.offline')}</span>
          </button>
        )}

        <hr className="ws-menu-divider" />

        <div className="ws-menu-section">{t('menu.engineeringBackup')}</div>
        <button
          type="button"
          className="ws-menu-item"
          data-testid="workspace-menu-cad-export"
          onClick={() => {
            setOpen(false)
            setCadExportOpen(true)
          }}
        >
          <span>{t('menu.exportCad')}</span>
        </button>
        {onExportBundle && (
          <button
            type="button"
            className="ws-menu-item"
            data-testid="workspace-menu-bundle-export"
            onClick={() => {
              setOpen(false)
              onExportBundle()
            }}
          >
            <span>
              {agentConnected && projectId
                ? t('menu.exportBundle')
                : t('menu.backupWork')}
            </span>
          </button>
        )}
        {onImportBundle && (
          <button
            type="button"
            className="ws-menu-item"
            data-testid="workspace-menu-bundle-import"
            onClick={() => {
              setOpen(false)
              onImportBundle()
            }}
          >
            <span>{t('menu.importBundle')}</span>
          </button>
        )}
        <button
          type="button"
          className="ws-menu-item"
          disabled={!agentConnected || !projectId}
          onClick={exportReviewPackage}
        >
          <span>{t('menu.exportReview')}</span>
        </button>
        <button
          type="button"
          className="ws-menu-item"
          onClick={() => {
            setOpen(false)
            setDeckOpen(true, 'python')
          }}
        >
          <span>{t('menu.openPython')}</span>
          <span className="ws-menu-item-meta">Ctrl+`</span>
        </button>

        <hr className="ws-menu-divider" />

        <button type="button" className="ws-menu-item" data-testid="workspace-menu-lang" onClick={switchLang}>
          <span>{t('menu.language')}</span>
          <span className="ws-menu-item-meta">{t('menu.langBadge')}</span>
        </button>
        <button
          type="button"
          className="ws-menu-item"
          data-testid="workspace-menu-shortcuts"
          onClick={() => {
            setOpen(false)
            setShortcutsOpen(true)
          }}
        >
          <span>{t('menu.shortcuts')}</span>
          <span className="ws-menu-item-meta">?</span>
        </button>
        <button
          type="button"
          className="ws-menu-item"
          data-testid="workspace-menu-settings"
          onClick={() => {
            setOpen(false)
            setSettingsOpen(true)
          }}
        >
          <span>{t('menu.settings')}</span>
        </button>
      </div>
    </Popover>
  )
}
