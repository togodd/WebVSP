import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent } from 'react'
import { useAgent } from '../../agent/store'
import {
  blueprintClient,
  blueprintImageUrl,
  buildBlueprintSyncPlanes,
  renderOrientedBlueprintCanvas,
  type BlueprintImageKind,
  type BlueprintImageMeta,
  type BlueprintLengthUnit,
  type BlueprintViewCalibration,
  type BlueprintViewKey,
  type ProjectBlueprintsResponse,
} from '../../agent/transport/blueprintClient'
import { clearManagedBlueprintBackground3Ds, syncBlueprintBackground3Ds } from '../../api/wasmEngine'
import { Button, StatusPill } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useUnitStore } from '../../domain/units/unitSystem'
import { useT } from '../../i18n'
import { useStore } from '../../store'

type PickTool = 'none' | 'anchorA' | 'anchorB' | 'datum'

interface ViewDraft {
  enabled: boolean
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
}

const VIEWS: BlueprintViewKey[] = ['top_ortho', 'side_ortho', 'front_ortho']

function emptyDraft(): ViewDraft {
  return {
    enabled: false,
    artifact_id: '',
    crop: [0, 0, 1, 1],
    rotation_deg: 0,
    flip_x: false,
    flip_y: false,
    anchor_a_uv: [0.5, 0.1],
    anchor_b_uv: [0.5, 0.9],
    anchor_distance: 10,
    datum_uv: [0.5, 0.1],
    datum_world: [0, 0, 0],
    image_kind: 'auto',
  }
}

function defaultDrafts(): Record<BlueprintViewKey, ViewDraft> {
  return {
    top_ortho: { ...emptyDraft(), anchor_a_uv: [0.5, 0.1], anchor_b_uv: [0.5, 0.9], datum_uv: [0.5, 0.1] },
    side_ortho: { ...emptyDraft(), anchor_a_uv: [0.1, 0.5], anchor_b_uv: [0.9, 0.5], datum_uv: [0.1, 0.5] },
    front_ortho: { ...emptyDraft(), anchor_a_uv: [0.1, 0.5], anchor_b_uv: [0.9, 0.5], datum_uv: [0.5, 0.5] },
  }
}

export function BlueprintCalibrationModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null
  return <BlueprintCalibrationModalBody onClose={onClose} />
}

