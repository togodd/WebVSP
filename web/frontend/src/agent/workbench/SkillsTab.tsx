import { useState } from 'react'
import { MarkdownPreviewModal } from '../../components/MarkdownViewer'
import { CadIcon } from '../../components/CadIcon'
import { agent3, type A3Skill } from './api3'
import {
  builtinSkillTitle,
  isBuiltinSkill,
  isReservedSkillName,
  isValidSkillName,
  skillStatus,
  visibleSkills,
  type Localize,
} from './resourcePanel'
import type { AgentThreadController } from './useAgentThread'

type SkillPreviewData = Awaited<ReturnType<typeof agent3.skillContent>>

function SkillPreview({ skill, projectId, l, onClose }: {
  skill: SkillPreviewData
  projectId: string
  l: Localize
  onClose: () => void
}) {
  const [reference, setReference] = useState<{ path: string; body: string }>()
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  const open = async (path: string) => {
    setFailed(false)
    setLoading(true)
    try {
      setReference(await agent3.skillReference(projectId, skill.id, path))
    } catch {
      setFailed(true)
    } finally {
      setLoading(false)
    }
  }
  return <MarkdownPreviewModal title={skill.builtin ? builtinSkillTitle(skill.name, l) : skill.name}
    subtitle={reference?.path ?? (skill.readonly ? l('只读', 'Read-only') : undefined)}
    content={reference?.body ?? skill.body} plainText={reference?.path.toLowerCase().endsWith('.txt')} onClose={onClose}
    references={skill.references.length > 0 ? <>
      <button type="button" className="cad-md-button" disabled={loading} aria-pressed={!reference}
        onClick={() => { setReference(undefined); setFailed(false) }}>{l('正文', 'Main document')}</button>
      {skill.references.map(path => <button key={path} type="button" className="cad-md-button" disabled={loading}
        aria-pressed={reference?.path === path} onClick={() => void open(path)}>{path}</button>)}
      {(loading || failed) && <span role="status">{loading ? l('加载中…', 'Loading…') : l('读取失败', 'Read failed')}</span>}
    </> : undefined} />
}

