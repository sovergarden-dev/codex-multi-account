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
const dom = new JSDOM('<main></main>')
global.window = dom.window
global.document = window.document
global.Event = window.Event
global.IS_REACT_ACT_ENVIRONMENT = true
after(() => dom.window.close())

const React = require('react')
const { createElement: h, act } = React
const { createRoot } = require('react-dom/client')
const { QueryClient, QueryClientProvider, useQuery, useQueryClient, useMutation } = require('@tanstack/react-query')

function fixture() {
  const accounts = ['alice', 'bob'].map((label, i) => ({
    id: label, index: i + 1, label, status: 'ok', virtual_provider_id: 'codex-' + label,
    quota: { weekly_used_pct: 15, session_used_pct: 10 }, model_cooldowns: []
  }))
  return {
    accounts, strategy: 'fill_first',
    settings: {
      ui_language: 'en', expose_account_providers: true, quota_refresh_minutes: 5,
      reserve_5h_enabled: false, reserve_5h_pct: 10, reserve_7d_enabled: false, reserve_7d_pct: 10
    },
    summary: { healthy: 2, eligible: 2, total: 2, next_slot: 1, model: 'model-a' },
    chat_model: { provider: 'openai-codex', model: 'model-a', using_any_codex: true, using_codex_pool: true,
      recommended_model: 'model-a', available_models: ['model-a', 'model-b'] },
    diagnostics: { backend_version: version, protocol: 10 }
  }
}

async function mount(t, state = fixture(), respond = () => state, opts = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { gcTime: Infinity } } })
  if (opts.preseed !== false) {
    client.setQueryData(['plugin', 'codex-multi-account', 'state', 'default'], state)
  }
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
    Badge: ({ variant, children }) => h('span', { 'data-badge': variant || 'default' }, children), Button: ({ variant, size: _size, loading: _loading, asChild: _asChild, children, ...props }) => h('button', variant ? { ...props, 'data-variant': variant } : props, children),
    ConfirmDialog: ({ open, onClose, onConfirm, title, confirmLabel, description }) => {
      const [error, setError] = React.useState('')
      const confirm = async () => {
        try {
          await onConfirm()
        } catch (err) {
          setError(err.message)
        }
      }
      return open ? h('div', null, title && h('h3', { 'data-dialog-title': true }, title), description, error, h('button', { onClick: onClose }, 'Cancel'), h('button', { onClick: confirm }, confirmLabel)) : null
    },
    CopyButton: ({ label, disabled }) => h('button', { type: 'button', disabled }, label), Dialog: ({ open, children }) => open ? h('div', null, children) : null,
    DialogContent: ({ className, children }) => h('div', { 'data-dialog-content': true, className }, children), DialogDescription: box, DialogFooter: box, DialogHeader: box, DialogTitle: ({ children }) => h('h3', { 'data-dialog-title': true }, children),
    EmptyState: box, ErrorState: ({ title, description, children }) => h('div', { 'data-error-state': true }, title, description, children), Input: props => h('input', props),
    ListRow: ({ title, description, hint, action, children }) => h('div', null, title, description, hint, action, children), Loader: () => h('div', { 'data-loader': true }),
    MODEL_MENU_ROW_AREA: 'model-menu', PALETTE_AREA: 'palette', STATUSBAR_AREAS: { right: 'right' },
    Select: ({ value, onValueChange }) => {
      const choices = ['browser', 'device_code', 'json'].includes(value) ? ['browser', 'json', 'device_code']
        : value.startsWith('model-') ? ['model-a', 'model-b'] : ['openai-codex', 'codex-bob']
      return h('div', null, ...choices.map(item => h('button', { key: item, onClick: () => onValueChange(item) }, item)))
    },
    SelectContent: box, SelectItem: box, SelectTrigger: box, SelectValue: box, Separator: box, StatusDot: ({ tone }) => h('span', { 'data-status-dot': tone }),
    Textarea: box, Tip: ({ label, children }) => h('div', { 'data-tip': label }, children), ToggleRow: box, cn: (...args) => args.filter(Boolean).join(' '),
    host: { state: { profile: { get: () => 'default' }, model: { get: () => 'model-a' } }, notify: message => notices.push(message), notifyError: message => notices.push(message) },
    icons: {},
    isSubmitEnter: e => e.key === 'Enter' && !Boolean(e.nativeEvent?.isComposing || e.isComposing) && e.nativeEvent?.keyCode !== 229 && e.keyCode !== 229,
    pluginSettingsHref: s => s, relativeTime: () => 'now',
    queryClient: client, useI18n: opts.omitI18n ? undefined : () => ({ locale: opts.appLocale ?? state?.settings?.ui_language ?? 'en' }), useQuery, useQueryClient,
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

test('a browser retry only opens the new link on an explicit click', async t => {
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
  assert.deepEqual(opened, [])
  await click('Open Authorization Link')
  assert.deepEqual(opened, [url])
  assert.equal(polls.size, 1)
  assert.doesNotMatch(text(), /Use Device Code|OS error 99/)
})

