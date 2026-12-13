const assert = require('node:assert/strict')
const { test, after } = require('node:test')
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')
const vm = require('node:vm')
const { version } = require('../dashboard/manifest.json')

const home = fs.mkdtempSync(path.join(os.tmpdir(), 'codex-desktop-'))
for (const key of ['HOME', 'USERPROFILE', 'TMPDIR', 'TEMP', 'TMP', 'HERMES_HOME', 'CODEX_HOME']) {
  process.env[key] = home
}
after(() => fs.rmSync(home, { recursive: true, force: true }))

const { JSDOM } = require('jsdom')
const React = require('react')
const { createElement: h, act } = React
const { createRoot } = require('react-dom/client')
const { QueryClient, QueryClientProvider, useQuery, useQueryClient, useMutation } = require('@tanstack/react-query')

const dom = new JSDOM('<main></main>')
global.window = dom.window
global.document = window.document
global.Event = window.Event
global.IS_REACT_ACT_ENVIRONMENT = true
after(() => dom.window.close())

function fixture() {
  const accounts = ['alice', 'bob'].map((label, i) => ({
    id: label, index: i + 1, label, status: 'ok', virtual_provider_id: 'codex-' + label,
    quota: { weekly_used_pct: 15, session_used_pct: 10 }, model_cooldowns: []
  }))
  return {
    accounts, strategy: 'fill_first', settings: { ui_language: 'en', expose_account_providers: true },
    summary: { healthy: 2, eligible: 2, total: 2, next_slot: 1, model: 'model-a' },
    chat_model: { provider: 'openai-codex', model: 'model-a', using_any_codex: true, using_codex_pool: true,
      recommended_model: 'model-a', available_models: ['model-a', 'model-b'] },
    diagnostics: { backend_version: version, protocol: 3 }
  }
}

async function mount(t, state = fixture(), respond = () => state) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { gcTime: Infinity } } })
  client.setQueryData(['plugin', 'codex-multi-account', 'state', 'default'], state)
  const calls = []
  const notices = []
  const polls = new Set()
  const widgets = {}
  const text = () => document.body.textContent
  const click = async label => {
    const button = Array.from(document.querySelectorAll('button')).find(b => b.textContent === label)
    assert.ok(button, 'Missing button ' + label)
    await act(async () => button.click())
  }
  const ctx = {
    onEvent() {},
    register(widget) { widgets[widget.id] = widget },
    registerSettingsPage(widget) { widgets.settings = widget },
    registerMany(items) { for (const item of items) widgets[item.id] = item },
    setInterval(handler) {
      polls.add(handler)
      return () => polls.delete(handler)
    },
    async rest(url, options) {
      calls.push({ url, method: options?.method, body: options?.body })
      return respond(url, options?.method)
    }
  }
  const box = ({ children }) => h('div', null, children)
  const sdk = {
    Badge: box, Button: ({ onClick, disabled, children }) => h('button', { onClick, disabled }, children),
    ConfirmDialog: () => null, CopyButton: box, Dialog: ({ open, children }) => open ? h('div', null, children) : null,
    DialogContent: box, DialogDescription: box, DialogFooter: box, DialogHeader: box, DialogTitle: box,
    EmptyState: box, ErrorState: ({ title }) => h('div', null, title), Input: box, ListRow: box, Loader: box,
    MODEL_MENU_ROW_AREA: 'model-menu', PALETTE_AREA: 'palette', STATUSBAR_AREAS: { right: 'right' },
    Select: ({ value, onValueChange }) => {
      const choices = value === 'device_code' || value === 'json' ? ['json']
        : value.startsWith('model-') ? ['model-a', 'model-b'] : ['openai-codex', 'codex-bob']
      return h('div', null, ...choices.map(item => h('button', { key: item, onClick: () => onValueChange(item) }, item)))
    },
    SelectContent: box, SelectItem: box, SelectTrigger: box, SelectValue: box, Separator: box, StatusDot: box,
    Textarea: box, Tip: box, ToggleRow: box, cn: (...args) => args.filter(Boolean).join(' '),
    host: { state: { profile: { get: () => 'default' }, model: { get: () => 'model-a' } }, notify: message => notices.push(message), notifyError: message => notices.push(message) },
    icons: {}, isSubmitEnter: () => false, pluginSettingsHref: s => s, relativeTime: () => 'now',
    queryClient: client, useI18n: () => ({ locale: state.settings.ui_language }), useQuery, useQueryClient,
    useMutation, useValue: source => source.get()
  }
  const entry = fs.readFileSync(path.join(__dirname, '..', 'desktop', 'plugin.js'), 'utf8')
  const module = new vm.SourceTextModule(entry)
  await module.link(name => {
    const source = { react: React, '@hermes/plugin-sdk': sdk }[name]
    assert.ok(source, 'Unexpected dependency ' + name)
    return new vm.SyntheticModule(Object.keys(source), function () {
      for (const [key, value] of Object.entries(source)) this.setExport(key, value)
    })
  })
  await module.evaluate()
  module.namespace.default.register(ctx)
  const root = createRoot(document.querySelector('main'))
  t.after(async () => {
    await act(async () => root.unmount())
    client.clear()
  })
  await act(async () => {
    root.render(h(QueryClientProvider, { client }, widgets.settings.render(), widgets['statusbar-chip'].render()))
  })
  return { text, click, calls, widgets, notices, polls }
}

