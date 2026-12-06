import { useState } from 'react'
import { agentBase } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { ledgerClient } from '../../agent/transport/ledgerClient'
import { Button, Popover } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useLocale } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import './menu.css'

export function WorkspaceMenu() {
  const [open, setOpen] = useState(false)
  const zh = useLocale((s) => s.locale === 'zh')
  const setLocale = useLocale((s) => s.setLocale)
  const threads = useAgentStore((s) => s.threads)
  const activeThreadId = useAgentStore((s) => s.activeThreadId)
  const selectThread = useAgentStore((s) => s.selectThread)
  const createThread = useAgentStore((s) => s.createThread)
  const agentConnected = useAgent((s) => s.connected)
  const projectId = useAgent((s) => s.projectId)
  const connectAgent = useAgent((s) => s.connect)
  const setSettingsOpen = useLayoutStore((s) => s.setSettingsOpen)
  const setDeckOpen = useLayoutStore((s) => s.setDeckOpen)

  const switchLang = () => {
    setLocale(zh ? 'en' : 'zh')
    setOpen(false)
  }

  const exportReviewPackage = () => {
    if (!projectId) return
    const url = `${agentBase()}${ledgerClient.reviewPackageUrl(projectId)}`
    window.open(url, '_blank', 'noopener,noreferrer')
    setOpen(false)
  }

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      align="right"
      trigger={
        <Button
          variant="ghost"
          size="sm"
          iconOnly
          aria-label={zh ? '工作区菜单' : 'Workspace menu'}
          title={zh ? '会话、导出与设置' : 'Threads, export & settings'}
          data-testid="workspace-overflow-btn"
        >
          ···
        </Button>
      }
    >
      <div className="ws-menu-list">
        <div className="ws-menu-section">{zh ? '设计会话' : 'Threads'}</div>
        {agentConnected && projectId ? (
          <>
            <div className="ws-thread-list">
              {threads.slice(0, 8).map((th) => (
                <button
                  key={th.id}
                  type="button"
                  className={`ws-menu-item${th.id === activeThreadId ? ' is-active' : ''}`}
                  onClick={() => {
                    setOpen(false)
                    void selectThread(th.id)
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {th.title || (zh ? '未命名会话' : 'Untitled')}
                  </span>
                </button>
              ))}
            </div>
            <button
              type="button"
              className="ws-menu-item"
              onClick={() => {
                setOpen(false)
                void createThread(projectId).then((created) => {
                  if (created) void selectThread(created.id)
                })
              }}
            >
              <span>{zh ? '+ 新建设计会话' : '+ New design thread'}</span>
            </button>
          </>
        ) : (
          <button
            type="button"
            className="ws-menu-item"
            onClick={() => {
              setOpen(false)
              void connectAgent()
            }}
          >
            <span>{zh ? '连接 AI 后端服务' : 'Connect Agent backend'}</span>
            <span className="ws-menu-item-meta">{zh ? '离线' : 'offline'}</span>
          </button>
        )}

        <hr className="ws-menu-divider" />

        <div className="ws-menu-section">{zh ? '工程与交付' : 'Engineering'}</div>
        <button
          type="button"
          className="ws-menu-item"
          disabled={!agentConnected || !projectId}
          onClick={exportReviewPackage}
        >
          <span>{zh ? '导出工程评审包 (.zip)' : 'Export Review Package (.zip)'}</span>
        </button>
        <button
          type="button"
          className="ws-menu-item"
          onClick={() => {
            setOpen(false)
            setDeckOpen(true, 'python')
          }}
        >
          <span>{zh ? '打开 Python 控制台' : 'Open Python Console'}</span>
          <span className="ws-menu-item-meta">Ctrl+`</span>
        </button>

        <hr className="ws-menu-divider" />

        <button type="button" className="ws-menu-item" onClick={switchLang}>
          <span>{zh ? '语言 / Language' : 'Language / 语言'}</span>
          <span className="ws-menu-item-meta">{zh ? '中文' : 'EN'}</span>
        </button>
        <button
          type="button"
          className="ws-menu-item"
          onClick={() => {
            setOpen(false)
            setSettingsOpen(true)
          }}
        >
          <span>{zh ? '模型、权限与知识库设置…' : 'Provider, Permissions & Knowledge…'}</span>
        </button>
      </div>
    </Popover>
  )
}
