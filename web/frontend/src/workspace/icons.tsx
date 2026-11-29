import type { WorkspaceFile } from '../api/workspaceFiles'
export type MenuIconName =
  | 'view'
  | 'download'
  | 'delete'
  | 'copy'
  | 'all'
  | 'clear'
  | 'text'
  | 'newFolder'
  | 'rename'

export function Icon({ name }: { name: MenuIconName }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="14"
      height="14"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {name === 'view' && (
        <>
          <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z" />
          <circle cx="12" cy="12" r="2.5" />
        </>
      )}
      {name === 'download' && (
        <>
          <path d="M12 3v12m-4-4 4 4 4-4" />
          <path d="M4 17v3h16v-3" />
        </>
      )}
      {name === 'delete' && (
        <>
          <path d="M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5" />
        </>
      )}
      {name === 'copy' && (
        <>
          <rect x="9" y="9" width="11" height="11" rx="2" />
          <path d="M15 5H6a2 2 0 0 0-2 2v9" />
        </>
      )}
      {name === 'all' && (
        <>
          <path d="M4 6h16M4 12h16M4 18h10" />
          <path d="M3 4v4M3 16v4" />
        </>
      )}
      {name === 'newFolder' && (
        <>
          <path d="M3 6h6l2 2h10v11H3z" />
          <path d="M12 12v5m-2.5-2.5h5" />
        </>
      )}
      {name === 'rename' && (
        <>
          <path d="M4 20h4L19 9l-4-4L4 16z" />
          <path d="m13 7 4 4" />
        </>
      )}
      {name === 'clear' && (
        <>
          <path d="m5 5 14 14M19 5 5 19" />
        </>
      )}
      {name === 'text' && (
        <>
          <path d="M4 6h16M4 12h10M4 18h7" />
        </>
      )}
    </svg>
  )
}

export function glyph(kind: WorkspaceFile['kind']): string {
  switch (kind) {
    case 'model':
      return '▣'
    case 'mesh':
    case 'aero':
    case 'result':
      return '◈'
    case 'table':
    case 'text':
      return '▤'
    case 'image':
      return '▦'
    case 'script':
      return '◧'
    default:
      return '▪'
  }
}
