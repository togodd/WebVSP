import { useContext } from 'react'
import { ChildRenderer, type ChildProps } from './childRendererContext'

/** Container widgets recurse through the render callback supplied by the root. */
export function RecursiveChildren(props: ChildProps) {
  const render = useContext(ChildRenderer)
  return <>{render(props)}</>
}
