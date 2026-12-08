const encoder = new TextEncoder()

/** Compute lowercase hex SHA-256 digest of bytes or a UTF-8 string. */
export async function sha256Hex(
  input: ArrayBuffer | Uint8Array<ArrayBuffer> | string,
): Promise<string> {
  const data = typeof input === 'string' ? encoder.encode(input) : input
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', data))
  return Array.from(digest, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

/** Chunked binary-to-base64 encoder (avoids call-stack overflow on multi-megabyte buffers). */
export function bytesToBase64(bytes: Uint8Array): string {
  let binary = ''
  for (let index = 0; index < bytes.length; index += 8192) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 8192))
  }
  return btoa(binary)
}

/** Decode base64 text into a Uint8Array backed by a fresh ArrayBuffer. */
export function base64ToBytes(encoded: string): Uint8Array<ArrayBuffer> {
  const bin = atob(encoded)
  const out = new Uint8Array(new ArrayBuffer(bin.length))
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out
}