function BlueprintCalibrationModalBody({ onClose }: { onClose: () => void }) {
  const t = useT()
  const projectId = useAgent((s) => s.projectId)
  const unitSystem = useUnitStore((s) => s.system)
  const baselineLenUnit = useLedgerStore((s) => s.ledger?.baseline?.length_unit ?? null)
  const modelLengthUnit: BlueprintLengthUnit =
    baselineLenUnit === 'ft' || baselineLenUnit === 'm' || baselineLenUnit === 'native'
      ? baselineLenUnit
      : unitSystem === 'imperial'
        ? 'ft'
        : 'm'
  const setShowBlueprints = useStore((s) => s.setShowBlueprints)
  const setBlueprintSummary = useStore((s) => s.setBlueprintSummary)

  const [activeTab, setActiveTab] = useState<BlueprintViewKey>('top_ortho')
  const [lengthUnit, setLengthUnit] = useState<BlueprintLengthUnit>(modelLengthUnit)
  const [images, setImages] = useState<BlueprintImageMeta[]>([])
  const [drafts, setDrafts] = useState<Record<BlueprintViewKey, ViewDraft>>(defaultDrafts)
  const [serverResp, setServerResp] = useState<ProjectBlueprintsResponse | null>(null)
  const [pickTool, setPickTool] = useState<PickTool>('none')
  const [busy, setBusy] = useState(Boolean(projectId))
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [loadedPair, setLoadedPair] = useState<{ id: string; img: HTMLImageElement } | null>(null)

  const previewCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const draft = drafts[activeTab]
  const updateDraft = useCallback(
    (patch: Partial<ViewDraft>) => {
      setDrafts((prev) => ({ ...prev, [activeTab]: { ...prev[activeTab], ...patch } }))
    },
    [activeTab],
  )

  // Hydrate existing project blueprints & calibration on open
  useEffect(() => {
    if (!projectId) return
    let cancelled = false
    void blueprintClient
      .get(projectId)
      .then((resp) => {
        if (cancelled) return
        setError(null)
        setServerResp(resp)
        setImages(resp.images)
        if (resp.active && resp.calibration) {
          setLengthUnit(resp.calibration.length_unit)
          const next = defaultDrafts()
          for (const vk of VIEWS) {
            const vc = resp.calibration.views[vk]
            if (vc) {
              next[vk] = {
                enabled: true,
                artifact_id: vc.artifact_id,
                crop: [...vc.crop] as [number, number, number, number],
                rotation_deg: vc.rotation_deg,
                flip_x: vc.flip_x,
                flip_y: vc.flip_y,
                anchor_a_uv: [...vc.anchor_a_uv] as [number, number],
                anchor_b_uv: [...vc.anchor_b_uv] as [number, number],
                anchor_distance: vc.anchor_distance,
                datum_uv: [...vc.datum_uv] as [number, number],
                datum_world: [...vc.datum_world] as [number, number, number],
                image_kind: vc.image_kind,
              }
            }
          }
          setDrafts(next)
          setBlueprintSummary({
            projectId,
            active: true,
            views: Object.keys(resp.calibration.views),
            length_unit: resp.calibration.length_unit,
            consistency_ok: resp.derived?.consistency?.ok,
          })
        } else {
          setDrafts(defaultDrafts())
          setBlueprintSummary({ projectId, active: false, views: [] })
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err))
      })
      .finally(() => {
        if (!cancelled) setBusy(false)
      })
    return () => {
      cancelled = true
    }
  }, [projectId, setBlueprintSummary])

  // Load currently selected image for active tab
  const selectedImgMeta = useMemo(
    () => images.find((im) => im.artifact_id === draft.artifact_id) ?? null,
    [images, draft.artifact_id],
  )
  const loadedImg = selectedImgMeta && loadedPair?.id === selectedImgMeta.artifact_id ? loadedPair.img : null

  useEffect(() => {
    if (!selectedImgMeta) return
    let cancelled = false
    const targetId = selectedImgMeta.artifact_id
    const img = new Image()
    img.crossOrigin = 'anonymous'
    img.onload = () => {
      if (!cancelled) setLoadedPair({ id: targetId, img })
    }
    img.onerror = () => {
      if (!cancelled) {
        setLoadedPair(null)
        setError(`Failed to load blueprint preview: ${selectedImgMeta.name}`)
      }
    }
    img.src = blueprintImageUrl(selectedImgMeta.raw_url)
    return () => {
      cancelled = true
    }
  }, [selectedImgMeta])

  // Draw oriented crop + anchor A/B line + datum crosshair onto preview canvas
  useEffect(() => {
    const canvas = previewCanvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    if (!loadedImg) {
      canvas.width = 480
      canvas.height = 300
      ctx.fillStyle = '#0f172a'
      ctx.fillRect(0, 0, canvas.width, canvas.height)
      return
    }
    const oriented = renderOrientedBlueprintCanvas(loadedImg, draft)
    const maxDim = 480
    const scale = Math.min(1, maxDim / Math.max(oriented.width, oriented.height))
    canvas.width = Math.max(64, Math.round(oriented.width * scale))
    canvas.height = Math.max(64, Math.round(oriented.height * scale))
    ctx.drawImage(oriented, 0, 0, canvas.width, canvas.height)

    // Draw scale anchor segment A -> B
    const ax = draft.anchor_a_uv[0] * canvas.width
    const ay = draft.anchor_a_uv[1] * canvas.height
    const bx = draft.anchor_b_uv[0] * canvas.width
    const by = draft.anchor_b_uv[1] * canvas.height
    ctx.strokeStyle = '#ef4444'
    ctx.lineWidth = 2
    ctx.beginPath()
    ctx.moveTo(ax, ay)
    ctx.lineTo(bx, by)
    ctx.stroke()

    const drawMarker = (x: number, y: number, color: string, label: string) => {
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.arc(x, y, 5, 0, Math.PI * 2)
      ctx.fill()
      ctx.strokeStyle = '#ffffff'
      ctx.lineWidth = 1.5
      ctx.stroke()
      ctx.font = 'bold 11px sans-serif'
      ctx.fillStyle = '#0f172a'
      ctx.fillText(label, x + 8, y + 4)
    }
    drawMarker(ax, ay, '#ef4444', 'A')
    drawMarker(bx, by, '#f97316', 'B')

    // Draw world datum marker
    const dx = draft.datum_uv[0] * canvas.width
    const dy = draft.datum_uv[1] * canvas.height
    ctx.strokeStyle = '#2563eb'
    ctx.lineWidth = 1.5
    ctx.beginPath()
    ctx.moveTo(dx - 10, dy)
    ctx.lineTo(dx + 10, dy)
    ctx.moveTo(dx, dy - 10)
    ctx.lineTo(dx, dy + 10)
    ctx.stroke()
    drawMarker(dx, dy, '#2563eb', 'Datum')
  }, [loadedImg, draft])

  const handleCanvasClick = (e: MouseEvent<HTMLCanvasElement>) => {
    if (pickTool === 'none' || !loadedImg) return
    const rect = e.currentTarget.getBoundingClientRect()
    const u = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(rect.width, 1)))
    const v = Math.max(0, Math.min(1, (e.clientY - rect.top) / Math.max(rect.height, 1)))
    const uv: [number, number] = [Number(u.toFixed(4)), Number(v.toFixed(4))]
    if (pickTool === 'anchorA') {
      updateDraft({ anchor_a_uv: uv })
      setPickTool('anchorB')
    } else if (pickTool === 'anchorB') {
      updateDraft({ anchor_b_uv: uv })
      setPickTool('none')
    } else if (pickTool === 'datum') {
      updateDraft({ datum_uv: uv })
      setPickTool('none')
    }
  }

  const handleUpload = async (file: File) => {
    if (!projectId) {
      setError(t('bp.noProject'))
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const meta = await blueprintClient.upload(projectId, file)
      setImages((prev) => [...prev, meta])
      updateDraft({ enabled: true, artifact_id: meta.artifact_id })
      setNotice(t('bp.uploadedNotice', { name: meta.name }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const handleApplyToAllViews = () => {
    if (!draft.artifact_id) return
    setDrafts((prev) => ({
      top_ortho: { ...prev.top_ortho, enabled: true, artifact_id: draft.artifact_id, crop: [0, 0, 1, 0.5] },
      side_ortho: { ...prev.side_ortho, enabled: true, artifact_id: draft.artifact_id, crop: [0, 0.5, 0.65, 1] },
      front_ortho: { ...prev.front_ortho, enabled: true, artifact_id: draft.artifact_id, crop: [0.65, 0.5, 1, 1] },
    }))
    setNotice(t('bp.sheetSplitApplied'))
  }

  const handleSaveAndApply = async () => {
    if (!projectId) {
      setError(t('bp.noProject'))
      return
    }
    const views: Partial<Record<BlueprintViewKey, BlueprintViewCalibration>> = {}
    for (const vk of VIEWS) {
      const d = drafts[vk]
      if (!d.enabled || !d.artifact_id) continue
      views[vk] = {
        artifact_id: d.artifact_id,
        crop: d.crop,
        rotation_deg: d.rotation_deg,
        flip_x: d.flip_x,
        flip_y: d.flip_y,
        anchor_a_uv: d.anchor_a_uv,
        anchor_b_uv: d.anchor_b_uv,
        anchor_distance: d.anchor_distance,
        datum_uv: d.datum_uv,
        datum_world: d.datum_world,
        image_kind: d.image_kind,
        confirmed_by_human: true,
      }
    }
    if (Object.keys(views).length === 0) {
      setError(t('bp.needOneView'))
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const saved = await blueprintClient.save(projectId, {
        active: true,
        length_unit: lengthUnit,
        uv_space: 'oriented_crop',
        views,
      })
      setServerResp(saved)
      setImages(saved.images)
      const planes = await buildBlueprintSyncPlanes(projectId, saved, modelLengthUnit)
      await syncBlueprintBackground3Ds(planes)
      setShowBlueprints(true)
      setBlueprintSummary({
        projectId,
        active: true,
        views: Object.keys(views),
        length_unit: lengthUnit,
        consistency_ok: saved.derived?.consistency?.ok,
      })
      setNotice(t('bp.savedApplied', { count: planes.length }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const handleClear = async () => {
    if (!projectId) return
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await blueprintClient.clear(projectId)
      await clearManagedBlueprintBackground3Ds(projectId)
      setServerResp(null)
      setDrafts(defaultDrafts())
      setBlueprintSummary({ projectId, active: false, views: [] })
      setNotice(t('bp.clearedNotice'))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const viewLabel = (vk: BlueprintViewKey) =>
    vk === 'top_ortho' ? t('bp.viewTop') : vk === 'side_ortho' ? t('bp.viewSide') : t('bp.viewFront')

  const derivedView = serverResp?.derived?.views?.[activeTab]
  const consistency = serverResp?.derived?.consistency

  return (
    <div
      className="studio-modal-backdrop"
      data-testid="blueprint-calibration-modal"
      role="dialog"
      aria-modal="true"
      aria-label={t('bp.modalTitle')}
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1200,
        background: 'rgba(2, 6, 23, 0.72)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 16,
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        style={{
          width: 'min(940px, 96vw)',
          maxHeight: '90vh',
          overflowY: 'auto',
          background: 'var(--bg-panel, #111827)',
          border: '1px solid var(--border-subtle, #334155)',
          borderRadius: 12,
          padding: 18,
          color: 'var(--text-primary, #f8fafc)',
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 16 }}>{t('bp.modalTitle')}</h3>
            <p style={{ margin: '4px 0 0', fontSize: 12, color: 'var(--text-muted, #94a3b8)' }}>
              {t('bp.modalSubtitle')}
            </p>
          </div>
          <Button variant="ghost" size="sm" onClick={onClose}>
            ✕
          </Button>
        </div>

        {!projectId && (
          <div style={{ padding: 10, borderRadius: 8, background: 'rgba(234, 179, 8, 0.14)', fontSize: 12 }}>
            {t('bp.noProject')}
          </div>
        )}

        {/* Top bar: View Tabs + Length Unit + Upload */}
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
          {VIEWS.map((vk) => (
            <Button
              key={vk}
              size="sm"
              variant={activeTab === vk ? 'primary' : 'default'}
              onClick={() => {
                setActiveTab(vk)
                setPickTool('none')
              }}
            >
              {viewLabel(vk)}
              {drafts[vk].enabled && drafts[vk].artifact_id ? ' ✓' : ''}
            </Button>
          ))}
          <span style={{ flex: 1 }} />
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
            {t('bp.unitLabel')}
            <select
              value={lengthUnit}
              onChange={(e) => setLengthUnit(e.target.value as BlueprintLengthUnit)}
              style={{
                background: 'var(--bg-surface, #1e293b)',
                color: 'inherit',
                border: '1px solid var(--border-subtle, #334155)',
                borderRadius: 6,
                padding: '3px 6px',
                fontSize: 12,
              }}
            >
              <option value="m">m</option>
              <option value="ft">ft</option>
              <option value="native">native</option>
            </select>
          </label>
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            style={{ display: 'none' }}
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) void handleUpload(f)
              e.target.value = ''
            }}
          />
          <Button size="sm" variant="default" disabled={busy || !projectId} onClick={() => fileInputRef.current?.click()}>
            {t('bp.uploadImage')}
          </Button>
        </div>

        {/* Main 2-column Calibration Workspace */}
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(280px, 1.35fr) minmax(260px, 1fr)', gap: 14 }}>
          {/* Left: Interactive Oriented-Crop Canvas */}
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
              background: 'rgba(15, 23, 42, 0.55)',
              border: '1px solid var(--border-subtle, #334155)',
              borderRadius: 8,
              padding: 10,
              alignItems: 'center',
            }}
          >
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, width: '100%' }}>
              <Button
                size="sm"
                variant={pickTool === 'anchorA' ? 'primary' : 'default'}
                disabled={!loadedImg}
                onClick={() => setPickTool(pickTool === 'anchorA' ? 'none' : 'anchorA')}
              >
                {t('bp.pickAnchorA')}
              </Button>
              <Button
                size="sm"
                variant={pickTool === 'anchorB' ? 'primary' : 'default'}
                disabled={!loadedImg}
                onClick={() => setPickTool(pickTool === 'anchorB' ? 'none' : 'anchorB')}
              >
                {t('bp.pickAnchorB')}
              </Button>
              <Button
                size="sm"
                variant={pickTool === 'datum' ? 'primary' : 'default'}
                disabled={!loadedImg}
                onClick={() => setPickTool(pickTool === 'datum' ? 'none' : 'datum')}
              >
                {t('bp.pickDatum')}
              </Button>
              {pickTool !== 'none' && (
                <StatusPill tone="ai">{t('bp.clickCanvasHint')}</StatusPill>
              )}
            </div>
            <canvas
              ref={previewCanvasRef}
              onClick={handleCanvasClick}
              style={{
                maxWidth: '100%',
                borderRadius: 6,
                border: '1px solid #334155',
                cursor: pickTool !== 'none' ? 'crosshair' : 'default',
              }}
            />
            {derivedView && (
              <div style={{ fontSize: 11, color: 'var(--text-muted, #94a3b8)', width: '100%' }}>
                {`${derivedView.oriented_size[0]}×${derivedView.oriented_size[1]} px · ${derivedView.units_per_pixel.toFixed(5)} ${derivedView.length_unit}/px · ${derivedView.width_world.toFixed(2)}×${derivedView.height_world.toFixed(2)} ${derivedView.length_unit}`}
              </div>
            )}
          </div>

          {/* Right: Parameters & Crop/Orient Controls */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10, fontSize: 12 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <input
                type="checkbox"
                checked={draft.enabled}
                onChange={(e) => updateDraft({ enabled: e.target.checked })}
              />
              <span>{t('bp.enableView')}</span>
            </label>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span>{t('bp.sourceImage')}</span>
              <select
                value={draft.artifact_id}
                onChange={(e) => updateDraft({ artifact_id: e.target.value, enabled: Boolean(e.target.value) })}
                style={{
                  background: 'var(--bg-surface, #1e293b)',
                  color: 'inherit',
                  border: '1px solid var(--border-subtle, #334155)',
                  borderRadius: 6,
                  padding: '5px 8px',
                }}
              >
                <option value="">{t('bp.selectUploaded')}</option>
                {images.map((im) => (
                  <option key={im.artifact_id} value={im.artifact_id}>
                    {im.name} ({im.width ?? '?'}×{im.height ?? '?'})
                  </option>
                ))}
              </select>
            </label>

            {draft.artifact_id && (
              <Button size="sm" variant="ghost" onClick={handleApplyToAllViews}>
                {t('bp.useAsCombinedSheet')}
              </Button>
            )}

            {/* Crop bounds */}
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
              {(['L', 'T', 'R', 'B'] as const).map((lbl, idx) => (
                <label key={lbl} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                  <span>{`${t('bp.cropLabel')} ${lbl}`}</span>
                  <input
                    type="number"
                    step={0.02}
                    min={0}
                    max={1}
                    defaultValue={draft.crop[idx]}
                    key={`${activeTab}-crop-${idx}-${draft.crop[idx]}`}
                    onBlur={(e) => {
                      const raw = Number(e.target.value)
                      if (!Number.isFinite(raw)) return
                      const val = Math.max(0, Math.min(1, raw))
                      const next = [...draft.crop] as [number, number, number, number]
                      next[idx] = val
                      if (next[0] < next[2] && next[1] < next[3]) updateDraft({ crop: next })
                    }}
                    style={{
                      background: 'var(--bg-surface, #1e293b)',
                      color: 'inherit',
                      border: '1px solid var(--border-subtle, #334155)',
                      borderRadius: 6,
                      padding: '4px 6px',
                    }}
                  />
                </label>
              ))}
            </div>

            {/* Rotate CW & Flip */}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
              <Button
                size="sm"
                variant="default"
                onClick={() => updateDraft({ rotation_deg: (draft.rotation_deg + 90) % 360 })}
              >
                {`${t('bp.rotate90')} (${draft.rotation_deg}°)`}
              </Button>
              <Button
                size="sm"
                variant={draft.flip_x ? 'primary' : 'default'}
                onClick={() => updateDraft({ flip_x: !draft.flip_x })}
              >
                {t('bp.flipX')}
              </Button>
              <Button
                size="sm"
                variant={draft.flip_y ? 'primary' : 'default'}
                onClick={() => updateDraft({ flip_y: !draft.flip_y })}
              >
                {t('bp.flipY')}
              </Button>
            </div>

            {/* Known distance between A & B */}
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <span>{`${t('bp.anchorDistance')} (${lengthUnit})`}</span>
                <input
                  type="number"
                  step={0.1}
                  min={0.01}
                  defaultValue={draft.anchor_distance}
                  key={`${activeTab}-dist-${draft.anchor_distance}`}
                  onBlur={(e) => {
                    const v = Number(e.target.value)
                    if (Number.isFinite(v) && v > 0) updateDraft({ anchor_distance: v })
                  }}
                  style={{
                    background: 'var(--bg-surface, #1e293b)',
                    color: 'inherit',
                    border: '1px solid var(--border-subtle, #334155)',
                    borderRadius: 6,
                    padding: '4px 6px',
                  }}
                />
              </label>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <span>{t('bp.imageKind')}</span>
                <select
                  value={draft.image_kind}
                  onChange={(e) => updateDraft({ image_kind: e.target.value as BlueprintImageKind })}
                  style={{
                    background: 'var(--bg-surface, #1e293b)',
                    color: 'inherit',
                    border: '1px solid var(--border-subtle, #334155)',
                    borderRadius: 6,
                    padding: '4px 6px',
                  }}
                >
                  <option value="auto">{t('bp.kindAuto')}</option>
                  <option value="line_art">{t('bp.kindLineArt')}</option>
                  <option value="silhouette">{t('bp.kindSilhouette')}</option>
                </select>
              </label>
            </div>

            {/* Datum World Coordinates */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6 }}>
              {(['X', 'Y', 'Z'] as const).map((axis, idx) => (
                <label key={axis} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                  <span>{`${t('bp.datumWorld')} ${axis}`}</span>
                  <input
                    type="number"
                    step={0.1}
                    value={draft.datum_world[idx]}
                    onChange={(e) => {
                      const v = Number(e.target.value)
                      if (!Number.isFinite(v)) return
                      const next = [...draft.datum_world] as [number, number, number]
                      next[idx] = v
                      updateDraft({ datum_world: next })
                    }}
                    style={{
                      background: 'var(--bg-surface, #1e293b)',
                      color: 'inherit',
                      border: '1px solid var(--border-subtle, #334155)',
                      borderRadius: 6,
                      padding: '4px 6px',
                    }}
                  />
                </label>
              ))}
            </div>
          </div>
        </div>

        {/* Cross-view <= 3% consistency summary */}
        {consistency && consistency.checks.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', fontSize: 12 }}>
            <StatusPill tone={consistency.ok ? 'ok' : 'warn'}>
              {consistency.ok
                ? t('bp.consistencyOk')
                : t('bp.consistencyWarn', { pct: (consistency.max_mismatch_frac * 100).toFixed(1) })}
            </StatusPill>
            {consistency.warnings.map((w, i) => (
              <span key={i} style={{ color: '#fbbf24' }}>{w}</span>
            ))}
          </div>
        )}

        {error && (
          <div style={{ padding: 8, borderRadius: 6, background: 'rgba(239, 68, 68, 0.16)', color: '#fca5a5', fontSize: 12 }}>
            {error}
          </div>
        )}
        {notice && (
          <div style={{ padding: 8, borderRadius: 6, background: 'rgba(34, 197, 94, 0.16)', color: '#86efac', fontSize: 12 }}>
            {notice}
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
          <Button size="sm" variant="soft-danger" disabled={busy || !projectId} onClick={() => void handleClear()}>
            {t('bp.clearAll')}
          </Button>
          <div style={{ display: 'flex', gap: 8 }}>
            <Button size="sm" variant="ghost" onClick={onClose}>
              {t('bp.close')}
            </Button>
            <Button size="sm" variant="primary" disabled={busy || !projectId} onClick={() => void handleSaveAndApply()}>
              {t('bp.saveApply')}
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}
