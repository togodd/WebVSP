/**
 * Auto-growing AI Composer with integrated Stop/Send button & IME-safe Esc interrupt.
 * - Default height 44px (~2 lines), smoothly grows up to 168px (~7 lines) before scrolling.
 * - Observes width resizes (wing splitter drags) to keep height accurate.
 * - Stopping NEVER clears the user's draft text; blocks Enter while stopping to prevent 409.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useLocale } from '../../i18n'
import { useTransform } from '../../viewport/transform'
import { PinParamPicker } from './PinParamPicker'

const MIN_TEXTAREA_PX = 44
const MAX_TEXTAREA_PX = 168

function hasBlockingOverlay(): boolean {
  if (useTransform.getState().mode) return true
  return Boolean(
    document.querySelector(
      '.modal-backdrop, .studio-modal-backdrop, .cmd-backdrop, .ds-popover, [data-geom-menu]',
    ),
  )
}

export function Composer() {
  const zh = useLocale((s) => s.locale === 'zh')
  const runActive = useAgentStore((s) => s.runActive)
  const stopping = useAgentStore((s) => s.stopping)
  const attachments = useAgentStore((s) => s.attachments)
  const sendTurn = useAgentStore((s) => s.sendTurn)
  const stopRun = useAgentStore((s) => s.stopRun)
  const attachFile = useAgentStore((s) => s.attachFile)
  const removeAttachment = useAgentStore((s) => s.removeAttachment)

  const [text, setText] = useState('')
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

  const submit = async () => {
    if (!text.trim() || runActive || stopping) return
    const payload = text
    setText('')
    await sendTurn(payload)
  }

  return (
    <div className="composer">
      {attachments.length > 0 && (
        <div className="composer-attachments">
          {attachments.map((att) => (
            <span key={att.attachment_id} className="composer-att">
              <span>{att.name}</span>
              <button
                type="button"
                aria-label={zh ? '移除附件' : 'Remove attachment'}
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
          onChange={(e) => setText(e.target.value)}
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
              if (!runActive && !stopping) void submit()
            }
          }}
          placeholder={
            runActive
              ? zh
                ? 'AI 正在执行中… 按 Esc 停止，或预先输入下一条追问'
                : 'AI is working… Press Esc to stop, or draft your next follow-up'
              : zh
                ? '输入气动目标、约束或构型调整要求… (Enter 发送，Shift+Enter 换行)'
                : 'Describe aero target, constraint, or geometry edit… (Enter to send)'
          }
          data-testid="copilot-input"
        />

        <div className="composer-bar">
          <div className="composer-tools">
            <button
              type="button"
              className="composer-tool-btn"
              title={zh ? '添加参考图或规范文档' : 'Attach image or spec'}
              aria-label={zh ? '添加附件' : 'Attach file'}
              onClick={() => fileRef.current?.click()}
            >
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
                <path d="M8 3.2v9.6M3.2 8h9.6" />
              </svg>
            </button>
            <PinParamPicker />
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
                    ? zh
                      ? '正在安全中止…'
                      : 'Stopping safely…'
                    : zh
                      ? '停止生成与当前求解 (Esc)'
                      : 'Stop generation & active solve (Esc)'
                }
                aria-label={stopping ? (zh ? '停止中' : 'Stopping') : zh ? '停止' : 'Stop'}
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
                disabled={!text.trim()}
                onClick={() => void submit()}
                title={zh ? '发送 (Enter)' : 'Send (Enter)'}
                aria-label={zh ? '发送' : 'Send'}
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
