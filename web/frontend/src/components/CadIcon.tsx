import type { ReactNode } from 'react'

const drawings = {
  plus: <path d="M8 3v10M3 8h10" />,
  chevron: <path d="m4 6 4 4 4-4" />,
  collapse: <path d="m4 10 4-4 4 4" />,
  check: <path d="m3.5 8.5 3 3 6-6.5" />,
  pending: <circle cx="8" cy="8" r="4" />,
  progress: <><circle cx="8" cy="8" r="4" /><path d="M8 6v2l1.5 1" /></>,
  wake: <path d="M2 10c2-4 4-4 6 0s4 4 6 0M2 6c2-3 4-3 6 0s4 3 6 0" />,
  undo: <path d="M4 6h6a3.5 3.5 0 0 1 0 7H7M4 6l2.5-2.5M4 6l2.5 2.5" />,
  download: <path d="M8 2.5v7.5m0 0L5 7m3 3 3-3M3 13h10" />,
  settings: <><path d="m6 2-.6 2-2 .4-.8 1.5 1.3 1.6-.2 1.7-1.1 1.5.9 1.5 2-.1L6.8 14h1.9l1.1-1.9 2 .1.9-1.5-1.1-1.5-.2-1.7 1.3-1.6-.8-1.5-2-.4-.6-2z" /><circle cx="7.9" cy="8" r="1.7" /></>,
  search: <><circle cx="6.8" cy="6.8" r="3.7" /><path d="m9.6 9.6 3.4 3.4" /></>,
  edit: <path d="m3 10-.5 3.5L6 13l7-7-3-3zM9 4l3 3" />,
  trash: <path d="M3 4h10M6 4V2.5h4V4m-6 0 .6 9h6.8l.6-9M7 7v3.4M9 7v3.4" />,
  file: <path d="M4 2h5l3 3v9H4zM9 2v4h3M6 9h4m-4 2h4" />,
  book: <path d="M8 4C6 2.7 4 2.7 2 3v9c2-.4 4-.3 6 1 2-1.3 4-1.4 6-1V3c-2-.3-4-.3-6 1zm0 0v9" />,
  cube: <path d="m8 1.8 5.4 3.1v6.2L8 14.2l-5.4-3.1V4.9L8 1.8zm0 6.3 5.4-3.2M8 8.1 2.6 4.9M8 8.1v6.1" />,
  wing: <path d="m2 11 12-6-4 7-3-1-5 2zm5 0 3-3" />,
  trim: <><circle cx="8" cy="8" r="4.5" /><path d="M8 1.5v13m6.5-6.5h-13" /></>,
  rotor: <path d="M8 6.5C5 5 3 3 5.4 2.7 7 2.5 8 4.2 8 6.5zm1.3 2.3c3.4.2 6.1 1.2 4.2 2.7-1.2 1-3-.1-4.2-2.7zM6.7 9c-1 3.1-2.9 5.4-4 3.2-.6-1.5 1-2.9 4-3.2z" />,
  send: <path d="M8 13V3m-4 4 4-4 4 4" />,
  stop: <rect x="4" y="4" width="8" height="8" rx="1" />,
  close: <path d="m4 4 8 8m0-8-8 8" />,
  lock: <><rect x="3.5" y="7" width="9" height="6.5" rx="1" /><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2M8 9.5v1.4" /></>,
} satisfies Record<string, ReactNode>

export function CadIcon({ name, size = 14 }: { name: keyof typeof drawings; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor"
    strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{drawings[name]}</svg>
}
