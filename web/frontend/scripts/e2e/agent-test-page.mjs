// Start every test page from a known empty editor.
//
// The product restores this browser's unsaved model draft (a separate IndexedDB)
// when a page opens with an empty engine. A test that then opens a fixture file
// would race that restore, so wait for it to settle, clear the draft, and reset
// the engine first. This only touches the disposable test browser context; the
// judged workspace is a different database and is never modified here.
export async function settleEditor(page) {
  const model = () => page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  // The restore is asynchronous: wait until rev and geometry count stop moving.
  let previous = ''
  let stable = 0
  for (let i = 0; i < 60 && stable < 3; i++) {
    const sample = await model()
    const signature = `${sample.rev}:${sample.geoms.length}`
    stable = signature === previous ? stable + 1 : 0
    previous = signature
    if (stable < 3) await new Promise(resolve => setTimeout(resolve, 100))
  }
  await page.evaluate(async () => {
    await new Promise(resolve => {
      const request = indexedDB.deleteDatabase('webvsp-autosave')
      request.onsuccess = request.onerror = request.onblocked = () => resolve()
    })
  })
  const before = await model()
  if (before.geoms.length || before.dirty) {
    await page.evaluate(() => window.__webvspEngine.request('POST', '/file/new'))
  }
  const after = await model()
  if (after.geoms.length || after.rawFileName !== 'Unnamed.vsp3') {
    throw new Error(`Test editor did not reset to an empty model (${after.rawFileName}, ${after.geoms.length} geometries)`)
  }
}
