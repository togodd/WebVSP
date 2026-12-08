/** Trigger a browser download for a Blob and revoke its temporary object URL cleanly. */
export function triggerBlobDownload(blob: Blob, filename: string, revokeDelayMs = 4000): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), revokeDelayMs)
}

/** Trigger a browser download from raw bytes with an explicit MIME type. */
export function triggerBytesDownload(
  bytes: Uint8Array<ArrayBuffer>,
  filename: string,
  mime = 'application/octet-stream',
  revokeDelayMs = 4000,
): void {
  triggerBlobDownload(new Blob([bytes], { type: mime }), filename, revokeDelayMs)
}
