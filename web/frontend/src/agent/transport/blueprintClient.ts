/** Project 3-view blueprint REST client & canonical Canvas2D oriented-crop PNG builder. */
import { agentBase, agentFetch, request } from '../httpClient'
import { sha256Hex } from '../../lib/crypto'
import type { BlueprintPlaneSync } from '../../api/wasmEngine'

export type BlueprintViewKey = 'top_ortho' | 'side_ortho' | 'front_ortho'
export type BlueprintLengthUnit = 'm' | 'ft' | 'native'
export type BlueprintImageKind = 'auto' | 'line_art' | 'silhouette'

export interface BlueprintImageMeta {
  artifact_id: string
  name: string
  width: number | null
  height: number | null
  sha256: string
  size_bytes: number
  raw_url: string
  created_at?: string
}

export interface BlueprintViewCalibration {
  artifact_id: string
  crop: [number, number, number, number]
  rotation_deg: number
  flip_x: boolean
  flip_y: boolean
  anchor_a_uv: [number, number]
  anchor_b_uv: [number, number]
  anchor_distance: number
  datum_uv: [number, number]
  datum_world: [number, number, number]
  image_kind: BlueprintImageKind
  confirmed_by_human: boolean
}

export interface BlueprintCalibrationPayload {
  active: boolean
  length_unit: BlueprintLengthUnit
  uv_space: 'oriented_crop'
  views: Partial<Record<BlueprintViewKey, BlueprintViewCalibration>>
}

export interface BlueprintDerivedView {
  artifact_id: string
  oriented_size: [number, number]
  units_per_pixel: number
  width_world: number
  height_world: number
  datum_px: [number, number]
  datum_world: [number, number, number]
  length_unit: BlueprintLengthUnit
  foreground_extent_world?: [number, number]
  image_kind_used?: 'silhouette' | 'line_art'
  contour_confidence?: 'high' | 'medium' | 'low'
}

export interface BlueprintConsistencyCheck {
  axis: string
  view_a: string
  extent_a: number
  view_b: string
  extent_b: number
  rel_diff: number
  within_3pct: boolean
}

export interface BlueprintDerivedMetrics {
  length_unit: BlueprintLengthUnit
  views: Partial<Record<BlueprintViewKey, BlueprintDerivedView>>
  blueprint_world_bounds: {
    min: [number | null, number | null, number | null]
    max: [number | null, number | null, number | null]
  }
  consistency: {
    ok: boolean
    max_mismatch_frac: number
    checks: BlueprintConsistencyCheck[]
    warnings: string[]
  }
}

export interface ProjectBlueprintsResponse {
  active: boolean
  artifact_id: string | null
  calibration: BlueprintCalibrationPayload | null
  derived: BlueprintDerivedMetrics | null
  images: BlueprintImageMeta[]
}

