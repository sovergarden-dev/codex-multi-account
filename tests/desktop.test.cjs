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
    diagnostics: { backend_version: version, protocol: 5 }
  }
}

async function mount(t, state = fixture(), respond = () => state) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { gcTime: Infinity } } })
  client.setQueryData(['plugin', 'codex-multi-account', 'state', 'default'], state)
  const calls = []
  const notices = []
  const opened = []
  const polls = new Set()
  const widgets = {}
  const text = () => document.body.textContent
  const click = async label => {
    const button = Array.from(document.querySelectorAll('button')).find(b => b.textContent === label)
    assert.ok(button, 'Missing button ' + label)
    await act(async () => button.click())
  }
  const ctx = {
    os: { openExternal: async url => opened.push(url) },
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
    ConfirmDialog: ({ open, onConfirm, confirmLabel, description }) => open ? h('div', null, description, h('button', { onClick: onConfirm }, confirmLabel)) : null, CopyButton: box, Dialog: ({ open, children }) => open ? h('div', null, children) : null,
    DialogContent: box, DialogDescription: box, DialogFooter: box, DialogHeader: box, DialogTitle: box,
    EmptyState: box, ErrorState: ({ title }) => h('div', null, title), Input: box, ListRow: box, Loader: box,
    MODEL_MENU_ROW_AREA: 'model-menu', PALETTE_AREA: 'palette', STATUSBAR_AREAS: { right: 'right' },
    Select: ({ value, onValueChange }) => {
      const choices = ['browser', 'device_code', 'json'].includes(value) ? ['browser', 'json', 'device_code']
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
  return { text, click, calls, widgets, notices, polls, opened }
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

test('browser failures offer retry or an explicit device code without polling a failed session', async t => {
  const data = fixture()
  data.settings.ui_language = 'vi'
  const issues = [
    { reason: 'access_denied', port: 1455, code: 10013 },
    { reason: 'address_in_use', port: 1455, code: 10048 }
  ]
  const { click, calls, text, polls } = await mount(t, data, url => {
    if (url !== '/oauth/start') return data
    const issue = issues.shift()
    return issue
      ? { status: 'error', session_id: 'attempt', flow: 'browser', callback_error: issue }
      : { status: 'pending', session_id: 'device', flow: 'device_code', user_code: 'example-code' }
  })
  await click('+ Thêm tài khoản ChatGPT')
  await click('browser')
  await click('Bắt đầu đăng nhập')
  assert.match(text(), /từ chối.*1455.*10013/)
  assert.equal(polls.size, 0)
  assert.deepEqual(calls.map(c => c.body.flow), ['browser'])
  await click('Thử lại')
  assert.match(text(), /1455.*đang được sử dụng.*10048/)
  assert.doesNotMatch(text(), /10013/)
  assert.equal(polls.size, 0)
  assert.deepEqual(calls.map(c => c.body.flow), ['browser', 'browser'])
  await click('Dùng mã thiết bị')
  assert.deepEqual(calls.map(c => c.body.flow), ['browser', 'browser', 'device_code'])
  assert.match(text(), /example-code/)
  assert.doesNotMatch(text(), /10048/)
  assert.equal(polls.size, 1)
})

test('a browser retry opens only the new authorization page after the callback becomes available', async t => {
  const url = 'https://example.invalid/authorize'
  const responses = [
    { status: 'error', session_id: 'first', flow: 'browser', callback_error: { reason: 'unavailable', port: 1455, code: 99 } },
    { status: 'pending', session_id: 'second', flow: 'browser', authorize_url: url }
  ]
  const { click, text, opened, polls, calls } = await mount(t, fixture(), () => responses.shift())
  await click('+ Add ChatGPT Account')
  await click('browser')
  await click('Start Sign-In')
  assert.match(text(), /Could not open port 1455.*OS error 99/)
  assert.deepEqual(opened, [])
  await click('Retry')
  assert.deepEqual(calls.map(c => c.body.flow), ['browser', 'browser'])
  assert.deepEqual(opened, [url])
  assert.equal(polls.size, 1)
  assert.doesNotMatch(text(), /Use Device Code|OS error 99/)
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
  const { text, widgets, click, calls } = await mount(t, data)
  assert.match(text(), /khởi động lại Hermes Gateway/)
  assert.match(text(), /Dữ liệu hạn mức bị lỗi/)
  assert.doesNotMatch(text(), /Invalid quota record/)
  assert.match(text(), /GPT 1\/2 · → #2 · 90%\/85%/)
  assert.match(widgets['balance-pool'].data.label, /Ưu tiên/)
  const decorate = widgets['model-menu-quota-badge'].data.decorate
  assert.equal(decorate({ provider: 'openai-codex', model: 'model-a' }).badge, '85% · 1/2')
  assert.equal(decorate({ provider: 'openai-codex', model: 'model-b' }).badge, '85% · 2/2')
  await click('+ Thêm tài khoản ChatGPT')
  await click('browser')
  await click('Bắt đầu đăng nhập')
  assert.equal(calls.length, 0)
  assert.match(document.querySelector('[role=alert]:last-child').textContent, /khởi động lại Hermes Gateway/)
})

for (const [quota, expected] of [
  [{ session_used_pct: 75, weekly_used_pct: 16 }, '25%/84%'],
  [{ session_used_pct: 0, weekly_used_pct: 16 }, '100%/84%'],
  [{ session_used_pct: null, weekly_used_pct: 16 }, '84%'],
  [{ session_used_pct: 99.7 }, '<1%'],
  [{ session_used_pct: 20, weekly_used_pct: 10, uncertain: true }, ''],
  [{}, '']
]) {
  test('GPT status shows remaining 5h then weekly quota for ' + JSON.stringify(quota), async t => {
    const data = fixture()
    data.accounts[0].quota = quota
    await mount(t, data)
    const chip = [...document.querySelectorAll('button')].find(button => button.textContent.includes(' · → #1'))
    assert.equal(chip?.textContent, 'GPT 2/2 · → #1' + (expected ? ' · ' + expected : ''))
  })
}

test('turning off the last ready account asks once and uses its ID', async t => {
  const data = fixture()
  data.accounts[1].status = 'parked'
  data.summary = { ...data.summary, eligible: 1, enabled: 1, parked: 1 }
  const { click, calls, text } = await mount(t, data)
  assert.match(text(), /GPT 1\/1 · → #1 · 90%\/85%/)
  const toggle = document.querySelector('[role=switch][aria-checked=true]')
  assert.equal(toggle.getAttribute('aria-label'), 'Enable account alice')
  await act(async () => toggle.click())
  assert.equal(calls.filter(c => c.method === 'POST').length, 0)
  await click('Turn off')
  assert.deepEqual(calls.filter(c => c.method === 'POST').map(c => c.url), ['/accounts/alice/park'])
})

test('auto-ping requires explicit consent and a verified model for this account', async t => {
  const data = fixture()
  const { calls, click } = await mount(t, data, url => url.endsWith('/ping-models') ? { models: ['small'] } : data)
  assert.equal(calls.filter(c => c.url.includes('ping')).length, 0)
  await act(async () => document.querySelector('button[aria-label="Auto-ping · alice"]').click())
  const choose = async (name, value) => act(async () => {
    const el = document.querySelector('select[name=' + name + ']')
    el.value = value
    el.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
  await choose('ping-mode', 'reset')
  await choose('ping-model', 'small')
  const consent = document.querySelector('input[name=ping-consent]')
  assert.equal(consent.checked, false)
  await click('Save')
  assert.equal(calls.filter(c => c.url.endsWith('/auto-ping')).length, 0)
  await act(async () => consent.click())
  await click('Save')
  assert.deepEqual(calls.filter(c => c.url.endsWith('/auto-ping')), [
    { url: '/accounts/alice/auto-ping', method: 'POST', body: { mode: 'reset', model: 'small', consent: true } }
  ])
})

for (const [locale, count] of [['vi', 1], ['en', 3], ['vi', 6]]) {
  test('account actions remain separate for ' + count + ' long labels in ' + locale, async t => {
    const data = fixture()
    const label = 'Tài khoản cá nhân '.repeat(10)
    data.settings.ui_language = locale
    data.accounts = Array.from({ length: count }, (_, i) => ({
      ...data.accounts[0], can_remove: true, label: label + i, id: 'id-' + i, index: i + 1
    }))
    data.summary = { ...data.summary, enabled: count, total: count, eligible: count }
    data.ping_pool = { configured: count, paused: false, daily_max: count * 3 }
    const { calls, text } = await mount(t, data, url => {
      if (url === '/ping-preview') return { times: [1700010000, 1700028000, 1700046000], daily_max: 3 * count }
      return url.endsWith('/ping-models') ? { models: ['gpt-5.6-terra', 'large'] } : data
    })
    const toggles = document.querySelectorAll('button[role=switch]')
    assert.equal(toggles.length, count)
    assert.equal(document.querySelectorAll('details[data-account-actions]').length, count)
    assert.equal(document.querySelectorAll('button[data-pause-pings]').length, count > 1 ? 1 : 0)
    toggles[0].focus()
    assert.equal(document.activeElement, toggles[0])
    await act(async () => document.querySelector('button[aria-label^="Auto-ping"]').click())
    const mode = document.querySelector('select[name=ping-mode]')
    await act(async () => {
      mode.value = 'schedule'
      mode.dispatchEvent(new Event('change', { bubbles: true }))
    })
    assert.equal(document.querySelector('select[name=ping-model]').value, 'gpt-5.6-terra')
    assert.equal(document.querySelector('input[name=ping-catchup]').checked, false)
    assert.equal(calls.find(c => c.url === '/ping-preview').body.entry_id, 'id-0')
    assert.equal(document.querySelectorAll('[data-schedule-preview] time').length, 3)
    assert.match(text(), /9Router/)
    assert.equal(calls.filter(c => c.url.endsWith('/auto-ping')).length, 0)
  })
}
