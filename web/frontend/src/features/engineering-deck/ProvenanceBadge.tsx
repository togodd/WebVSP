/** Structured provenance tag badge (C3): distinguishes native evidence, verified prior, user input, and explicit assumption. */
import type { ProvenanceTag } from '../../agent/transport/ledgerClient'

const LABELS: Record<ProvenanceTag, { zh: string; en: string; cls: string; titleZh: string; titleEn: string }> = {
  native_evidence: {
    zh: '原生实测',
    en: 'Native',
    cls: 'is-prov-native',
    titleZh: '来自 OpenVSP / VSPAERO / ParasiteDrag / MassProp 原生计算结果',
    titleEn: 'Measured from native OpenVSP / VSPAERO / ParasiteDrag / MassProp',
  },
  verified_prior: {
    zh: '文献先验',
    en: 'Prior',
    cls: 'is-prov-prior',
    titleZh: '来自已审阅工程先验卡或教科书经验公式',
    titleEn: 'From verified engineering prior card or handbook correlation',
  },
  user_input: {
    zh: '用户输入',
    en: 'User',
    cls: 'is-prov-user',
    titleZh: '由工程师显式设定的设计参数或指标',
    titleEn: 'Explicitly provided by the engineer',
  },
  explicit_assumption: {
    zh: '显式假设',
    en: 'Assumption',
    cls: 'is-prov-assumption',
    titleZh: '概念阶段显式假设值，必须在后续迭代中复核',
    titleEn: 'Conceptual explicit assumption; requires verification in later iterations',
  },
}

export function ProvenanceBadge({ tag, zh }: { tag?: string | null; zh: boolean }) {
  const key = (tag && tag in LABELS ? tag : 'user_input') as ProvenanceTag
  const meta = LABELS[key]
  return (
    <span
      className={`prov-badge ${meta.cls}`}
      title={zh ? meta.titleZh : meta.titleEn}
      data-provenance={key}
    >
      {zh ? meta.zh : meta.en}
    </span>
  )
}
