/** Browser rendering policy shared by the live and results 3D canvases. */

let software: boolean | undefined

export function isSoftwareRendererName(name: string | null | undefined): boolean {
  return /swiftshader|llvmpipe|software rasterizer|software renderer/i.test(name ?? '')
}

export function isSoftwareWebGL(): boolean {
  if (software !== undefined) return software
  if (typeof document === 'undefined') return (software = false)
  let gl: WebGLRenderingContext | WebGL2RenderingContext | null = null
  try {
    const canvas = document.createElement('canvas')
    gl = canvas.getContext('webgl2') ?? canvas.getContext('webgl')
    if (!gl) return (software = false)
    const debug = gl.getExtension('WEBGL_debug_renderer_info')
    const name = debug ? gl.getParameter(debug.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER)
    software = isSoftwareRendererName(String(name ?? ''))
    gl.getExtension('WEBGL_lose_context')?.loseContext()
  } catch {
    software = false
  }
  return software
}

export function visibleViewport(element: HTMLElement | null): boolean {
  return !document.hidden && !!element && element.clientWidth > 0 && element.clientHeight > 0
}

export function viewportEnabled(search: string): boolean {
  return new URLSearchParams(search).get('viewport') !== 'off'
}
