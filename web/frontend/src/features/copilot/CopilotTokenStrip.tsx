/**
 * Live AI Token Telemetry, Context-Window Occupancy Gauge, & Trace Breakdown (E3):
 * - Displays active model, cumulative thread tokens (prompt + completion),
 *   context-window occupancy bar (`lastPromptTokens / contextBudget`), and optional
 *   local estimated USD cost.
 * - Clicking opens a compact per-step telemetry & cache-hit breakdown drawer.
 */
import { useState } from 'react'
import { useAgent } from '../../agent/store'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useLocale, useT } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'

function fmtTok(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`
  return String(n)
}

export function CopilotTokenStrip() {
  const zh = useLocale((s) => s.locale === 'zh')
  const t = useT()
  const connected = useAgent((s) => s.connected)
  const telemetry = useAgentStore((s) => s.telemetry)
  const priceIn = useLayoutStore((s) => s.tokenPriceInputPerM)
  const priceOut = useLayoutStore((s) => s.tokenPriceOutputPerM)
  const [expanded, setExpanded] = useState(false)

  if (!connected) return null

  const totalTokens = telemetry.promptTokens + telemetry.completionTokens
  const budget = Math.max(1000, telemetry.contextBudget || 110_000)
  const usedCtx = telemetry.lastPromptTokens > 0 ? telemetry.lastPromptTokens : telemetry.promptTokens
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
    <div className="token-strip-wrap" data-testid="copilot-token-strip">
      <button
        type="button"
        className="token-strip-btn"
        aria-expanded={expanded}
        data-testid="copilot-token-toggle"
        title={t('studio.tokens.breakdown')}
        onClick={() => setExpanded((v) => !v)}
      >
        <span className="token-strip-model">{telemetry.model || 'LLM'}</span>
        <span className="token-strip-count" data-testid="copilot-token-total">
          {totalTokens > 0 ? `${fmtTok(totalTokens)} tok` : zh ? '0 tok' : '0 tok'}
        </span>
        <span className="token-ctx-wrap" title={`${t('studio.tokens.context')}: ${usedCtx.toLocaleString()} / ${budget.toLocaleString()}`}>
          <span className="token-ctx-track">
            <span className={`token-ctx-fill ${ctxTone}`} style={{ width: `${Math.max(pct, totalTokens > 0 ? 3 : 0)}%` }} />
          </span>
          <span className="token-ctx-pct" data-testid="copilot-ctx-pct">{pct}%</span>
        </span>
        {estCostUsd !== null && (
          <span className="token-strip-cost" data-testid="copilot-est-cost">
            ${estCostUsd < 0.01 ? estCostUsd.toFixed(4) : estCostUsd.toFixed(2)}
          </span>
        )}
        <span className="token-strip-chev">{expanded ? '▴' : '▾'}</span>
      </button>

      {expanded && (
        <div className="token-breakdown" data-testid="copilot-token-breakdown">
          <div className="token-breakdown-grid">
            <div>
              <span>{zh ? '输入' : 'Input'}</span>
              <strong>{telemetry.promptTokens.toLocaleString()}</strong>
            </div>
            <div>
              <span>{zh ? '输出' : 'Output'}</span>
              <strong>{telemetry.completionTokens.toLocaleString()}</strong>
            </div>
            <div>
              <span>{zh ? '缓存命中' : 'Cached'}</span>
              <strong>{telemetry.cachedTokens.toLocaleString()} ({cacheRate}%)</strong>
            </div>
            <div>
              <span>{zh ? '推理' : 'Reasoning'}</span>
              <strong>{telemetry.reasoningTokens.toLocaleString()}</strong>
            </div>
            <div>
              <span>{t('studio.tokens.context')}</span>
              <strong>{fmtTok(usedCtx)} / {fmtTok(budget)}</strong>
            </div>
            <div>
              <span>{zh ? '调用次数' : 'LLM Steps'}</span>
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
      )}
    </div>
  )
}
