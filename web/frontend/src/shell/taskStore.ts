/**
 * Unified Long-Task Progress & Cancellation Store (E2):
 * Tracks active long-running operations across native VSPAERO runs, CAD exports,
 * and Project Bundle export/import so StudioTopbar can surface elapsed time,
 * progress detail, and one-click cancellation consistently.
 */
import { create } from 'zustand'

export interface ActiveTask {
  id: string
  kind: 'vspaero' | 'cad_export' | 'bundle' | 'other'
  label: string
  detail?: string
  startedAt: number
  cancel?: () => void
}

interface TaskStoreState {
  tasks: ActiveTask[]
  startTask: (task: Omit<ActiveTask, 'startedAt'> & { startedAt?: number }) => void
  updateTask: (id: string, patch: Partial<Pick<ActiveTask, 'label' | 'detail'>>) => void
  finishTask: (id: string) => void
  cancelTask: (id: string) => void
}

export const useTaskStore = create<TaskStoreState>((set, get) => ({
  tasks: [],

  startTask: (task) =>
    set((s) => ({
      tasks: [
        ...s.tasks.filter((t) => t.id !== task.id),
        { ...task, startedAt: task.startedAt ?? Date.now() },
      ],
    })),

  updateTask: (id, patch) =>
    set((s) => ({
      tasks: s.tasks.map((t) => (t.id === id ? { ...t, ...patch } : t)),
    })),

  finishTask: (id) =>
    set((s) => ({
      tasks: s.tasks.filter((t) => t.id !== id),
    })),

  cancelTask: (id) => {
    const found = get().tasks.find((t) => t.id === id)
    if (found?.cancel) {
      try {
        found.cancel()
      } catch {
        /* best effort */
      }
    }
    set((s) => ({ tasks: s.tasks.filter((t) => t.id !== id) }))
  },
}))
