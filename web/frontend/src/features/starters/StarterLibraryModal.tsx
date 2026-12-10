import { useEffect, useMemo, useState } from 'react'
import { useAgentStore } from '../../domain/agent/agentStore'
import { Button } from '../../design-system/primitives'
import { pickLocale, useLocale, useT, type I18nKey } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'
import {
  AIRFOIL_PRESETS,
  COMPONENT_DOMAINS,
  COMPONENT_REGIMES,
  type AirfoilPresetSummary,
  type ComponentDefinition,
  type ComponentDomain,
  type ComponentParam,
} from './componentCatalog.generated'
import {
  defaultComponentParams,
  paramSummary,
  validateComponentParams,
  type ComponentParamValues,
} from './componentParams'
import {
  applyAirfoilPreset,
  insertCatalogComponent,
  insertSavedComponent,
  openSavedComponentModel,
} from './componentInsert'
import {
  deleteSavedComponent,
  generatedComponentLibrary,
  listSavedComponents,
  loadComponentLibrary,
  type ComponentLibrarySnapshot,
  type SavedComponent,
} from './componentsClient'
import { ComponentSvgPreview } from './ComponentSvgPreview'
import {
  saveCurrentAsPersonalTemplate,
  starterConfigFor,
} from './starterRecipes'
import './componentLibrary.css'

type LibrarySection = 'airfoils' | 'references' | 'project' | 'personal' | ComponentDomain

type PendingLoad =
  | { kind: 'reference'; id: string; name: string }
  | { kind: 'saved'; id: string; name: string }

const DOMAIN_LABELS: Record<ComponentDomain, I18nKey> = {
  fuselage: 'starter.domain.fuselage',
  wing: 'starter.domain.wing',
  empennage: 'starter.domain.empennage',
  propulsion: 'starter.domain.propulsion',
  landing_gear: 'starter.domain.landingGear',
  payload: 'starter.domain.payload',
  cabin: 'starter.domain.cabin',
}

function isDomain(section: LibrarySection): section is ComponentDomain {
  return (COMPONENT_DOMAINS as readonly string[]).includes(section)
}

function MetaItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="component-lib-meta-item">
      <span className="component-lib-meta-label">{label}</span>
      <span className="component-lib-meta-value" title={value}>{value}</span>
    </div>
  )
}

function matchesRegime(regimes: string[], selected: string): boolean {
  return selected === 'all' || regimes.some((regime) => regime.toLowerCase() === selected.toLowerCase())
}

export function StarterLibraryModal() {
  const open = useLayoutStore((s) => s.starterLibraryOpen)
  const setOpen = useLayoutStore((s) => s.setStarterLibraryOpen)
  if (!open) return null
  return <StarterLibraryModalBody setOpen={setOpen} />
}

