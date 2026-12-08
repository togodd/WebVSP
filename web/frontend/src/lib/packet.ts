const encoder = new TextEncoder()

/** UTF-8 byte length of a string (distinct from JS UTF-16 `.length`). */
export function utf8ByteLength(text: string): number {
  return encoder.encode(text).length
}

/**
 * Length-prefixed UTF-8 byte packet (`<count>;<byteLen>:<utf8>...`) consumed by
 * native OpenVSP WASM bridge commands so embedded `:`, `;`, or newlines stay unambiguous.
 */
export function encodePacket(fields: readonly (string | number)[]): string {
  return `${fields.length};${fields
    .map((field) => {
      const text = String(field)
      return `${utf8ByteLength(text)}:${text}`
    })
    .join('')}`
}