test('remote sign-in accepts a pasted callback without opening the browser or printing the URL', async t => {
  const started = { status: 'pending', session_id: 'remote', flow: 'browser', authorize_url: 'https://example.invalid/authorize', manual_callback: true }
  let attempts = 0
  const { click, text, calls, polls, opened } = await mount(t, fixture(), url => {
    if (url === '/oauth/start') return started
    if (url === '/oauth/remote/callback') {
      if (++attempts === 1) throw new Error('400 callback_mismatch simulated-code')
      return { accepted: true }
    }
    return { ...started, status: 'approved' }
  })
  await click('+ Add ChatGPT Account')
  await click('browser')
  await click('Start Sign-In')
  assert.deepEqual(opened, [])
  const input = document.querySelector('input[name="callback-url"]')
  assert.equal(input.type, 'password')
  const value = 'http://localhost:1455/auth/callback?state=example&code=simulated-code'
  await act(async () => {
    input.value = value
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await click('Confirm')
  assert.equal(calls.at(-1).url, '/oauth/remote/callback')
  assert.equal(calls.at(-1).method, 'POST')
  assert.equal(calls.at(-1).body.callback_url, value)
  assert.doesNotMatch(text(), /simulated-code/)
  assert.match(text(), /this sign-in/)
  await click('Confirm')
  assert.equal(attempts, 2)
  assert.equal(input.value, '')
  assert.equal(document.querySelector('input[name="callback-url"]'), null)
  assert.match(text(), /Checking the sign-in/)
  assert.equal([...document.querySelectorAll('button')].some(b => b.textContent === 'Open Authorization Link'), false)
  await act(async () => { for (const poll of [...polls]) await poll() })
  assert.equal(document.querySelector('input[name="callback-url"]'), null)
  assert.deepEqual(opened, [])
})

test('pinning only submits an eligible model and the chosen seat', async t => {
  const data = fixture()
  data.accounts[1].model_cooldowns = [{ model: 'model-a', kind: 'entitlement', until: Date.now() / 1000 + 3600 }]
  const { click, calls, text } = await mount(t, data, () => ({
    ...data, snapshot_us: 2, activate_result: { provider: 'codex-bob', model: 'model-b' }
  }))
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

test('a rejected quota check offers sign-in and an early recheck on the affected account', async t => {
  const data = fixture()
  data.settings.ui_language = 'vi'
  data.accounts[0].status = 'dead'
  data.accounts[0].status_detail = 'quota_401'
  data.accounts[0].quota.last_error = 'Quota check returned HTTP 401. Sign in again.'
  data.summary.next_slot = 2
  data.summary.eligible = 1
  data.summary.dead = 1
  const { text, click, calls } = await mount(t, data, url =>
    url === '/oauth/start' ? { status: 'pending', session_id: 'reauth-1', flow: 'device_code', user_code: 'code-1' } : data
  )
  assert.match(text(), /HTTP 401.*đăng nhập lại/)
  assert.match(text(), /30 phút/)
  assert.match(text(), /từ lượt chat kế tiếp.*Messaging Gateway/)
  assert.match(text(), /Desktop.*TUI/)
  assert.doesNotMatch(text(), /Quota check returned/)
  const destructiveBadges = [...document.querySelectorAll('[data-badge="destructive"]')].map(el => el.textContent)
  assert.equal(destructiveBadges.includes('1 cần đăng nhập lại'), true)
  await click('Kiểm tra hạn mức')
  const checks = calls.filter(call => call.url === '/refresh-quota')
  assert.deepEqual(checks.map(call => call.body), [{ entry_id: 'alice', force: true }])
  await click('Đăng nhập lại')
  assert.match(text(), /đúng tài khoản ChatGPT/)
  assert.doesNotMatch(text(), /nick ChatGPT thứ 2/)
  await click('Bắt đầu đăng nhập lại')
  const startCall = calls.find(call => call.url === '/oauth/start')
  assert.equal(startCall?.body?.target_entry_id, 'alice')
})

test('Vietnamese diagnostics flag an old backend and show model-specific availability', async t => {
  const data = fixture()
  data.settings.ui_language = 'vi'
  data.diagnostics.protocol = 9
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

test('an outdated switch refreshes before requesting the new confirmation', async t => {
  const current = fixture()
  current.accounts[0].status = 'parked'
  current.summary.eligible = 1
  let requests = 0
  const { calls, click, text } = await mount(t, fixture(), url => {
    if (url.endsWith('/park') && ++requests === 1) throw new Error('409 park_changed')
    return current
  })
  await act(async () => document.querySelectorAll('[role=switch]')[1].click())
  await waitForUi(() => text().includes('last account ready'))
  assert.match(text(), /last account ready/)
  assert.equal(requests, 1)
  await click('Turn off')
  assert.deepEqual(Array.from(calls.at(-1).body.confirmations), ['last'])
})

test('the arrow includes the visible order and reloads after a conflict', async t => {
  const { calls, notices } = await mount(t, fixture(), url => {
    if (url.endsWith('/promote')) throw new Error('409 order_changed')
    return fixture()
  })
  await act(async () => document.querySelector('[data-tip="Move down to #2"] button').click())
  assert.deepEqual(Array.from(calls[0].body.expected_order), ['alice', 'bob'])
  assert.equal(calls[0].body.priority, 1)
  assert.equal(calls.at(-1).url, '/state')
  assert.match(notices[0], /order changed/)
})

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
  assert.deepEqual(Array.from(calls.find(c => c.method === 'POST').body.confirmations), ['last'])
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

for (const [lang, retry, failed, invalid] of [
  ['en', 'Retry', 'Could not load the schedule preview', 'Check the time and time zone'],
  ['vi', 'Thử lại', 'Chưa tải được lịch xem trước', 'Kiểm tra lại giờ và múi giờ']
]) {
  test('schedule preview distinguishes invalid input from a temporary error in ' + lang, async t => {
    const data = fixture()
    data.settings.ui_language = lang
    let error = 503
    const { calls, click, text } = await mount(t, data, url => {
      if (url.endsWith('/ping-models')) return { models: ['a', 'b'], suggested_model: 'a' }
      if (url === '/ping-preview') {
        if (error) throw new Error(String(error))
        return { times: [Date.now() / 1000 + 500], daily_max: 3 }
      }
      return data
    })
    await act(async () => document.querySelector('button[aria-label^="Auto-ping"]').click())
    await selectPing('ping-mode', 'schedule')
    assert.ok(text().includes(failed))
    assert.ok(!text().includes(invalid))
    const first = calls.find(c => c.url === '/ping-preview').body
    assert.equal(first.expected_model, 'a')
    error = 0
    await click(retry)
    assert.deepEqual(calls.at(-1).body, first)
    assert.ok(document.querySelector('[data-schedule-preview]'))
    error = 422
    await selectPing('ping-model', 'b')
    assert.ok(text().includes(invalid))
    assert.ok(!text().includes(failed))
    assert.equal(calls.at(-1).body.model, 'b')
    assert.equal(document.querySelector('[name=ping-model]').value, 'b')
  })
}

test('reload keeps the edited schedule and displays the newer model for comparison', async t => {
  const data = fixture()
  data.accounts[0].auto_ping = { mode: 'reset', model: 'small', revision: 'A' }
  const latest = structuredClone(data)
  latest.accounts[0].auto_ping = { mode: 'reset', model: 'large', revision: 'B' }
  const { client, calls, click, text } = await mount(t, data, url => {
    if (url.endsWith('/ping-models')) return { models: ['small', 'other', 'large'], suggested_model: 'small' }
    if (url === '/ping-preview') return { times: [Date.now() / 1000 + 500], daily_max: 3 }
    return latest
  })
  await act(async () => document.querySelector('button[aria-label^="Auto-ping"]').click())
  await selectPing('ping-mode', 'schedule')
  await selectPing('ping-model', 'other')
  await act(async () => client.invalidateQueries())
  await waitForUi(() => text().includes('Reload settings'))
  await click('Reload settings')
  assert.match(text(), /Saved settings.*large.*Your draft/)
  assert.equal(document.querySelector('[name=ping-mode]').value, 'schedule')
  assert.equal(document.querySelector('[name=ping-model]').value, 'other')
  assert.equal(calls.filter(c => c.url.endsWith('/auto-ping')).length, 0)
  await click('Save')
  const saved = calls.find(c => c.url.endsWith('/auto-ping')).body
  assert.equal(saved.expected_revision, 'B')
  assert.equal(saved.model, 'other')
  assert.equal(saved.schedule.start, '09:30')
})

test('visible schedule refreshes at the slot boundary without changing the draft', async t => {
  const data = fixture()
  let now = Date.now()
  const slot = now / 1000 + 300
  t.mock.method(Date, 'now', () => now)
  Object.defineProperty(document, 'hidden', { configurable: true, value: false })
  t.after(() => { delete document.hidden })
  const { calls } = await mount(t, data, url => {
    if (url.endsWith('/ping-models')) return { models: ['small'], suggested_model: 'small' }
    if (url !== '/ping-preview') return data
    const next = now < slot * 1000 ? slot : slot + 18000
    return { times: [next], refresh_at: next, daily_max: 3 }
  })
  await act(async () => document.querySelector('button[aria-label^="Auto-ping"]').click())
  await selectPing('ping-mode', 'schedule')
  now += 310000
  await act(async () => document.dispatchEvent(new Event('visibilitychange')))
  const previews = calls.filter(c => c.url === '/ping-preview')
  assert.equal(previews.length, 2)
  assert.deepEqual(previews[1].body, previews[0].body)
  assert.equal(Date.parse(document.querySelector('[data-schedule-preview] time').dateTime), (slot + 18000) * 1000)
})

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

test('returning to the window rechecks only an overdue snapshot and shows uncertainty', async t => {
  const data = fixture()
  data.summary.unknown = 2
  data.next_check_at = Date.now() / 1000 - 2
  const fresh = { ...data, next_check_at: Date.now() / 1000 + 120, summary: { ...data.summary, unknown: 0 } }
  const { calls, text, client } = await mount(t, data, () => fresh)
  assert.match(text(), /2 eligible with unverified quota/)
  await act(async () => client.getQueryCache().onFocus())
  await waitForUi(() => !text().includes('eligible with unverified quota'))
  await act(async () => client.getQueryCache().onFocus())
  assert.deepEqual(calls.map(c => c.url), ['/state'])
})

for (const [command, path, reason] of [
  [null, '/refresh-quota', 'quota'], ['refresh-quotas', '/refresh-quota', 'quota'],
  ['balance-pool', '/balance', 'balance'], ['use-for-main-chat', '/activate-model', 'activate_model']
]) {
  test('full reply covers the earlier event for ' + (command || 'Settings'), async t => {
    const data = { ...fixture(), snapshot_us: 10 }
    const next = { ...fixture(), snapshot_us: 30, quota_stale: false }
    if (path === '/balance') next.balance_result = { changed: false }
    else if (path === '/activate-model') next.activate_result = { model: 'model-a', provider: 'openai-codex' }
    else next.refresh_result = { updated: 2 }
    const pending = Promise.withResolvers()
    const { widgets, calls, click, client } = await mount(t, data, url => url === '/state' ? next : pending.promise)
    if (command) await act(async () => { void widgets[command].data.run() })
    else await click('Refresh All Quotas')
    await act(async () => {
      widgets['plugin.codex-multi-account.updated']({ payload: { reason, observed_us: 20 } })
      pending.resolve(next)
    })
    assert.deepEqual(calls.map(c => c.url), [path])
    assert.equal(client.getQueryData(['plugin', 'codex-multi-account', 'state', 'default']).snapshot_us, 30)
  })
}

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
  assert.equal(ping.getAttribute('aria-haspopup'), 'dialog')
  assert.equal(ping.getAttribute('data-ping-state'), 'active')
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

test('dialog outer shells omit overflow-y-auto so nested dropdowns stay unclipped', async t => {
  const data = fixture()
  const { click } = await mount(t, data, url =>
    url.endsWith('/ping-models') ? { models: ['small'], suggested_model: 'small' } : data
  )
  await click('+ Add ChatGPT Account')
  const addClasses = document.querySelector('[data-dialog-content]').className.split(/\s+/)
  assert.equal(addClasses.includes('overflow-y-auto'), false)
  assert.equal(addClasses.includes('max-h-[90vh]'), true)
  await click('Cancel')
  await act(async () => document.querySelector('button[aria-label="Auto-ping · alice"]').click())
  const pingClasses = document.querySelector('[data-dialog-content]').className.split(/\s+/)
  assert.equal(pingClasses.includes('overflow-y-auto'), false)
  assert.equal(pingClasses.includes('max-h-[90vh]'), true)
})

for (const [lang, flow, addBtn, startBtn, rawMsg, expected, generic] of [
  ['vi', 'browser', '+ Thêm tài khoản ChatGPT', 'Bắt đầu đăng nhập', 'Browser sign-in timed out after 5 minutes.', /hết hạn sau 5 phút/, /Đăng nhập thất bại/],
  ['en', 'device_code', '+ Add ChatGPT Account', 'Start Sign-In', 'Device verification code expired after 15 minutes.', /expired after 15 minutes/, /Sign-in failed/]
]) {
  test('expired ' + flow + ' sign-in shows localized timeout copy in ' + lang, async t => {
    const data = fixture()
    data.settings.ui_language = lang
    const started = flow === 'browser'
      ? { status: 'pending', session_id: 'exp-1', flow, authorize_url: 'https://example.invalid/authorize', manual_callback: true }
      : { status: 'pending', session_id: 'exp-1', flow, user_code: 'CODE-1' }
    const { click, polls, text } = await mount(t, data, url => {
      if (url === '/oauth/start') return started
      if (url === '/oauth/exp-1') return { ...started, status: 'expired', error: null, message: rawMsg }
      return data
    })
    await click(addBtn)
    await click(flow)
    await click(startBtn)
    await act(async () => { for (const poll of [...polls]) await poll() })
    assert.match(text(), expected)
    assert.doesNotMatch(text(), generic)
  })
}

test('Settings action toasts follow Hermes app locale when ui_language is auto', async t => {
  const prevNav = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { language: 'en-US' } })
  t.after(() => {
    if (prevNav) Object.defineProperty(globalThis, 'navigator', prevNav)
    else delete globalThis.navigator
  })
  const data = fixture()
  data.settings.ui_language = 'auto'
  const { click, notices } = await mount(t, data, url => {
    if (url === '/refresh-quota') return { ...data, refresh_result: { updated: 2 } }
    if (url === '/balance') return { ...data, balance_result: { changed: false } }
    return data
  }, { appLocale: 'vi' })
  await click('Làm mới hạn mức')
  await click('Cân bằng')
  assert.deepEqual(notices, [
    'Đã cập nhật số liệu hạn mức 5 giờ / 7 ngày từ OpenAI.',
    'Thứ tự ưu tiên đã phù hợp.'
  ])
})

test('manual callback blocks IME keyCode 229 Enter, hides form on accept, and resists stale pending polls', async t => {
  const started = { status: 'pending', session_id: 'remote', flow: 'browser', authorize_url: 'https://example.invalid/authorize', manual_callback: true }
  const stalePoll = Promise.withResolvers()
  let pollCalls = 0
  const { click, calls, polls, text } = await mount(t, fixture(), url => {
    if (url === '/oauth/start') return started
    if (url === '/oauth/remote/callback') return { accepted: true }
    if (url === '/oauth/remote') {
      if (++pollCalls === 1) return stalePoll.promise
      return { ...started, authorize_url: null, status: 'error', error: 'OpenAI authorization was declined.' }
    }
    return fixture()
  })
  await click('+ Add ChatGPT Account')
  await click('browser')
  await click('Start Sign-In')
  const [checkStatus] = polls
  const inFlightPoll = checkStatus()
  const input = document.querySelector('input[name="callback-url"]')
  await act(async () => {
    input.value = 'http://localhost:1455/auth/callback?state=s1&code=c1'
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', keyCode: 229, bubbles: true }))
  })
  assert.equal(calls.filter(c => c.url === '/oauth/remote/callback').length, 0)
  await act(async () => {
    input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', keyCode: 13, bubbles: true }))
  })
  assert.equal(calls.filter(c => c.url === '/oauth/remote/callback').length, 1)
  assert.equal(document.querySelector('input[name="callback-url"]'), null)
  assert.match(text(), /Checking the sign-in/)
  assert.equal([...document.querySelectorAll('button')].some(b => b.textContent === 'Open Authorization Link' || b.textContent === 'Copy sign-in link'), false)
  await act(async () => {
    stalePoll.resolve({ ...started })
    await inFlightPoll
  })
  assert.equal(document.querySelector('input[name="callback-url"]'), null)
  assert.match(text(), /Checking the sign-in/)
  assert.equal([...document.querySelectorAll('button')].some(b => b.textContent === 'Open Authorization Link'), false)
  await act(async () => { for (const poll of [...polls]) await poll() })
  assert.match(text(), /OpenAI authorization was declined\./)
  assert.equal([...document.querySelectorAll('button')].some(b => b.textContent === 'Retry'), true)
})

test('cancelling a pending browser sign-in disables open and copy buttons until cancelled', async t => {
  const started = { status: 'pending', session_id: 'cancel-1', flow: 'browser', authorize_url: 'https://example.invalid/authorize', manual_callback: true }
  const cancelling = Promise.withResolvers()
  const { click } = await mount(t, fixture(), (url, method) => {
    if (url === '/oauth/start') return started
    if (url === '/oauth/cancel-1' && method === 'DELETE') return cancelling.promise
    return started
  })
  await click('+ Add ChatGPT Account')
  await click('browser')
  await click('Start Sign-In')
  await click('Cancel')
  const openBtn = [...document.querySelectorAll('button')].find(b => b.textContent === 'Open Authorization Link')
  const copyBtn = [...document.querySelectorAll('button')].find(b => b.textContent === 'Copy sign-in link')
  assert.equal(openBtn.disabled, true)
  assert.equal(copyBtn.disabled, true)
  await act(async () => {
    cancelling.resolve({ status: 'cancelled', cancelled: true })
  })
})

test('re-auth modal shows same-account guidance and all-dead status bar surfaces re-auth', async t => {
  const data = fixture()
  data.accounts[0].is_primary_singleton = true
  data.accounts[0].status = 'dead'
  data.accounts[1].status = 'dead'
  data.accounts[1].status_detail = 'quota_401'
  data.accounts[1].quota.last_error = 'Quota check returned HTTP 401. Sign in again.'
  data.summary = { ...data.summary, healthy: 0, eligible: 0, dead: 2, next_slot: null }
  const { click, text } = await mount(t, data)
  const destructiveBadges = [...document.querySelectorAll('[data-badge="destructive"]')].map(el => el.textContent)
  assert.equal(destructiveBadges.includes('0/2 Ready'), true)
  assert.equal(destructiveBadges.includes('2 Re-auth'), true)
  assert.match(text(), /Reconnect in Settings → Providers → Accounts\./)
  assert.match(text(), /30 minutes.*Check Quota/)
  const checkButtons = [...document.querySelectorAll('button')].filter(b => b.textContent === 'Check Quota')
  assert.deepEqual(checkButtons.map(b => b.disabled), [true, false])
  const chip = [...document.querySelectorAll('button')].find(b => b.textContent.startsWith('GPT '))
  assert.equal(chip.querySelector('[data-status-dot]').getAttribute('data-status-dot'), 'bad')
  assert.match(chip.closest('[data-tip]').getAttribute('data-tip'), /2 Re-auth/)
  await click('+ Add ChatGPT Account')
  assert.match(text(), /second ChatGPT subscription/)
  await click('Cancel')
  await click('Re-auth')
  assert.match(text(), /Same-account check:.*same ChatGPT account and workspace/)
  assert.doesNotMatch(text(), /second ChatGPT subscription/)
})

test('5h and 7d reserve floor controls use draft-then-commit validation and surface reserved state', async t => {
  const data = fixture()
  data.accounts[0].status = 'quota_reserved'
  data.accounts[0].status_detail = '5h'
  data.accounts[0].virtual_provider_id = null
  data.accounts[0].assigned_seat_id = 'codex-alice'
  data.accounts[0].cooldown_remaining_seconds = 1800
  data.accounts[0].quota = {
    session_used_pct: 90, weekly_used_pct: 25, reserved_floor_pct: 10,
    session_reset_at: new Date(Date.now() + 1800_000).toISOString(),
    weekly_reset_at: new Date(Date.now() + 86400_000).toISOString()
  }
  data.settings.reserve_5h_enabled = true
  data.settings.reserve_5h_pct = 10
  data.summary = { healthy: 1, eligible: 1, enabled: 2, total: 2, quota_reserved: 1, quota_exhausted: 0, next_slot: 2, model: 'model-a' }

  const setInput = async (label, value) => {
    const el = document.querySelector(`input[aria-label="${label}"]`)
    assert.ok(el, 'Missing input ' + label)
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
    await act(async () => {
      setter.call(el, String(value))
      el.dispatchEvent(new window.Event('input', { bubbles: true }))
    })
    return el
  }

  const { calls, text } = await mount(t, data)
  assert.equal([...document.querySelectorAll('[data-badge="warn"]')].some(el => el.textContent === '1 Reserved'), true)
  assert.match(text(), /Reserved \(5 hours · <=10%/)
  assert.equal([...document.querySelectorAll('[data-badge="muted"]')].some(el => el.textContent === 'codex-alice'), true)
  assert.ok(document.querySelector('[data-tip*="within your reserve floor"]'))

  const input5h = 'Keep minimum 5h quota remaining (%)'
  const input7d = 'Keep minimum 7d quota remaining (%)'
  await setInput(input5h, '20')
  assert.equal(calls.length, 0)

  for (const invalid of ['0', '100', '12.5', 'abc']) {
    const el = await setInput(input5h, invalid)
    await act(async () => el.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })))
    assert.equal(calls.length, 0)
    assert.match(document.querySelector('[role=alert]').textContent, /whole number between 1 and 99/)
  }

  await setInput(input5h, '20')
  const save5h = document.querySelectorAll('button')
  const btn5h = [...save5h].find(b => b.textContent === 'Save %')
  assert.equal(btn5h.disabled, false)
  await act(async () => btn5h.click())
  assert.equal(calls.length, 1)
  assert.deepEqual(calls[0], { url: '/settings', method: 'POST', body: { reserve_5h_pct: 20 } })

  await setInput(input7d, '35')
  const switch7d = document.querySelector('button[role="checkbox"][aria-label="Keep minimum 7d quota remaining"]')
  await act(async () => switch7d.click())
  assert.equal(calls.length, 2)
  assert.deepEqual(calls[1], { url: '/settings', method: 'POST', body: { reserve_7d_enabled: true, reserve_7d_pct: 35 } })

  const switch5h = document.querySelector('button[role="checkbox"][aria-label="Keep minimum 5h quota remaining"]')
  await act(async () => switch5h.click())
  assert.equal(calls.length, 3)
  assert.deepEqual(calls[2], { url: '/settings', method: 'POST', body: { reserve_5h_enabled: false } })
})

test('RedeemResetDialog allows unforced confirm when quota.quota_exhausted is true behind weekly reserve', async t => {
  const data = fixture()
  data.accounts[0].status = 'quota_reserved'
  data.accounts[0].status_detail = '7d'
  data.accounts[0].quota = { session_used_pct: 100, weekly_used_pct: 80, banked_resets: 1, quota_exhausted: true }
  data.accounts[1].quota = { session_used_pct: 10, weekly_used_pct: 10, banked_resets: 1, quota_exhausted: false }

  const { calls, click, text } = await mount(t, data)
  const redeemButtons = [...document.querySelectorAll('button')].filter(b => b.textContent === 'Redeem Reset (1)')
  assert.equal(redeemButtons.length, 2)

  await act(async () => redeemButtons[0].click())
  assert.doesNotMatch(text(), /not at 0% remaining yet/)
  const confirmBtn = [...document.querySelectorAll('button')].find(b => b.textContent === 'Redeem 1 Reset Credit')
  assert.equal(confirmBtn.disabled, false)
  await act(async () => confirmBtn.click())
  assert.equal(calls.length, 1)
  assert.deepEqual(calls[0], { url: '/accounts/alice/redeem-reset', method: 'POST', body: { force: false } })

  await act(async () => redeemButtons[1].click())
  assert.match(text(), /not at 0% remaining yet/)
  const lockedBtn = [...document.querySelectorAll('button')].find(b => b.textContent === 'Redeem 1 Reset Credit')
  assert.equal(lockedBtn.disabled, true)
  await click('Cancel')
})

test('Desktop EN and VI message dictionaries keep full key parity excluding locale-specific quotaErrors entries', () => {
  const entry = fs.readFileSync(path.join(__dirname, '..', 'desktop', 'plugin.js'), 'utf8')
  const match = entry.match(/const MESSAGES = (\{[\s\S]*?\r?\n\})\r?\n/)
  assert.ok(match, 'MESSAGES definition found')
  const messages = vm.runInNewContext('(' + match[1] + ')')
  const collectKeys = (obj, prefix = '') => Object.keys(obj).sort().flatMap(key => {
    const val = obj[key]
    const next = prefix ? prefix + '.' + key : key
    if (key === 'quotaErrors') return [next]
    if (val && typeof val === 'object' && !Array.isArray(val)) return [next, ...collectKeys(val, next)]
    return [next]
  })
  assert.deepEqual(collectKeys(messages.en), collectKeys(messages.vi))
  assert.equal(messages.en.reserveCaveat.includes('\u2014') || messages.en.reserveCaveat.includes('\u2013'), false)
  assert.equal(messages.vi.reserveCaveat.includes('\u2014') || messages.vi.reserveCaveat.includes('\u2013'), false)
  assert.equal(messages.en.ping.weekly, 'Waiting for weekly quota')
  assert.equal(messages.vi.ping.weekly, 'Chờ hạn mức tuần')
  for (const lang of ['en', 'vi']) {
    const raw = JSON.stringify(messages[lang])
    assert.equal(raw.includes('\u2014') || raw.includes('\u2013'), false, lang + ' messages must omit em/en dashes')
  }
})

test('rank badges highlight only eligible next_slot and hide Pool Slot or disabled virtual providers', async t => {
  const data = fixture()
  data.settings.expose_account_providers = false
  data.accounts = [
    { ...data.accounts[0], id: 'a1', index: 1, label: 'Alpha', status: 'quota_exhausted', status_detail: '5h', quota: { session_used_pct: 100, weekly_used_pct: 47 }, virtual_provider_id: 'codex-alpha' },
    { ...data.accounts[1], id: 'a2', index: 2, label: 'Beta', plan: 'Team', status: 'ok', model_blocked: false, quota: { session_used_pct: 52, weekly_used_pct: 34 }, virtual_provider_id: 'codex-beta' },
    { id: 'a3', index: 3, label: 'Gamma', status: 'ok', model_blocked: true, quota: { session_used_pct: 10, weekly_used_pct: 10 }, assigned_seat_id: 'codex-gamma', virtual_provider_id: null, model_cooldowns: [] },
    { id: 'a4', index: 4, label: 'Delta', status: 'ok', model_blocked: false, quota: { session_used_pct: 20, weekly_used_pct: 18 }, assigned_seat_id: 'codex-delta', virtual_provider_id: null, model_cooldowns: [] }
  ]
  data.summary = { ...data.summary, total: 4, enabled: 4, eligible: 2, next_slot: 2 }
  const { text } = await mount(t, data)
  const ranks = [...document.querySelectorAll('[data-account-rank]')]
  assert.deepEqual(ranks.map(el => [el.getAttribute('data-account-rank'), el.textContent]), [['1', '#1'], ['2', '#2'], ['3', '#3'], ['4', '#4']])
  assert.equal(ranks[1].style.border.includes('--ui-green'), true)
  assert.equal(ranks[0].style.border.includes('--ui-green'), false)
  assert.equal(ranks[1].closest('.rounded-xl').style.borderLeft.includes('--ui-green'), true)
  assert.equal(ranks[3].closest('.rounded-xl').style.borderLeft, '')
  assert.doesNotMatch(text(), /Pool Slot|Khe Pool|codex-alpha|codex-beta|codex-gamma|backup|dự phòng/)
  assert.match(text(), /Next #2/)
})

test('dead HTTP 401 and parked cards omit quota meters, keep single 401 callout, and stop auto-ping indicator', async t => {
  const data = fixture()
  data.accounts = [
    {
      ...data.accounts[0], id: 'dead-401', index: 1, label: 'Expired', status: 'dead', status_detail: 'quota_401',
      auto_ping: { mode: 'reset', model: 'small', reason: 'reconnect', today: 0, revision: 'r1' },
      quota: { session_used_pct: 0, weekly_used_pct: 15, last_error: 'Quota check returned HTTP 401. Sign in again.' }
    },
    {
      ...data.accounts[1], id: 'parked-2', index: 2, label: 'OffSlot', status: 'parked', enabled: false,
      auto_ping: { mode: 'schedule', model: 'small', reason: 'parked', today: 0, revision: 'r2' },
      quota: { session_used_pct: 30, weekly_used_pct: 20 }
    }
  ]
  data.summary = { ...data.summary, total: 2, enabled: 1, eligible: 0, dead: 1, parked: 1, next_slot: null }
  const { text } = await mount(t, data)
  assert.equal(document.querySelectorAll('[role=meter]').length, 0)
  const deadCard = document.querySelector('[data-account-rank="1"]').closest('.rounded-xl')
  assert.equal(deadCard.querySelectorAll('[role=status]').length, 1)
  assert.equal((deadCard.textContent.match(/HTTP 401/g) || []).length, 1)
  assert.equal(deadCard.querySelector('button[aria-label="Auto-ping · Expired"]').getAttribute('data-ping-state'), 'stopped')
  assert.equal(deadCard.querySelector('[role=switch]').style.backgroundColor.includes('--ui-green'), false)
  assert.match(deadCard.querySelector('details[data-account-actions]').textContent, /Cached quota \(unverified\): 5 hours 100% left/)
  const parkedCard = document.querySelector('[data-account-rank="2"]').closest('.rounded-xl')
  assert.equal(parkedCard.querySelector('button[aria-label="Auto-ping · OffSlot"]').getAttribute('data-ping-state'), 'stopped')
  assert.match(parkedCard.querySelector('details[data-account-actions]').textContent, /Cached quota \(unverified\): 5 hours 70% left/)
  assert.match(text(), /Off · slot #2/)
})

test('reserve markers, amber vs red vs uncertain quota tones, and duplicate label controls render accurately', async t => {
  const data = fixture()
  data.settings.reserve_5h_enabled = true
  data.settings.reserve_5h_pct = 10
  data.settings.reserve_7d_enabled = true
  data.settings.reserve_7d_pct = 6
  data.accounts = [
    { ...data.accounts[0], id: 'dup-1', index: 1, label: 'Work', email: 'one@example.com', status: 'quota_reserved', status_detail: '5h', quota: { session_used_pct: 90, weekly_used_pct: 94, reserved_floor_pct: 10 } },
    { ...data.accounts[1], id: 'dup-2', index: 2, label: 'work ', email: 'two@example.com', status: 'ok', quota: { session_used_pct: 82, weekly_used_pct: 50 } },
    { id: 'uniq-3', index: 3, label: 'Solo', email: 'solo@example.com', status: 'ok', quota: { session_used_pct: 50, weekly_used_pct: 30, uncertain: true }, model_cooldowns: [] },
    { id: 'exh-4', index: 4, label: 'Exhausted', email: 'exh@example.com', status: 'quota_exhausted', status_detail: '7d', quota: { session_used_pct: 40, weekly_used_pct: 100 }, model_cooldowns: [] }
  ]
  data.summary = { ...data.summary, total: 4, enabled: 4, eligible: 2, quota_reserved: 1, quota_exhausted: 1, next_slot: 2 }
  await mount(t, data)
  const reserveStrip = document.querySelector('[data-active-reserve]')
  assert.ok(reserveStrip)
  assert.match(reserveStrip.textContent, /5 hours 10% · Week 6%/)
  const meters = [...document.querySelectorAll('[role=meter]')]
  assert.equal(meters.length, 8)
  assert.deepEqual(meters.map(el => el.getAttribute('data-quota-tone')), ['warn', 'warn', 'warn', 'ok', 'uncertain', 'uncertain', 'ok', 'danger'])
  assert.equal(meters[0].querySelector('[data-reserve-marker="10"]').style.left, '10%')
  assert.equal(meters[1].querySelector('[data-reserve-marker="6"]').style.left, '6%')
  assert.match(meters[0].getAttribute('title'), /At reserve floor/)
  assert.match(meters[2].getAttribute('title'), /8% above floor/)
  assert.equal(meters[0].getAttribute('aria-valuetext'), '10% left')
  assert.equal(meters[4].getAttribute('aria-valuetext'), '50% left · Pending')
  assert.equal(meters[5].getAttribute('aria-valuetext'), '70% left · Pending')
  const card1Header = document.querySelector('[data-account-rank="1"]').parentElement.textContent
  const card3Header = document.querySelector('[data-account-rank="3"]').parentElement.textContent
  assert.match(card1Header, /one@example\.com/)
  assert.doesNotMatch(card3Header, /solo@example\.com/)
  assert.match(document.querySelector('[data-account-rank="3"]').closest('.rounded-xl').querySelector('details[data-account-actions]').textContent, /solo@example\.com/)
  assert.ok(document.querySelector('button[aria-label="Auto-ping · Work (#1)"]'))
  assert.ok(document.querySelector('button[aria-label="Auto-ping · work  (#2)"]'))
  assert.ok(document.querySelector('button[role=switch][aria-label="Enable account Work (#1)"]'))
  assert.ok(document.querySelector('button[role=switch][aria-label="Enable account work  (#2)"]'))
  assert.ok(document.querySelector('button[aria-label="Auto-ping · Solo"]'))
  assert.ok(document.querySelector('button[role=switch][aria-label="Enable account Solo"]'))
})

test('cold-start mount transitions cleanly from loading to accounts to error state without hook order errors', async t => {
  const data = fixture()
  const initialFetch = Promise.withResolvers()
  let failNext = false
  const { client, text } = await mount(t, undefined, () => {
    if (failNext) return Promise.reject(new Error('backend offline'))
    return initialFetch.promise
  }, { preseed: false, appLocale: 'en' })
  assert.ok(document.querySelector('[data-loader]'))
  await act(async () => initialFetch.resolve(data))
  await waitForUi(() => document.querySelectorAll('[role=meter]').length === 4)
  assert.match(text(), /alice/)
  failNext = true
  await act(async () => client.invalidateQueries({ queryKey: ['plugin', 'codex-multi-account', 'state', 'default'] }))
  await waitForUi(() => Boolean(document.querySelector('[data-error-state]')))
  assert.match(text(), /Could not load Codex Multi-Account pool/)
  assert.match(text(), /backend offline/)
})

test('duplicate labels disambiguate per-account action aria-labels and dialog titles while keeping button text short', async t => {
  const data = fixture()
  data.accounts = [
    {
      ...data.accounts[0], id: 'dup-1', index: 1, label: 'Work', can_remove: true,
      assigned_seat_id: 'codex-work-1', virtual_provider_id: 'codex-work-1',
      quota: { session_used_pct: 20, weekly_used_pct: 20, banked_resets: 1 }
    },
    {
      ...data.accounts[1], id: 'dup-2', index: 2, label: 'Work', can_remove: true,
      model_cooldowns: [{ model: 'model-a', kind: 'window', until: Date.now() / 1000 + 3600 }],
      quota: { session_used_pct: 30, weekly_used_pct: 30 }
    },
    {
      ...data.accounts[1], id: 'dup-3', index: 3, label: 'Work', can_remove: true,
      quota: { session_used_pct: 40, weekly_used_pct: 40 }
    }
  ]
  data.chat_model.provider = 'codex-work-1'
  data.summary = { ...data.summary, total: 3, enabled: 3, eligible: 3, next_slot: 1 }
  await mount(t, data, url => url.endsWith('/ping-models') ? { models: ['small'], suggested_model: 'small' } : data)

  const ariaLabels = [...document.querySelectorAll('button[aria-label], summary[aria-label]')].map(el => el.getAttribute('aria-label'))
  assert.equal(new Set(ariaLabels).size, ariaLabels.length)
  assert.equal(document.querySelector('button[aria-label="Move up to #1 · Work (#1)"]')?.disabled, true)
  assert.equal(document.querySelector('button[aria-label="Move up to #1 · Work (#2)"]')?.disabled, false)
  assert.equal(document.querySelector('button[aria-label="Move up to #2 · Work (#3)"]')?.disabled, false)
  assert.equal(document.querySelector('button[aria-label="Move down to #2 · Work (#1)"]')?.disabled, false)
  assert.equal(document.querySelector('button[aria-label="Move down to #3 · Work (#2)"]')?.disabled, false)
  assert.equal(document.querySelector('button[aria-label="Move down to #3 · Work (#3)"]')?.disabled, true)
  assert.equal(document.querySelectorAll('[data-tip="Move down to #2"]').length, 1)

  const useNext = document.querySelector('button[aria-label="Use Next (#1) · Work (#2)"]')
  assert.equal(useNext?.textContent, 'Use Next (#1)')
  assert.equal(document.querySelector('button[aria-label="Use Next (#1) · Work (#3)"]')?.textContent, 'Use Next (#1)')
  assert.equal(document.querySelector('button[aria-label="Redeem Reset (1) · Work (#1)"]')?.textContent, 'Redeem Reset (1)')
  assert.equal(document.querySelector('button[aria-label="Check Quota · Work (#1)"]')?.textContent, 'Check Quota')
  assert.equal(document.querySelector('button[aria-label="Check Quota · Work (#2)"]')?.textContent, 'Check Quota')
  assert.equal(document.querySelector('button[aria-label="Check Quota · Work (#3)"]')?.textContent, 'Check Quota')
  assert.equal(document.querySelector('summary[aria-label="Details · Work (#1)"]')?.textContent, 'Details')
  assert.equal(document.querySelector('summary[aria-label="Details · Model restricted (1) · Work (#2)"]')?.textContent, 'Details · Model restricted (1)')
  assert.equal(document.querySelector('button[aria-label="Clear restriction · model-a · Work (#2)"]')?.textContent, 'Clear restriction')
  assert.equal(document.querySelector('button[aria-label="Rename · Work (#1)"]')?.textContent, 'Rename')
  assert.equal(document.querySelector('button[aria-label="Rename · Work (#2)"]')?.textContent, 'Rename')
  assert.equal(document.querySelector('button[aria-label="Remove · Work (#1)"]')?.textContent, 'Remove')
  assert.equal(document.querySelector('button[aria-label="Remove · Work (#2)"]')?.textContent, 'Remove')

  await act(async () => document.querySelector('button[aria-label="Auto-ping · Work (#1)"]').click())
  assert.equal(document.querySelector('[data-dialog-title]')?.textContent, 'Auto-ping · Work (#1)')
  await act(async () => [...document.querySelectorAll('button')].find(b => b.textContent === 'Cancel').click())

  await act(async () => document.querySelector('button[aria-label="Redeem Reset (1) · Work (#1)"]').click())
  assert.equal(document.querySelector('[data-dialog-title]')?.textContent, 'Redeem Banked Reset for "Work (#1)"?')
  await act(async () => [...document.querySelectorAll('button')].find(b => b.textContent === 'Cancel').click())

  await act(async () => document.querySelector('button[role="switch"][aria-label="Enable account Work (#1)"]').click())
  assert.equal(document.querySelector('[data-dialog-title]')?.textContent, 'Turn off Work (#1)?')
  await act(async () => [...document.querySelectorAll('button')].find(b => b.textContent === 'Cancel').click())

  await act(async () => document.querySelector('button[aria-label="Remove · Work (#2)"]').click())
  assert.equal(document.querySelector('[data-dialog-title]')?.textContent, 'Remove "Work (#2)" from Codex Pool?')
  await act(async () => [...document.querySelectorAll('button')].find(b => b.textContent === 'Cancel').click())

  await act(async () => document.querySelector('button[aria-label="Rename · Work (#2)"]').click())
  assert.equal(document.querySelector('[data-dialog-title]')?.textContent, 'Rename Account · Work (#2)')
  assert.equal(document.querySelector('input[placeholder="Account label"]')?.value, 'Work')
})

test('duplicate labels disambiguate Re-auth and Reset Cooldown controls and Re-auth dialog title', async t => {
  const data = fixture()
  data.accounts = [
    { ...data.accounts[0], id: 'dup-dead', index: 1, label: 'Work', status: 'dead', status_detail: 'quota_401' },
    { ...data.accounts[1], id: 'dup-exh', index: 2, label: 'Work', status: 'exhausted', cooldown_remaining_seconds: 300 }
  ]
  data.summary = { ...data.summary, total: 2, enabled: 2, eligible: 0, dead: 1, exhausted: 1, next_slot: null }
  await mount(t, data)
  assert.equal(document.querySelector('button[aria-label="Reset Cooldown · Work (#2)"]')?.textContent, 'Reset Cooldown')
  const reauthBtn = document.querySelector('button[aria-label="Re-auth · Work (#1)"]')
  assert.equal(reauthBtn?.textContent, 'Re-auth')
  await act(async () => reauthBtn.click())
  assert.equal(document.querySelector('[data-dialog-title]')?.textContent, 'Re-authenticate "Work (#1)"')
})

test('ProfileSettings and statusbar chip render safely when SDK omits useI18n', async t => {
  const data = fixture()
  const initialFetch = Promise.withResolvers()
  const { text } = await mount(t, data, () => initialFetch.promise, { preseed: false, omitI18n: true })
  assert.equal(Boolean(document.querySelector('[data-loader]')), true)
  await act(async () => initialFetch.resolve(data))
  await waitForUi(() => document.querySelectorAll('[role=meter]').length === 4)
  assert.match(text(), /ChatGPT \/ Codex Credential Pool/)
  assert.match(text(), /GPT 2\/2 · → #1/)
})

test('Auto-ping shows On/Paused/Off states across 6 cards in VI with sr-only details', async t => {
  const nextTs = Math.floor(Date.now() / 1000) + 3600
  const data = fixture()
  data.settings.ui_language = 'vi'
  data.accounts = [
    { ...data.accounts[0], id: 'a1', index: 1, label: 'Slot1', auto_ping: { mode: 'reset', model: 'gpt-6-luna', reason: 'active', next: nextTs, revision: 'r1' } },
    { ...data.accounts[0], id: 'a2', index: 2, label: 'Slot2', auto_ping: { mode: 'schedule', model: 'gpt-6-luna', reason: 'scheduled', next: nextTs, revision: 'r2' } },
    { ...data.accounts[0], id: 'a3', index: 3, label: 'Slot3', auto_ping: { mode: 'reset', model: 'gpt-6-luna', reason: 'interval', next: nextTs, revision: 'r3' } },
    { ...data.accounts[0], id: 'a4', index: 4, label: 'Slot4', status: 'exhausted', cooldown_remaining_seconds: 600, auto_ping: { mode: 'reset', model: 'gpt-6-luna', reason: 'cooldown', revision: 'r4' } },
    { ...data.accounts[0], id: 'a5', index: 5, label: 'Slot5', auto_ping: { mode: 'reset', model: 'gpt-6-luna', reason: 'weekly', next: nextTs, revision: 'r5' } },
    { ...data.accounts[0], id: 'a6', index: 6, label: 'Slot6', auto_ping: { mode: 'off', revision: 'r6' } }
  ]
  data.summary = { ...data.summary, total: 6, enabled: 6, eligible: 5, exhausted: 1, next_slot: 1 }
  await mount(t, data)
  const pingBtns = [...document.querySelectorAll('button[data-ping-state]')]
  assert.equal(pingBtns.length, 6)
  assert.deepEqual(pingBtns.map(b => b.getAttribute('data-ping-state')), ['active', 'active', 'active', 'active', 'active', 'off'])
  assert.deepEqual(pingBtns.map(b => b.lastElementChild.textContent), ['Đang bật', 'Đang bật', 'Đang bật', 'Đang bật', 'Đang bật', 'Tắt'])
  assert.equal(pingBtns.filter(b => b.querySelector('span[aria-hidden="true"]')).length, 5)
  assert.equal(document.querySelectorAll('button[data-ping-state="waiting"]').length, 0)
  assert.equal(pingBtns.some(b => b.textContent.includes('Chờ')), false)
  const descId = pingBtns[0].getAttribute('aria-describedby')
  assert.equal(descId, 'ping-desc-a1')
  const descEl = document.getElementById(descId)
  assert.equal(descEl.classList.contains('sr-only'), true)
  assert.match(descEl.textContent, /Auto-ping · Slot1 · Sau khi hồi · Cửa sổ đang hoạt động · gpt-6-luna · Kiểm tra tiếp/)
})

test('Auto-ping shows On/Paused/Off states for paused, parked, dead, active, and off cards in EN', async t => {
  const stopped = fixture()
  stopped.settings.ui_language = 'en'
  stopped.accounts = [
    { ...stopped.accounts[0], id: 's1', index: 1, label: 'GlobalPaused', auto_ping: { mode: 'reset', model: 'gpt-6-luna', reason: 'paused', revision: 'p1' } },
    { ...stopped.accounts[0], id: 's2', index: 2, label: 'ParkedCard', status: 'parked', enabled: false, auto_ping: { mode: 'reset', model: 'gpt-6-luna', reason: 'parked', revision: 'p2' } },
    { ...stopped.accounts[0], id: 's3', index: 3, label: 'DeadCard', status: 'dead', auto_ping: { mode: 'reset', model: 'gpt-6-luna', reason: 'reconnect', revision: 'p3' } },
    { ...stopped.accounts[0], id: 's4', index: 4, label: 'ActiveCard', auto_ping: { mode: 'reset', model: 'gpt-6-luna', reason: 'active', revision: 'p4' } },
    { ...stopped.accounts[0], id: 's5', index: 5, label: 'OffCard', auto_ping: { mode: 'off', revision: 'p5' } }
  ]
  stopped.summary = { ...stopped.summary, total: 5, enabled: 4, eligible: 2, parked: 1, dead: 1, next_slot: 4 }
  await mount(t, stopped)
  const enBtns = [...document.querySelectorAll('button[data-ping-state]')]
  assert.deepEqual(enBtns.map(b => b.getAttribute('data-ping-state')), ['stopped', 'stopped', 'stopped', 'active', 'off'])
  assert.deepEqual(enBtns.map(b => b.lastElementChild.textContent), ['Paused', 'Paused', 'Paused', 'On', 'Off'])
  assert.equal(enBtns.slice(0, 3).every(b => !b.querySelector('span[aria-hidden="true"]')), true)
  assert.equal(enBtns[4].querySelector('span[aria-hidden="true"]'), null)
})

test('PingDialog blocks exhausted cooldown without /ping-models, allows turning off, and loads models when recovered', async t => {
  const unlockAt = Math.floor(Date.now() / 1000) + 1800
  const data = fixture()
  data.accounts[0] = {
    ...data.accounts[0],
    status: 'exhausted',
    runtime_cooldown_until: unlockAt,
    cooldown_remaining_seconds: 1800,
    auto_ping: { mode: 'schedule', model: 'gpt-6-luna', schedule: { start: '10:15', count: 2, timezone: 'UTC', catch_up: true }, revision: 'r1' }
  }
  const recovered = structuredClone(data)
  recovered.snapshot_us = 20
  recovered.accounts[0] = {
    ...data.accounts[0],
    status: 'ok',
    runtime_cooldown_until: null,
    cooldown_remaining_seconds: null
  }
  let current = data
  const { client, calls, click, text } = await mount(t, data, url => {
    if (url.endsWith('/ping-models')) return { models: ['gpt-6-luna', 'small'], suggested_model: 'small' }
    if (url === '/ping-preview') return { times: [Date.now() / 1000 + 500], daily_max: 2 }
    return current
  })

  await act(async () => document.querySelector('button[aria-label="Auto-ping · alice"]').click())
  assert.equal(calls.some(c => c.url.endsWith('/ping-models')), false)
  assert.match(text(), /cooling down.*Reset Cooldown/)
  assert.equal([...document.querySelectorAll('button')].some(b => b.textContent === 'Retry'), false)

  current = recovered
  await act(async () => client.invalidateQueries())
  await waitForUi(() => calls.some(c => c.url.endsWith('/ping-models')))
  assert.equal(document.querySelector('select[name=ping-mode]').value, 'schedule')
  assert.equal(document.querySelector('select[name=ping-model]').value, 'gpt-6-luna')
  assert.equal(document.querySelector('input[type=time]').value, '10:15')
  assert.equal(document.querySelector('input[name=ping-catchup]').checked, true)

  await selectPing('ping-mode', 'off')
  await click('Save')
  assert.deepEqual(calls.find(c => c.url.endsWith('/auto-ping'))?.body, { mode: 'off', expected_revision: 'r1' })
})

for (const [errStr, expectedRe, expectRetry, endpoint] of [
  ['Error invoking remote method \'hermes:api\': Error: 400: {"detail":"cooldown"}', /cooling down.*Reset Cooldown/, false, 'ping-models'],
  ['catalog_auth', /OpenAI rejected model verification.*re-authenticate/, false, 'ping-models'],
  ['catalog_rate_limited', /rate limited by OpenAI.*retry/, true, 'ping-models'],
  ['catalog_unreachable', /Could not reach OpenAI.*retry/, true, 'ping-models'],
  ['catalog', /No verifiable models.*Retry/, true, 'ping-models'],
  ['409: {"detail":"ping_changed"}', /Auto-ping settings changed elsewhere|Reload them/, false, 'auto-ping'],
  ['422: {"detail":"schedule"}', /Check the time and time zone/, false, 'auto-ping'],
  ['503', /Could not complete the request.*retry/, false, 'auto-ping']
]) {
  test('PingDialog parses IPC/HTTP error ' + errStr + ' cleanly', async t => {
    const data = fixture()
    data.accounts[0].cooldown_remaining_seconds = 900
    const { click, text } = await mount(t, data, url => {
      if (url.endsWith('/ping-models')) {
        if (endpoint === 'ping-models') throw new Error(errStr)
        return { models: ['small'], suggested_model: 'small' }
      }
      if (url.endsWith('/auto-ping') && endpoint === 'auto-ping') throw new Error(errStr)
      return data
    })
    await act(async () => document.querySelector('button[aria-label="Auto-ping · alice"]').click())
    await selectPing('ping-mode', 'reset')
    if (endpoint === 'auto-ping') await click('Save')
    assert.match(text(), expectedRe)
    assert.equal([...document.querySelectorAll('button')].some(b => b.textContent === 'Retry'), expectRetry)
  })
}

test('Primary-row Xóa tạm nghỉ and recovered-quota note follow quota health and provenance', async t => {
  const now = Date.now() / 1000
  const data = fixture()
  data.settings.ui_language = 'vi'
  data.settings.reserve_5h_enabled = true
  data.settings.reserve_5h_pct = 10
  data.accounts = [
    {
      ...data.accounts[0], id: 'exh-healthy', index: 1, label: 'Work', status: 'exhausted',
      runtime_cooldown_until: now + 1800, runtime_cooldown_provenance: 'legacy_runtime', last_error_reason: 'runtime_cooldown',
      quota: { fetched_at: now - 30, session_used_pct: 10, weekly_used_pct: 20, extra_windows: [{ used_percent: 50 }] }
    },
    {
      ...data.accounts[1], id: 'exh-uncertain', index: 2, label: 'Work', status: 'exhausted',
      runtime_cooldown_until: now + 1800, runtime_cooldown_provenance: 'billing', last_error_reason: 'billing_limit',
      quota: { fetched_at: now - 30, uncertain: true, session_used_pct: 10, weekly_used_pct: 20 }
    },
    {
      ...data.accounts[0], id: 'exh-extra', index: 3, label: 'ExtraHit', status: 'exhausted',
      runtime_cooldown_until: now + 1800, runtime_cooldown_provenance: 'auth', last_error_reason: 'auth_error',
      quota: { fetched_at: now - 30, session_used_pct: 10, weekly_used_pct: 20, extra_windows: [{ used_percent: 100 }] }
    },
    {
      ...data.accounts[0], id: 'exh-unfetched', index: 4, label: 'Unfetched', status: 'exhausted',
      runtime_cooldown_until: now + 1800, runtime_cooldown_provenance: 'rate_limit', last_error_reason: 'rate_limit',
      quota: { session_used_pct: 10, weekly_used_pct: 20 }
    }
  ]
  data.summary = { ...data.summary, total: 4, enabled: 4, eligible: 0, exhausted: 4, next_slot: null }
  let conflictOnce = true
  const { calls, click, notices, text } = await mount(t, data, url => {
    if (url.endsWith('/reset-runtime')) {
      if (conflictOnce) {
        conflictOnce = false
        throw new Error('409: {"detail":"cooldown_changed"}')
      }
      return { ...data, snapshot_us: 99 }
    }
    return data
  })

  assert.equal(document.querySelectorAll('details[data-account-actions] button[aria-label^="Xóa tạm nghỉ"]').length, 0)
  const card1 = document.querySelector('[data-account-rank="1"]').closest('.rounded-xl')
  const card2 = document.querySelector('[data-account-rank="2"]').closest('.rounded-xl')
  const card3 = document.querySelector('[data-account-rank="3"]').closest('.rounded-xl')
  const card4 = document.querySelector('[data-account-rank="4"]').closest('.rounded-xl')

  assert.match(card1.textContent, /Hạn mức đã hồi\. Hermes vẫn đang giữ thời gian nghỉ cũ\./)
  assert.doesNotMatch(card2.textContent, /Hạn mức đã hồi/)
  assert.doesNotMatch(card3.textContent, /Hạn mức đã hồi/)
  assert.doesNotMatch(card4.textContent, /Hạn mức đã hồi/)

  assert.equal(card1.querySelector('button[aria-label="Xóa tạm nghỉ · Work (#1)"]').getAttribute('data-variant'), 'secondary')
  assert.equal(card1.querySelector('button[aria-label="Kiểm tra hạn mức · Work (#1)"]').getAttribute('data-variant'), 'ghost')
  assert.equal(card2.querySelector('button[aria-label="Xóa tạm nghỉ · Work (#2)"]').getAttribute('data-variant'), 'outline')
  assert.equal(card2.querySelector('button[aria-label="Kiểm tra hạn mức · Work (#2)"]').getAttribute('data-variant'), 'secondary')

  await act(async () => card2.querySelector('button[aria-label="Xóa tạm nghỉ · Work (#2)"]').click())
  assert.equal(document.querySelector('[data-dialog-title]').textContent, 'Xóa tạm nghỉ cho "Work (#2)"?')
  assert.match(text(), /lỗi hạn mức thanh toán.*không tốn vé Reset.*giữ nguyên các giới hạn riêng/)
  await click('Cancel')

  await act(async () => card3.querySelector('button[aria-label="Xóa tạm nghỉ · ExtraHit"]').click())
  assert.match(text(), /lỗi xác thực \(HTTP 401 hoặc 403\).*không tốn vé Reset/)
  await click('Cancel')

  await act(async () => card1.querySelector('button[aria-label="Xóa tạm nghỉ · Work (#1)"]').click())
  assert.equal(document.querySelector('[data-dialog-title]').textContent, 'Xóa tạm nghỉ cho "Work (#1)"?')
  assert.match(text(), /tạm nghỉ cũ chưa rõ nguyên nhân.*không tốn vé Reset/)
  const confirmBtn = [...document.querySelectorAll('button')].find(b => b.textContent === 'Xóa tạm nghỉ' && !b.getAttribute('aria-label'))
  await act(async () => confirmBtn.click())
  assert.equal(calls[0].url, '/accounts/exh-healthy/reset-runtime')
  assert.deepEqual(calls[0].body, { expected_until: data.accounts[0].runtime_cooldown_until, expected_reason: 'runtime_cooldown' })
  assert.equal(calls[1].url, '/state')
  assert.equal(document.querySelector('[data-dialog-title]'), null)
  assert.equal(notices[0], 'Trạng thái tạm nghỉ của tài khoản đã thay đổi. Hãy kiểm tra trạng thái mới trước khi xóa.')

  await act(async () => card4.querySelector('button[aria-label="Xóa tạm nghỉ · Unfetched"]').click())
  assert.match(text(), /giới hạn lượt gọi \(HTTP 429\).*không tốn vé Reset/)
  const confirmBtn2 = [...document.querySelectorAll('button')].find(b => b.textContent === 'Xóa tạm nghỉ' && !b.getAttribute('aria-label'))
  await act(async () => confirmBtn2.click())
  assert.equal(calls.at(-1).url, '/accounts/exh-unfetched/reset-runtime')
  assert.deepEqual(calls.at(-1).body, { expected_until: data.accounts[3].runtime_cooldown_until, expected_reason: 'rate_limit' })
  assert.equal(document.querySelector('[data-dialog-title]'), null)
})
