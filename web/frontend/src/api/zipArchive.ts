/**
 * Minimal RFC-1951/PKZIP archive writer (Store) and reader (Store + Deflate via DecompressionStream).
 * Zero external npm dependencies; works both offline in standalone browser mode and with Python zipfile.
 */

export interface ZipEntry {
  name: string
  data: Uint8Array<ArrayBuffer>
}

const CRC_TABLE = (() => {
  const table = new Uint32Array(256)
  for (let i = 0; i < 256; i++) {
    let c = i
    for (let j = 0; j < 8; j++) {
      c = (c & 1) !== 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    }
    table[i] = c >>> 0
  }
  return table
})()

function crc32(bytes: Uint8Array): number {
  let c = 0xffffffff
  for (let i = 0; i < bytes.length; i++) {
    c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8)
  }
  return (c ^ 0xffffffff) >>> 0
}

/** Build a standard PKZIP archive (method 0 Store, UTF-8 names) from entries. */
export function buildZipArchive(entries: ZipEntry[]): Uint8Array<ArrayBuffer> {
  const enc = new TextEncoder()
  const locals: Uint8Array[] = []
  const centrals: Uint8Array[] = []
  let offset = 0

  for (const entry of entries) {
    const cleanName = entry.name.replace(/^\/+/, '').replace(/\\/g, '/')
    if (!cleanName || cleanName.includes('..')) continue
    const nameBytes = enc.encode(cleanName)
    const data = entry.data
    const crc = crc32(data)
    const size = data.byteLength

    // Local file header (30 bytes + name)
    const lh = new Uint8Array(30 + nameBytes.length)
    const lv = new DataView(lh.buffer)
    lv.setUint32(0, 0x04034b50, true)
    lv.setUint16(4, 20, true) // version needed
    lv.setUint16(6, 0x0800, true) // UTF-8 flag
    lv.setUint16(8, 0, true) // Store
    lv.setUint16(10, 0, true)
    lv.setUint16(12, 0, true)
    lv.setUint32(14, crc, true)
    lv.setUint32(18, size, true)
    lv.setUint32(22, size, true)
    lv.setUint16(26, nameBytes.length, true)
    lv.setUint16(28, 0, true)
    lh.set(nameBytes, 30)
    locals.push(lh, data)

    // Central directory header (46 bytes + name)
    const ch = new Uint8Array(46 + nameBytes.length)
    const cv = new DataView(ch.buffer)
    cv.setUint32(0, 0x02014b50, true)
    cv.setUint16(4, 20, true)
    cv.setUint16(6, 20, true)
    cv.setUint16(8, 0x0800, true)
    cv.setUint16(10, 0, true)
    cv.setUint16(12, 0, true)
    cv.setUint16(14, 0, true)
    cv.setUint32(16, crc, true)
    cv.setUint32(20, size, true)
    cv.setUint32(24, size, true)
    cv.setUint16(28, nameBytes.length, true)
    cv.setUint16(30, 0, true)
    cv.setUint16(32, 0, true)
    cv.setUint16(34, 0, true)
    cv.setUint16(36, 0, true)
    cv.setUint32(38, 0, true)
    cv.setUint32(42, offset, true)
    ch.set(nameBytes, 46)
    centrals.push(ch)

    offset += lh.byteLength + size
  }

  const cdOffset = offset
  let cdSize = 0
  for (const c of centrals) cdSize += c.byteLength

  const eocd = new Uint8Array(22)
  const ev = new DataView(eocd.buffer)
  ev.setUint32(0, 0x06054b50, true)
  ev.setUint16(4, 0, true)
  ev.setUint16(6, 0, true)
  ev.setUint16(8, centrals.length, true)
  ev.setUint16(10, centrals.length, true)
  ev.setUint32(12, cdSize, true)
  ev.setUint32(16, cdOffset, true)
  ev.setUint16(20, 0, true)

  const total = cdOffset + cdSize + eocd.byteLength
  const out = new Uint8Array(new ArrayBuffer(total))
  let pos = 0
  for (const part of locals) {
    out.set(part, pos)
    pos += part.byteLength
  }
  for (const part of centrals) {
    out.set(part, pos)
    pos += part.byteLength
  }
  out.set(eocd, pos)
  return out
}

async function inflateRaw(compressed: Uint8Array<ArrayBuffer>): Promise<Uint8Array<ArrayBuffer>> {
  const ds = new DecompressionStream('deflate-raw')
  const stream = new Blob([compressed]).stream().pipeThrough(ds)
  const ab = await new Response(stream).arrayBuffer()
  return new Uint8Array(ab)
}

/** Read a PKZIP archive (Store method 0 or Deflate method 8) into normalized safe entries. */
export async function readZipArchive(raw: Uint8Array<ArrayBuffer>): Promise<ZipEntry[]> {
  const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength)
  const dec = new TextDecoder()

  // Locate End of Central Directory signature 0x06054b50 from tail
  let eocdPos = -1
  const minPos = Math.max(0, raw.byteLength - 65557)
  for (let i = raw.byteLength - 22; i >= minPos; i--) {
    if (view.getUint32(i, true) === 0x06054b50) {
      eocdPos = i
      break
    }
  }
  if (eocdPos < 0) throw new Error('Invalid .zip archive: missing central directory')

  const totalEntries = view.getUint16(eocdPos + 10, true)
  const cdOffset = view.getUint32(eocdPos + 16, true)

  const entries: ZipEntry[] = []
  let ptr = cdOffset
  for (let i = 0; i < totalEntries; i++) {
    if (ptr + 46 > raw.byteLength || view.getUint32(ptr, true) !== 0x02014b50) {
      throw new Error('Corrupt .zip central directory entry')
    }
    const method = view.getUint16(ptr + 10, true)
    const compSize = view.getUint32(ptr + 20, true)
    const nameLen = view.getUint16(ptr + 28, true)
    const extraLen = view.getUint16(ptr + 30, true)
    const commentLen = view.getUint16(ptr + 32, true)
    const localOffset = view.getUint32(ptr + 42, true)
    const name = dec.decode(raw.subarray(ptr + 46, ptr + 46 + nameLen))
    ptr += 46 + nameLen + extraLen + commentLen

    if (name.endsWith('/')) continue
    const clean = name.replace(/^\/+/, '').replace(/\\/g, '/')
    if (!clean || clean.split('/').some((seg) => seg === '..' || seg === '.')) {
      throw new Error(`Unsafe zip entry path: ${name}`)
    }
    if (localOffset + 30 > raw.byteLength || view.getUint32(localOffset, true) !== 0x04034b50) {
      throw new Error(`Invalid local header for ${clean}`)
    }
    const lNameLen = view.getUint16(localOffset + 26, true)
    const lExtraLen = view.getUint16(localOffset + 28, true)
    const dataStart = localOffset + 30 + lNameLen + lExtraLen
    const slice = raw.slice(dataStart, dataStart + compSize)
    if (method === 0) {
      entries.push({ name: clean, data: slice })
    } else if (method === 8) {
      entries.push({ name: clean, data: await inflateRaw(slice) })
    } else {
      throw new Error(`Unsupported zip compression method ${method} for ${clean}`)
    }
  }
  return entries
}
