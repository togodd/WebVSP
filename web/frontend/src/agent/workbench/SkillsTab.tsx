import { useState } from 'react'
import { agent3, type A3Skill } from './api3'
import {
  builtinSkillTitle,
  isBuiltinSkill,
  isReservedSkillName,
  isValidSkillName,
  skillStatus,
  visibleSkills,
} from './resourcePanel'
import type { AgentThreadController } from './useAgentThread'

export function SkillsTab({ controller }: { controller: AgentThreadController }) {
  const { projectId, l, setError, resource, refreshResources, pickFile, upload } = controller
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [body, setBody] = useState('')
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')
  const [preview, setPreview] = useState<{
    id: string
    name: string
    body: string
    references: string[]
    builtin: boolean
  } | null>(null)
  const [confirming, setConfirming] = useState('')
  const [busy, setBusy] = useState('')
  const skills = visibleSkills(resource.skills)
  const custom = skills.filter((item) => !isBuiltinSkill(item))
  const builtin = skills.filter((item) => isBuiltinSkill(item))
  const nameInvalid = !name.trim() ? ''
    : !isValidSkillName(name.trim()) ? l('需为 2–64 位小写 kebab-case，例如 uav-sizing-rules', 'Use 2–64 lowercase kebab-case characters, e.g. uav-sizing-rules')
      : isReservedSkillName(name.trim(), skills) ? l('该名称属于系统内置方法，请换一个名称', 'That name belongs to a system method; choose another')
        : ''
  const canSave = !nameInvalid && Boolean(description.trim()) && Boolean(body.trim()) && !saving

  const view = async (skill: A3Skill) => {
    if (!projectId) return
    setBusy(skill.id)
    try {
      const content = await agent3.skillContent(projectId, skill.id)
      setPreview({
        id: content.id,
        name: content.name,
        body: content.body,
        references: content.references,
        builtin: content.builtin,
      })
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
            <b>{l('我的自定义 Skills', 'My custom skills')}</b>
            <p className="wb-note">{l('沉淀项目专属的设计规范、检查清单与计算方法。', 'Capture project-specific rules, checklists and methods.')}</p>
          </div>
          <div className="wb-actions">
            <button className="wb-primary" data-testid="wb-create-skill" onClick={() => setCreating((value) => !value)}>
              + {l('新建 Skill', 'New skill')}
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
                placeholder={l('一句话说明 Agent 何时应该加载此 Skill', 'One sentence describing when the agent should load this skill')}
              />
            </label>
            <label>
              <span>{l('方法正文（Markdown）', 'Method body (Markdown)')}</span>
              <textarea
                data-testid="wb-skill-body"
                value={body}
                onChange={(event) => setBody(event.target.value)}
                rows={5}
                placeholder={l('# 步骤\n1. 读取驱动与站位\n2. 检查约束\n\n# 约束\n- 使用 SI 单位', '# Steps\n1. Read drivers and stations\n2. Check constraints\n\n# Rules\n- Use SI units')}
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
              {l('还没有自定义 Skill。点击上方「新建 Skill」或上传 .md/.zip，即可沉淀你的专属设计规范与方法。',
                'No custom skills yet. Create one above or upload .md/.zip to capture your own design rules.')}
            </li>
          )}
        </ul>
      </section>

      <section className="wb-res-section" data-testid="skills-builtin-section">
        <div className="wb-res-section-head">
          <div>
            <b>{l('系统内置方法 · 只读', 'Built-in methods · Read-only')}</b>
            <p className="wb-note">{l('由 WebVSP 核心维护，不可修改、停用或删除。', 'Maintained by WebVSP core; cannot be edited, disabled or removed.')}</p>
          </div>
          <span className="wb-badge locked">🔒 {l('只读', 'Read-only')}</span>
        </div>
        <ul className="wb-list wb-skill-list">
          {builtin.map((skill) => (
            <li key={skill.id} className="wb-skill-card" data-testid="builtin-skill-card">
              <div className="wb-skill-card-head">
                <div>
                  <b>{builtinSkillTitle(skill.name, l)}</b>
                  <span className="wb-skill-id">{skill.name}</span>
                </div>
                <span className="wb-badge locked">🔒 {l('只读', 'Read-only')}</span>
              </div>
              <p>{skill.description}</p>
              <div className="wb-actions">
                <button className="wb-ghost" disabled={busy === skill.id} onClick={() => void view(skill)}>
                  {l('查看', 'View')}
                </button>
              </div>
            </li>
          ))}
          {!builtin.length && <li className="wb-empty">{l('内置方法未加载', 'Built-in methods are not loaded')}</li>}
        </ul>
      </section>

      {preview && (
        <div className="wb-skill-preview" role="dialog"
          aria-label={preview.builtin ? builtinSkillTitle(preview.name, l) : preview.name}>
          <div className="wb-skill-preview-head">
            <b>{preview.builtin ? builtinSkillTitle(preview.name, l) : preview.name}</b>
            <button className="wb-ghost" onClick={() => setPreview(null)}>{l('关闭', 'Close')}</button>
          </div>
          <pre>{preview.body}</pre>
          {preview.references.length > 0 && (
            <div>
              <span className="wb-note">{l('参考文档', 'References')}</span>
              <ul className="wb-reference-list">
                {preview.references.map((reference) => <li key={reference}>{reference}</li>)}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
