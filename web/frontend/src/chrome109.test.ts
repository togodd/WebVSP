/// <reference types="node" />
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { resolveHostSocketUrl, resolveSameOriginBase } from './agent/httpClient'
import { randomUuid, sha256Hex } from './lib/crypto'

const webRoot = join(dirname(fileURLToPath(import.meta.url)), '..')

function walkFiles(root: string, predicate: (name: string) => boolean): string[] {
  return readdirSync(root).flatMap((entry) => {
    const full = join(root, entry)
    if (statSync(full).isDirectory()) return walkFiles(full, predicate)
    return predicate(entry) ? [full] : []
  })
}

describe('Win7 Chrome 109 & intranet compatibility baseline', () => {
  it('pins Vite JS/CSS targets to chrome109 and TypeScript target to es2022', () => {
    const viteConfig = readFileSync(join(webRoot, 'vite.config.ts'), 'utf8')
    expect(viteConfig).toContain("target: 'chrome109'")
    expect(viteConfig).toContain("cssTarget: 'chrome109'")

    const rawTsconfig = readFileSync(join(webRoot, 'tsconfig.app.json'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    const tsconfig = JSON.parse(rawTsconfig)
    expect(tsconfig.compilerOptions.target).toBe('es2022')
    expect(tsconfig.compilerOptions.lib).not.toContain('ES2023')
  })

  it('ships no post-Chrome-109 CSS functions or layout keywords', () => {
    const forbidden = /\b(?:color-mix|oklch|oklab|light-dark)\(|@starting-style|\bsubgrid\b/
    const offenders = walkFiles(join(webRoot, 'src'), (name) => name.endsWith('.css'))
      .filter((path) => forbidden.test(readFileSync(path, 'utf8')))
      .map((path) => path.slice(webRoot.length + 1))
    expect(offenders).toEqual([])
  })

  it('ships no post-Chrome-109 JS runtime methods or unguarded crypto.randomUUID calls', () => {
    const forbiddenJs = /\.(?:toSorted|toReversed|toSpliced)\(|(?:Object|Map)\.groupBy\(|Promise\.withResolvers\(|AbortSignal\.any\(|URL\.canParse\(|Array\.fromAsync\(/
    const offenders: string[] = []
    for (const path of walkFiles(join(webRoot, 'src'), (name) => /\.(?:ts|tsx)$/.test(name) && !name.endsWith('.test.ts') && !name.endsWith('.test.tsx'))) {
      const text = readFileSync(path, 'utf8')
      const rel = path.slice(webRoot.length + 1)
      if (forbiddenJs.test(text)) offenders.push(`post-chrome109-js:${rel}`)
      if (rel !== 'src/lib/crypto.ts' && text.includes('randomUUID')) {
        offenders.push(`direct-randomUUID:${rel}`)
      }
    }
    expect(offenders).toEqual([])
  })

  it('generates valid RFC 4122 v4 UUIDs and SHA-256 digests without SecureContext crypto APIs', async () => {
    const originalCrypto = globalThis.crypto
    const insecureStub = {
      getRandomValues: (arr: Uint8Array) => {
        for (let i = 0; i < arr.length; i++) arr[i] = (i * 17 + 3) & 0xff
        return arr
      },
    }
    Object.defineProperty(globalThis, 'crypto', { value: insecureStub, configurable: true })
    try {
      const id = randomUuid()
      expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
      expect(await sha256Hex('abc')).toBe(
        'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
      )
      expect(await sha256Hex('')).toBe(
        'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
      )
    } finally {
      Object.defineProperty(globalThis, 'crypto', { value: originalCrypto, configurable: true })
    }
  })

  it('resolves same-origin HTTP and WebSocket URLs cleanly at both root and Nginx sub-paths', () => {
    expect(resolveSameOriginBase('http://10.0.0.5:8080/')).toBe('http://10.0.0.5:8080')
    expect(resolveSameOriginBase('https://intranet.corp/webvsp/')).toBe('https://intranet.corp/webvsp')
    expect(resolveHostSocketUrl('http://10.0.0.5:8080', 'http://10.0.0.5:8080/')).toBe('ws://10.0.0.5:8080/ws/host')
    expect(resolveHostSocketUrl('https://intranet.corp/webvsp', 'https://intranet.corp/webvsp/')).toBe(
      'wss://intranet.corp/webvsp/ws/host',
    )
  })
})
