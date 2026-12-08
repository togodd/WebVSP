import { createContext, type ReactNode } from 'react'

export interface ChildProps {
  win: number
  parent: number
  px: number
  py: number
}

export type ChildRenderFn = (props: ChildProps) => ReactNode

export const ChildRenderer = createContext<ChildRenderFn>(() => null)
