import { useEffect } from 'react'
import { agentFetch } from '../../agent/httpClient'
import { useT } from '../../i18n'
import { artifactRawPath } from '../../kernel/transport/candidateArtifacts'
import { triggerBlobDownload } from '../../lib/download'

export function RenderImageLightbox({
  projectId,
  artifactRef,
  label,
  onClose,
}: {
  projectId: string
  artifactRef: string
  label: string
  onClose: () => void
}) {
  const t = useT()
  const src = artifactRawPath(projectId, artifactRef)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const handleDownload = async () => {
    const resp = await agentFetch(src, { cache: 'no-store' })
    if (!resp.ok) return
    const fileName = /\.png$/i.test(label) ? label : `${label.replace(/[^\w.-]+/g, '_') || 'render'}.png`
    triggerBlobDownload(await resp.blob(), fileName, 10000)
  }

  return (
    <div
      className="copilot-lightbox-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={label}
      onClick={onClose}
    >
      <div className="copilot-lightbox-panel" onClick={(e) => e.stopPropagation()}>
        <div className="copilot-lightbox-head">
          <span className="copilot-lightbox-title">{label}</span>
          <div className="copilot-lightbox-acts">
            <button type="button" className="copilot-lightbox-btn" onClick={() => void handleDownload()}>
              {t('turn.render.download')}
            </button>
            <button type="button" className="copilot-lightbox-btn" onClick={onClose}>
              {t('turn.render.close')}
            </button>
          </div>
        </div>
        <img className="copilot-lightbox-img" src={src} alt={label} />
      </div>
    </div>
  )
}