test('a failed file selection discards the previous import and ignores a late read', async t => {
  const { click, calls, text } = await mount(t)
  await click('+ Add ChatGPT Account')
  await click('json')
  const select = async (name, read) => {
    const input = document.querySelector('input[type=file]')
    Object.defineProperty(input, 'files', { configurable: true, value: [{ name, text: read }] })
    await act(async () => input.dispatchEvent(new window.Event('change', { bubbles: true })))
  }
  await select('first.json', async () => '{"marker":"first"}')
  assert.match(text(), /first\.json/)
  await select('bad.json', async () => 'invalid')
  assert.doesNotMatch(text(), /first\.json/)
  assert.match(text(), /Invalid JSON/)
  await click('Import JSON')
  assert.equal(calls.length, 0)
  const slow = Promise.withResolvers()
  await select('slow.json', () => slow.promise)
  await click('Import JSON')
  assert.equal(calls.length, 0)
  await select('latest.json', async () => '{"marker":"latest"}')
  await act(async () => slow.resolve('{"marker":"obsolete"}'))
  await click('Import JSON')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/accounts/import-json')
  assert.deepEqual(calls[0].body.payload, { marker: 'latest' })
})

test('closing sign-in cancels only its own attempt and reports a concurrent approval once', async t => {
  const data = fixture()
  const start = Promise.withResolvers()
  const poll = Promise.withResolvers()
  const cancel = Promise.withResolvers()
  const pending = { session_id: 'second', flow: 'device_code', status: 'pending', user_code: 'second-code' }
  let started = 0
  const { click, calls, polls, notices, text } = await mount(t, data, (url, method) => {
    if (url === '/oauth/start') return ++started === 1 ? start.promise : pending
    if (url === '/oauth/first') return { status: 'cancelled' }
    if (url === '/oauth/second') return method === 'DELETE' ? cancel.promise : poll.promise
    return data
  })
  await click('+ Add ChatGPT Account')
  await click('Start Sign-In')
  await click('Cancel')
  await click('+ Add ChatGPT Account')
  await click('Start Sign-In')
  await act(async () => start.resolve({ ...pending, session_id: 'first' }))
  assert.deepEqual(calls.filter(c => c.method === 'DELETE').map(c => c.url), ['/oauth/first'])
  assert.match(text(), /second-code/)
  assert.equal(polls.size, 1)
  const [checkStatus] = polls
  const checking = checkStatus()
  await click('Cancel')
  await act(async () => {
    poll.resolve({ ...pending, status: 'approved' })
    await checking
    cancel.resolve({ status: 'approved', cancelled: false })
  })
  assert.deepEqual(calls.filter(c => c.method === 'DELETE').map(c => c.url), ['/oauth/first', '/oauth/second'])
  assert.equal(polls.size, 0)
  assert.deepEqual(notices, ['Sign-in completed and the account was saved.'])
})

test('pinning only submits an eligible model and the chosen seat', async t => {
  const data = fixture()
  data.accounts[1].model_cooldowns = [{ model: 'model-a', kind: 'entitlement', until: Date.now() / 1000 + 3600 }]
  const { click, calls, text } = await mount(t, data)
  await click('codex-bob')
  assert.match(text(), /No eligible account/)
  await click('Apply')
  assert.equal(calls.length, 0)
  await click('model-b')
  await click('Apply')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/activate-model')
  assert.equal(calls[0].body.provider, 'codex-bob')
  assert.equal(calls[0].body.model, 'model-b')
})

test('Vietnamese diagnostics flag an old backend and show model-specific availability', async t => {
  const data = fixture()
  data.settings.ui_language = 'vi'
  data.diagnostics.protocol = 2
  data.accounts[1].quota.last_error = 'Invalid quota record'
  data.accounts[0].model_blocked = true
  data.accounts[0].model_cooldowns = [{ model: 'model-a', until: Date.now() / 1000 + 3600, kind: 'window' }]
  data.summary.eligible = 1
  data.summary.next_slot = 2
  const { text, widgets } = await mount(t, data)
  assert.match(text(), /khởi động lại Hermes Gateway/)
  assert.match(text(), /Dữ liệu hạn mức bị lỗi/)
  assert.doesNotMatch(text(), /Invalid quota record/)
  assert.match(text(), /Codex 1\/2 · → #2 · 85%/)
  assert.match(widgets['balance-pool'].data.label, /Ưu tiên/)
  const decorate = widgets['model-menu-quota-badge'].data.decorate
  assert.equal(decorate({ provider: 'openai-codex', model: 'model-a' }).badge, '85% · 1/2')
  assert.equal(decorate({ provider: 'openai-codex', model: 'model-b' }).badge, '85% · 2/2')
})
