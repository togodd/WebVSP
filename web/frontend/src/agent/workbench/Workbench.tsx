import { TracePanel } from './TracePanel'
import { agent3 } from './api3'
import { ChatPanel } from './ChatPanel'
import { ResourcePanel } from './ResourcePanel'
import { SettingsTab } from './SettingsTab'
import { ThreadHeader } from './ThreadHeader'
import { useAgentThread } from './useAgentThread'
import { previewCandidate } from './candidatePreview'
import { openAeroProduct } from './aeroViewer'
import { openNativeGeomEditor } from '../engine/focusEditor'
import { agentBase } from '../api'
import { ledgerClient } from '../transport/ledgerClient'
import { LedgerPanel } from '../ui/LedgerPanel'
import './workbench.css'
export function AgentWorkbench({
  docked = false,
  onApprovalCount,
  onWorkspace,
}: {
  docked?: boolean
  onApprovalCount?: (count: number) => void
  onWorkspace?: () => void
}) {
  const controller = useAgentThread({ docked, onApprovalCount })
  const {
    projectId,
    error,
    connected,
    l,
    view,
    setSources,
    removeSource,
    setRemoveSource,
    fileRef,
    attachRef,
    onFileChosen,
    onAttachChosen,
  } = controller
  if (!docked) return null
  return (
    <section
      className={`wb${docked ? ' wb-docked' : ''}`}
      data-testid="agent-drawer"
      aria-label={l('工程 Agent', 'Engineering agent')}
    >
      <input
        ref={fileRef}
        type="file"
        hidden
        accept=".pdf,.md,.markdown,.txt,.rst,.csv,.zip"
        aria-hidden="true"
        onChange={(event) => void onFileChosen(event.target.files?.[0])}
      />
      <input
        ref={attachRef}
        type="file"
        hidden
        multiple
        accept="image/*,.pdf,.txt,.md,.csv"
        aria-hidden="true"
        onChange={(event) => void onAttachChosen(event.target.files)}
      />
      <ThreadHeader controller={controller} />

      {connected && error && view !== 'chat' && <p className="wb-error" role="status">{error}</p>}
      {view === 'chat' && (
        <ChatPanel controller={controller} onWorkspace={onWorkspace} />
      )}

      {view === 'ledger' && (
        <LedgerPanel
          ledger={controller.ledger}
          loading={controller.ledgerLoading}
          onRefresh={() => void controller.refreshLedger()}
          onPreviewCandidate={async (candidateRef) => {
            if (controller.projectId) await previewCandidate(controller.projectId, candidateRef)
          }}
          onFocusGeom={async (geomId) => {
            await openNativeGeomEditor(geomId)
          }}
          onOpenAdb={async (cand) => {
            if (controller.projectId && cand.adb_artifact_ref) {
              await openAeroProduct(controller.projectId, {
                product: { name: `${cand.label}.adb`, artifact_ref: cand.adb_artifact_ref },
                casesRef: cand.cases_artifact_ref ?? undefined,
                polarRef: cand.polar_artifact_ref ?? undefined,
                label: cand.label,
              })
            }
          }}
          onRollback={async (candidateRef) => {
            if (!controller.projectId) return
            await ledgerClient.rollback(controller.projectId, candidateRef)
            await controller.refreshLedger()
            await previewCandidate(controller.projectId, candidateRef).catch(() => undefined)
          }}
          onExportReviewPackage={() => {
            if (!controller.projectId) return
            const url = `${agentBase()}${ledgerClient.reviewPackageUrl(controller.projectId)}`
            const anchor = document.createElement('a')
            anchor.href = url
            anchor.download = `${controller.projectId}_review_package.zip`
            document.body.appendChild(anchor)
            anchor.click()
            anchor.remove()
          }}
          l={l}
        />
      )}

      {view === 'resources' && <ResourcePanel controller={controller} />}

      {view === 'trace' && <TracePanel key={controller.thread?.id} controller={controller} />}
      {view === 'settings' && <SettingsTab controller={controller} />}

      {removeSource && (
        <div
          className="wb-modal-backdrop"
          onPointerDown={() => setRemoveSource(null)}
        >
          <div
            className="wb-modal"
            role="dialog"
            aria-modal="true"
            aria-label={l('移除资料', 'Remove source')}
            onPointerDown={(event) => event.stopPropagation()}
          >
            <h3>{l('移除知识库资料？', 'Remove this source?')}</h3>
            <p className="wb-upload-file">
              {String(removeSource.path).split('/').pop()}
            </p>
            <div className="wb-actions">
              <button
                className="wb-ghost"
                onClick={() => setRemoveSource(null)}
              >
                {l('保留资料', 'Keep')}
              </button>
              <button
                className="wb-primary"
                onClick={async () => {
                  await agent3.removeSource(removeSource.id)
                  setRemoveSource(null)
                  if (projectId)
                    setSources(await agent3.sources(projectId).catch(() => []))
                }}
              >
                {l('移除资料', 'Remove')}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
