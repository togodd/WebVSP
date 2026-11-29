import { createContext, useContext, type ComponentType } from 'react'

export interface ChildProps { win: number; parent: number; px: number; py: number }
export const ChildRenderer = createContext<ComponentType<ChildProps>>(() => null)

/** Container widgets recurse through the renderer supplied by the root. */
export function RecursiveChildren(props: ChildProps) {
  const Renderer = useContext(ChildRenderer)
  return <Renderer {...props} />
}
