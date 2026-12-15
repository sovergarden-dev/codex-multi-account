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
    diagnostics: { backend_version: version, protocol: 7 }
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
    onEvent(name, listener) { widgets[name] = listener },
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
    ConfirmDialog: ({ open, onConfirm, confirmLabel, description }) => {
      const [error, setError] = React.useState('')
      const confirm = async () => {
        try {
          await onConfirm()
        } catch (err) {
          setError(err.message)
        }
      }
      return open ? h('div', null, description, error, h('button', { onClick: confirm }, confirmLabel)) : null
    },
    CopyButton: box, Dialog: ({ open, children }) => open ? h('div', null, children) : null,
    DialogContent: box, DialogDescription: box, DialogFooter: box, DialogHeader: box, DialogTitle: box,
    EmptyState: box, ErrorState: ({ title }) => h('div', null, title), Input: box, ListRow: box, Loader: box,
    MODEL_MENU_ROW_AREA: 'model-menu', PALETTE_AREA: 'palette', STATUSBAR_AREAS: { right: 'right' },
    Select: ({ value, onValueChange }) => {
      const choices = ['browser', 'device_code', 'json'].includes(value) ? ['browser', 'json', 'device_code']
        : value.startsWith('model-') ? ['model-a', 'model-b'] : ['openai-codex', 'codex-bob']
      return h('div', null, ...choices.map(item => h('button', { key: item, onClick: () => onValueChange(item) }, item)))
    },
    SelectContent: box, SelectItem: box, SelectTrigger: box, SelectValue: box, Separator: box, StatusDot: box,
    Textarea: box, Tip: ({ label, children }) => h('div', { 'data-tip': label }, children), ToggleRow: box, cn: (...args) => args.filter(Boolean).join(' '),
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
  return { client, text, click, calls, widgets, notices, polls, opened }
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
  data.diagnostics.protocol = 6
  data.accounts[1].quota.last_error = 'Invalid quota record'
  data.accounts[0].model_blocked = true
  data.accounts[0].model_cooldowns = [{ model: 'model-a', until: Date.now() / 1000 + 3600, kind: 'window' }]
  data.summary.eligible = 1
  data.summary.next_slot = 2
  const { text, widgets, click, calls } = await mount(t, data)
  assert.match(text(), /khởi động lại Hermes Gateway/)
  assert.equal(document.querySelector('button[aria-label="Auto-ping · alice"]').disabled, true)
  assert.equal(document.querySelector('[role=switch]').disabled, true)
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

for (const [lang, priority, pinned, left] of [
  ['en', 'Pool priority #1', 'Main chat pinned to #2', '84% left'],
  ['vi', 'Ưu tiên nhóm #1', 'Chat chính ghim #2', 'Còn 84%']
]) {
  test('the GPT tooltip distinguishes a pinned chat from pool priority in ' + lang, async t => {
    const data = fixture()
    data.settings.ui_language = lang
    data.accounts[0].quota = { weekly_used_pct: 16 }
    data.accounts[1].assigned_seat_id = 'codex-bob'
    Object.assign(data.chat_model, { provider: 'codex-bob', using_codex_seat: true, using_codex_pool: false, pinned_account_label: 'bob' })
    await mount(t, data)
    const chip = [...document.querySelectorAll('button')].find(b => b.textContent.startsWith('GPT '))
    assert.equal(chip.textContent, 'GPT 2/2 · → #1 · 84%')
    const tip = chip.closest('[data-tip]').getAttribute('data-tip')
    assert.ok(tip.includes(priority))
    assert.ok(tip.includes(pinned))
    assert.ok(tip.includes(left))
  })
}