export function SkillsTab({ controller }: { controller: AgentThreadController }) {
  const { projectId, l, setError, resource, refreshResources, pickFile, upload } = controller
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [body, setBody] = useState('')
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')
  const [preview, setPreview] = useState<SkillPreviewData | null>(null)
  const [confirming, setConfirming] = useState('')
  const [busy, setBusy] = useState('')
  const skills = visibleSkills(resource.skills)
  const custom = skills.filter((item) => !isBuiltinSkill(item))
  const builtin = skills.filter((item) => isBuiltinSkill(item))
  const nameInvalid = !name.trim() ? ''
    : !isValidSkillName(name.trim()) ? l('需为 2–64 位小写 kebab-case，例如 uav-sizing-rules', 'Use 2–64 lowercase kebab-case characters, e.g. uav-sizing-rules')
      : isReservedSkillName(name.trim(), skills) ? l('该名称属于系统内置方法，请换一个名称', 'That name belongs to a system method; choose another')
        : ''
  const canSave = !nameInvalid && Boolean(name.trim()) && Boolean(description.trim()) && Boolean(body.trim()) && !saving

  const view = async (skill: A3Skill) => {
    if (!projectId) return
    setBusy(skill.id)
    try {
      setPreview(await agent3.skillContent(projectId, skill.id))
    } catch (caught) {
      setError(String(caught))
    } finally {
      setBusy('')
    }
  }

  const save = async () => {
    if (!projectId || !canSave) return
    setSaving(true)
    setFormError('')
    try {
      await agent3.createSkill(projectId, {
        name: name.trim(),
        description: description.trim(),
        body,
        auto_enable: true,
      })
      setName('')
      setDescription('')
      setBody('')
      setCreating(false)
      await refreshResources()
    } catch (caught) {
      setFormError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setSaving(false)
    }
  }

  const toggle = async (skill: A3Skill) => {
    if (!projectId) return
    setBusy(skill.id)
    try {
      await agent3.toggleSkill(projectId, skill.id, !skill.enabled)
      await refreshResources()
    } catch (caught) {
      setError(String(caught))
    } finally {
      setBusy('')
    }
  }

  const remove = async (skill: A3Skill) => {
    if (!projectId) return
    setBusy(skill.id)
    try {
      await agent3.deleteSkill(projectId, skill.id)
      setConfirming('')
      setPreview(current => current?.id === skill.id ? null : current)
      await refreshResources()
    } catch (caught) {
      setError(String(caught))
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="wb-res-pane" data-testid="skills-tab">
      <section className="wb-res-section" data-testid="skills-custom-section">
        <div className="wb-res-section-head">
          <div>
            <b>{l('自定义 Skills', 'Custom skills')}</b>
          </div>
          <div className="wb-actions">
            <button className="wb-primary" data-testid="wb-create-skill" onClick={() => setCreating((value) => !value)}>
              <CadIcon name="plus" /> {l('新建 Skill', 'New skill')}
            </button>
            <button className="wb-ghost" data-testid="wb-upload-skill" onClick={() => pickFile('skill')}>
              {l('上传 .md / .zip', 'Upload .md / .zip')}
            </button>
          </div>
        </div>

        {upload?.kind === 'skill' && (
          <p className={`wb-res-upload-status ${upload.phase}`} role="status">
            {upload.phase === 'uploading' && l(`正在上传 ${upload.file.name}…`, `Uploading ${upload.file.name}…`)}
            {upload.phase === 'done' && upload.message}
            {upload.phase === 'failed' && l(`上传失败：${upload.message ?? ''}`, `Upload failed: ${upload.message ?? ''}`)}
          </p>
        )}

        {creating && (
          <form className="wb-skill-form" data-testid="wb-skill-form" onSubmit={(event) => {
            event.preventDefault()
            void save()
          }}>
            <label>
              <span>{l('名称', 'Name')}</span>
              <input
                data-testid="wb-skill-name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="uav-sizing-rules"
                spellCheck={false}
                autoComplete="off"
              />
            </label>
            {nameInvalid && <p className="wb-form-error">{nameInvalid}</p>}
            <label>
              <span>{l('适用场景', 'When to use')}</span>
              <input
                data-testid="wb-skill-description"
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
            </label>
            <label>
              <span>{l('方法正文（Markdown）', 'Method body (Markdown)')}</span>
              <textarea
                data-testid="wb-skill-body"
                value={body}
                onChange={(event) => setBody(event.target.value)}
                rows={5}
              />
            </label>
            {formError && <p className="wb-form-error" role="alert">{formError}</p>}
            <div className="wb-actions">
              <button className="wb-primary" type="submit" data-testid="wb-skill-save" disabled={!canSave}>
                {saving ? l('保存中…', 'Saving…') : l('保存并启用', 'Save and enable')}
              </button>
              <button className="wb-ghost" type="button" onClick={() => {
                setCreating(false)
                setFormError('')
              }}>
                {l('取消', 'Cancel')}
              </button>
            </div>
          </form>
        )}

        <ul className="wb-list wb-skill-list">
          {custom.map((skill) => {
            const enabled = Boolean(skill.enabled)
            return (
              <li key={skill.id} className="wb-skill-card" data-testid="custom-skill-card">
                <div className="wb-skill-card-head">
                  <b>{skill.name}</b>
                  <span className={`wb-badge ${enabled ? 'ok' : 'off'}`}>{skillStatus(skill, l)}</span>
                </div>
                <p>{skill.description || l('未填写适用场景', 'No description')}</p>
                <div className="wb-actions">
                  <button className="wb-ghost" disabled={busy === skill.id} onClick={() => void view(skill)}>
                    {l('查看', 'View')}
                  </button>
                  <button className="wb-ghost" data-testid="wb-skill-toggle" disabled={busy === skill.id} onClick={() => void toggle(skill)}>
                    {enabled ? l('停用', 'Disable') : l('启用', 'Enable')}
                  </button>
                  {confirming === skill.id ? (
                    <>
                      <button className="wb-ghost wb-danger" disabled={busy === skill.id} onClick={() => void remove(skill)}>
                        {l('确认删除', 'Confirm delete')}
                      </button>
                      <button className="wb-ghost" onClick={() => setConfirming('')}>
                        {l('取消', 'Cancel')}
                      </button>
                    </>
                  ) : (
                    <button className="wb-ghost" disabled={busy === skill.id} onClick={() => setConfirming(skill.id)}>
                      {l('删除', 'Delete')}
                    </button>
                  )}
                </div>
              </li>
            )
          })}
          {!custom.length && (
            <li className="wb-empty">
              {l('暂无自定义 Skill', 'No custom skills')}
            </li>
          )}
        </ul>
      </section>

      <section className="wb-res-section" data-testid="skills-builtin-section">
        <div className="wb-res-section-head">
          <div>
            <b>{l('系统内置方法', 'Built-in methods')}</b>
          </div>
          <span className="wb-badge locked"><CadIcon name="lock" />{l('只读', 'Read-only')}</span>
        </div>
        <ul className="wb-list wb-skill-list">
          {builtin.map((skill) => (
            <li key={skill.id} className="wb-skill-card" data-testid="builtin-skill-card">
              <div className="wb-skill-card-head">
                <div>
                  <b>{builtinSkillTitle(skill.name, l)}</b>
                  <span className="wb-skill-id">{skill.name}</span>
                </div>
                <span className="wb-badge locked"><CadIcon name="lock" />{l('只读', 'Read-only')}</span>
              </div>
              <div className="wb-actions">
                <button className="wb-ghost" disabled={busy === skill.id} onClick={() => void view(skill)}>
                  {l('查看', 'View')}
                </button>
              </div>
            </li>
          ))}
          {!builtin.length && <li className="wb-empty">{l('暂无内置方法', 'No built-in methods')}</li>}
        </ul>
      </section>

      {preview && projectId && <SkillPreview key={preview.id} skill={preview} projectId={projectId}
        l={l} onClose={() => setPreview(null)} />}
    </div>
  )
}
