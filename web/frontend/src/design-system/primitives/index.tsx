import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type PointerEvent,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'

export type ButtonVariant =
  | 'default'
  | 'ghost'
  | 'primary'
  | 'accent'
  | 'subtle'
  | 'soft-ai'
  | 'soft-warn'
  | 'soft-danger'
  | 'icon'

export function Button({
  variant = 'default',
  size = 'md',
  iconOnly = false,
  className = '',
  type = 'button',
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: 'xs' | 'sm' | 'md'
  iconOnly?: boolean
}) {
  const mappedVariant =
    variant === 'accent'
      ? 'soft-ai'
      : variant === 'subtle'
        ? 'default'
        : variant
  const cls = [
    'ds-btn',
    mappedVariant !== 'default' ? mappedVariant : '',
    size === 'xs' || size === 'sm' ? 'sm' : '',
    iconOnly ? 'icon' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ')
  return <button type={type} className={cls} {...rest} />
}

export type PillTone = 'neutral' | 'ok' | 'warn' | 'err' | 'ai' | 'success' | 'warning' | 'danger' | 'accent'

function normalizeTone(tone: PillTone): string {
  if (tone === 'success' || tone === 'ok') return 'ok'
  if (tone === 'warning' || tone === 'warn') return 'warn'
  if (tone === 'danger' || tone === 'err') return 'err'
  if (tone === 'accent' || tone === 'ai') return 'ai'
  return ''
}

export function StatusPill({
  tone = 'neutral',
  pulse = false,
  onClick,
  title,
  testId,
  children,
}: {
  tone?: PillTone
  pulse?: boolean
  onClick?: () => void
  title?: string
  testId?: string
  children: ReactNode
}) {
  const mapped = normalizeTone(tone)
  const cls = `ds-pill${mapped ? ` ${mapped}` : ''}`
  if (onClick) {
    return (
      <button type="button" className={cls} onClick={onClick} title={title} data-testid={testId}>
        <span className={`ds-pill-dot${pulse ? ' pulse' : ''}`} aria-hidden="true" />
        <span>{children}</span>
      </button>
    )
  }
  return (
    <span className={cls} title={title} data-testid={testId}>
      <span className={`ds-pill-dot${pulse ? ' pulse' : ''}`} aria-hidden="true" />
      <span>{children}</span>
    </span>
  )
}

export function Segmented<T extends string>({
  items,
  options,
  value,
  onChange,
  ariaLabel,
  className = '',
}: {
  items?: ReadonlyArray<{ id: T; label: string; badgeDot?: boolean; testId?: string }>
  options?: ReadonlyArray<{ value: T; label: string; badgeDot?: boolean; testId?: string }>
  value: T
  onChange: (value: T) => void
  ariaLabel: string
  className?: string
}) {
  const list =
    items ??
    (options ?? []).map((o) => ({
      id: o.value,
      label: o.label,
      badgeDot: o.badgeDot,
      testId: o.testId,
    }))
  return (
    <div className={`ds-seg${className ? ` ${className}` : ''}`} role="tablist" aria-label={ariaLabel}>
      {list.map((item) => (
        <button
          key={item.id}
          type="button"
          role="tab"
          aria-selected={value === item.id}
          data-testid={item.testId}
          onClick={() => onChange(item.id)}
        >
          {item.label}
          {item.badgeDot && <i className="studio-tab-dot" aria-hidden="true" />}
        </button>
      ))}
    </div>
  )
}

type RegisterNestedNode = (el: HTMLElement, add: boolean) => void
const PopoverNestContext = createContext<RegisterNestedNode | null>(null)

export function Popover({
  open,
  onClose,
  onOpenChange,
  trigger,
  align = 'right',
  side = 'auto',
  style,
  children,
}: {
  open: boolean
  onClose?: () => void
  onOpenChange?: (open: boolean) => void
  trigger?: ReactNode
  align?: 'left' | 'right'
  side?: 'auto' | 'bottom' | 'top'
  style?: React.CSSProperties
  children: ReactNode
}) {
  const triggerRef = useRef<HTMLDivElement>(null)
  const popoverRef = useRef<HTMLDivElement>(null)
  const nestedNodesRef = useRef<Set<HTMLElement>>(new Set())
  const parentRegister = useContext(PopoverNestContext)
  const [coords, setCoords] = useState<{ left: number; top: number; ready: boolean }>({
    left: -9999,
    top: -9999,
    ready: false,
  })
  const [prevOpen, setPrevOpen] = useState(open)
  if (open !== prevOpen) {
    setPrevOpen(open)
    if (!open && coords.ready) {
      setCoords({ left: -9999, top: -9999, ready: false })
    }
  }

  const closeRef = useRef(() => {})
  useEffect(() => {
    closeRef.current = () => {
      onClose?.()
      onOpenChange?.(false)
    }
  })

  const registerNested = useCallback<RegisterNestedNode>(
    (el, add) => {
      if (add) nestedNodesRef.current.add(el)
      else nestedNodesRef.current.delete(el)
      parentRegister?.(el, add)
    },
    [parentRegister],
  )

  useEffect(() => {
    if (!open) return
    const el = popoverRef.current
    if (!el || !parentRegister) return
    parentRegister(el, true)
    return () => {
      parentRegister(el, false)
    }
  }, [open, parentRegister])

  const place = useCallback(() => {
    const anchor = triggerRef.current
    const pop = popoverRef.current
    if (!anchor || !pop) return
    const margin = 8
    const gap = 4
    const vw = window.innerWidth
    const vh = window.innerHeight
    const rect = anchor.getBoundingClientRect()
    const popRect = pop.getBoundingClientRect()
    const popW = popRect.width || 184
    const popH = popRect.height || 40

    let left = align === 'left' ? rect.left : rect.right - popW
    left = Math.max(margin, Math.min(left, vw - popW - margin))

    const spaceBelow = vh - rect.bottom - margin - gap
    const spaceAbove = rect.top - margin - gap
    const openAbove =
      side === 'top' ||
      (side === 'auto' && spaceBelow < popH && spaceAbove > spaceBelow)

    let top = openAbove ? rect.top - gap - popH : rect.bottom + gap
    top = Math.max(margin, Math.min(top, vh - popH - margin))

    setCoords((prev) =>
      prev.ready && Math.abs(prev.left - left) < 0.5 && Math.abs(prev.top - top) < 0.5
        ? prev
        : { left: Math.round(left), top: Math.round(top), ready: true },
    )
  }, [align, side])

  useLayoutEffect(() => {
    if (!open) return
    place()
    const pop = popoverRef.current
    const ro = typeof ResizeObserver !== 'undefined' && pop ? new ResizeObserver(() => place()) : null
    if (ro && pop) ro.observe(pop)
    window.addEventListener('scroll', place, true)
    window.addEventListener('resize', place)
    return () => {
      ro?.disconnect()
      window.removeEventListener('scroll', place, true)
      window.removeEventListener('resize', place)
    }
  }, [open, place])

  useEffect(() => {
    if (!open) return
    const onDown = (e: Event) => {
      const target = e.target as Node | null
      if (!target) return
      if (triggerRef.current?.contains(target)) return
      if (popoverRef.current?.contains(target)) return
      for (const child of nestedNodesRef.current) {
        if (child.contains(target)) return
      }
      closeRef.current()
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        closeRef.current()
      }
    }
    window.addEventListener('pointerdown', onDown, true)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('pointerdown', onDown, true)
      window.removeEventListener('keydown', onKey)
    }
  }, [open])

  const portalContent =
    open && typeof document !== 'undefined'
      ? createPortal(
          <PopoverNestContext.Provider value={registerNested}>
            <div
              ref={popoverRef}
              className="ds-popover"
              style={{
                left: coords.left,
                top: coords.top,
                visibility: coords.ready ? 'visible' : 'hidden',
                ...style,
              }}
              onPointerDown={(e) => e.stopPropagation()}
            >
              {children}
            </div>
          </PopoverNestContext.Provider>,
          document.body,
        )
      : null

  if (trigger) {
    return (
      <div
        ref={triggerRef}
        className="ds-popover-anchor"
        style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}
      >
        <span className="ds-popover-trigger" style={{ display: 'inline-flex' }} onClick={() => onOpenChange?.(!open)}>
          {trigger}
        </span>
        {portalContent}
      </div>
    )
  }

  return (
    <div ref={triggerRef} style={{ position: 'relative', display: 'inline-flex' }}>
      {portalContent}
    </div>
  )
}

export function DragResizer({
  orientation,
  onDelta,
  onReset,
  ariaLabel,
  className = '',
}: {
  orientation: 'vertical' | 'horizontal'
  onDelta: (deltaPx: number) => void
  onReset?: () => void
  ariaLabel: string
  className?: string
}) {
  const [dragging, setDragging] = useState(false)
  const last = useRef<number | null>(null)

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    last.current = orientation === 'vertical' ? e.clientX : e.clientY
    setDragging(true)
  }

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (last.current === null) return
    const cur = orientation === 'vertical' ? e.clientX : e.clientY
    const delta = cur - last.current
    last.current = cur
    if (delta !== 0) onDelta(delta)
  }

  const end = () => {
    last.current = null
    setDragging(false)
  }

  return (
    <div
      role="separator"
      aria-orientation={orientation}
      aria-label={ariaLabel}
      tabIndex={0}
      className={`${orientation === 'vertical' ? 'ds-resizer-v' : 'ds-resizer-h'}${dragging ? ' dragging' : ''}${className ? ` ${className}` : ''}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={end}
      onLostPointerCapture={end}
      onDoubleClick={onReset}
    />
  )
}
