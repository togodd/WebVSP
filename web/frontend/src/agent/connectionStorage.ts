import { readStorage, writeStorage } from '../lib/storage'

/** Browser pointers to server-owned records; storage may be unavailable. */
export const PROJECT_KEY = 'webvsp.agent.project'
export const THREAD_KEY = 'webvsp.agent3.thread'
export const threadKeyForProject = (projectId: string) => `${THREAD_KEY}.${projectId}`

export const storedConnection = readStorage
export const saveConnection = writeStorage
