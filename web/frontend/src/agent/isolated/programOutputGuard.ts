import { utf8ByteLength } from '../../lib/packet'

export const PROGRAM_OUTPUT_LIMIT = 8 * 1024 * 1024

/** Bound output that crossed a worker boundary before it reaches the VSP engine. */
export class ProgramOutputGuard {
  private bytes = 0
  private messages = 0
  private readonly limit: number

  constructor(limit = PROGRAM_OUTPUT_LIMIT) {
    this.limit = limit
  }

  push(text: string): boolean {
    this.messages++
    this.bytes += utf8ByteLength(text)
    return this.bytes <= this.limit
  }

  error(program: string): Error {
    return new Error(
      `${program} exceeded the ${this.limit} byte output limit (${this.messages} messages). ` +
      'The solver was stopped before it could exhaust browser memory.',
    )
  }
}
