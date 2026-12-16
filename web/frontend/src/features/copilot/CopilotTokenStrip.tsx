/**
 * Compact Inline AI Token Telemetry & Context-Window Pill:
 * Lives inside the 36px Copilot session bar; clicking opens a clean popover
 * with token breakdown, cache rate, estimated USD cost, and recent step timings.
 */
import { useState } from 'react'
import { useAgent } from '../../agent/store'
import { Popover } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useT } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'

function fmtTok(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`
  return String(n)
}

export function CopilotTokenStrip() {
  const t = useT()
  const connected = useAgent((s) => s.connected)
  const telemetry = useAgentStore((s) => s.telemetry)
  const priceIn = useLayoutStore((s) => s.tokenPriceInputPerM)
  const priceOut = useLayoutStore((s) => s.tokenPriceOutputPerM)
  const [open, setOpen] = useState(false)

  if (!connected) return null

  const totalTokens = telemetry.promptTokens + telemetry.completionTokens
  const budget = Math.max(1000, telemetry.contextBudget || 131_072)
  // Never substitute cumulative promptTokens into current context-window fill.
  const usedCtx = Math.max(0, telemetry.lastPromptTokens)
  const pct = Math.min(100, Math.round((usedCtx / budget) * 100))
  const ctxTone = pct >= 90 ? 'is-danger' : pct >= 70 ? 'is-warn' : 'is-ok'
  const cacheRate =
    telemetry.promptTokens > 0
      ? Math.round((telemetry.cachedTokens / telemetry.promptTokens) * 100)
      : 0
  const estCostUsd =
    priceIn > 0 || priceOut > 0
      ? (telemetry.promptTokens / 1_000_000) * priceIn + (telemetry.completionTokens / 1_000_000) * priceOut
      : null

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      align="right"
      trigger={
        <button
          type="button"
          className={`token-pill-btn ${ctxTone}`}
          data-testid="copilot-token-toggle"
          aria-expanded={open}
          aria-label={`${telemetry.model || 'LLM'} · ${fmtTok(totalTokens)} tok · ${t('studio.tokens.context')} ${pct}%`}
          title={`${telemetry.model || 'LLM'} · ${fmtTok(totalTokens)} tok · ${t('studio.tokens.context')} ${pct}%`}
        >
          <span className={`token-pill-dot ${ctxTone}`} aria-hidden="true" />
          <span className="token-pill-pct" data-testid="copilot-ctx-pct">{pct}%</span>
        </button>
      }
    >
      <div className="token-pop" data-testid="copilot-token-breakdown">
        <div className="token-pop-head">
          <span className="token-pop-model">{telemetry.model || 'LLM'}</span>
          <span className="token-pop-total" data-testid="copilot-token-total">
            {totalTokens > 0 ? `${fmtTok(totalTokens)} tok` : '0 tok'}
          </span>
          {estCostUsd !== null && (
            <span className="token-strip-cost" data-testid="copilot-est-cost">
              ${estCostUsd < 0.01 ? estCostUsd.toFixed(4) : estCostUsd.toFixed(2)}
            </span>
          )}
        </div>

        <div className="token-ctx-track token-ctx-track-wide">
          <span className={`token-ctx-fill ${ctxTone}`} style={{ width: `${Math.max(pct, totalTokens > 0 ? 3 : 0)}%` }} />
        </div>

        <div className="token-breakdown-grid">
          <div>
            <span>{t('copilot.tokens.input')}</span>
            <strong>{telemetry.promptTokens.toLocaleString()}</strong>
          </div>
          <div>
            <span>{t('copilot.tokens.output')}</span>
            <strong>{telemetry.completionTokens.toLocaleString()}</strong>
          </div>
          <div>
            <span>{t('copilot.tokens.cached')}</span>
            <strong>{telemetry.cachedTokens.toLocaleString()} ({cacheRate}%)</strong>
          </div>
          <div>
            <span>{t('copilot.tokens.reasoning')}</span>
            <strong>{telemetry.reasoningTokens.toLocaleString()}</strong>
          </div>
          <div>
            <span>{t('studio.tokens.context')}</span>
            <strong>{fmtTok(usedCtx)} / {fmtTok(budget)}</strong>
          </div>
          <div>
            <span>{t('copilot.tokens.steps')}</span>
            <strong>{telemetry.stepCount}</strong>
          </div>
        </div>

        {telemetry.steps.length > 0 && (
          <div className="token-steps-list">
            {telemetry.steps.slice(-6).reverse().map((s) => (
              <div key={s.seq} className="token-step-row">
                <span className="token-step-name">{s.title}</span>
                <span className="token-step-meta">
                  {fmtTok(s.promptTokens)}→{fmtTok(s.completionTokens)} · {(s.durationMs / 1000).toFixed(1)}s
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </Popover>
  )
}
