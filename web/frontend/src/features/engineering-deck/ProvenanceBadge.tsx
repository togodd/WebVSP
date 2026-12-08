/** Structured provenance tag badge (C3): distinguishes native evidence, verified prior, user input, and explicit assumption. */
import type { ProvenanceTag } from '../../agent/transport/ledgerClient'
import { useT, type I18nKey } from '../../i18n'

const LABELS: Record<ProvenanceTag, { labelKey: I18nKey; titleKey: I18nKey; cls: string }> = {
  native_evidence: {
    labelKey: 'provenance.native',
    titleKey: 'provenance.nativeTitle',
    cls: 'is-prov-native',
  },
  verified_prior: {
    labelKey: 'provenance.prior',
    titleKey: 'provenance.priorTitle',
    cls: 'is-prov-prior',
  },
  user_input: {
    labelKey: 'provenance.user',
    titleKey: 'provenance.userTitle',
    cls: 'is-prov-user',
  },
  explicit_assumption: {
    labelKey: 'provenance.assumption',
    titleKey: 'provenance.assumptionTitle',
    cls: 'is-prov-assumption',
  },
}

export function ProvenanceBadge({ tag }: { tag?: string | null; zh?: boolean }) {
  const t = useT()
  const key = (tag && tag in LABELS ? tag : 'user_input') as ProvenanceTag
  const meta = LABELS[key]
  return (
    <span
      className={`prov-badge ${meta.cls}`}
      title={t(meta.titleKey)}
      data-provenance={key}
    >
      {t(meta.labelKey)}
    </span>
  )
}
