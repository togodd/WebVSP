import { WORKSPACE_ROOT, type WorkspaceFile } from '../api/workspaceFiles'
import type { useWorkspaceText } from './i18n'
export function Breadcrumbs({
  root,
  t,
  up,
  enter,
  docked,
  files,
}: {
  root: string
  t: ReturnType<typeof useWorkspaceText>
  up: () => Promise<void>
  enter: (path: string) => Promise<void>
  docked: boolean
  files: WorkspaceFile[]
}) {
  return (
    <div className="ws-path" data-testid="ws-path">
      {root !== WORKSPACE_ROOT && (
        <button
          className="ws-up"
          title={`${t('up')} (Backspace)`}
          aria-label={t('up')}
          onClick={() => void up()}
        >
          ↑ {t('up')}
        </button>
      )}
      {root === WORKSPACE_ROOT ? (
        <span className="ws-crumb ws-crumb-here" aria-current="page">
          {t('title')}
        </span>
      ) : (
        <button className="ws-crumb" onClick={() => void enter(WORKSPACE_ROOT)}>
          {t('title')}
        </button>
      )}
      {root
        .slice(WORKSPACE_ROOT.length + 1)
        .split('/')
        .filter(Boolean)
        .map((segment, index, parts) => {
          const path = `${WORKSPACE_ROOT}/${parts.slice(0, index + 1).join('/')}`
          const current = index === parts.length - 1
          return (
            <span key={path} className="ws-crumb-seg">
              <span className="ws-crumb-sep">/</span>
              {current ? (
                <span className="ws-crumb ws-crumb-here" aria-current="page">
                  {segment}
                </span>
              ) : (
                <button className="ws-crumb" onClick={() => void enter(path)}>
                  {segment}
                </button>
              )}
            </span>
          )
        })}
      {docked && (
        <span className="ws-count" data-testid="ws-count">
          {t('files', { count: files.filter((file) => !file.isDir).length })}
        </span>
      )}
    </div>
  )
}
