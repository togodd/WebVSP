import { create } from 'zustand'

/** One-shot handoff from the viewport/selection UI into the Agent composer. */
export type AgentLaunch = { text: string; seq: number }

interface AgentLauncherState {
  pending: AgentLaunch | null
  launch: (text: string) => void
  consume: (seq: number) => void
}

let nextSeq = 0

export const useAgentLauncher = create<AgentLauncherState>((set) => ({
  pending: null,
  launch: (text) => set({ pending: { text, seq: ++nextSeq } }),
  consume: (seq) => set((state) => state.pending?.seq === seq ? { pending: null } : state),
}))
