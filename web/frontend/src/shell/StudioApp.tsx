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
import { useLocale, useLocaleLang } from '../i18n'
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
  titleZh: '约束与极曲线',
  titleEn: 'Constraints & Polar',
  order: 1,
  component: ConstraintsPolarPane,
})
registerDeckPanel({
  id: 'envelopes',
  titleZh: '包线与模态',
  titleEn: 'Envelopes & Modes',
  order: 2,
  component: EnvelopesModesPane,
})
registerDeckPanel({
  id: 'performance',
  titleZh: '性能包线',
  titleEn: 'Performance',
  order: 3,
  component: PerformancePane,
})
registerDeckPanel({
  id: 'tree',
  titleZh: '设计谱系',
  titleEn: 'Design Tree',
  order: 4,
  component: DesignTreePane,
})
registerDeckPanel({
  id: 'python',
  titleZh: 'Python',
  titleEn: 'Python',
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

  const zh = useLocale((s) => s.locale === 'zh')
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
      label: zh ? '打包项目包' : 'Export Bundle',
      projectId: target?.projectId ?? useAgent.getState().projectId ?? undefined,
      cancel: () => controller.abort(),
    })
    showBundleNotice(zh ? '正在打包项目包 (.zip)…' : 'Packing project bundle (.zip)…')
    void exportProjectBundle(controller.signal, target)
      .then((res) => {
        showBundleNotice(
          res.mode === 'full'
            ? zh
              ? `已导出完整项目包 ${res.filename ?? ''}（含 ${res.workspaceFiles} 个 /work 文件）`
              : `Exported project bundle ${res.filename ?? ''} (${res.workspaceFiles} /work files)`
            : res.mode === 'backend_only'
              ? zh
                ? `已导出项目后端数据包 ${res.filename ?? ''}（不含当前浏览器 /work）`
                : `Exported backend project bundle ${res.filename ?? ''} (excludes active browser /work)`
              : zh
                ? `已离线导出 /work 工作区包 ${res.filename ?? ''}（${res.workspaceFiles} 个文件）`
                : `Exported offline /work bundle ${res.filename ?? ''} (${res.workspaceFiles} files)`,
          5000,
        )
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') {
          showBundleNotice(zh ? '项目包导出已取消。' : 'Bundle export cancelled.', 4000)
        } else {
          showBundleNotice(err instanceof Error ? err.message : String(err))
        }
      })
      .finally(() => {
        useTaskStore.getState().finishTask(taskId)
      })
  }, [zh, showBundleNotice])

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
        label: zh ? '导入项目包' : 'Import Bundle',
        cancel: () => controller.abort(),
      })
      showBundleNotice(zh ? '正在导入项目包 (.zip)…' : 'Importing project bundle (.zip)…')
      void importProjectBundle(file, controller.signal)
        .then((res) => {
          showBundleNotice(
            zh
              ? `项目包导入完成${res.projectName ? `：${res.projectName}` : ''}（恢复 ${res.workspaceFiles} 个文件${res.restoredLiveModel ? ' + 实时模型' : ''}）`
              : `Imported project bundle${res.projectName ? `: ${res.projectName}` : ''} (${res.workspaceFiles} files${res.restoredLiveModel ? ' + live model' : ''})`,
            5000,
          )
        })
        .catch((err) => {
          if (err instanceof DOMException && err.name === 'AbortError') {
            showBundleNotice(zh ? '项目包导入已取消。' : 'Bundle import cancelled.', 4000)
          } else {
            showBundleNotice(err instanceof Error ? err.message : String(err))
          }
        })
        .finally(() => {
          useTaskStore.getState().finishTask(taskId)
        })
    },
    [zh, showBundleNotice],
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
        groupZh: '模式',
        groupEn: 'Mode',
        titleZh: '切换到「设计」模式（专注参数建模）',
        titleEn: 'Switch to Design mode',
        run: () => useLayoutStore.getState().setMode('design'),
      },
      {
        id: 'mode.codesign',
        groupZh: '模式',
        groupEn: 'Mode',
        titleZh: '切换到「协同」模式（AI + 3D 画布）',
        titleEn: 'Switch to Co-Design mode',
        run: () => useLayoutStore.getState().setMode('codesign'),
      },
      {
        id: 'mode.aero',
        groupZh: '模式',
        groupEn: 'Mode',
        titleZh: '切换到「气动」模式（展开约束与极曲线）',
        titleEn: 'Switch to Aero mode',
        run: () => useLayoutStore.getState().setMode('aero'),
      },
      {
        id: 'view.fit',
        groupZh: '视图',
        groupEn: 'View',
        titleZh: '适配模型到视口中心',
        titleEn: 'Fit model to viewport',
        shortcut: 'F',
        run: () => useStore.getState().requestView('fit'),
      },
      {
        id: 'view.bg.dark',
        groupZh: '视图',
        groupEn: 'View',
        titleZh: '画布背景：深空暗房',
        titleEn: 'Canvas backdrop: Darkroom',
        run: () => useLayoutStore.getState().setViewportBg('dark'),
      },
      {
        id: 'view.bg.studio',
        groupZh: '视图',
        groupEn: 'View',
        titleZh: '画布背景：中灰影棚',
        titleEn: 'Canvas backdrop: Studio gray',
        run: () => useLayoutStore.getState().setViewportBg('studio'),
      },
      {
        id: 'view.bg.paper',
        groupZh: '视图',
        groupEn: 'View',
        titleZh: '画布背景：浅色白纸',
        titleEn: 'Canvas backdrop: Paper white',
        run: () => useLayoutStore.getState().setViewportBg('paper'),
      },
      {
        id: 'deck.constraints',
        groupZh: '工程',
        groupEn: 'Deck',
        titleZh: '展开/切换：约束与极曲线',
        titleEn: 'Open Constraints & Polar deck',
        run: () => useLayoutStore.getState().setDeckOpen(true, 'constraints'),
      },
      {
        id: 'deck.envelopes',
        groupZh: '工程',
        groupEn: 'Deck',
        titleZh: '展开/切换：包线与动态模态',
        titleEn: 'Open Envelopes & Modes deck',
        run: () => useLayoutStore.getState().setDeckOpen(true, 'envelopes'),
      },
      {
        id: 'deck.performance',
        groupZh: '工程',
        groupEn: 'Deck',
        titleZh: '展开/切换：跨构型概念性能包线',
        titleEn: 'Open Conceptual Performance deck',
        run: () => useLayoutStore.getState().setDeckOpen(true, 'performance'),
      },
      {
        id: 'deck.tree',
        groupZh: '工程',
        groupEn: 'Deck',
        titleZh: '展开/切换：设计谱系与基线回退',
        titleEn: 'Open Design Tree deck',
        run: () => useLayoutStore.getState().setDeckOpen(true, 'tree'),
      },
      {
        id: 'deck.python',
        groupZh: '工程',
        groupEn: 'Deck',
        titleZh: '开关 Python API 控制台',
        titleEn: 'Toggle Python Console',
        shortcut: 'Ctrl+`',
        run: () => {
          const s = useLayoutStore.getState()
          s.setDeckOpen(!(s.deckOpen && s.activeDeckTab === 'python'), 'python')
        },
      },
      {
        id: 'history.undo',
        groupZh: '编辑',
        groupEn: 'Edit',
        titleZh: '撤销上一步参数或结构修改',
        titleEn: 'Undo last parameter or structural edit',
        shortcut: 'Ctrl+Z',
        run: () => void useHistoryStore.getState().performUndo(),
      },
      {
        id: 'history.redo',
        groupZh: '编辑',
        groupEn: 'Edit',
        titleZh: '重做上一步参数或结构修改',
        titleEn: 'Redo last parameter or structural edit',
        shortcut: 'Ctrl+Shift+Z',
        run: () => void useHistoryStore.getState().performRedo(),
      },
      {
        id: 'history.checkpoint',
        groupZh: '编辑',
        groupEn: 'Edit',
        titleZh: '保存当前模型为历史检查点',
        titleEn: 'Save current model as history checkpoint',
        run: () => void useHistoryStore.getState().captureCheckpoint('manual', 'Manual Checkpoint'),
      },
      {
        id: 'results.exportCsv',
        groupZh: '分析与导出',
        groupEn: 'Analysis & Export',
        titleZh: '导出最新原生 ResultsMgr 结果为 CSV (WriteResultsCSVFile)',
        titleEn: 'Export latest native ResultsMgr dataset as CSV',
        run: () => {
          void (async () => {
            try {
              const list = await listNativeResults()
              if (!list.length) {
                showBundleNotice(zh ? '当前无原生 ResultsMgr 结果可导出' : 'No native ResultsMgr results to export yet', 4000)
                return
              }
              const res = await exportNativeResultCsv(list[0], false)
              showBundleNotice(
                zh
                  ? `已导出原生结果 ${res.filename} (${res.bytes.toLocaleString()} B)`
                  : `Exported native CSV ${res.filename} (${res.bytes.toLocaleString()} B)`,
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
        groupZh: '建模',
        groupEn: 'Modeling',
        titleZh: '打开构型起点库与原生 .vsppart 部件库',
        titleEn: 'Open Starter Library & .vsppart Components',
        run: () => useLayoutStore.getState().setStarterLibraryOpen(true),
      },
      {
        id: 'export.cad',
        groupZh: '工程',
        groupEn: 'Export',
        titleZh: '导出 CAD / 工程文件 (STEP / IGES / STL / DegenGeom)',
        titleEn: 'Export CAD (STEP / IGES / STL / DegenGeom)',
        run: () => useLayoutStore.getState().setCadExportOpen(true),
      },
      {
        id: 'bundle.export',
        groupZh: '项目',
        groupEn: 'Project',
        titleZh: '导出完整项目包 / 工作区备份 (.zip)',
        titleEn: 'Export Project Bundle / Workspace Backup (.zip)',
        run: () => handleExportBundle(),
      },
      {
        id: 'bundle.import',
        groupZh: '项目',
        groupEn: 'Project',
        titleZh: '导入项目包 (.zip)',
        titleEn: 'Import Project Bundle (.zip)',
        run: () => handleImportBundleTrigger(),
      },
      {
        id: 'shortcuts.open',
        groupZh: '设置',
        groupEn: 'Settings',
        titleZh: '快捷键速查与方案切换 (Studio / OpenVSP / Blender)',
        titleEn: 'Keyboard Shortcuts & Keymap Scheme (Studio / OpenVSP / Blender)',
        shortcut: '?',
        run: () => useLayoutStore.getState().setShortcutsOpen(true),
      },
      {
        id: 'settings.open',
        groupZh: '设置',
        groupEn: 'Settings',
        titleZh: '打开工作台偏好、模型与权限设置',
        titleEn: 'Open Studio Preferences & Agent Settings',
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
        zh,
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
      zh,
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
