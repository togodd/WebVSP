import { useEffect, useState, type ReactNode } from 'react'
import { useAgent } from '../agent/store'
import { useAutosaveStatus } from '../api/autosave'
import { useWorkspacePersistence } from '../api/workspacePersistence'
import { Button, Popover, Segmented, StatusPill } from '../design-system/primitives'
import type { StudioSnapshot } from '../domain/projection/selectStudioState'
import { useUnitStore } from '../domain/units/unitSystem'
import { useLocale, useT } from '../i18n'
import { MirrorMenuBar } from '../mirror/Window'
import { useStore } from '../store'
import { useLayoutStore } from './layoutStore'
import type { StudioMode } from './registry'
import { useTaskStore } from './taskStore'

export function StudioTopbar({
  snapshot,
  overflowMenu,
  historyControls,
}: {
  snapshot: StudioSnapshot
  overflowMenu: ReactNode
  historyControls?: ReactNode
}) {
  const zh = useLocale((s) => s.locale === 'zh')
  const t = useT()
  const tree = useStore((s) => s.tree)
  const connected = useStore((s) => s.connected)
  const storeError = useStore((s) => s.error)
  const clearError = useStore((s) => s.clearError)
  const persistState = useWorkspacePersistence((s) => s.state)
  const persistError = useWorkspacePersistence((s) => s.error)
  const autosaveQuotaExceeded = useAutosaveStatus((s) => s.quotaExceeded)
  const autosaveError = useAutosaveStatus((s) => s.error)
  const activeTasks = useTaskStore((s) => s.tasks)
  const cancelTask = useTaskStore((s) => s.cancelTask)

  const mode = useLayoutStore((s) => s.mode)
  const setMode = useLayoutStore((s) => s.setMode)
  const unitSystem = useUnitStore((s) => s.system)
  const setProjectUnitSystem = useAgent((s) => s.setProjectUnitSystem)
  const setCommandPaletteOpen = useLayoutStore((s) => s.setCommandPaletteOpen)
  const setShortcutsOpen = useLayoutStore((s) => s.setShortcutsOpen)
  const setDeckOpen = useLayoutStore((s) => s.setDeckOpen)
  const deckOpen = useLayoutStore((s) => s.deckOpen)
  const mobileDrawer = useLayoutStore((s) => s.mobileDrawer)
  const setMobileDrawer = useLayoutStore((s) => s.setMobileDrawer)

  const [menuOpen, setMenuOpen] = useState(false)
  const [nowMs, setNowMs] = useState(() => Date.now())

  useEffect(() => {
    if (activeTasks.length === 0) return
    setNowMs(Date.now())
    const timer = window.setInterval(() => setNowMs(Date.now()), 500)
    return () => window.clearInterval(timer)
  }, [activeTasks.length])

  const modeOptions: Array<{ value: StudioMode; label: string }> = [
    { value: 'design', label: t('studio.mode.design') },
    { value: 'codesign', label: t('studio.mode.codesign') },
    { value: 'aero', label: t('studio.mode.aero') },
  ]

  const fileName = tree?.fileName || t('studio.untitled')
  const topTask = activeTasks[activeTasks.length - 1] ?? null

  return (
    <header className="studio-topbar" data-ready={connected ? '1' : '0'}>
      <div className="studio-mobile-toggles">
        <Button
          variant={mobileDrawer === 'left' ? 'accent' : 'ghost'}
          size="xs"
          onClick={() => setMobileDrawer(mobileDrawer === 'left' ? 'none' : 'left')}
          aria-label={zh ? '打开结构大纲' : 'Toggle outliner'}
        >
          ☰
        </Button>
      </div>

      <div className="studio-brand">
        <span className="studio-brand-mark" aria-hidden="true">
          V
        </span>
        <span>WebVSP</span>
      </div>

      <span className="studio-topbar-sep" aria-hidden="true" />

      {/* Native OpenVSP FLTK MenuBar: sole entry to VSPAERO, CompGeom, AdvLink, File, etc. */}
      <div className="studio-menubar-inline">
        <MirrorMenuBar />
      </div>
      <div className="studio-menubar-compact">
        <Popover
          open={menuOpen}
          onOpenChange={setMenuOpen}
          align="left"
          trigger={
            <Button variant="ghost" size="xs" data-testid="compact-vsp-menu">
              {zh ? 'OpenVSP 菜单 ▾' : 'OpenVSP ▾'}
            </Button>
          }
        >
          {menuOpen ? <MirrorMenuBar registerShortcuts={false} /> : null}
        </Popover>
      </div>

      <span className="studio-topbar-sep" aria-hidden="true" />

      <div className="studio-doc model-context" title={`${fileName} · rev ${tree?.rev ?? 0}`}>
        <span className="studio-doc-name">{fileName}</span>
        {tree?.dirty && (
          <span className="studio-doc-dirty" title={zh ? '有未保存更改' : 'Unsaved changes'} />
        )}
        {tree && <span className="studio-doc-rev">r{tree.rev}</span>}
      </div>

      {historyControls && (
        <>
          <span className="studio-topbar-sep" aria-hidden="true" />
          {historyControls}
        </>
      )}

      <span className="studio-topbar-spacer" aria-hidden="true" />

      {topTask && (() => {
        const elapsedSec = Math.max(0, (nowMs - topTask.startedAt) / 1000)
        const hasProg = typeof topTask.progress === 'number' && Number.isFinite(topTask.progress)
        const pct = hasProg ? Math.round(Math.min(1, Math.max(0, topTask.progress!)) * 100) : null
        const etaSec =
          typeof topTask.etaSec === 'number' && Number.isFinite(topTask.etaSec)
            ? Math.max(0, Math.round(topTask.etaSec))
            : hasProg && elapsedSec >= 2 && topTask.progress! >= 0.05 && topTask.progress! < 1
              ? Math.max(1, Math.round((elapsedSec * (1 - topTask.progress!)) / topTask.progress!))
              : null
        const extraCount = activeTasks.length - 1
        return (
          <div
            data-testid="topbar-active-task"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '2px 8px',
              borderRadius: 999,
              background: 'var(--accent-soft)',
              border: '1px solid var(--s-ai-border, rgba(92,164,230,0.35))',
              fontSize: 11,
              color: 'var(--text-primary)',
              fontFamily: 'var(--font-mono)',
            }}
          >
            <span>
              {topTask.label}
              {topTask.detail ? ` · ${topTask.detail}` : ''} ({Math.floor(elapsedSec)}s)
              {extraCount > 0 ? ` +${extraCount}` : ''}
            </span>
            {pct !== null && (
              <span data-testid="topbar-active-task-progress" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span
                  style={{
                    width: 44,
                    height: 5,
                    borderRadius: 3,
                    background: 'rgba(148,163,184,0.28)',
                    overflow: 'hidden',
                    display: 'inline-block',
                  }}
                >
                  <span style={{ width: `${pct}%`, height: '100%', background: 'var(--accent)', display: 'block' }} />
                </span>
                <span>{pct}%{etaSec !== null ? ` · ~${etaSec}s` : ''}</span>
              </span>
            )}
            {topTask.cancel && (
              <button
                type="button"
                data-testid="topbar-active-task-cancel"
                onClick={() => cancelTask(topTask.id)}
                style={{
                  border: 'none',
                  background: 'rgba(239,68,68,0.18)',
                  color: 'var(--danger)',
                  borderRadius: 4,
                  padding: '1px 5px',
                  fontSize: 10,
                  cursor: 'pointer',
                }}
              >
                {t('studio.cancelTask')}
              </button>
            )}
          </div>
        )
      })()}

      {storeError && (
        <span
          className="studio-topbar-error"
          title={`${storeError} (${zh ? '点击关闭' : 'click to dismiss'})`}
          onClick={clearError}
        >
          {storeError}
        </span>
      )}

      {autosaveQuotaExceeded && (
        <StatusPill
          tone="danger"
          testId="topbar-storage-quota-alert"
          title={
            autosaveError ||
            (zh
              ? '浏览器 IndexedDB 存储空间已满，自动保存失败！请立即导出项目包 (.zip) 备份。'
              : 'Browser IndexedDB storage quota exceeded; autosave failed! Export a project bundle (.zip) backup now.')
          }
        >
          {zh ? '存储空间已满' : 'Storage Quota Full'}
        </StatusPill>
      )}

      {(persistState === 'readonly' || persistState === 'error') && (
        <StatusPill
          tone="danger"
          testId="topbar-workspace-persist-alert"
          title={
            persistState === 'readonly'
              ? zh
                ? '检测到多标签页工作区冲突，当前标签页已切换为只读'
                : 'Workspace conflict detected in another tab; this tab is read-only'
              : persistError || (zh ? '工作区持久化检查点保存失败' : 'Workspace checkpoint failed')
          }
        >
          {persistState === 'readonly'
            ? zh
              ? '工作区只读冲突'
              : 'Workspace Read-Only'
            : zh
              ? '工作区保存异常'
              : 'Checkpoint Error'}
        </StatusPill>
      )}

      <Segmented
        className="studio-mode-seg"
        value={mode}
        onChange={setMode}
        options={modeOptions}
        ariaLabel={zh ? '工作台模式' : 'Workspace mode'}
      />

      <button
        type="button"
        className="studio-cmd-trigger"
        onClick={() => setCommandPaletteOpen(true)}
        title={zh ? '打开命令面板 (⌘K / Ctrl+K)' : 'Command palette (⌘K / Ctrl+K)'}
      >
        <span>{t('studio.searchCmd')}</span>
        <kbd>⌘K</kbd>
      </button>

      <Button
        variant="ghost"
        size="xs"
        data-testid="topbar-shortcuts-btn"
        title={`${t('keys.title')} (?)`}
        aria-label={t('keys.title')}
        onClick={() => setShortcutsOpen(true)}
      >
        ?
      </Button>

      <Button
        variant="ghost"
        size="xs"
        data-testid="topbar-unit-toggle"
        title={
          zh
            ? '切换项目显示单位制（国际单位制 SI / 英制 Imperial；底层账本恒为 SI 持久化）'
            : 'Toggle project display unit system (SI / Imperial; canonical SI persisted underneath)'
        }
        onClick={() => void setProjectUnitSystem(unitSystem === 'si' ? 'imperial' : 'si')}
      >
        {unitSystem === 'si' ? 'SI' : 'IMP'}
      </Button>

      <StatusPill
        tone={snapshot.topbarConstraintPill.tone}
        pulse={snapshot.phase === 'running'}
        testId="topbar-constraint-pill"
        onClick={() => setDeckOpen(!deckOpen, 'constraints')}
        title={zh ? '点击展开/收起底部约束与极曲线面板' : 'Toggle engineering constraints deck'}
      >
        {snapshot.topbarConstraintPill.text}
      </StatusPill>

      <div className="studio-mobile-toggles">
        <Button
          variant={mobileDrawer === 'right' ? 'accent' : 'ghost'}
          size="xs"
          onClick={() => setMobileDrawer(mobileDrawer === 'right' ? 'none' : 'right')}
          aria-label={zh ? '打开 AI 与参数面板' : 'Toggle AI & parameters'}
        >
          AI
        </Button>
      </div>

      {overflowMenu}
    </header>
  )
}
