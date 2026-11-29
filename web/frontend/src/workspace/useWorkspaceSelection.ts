import { useEffect, useRef, useState } from 'react'
import type { WorkspaceFile } from '../api/workspaceFiles'

export function useWorkspaceSelection(shown: WorkspaceFile[]) {
  const [selected, setSelected] = useState<ReadonlySet<string>>(() => new Set())
  const [focused, setFocused] = useState<string | null>(null)
  const anchor = useRef<string | null>(null)
  const rowEls = useRef(new Map<string, HTMLDivElement>())
  const listRef = useRef<HTMLDivElement>(null)
  // Drop selections of files that are gone (deleted here or by a script).
  useEffect(() => {
    const present = new Set(shown.map((f) => f.path))
    setSelected((old) => {
      const next = new Set([...old].filter((path) => present.has(path)))
      return next.size === old.size ? old : next
    })
    setFocused((path) => (path && present.has(path) ? path : null))
  }, [shown])

  const focusRow = (path: string) => {
    rowEls.current.get(path)?.focus()
    rowEls.current.get(path)?.scrollIntoView({ block: 'nearest' })
  }
  /** Apply one click's selection rule and remember where a Shift range starts. */
  const pick = (file: WorkspaceFile, change: { shift?: boolean; toggle?: boolean }) => {
    const index = shown.findIndex((f) => f.path === file.path)
    if (change.shift && anchor.current) {
      const from = shown.findIndex((f) => f.path === anchor.current)
      if (from >= 0) {
        const [lo, hi] = from <= index ? [from, index] : [index, from]
        setSelected(new Set(shown.slice(lo, hi + 1).map((f) => f.path)))
        setFocused(file.path)
        return
      }
    }
    if (change.toggle) {
      const next = new Set(selected)
      if (next.has(file.path)) next.delete(file.path)
      else next.add(file.path)
      setSelected(next)
      anchor.current = file.path
    } else {
      setSelected(new Set([file.path]))
      anchor.current = file.path
    }
    setFocused(file.path)
  }
  const selectAll = () => {
    setSelected(new Set(shown.map((f) => f.path)))
    setFocused((path) => path ?? shown[0]?.path ?? null)
    anchor.current = shown[0]?.path ?? null
  }
  const move = (to: number, extend: boolean) => {
    const target = shown[Math.max(0, Math.min(shown.length - 1, to))]
    if (!target) return
    if (extend && anchor.current) {
      const from = shown.findIndex((f) => f.path === anchor.current)
      if (from >= 0) {
        const [lo, hi] = from <= to ? [from, to] : [to, from]
        setSelected(new Set(shown.slice(lo, hi + 1).map((f) => f.path)))
      }
    } else {
      setSelected(new Set([target.path]))
      anchor.current = target.path
    }
    setFocused(target.path)
    focusRow(target.path)
  }

  return {
    selected,
    setSelected,
    focused,
    setFocused,
    anchor,
    rowEls,
    listRef,
    focusRow,
    pick,
    selectAll,
    move,
  }
}
