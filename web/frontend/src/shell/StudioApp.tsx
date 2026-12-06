/**
 * StudioApp — Root composition layer for WebVSP Studio v4.1.
 * Owns runtime lifecycle wiring (WASM engine events, autosave, Agent bridge,
 * relay preview diff, ledger refresh, and declarative registry registration)
 * and injects all feature slots into <StudioShell /> via dependency inversion.
 */
import { useEffect, useMemo } from 'react'
import { startAgentBridge } from '../agent/bridge'
import { useCandidateApply } from '../agent/candidateApply'
import { useCandidateView } from '../agent/candidateView'
import { useAgent } from '../agent/store'
import { startAutosave } from '../api/autosave'
import { connectEvents } from '../api/client'
import type { ServerEvent } from '../api/types'
import { useConsole } from '../console/consoleStore'
import { useAgentStore } from '../domain/agent/agentStore'
import { useLedgerStore } from '../domain/ledger/ledgerStore'
import { selectStudioState } from '../domain/projection/selectStudioState'
import { useRelayStore } from '../domain/relay/relayStore'
import { PythonDeckPane } from '../features/console/PythonDeckPane'
import { CopilotPanel } from '../features/copilot/CopilotPanel'
import { BottomEngineeringDeck } from '../features/engineering-deck/BottomEngineeringDeck'
import { ConstraintsPolarPane } from '../features/engineering-deck/ConstraintsPolarPane'
import { DesignTreePane } from '../features/engineering-deck/DesignTreePane'
import { EnvelopesModesPane } from '../features/engineering-deck/EnvelopesModesPane'
import { FltkInspectorHost } from '../features/inspector/FltkInspectorHost'
import { OutlinerPanel } from '../features/outliner/OutlinerPanel'
import { StudioViewport } from '../features/viewport/StudioViewport'
import { SettingsModal } from '../features/workspace-menu/SettingsModal'
import { WorkspaceMenu } from '../features/workspace-menu/WorkspaceMenu'
import { useLocale, useLocaleLang } from '../i18n'
import { useBlenderKeys } from '../mirror/blenderKeys'
import { useMirror } from '../mirror/store'
import type { MDialog, MirrorMsg, MWidget, MWindow } from '../mirror/types'
import { useStore } from '../store'
import { useLayoutStore } from './layoutStore'
import { registerCommands, registerDeckPanel } from './registry'
import { StudioShell } from './StudioShell'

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
  id: 'tree',
  titleZh: '设计谱系',
  titleEn: 'Design Tree',
  order: 3,
  component: DesignTreePane,
})
registerDeckPanel({
  id: 'python',
  titleZh: 'Python',
  titleEn: 'Python',
  order: 4,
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

  // 4. Load threads & engineering ledger when Agent backend is connected
  useEffect(() => {
    if (!agentConnected || !projectId) return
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
        id: 'settings.open',
        groupZh: '设置',
        groupEn: 'Settings',
        titleZh: '打开模型、推理与安全权限设置',
        titleEn: 'Open Studio & Agent Settings',
        run: () => useLayoutStore.getState().setSettingsOpen(true),
      },
    ])

    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === '`') {
        e.preventDefault()
        const s = useLayoutStore.getState()
        s.setDeckOpen(!(s.deckOpen && s.activeDeckTab === 'python'), 'python')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      unregister()
      window.removeEventListener('keydown', onKey)
    }
  }, [])

  // 8. Partition OpenVSP mirror windows into docked vs floating (GeomBrowser stays headless in useMirror)
  const { editorWin, floatingWins, mainWin } = useMemo(() => {
    const all = Object.values(windows).sort((a, b) => a.id - b.id)
    return {
      editorWin: all.find((w) => isDocked(w) && w.role !== 'browser' && !w.closing),
      floatingWins: all.filter((w) => w.role !== 'main' && !isDocked(w)),
      mainWin: all.find((w) => w.role === 'main'),
    }
  }, [windows])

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
    <StudioShell
      snapshot={snapshot}
      floatingWindows={floatingWins}
      mainWindow={mainWin}
      overflowMenu={<WorkspaceMenu />}
      outliner={<OutlinerPanel />}
      viewport={<StudioViewport snapshot={snapshot} />}
      deck={<BottomEngineeringDeck snapshot={snapshot} />}
      copilot={<CopilotPanel snapshot={snapshot} />}
      inspector={<FltkInspectorHost editor={editorWin} />}
      settingsModal={<SettingsModal />}
    />
  )
}
