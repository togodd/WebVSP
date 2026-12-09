import { useEffect, useState } from 'react'
import { agentFetch } from '../../agent/httpClient'
import { artifactRawPath } from '../../kernel/transport/candidateArtifacts'

/**
 * Fetch an artifact image through `agentFetch` and return a COEP-safe blob URL.
 * Works identically under Vite dev (:5173 + COEP require-corp), custom agentBase, and Docker same-origin.
 */
export function useArtifactImageUrl(
  projectId: string | null | undefined,
  artifactRef: string | null | undefined,
): string | null {
  const key = projectId && artifactRef ? `${projectId}:${artifactRef}` : ''
  const [loaded, setLoaded] = useState<{ key: string; url: string } | null>(null)

  useEffect(() => {
    if (!projectId || !artifactRef || !key) return
    let cancelled = false
    let objectUrl: string | null = null
    const controller = new AbortController()
    void agentFetch(artifactRawPath(projectId, artifactRef), {
      cache: 'no-store',
      signal: controller.signal,
    })
      .then(async (resp) => {
        if (!resp.ok) return null
        return await resp.blob()
      })
      .then((blob) => {
        if (cancelled || !blob) return
        objectUrl = URL.createObjectURL(blob)
        setLoaded({ key, url: objectUrl })
      })
      .catch(() => {
        /* image fetch failed or aborted */
      })
    return () => {
      cancelled = true
      controller.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [projectId, artifactRef, key])

  return key && loaded?.key === key ? loaded.url : null
}
