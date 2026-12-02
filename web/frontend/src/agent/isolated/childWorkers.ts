/** Child Workers are owned by the page so terminating a native lease also kills
 * Python infinite loops and solver processes, rather than relying on nested
 * Worker lifetime behavior. Only this trusted controller can open a child.
 */
export type ChildKind = 'python' | 'program'
export type ChildCommand = { channel: 'child'; id: number } & (
  | { type: 'open'; kind: ChildKind }
  | { type: 'message'; data: unknown; transfer?: Transferable[] }
  | { type: 'close' }
)
export type ChildReply = { channel: 'child'; id: number } & (
  | { type: 'message'; data: unknown; transfer?: Transferable[] }
  | { type: 'error'; message: string }
)

export function createChildBroker(send: (message: ChildCommand, transfer?: Transferable[]) => void) {
  let next = 0
  const children = new Map<number, Worker>()
  return {
    create(kind: ChildKind): Worker {
      const id = ++next
      const proxy = {
        onmessage: null, onerror: null, onmessageerror: null,
        postMessage(data: unknown, transfer: Transferable[] = []) { send({ channel: 'child', id, type: 'message', data, transfer }, transfer) },
        terminate() { children.delete(id); send({ channel: 'child', id, type: 'close' }) },
      } as unknown as Worker
      children.set(id, proxy)
      send({ channel: 'child', id, type: 'open', kind })
      return proxy
    },
    receive(reply: ChildReply) {
      const child = children.get(reply.id)
      if (!child) return
      if (reply.type === 'message') child.onmessage?.call(child, { data: reply.data } as MessageEvent)
      else child.onerror?.call(child, { message: reply.message } as ErrorEvent)
    },
  }
}
