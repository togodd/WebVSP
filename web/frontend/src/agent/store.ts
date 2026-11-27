/** Shared agent session state: the project, its provider and the page bridge. */
import { create } from 'zustand'
import { agentApi, type ModelInfo, type ProjectState, type Concept, type Task } from './api'

const PROJECT_KEY = 'webvsp.agent.project'
const DRAWER_KEY = 'webvsp.agent.drawer'

function stored(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}

interface AgentState {
  open: boolean
  connected: boolean
  hostConnected: boolean
  model: ModelInfo | null
  projectId: string | null
  project: ProjectState | null
  busy: boolean
  error: string
  toggle: () => void
  setHostConnected: (up: boolean) => void
  connect: () => Promise<void>
  refresh: () => Promise<void>
  analyze: (text: string, apply: boolean) => Promise<void>
  startDesign: () => Promise<void>
  decide: (concept: Concept) => Promise<void>
}

let connecting: Promise<void> | null = null

export const useAgent = create<AgentState>((set, get) => ({
  open: stored(DRAWER_KEY) === '1',
  connected: false,
  hostConnected: false,
  model: null,
  projectId: stored(PROJECT_KEY),
  project: null,
  busy: false,
  error: '',

  toggle: () => {
    const open = !get().open
    try { localStorage.setItem(DRAWER_KEY, open ? '1' : '0') } catch { /* ignore */ }
    set({ open })
    if (open && !get().connected) void get().connect()
  },

  setHostConnected: (up) => set({ hostConnected: up }),

  connect: () => {
    // StrictMode and the dock effect can ask twice before the first request ends;
    // share one in-flight connect so the page does not create two projects.
    if (connecting) return connecting
    connecting = (async () => {
      try {
        await agentApi.health()
        let projectId = get().projectId
        if (!projectId) {
          const project = await agentApi.createProject('未命名飞机设计')
          projectId = project.id
          localStorage.setItem(PROJECT_KEY, projectId)
        }
        const model = await agentApi.model().catch(() => null)
        set({ connected: true, projectId, model })
        await get().refresh()
      } catch (error) {
        set({ connected: false, error: error instanceof Error ? error.message : String(error) })
      } finally {
        connecting = null
      }
    })()
    return connecting
  },

  refresh: async () => {
    const projectId = get().projectId
    if (!projectId) return
    try {
      set({ project: await agentApi.getProject(projectId) })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    }
  },

  analyze: async (text, apply) => {
    const projectId = get().projectId
    if (!projectId) return
    set({ busy: true, error: '' })
    try {
      await agentApi.analyze(projectId, text, apply)
      await get().refresh()
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  startDesign: async () => {
    const projectId = get().projectId
    if (!projectId) return
    set({ busy: true, error: '' })
    try {
      const task: Task = await agentApi.startDesign(projectId)
      const poll = async () => {
        const state = await agentApi.getTask(task.id)
        await get().refresh()
        if (!['succeeded', 'failed', 'paused'].includes(state.task.status)) {
          setTimeout(() => void poll(), 1500)
        }
      }
      void poll()
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },

  decide: async (concept) => {
    const project = get().project
    if (!project?.pending_approval) return
    set({ busy: true, error: '' })
    try {
      await agentApi.decide(project.pending_approval.id, 'approved', concept.id)
      await get().refresh()
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    } finally {
      set({ busy: false })
    }
  },
}))
