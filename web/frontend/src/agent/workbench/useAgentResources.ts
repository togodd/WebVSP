import { useEffect, useRef, useState } from 'react'
import { agent3 } from './api3'

/** Project resources have an independent lifetime from a conversation and its SSE stream. */
export function useAgentResources(projectId: string | null, open: boolean, view: string) {
  const [resourceTab, setResourceTab] = useState<
    'knowledge' | 'skills' | 'assets' | 'memory' | 'provider'
  >('knowledge')

  const [resource, setResource] = useState<{
    knowledge: Awaited<ReturnType<typeof agent3.search>>['results']
    skills: Awaited<ReturnType<typeof agent3.skills>>
    assets: Awaited<ReturnType<typeof agent3.assets>>
    memory: Awaited<ReturnType<typeof agent3.memory>>
  }>({
    knowledge: [],
    skills: [],
    assets: [],
    memory: [],
  })

  const [query, setQuery] = useState('')

  const [sources, setSources] = useState<Awaited<ReturnType<typeof agent3.sources>>>([])

  const [embedder, setEmbedder] = useState<{
    provider: string
    dim: number
  } | null>(null)

  const [verification, setVerification] = useState<{
    items: { name: string; status: string; detail: string }[]
    ready: boolean
  } | null>(null)

  const [reportLink, setReportLink] = useState('')

  const [usage, setUsage] = useState<{
    calls: number
    prompt_tokens: number
    completion_tokens: number
    errors: number
    cost: number
    latency_p50_ms: number | null
    latency_p95_ms: number | null
    last_prompt_tokens?: number | null
    context_budget?: number
  } | null>(null)

  const [upload, setUpload] = useState<{
    kind: 'knowledge' | 'skill' | 'asset'
    file: File
    phase: 'ready' | 'uploading' | 'processing' | 'done' | 'failed'
    message?: string
  } | null>(null)

  const [removeSource, setRemoveSource] = useState<
    Awaited<ReturnType<typeof agent3.sources>>[number] | null
  >(null)

  const fileRef = useRef<HTMLInputElement>(null)
  const refreshResources = async () => {
    if (!projectId) return
    const [skills, assets, memory, sources] = await Promise.all([
      agent3.skills(projectId).catch(() => []),
      agent3.assets(projectId).catch(() => []),
      agent3.memory(projectId).catch(() => []),
      agent3.sources(projectId).catch(() => []),
    ])
    setSources(sources)
    setResource((current) => ({ ...current, skills, assets, memory }))
    setEmbedder(await agent3.embedder().catch(() => null))
    setVerification(await agent3.verifier(projectId).catch(() => null))
    setUsage(await agent3.usage(projectId).catch(() => null))
  }

  useEffect(() => {
    if (open && view === 'resources') void refreshResources()
  }, [open, view, resourceTab])

  useEffect(() => {
    if (open && projectId) void refreshResources()
  }, [open, projectId])
  const pendingKind = useRef<'knowledge' | 'skill' | 'asset'>('knowledge')

  const pickFile = (kind: 'knowledge' | 'skill' | 'asset') => {
    pendingKind.current = kind
    if (fileRef.current) {
      fileRef.current.value = ''
      fileRef.current.click()
    }
  }

  const startUpload = async (file: File, kind: 'knowledge' | 'skill' | 'asset') => {
    setUpload({ kind, file, phase: 'uploading' })
    try {
      if (kind === 'knowledge' && projectId) await agent3.uploadKnowledge(projectId, file)
      if (kind === 'skill' && projectId) await agent3.uploadSkill(projectId, file)
      if (kind === 'asset' && projectId) await agent3.uploadAsset(projectId, file)
      setUpload({ kind, file, phase: 'done' })
      await refreshResources()
      if (kind === 'knowledge') setSources(await agent3.sources(projectId!).catch(() => []))
    } catch (caught) {
      setUpload({
        kind,
        file,
        phase: 'failed',
        message: caught instanceof Error ? caught.message : String(caught),
      })
    }
  }

  const onFileChosen = (file?: File | null) => {
    if (!file) return
    setUpload({ kind: pendingKind.current, file, phase: 'ready' })
  }

  return {
    resourceTab,
    setResourceTab,
    resource,
    setResource,
    query,
    setQuery,
    sources,
    setSources,
    embedder,
    verification,
    reportLink,
    setReportLink,
    usage,
    setUsage,
    upload,
    setUpload,
    removeSource,
    setRemoveSource,
    fileRef,
    refreshResources,
    pickFile,
    startUpload,
    onFileChosen,
  }
}
