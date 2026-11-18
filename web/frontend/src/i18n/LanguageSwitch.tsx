import { useEffect, useRef, useState } from 'react'
import { useLocale } from './index'

/** A single, persistent language menu; no flags (language is not a country). */
export function LanguageSwitch() {
  const { locale, setLocale } = useLocale()
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { setOpen(false); root.current?.querySelector('button')?.focus() } }
    window.addEventListener('pointerdown', outside)
    window.addEventListener('keydown', key)
    return () => { window.removeEventListener('pointerdown', outside); window.removeEventListener('keydown', key) }
  }, [open])
  return <div className="language-menu" ref={root}>
    <button className="chrome-button language-trigger" aria-label={locale === 'zh' ? '切换语言' : 'Change language'} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true"><path d="M3 5h12M9 2v3M5 5c1 5 4 8 9 10M13 5c-1 5-4 8-10 11M14 21l4-10 4 10m-6-4h4" /></svg>
      <span>{locale === 'zh' ? '中文' : 'EN'}</span><span aria-hidden="true">⌄</span>
    </button>
    {open && <div className="chrome-menu" role="menu" aria-label="Language / 语言">
      {(['zh', 'en'] as const).map((value) => <button key={value} role="menuitemradio" aria-checked={locale === value} lang={value === 'zh' ? 'zh-CN' : 'en'} onClick={() => { setLocale(value); setOpen(false) }}><span>{value === 'zh' ? '中文（简体）' : 'English'}</span><span>{locale === value ? '✓' : ''}</span></button>)}
    </div>}
  </div>
}
