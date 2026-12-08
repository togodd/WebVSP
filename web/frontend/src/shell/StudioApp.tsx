/**
 * StudioApp — Root composition layer for WebVSP Studio v4.1.
 * Owns runtime lifecycle wiring (WASM engine events, autosave, Agent bridge,
 * relay preview diff, ledger refresh, and declarative registry registration)
 * and injects all feature slots into <StudioShell /> via dependency inversion.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { startAgentBridge } from '../agent/bridge'
import { useCandidateApply } from '../agent/candidateApply'
import { useCandidateView } from '../agent/candidateView'
import { useAgent } from '../agent/store'
import { startAutosave } from '../api/autosave'
import { connectEvents } from '../api/client'
import type { ServerEvent } from '../api/types'
import { useWorkspacePersistence } from '../api/workspacePersistence'
import { useConsole } from '../console/consoleStore'
import { useAgentStore } from '../domain/agent/agentStore'
import { useHistoryStore } from '../domain/history/historyStore'
import { useLedgerStore } from '../domain/ledger/ledgerStore'
import { selectStudioState } from '../domain/projection/selectStudioState'
import { useRelayStore } from '../domain/relay/relayStore'
import { PythonDeckPane } from '../features/console/PythonDeckPane'
import { CopilotPanel } from '../features/copilot/CopilotPanel'
import { BottomEngineeringDeck } from '../features/engineering-deck/BottomEngineeringDeck'
import { ConstraintsPolarPane } from '../features/engineering-deck/ConstraintsPolarPane'
import { DesignTreePane } from '../features/engineering-deck/DesignTreePane'
import { EnvelopesModesPane } from '../features/engineering-deck/EnvelopesModesPane'
import { PerformancePane } from '../features/engineering-deck/PerformancePane'
import { CadExportModal } from '../features/export/CadExportModal'
import { exportProjectBundle, importProjectBundle } from '../features/export/projectBundleClient'
import { HistoryControls } from '../features/history/HistoryControls'
import { FltkInspectorHost } from '../features/inspector/FltkInspectorHost'
import { exportNativeResultCsv, listNativeResults } from '../features/inspector/nativeResultsCsv'
import { OutlinerPanel } from '../features/outliner/OutlinerPanel'
import { StarterLibraryModal } from '../features/starters/StarterLibraryModal'
import { StudioViewport } from '../features/viewport/StudioViewport'
import { SettingsModal } from '../features/workspace-menu/SettingsModal'
import { ShortcutsModal } from '../features/workspace-menu/ShortcutsModal'
import { WorkspaceMenu } from '../features/workspace-menu/WorkspaceMenu'
import { t, useLocale, useLocaleLang } from '../i18n'
import { useBlenderKeys } from '../mirror/blenderKeys'
import { useMirror } from '../mirror/store'
import type { MDialog, MirrorMsg, MWidget, MWindow } from '../mirror/types'
import { useStore } from '../store'
import { useLayoutStore } from './layoutStore'
import { registerCommands, registerDeckPanel } from './registry'
import { StudioShell } from './StudioShell'
import { nextTaskId, useTaskStore } from './taskStore'

// Register Bottom Engineering Deck panels declaratively once
registerDeckPanel({
  id: 'constraints',
  titleKey: 'studio.deckTab.constraints',
  order: 1,
  component: ConstraintsPolarPane,
})
registerDeckPanel({
  id: 'envelopes',
  titleKey: 'studio.deckTab.envelopes',
  order: 2,
  component: EnvelopesModesPane,
})
registerDeckPanel({
  id: 'performance',
  titleKey: 'studio.deckTab.performance',
  order: 3,
  component: PerformancePane,
})
registerDeckPanel({
  id: 'tree',
  titleKey: 'studio.deckTab.tree',
  order: 4,
  component: DesignTreePane,
})
registerDeckPanel({
  id: 'python',
  titleKey: 'studio.deckTab.python',
  order: 5,
  component: PythonDeckPane,
})

// Native OpenVSP windows docked inside the Right Wing's Params tab vs floating over the canvas
const isDocked = (w: MWindow) =>
  w.role === 'browser' ||
  (w.role === 'geom' && w.screen !== 'Group Modifications') ||
  (w.role === 'screen' && w.screen === 'Vehicle')

export function StudioApp() {
  useBlenderKeys()
  useLocaleLang()

  const loadTree = useStore((s) => s.loadTree)
  const handleEvent = useStore((s) => s.handleEvent)
  const setConnected = useStore((s) => s.setConnected)
  const run = useStore((s) => s.run)
  const connected = useStore((s) => s.connected)
  const tree = useStore((s) => s.tree)
  const valuesRev = useStore((s) => s.valuesRev)

  const windows = useMirror((s) => s.windows)

  const agentConnected = useAgent((s) => s.connected)
  const projectId = useAgent((s) => s.projectId)
  const connectAgent = useAgent((s) => s.connect)

  const locale = useLocale((s) => s.locale)
  const runActive = useAgentStore((s) => s.runActive)
  const stopping = useAgentStore((s) => s.stopping)
  const task = useAgentStore((s) => s.task)
  const activeTool = useAgentStore((s) => s.activeTool)
  const pendingApprovals = useAgentStore((s) => s.pendingApprovals)
  const pendingQuestions = useAgentStore((s) => s.pendingQuestions)
  const lastError = useAgentStore((s) => s.lastError)

  const candLabel = useCandidateView((s) => s.label)
  const candDigest = useCandidateView((s) => s.digest)
  const candSnapshot = useCandidateView((s) => s.snapshot)
  const candOpened = useCandidateView((s) => s.opened)
  const candHasMeshes = useCandidateView((s) => s.meshes.length > 0)
  const undo = useCandidateApply((s) => s.undo)

  const previewDiff = useRelayStore((s) => s.previewDiff)
  const pinned = useRelayStore((s) => s.pinned)
  const ledger = useLedgerStore((s) => s.ledger)

  const incomingScript = useConsole((s) => s.incomingScript)
  const persistState = useWorkspacePersistence((s) => s.state)
  const bundleInputRef = useRef<HTMLInputElement>(null)
  const bundleNoticeTimerRef = useRef<number | null>(null)
  const prevProjectIdRef = useRef<string | null>(null)
  const [bundleNotice, setBundleNotice] = useState<string | null>(null)

  const showBundleNotice = useCallback((msg: string | null, autoClearMs?: number) => {
    if (bundleNoticeTimerRef.current !== null) {
      window.clearTimeout(bundleNoticeTimerRef.current)
      bundleNoticeTimerRef.current = null
    }
    setBundleNotice(msg)
    if (msg && autoClearMs) {
      bundleNoticeTimerRef.current = window.setTimeout(() => {
        bundleNoticeTimerRef.current = null
        setBundleNotice(null)
      }, autoClearMs)
    }
  }, [])

  useEffect(() => {
    return () => {
      if (bundleNoticeTimerRef.current !== null) {
        window.clearTimeout(bundleNoticeTimerRef.current)
      }
    }
  }, [])

  const handleExportBundle = useCallback((target?: { projectId: string; projectName?: string; requireBackend?: boolean }) => {
    const controller = new AbortController()
    const taskId = nextTaskId('bundle_export')
    useTaskStore.getState().startTask({
      id: taskId,
      kind: 'bundle',
      label: t('studio.bundle.exportLabel'),
      projectId: target?.projectId ?? useAgent.getState().projectId ?? undefined,
      cancel: () => controller.abort(),
    })
    showBundleNotice(t('studio.bundle.exporting'))
    void exportProjectBundle(controller.signal, target)
      .then((res) => {
        showBundleNotice(
          res.mode === 'full'
            ? t('studio.bundle.exportedFull', { filename: res.filename ?? '', count: res.workspaceFiles })
            : res.mode === 'backend_only'
              ? t('studio.bundle.exportedBackend', { filename: res.filename ?? '' })
              : t('studio.bundle.exportedOffline', { filename: res.filename ?? '', count: res.workspaceFiles }),
          5000,
        )
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') {
          showBundleNotice(t('studio.bundle.exportCancelled'), 4000)
        } else {
          showBundleNotice(err instanceof Error ? err.message : String(err))
        }
      })
      .finally(() => {
        useTaskStore.getState().finishTask(taskId)
      })
  }, [showBundleNotice])

  const handleImportBundleTrigger = useCallback(() => {
    bundleInputRef.current?.click()
  }, [])

  const handleImportBundleFile = useCallback(
    (file: File | undefined) => {
      if (!file) return
      const controller = new AbortController()
      const taskId = nextTaskId('bundle_import')
      useTaskStore.getState().startTask({
        id: taskId,
        kind: 'bundle',
        label: t('studio.bundle.importLabel'),
        cancel: () => controller.abort(),
      })
      showBundleNotice(t('studio.bundle.importing'))
      void importProjectBundle(file, controller.signal)
        .then((res) => {
          showBundleNotice(
            t('studio.bundle.imported', {
              nameSuffix: res.projectName ? t('studio.bundle.nameSuffix', { name: res.projectName }) : '',
              count: res.workspaceFiles,
              liveSuffix: res.restoredLiveModel ? t('studio.bundle.liveModelSuffix') : '',
            }),
            5000,
          )
        })
        .catch((err) => {
          if (err instanceof DOMException && err.name === 'AbortError') {
            showBundleNotice(t('studio.bundle.importCancelled'), 4000)
          } else {
            showBundleNotice(err instanceof Error ? err.message : String(err))
          }
        })
        .finally(() => {
          useTaskStore.getState().finishTask(taskId)
        })
    },
    [showBundleNotice],
  )

  // 0. Guard browser tab close / reload when unsaved changes, active run, or storage errors exist
  useEffect(() => {
    const needsGuard =
      Boolean(tree?.dirty) ||
      runActive ||
      persistState === 'saving' ||
      persistState === 'error' ||
      persistState === 'readonly'
    if (!needsGuard) return
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [tree?.dirty, runActive, persistState])

  // 1. Connect WASM OpenVSP engine & mirror stream
  useEffect(() => {
    void run(async () => {
      await loadTree()
      useStore.getState().refitAll()
    })
    startAutosave()
    const conn = connectEvents(
      (msg) => {
        const m = useMirror.getState()
        if (msg.type === 'mirror_snapshot') {
          m.snapshot(
            msg as unknown as {
              enabled: boolean
              windows: MWindow[]
              widgets: MWidget[]
              dialogs: MDialog[]
            },
          )
        } else if (msg.type === 'mirror') {
          m.apply((msg as unknown as { msgs: MirrorMsg[] }).msgs)
        } else if (msg.type === 'dialog_done') {
          m.dialogDone((msg as unknown as { seq: number }).seq)
        } else {
          handleEvent(msg as ServerEvent)
        }
      },
      (c) => {
        setConnected(c)
        if (c) void run(loadTree)
      },
    )
    useMirror.getState().setSender((event) => conn.send({ type: 'mirror_event', event }))
    return conn.close
  }, [loadTree, handleEvent, setConnected, run])

  // 2. Keep document title in sync with open model
  useEffect(() => {
    const file = tree?.fileName?.split(/[\\/]/).pop()
    document.title = file ? `${file} — WebVSP Studio` : 'WebVSP Studio'
  }, [tree?.fileName])

  // 3. Start browser-side Agent compute host bridge once engine is ready
  useEffect(() => {
    if (!connected) return
    void connectAgent()
    return startAgentBridge()
  }, [connected, connectAgent])

  // 4. Load threads & engineering ledger when Agent backend is connected; only wipe local undo/pins on genuine project switch
  useEffect(() => {
    if (!agentConnected || !projectId) return
    const switched = prevProjectIdRef.current !== null && prevProjectIdRef.current !== projectId
    prevProjectIdRef.current = projectId
    if (switched) {
      useAgentStore.getState().resetForProjectSwitch()
      useCandidateView.getState().clear()
      useCandidateApply.getState().clearUndo()
      useHistoryStore.getState().clearCheckpoints()
      useLedgerStore.getState().reset()
      useRelayStore.getState().clearPins()
    }
    void useAgentStore.getState().loadThreads(projectId)
    void useLedgerStore.getState().refresh(projectId)
  }, [agentConnected, projectId])

  // 5. Reconcile Relay baseline & non-destructively refresh RelayBar preview on model edits
  useEffect(() => {
    const epoch = tree?.modelEpoch ?? null
    useRelayStore.getState().reconcileEpoch(epoch)
  }, [tree?.modelEpoch])

  useEffect(() => {
    if (!connected || !tree?.modelEpoch) return
    const timer = window.setTimeout(() => {
      void useRelayStore.getState().refreshPreview()
    }, 180)
    return () => window.clearTimeout(timer)
  }, [connected, tree?.modelEpoch, tree?.rev, valuesRev])

  // 5b. Track structural topology changes for Layer 2 checkpoints
  useEffect(() => {
    if (!connected || !tree) return
    useHistoryStore.getState().observeModelTree(tree)
  }, [connected, tree])

  // 6. Focus Params when native focus-geom-editor event fires; open Python deck on incoming script
  useEffect(() => {
    const onFocusGeom = () => useLayoutStore.getState().focusParams()
    window.addEventListener('webvsp:focus-geom-editor', onFocusGeom)
    return () => window.removeEventListener('webvsp:focus-geom-editor', onFocusGeom)
  }, [])

  useEffect(() => {
    if (incomingScript !== null) {
      useLayoutStore.getState().setDeckOpen(true, 'python')
    }
  }, [incomingScript])

  // 7. Register global commands & Ctrl+` Python console toggle
  useEffect(() => {
    const unregister = registerCommands([
      {
        id: 'mode.design',
        groupKey: 'cmd.group.mode',
        titleKey: 'cmd.title.modeDesign',
        run: () => useLayoutStore.getState().setMode('design'),
      },
      {
        id: 'mode.codesign',
        groupKey: 'cmd.group.mode',
        titleKey: 'cmd.title.modeCodesign',
        run: () => useLayoutStore.getState().setMode('codesign'),
      },
      {
        id: 'mode.aero',
        groupKey: 'cmd.group.mode',
        titleKey: 'cmd.title.modeAero',
        run: () => useLayoutStore.getState().setMode('aero'),
      },
      {
        id: 'view.fit',
        groupKey: 'cmd.group.view',
        titleKey: 'cmd.title.viewFit',
        shortcut: 'F',
        run: () => useStore.getState().requestView('fit'),
      },
      {
        id: 'view.bg.dark',
        groupKey: 'cmd.group.view',
        titleKey: 'cmd.title.bgDark',
        run: () => useLayoutStore.getState().setViewportBg('dark'),
      },
      {
        id: 'view.bg.studio',
        groupKey: 'cmd.group.view',
        titleKey: 'cmd.title.bgStudio',
        run: () => useLayoutStore.getState().setViewportBg('studio'),
      },
      {
        id: 'view.bg.paper',
        groupKey: 'cmd.group.view',
        titleKey: 'cmd.title.bgPaper',
        run: () => useLayoutStore.getState().setViewportBg('paper'),
      },
      {
        id: 'deck.constraints',
        groupKey: 'cmd.group.deck',
        titleKey: 'cmd.title.deckConstraints',
        run: () => useLayoutStore.getState().setDeckOpen(true, 'constraints'),
      },
      {
        id: 'deck.envelopes',
        groupKey: 'cmd.group.deck',
        titleKey: 'cmd.title.deckEnvelopes',
        run: () => useLayoutStore.getState().setDeckOpen(true, 'envelopes'),
      },
      {
        id: 'deck.performance',
        groupKey: 'cmd.group.deck',
        titleKey: 'cmd.title.deckPerformance',
        run: () => useLayoutStore.getState().setDeckOpen(true, 'performance'),
      },
      {
        id: 'deck.tree',
        groupKey: 'cmd.group.deck',
        titleKey: 'cmd.title.deckTree',
        run: () => useLayoutStore.getState().setDeckOpen(true, 'tree'),
      },
      {
        id: 'deck.python',
        groupKey: 'cmd.group.deck',
        titleKey: 'cmd.title.deckPython',
        shortcut: 'Ctrl+`',
        run: () => {
          const s = useLayoutStore.getState()
          s.setDeckOpen(!(s.deckOpen && s.activeDeckTab === 'python'), 'python')
        },
      },
      {
        id: 'history.undo',
        groupKey: 'cmd.group.edit',
        titleKey: 'cmd.title.undo',
        shortcut: 'Ctrl+Z',
        run: () => void useHistoryStore.getState().performUndo(),
      },
      {
        id: 'history.redo',
        groupKey: 'cmd.group.edit',
        titleKey: 'cmd.title.redo',
        shortcut: 'Ctrl+Shift+Z',
        run: () => void useHistoryStore.getState().performRedo(),
      },
      {
        id: 'history.checkpoint',
        groupKey: 'cmd.group.edit',
        titleKey: 'cmd.title.checkpoint',
        run: () => void useHistoryStore.getState().captureCheckpoint('manual', t('history.manualCheckpointPlain')),
      },
      {
        id: 'results.exportCsv',
        groupKey: 'cmd.group.analysisExport',
        titleKey: 'cmd.title.exportCsv',
        run: () => {
          void (async () => {
            try {
              const list = await listNativeResults()
              if (!list.length) {
                showBundleNotice(t('studio.results.noneToExport'), 4000)
                return
              }
              const res = await exportNativeResultCsv(list[0], false)
              showBundleNotice(
                t('studio.results.exportedCsv', {
                  filename: res.filename,
                  bytes: res.bytes.toLocaleString(),
                }),
                5000,
              )
            } catch (err) {
              showBundleNotice(err instanceof Error ? err.message : String(err))
            }
          })()
        },
      },
      {
        id: 'starter.library',
        groupKey: 'cmd.group.modeling',
        titleKey: 'cmd.title.starterLibrary',
        run: () => useLayoutStore.getState().setStarterLibraryOpen(true),
      },
      {
        id: 'export.cad',
        groupKey: 'cmd.group.export',
        titleKey: 'cmd.title.exportCad',
        run: () => useLayoutStore.getState().setCadExportOpen(true),
      },
      {
        id: 'bundle.export',
        groupKey: 'cmd.group.project',
        titleKey: 'cmd.title.exportBundle',
        run: () => handleExportBundle(),
      },
      {
        id: 'bundle.import',
        groupKey: 'cmd.group.project',
        titleKey: 'cmd.title.importBundle',
        run: () => handleImportBundleTrigger(),
      },
      {
        id: 'shortcuts.open',
        groupKey: 'cmd.group.settings',
        titleKey: 'cmd.title.shortcuts',
        shortcut: '?',
        run: () => useLayoutStore.getState().setShortcutsOpen(true),
      },
      {
        id: 'settings.open',
        groupKey: 'cmd.group.settings',
        titleKey: 'cmd.title.settings',
        run: () => useLayoutStore.getState().setSettingsOpen(true),
      },
    ])

    const onKey = (e: KeyboardEvent) => {
      if (e.key === '?' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const target = e.target as HTMLElement | null
        const isEditable =
          target &&
          (target.tagName === 'INPUT' ||
            target.tagName === 'TEXTAREA' ||
            target.tagName === 'SELECT' ||
            target.isContentEditable ||
            Boolean(target.closest('.python-console, .cm-editor')))
        if (!isEditable && !useMirror.getState().dialogs.length) {
          e.preventDefault()
          useLayoutStore.getState().setShortcutsOpen(true)
          return
        }
      }
      if ((e.ctrlKey || e.metaKey) && e.key === '`') {
        e.preventDefault()
        const s = useLayoutStore.getState()
        s.setDeckOpen(!(s.deckOpen && s.activeDeckTab === 'python'), 'python')
        return
      }
      if ((e.ctrlKey || e.metaKey) && !e.altKey) {
        const key = e.key.toLowerCase()
        if (key === 'z' || key === 'y') {
          const target = e.target as HTMLElement | null
          const isEditable =
            target &&
            (target.tagName === 'INPUT' ||
              target.tagName === 'TEXTAREA' ||
              target.isContentEditable ||
              Boolean(target.closest('.python-console, .cm-editor')))
          if (isEditable) return
          if (useMirror.getState().dialogs.length) return
          e.preventDefault()
          if (key === 'y' || e.shiftKey) {
            void useHistoryStore.getState().performRedo()
          } else {
            void useHistoryStore.getState().performUndo()
          }
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      unregister()
      window.removeEventListener('keydown', onKey)
    }
  }, [handleExportBundle, handleImportBundleTrigger])

  // 8. Partition OpenVSP mirror windows into docked vs floating (GeomBrowser stays headless in useMirror)
  const dockOverrides = useLayoutStore((s) => s.dockOverrides)
  const { dockedWins, floatingWins, mainWin } = useMemo(() => {
    const all = Object.values(windows).sort((a, b) => a.id - b.id)
    const shouldDock = (w: MWindow) => {
      if (w.role === 'main' || w.role === 'browser' || w.modal) return false
      const override = dockOverrides[w.id]
      if (override === 'docked') return true
      if (override === 'floating') return false
      return isDocked(w)
    }
    return {
      dockedWins: all.filter((w) => shouldDock(w) && !w.closing),
      floatingWins: all.filter((w) => w.role !== 'main' && w.role !== 'browser' && !shouldDock(w)),
      mainWin: all.find((w) => w.role === 'main'),
    }
  }, [windows, dockOverrides])

  // 9. Single Source of Truth runtime state projection
  const snapshot = useMemo(
    () =>
      selectStudioState({
        locale,
        engineConnected: connected,
        agentConnected,
        tree,
        candidateLabel: candLabel,
        candidateDigest: candDigest,
        candidateSnapshot: candSnapshot,
        candidateOpened: candOpened,
        candidateHasMeshes: candHasMeshes,
        undo,
        previewDiff,
        pinned,
        ledger,
        runActive,
        stopping,
        task,
        activeTool,
        pendingApprovals,
        pendingQuestions,
        lastError,
      }),
    [
      locale,
      connected,
      agentConnected,
      tree,
      candLabel,
      candDigest,
      candSnapshot,
      candOpened,
      candHasMeshes,
      undo,
      previewDiff,
      pinned,
      ledger,
      runActive,
      stopping,
      task,
      activeTool,
      pendingApprovals,
      pendingQuestions,
      lastError,
    ],
  )

  return (
    <>
      <input
        ref={bundleInputRef}
        type="file"
        accept=".zip,application/zip"
        hidden
        data-testid="project-bundle-import-input"
        onChange={(e) => {
          handleImportBundleFile(e.target.files?.[0])
          e.target.value = ''
        }}
      />
      {bundleNotice && (
        <div
          role="status"
          data-testid="project-bundle-notice"
          onClick={() => setBundleNotice(null)}
          style={{
            position: 'fixed',
            bottom: 14,
            right: 16,
            zIndex: 9999,
            padding: '8px 12px',
            borderRadius: 6,
            fontSize: 12,
            background: 'var(--bg-elevated, #1c2128)',
            border: '1px solid var(--border-subtle, rgba(255,255,255,0.16))',
            color: 'var(--text-primary, #e6edf3)',
            boxShadow: '0 6px 20px rgba(0,0,0,0.45)',
            cursor: 'pointer',
          }}
        >
          {bundleNotice}
        </div>
      )}
      <StudioShell
        snapshot={snapshot}
        floatingWindows={floatingWins}
        dockedWindowCount={dockedWins.length}
        mainWindow={mainWin}
        overflowMenu={
          <WorkspaceMenu
            onExportBundle={handleExportBundle}
            onImportBundle={handleImportBundleTrigger}
          />
        }
        historyControls={<HistoryControls />}
        outliner={<OutlinerPanel />}
        viewport={<StudioViewport snapshot={snapshot} />}
        deck={<BottomEngineeringDeck snapshot={snapshot} />}
        copilot={<CopilotPanel snapshot={snapshot} />}
        inspector={<FltkInspectorHost windows={dockedWins} />}
        settingsModal={
          <>
            <SettingsModal />
            <ShortcutsModal />
            <CadExportModal />
            <StarterLibraryModal />
          </>
        }
      />
    </>
  )
}