test('the tooltip identifies a chat provider outside the shared pool', async t => {
  const data = fixture()
  Object.assign(data.chat_model, { using_any_codex: false, using_codex_pool: false, provider: 'other' })
  await mount(t, data)
  const chip = [...document.querySelectorAll('button')].find(b => b.textContent.startsWith('GPT '))
  assert.match(chip.closest('[data-tip]').getAttribute('data-tip'), /Main chat uses other/)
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

test('quota actions report skipped, concurrent, removed and updated accounts accurately', async t => {
  const data = fixture()
  const results = [{ updated: 0, skipped: 2 }, { updated: 0, in_progress: 1 }, null, { updated: 1 }]
  const { click, notices, widgets } = await mount(t, data, url => {
    if (url !== '/refresh-quota') return data
    const result = results.shift()
    if (!result) throw new Error('400: account_not_found')
    return { ...data, refresh_result: result }
  })
  await click('Refresh All Quotas')
  await act(async () => widgets['refresh-quotas'].data.run())
  await click('Check Quota')
  await click('Check Quota')
  assert.deepEqual(notices, [
    'No quota updates were needed or available.',
    'A quota check is already in progress.',
    'This account is no longer in the list. Check the updated accounts.',
    'Refreshed ChatGPT 5h / 7d usage windows.'
  ])
})

test('an overdue Reset identifies the account to re-enable and refresh', async t => {
  const data = fixture()
  data.settings.ui_language = 'vi'
  data.reset_pending = true
  data.reset_status = 'unknown'
  data.reset_owner_slot = 2
  data.accounts[1].status = 'parked'
  const { text, calls } = await mount(t, data)
  assert.match(text(), /Reset.*#2.*[Bb]ật lại.*làm mới hạn mức/)
  assert.equal(calls.length, 0)
})

for (const [locale, label, card] of [['vi', 'Đã tắt', 'Đã tắt · giữ vị trí #2'], ['en', 'Off', 'Off · slot #2']]) {
  test('disabled account history and card agree in ' + locale, async t => {
    const data = fixture()
    data.settings.ui_language = locale
    data.accounts[1].status = 'parked'
    data.history = [{ at: Date.now() / 1000, kind: 'parked', slot: 2 }]
    const { text } = await mount(t, data)
    assert.ok(text().includes(card))
    assert.equal(document.querySelector('details time').parentElement.lastElementChild.textContent, label)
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

async function waitForUi(condition) {
  const deadline = Date.now() + 2500
  while (!condition() && Date.now() < deadline) {
    await act(async () => new Promise(resolve => setImmediate(resolve)))
  }
  assert.ok(condition(), 'Expected UI update did not arrive')
}

test('a parked main-chat pin can be enabled and only asks for confirmation when switched off', async t => {
  const data = fixture()
  data.chat_model.provider = 'codex-bob'
  Object.assign(data.accounts[1], { assigned_seat_id: 'codex-bob', status: 'parked', virtual_provider_id: null })
  const enabled = structuredClone(data)
  Object.assign(enabled.accounts[1], { status: 'ok', virtual_provider_id: 'codex-bob' })
  const { calls, click, text } = await mount(t, data, url => url.endsWith('/unpark') ? enabled : data)
  const toggle = document.querySelectorAll('[role=switch]')[1]
  const controls = toggle.parentElement
  await act(async () => toggle.click())
  await waitForUi(() => toggle.getAttribute('aria-checked') === 'true')
  assert.equal(toggle.parentElement, controls)
  assert.equal(controls.querySelectorAll('button').length, 2)
  assert.ok(controls.querySelector('[aria-label^="Auto-ping"]'))
  assert.match(text(), /Use Next/)
  await act(async () => toggle.click())
  assert.match(text(), /Main chat is pinned/)
  assert.equal(calls.length, 1)
  await click('Turn off')
  assert.deepEqual(calls.map(c => c.url), ['/accounts/bob/unpark', '/accounts/bob/park'])
})

test('a stale removal refreshes the list and closes the outdated confirmation', async t => {
  const data = fixture()
  data.accounts[1].can_remove = true
  const current = fixture()
  current.accounts = [{ ...current.accounts[0], label: 'bob' }]
  current.summary = { ...current.summary, total: 1, eligible: 1 }
  const { click, calls, notices } = await mount(t, data, (url, method) => {
    if (method === 'DELETE') throw new Error('400: account_not_found')
    return current
  })
  await click('Remove')
  await click('Remove Account')
  assert.deepEqual(calls.map(c => c.url), ['/accounts/bob', '/state'])
  assert.equal(document.querySelectorAll('[role=switch]').length, 1)
  assert.equal([...document.querySelectorAll('button')].some(b => b.textContent === 'Remove Account'), false)
  assert.deepEqual(notices, ['This account is no longer in the list. Check the updated accounts.'])
})

for (const delayed of ['read', 'write']) {
  test('a late ' + delayed + ' cannot replace a newer pool snapshot', async t => {
    const current = fixture()
    current.snapshot_us = 1
    const late = Promise.withResolvers()
    const next = fixture()
    next.snapshot_us = 3
    next.accounts[1].status = 'parked'
    Object.assign(next.summary, { eligible: 1, enabled: 1 })
    const { client, text } = await mount(t, current, url => {
      const isDelayed = delayed === 'read' ? url === '/state' : url.endsWith('/park')
      return isDelayed ? late.promise : next
    })
    const toggle = document.querySelectorAll('[role=switch]')[1]
    const key = ['plugin', 'codex-multi-account', 'state', 'default']
    let read
    if (delayed === 'read') await act(async () => { read = client.invalidateQueries() })
    await act(async () => toggle.click())
    if (delayed === 'write') await act(async () => client.invalidateQueries())
    assert.equal(client.getQueryData(key).snapshot_us, 3)
    await act(async () => {
      late.resolve({ ...current, snapshot_us: 2 })
      await read
    })
    await waitForUi(() => !client.isFetching() && !client.isMutating() && toggle.getAttribute('aria-checked') === 'false')
    assert.equal(client.getQueryData(key).snapshot_us, 3)
    assert.match(text(), /Off · slot #2/)
    assert.match(text(), /GPT 1\/1 · → #1/)
  })
}

async function selectPing(name, value) {
  await act(async () => {
    const el = document.querySelector('select[name=' + name + ']')
    el.value = value
    el.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
}

test('the schedule draft follows pool pause, resume and changes to other accounts', async t => {
  const data = fixture()
  data.accounts[0].auto_ping = { mode: 'off', revision: '' }
  data.ping_pool = { configured: 2, paused: false, daily_max: 6 }
  let latest = data
  const delayed = Promise.withResolvers()
  let reads = 0
  const { client } = await mount(t, data, url => {
    if (url.endsWith('/ping-models')) return { models: ['small'], suggested_model: 'small' }
    if (url !== '/ping-preview') return latest
    if (++reads === 1) return delayed.promise
    const { paused, daily_max } = latest.ping_pool
    return { times: [1700010000], earliest: paused ? null : 1700016000, reason: paused ? 'paused' : null, daily_max }
  })
  await act(async () => document.querySelector('button[aria-label^="Auto-ping"]').click())
  await selectPing('ping-mode', 'schedule')
  const update = async (paused, daily_max) => {
    const previous = reads
    latest = { ...latest, ping_pool: { configured: 2, paused, daily_max } }
    await act(async () => client.invalidateQueries())
    await waitForUi(() => reads > previous && document.querySelector('[data-schedule-preview]'))
    return document.querySelector('[data-schedule-preview]').textContent
  }
  assert.match(await update(true, 6), /Paused for all accounts/)
  await act(async () => delayed.resolve({ times: [1700010000], earliest: 1700016000, daily_max: 1 }))
  const preview = document.querySelector('[data-schedule-preview]').textContent
  assert.match(preview, /Paused for all accounts/)
  assert.doesNotMatch(preview, /Earliest possible ping/)
  assert.match(await update(false, 6), /Earliest possible ping/)
  assert.match(await update(false, 8), /up to 8 attempts/)
  assert.equal(document.querySelector('[name=ping-mode]').value, 'schedule')
})

test('a second window turns ping off while the first draft is open', async t => {
  const data = fixture()
  data.accounts[0].auto_ping = { mode: 'reset', model: 'small', revision: 'A', today: 1 }
  const latest = structuredClone(data)
  latest.accounts[0].auto_ping = { mode: 'off', revision: 'B', today: 1 }
  const { text, calls, click, client } = await mount(t, data, url =>
    url.endsWith('/ping-models') ? { models: ['small'], suggested_model: 'small' } : latest)
  await act(async () => document.querySelector('button[aria-label="Auto-ping · alice"]').click())
  await act(async () => client.invalidateQueries())
  await waitForUi(() => text().includes('Auto-ping settings changed'))
  assert.match(text(), /Auto-ping settings changed/)
  await click('Save')
  assert.equal(calls.filter(c => c.method === 'POST').length, 0)
  await click('Reload settings')
  assert.equal(document.querySelector('[name=ping-mode]').value, 'off')
  await selectPing('ping-mode', 'reset')
  await click('Save')
  assert.equal(calls.find(c => c.url.endsWith('/auto-ping')).body.expected_revision, 'B')
})

test('a revision conflict blocks resubmission until the latest settings are reviewed', async t => {
  const data = fixture()
  const { calls, click, text } = await mount(t, data, url => {
    if (url.endsWith('/ping-models')) return { models: ['small'], suggested_model: 'small' }
    if (url.endsWith('/auto-ping')) throw new Error('409: ping_changed')
    return data
  })
  await act(async () => document.querySelector('button[aria-label="Auto-ping · alice"]').click())
  await selectPing('ping-mode', 'reset')
  await click('Save')
  assert.match(text(), /Auto-ping settings changed/)
  await click('Save')
  assert.equal(calls.filter(c => c.url.endsWith('/auto-ping')).length, 1)
})

for (const situation of ['complete', 'partial', 'lost', 'in-progress', 'newer event']) {
  test('background quota refresh with settings and chip · ' + situation, async t => {
    const data = fixture()
    data.snapshot_us = 10
    data.quota_stale = true
    const next = fixture()
    next.snapshot_us = 20
    next.quota_stale = false
    next.accounts[0].quota.session_used_pct = 75
    const delayed = Promise.withResolvers()
    const { calls, client, text, widgets } = await mount(t, data, url => url === '/state' ? next : delayed.promise)
    const emit = widgets['plugin.codex-multi-account.updated']
    assert.deepEqual(calls.map(c => c.url), ['/refresh-quota'])
    const observed = situation === 'newer event' ? 25 : 15
    await act(async () => {
      emit({ payload: { reason: 'quota', observed_us: observed } })
      if (situation === 'lost') delayed.reject(new Error('disconnected'))
      else if (situation === 'partial') delayed.resolve({ accounts: [] })
      else delayed.resolve({ ...next, refresh_result: { updated: 1, in_progress: situation === 'in-progress' ? 1 : 0 } })
    })
    await waitForUi(() => !client.isFetching() && text().includes('25%/85%'))
    if (situation === 'complete') await act(async () => emit({ payload: { reason: 'quota', observed_us: 15 } }))
    const paths = calls.map(c => c.url)
    assert.deepEqual(paths, situation === 'complete' ? ['/refresh-quota'] : ['/refresh-quota', '/state'])
    assert.equal(client.getQueryData(['plugin', 'codex-multi-account', 'state', 'default']).snapshot_us, 20)
    assert.match(text(), /GPT 2\/2 · → #1 · 25%\/85%/)
  })
}

for (const [lang, refresh, save, message, modelHint] of [
  ['vi', 'Làm mới hạn mức', 'Lưu', 'Đã cập nhật 2 · Đang kiểm tra 1', 'Đang dùng small. Khi lưu sẽ chuyển sang large.'],
  ['en', 'Refresh All Quotas', 'Save', 'Updated: 2 · Still checking: 1', 'Saved model: small. Saving will switch to large.']
]) {
  test('mixed quota counts and changed Auto suggestion in ' + lang, async t => {
    const data = fixture()
    data.settings.ui_language = lang
    data.accounts[0].auto_ping = { mode: 'reset', model: 'small', auto_selected: true, today: 0, revision: 'old' }
    const { calls, notices, click, text } = await mount(t, data, url => {
      if (url.endsWith('/ping-models')) return { models: ['large', 'small'], suggested_model: 'large' }
      if (url === '/refresh-quota') return { ...data, refresh_result: { updated: 2, in_progress: 1 } }
      return data
    })
    await click(refresh)
    assert.deepEqual(notices, [message])
    await act(async () => document.querySelector('button[aria-label^="Auto-ping"]').click())
    assert.ok(text().includes(modelHint))
    assert.equal(calls.filter(c => c.url.endsWith('/auto-ping')).length, 0)
    await selectPing('ping-model', 'small')
    assert.ok(!text().includes(modelHint))
    await selectPing('ping-model', 'auto')
    await click(save)
    assert.equal(calls.find(c => c.url.endsWith('/auto-ping')).body.expected_model, 'large')
  })
}

test('auto-ping previews Auto and only enables on save without an extra checkbox', async t => {
  const data = fixture()
  const catalog = { models: ['large', 'small'], suggested_model: 'small' }
  const { calls, click, text } = await mount(t, data, url => url.endsWith('/ping-models') ? catalog : data)
  assert.equal(calls.filter(c => c.url.includes('ping')).length, 0)
  await act(async () => document.querySelector('button[aria-label="Auto-ping · alice"]').click())
  await selectPing('ping-mode', 'reset')
  const select = document.querySelector('select[name=ping-model]')
  assert.equal(select.value, 'auto')
  assert.equal(select.selectedOptions[0].textContent, 'Auto · small')
  assert.equal(document.querySelector('input[name=ping-consent]'), null)
  assert.match(text(), /may use quota/)
  assert.equal(calls.filter(c => c.method === 'POST').length, 0)
  await click('Save')
  assert.deepEqual(calls.filter(c => c.url.endsWith('/auto-ping')), [
    { url: '/accounts/alice/auto-ping', method: 'POST', body: { mode: 'reset', model: 'auto', expected_model: 'small', expected_revision: '' } }
  ])
})

test('a saved manual model stays selected and can be changed explicitly', async t => {
  const data = fixture()
  data.accounts[0].auto_ping = { mode: 'reset', model: 'chosen', today: 0, revision: 'manual' }
  const { calls, click } = await mount(t, data, url => url.endsWith('/ping-models') ? { models: ['small', 'chosen'], suggested_model: 'small' } : data)
  const ping = document.querySelector('button[aria-label="Auto-ping · alice"]')
  assert.equal(ping.getAttribute('aria-pressed'), 'true')
  await act(async () => ping.click())
  assert.equal(document.querySelector('select[name=ping-model]').value, 'chosen')
  await selectPing('ping-model', 'small')
  await click('Save')
  assert.deepEqual(calls.find(c => c.url.endsWith('/auto-ping')).body, { mode: 'reset', model: 'small', expected_revision: 'manual' })
})

test('an unavailable catalog blocks activation but still allows turning ping off', async t => {
  const data = fixture()
  data.accounts[0].auto_ping = { mode: 'reset', model: 'small', today: 0, revision: 'active' }
  const { calls, click } = await mount(t, data, url => {
    if (url.endsWith('/ping-models')) throw new Error('offline')
    return data
  })
  await act(async () => document.querySelector('button[aria-label="Auto-ping · alice"]').click())
  await click('Save')
  assert.equal(calls.filter(c => c.method === 'POST').length, 0)
  await selectPing('ping-mode', 'off')
  await click('Save')
  assert.deepEqual(calls.find(c => c.url.endsWith('/auto-ping')).body, { mode: 'off', expected_revision: 'active' })
})

test('Vietnamese quota times follow the plugin locale and expose remaining percentages', async t => {
  const data = fixture()
  data.settings.ui_language = 'vi'
  const now = Date.now()
  data.accounts[0].quota = { session_used_pct: 75, weekly_used_pct: 16, fetched_at: now / 1000 - 135,
    session_reset_at: new Date(now + 3600_000).toISOString(), weekly_reset_at: new Date(now + 6 * 86400_000).toISOString() }
  const { text } = await mount(t, data)
  assert.match(text(), /2 phút trước/)
  assert.match(text(), /sau 1 giờ/)
  assert.match(text(), /sau 6 ngày/)
  const bars = [...document.querySelectorAll('[role=meter]')]
  assert.deepEqual(bars.slice(0, 2).map(el => el.getAttribute('aria-valuenow')), ['25', '84'])
  assert.match(text(), /GPT 2\/2 · → #1 · 25%\/84%/)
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
      if (url === '/ping-preview') return { times: [1700010000, 1700028000, 1700046000], reason: 'interval', earliest: 1700028000, daily_max: 3 * count }
      return url.endsWith('/ping-models') ? { models: ['gpt-5.6-terra', 'large'], suggested_model: 'gpt-5.6-terra' } : data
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
    assert.equal(document.querySelector('select[name=ping-model]').value, 'auto')
    assert.equal(document.querySelector('input[name=ping-catchup]').checked, false)
    assert.equal(calls.find(c => c.url === '/ping-preview').body.entry_id, 'id-0')
    assert.equal(document.querySelectorAll('[data-schedule-preview] time').length, 3)
    assert.match(document.querySelector('[data-schedule-preview]').textContent, /5 hours|5 giờ/)
    assert.match(text(), /9Router/)
    assert.equal(calls.filter(c => c.url.endsWith('/auto-ping')).length, 0)
  })
}