export const blueprintClient = {
  get: (projectId: string) =>
    request<ProjectBlueprintsResponse>(`/api/projects/${encodeURIComponent(projectId)}/blueprints`),

  upload: async (projectId: string, file: File): Promise<BlueprintImageMeta> => {
    const form = new FormData()
    form.append('file', file)
    return request<BlueprintImageMeta>(
      `/api/projects/${encodeURIComponent(projectId)}/blueprints/upload`,
      { method: 'POST', body: form },
    )
  },

  save: (projectId: string, payload: BlueprintCalibrationPayload) =>
    request<ProjectBlueprintsResponse>(`/api/projects/${encodeURIComponent(projectId)}/blueprints`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  clear: (projectId: string) =>
    request<{ active: boolean; artifact_id: string }>(
      `/api/projects/${encodeURIComponent(projectId)}/blueprints`,
      { method: 'DELETE' },
    ),
}

export function blueprintImageUrl(rawUrl: string): string {
  if (/^https?:\/\//i.test(rawUrl)) return rawUrl
  return `${agentBase()}${rawUrl}`
}

async function loadImageFromUrl(url: string): Promise<HTMLImageElement> {
  const res = /^https?:\/\//i.test(url)
    ? await fetch(url, { credentials: 'same-origin' })
    : await agentFetch(url, { cache: 'no-store' })
  if (!res.ok) throw new Error(`Failed to fetch blueprint image (${res.status})`)
  const blob = await res.blob()
  const objUrl = URL.createObjectURL(blob)
  try {
    return await new Promise<HTMLImageElement>((resolve, reject) => {
      const img = new Image()
      img.onload = () => resolve(img)
      img.onerror = () => reject(new Error('Failed to decode blueprint image'))
      img.src = objUrl
    })
  } finally {
    URL.revokeObjectURL(objUrl)
  }
}

/**
 * Render the exact `uv_space="oriented_crop"` image in canonical order:
 *   Crop -> Rotate CW -> Flip X -> Flip Y
 * matching `agent/backend/app/engineering/blueprint.py:orient_blueprint_image`.
 */
export function renderOrientedBlueprintCanvas(
  src: HTMLImageElement,
  view: Pick<BlueprintViewCalibration, 'crop' | 'rotation_deg' | 'flip_x' | 'flip_y'>,
): HTMLCanvasElement {
  const srcW = Math.max(1, src.naturalWidth || src.width)
  const srcH = Math.max(1, src.naturalHeight || src.height)
  const [cl, ct, cr, cb] = view.crop
  const x0 = Math.max(0, Math.min(srcW - 1, Math.round(cl * srcW)))
  const y0 = Math.max(0, Math.min(srcH - 1, Math.round(ct * srcH)))
  const x1 = Math.max(x0 + 1, Math.min(srcW, Math.round(cr * srcW)))
  const y1 = Math.max(y0 + 1, Math.min(srcH, Math.round(cb * srcH)))
  const cropW = Math.min(srcW - x0, Math.max(1, x1 - x0))
  const cropH = Math.min(srcH - y0, Math.max(1, y1 - y0))

  const rotDeg = ((view.rotation_deg % 360) + 360) % 360
  const rad = (rotDeg * Math.PI) / 180
  const cos = Math.abs(Math.cos(rad))
  const sin = Math.abs(Math.sin(rad))
  const outW = Math.max(4, Math.round(cropW * cos + cropH * sin))
  const outH = Math.max(4, Math.round(cropW * sin + cropH * cos))

  const canvas = document.createElement('canvas')
  canvas.width = outW
  canvas.height = outH
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('2D canvas unavailable for blueprint orientation')
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, outW, outH)
  ctx.save()
  ctx.translate(outW / 2, outH / 2)
  ctx.scale(view.flip_x ? -1 : 1, view.flip_y ? -1 : 1)
  if (rotDeg !== 0) ctx.rotate(rad)
  ctx.drawImage(src, x0, y0, cropW, cropH, -cropW / 2, -cropH / 2, cropW, cropH)
  ctx.restore()
  return canvas
}

const M_PER_FT = 0.3048

export function blueprintUnitScaleFactor(srcUnit: BlueprintLengthUnit, dstUnit: BlueprintLengthUnit): number {
  if (srcUnit === dstUnit || srcUnit === 'native' || dstUnit === 'native') return 1
  return srcUnit === 'ft' && dstUnit === 'm' ? M_PER_FT : 1 / M_PER_FT
}

/** Build native Background3D sync payloads scaled explicitly into `modelLengthUnit`. */
export async function buildBlueprintSyncPlanes(
  projectId: string,
  response: ProjectBlueprintsResponse,
  modelLengthUnit?: BlueprintLengthUnit,
): Promise<BlueprintPlaneSync[]> {
  if (!response.active || !response.calibration || !response.derived) return []
  const srcUnit = response.calibration.length_unit
  const unitFactor = blueprintUnitScaleFactor(srcUnit, modelLengthUnit ?? srcUnit)
  const byArtId = new Map(response.images.map((im) => [im.artifact_id, im]))
  const imgCache = new Map<string, HTMLImageElement>()
  const planes: BlueprintPlaneSync[] = []

  for (const vkey of ['top_ortho', 'side_ortho', 'front_ortho'] as const) {
    const vcal = response.calibration.views[vkey]
    const vder = response.derived.views[vkey]
    if (!vcal || !vder) continue
    const meta = byArtId.get(vcal.artifact_id)
    const rawUrl = meta?.raw_url ?? `/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(vcal.artifact_id)}/raw`
    let img = imgCache.get(vcal.artifact_id)
    if (!img) {
      img = await loadImageFromUrl(rawUrl)
      imgCache.set(vcal.artifact_id, img)
    }
    const canvas = renderOrientedBlueprintCanvas(img, vcal)
    const blob = await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('Blueprint PNG encode failed'))), 'image/png'),
    )
    const bytes = new Uint8Array(await blob.arrayBuffer()) as Uint8Array<ArrayBuffer>
    const sha8 = (await sha256Hex(bytes)).slice(0, 8)
    planes.push({
      view: vkey,
      projectId,
      sha8,
      pngBytes: bytes,
      orientedWidth: canvas.width,
      orientedHeight: canvas.height,
      widthWorld: vder.width_world * unitFactor,
      datumPx: [vcal.datum_uv[0] * canvas.width, vcal.datum_uv[1] * canvas.height],
      datumWorld: [
        vder.datum_world[0] * unitFactor,
        vder.datum_world[1] * unitFactor,
        vder.datum_world[2] * unitFactor,
      ],
    })
  }
  return planes
}
