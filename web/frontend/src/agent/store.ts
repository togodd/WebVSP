/** Agent session state: one project, its requirements analysis and its tasks. */
import { create } from 'zustand'
import { agentApi, type AgentTurn, type Analysis, type Concept, type Diagnosis, type Memory, type ModelInfo, type ProgressLedger, type ProjectState, type ScriptRun, type Task, type TaskLedger } from './api'

const PROJECT_KEY = 'webvsp.agent.project'
const DRAWER_KEY = 'webvsp.agent.drawer'

function storedProject(): string | null {
  try { return localStorage.getItem(PROJECT_KEY) } catch { return null }
}

function storedDrawer(): boolean {
  try { return localStorage.getItem(DRAWER_KEY) === '1' } catch { return false }
}

type AgentMode = 'ask' | 'design' | 'script'

interface AgentState {
  open: boolean
  mode: AgentMode
  turn: AgentTurn | null
  progress: ProgressLedger | null
  planLedger: TaskLedger | null
  diagnosis: Diagnosis | null
  report: { artifact_id: string; summary_source: string; summary: string; pdf_artifact_id: string | null } | null
  bundle: { artifact_id: string; size_bytes: number; files: number } | null
  memory: Memory | null
  script: ScriptRun | null
  scriptDraft: string
  connected: boolean
  hostConnected: boolean
  model: ModelInfo | null
  busy: boolean
  error: string
  projectId: string | null
  project: ProjectState | null
  analysis: Analysis | null
  draft: string
  task: Task | null
  toggle: () => void
  setDraft: (text: string) => void
  setMode: (mode: AgentMode) => void
  ask: (text: string) => Promise<void>
  approvePlan: () => Promise<void>
  loadProgress: () => Promise<void>
  loadPlan: () => Promise<void>
  diagnose: () => Promise<void>
  generateReport: () => Promise<void>
  exportPackage: () => Promise<void>
  loadMemory: () => Promise<void>
  runScript: (code: string, approved?: boolean) => Promise<void>
  setScriptDraft: (code: string) => void
  connect: () => Promise<void>
  setHostConnected: (up: boolean) => void
  analyze: (apply?: boolean) => Promise<void>
  startDesign: () => Promise<void>
  refresh: () => Promise<void>
  decide: (concept: Concept) => Promise<void>
  pollTask: (taskId: string) => Promise<void>
}

let poller: ReturnType<typeof setTimeout> | undefined

export const useAgent = create<AgentState>((set, get) => ({
  open: storedDrawer(),
  mode: 'ask',
  turn: null,
  progress: null,
  planLedger: null,
  diagnosis: null,
  report: null,
  bundle: null,
  memory: null,
  script: null,
  scriptDraft: '',
  connected: false,
  hostConnected: false,
  model: null,
  busy: false,
  error: '',
  projectId: storedProject(),
  project: null,
  analysis: null,
  draft: '',
  task: null,

  toggle: () => {
    const open = !get().open
    try { localStorage.setItem(DRAWER_KEY, open ? '1' : '0') } catch { /* ignore */ }
    set({ open })
    if (open && !get().connected) void get().connect()
  },

  setDraft: (draft) => set({ draft }),

  setMode: (mode) => set({ mode }),

  setScriptDraft: (scriptDraft) => set({ scriptDraft }),

  ask: async (text) => {
    const { projectId } = get()
    if (!projectId || !text.trim()) return
    set({ busy: true, error: '', turn: null })
    try {
      const turn = await agentApi.turn(projectId, text)
      set({ turn })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  approvePlan: async () => {
    const { projectId, turn } = get()
    if (!projectId || !turn?.plan) return
    set({ busy: true, error: '' })
    try {
      await agentApi.approvePlan(projectId, turn.plan.ledger_id)
      await get().refresh()
      await get().loadPlan()
      await get().loadProgress()
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  loadProgress: async () => {
    const { projectId } = get()
    if (!projectId) return
    try {
      set({ progress: await agentApi.progress(projectId) })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    }
  },

  loadPlan: async () => {
    const { projectId } = get()
    if (!projectId) return
    try {
      set({ planLedger: await agentApi.plan(projectId) })
    } catch {
      set({ planLedger: null })
    }
  },

  diagnose: async () => {
    const { projectId } = get()
    if (!projectId) return
    set({ busy: true, error: '' })
    try {
      set({ diagnosis: await agentApi.diagnose(projectId, Boolean(get().model?.configured)) })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  generateReport: async () => {
    const { projectId } = get()
    if (!projectId) return
    set({ busy: true, error: '' })
    try {
      set({ report: await agentApi.report(projectId, Boolean(get().model?.configured)) })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  exportPackage: async () => {
    const { projectId } = get()
    if (!projectId) return
    set({ busy: true, error: '' })
    try {
      set({ bundle: await agentApi.designPackage(projectId) })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  loadMemory: async () => {
    const { projectId } = get()
    if (!projectId) return
    try {
      set({ memory: await agentApi.memory(projectId) })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    }
  },

  runScript: async (code, approved = false) => {
    const { projectId } = get()
    if (!projectId || !code.trim()) return
    set({ busy: true, error: '', script: null })
    try {
      const script = await agentApi.script(projectId, code, approved)
      set({ script })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  connect: async () => {
    set({ busy: true, error: '' })
    try {
      await agentApi.health()
      let projectId = get().projectId
      if (!projectId) {
        const project = await agentApi.createProject('未命名飞机设计')
        projectId = project.id
        try { localStorage.setItem(PROJECT_KEY, projectId) } catch { /* ignore */ }
      }
      const model = await agentApi.model().catch(() => null)
      set({ connected: true, projectId, model })
      await get().refresh()
    } catch (error) {
      set({ connected: false, error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  setHostConnected: (up) => set({ hostConnected: up }),

  analyze: async (apply = false) => {
    const { projectId, draft } = get()
    if (!projectId || !draft.trim()) return
    set({ busy: true, error: '' })
    try {
      const analysis = await agentApi.analyze(projectId, draft, apply)
      set({ analysis })
      if (analysis.applied) await get().refresh()
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  startDesign: async () => {
    const { projectId } = get()
    if (!projectId) return
    set({ busy: true, error: '' })
    try {
      const task = await agentApi.startDesign(projectId)
      set({ task })
      void get().pollTask(task.id)
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  refresh: async () => {
    const { projectId } = get()
    if (!projectId) return
    try {
      const project = await agentApi.getProject(projectId)
      set({ project })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    }
  },

  decide: async (concept) => {
    const approval = get().project?.pending_approval
    if (!approval) return
    set({ busy: true, error: '' })
    try {
      await agentApi.decide(approval.id, 'approved', concept.id)
      await get().refresh()
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  pollTask: async (taskId) => {
    if (poller) clearTimeout(poller)
    const tick = async () => {
      try {
        const { task } = await agentApi.getTask(taskId)
        set({ task })
        await get().refresh()
        if (task.status === 'queued' || task.status === 'running') {
          poller = setTimeout(tick, 700)
        }
      } catch (error) {
        set({ error: error instanceof Error ? error.message : String(error) })
      }
    }
    await tick()
  },
}))
