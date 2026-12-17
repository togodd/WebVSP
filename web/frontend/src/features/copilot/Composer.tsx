/**
 * Auto-growing AI Composer with integrated Stop/Send button, offline guard & IME-safe Esc interrupt.
 * - Default height 44px (~2 lines), smoothly grows up to 168px (~7 lines) before scrolling.
 * - Observes width resizes (wing splitter drags) to keep height accurate.
 * - Offline UX: clearly indicates standalone CAD mode, disables Send/Attach, provides Reconnect,
 *   and NEVER loses the user's draft text if send fails or backend disconnects.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useAgent } from '../../agent/store'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useT } from '../../i18n'
import { useTransform } from '../../viewport/transformStore'
import { ComposerModelBar } from './ComposerModelBar'
import { PinParamPicker } from './PinParamPicker'

const MIN_TEXTAREA_PX = 44
const MAX_TEXTAREA_PX = 168

function hasBlockingOverlay(): boolean {
  if (useTransform.getState().mode) return true
  return Boolean(
    document.querySelector(
      '.modal-backdrop, .studio-modal-backdrop, .cmd-backdrop, .ds-popover, .copilot-lightbox-backdrop, [data-geom-menu], [data-box-select-active]',
    ),
  )
}

export function Composer() {
  const t = useT()
  const connected = useAgent((s) => s.connected)
  const connectAgent = useAgent((s) => s.connect)
  const runActive = useAgentStore((s) => s.runActive)
  const stopping = useAgentStore((s) => s.stopping)
  const modelSwitching = useAgentStore((s) => s.modelSwitching)
  const attachments = useAgentStore((s) => s.attachments)
  const sendTurn = useAgentStore((s) => s.sendTurn)
  const stopRun = useAgentStore((s) => s.stopRun)
  const attachFile = useAgentStore((s) => s.attachFile)
  const removeAttachment = useAgentStore((s) => s.removeAttachment)

  // Native tabs unmount the composer. Keep unsent text with its conversation.
  const thread = useAgentStore((s) => s.activeThreadId ?? '')
  const text = useAgentStore((s) => s.composerDrafts[thread] ?? '')
  const setDraft = useAgentStore((s) => s.setComposerDraft)
  const [submitting, setSubmitting] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const syncHeight = useCallback(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    const next = Math.max(MIN_TEXTAREA_PX, Math.min(el.scrollHeight, MAX_TEXTAREA_PX))
    el.style.height = `${next}px`
    el.style.overflowY = el.scrollHeight > MAX_TEXTAREA_PX ? 'auto' : 'hidden'
  }, [])

  useLayoutEffect(() => {
    syncHeight()
  }, [text, syncHeight])

  useEffect(() => {
    const el = textareaRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let lastW = el.clientWidth
    const ro = new ResizeObserver(() => {
      if (el.clientWidth !== lastW) {
        lastW = el.clientWidth
        syncHeight()
      }
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [syncHeight])

  // Global IME-safe Esc interrupt: stops active run even when focus is outside the composer textarea.
  useEffect(() => {
    if (!runActive || stopping) return
    const onGlobalKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      if (e.isComposing || e.keyCode === 229) return
      if (hasBlockingOverlay()) return
      e.preventDefault()
      e.stopPropagation()
      void stopRun('stop')
    }
    window.addEventListener('keydown', onGlobalKey)
    return () => window.removeEventListener('keydown', onGlobalKey)
  }, [runActive, stopping, stopRun])

  const submit = async () => {
    if (!connected || !text.trim() || runActive || stopping || submitting || modelSwitching) return
    const payload = text
    setSubmitting(true)
    try {
      const ok = await sendTurn(payload)
      // Preserve draft text whenever delivery fails, is rejected, or user started typing a follow-up!
      const state = useAgentStore.getState()
      const sentThread = thread || state.activeThreadId || ''
      if (ok && state.composerDrafts[sentThread] === payload) setDraft(sentThread, '')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="composer">
      {!connected && (
        <div
          className="composer-offline-banner"
          role="status"
          data-testid="composer-offline-banner"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            padding: '5px 8px',
            marginBottom: 6,
            borderRadius: 6,
            background: 'var(--warning-soft, rgba(245, 158, 11, 0.12))',
            border: '1px solid var(--warning-border, rgba(245, 158, 11, 0.3))',
            fontSize: 11,
            color: 'var(--text-secondary)',
          }}
        >
          <span>{t('studio.offlineBanner')}</span>
          <button
            type="button"
            data-testid="composer-reconnect-btn"
            onClick={() => void connectAgent()}
            style={{
              flexShrink: 0,
              padding: '2px 7px',
              borderRadius: 4,
              border: '1px solid var(--border-default)',
              background: 'var(--bg-surface)',
              color: 'var(--text-primary)',
              fontSize: 10.5,
              cursor: 'pointer',
            }}
          >
            {t('studio.reconnect')}
          </button>
        </div>
      )}

      {attachments.length > 0 && (
        <div className="composer-attachments">
          {attachments.map((att) => (
            <span key={att.attachment_id} className="composer-att">
              <span>{att.name}</span>
              <button
                type="button"
                aria-label={t('copilot.composer.removeAttachment')}
                onClick={() => removeAttachment(att.attachment_id)}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      )}

      <div className="composer-shell">
        <textarea
          ref={textareaRef}
          className="composer-textarea"
          rows={2}
          value={text}
          onChange={(e) => setDraft(thread, e.target.value)}
          onKeyDown={(e) => {
            const isComposing = e.nativeEvent.isComposing || e.keyCode === 229
            if (isComposing) return

            if (e.key === 'Escape' && runActive && !stopping && !hasBlockingOverlay()) {
              e.preventDefault()
              e.stopPropagation()
              void stopRun('stop')
              return
            }

            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              if (connected && !runActive && !stopping && !submitting && !modelSwitching) void submit()
            }
          }}
          placeholder={
            !connected
              ? t('copilot.composer.placeholderOffline')
              : runActive
                ? t('copilot.composer.placeholderRunning')
                : t('copilot.composer.placeholderIdle')
          }
          data-testid="copilot-input"
        />

        <div className="composer-bar">
          <div className="composer-tools">
            <button
              type="button"
              className="composer-tool-btn"
              disabled={!connected}
              title={t('copilot.composer.attachTitle')}
              aria-label={t('copilot.composer.attachAria')}
              onClick={() => fileRef.current?.click()}
            >
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
                <path d="M8 3.2v9.6M3.2 8h9.6" />
              </svg>
            </button>
            <PinParamPicker />
            <ComposerModelBar />
            <input
              ref={fileRef}
              type="file"
              hidden
              onChange={(e) => {
                const file = e.target.files?.[0]
                if (file) void attachFile(file)
                e.target.value = ''
              }}
            />
          </div>

          <div className="composer-right">
            {runActive ? (
              <button
                type="button"
                className={`composer-action-btn is-stop${stopping ? ' is-stopping' : ''}`}
                disabled={stopping}
                onClick={() => void stopRun('stop')}
                title={
                  stopping
                    ? t('copilot.composer.stoppingTitle')
                    : t('copilot.composer.stopTitle')
                }
                aria-label={stopping ? t('copilot.composer.stoppingAria') : t('copilot.composer.stopAria')}
                data-testid="copilot-stop-btn"
              >
                {stopping ? (
                  <span className="composer-spinner" aria-hidden="true" />
                ) : (
                  <span className="composer-stop-sq" aria-hidden="true" />
                )}
              </button>
            ) : (
              <button
                type="button"
                className="composer-action-btn is-send"
                disabled={!connected || !text.trim() || submitting || modelSwitching}
                onClick={() => void submit()}
                title={connected ? t('copilot.composer.sendTitle') : t('copilot.composer.offlineTitle')}
                aria-label={t('copilot.composer.sendAria')}
                data-testid="copilot-send-btn"
              >
                <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M8 12.5V3.5M4 7.2 8 3.2l4 4" />
                </svg>
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
