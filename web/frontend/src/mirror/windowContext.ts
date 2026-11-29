import { createContext } from 'react'

/** Window being rendered: its id, and a function mapping client coords to FLTK window coords. */
export interface WinCtx {
  win: number
  geomBrowser?: { tree: number; middle: number; left: number; right: number; width: number; offsetX: number }
  toWin: (clientX: number, clientY: number) => [number, number]
}

export const WindowContext = createContext<WinCtx>({ win: 0, toWin: () => [0, 0] })
