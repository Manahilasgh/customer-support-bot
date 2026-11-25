// Runs the real widget.js in a simulated browser (jsdom) with a fake server.
import { JSDOM } from 'jsdom'
import fs from 'node:fs'
import assert from 'node:assert/strict'

const code = fs.readFileSync(process.argv[2], 'utf8')
let passed = 0
const tick = (ms = 20) => new Promise(r => setTimeout(r, ms))

async function boot({ code: src = code, config = { status: 200, body: { name: 'Shop Bot', primary_color: '#2563eb', show_badge: true, contact_email: 'help@shop.com' } }, chat }) {
  const dom = new JSDOM('<!doctype html><body></body>', { url: 'https://shop.example.com/', runScripts: 'outside-only', pretendToBeVisual: true })
  const w = dom.window
  const calls = []
  w.fetch = async (url, opts = {}) => {
    calls.push({ url, opts })
    const r = url.includes('/public/config') ? config : await chat(url, opts, calls)
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body }
  }
  const s = w.document.createElement('script')
  s.src = 'https://api.example.com/widget.js'
  s.setAttribute('data-bot-id', 'abc123')
  w.document.body.appendChild(s)
  w.eval(src)
  await tick(50)
  const host = w.document.querySelector('[data-support-widget]')
  return { w, calls, host, root: host && host.shadowRoot }
}
async function say(root, w, text) {
  const ta = root.querySelector('textarea')
  ta.value = text
  root.querySelector('form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }))
  await tick(50)
}
const test = async (name, fn) => { await fn(); passed++; console.log('  ok  ' + name) }

await test('renders a bubble, themed, with the free-plan badge, API base taken from the script src', async () => {
  const { root, calls } = await boot({ chat: async () => ({ status: 200, body: {} }) })
  assert.ok(root.querySelector('.bubble'))
  assert.match(calls[0].url, /^https:\/\/api\.example\.com\/public\/config\?bot_id=abc123$/)
  assert.ok(root.querySelector('.badge'))
  assert.equal(root.querySelector('.wrap').style.getPropertyValue('--c'), '#2563eb')
})

await test('badge is plain text when no brand URL is set, a safe link when it is', async () => {
  const none = await boot({ chat: async () => ({ status: 200, body: {} }) })
  assert.equal(none.root.querySelector('.badge a'), null)
  assert.match(none.root.querySelector('.badge').textContent, /Powered by AI Support Widget/)
  const withUrl = await boot({ code: code.replace("var BRAND_URL = '';", "var BRAND_URL = 'https://myproduct.com';"), chat: async () => ({ status: 200, body: {} }) })
  const a = withUrl.root.querySelector('.badge a')
  assert.equal(a.href, 'https://myproduct.com/'); assert.equal(a.rel, 'noopener noreferrer')
})

await test('does nothing when the server refuses this site (403)', async () => {
  const { host } = await boot({ config: { status: 403, body: { detail: 'Not allowed' } }, chat: async () => ({ status: 200, body: {} }) })
  assert.equal(host, null)
})

await test('no badge on paid plans; invalid color falls back to default', async () => {
  const { root } = await boot({ config: { status: 200, body: { name: 'X', primary_color: 'red;}body{display:none', show_badge: false } }, chat: async () => ({ status: 200, body: {} }) })
  assert.equal(root.querySelector('.badge'), null)
  assert.equal(root.querySelector('.wrap').style.getPropertyValue('--c'), '#2563eb')
})

await test('opens, greets, sends the question and shows the answer with a safe source link', async () => {
  const { root, w, calls } = await boot({
    chat: async () => ({ status: 200, body: { answer: 'Use `Query`.\n\n```python\nq: str = Query()\n```', answered: true, conversation_id: 'conv-1',
      sources: [{ url: 'https://docs.example.com/q', title: 'Query docs' }, { url: 'javascript:alert(1)', title: 'evil' }] } }),
  })
  root.querySelector('.bubble').click()
  assert.ok(root.querySelector('.panel').classList.contains('open'))
  assert.match(root.querySelector('.msgs').textContent, /Hi! Ask me anything about Shop Bot/)
  await say(root, w, 'how do I declare a query parameter?')
  const post = calls.find(c => c.url.endsWith('/public/chat'))
  const body = JSON.parse(post.opts.body)
  assert.equal(body.bot_id, 'abc123'); assert.equal(body.question, 'how do I declare a query parameter?')
  assert.equal(body.conversation_id, null); assert.ok(body.visitor_id.length >= 20)
  assert.ok(root.querySelector('.m.bot pre code'))
  assert.equal(root.querySelector('.m.bot pre code').textContent, 'q: str = Query()')
  const links = [...root.querySelectorAll('.src a')]
  assert.equal(links.length, 1)
  assert.equal(links[0].href, 'https://docs.example.com/q'); assert.equal(links[0].rel, 'noopener noreferrer')
})

await test('keeps the conversation id for follow-up questions', async () => {
  const { root, w, calls } = await boot({ chat: async () => ({ status: 200, body: { answer: 'ok', answered: true, conversation_id: 'conv-9', sources: [] } }) })
  root.querySelector('.bubble').click()
  await say(root, w, 'first'); await say(root, w, 'second')
  const posts = calls.filter(c => c.url.endsWith('/public/chat')).map(c => JSON.parse(c.opts.body))
  assert.equal(posts[0].conversation_id, null); assert.equal(posts[1].conversation_id, 'conv-9')
})

await test('bullet lists become real lists, still as plain text', async () => {
  const { root, w } = await boot({ chat: async () => ({ status: 200, body: { answer: 'Features:\n- Validation of <b>data</b>\n- JSON Schema\n\nDone.', answered: true, conversation_id: 'c', sources: [] } }) })
  root.querySelector('.bubble').click(); await say(root, w, 'hi')
  const items = [...root.querySelectorAll('.m.bot ul li')].map(li => li.textContent)
  assert.deepEqual(items, ['Validation of <b>data</b>', 'JSON Schema'])
  assert.equal(root.querySelector('.m.bot li b'), null)
})

await test('malicious answer text never becomes HTML', async () => {
  const evil = '<img src=x onerror="window.pwned=1"><script>window.pwned=2</script> **hi**'
  const { root, w } = await boot({ chat: async () => ({ status: 200, body: { answer: evil, answered: true, conversation_id: 'c', sources: [] } }) })
  root.querySelector('.bubble').click()
  await say(root, w, 'hi')
  assert.equal(root.querySelector('.msgs img'), null)
  assert.equal(root.querySelector('.msgs script'), null)
  assert.ok(root.querySelector('.msgs').textContent.includes('<img src=x'))
  assert.equal(w.pwned, undefined)
})

await test('user text is shown as text, not HTML', async () => {
  const { root, w } = await boot({ chat: async () => ({ status: 200, body: { answer: 'ok', answered: true, conversation_id: 'c', sources: [] } }) })
  root.querySelector('.bubble').click()
  await say(root, w, '<b>bold</b>')
  assert.equal(root.querySelector('.m.user b'), null)
  assert.equal(root.querySelector('.m.user').textContent, '<b>bold</b>')
})

await test('unanswered questions show the contact email as a mailto link', async () => {
  const { root, w } = await boot({ chat: async () => ({ status: 200, body: { answer: 'Not sure.', answered: false, conversation_id: 'c', sources: [] } }) })
  root.querySelector('.bubble').click()
  await say(root, w, 'refund?')
  assert.equal(root.querySelector('.src a').href, 'mailto:help@shop.com')
})

await test('friendly messages for rate limit, plan limit, outage and network failure', async () => {
  const cases = [
    [429, { detail: 'rate_limited' }, /quickly/], [429, { detail: 'limit_reached' }, /unavailable/],
    [503, { detail: 'busy' }, /busy/], [500, {}, /went wrong/],
  ]
  for (const [status, body, re] of cases) {
    const { root, w } = await boot({ chat: async () => ({ status, body }) })
    root.querySelector('.bubble').click(); await say(root, w, 'hi')
    assert.match(root.querySelector('.m.err').textContent, re)
    assert.ok(!root.querySelector('.send').disabled, 'input must unlock after an error')
  }
  const { root, w } = await boot({ chat: async () => { throw new Error('offline') } })
  root.querySelector('.bubble').click(); await say(root, w, 'hi')
  assert.match(root.querySelector('.m.err').textContent, /could not connect/)
})

await test('ignores empty messages and loading twice', async () => {
  const { root, w, calls } = await boot({ chat: async () => ({ status: 200, body: { answer: 'ok', answered: true, conversation_id: 'c', sources: [] } }) })
  root.querySelector('.bubble').click(); await say(root, w, '   ')
  assert.equal(calls.filter(c => c.url.endsWith('/public/chat')).length, 0)
  w.eval(code); await tick(50)
  assert.equal(w.document.querySelectorAll('[data-support-widget]').length, 1)
})

await test('Escape closes the panel', async () => {
  const { root, w } = await boot({ chat: async () => ({ status: 200, body: {} }) })
  root.querySelector('.bubble').click()
  root.querySelector('textarea').dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
  assert.ok(!root.querySelector('.panel').classList.contains('open'))
})

console.log(`\n${passed} widget tests passed`)
process.exit(0)
