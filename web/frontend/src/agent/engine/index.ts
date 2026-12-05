/** Agent engine layer: snapshots, rebase/apply transactions, native bridges, and editor focus. */
export { openNativeGeomEditor } from './focusEditor'
export { useCandidateApply } from '../candidateApply'
export { useCandidateView } from '../candidateView'
export { candidateSnapshots } from '../snapshotStore'
export { runAgentDesign, openCandidateAsModel, saveCandidateModel } from '../designBridge'
export { runEngineeringRead } from '../engineeringBridge'
export { runAgentWorkspace } from '../workspaceBridge'
