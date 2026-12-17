import { useEffect } from 'react'
import { createPortal } from 'react-dom'
import { agentFetch } from '../../agent/httpClient'
import { useT } from '../../i18n'
import { artifactRawPath } from '../../kernel/transport/candidateArtifacts'
import { triggerBlobDownload } from '../../lib/download'
import { useArtifactImageUrl } from './useArtifactImageUrl'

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
  const blobUrl = useArtifactImageUrl(projectId, artifactRef)
  const rawPath = artifactRawPath(projectId, artifactRef)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const handleDownload = async () => {
    try {
      const resp = await agentFetch(rawPath, { cache: 'no-store' })
      if (!resp.ok) return
      const fileName = /\.png$/i.test(label) ? label : `${label.replace(/[^\w.-]+/g, '_') || 'render'}.png`
      triggerBlobDownload(await resp.blob(), fileName, 10000)
    } catch {
      /* ignore transient download cancellation/network errors */
    }
  }

  const modal = (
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
        {blobUrl && <img className="copilot-lightbox-img" src={blobUrl} alt={label} />}
      </div>
    </div>
  )

  return typeof document !== 'undefined' ? createPortal(modal, document.body) : modal
}