function StarterLibraryModalBody({ setOpen }: { setOpen: (open: boolean) => void }) {
  const t = useT()
  const locale = useLocale((s) => s.locale)
  const tree = useStore((s) => s.tree)
  const selectedId = useStore((s) => s.selectedId)
  const loadTree = useStore((s) => s.loadTree)
  const refitAll = useStore((s) => s.refitAll)
  const geomCount = tree?.geoms.length ?? 0
  const isDirty = Boolean(tree?.dirty)

  const [catalog, setCatalog] = useState<ComponentLibrarySnapshot>(generatedComponentLibrary)
  const [savedComponents, setSavedComponents] = useState<SavedComponent[]>([])
  const [section, setSection] = useState<LibrarySection>('airfoils')
  const [search, setSearch] = useState('')
  const [regime, setRegime] = useState('all')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [pendingLoad, setPendingLoad] = useState<PendingLoad | null>(null)

  const [selectedAirfoilId, setSelectedAirfoilId] = useState('')
  const [selectedComponentId, setSelectedComponentId] = useState('')
  const [selectedReferenceId, setSelectedReferenceId] = useState('')
  const [selectedSavedId, setSelectedSavedId] = useState('')
  const [deleteConfirmId, setDeleteConfirmId] = useState('')

  const [paramValues, setParamValues] = useState<ComponentParamValues>({})
  const [parentId, setParentId] = useState('')
  const [eta, setEta] = useState('0.5')
  const [pose, setPose] = useState<Record<string, string>>({})
  const [formError, setFormError] = useState<{ key: I18nKey; paramKey?: string } | null>(null)

  const [targetWingId, setTargetWingId] = useState('')
  const [stationScope, setStationScope] = useState<'all' | 'root' | 'custom'>('all')
  const [customStation, setCustomStation] = useState('0')
  const [savedParentId, setSavedParentId] = useState('')
  const [saveName, setSaveName] = useState('')

  const refreshSaved = async () => {
    setSavedComponents(await listSavedComponents())
  }

  useEffect(() => {
    let active = true
    void loadComponentLibrary().then((next) => {
      if (active) setCatalog(next)
    })
    void listSavedComponents().then((next) => {
      if (active) setSavedComponents(next)
    })
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) setOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [busy, setOpen])

  const regimes = useMemo(() => [...new Set(COMPONENT_REGIMES)], [])
  const wings = useMemo(
    () => (tree?.geoms ?? []).filter((geom) => geom.type.toUpperCase().includes('WING')),
    [tree?.geoms],
  )
  const selectedGeom = tree?.active.length
    ? tree.geoms.find((geom) => geom.id === tree.active[0]) ?? tree.geoms.find((geom) => geom.id === selectedId)
    : tree?.geoms.find((geom) => geom.id === selectedId)

  const selectedAirfoil = catalog.airfoils.find((item) => item.id === selectedAirfoilId) ?? catalog.airfoils[0]
  const selectedComponent = (isDomain(section)
    ? catalog.components.find((item) => item.id === selectedComponentId && item.domain === section)
    : undefined) ?? catalog.components.find((item) => item.domain === section)
  const selectedReference = catalog.references.find((item) => item.id === selectedReferenceId) ?? catalog.references[0]
  const savedSource = section === 'personal' ? 'personal' : 'project'
  const selectedSaved = savedComponents.find((item) => item.id === selectedSavedId && item.source === savedSource)
    ?? savedComponents.find((item) => item.source === savedSource)

  const parentCandidates = useMemo(() => {
    if (!selectedComponent) return []
    const accepted = new Set(selectedComponent.mount_interface.accepted_parent_types.map((type) => type.toUpperCase()))
    return (tree?.geoms ?? []).filter((geom) => accepted.has(geom.type.toUpperCase()))
  }, [selectedComponent, tree?.geoms])

  const componentFormKey = selectedComponent?.id ?? ''
  const [initializedFormKey, setInitializedFormKey] = useState('')
  if (initializedFormKey !== componentFormKey) {
    setInitializedFormKey(componentFormKey)
    if (!selectedComponent) {
      setParamValues({})
      setPose({})
    } else {
      setParamValues(defaultComponentParams(selectedComponent))
      const selectedType = selectedGeom?.type.toUpperCase() ?? ''
      const accepted = selectedComponent.mount_interface.accepted_parent_types.some((type) => type.toUpperCase() === selectedType)
      setParentId(accepted ? selectedGeom?.id ?? '' : '')
      setEta(String(selectedComponent.mount_interface.anchor_defaults.eta ?? 0.5))
      setPose({
        x: '0', y: '0', z: '0', rx: '0', ry: '0', rz: '0',
        ...Object.fromEntries(
          Object.entries(selectedComponent.mount_interface.anchor_defaults)
            .filter(([key, value]) => key !== 'eta' && typeof value === 'number' && Number.isFinite(value))
            .map(([key, value]) => [key, String(value)]),
        ),
      })
    }
    setFormError(null)
  }

  const effectiveTargetWingId = wings.some((geom) => geom.id === targetWingId) ? targetWingId : wings[0]?.id ?? ''

  const chooseSection = (next: LibrarySection) => {
    setSection(next)
    setSearch('')
    setRegime('all')
    setError('')
    setStatus('')
    setPendingLoad(null)
    setDeleteConfirmId('')
  }

  const normalizedSearch = search.trim().toLowerCase()
  const textMatches = (...values: Array<string | undefined>) =>
    !normalizedSearch || values.some((value) => value?.toLowerCase().includes(normalizedSearch))

  const visibleAirfoils = catalog.airfoils.filter((item) =>
    textMatches(item.id, item.name, item.category, item.source) && matchesRegime([item.regime], regime),
  )
  const visibleComponents = catalog.components.filter((item) =>
    (!isDomain(section) || item.domain === section) &&
    textMatches(item.id, pickLocale(item.name, locale), pickLocale(item.description, locale), item.domain) &&
    matchesRegime(item.regime, regime),
  )
  const visibleReferences = catalog.references.filter((item) =>
    textMatches(item.id, pickLocale(item.name, locale), item.configuration, item.license),
  )
  const visibleSaved = savedComponents.filter((item) =>
    item.source === (section === 'personal' ? 'personal' : 'project') &&
    textMatches(item.id, item.name, item.description, item.domain, item.path),
  )

  const clearFormError = () => setFormError(null)
  const setParam = (param: ComponentParam, value: number | string | boolean) => {
    setParamValues((current) => ({ ...current, [param.key]: value }))
    clearFormError()
  }

  const validatedComponentRequest = () => {
    if (!selectedComponent) return null
    const validated = validateComponentParams(selectedComponent, paramValues)
    if (!validated.ok) {
      setFormError({ key: validated.errorKey, paramKey: validated.paramKey })
      return null
    }
    const effectiveParent = parentCandidates.some((geom) => geom.id === parentId) ? parentId : ''
    const effectiveMode = effectiveParent ? selectedComponent.mount_interface.default_mode || 'free' : 'free'
    let etaValue: number | undefined
    if (effectiveParent && selectedComponent.mount_interface.anchor_defaults.eta !== undefined) {
      etaValue = Number(eta)
      if (!eta.trim() || !Number.isFinite(etaValue) || etaValue < 0 || etaValue > 1) {
        setFormError({ key: 'starter.invalidEta' })
        return null
      }
    }
    const freePose: Record<string, number> = {}
    if (!effectiveParent) {
      for (const [key, value] of Object.entries(pose)) {
        const numeric = Number(value)
        if (!value.trim() || !Number.isFinite(numeric)) {
          setFormError({ key: 'starter.invalidPose', paramKey: key })
          return null
        }
        freePose[key] = numeric
      }
    }
    setFormError(null)
    return { params: validated.params, parentId: effectiveParent, mode: effectiveMode, eta: etaValue, pose: freePose }
  }

  const componentErrorMessage = () => {
    if (!formError) return ''
    const param = selectedComponent?.params.find((item) => item.key === formError.paramKey)
    return t(formError.key, {
      param: param ? pickLocale(param.label, locale) : formError.paramKey ?? '',
      min: param?.min ?? '',
      max: param?.max ?? '',
    })
  }

  const handleInsertComponent = async () => {
    if (!selectedComponent) return
    const request = validatedComponentRequest()
    if (!request) return
    setBusy(true)
    setError('')
    setStatus('')
    try {
      const name = pickLocale(selectedComponent.name, locale)
      const result = await insertCatalogComponent(
        selectedComponent,
        request.params,
        { parentId: request.parentId, mode: request.mode, eta: request.eta, pose: request.pose },
        t('starter.checkpointInsert', { name }),
      )
      setStatus(t('starter.insertedPart', { name, count: result.geomIds.length }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const handleHandToAi = async () => {
    if (!selectedComponent) return
    const request = validatedComponentRequest()
    if (!request) return
    const agentState = useAgentStore.getState()
    if (agentState.runActive || agentState.stopping) {
      setError('AI is busy with an active run; wait for it to finish before handing off.')
      return
    }
    const pos = ['x', 'y', 'z'].map((key) => request.pose[key] ?? 0)
    const rot = ['rx', 'ry', 'rz'].map((key) => request.pose[key] ?? 0)
    const payload = {
      component_id: selectedComponent.id,
      params: request.params,
      parent: request.parentId || null,
      mount_mode: request.mode,
      anchor: { mode: request.mode, ...(request.eta !== undefined ? { eta: request.eta } : {}) },
      ...(!request.parentId && pos.some((v) => v !== 0) ? { position: pos } : {}),
      ...(!request.parentId && rot.some((v) => v !== 0) ? { rotation: rot } : {}),
    }
    const prompt = `${t('starter.aiHandoff')}\n${JSON.stringify(payload)}`
    useLayoutStore.getState().focusAi()
    const sent = await agentState.sendTurn(prompt)
    if (!sent) {
      setError('Could not send handoff to AI; ensure a project and session are active.')
      return
    }
    setOpen(false)
  }

  const handleApplyAirfoil = async () => {
    if (!selectedAirfoil) return
    if (!effectiveTargetWingId || !wings.some((geom) => geom.id === effectiveTargetWingId)) {
      setError(t('starter.noWingTarget'))
      return
    }
    let stations: 'all' | number[] = 'all'
    if (stationScope === 'root') stations = [0]
    if (stationScope === 'custom') {
      const value = Number(customStation)
      if (!customStation.trim() || !Number.isInteger(value) || value < 0) {
        setError(t('starter.invalidStation'))
        return
      }
      stations = [value]
    }
    setBusy(true)
    setError('')
    setStatus('')
    try {
      const preset = AIRFOIL_PRESETS[selectedAirfoil.id] ?? selectedAirfoil
      await applyAirfoilPreset(
        preset,
        effectiveTargetWingId,
        stations,
        t('starter.checkpointAirfoil', { name: selectedAirfoil.name }),
      )
      setStatus(t('starter.airfoilApplied', { name: selectedAirfoil.name }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const executePendingLoad = async () => {
    if (!pendingLoad) return
    const pending = pendingLoad
    setPendingLoad(null)
    setBusy(true)
    setError('')
    try {
      if (pending.kind === 'reference') {
        const config = starterConfigFor(pending.id)
        if (!config) throw new Error(t('starter.referenceUnavailable'))
        await config.build()
        await loadTree()
        refitAll()
      } else {
        const component = savedComponents.find((item) => item.id === pending.id)
        if (!component) throw new Error(t('starter.savedComponentMissing'))
        await openSavedComponentModel(component)
      }
      setOpen(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const requestReferenceLoad = (reference: typeof catalog.references[number]) => {
    const name = pickLocale(reference.name, locale)
    if (isDirty && geomCount > 0) setPendingLoad({ kind: 'reference', id: reference.id, name })
    else void executeReferenceLoad(reference.id)
  }

  const executeReferenceLoad = async (id: string) => {
    const config = starterConfigFor(id)
    if (!config) {
      setError(t('starter.referenceUnavailable'))
      return
    }
    setBusy(true)
    setError('')
    try {
      await config.build()
      await loadTree()
      refitAll()
      setOpen(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const requestSavedOpen = (component: SavedComponent) => {
    if (isDirty && geomCount > 0) setPendingLoad({ kind: 'saved', id: component.id, name: component.name })
    else void executeSavedOpen(component)
  }

  const executeSavedOpen = async (component: SavedComponent) => {
    setBusy(true)
    setError('')
    try {
      await openSavedComponentModel(component)
      setOpen(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const handleInsertSavedComponent = async (component: SavedComponent, parent: string | null) => {
    setBusy(true)
    setError('')
    setStatus('')
    try {
      const result = await insertSavedComponent(
        component,
        parent,
        t('starter.checkpointInsert', { name: component.name }),
      )
      setStatus(t('starter.insertedPart', { name: component.name, count: result.geomIds.length }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const handleInsertSaved = async () => {
    if (!selectedSaved) return
    const validParent = savedParentId && (tree?.geoms ?? []).some((g) => g.id === savedParentId)
      ? savedParentId
      : null
    await handleInsertSavedComponent(selectedSaved, validParent)
  }

  const handleDeleteSavedTarget = async (target: SavedComponent) => {
    setBusy(true)
    setError('')
    try {
      await deleteSavedComponent(target)
      setDeleteConfirmId('')
      setStatus(t('starter.deletedComponent', { name: target.name }))
      await refreshSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteSaved = async () => {
    if (!selectedSaved) return
    await handleDeleteSavedTarget(selectedSaved)
  }

  const handleSavePersonal = async () => {
    if (!geomCount) {
      setError(t('starter.errEmptyModel'))
      return
    }
    setBusy(true)
    setError('')
    try {
      const saved = await saveCurrentAsPersonalTemplate(saveName || `template_${Date.now()}`)
      setSaveName('')
      await refreshSaved()
      setStatus(t('starter.savedTemplate', { name: saved.name }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const renderSetBadges = (definition: ComponentDefinition) => (
    <div className="component-lib-badges">
      <span className={`component-lib-badge${definition.sets.oml ? ' is-on' : ''}`}>{t('starter.oml')}</span>
      <span className={`component-lib-badge${definition.sets.lifting ? ' is-on' : ''}`}>{t('starter.lifting')}</span>
      <span className={`component-lib-badge${definition.sets.packaging ? ' is-on' : ''}`}>{t('starter.packaging')}</span>
    </div>
  )

  const renderComponentCard = (definition: ComponentDefinition) => (
    <button
      type="button"
      key={definition.id}
      className={`component-lib-card${definition.id === selectedComponent?.id ? ' is-selected' : ''}`}
      data-testid={`starter-component-${definition.id}`}
      onClick={() => setSelectedComponentId(definition.id)}
    >
      <ComponentSvgPreview svgKind={definition.svg_kind} domain={definition.domain} />
      <div className="component-lib-card-body">
        <span className="component-lib-card-kicker">{t(DOMAIN_LABELS[definition.domain])} · {definition.provenance.split('+')[0].trim()}</span>
        <span className="component-lib-card-title">{pickLocale(definition.name, locale)}</span>
        <span className="component-lib-card-desc">{pickLocale(definition.description, locale)}</span>
        {renderSetBadges(definition)}
        <div className="component-lib-key-params">
          {definition.params.slice(0, 4).map((param) => (
            <span className="component-lib-key-param" key={param.key}>
              {pickLocale(param.label, locale)}
              <strong>{paramSummary(param, param.default)}</strong>
            </span>
          ))}
        </div>
      </div>
    </button>
  )

  const renderParamField = (param: ComponentParam) => {
    const value = paramValues[param.key] ?? param.default
    const label = pickLocale(param.label, locale)
    return (
      <label className="component-lib-field" key={param.key}>
        <span className="component-lib-field-label">
          <span>{label}</span>
          {param.unit && <span className="component-lib-card-kicker">{param.unit}</span>}
        </span>
        {param.type === 'boolean' ? (
          <input
            className="component-lib-checkbox"
            data-component-param={param.key}
            type="checkbox"
            checked={Boolean(value)}
            onChange={(event) => setParam(param, event.target.checked)}
          />
        ) : param.type === 'select' ? (
          <select
            className="component-lib-select"
            data-component-param={param.key}
            value={String(value)}
            onChange={(event) => {
              const option = param.options?.find((item) => String(item.value) === event.target.value)
              setParam(param, option?.value ?? event.target.value)
            }}
          >
            {param.options?.map((option) => (
              <option key={String(option.value)} value={String(option.value)}>{pickLocale(option.label, locale)}</option>
            ))}
          </select>
        ) : (
          <input
            className="component-lib-input"
            data-component-param={param.key}
            type="number"
            value={typeof value === 'number' || typeof value === 'string' ? value : ''}
            min={param.min}
            max={param.max}
            step={param.step ?? 'any'}
            onChange={(event) => setParam(param, event.target.value === '' ? '' : Number(event.target.value))}
          />
        )}
      </label>
    )
  }

  const renderAirfoilDetails = (airfoil: AirfoilPresetSummary) => {
    const preset = AIRFOIL_PRESETS[airfoil.id] ?? airfoil
    return (
      <>
        <ComponentSvgPreview airfoil={preset} />
        <div className="component-lib-detail-head">
          <h3 className="component-lib-detail-title">{airfoil.name}</h3>
          <p className="component-lib-detail-desc">{airfoil.source}</p>
        </div>
        <div className="component-lib-detail-meta">
          <MetaItem label={t('starter.maxThickness')} value={`${(airfoil.max_thickness * 100).toFixed(1)}%`} />
          <MetaItem label={t('starter.maxCamber')} value={`${(airfoil.max_camber * 100).toFixed(1)}%`} />
          <MetaItem label={t('starter.category')} value={airfoil.category} />
          <MetaItem label={t('starter.regime')} value={airfoil.regime} />
        </div>
        <div className="component-lib-section">
          <h4 className="component-lib-section-title">{t('starter.targetWing')}</h4>
          <label className="component-lib-field">
            <select
              className="component-lib-select"
              data-testid="starter-airfoil-target"
              value={effectiveTargetWingId}
              onChange={(event) => setTargetWingId(event.target.value)}
              disabled={!wings.length}
            >
              {!wings.length && <option value="">{t('starter.noWingTarget')}</option>}
              {wings.map((geom) => <option key={geom.id} value={geom.id}>{geom.name}</option>)}
            </select>
          </label>
          <label className="component-lib-field">
            <span className="component-lib-field-label">{t('starter.stationScope')}</span>
            <select
              className="component-lib-select"
              value={stationScope}
              onChange={(event) => setStationScope(event.target.value as typeof stationScope)}
            >
              <option value="all">{t('starter.scopeAll')}</option>
              <option value="root">{t('starter.scopeRoot')}</option>
              <option value="custom">{t('starter.scopeCustom')}</option>
            </select>
          </label>
          {stationScope === 'custom' && (
            <label className="component-lib-field">
              <span className="component-lib-field-label">{t('starter.stationIndex')}</span>
              <input
                className="component-lib-input"
                type="number"
                min="0"
                step="1"
                value={customStation}
                onChange={(event) => setCustomStation(event.target.value)}
              />
            </label>
          )}
          <Button
            variant="accent"
            size="sm"
            className="component-lib-action-full"
            disabled={busy || !effectiveTargetWingId}
            data-testid="starter-apply-airfoil"
            onClick={() => void handleApplyAirfoil()}
          >
            {t('starter.applyAirfoil')}
          </Button>
        </div>
      </>
    )
  }

  const renderComponentDetails = (definition: ComponentDefinition) => {
    return (
      <>
        <ComponentSvgPreview svgKind={definition.svg_kind} domain={definition.domain} />
        <div className="component-lib-detail-head">
          <h3 className="component-lib-detail-title">{pickLocale(definition.name, locale)}</h3>
          <p className="component-lib-detail-desc">{pickLocale(definition.description, locale)}</p>
          {renderSetBadges(definition)}
        </div>
        <div className="component-lib-detail-meta">
          <MetaItem label={t('starter.version')} value={definition.version} />
          <MetaItem label={t('starter.provenance')} value={definition.provenance} />
        </div>
        <div className="component-lib-section">
          <h4 className="component-lib-section-title">{t('starter.parameters')}</h4>
          {definition.params.map(renderParamField)}
          {formError && <div className="files-banner is-error" role="alert">{componentErrorMessage()}</div>}
        </div>
        <div className="component-lib-section">
          <h4 className="component-lib-section-title">{t('starter.mountInterface')}</h4>
          <label className="component-lib-field">
            <span className="component-lib-field-label">{t('starter.parent')}</span>
            <select
              className="component-lib-select"
              data-testid="starter-component-parent"
              value={parentId}
              onChange={(event) => {
                setParentId(event.target.value)
                clearFormError()
              }}
            >
              <option value="">{t('starter.freePose')}</option>
              {parentCandidates.map((geom) => <option key={geom.id} value={geom.id}>{geom.name}</option>)}
            </select>
          </label>
          <label className="component-lib-field">
            <span className="component-lib-field-label">{t('starter.mountMode')}</span>
            <select
              className="component-lib-select"
              value={parentId ? definition.mount_interface.default_mode : 'free'}
              disabled
            >
              <option value="free">{t('starter.modeFree')}</option>
              {definition.mount_interface.default_mode !== 'free' && (
                <option value={definition.mount_interface.default_mode}>
                  {t('starter.modeMount', { mode: definition.mount_interface.default_mode })}
                </option>
              )}
            </select>
          </label>
          {parentId && definition.mount_interface.anchor_defaults.eta !== undefined && (
            <label className="component-lib-field">
              <span className="component-lib-field-label">{t('starter.eta')}</span>
              <input
                className="component-lib-input"
                type="number"
                min="0"
                max="1"
                step="0.01"
                value={eta}
                onChange={(event) => {
                  setEta(event.target.value)
                  clearFormError()
                }}
              />
            </label>
          )}
          {!parentId && Object.keys(pose).map((key) => (
            <label className="component-lib-field" key={key}>
              <span className="component-lib-field-label">{key}</span>
              <input
                className="component-lib-input"
                type="number"
                step="any"
                value={pose[key]}
                onChange={(event) => {
                  setPose((current) => ({ ...current, [key]: event.target.value }))
                  clearFormError()
                }}
              />
            </label>
          ))}
        </div>
        <div className="component-lib-actions">
          <Button
            variant="accent"
            size="sm"
            disabled={busy}
            data-testid={`starter-insert-${definition.id}`}
            onClick={() => void handleInsertComponent()}
          >
            {t('starter.insert')}
          </Button>
          <Button variant="subtle" size="sm" disabled={busy} onClick={() => void handleHandToAi()}>
            {t('starter.handToAi')}
          </Button>
        </div>
      </>
    )
  }

  const renderReferenceDetails = (reference: typeof catalog.references[number]) => (
    <>
      <ComponentSvgPreview svgKind="aircraft" />
      <div className="component-lib-detail-head">
        <h3 className="component-lib-detail-title">{pickLocale(reference.name, locale)}</h3>
        <p className="component-lib-detail-desc">{reference.configuration}</p>
      </div>
      <div className="component-lib-detail-meta">
        <MetaItem label={t('starter.span')} value={`${reference.span_m} m`} />
        <MetaItem label={t('starter.length')} value={`${reference.length_m} m`} />
        <MetaItem label={t('starter.parts')} value={String(reference.parts)} />
        <MetaItem label={t('starter.license')} value={reference.license} />
      </div>
      <a className="component-lib-license" href={reference.license_url} target="_blank" rel="noreferrer">
        {t('starter.license')}
      </a>
      <div className="component-lib-actions">
        <Button variant="accent" size="sm" disabled={busy} onClick={() => requestReferenceLoad(reference)}>
          {t('starter.loadReference')}
        </Button>
      </div>
    </>
  )

  const renderSavedCard = (component: SavedComponent) => (
    <div
      key={component.id}
      role="button"
      tabIndex={0}
      className={`component-lib-card${component.id === selectedSavedId ? ' is-selected' : ''}`}
      data-testid={`starter-saved-${component.id}`}
      onClick={() => setSelectedSavedId(component.id)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') setSelectedSavedId(component.id)
      }}
    >
      <ComponentSvgPreview svgKind={component.domain ?? 'vsp3'} domain={component.domain} />
      <div className="component-lib-card-body">
        <span className="component-lib-card-kicker">{component.path ?? component.source}</span>
        <span className="component-lib-card-title">{component.name}</span>
        {component.description && <span className="component-lib-card-desc">{component.description}</span>}
        <div className="component-lib-badges">
          <span className="component-lib-badge">{component.domain ? t(DOMAIN_LABELS[component.domain]) : component.source}</span>
          {component.scope && <span className="component-lib-badge">{t(component.scope === 'branch' ? 'starter.scopeBranch' : 'starter.scopeModel')}</span>}
        </div>
      </div>
      <div className="component-lib-card-actions">
        <Button
          variant="subtle"
          size="xs"
          disabled={busy}
          onClick={(event) => {
            event.stopPropagation()
            setSelectedSavedId(component.id)
            setSavedParentId(selectedGeom?.id ?? '')
            void handleInsertSavedComponent(component, selectedGeom?.id ?? null)
          }}
        >
          {t('starter.insertChild')}
        </Button>
        <Button
          variant="ghost"
          size="xs"
          disabled={busy}
          onClick={(event) => {
            event.stopPropagation()
            setDeleteConfirmId(component.id)
          }}
        >
          {t('starter.delete')}
        </Button>
      </div>
      {deleteConfirmId === component.id && (
        <div className="component-lib-inline-confirm" onClick={(event) => event.stopPropagation()}>
          <p>{t('starter.deleteConfirm', { name: component.name })}</p>
          <div className="component-lib-card-actions">
            <Button variant="ghost" size="xs" disabled={busy} onClick={() => setDeleteConfirmId('')}>{t('starter.cancel')}</Button>
            <Button
              variant="soft-danger"
              size="xs"
              disabled={busy}
              onClick={() => {
                setSelectedSavedId(component.id)
                void handleDeleteSavedTarget(component)
              }}
            >
              {t('starter.delete')}
            </Button>
          </div>
        </div>
      )}
    </div>
  )

  const renderSavedDetails = (component: SavedComponent) => (
    <>
      <ComponentSvgPreview svgKind={component.domain ?? 'vsp3'} domain={component.domain} />
      <div className="component-lib-detail-head">
        <h3 className="component-lib-detail-title">{component.name}</h3>
        <p className="component-lib-detail-desc">{component.description ?? component.path ?? component.source}</p>
      </div>
      <div className="component-lib-detail-meta">
        <MetaItem label={t('starter.source')} value={t(component.source === 'personal' ? 'starter.savedSourcePersonal' : 'starter.savedSourceProject')} />
        <MetaItem label={t('starter.size')} value={`${((component.size ?? 0) / 1024).toFixed(1)} KB`} />
        {component.domain && <MetaItem label={t('starter.category')} value={t(DOMAIN_LABELS[component.domain])} />}
        {component.scope && <MetaItem label={t('starter.scope')} value={t(component.scope === 'branch' ? 'starter.scopeBranch' : 'starter.scopeModel')} />}
      </div>
      <label className="component-lib-field">
        <span className="component-lib-field-label">{t('starter.parent')}</span>
        <select className="component-lib-select" value={savedParentId} onChange={(event) => setSavedParentId(event.target.value)}>
          <option value="">{t('starter.freePose')}</option>
          {(tree?.geoms ?? []).map((geom) => <option key={geom.id} value={geom.id}>{geom.name}</option>)}
        </select>
      </label>
      <div className="component-lib-actions">
        <Button variant="accent" size="sm" disabled={busy} onClick={() => void handleInsertSaved()}>{t('starter.insertChild')}</Button>
        <Button variant="subtle" size="sm" disabled={busy} onClick={() => requestSavedOpen(component)}>{t('starter.openNew')}</Button>
        <Button variant="soft-danger" size="sm" disabled={busy} onClick={() => setDeleteConfirmId(component.id)}>{t('starter.delete')}</Button>
      </div>
      {deleteConfirmId === component.id && (
        <div className="component-lib-inline-confirm">
          <p>{t('starter.deleteConfirm', { name: component.name })}</p>
          <div className="component-lib-card-actions">
            <Button variant="ghost" size="xs" disabled={busy} onClick={() => setDeleteConfirmId('')}>{t('starter.cancel')}</Button>
            <Button variant="soft-danger" size="xs" disabled={busy} onClick={() => void handleDeleteSaved()}>{t('starter.delete')}</Button>
          </div>
        </div>
      )}
    </>
  )

  const showRegimes = section === 'airfoils' || isDomain(section)
  const showPersonalSave = section === 'personal'

  return (
    <div
      className="studio-modal-backdrop component-lib-backdrop"
      onPointerDown={(event) => {
        if (event.target === event.currentTarget && !busy) setOpen(false)
      }}
    >
      <div
        className="studio-modal component-lib-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('starter.modalAria')}
        aria-busy={busy}
        data-testid="starter-library-modal"
        onPointerDown={(event) => event.stopPropagation()}
      >
        <div className="studio-modal-head component-lib-head">
          <div className="component-lib-title">
            <h2>{t('starter.modalTitle')}</h2>
            <span className="component-lib-source">{t(catalog.source === 'server' ? 'starter.sourceServer' : 'starter.sourceGenerated')}</span>
          </div>
          <Button variant="ghost" size="xs" iconOnly disabled={busy} aria-label={t('starter.close')} onClick={() => setOpen(false)}>✕</Button>
        </div>

        {error && <div className="files-banner is-error component-lib-status" role="alert">{error}</div>}
        {status && <div className="files-banner component-lib-status" role="status" data-testid="starter-status">{status}</div>}
        {pendingLoad && (
          <div className="component-lib-inline-confirm component-lib-confirm-banner" role="alert" data-testid="starter-dirty-confirm">
            <p>{t('starter.dirtyConfirm', { name: pendingLoad.name })}</p>
            <div className="component-lib-card-actions">
              <Button variant="ghost" size="xs" disabled={busy} onClick={() => setPendingLoad(null)}>{t('starter.cancel')}</Button>
              <Button variant="accent" size="xs" disabled={busy} data-testid="starter-dirty-confirm-btn" onClick={() => void executePendingLoad()}>
                {t('starter.replaceAndLoad')}
              </Button>
            </div>
          </div>
        )}

        <div className={`studio-modal-body component-lib-body${busy ? ' component-lib-busy' : ''}`}>
          <nav className="component-lib-nav" aria-label={t('starter.libraryNav')}>
            <button type="button" className={`component-lib-nav-item${section === 'airfoils' ? ' is-active' : ''}`} onClick={() => chooseSection('airfoils')}>
              <span>{t('starter.airfoils')}</span><span className="component-lib-nav-count">{catalog.airfoils.length}</span>
            </button>
            <div className="component-lib-nav-group">
              <div className="component-lib-nav-label">{t('starter.engineeringDomains')}</div>
              {COMPONENT_DOMAINS.map((domain) => (
                <button
                  type="button"
                  key={domain}
                  className={`component-lib-nav-item${section === domain ? ' is-active' : ''}`}
                  data-testid={`starter-domain-${domain}`}
                  onClick={() => chooseSection(domain)}
                >
                  <span>{t(DOMAIN_LABELS[domain])}</span>
                  <span className="component-lib-nav-count">{catalog.components.filter((item) => item.domain === domain).length}</span>
                </button>
              ))}
            </div>
            <div className="component-lib-nav-group">
              <div className="component-lib-nav-label">{t('starter.models')}</div>
              <button type="button" className={`component-lib-nav-item${section === 'references' ? ' is-active' : ''}`} onClick={() => chooseSection('references')}>
                <span>{t('starter.referenceAircraft')}</span><span className="component-lib-nav-count">{catalog.references.length}</span>
              </button>
              <button type="button" className={`component-lib-nav-item${section === 'project' ? ' is-active' : ''}`} onClick={() => chooseSection('project')}>
                <span>{t('starter.projectComponents')}</span><span className="component-lib-nav-count">{savedComponents.filter((item) => item.source === 'project').length}</span>
              </button>
              <button type="button" className={`component-lib-nav-item${section === 'personal' ? ' is-active' : ''}`} onClick={() => chooseSection('personal')}>
                <span>{t('starter.personalComponents')}</span><span className="component-lib-nav-count">{savedComponents.filter((item) => item.source === 'personal').length}</span>
              </button>
            </div>
          </nav>

          <main className="component-lib-main">
            <div className="component-lib-toolbar">
              <label className="component-lib-search">
                <span aria-hidden="true">⌕</span>
                <input
                  type="search"
                  autoFocus
                  value={search}
                  placeholder={t('starter.searchPlaceholder')}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </label>
              {showRegimes && (
                <div className="component-lib-regimes" aria-label={t('starter.regime')}>
                  <button type="button" className={`component-lib-regime${regime === 'all' ? ' is-active' : ''}`} onClick={() => setRegime('all')}>{t('starter.regimeAll')}</button>
                  {regimes.map((item) => (
                    <button
                      type="button"
                      key={item}
                      className={`component-lib-regime${regime === item ? ' is-active' : ''}`}
                      onClick={() => setRegime(item)}
                    >
                      {item}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="component-lib-results" data-testid="starter-results">
              {showPersonalSave && (
                <div className="component-lib-save-form">
                  <div className="component-lib-save-row">
                    <input
                      className="component-lib-input"
                      value={saveName}
                      placeholder={t('starter.templateNamePlaceholder')}
                      onChange={(event) => setSaveName(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter') void handleSavePersonal()
                      }}
                    />
                    <Button variant="accent" size="xs" disabled={busy || !geomCount} onClick={() => void handleSavePersonal()}>
                      {t('starter.saveCurrentModel')}
                    </Button>
                  </div>
                </div>
              )}

              {section === 'airfoils' && visibleAirfoils.map((airfoil) => (
                <button
                  type="button"
                  key={airfoil.id}
                  className={`component-lib-card${airfoil.id === selectedAirfoil?.id ? ' is-selected' : ''}`}
                  data-testid={`starter-airfoil-${airfoil.id}`}
                  onClick={() => setSelectedAirfoilId(airfoil.id)}
                >
                  <ComponentSvgPreview airfoil={AIRFOIL_PRESETS[airfoil.id] ?? airfoil} />
                  <div className="component-lib-card-body">
                    <span className="component-lib-card-kicker">{airfoil.category} · {airfoil.source}</span>
                    <span className="component-lib-card-title">{airfoil.name}</span>
                    <div className="component-lib-badges">
                      <span className="component-lib-badge">t/c {(airfoil.max_thickness * 100).toFixed(1)}%</span>
                      <span className="component-lib-badge">{t('starter.maxCamber')} {(airfoil.max_camber * 100).toFixed(1)}%</span>
                    </div>
                  </div>
                </button>
              ))}

              {isDomain(section) && visibleComponents.map(renderComponentCard)}

              {section === 'references' && visibleReferences.map((reference) => (
                <button
                  type="button"
                  key={reference.id}
                  className={`component-lib-card${reference.id === selectedReference?.id ? ' is-selected' : ''}`}
                  data-testid={`starter-reference-${reference.id}`}
                  onClick={() => setSelectedReferenceId(reference.id)}
                >
                  <ComponentSvgPreview svgKind="aircraft" />
                  <div className="component-lib-card-body">
                    <span className="component-lib-card-kicker">{reference.configuration}</span>
                    <span className="component-lib-card-title">{pickLocale(reference.name, locale)}</span>
                    <div className="component-lib-badges">
                      <span className="component-lib-badge">{reference.span_m} m</span>
                      <span className="component-lib-badge">{reference.parts} {t('starter.parts').toLowerCase()}</span>
                      <span className="component-lib-badge">{reference.license}</span>
                    </div>
                  </div>
                </button>
              ))}

              {(section === 'project' || section === 'personal') && visibleSaved.map(renderSavedCard)}

              {((section === 'airfoils' && !visibleAirfoils.length) ||
                (isDomain(section) && !visibleComponents.length) ||
                (section === 'references' && !visibleReferences.length) ||
                ((section === 'project' || section === 'personal') && !visibleSaved.length)) && (
                <div className="component-lib-empty">
                  {section === 'project'
                    ? t('starter.noProjectComponents')
                    : section === 'personal'
                      ? t('starter.noPersonalTemplates')
                      : t('starter.noResults')}
                </div>
              )}
            </div>
          </main>

          <aside className="component-lib-details" aria-label={t('starter.details')}>
            {section === 'airfoils' && (selectedAirfoil
              ? renderAirfoilDetails(selectedAirfoil)
              : <div className="component-lib-empty">{t('starter.detailsEmpty')}</div>)}
            {isDomain(section) && (selectedComponent
              ? renderComponentDetails(selectedComponent)
              : <div className="component-lib-empty">{t('starter.detailsEmpty')}</div>)}
            {section === 'references' && (selectedReference
              ? renderReferenceDetails(selectedReference)
              : <div className="component-lib-empty">{t('starter.detailsEmpty')}</div>)}
            {(section === 'project' || section === 'personal') && (selectedSaved
              ? renderSavedDetails(selectedSaved)
              : <div className="component-lib-empty">{t('starter.detailsEmpty')}</div>)}
          </aside>
        </div>
      </div>
    </div>
  )
}
