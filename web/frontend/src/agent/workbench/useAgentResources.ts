import { useCallback, useEffect, useRef, useState } from 'react'
import { agent3, type A3Grant, type A3Skill } from './api3'
import { ledgerClient, type ProjectLedger } from '../transport/ledgerClient'

export type ResourceTab = 'knowledge' | 'skills' | 'memory'
export type ResourceUploadKind = 'knowledge' | 'skill'

/** Project resources have an independent lifetime from a conversation and its SSE stream. */
export function useAgentResources(projectId: string | null, open: boolean, view: string) {
  const [resourceTab, setResourceTab] = useState<ResourceTab>('knowledge')

  const [resource, setResource] = useState<{
    knowledge: Awaited<ReturnType<typeof agent3.search>>['results']
    skills: A3Skill[]
    memory: Awaited<ReturnType<typeof agent3.memory>>
  }>({
    knowledge: [],
    skills: [],
    memory: [],
  })

  const [query, setQuery] = useState('')

  const [sources, setSources] = useState<Awaited<ReturnType<typeof agent3.sources>>>([])
  const [grants, setGrants] = useState<A3Grant[]>([])
  const [ledger, setLedger] = useState<ProjectLedger | null>(null)
  const [ledgerLoading, setLedgerLoading] = useState(false)

  const [reportLink, setReportLink] = useState('')

  const [upload, setUpload] = useState<{
    kind: ResourceUploadKind
    file: File
    phase: 'uploading' | 'processing' | 'done' | 'failed'
    message?: string
  } | null>(null)

  const [removeSource, setRemoveSource] = useState<
    Awaited<ReturnType<typeof agent3.sources>>[number] | null
  >(null)

  const fileRef = useRef<HTMLInputElement>(null)
  const activeProject = useRef(projectId)
  useEffect(() => { activeProject.current = projectId }, [projectId])
  const refreshMemory = useCallback(async () => {
    if (!projectId) return
    const memory = await agent3.memory(projectId).catch(() => undefined)
    if (memory && activeProject.current === projectId) setResource(current => ({ ...current, memory }))
  }, [projectId])
  const refreshLedger = useCallback(async () => {
    if (!projectId) {
      setLedger(null)
      return
    }
    setLedgerLoading(true)
    try {
      const next = await ledgerClient.get(projectId)
      if (activeProject.current === projectId) setLedger(next)
    } catch {
      // Leave the last valid project ledger snapshot intact during transient disconnects.
    } finally {
      if (activeProject.current === projectId) setLedgerLoading(false)
    }
  }, [projectId])
  const refreshResources = useCallback(async () => {
    if (!projectId) return
    const [skills, memory, sources, grants] = await Promise.all([
      agent3.skills(projectId).catch(() => []),
      agent3.memory(projectId).catch(() => []),
      agent3.sources(projectId).catch(() => []),
      agent3.grants(projectId).catch(() => []),
    ])
    if (activeProject.current !== projectId) return
    setSources(sources.filter((item) => item.status === 'active'))
    setGrants(grants)
    setResource((current) => ({ ...current, skills, memory }))
  }, [projectId])

  useEffect(() => {
    if (open && (view === 'resources' || view === 'settings')) void refreshResources()
    if (open && view === 'ledger') void refreshLedger()
  }, [open, view, refreshResources, refreshLedger])

  useEffect(() => {
    if (open && projectId) {
      void refreshResources()
      void refreshLedger()
    }
  }, [open, projectId, refreshResources, refreshLedger])
  const pendingKind = useRef<ResourceUploadKind>('knowledge')

  const pickFile = (kind: ResourceUploadKind) => {
    pendingKind.current = kind
    if (fileRef.current) {
      fileRef.current.value = ''
      fileRef.current.click()
    }
  }

  const startUpload = async (file: File, kind: ResourceUploadKind) => {
    if (!projectId) return
    setUpload({ kind, file, phase: 'uploading' })
    try {
      if (kind === 'knowledge') {
        const result = await agent3.uploadKnowledge(projectId, file)
        setUpload({
          kind,
          file,
          phase: 'done',
          message: `已索引 ${result.chunks} 个片段`,
        })
      } else {
        const result = await agent3.uploadSkill(projectId, file)
        setUpload({
          kind,
          file,
          phase: 'done',
          message: result.message || (result.enabled ? '已校验并启用' : '已安装，待校验'),
        })
      }
      await refreshResources()
    } catch (caught) {
      setUpload({
        kind,
        file,
        phase: 'failed',
        message: caught instanceof Error ? caught.message : String(caught),
      })
    }
  }

  /**
   * File pickers upload immediately. The old two-step modal made the most common
   * action slower and hid the result; tabs now show the same status inline.
   */
  const onFileChosen = (file?: File | null) => {
    if (!file) return
    setUpload({ kind: pendingKind.current, file, phase: 'uploading' })
    void startUpload(file, pendingKind.current)
  }

  const proposedCount = resource.memory.filter((item) => item.status === 'proposed').length
  const ledgerAlertCount = (ledger?.blocking.length ?? 0) + (ledger?.stale.length ?? 0)

  return {
    resourceTab,
    setResourceTab,
    resource,
    setResource,
    query,
    setQuery,
    sources,
    setSources,
    grants,
    ledger,
    ledgerLoading,
    refreshLedger,
    ledgerAlertCount,
    reportLink,
    setReportLink,
    upload,
    removeSource,
    setRemoveSource,
    fileRef,
    refreshResources,
    refreshMemory,
    pickFile,
    startUpload,
    onFileChosen,
    proposedCount,
  }
}
