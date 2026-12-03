import { useEffect, useRef, useState } from 'react'
import { listWorkspace } from '../../api/workspaceFiles'
import { CadIcon } from '../../components/CadIcon'
import type { AgentThreadController } from './useAgentThread'

export function ComposerPlusMenu({ controller, selection, insert }: {
  controller: AgentThreadController
  selection?: string
  insert: (text: string) => void
}) {
  const { l, attachMenu: open, setAttachMenu, pickAttachment, resource } = controller
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [expanded, setExpanded] = useState<'files' | 'skills' | null>(null)
  const [files, setFiles] = useState<string[] | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (!open) return
    menu.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus()
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setAttachMenu(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open, setAttachMenu])
  useEffect(() => {
    if (!open || expanded !== 'files') return
    let active = true
    void listWorkspace().then(result => {
      if (active) setFiles(result.filter(file => file.kind !== 'folder').slice(0, 24).map(file => file.rel))
    }).catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [expanded, open])
  const close = (focus = true) => {
    setAttachMenu(false)
    if (focus) trigger.current?.focus()
  }
  const upload = (scope: 'session' | 'knowledge') => {
    close()
    pickAttachment(scope)
  }
  const add = (value: string) => { close(false); insert(value) }
  const skills = resource.skills.filter(skill => skill.enabled)
  return <div className="wb-attach" ref={root}>
    <button type="button" ref={trigger} className="wb-icon" data-testid="wb-plus"
      aria-label={l('添加上下文', 'Add context')} aria-haspopup="menu" aria-expanded={open}
      onClick={() => {
        if (open) { close(); return }
        setExpanded(null); setFiles(null); setFailed(false); setAttachMenu(true)
      }}><CadIcon name="plus" /></button>
    {open && <div className="wb-plus-menu" role="menu" ref={menu} data-testid="wb-plus-menu"
      aria-label={l('添加上下文', 'Add context')} onKeyDown={event => {
        if (event.key === 'Escape') { event.stopPropagation(); close(); return }
        if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
        event.preventDefault()
        const buttons = Array.from(menu.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])
        if (!buttons.length) return
        const current = buttons.indexOf(document.activeElement as HTMLButtonElement)
        const index = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1
          : (current + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
        buttons[index]?.focus()
      }}>
      <div role="group" aria-label={l('附件', 'Attachments')}>
        <div className="wb-menu-label">{l('附件', 'Attachments')}</div>
        <button type="button" role="menuitem" onClick={() => upload('session')}><CadIcon name="file" />{l('上传图片 / 文档', 'Upload image / document')}</button>
        <button type="button" role="menuitem" onClick={() => upload('knowledge')}><CadIcon name="book" />{l('导入知识库', 'Import to knowledge')}</button>
      </div>
      <div role="group" aria-label={l('上下文', 'Context')}>
        <div className="wb-menu-label">{l('上下文', 'Context')}</div>
        <button type="button" role="menuitem" disabled={!selection} data-testid="wb-plus-selection"
          onClick={() => { if (selection) add(selection) }}><CadIcon name="cube" />
          {l('引用当前选中部件', 'Reference selected part')}{selection && <small title={selection}>{selection}</small>}
        </button>
        <button type="button" role="menuitem" aria-expanded={expanded === 'files'}
          onClick={() => { setFiles(null); setFailed(false); setExpanded(expanded === 'files' ? null : 'files') }}>
          <CadIcon name="file" />{l('引用工作区文件', 'Reference workspace file')}
        </button>
        {expanded === 'files' && <div className="wb-menu-choices">
          {files?.map(path => <button role="menuitem" type="button" key={path} title={path}
            onClick={() => add(`/work/${path}`)}>{path}</button>)}
          {failed ? l('读取失败', 'Read failed') : !files ? l('加载中…', 'Loading…') : files.length === 0 ? l('暂无文件', 'No files') : null}
        </div>}
        <button type="button" role="menuitem" aria-expanded={expanded === 'skills'}
          onClick={() => setExpanded(expanded === 'skills' ? null : 'skills')}><CadIcon name="book" />{l('插入 Skill', 'Insert Skill')}</button>
        {expanded === 'skills' && <div className="wb-menu-choices">{skills.length ? skills.map(skill =>
          <button type="button" role="menuitem" key={skill.id} onClick={() => add(`Skill: ${skill.name}`)}>{skill.name}</button>)
          : l('暂无 Skill', 'No skills')}</div>}
      </div>
    </div>}
  </div>
}
