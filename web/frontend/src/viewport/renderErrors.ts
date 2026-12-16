export class UnsupportedBrowserRenderError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'UnsupportedBrowserRenderError'
  }
}
