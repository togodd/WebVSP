import { describe, expect, it } from 'vitest'
import { isSoftwareRendererName } from './renderPolicy'

describe('software WebGL policy', () => {
  it('recognizes headless and fallback renderers', () => {
    expect(isSoftwareRendererName('ANGLE (Google, Vulkan SwiftShader Device)')).toBe(true)
    expect(isSoftwareRendererName('llvmpipe (LLVM 18.1.8, 256 bits)')).toBe(true)
    expect(isSoftwareRendererName('ANGLE (NVIDIA RTX 4060 Direct3D11)')).toBe(false)
    expect(isSoftwareRendererName(undefined)).toBe(false)
  })
})
