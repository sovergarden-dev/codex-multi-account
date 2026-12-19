const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { after, test } = require('node:test')
const vm = require('node:vm')

const home = fs.mkdtempSync(path.join(os.tmpdir(), 'codex-monitor-'))
for (const key of ['HOME', 'USERPROFILE', 'TMPDIR', 'TEMP', 'TMP', 'HERMES_HOME', 'CODEX_HOME']) {
  process.env[key] = home
}
after(() => fs.rmSync(home, { recursive: true, force: true }))

const { JSDOM } = require('jsdom')
const dom = new JSDOM('<main></main>')
global.window = dom.window
global.document = dom.window.document
global.IS_REACT_ACT_ENVIRONMENT = true
after(() => dom.window.close())

const React = require('react')
const { createElement: h, act } = React
const { createRoot } = require('react-dom/client')
const { QueryClient, QueryClientProvider, notifyManager, useQuery, useQueryClient } = require('@tanstack/react-query')
notifyManager.setScheduler(queueMicrotask)
const packageId = 'codex-multi-account-monitor'
const entry = path.join(__dirname, '..', 'market', packageId, 'desktop', 'plugin.js')
const routeA = { connectionId: 'local', profile: 'work', targetProfile: 'work', mode: 'local' }
const routeB = { connectionId: 'second', profile: 'work', targetProfile: 'team', mode: 'remote' }
const usage = (label, used, scope = 'account') => ({ label, used_percent: used, scope })
const account = (label, five, week) => ({
  label, state: 'ready', windows: [usage('Session', five), usage('Weekly', week)]
})
const inventory = accounts => ({ providers: [{ slug: 'openai-codex', usage: { accounts } }] })

async function mount(t, read, options = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  const calls = []
  const visited = []
  const storage = options.storage ?? new Map()
  let owner = routeA
  let epoch = 1
  let page, chip
  const sdk = {
    Badge: ({ children }) => h('span', null, children),
    Button: ({ size, variant, ...props }) => h('button', props),
    Input: props => h('input', props),
    Select: ({ value, onValueChange, children }) => h('select', {
      value, onChange: event => onValueChange(event.target.value), 'aria-label': children[0].props['aria-label']
    }, children[1]),
    SelectContent: ({ children }) => children,
    SelectItem: ({ value, children }) => h('option', { value }, children),
    SelectTrigger: () => null,
    SelectValue: () => null,
    icons: { RefreshCw: () => null },
    STATUSBAR_AREAS: { right: 'statusBar.right' },
    pluginSettingsHref: key => 'plugins/' + key,
    useI18n: () => ({ locale: options.locale || 'en' }),
    useQuery, useQueryClient, useGatewayActivationEpoch: () => epoch,
    useValue: atom => atom.get(),
    host: {
      state: { focusedSessionOwner: { get: () => owner } },
      profileRoutes: async () => options.routes ?? [routeB, routeA],
      requestProfile: async (route, method, params) => {
        calls.push({ route, method, params })
        return read(route)
      },
      navigate: route => visited.push(route)
    }
  }
  const plugin = new vm.SourceTextModule(fs.readFileSync(entry, 'utf8'))
  await plugin.link(name => {
    const exports = { react: React, '@hermes/plugin-sdk': sdk }[name]
    assert.ok(exports, 'Unexpected dependency ' + name)
    return new vm.SyntheticModule(Object.keys(exports), function () {
      for (const [key, value] of Object.entries(exports)) this.setExport(key, value)
    })
  })
  await plugin.evaluate()
  assert.equal(plugin.namespace.default.id, packageId)
  plugin.namespace.default.register({
    storage: {
      get: (key, fallback) => storage.get(key) ?? fallback,
      set: (key, value) => { if (!options.readOnly) storage.set(key, value) }
    },
    registerSettingsPage: item => { page = item },
    register: item => { chip = item }
  })
  const container = document.querySelector('main')
  const root = createRoot(container)
  t.after(async () => {
    await act(async () => root.unmount())
    client.clear()
  })
  const render = async () => {
    await act(async () => root.render(h(QueryClientProvider, { client }, page.render(), h('footer', null, chip.render()))))
  }
  const switchTo = async next => {
    owner = next
    epoch++
    await render()
  }
  const language = () => container.querySelector('select')
  const chooseLanguage = async value => {
    const select = language()
    assert.ok(select, 'Language picker is missing')
    assert.ok([...select.options].some(option => option.value === value), 'Missing language ' + value)
    await act(async () => {
      select.value = value
      select.dispatchEvent(new window.Event('change', { bubbles: true }))
    })
  }
  const click = async label => {
    const target = Array.from(container.querySelectorAll('button')).find(button => button.textContent === label)
    assert.ok(target, 'Expected button ' + label)
    await act(async () => target.click())
  }
  const input = async (field, value) => {
    const node = container.querySelector('input[name="' + field + '"]')
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
    await act(async () => {
      setter.call(node, value)
      node.dispatchEvent(new window.Event('input', { bubbles: true }))
    })
  }
  await render()
  return {
    calls, storage, visited, click, input, switchTo, render, language, chooseLanguage,
    text: () => container.textContent,
    cards: () => [...container.querySelectorAll('article')].map(node => node.textContent),
    meters: () => [...container.querySelectorAll('[role="meter"]')].map(node => Number(node.getAttribute('aria-valuenow'))),
    chip: () => container.querySelector('footer button'),
    cache: () => JSON.stringify(client.getQueriesData({}))
  }
}

test('the settings page and chip share one profile-routed inventory and retain only quota fields', async t => {
  const rows = [account('Atlas', 91, 22), account('Atlas', 14, 94), account('', 0, 0)]
  rows[0].windows.push(usage('Weekly', 100, 'model'))
  rows[0].extra = 'unrelated-private-field'
  const ui = await mount(t, () => inventory(rows))
  assert.deepEqual(ui.calls, [{ route: routeA, method: 'model.options', params: {} }])
  assert.deepEqual(ui.meters(), [9, 78, 86, 6, 100, 100])
  assert.match(ui.cards()[0], /Low quota/)
  assert.match(ui.cards()[1], /Low quota/)
  assert.match(ui.cards()[2], /Account 3/)
  assert.doesNotMatch(ui.cache(), /unrelated-private-field/)
  assert.equal(ui.storage.size, 0)
  assert.equal(ui.chip().textContent, 'Codex 2 alerts')
  await act(async () => ui.chip().click())
  await ui.click('Manage accounts')
  assert.deepEqual(ui.visited, ['plugins/' + packageId + ':accounts', '/settings?tab=providers&pview=accounts'])
})

test('single-login readings ignore expired and model-only windows and never promote stale data', async t => {
  const provider = { slug: 'openai-codex', usage: { windows: [
    { ...usage('Weekly', 24), resets_at: '2000-01-01T00:00:00Z' },
    usage('Session', 100, 'model'), usage('Session', 15)
  ] } }
  const ui = await mount(t, () => ({ providers: [provider] }))
  assert.deepEqual(ui.meters(), [85])
  assert.match(ui.text(), /Partial data/)
  provider.usage = { last_known: { windows: [usage('Session', 15)] }, windows: [] }
  await ui.click('Refresh')
  await ui.render()
  assert.deepEqual(ui.meters(), [])
  assert.match(ui.text(), /Awaiting data/)
})

test('cooldowns retain their date and missing or invalid readings never appear as healthy', async t => {
  const ui = await mount(t, () => inventory([
    { label: 'A', state: 'limited', windows: [], resets_at: '2099-01-01T00:00:00Z' },
    { ...account('B', 1, 2), state: 'unavailable' },
    { ...account('C', 2, 5), state: 'unknown' },
    account('D', null, -1),
    account('E', 100, 0)
  ]))
  assert.equal(document.querySelector('article time').dateTime, '2099-01-01T00:00:00.000Z')
  assert.match(ui.cards()[0], /Limited/)
  assert.match(ui.cards()[1], /Sign-in needed/)
  assert.match(ui.cards()[2], /Awaiting data/)
  assert.match(ui.cards()[3], /Awaiting data/)
  assert.match(ui.cards()[4], /Limited/)
  assert.deepEqual(ui.meters(), [0, 100])
})

test('thresholds commit together, update the chip and stay local to a source and profile', async t => {
  const ui = await mount(t, () => inventory([account('Studio', 90, 90)]))
  await ui.input('weekly', '100')
  assert.match(ui.text(), /whole percentages/)
  await ui.click('Save alerts')
  assert.equal(ui.storage.size, 0)
  await ui.input('weekly', '10')
  await ui.input('session', '5')
  assert.doesNotMatch(ui.cards()[0], /Low quota/)
  await ui.click('Save alerts')
  await ui.render()
  assert.deepEqual([...ui.storage.values()], [{ session: 5, weekly: 10 }])
  assert.equal(ui.chip().textContent, 'Codex 1 alert')
  await ui.switchTo(routeB)
  assert.equal(ui.calls.at(-1).route, routeB)
  assert.doesNotMatch(ui.cards()[0], /Low quota/)
  await ui.switchTo(routeA)
  assert.match(ui.cards()[0], /Low quota/)
})

test('a failed storage write leaves the alert level intact', async t => {
  const ui = await mount(t, () => inventory([account('Studio', 90, 10)]), { readOnly: true })
  await ui.input('session', '11')
  await ui.click('Save alerts')
  assert.match(ui.text(), /Could not save/)
  assert.doesNotMatch(ui.cards()[0], /Low quota/)
})

test('late results from a different connection and unresolved ownership cannot leak into the current view', async t => {
  const wait = Promise.withResolvers()
  const ui = await mount(t, route => route === routeA ? wait.promise : inventory([account('New', 0, 0)]))
  await ui.switchTo(routeB)
  await act(async () => wait.resolve(inventory([account('Previous', 100, 10)])))
  await ui.render()
  assert.match(ui.text(), /New/)
  assert.doesNotMatch(ui.text(), /Previous/)
  await ui.switchTo(null)
  assert.equal(ui.chip(), null)
  assert.equal(ui.calls.length, 2)
  assert.match(ui.text(), /Select a profile/)
  assert.equal(ui.cards().length, 0)
})

test('an unavailable route fails closed instead of reading a different profile', async t => {
  const ui = await mount(t, () => inventory([]), { routes: [routeB] })
  assert.equal(ui.calls.length, 0)
  assert.match(ui.text(), /could not load/)
})

test('a failed refresh clears the old balance and keeps private error details off screen', async t => {
  let fail = false
  const ui = await mount(t, () => {
    if (fail) throw new Error('private diagnostics')
    return inventory([account('Original', 3, 5)])
  })
  assert.match(ui.text(), /Original/)
  fail = true
  await ui.click('Refresh')
  await ui.render()
  assert.doesNotMatch(ui.text(), /Original|private diagnostics/)
  assert.match(ui.text(), /could not load/)
})

test('a custom provider with the Codex slug is excluded and sign-in stays in Hermes', async t => {
  const ui = await mount(t, () => ({ providers: [
    { slug: 'openai-codex', is_user_defined: true, usage: { windows: [usage('Weekly', 3)] } }
  ] }), { locale: 'vi-VN', storage: new Map([['language', 'auto']]) })
  assert.match(ui.text(), /Kết nối tài khoản/)
  assert.deepEqual(ui.meters(), [])
  await ui.click('Quản lý tài khoản')
  assert.deepEqual(ui.visited, ['/settings?tab=providers&pview=accounts'])
})

test('the language switch works on English-only hosts and preserves unsaved percentages', async t => {
  const ui = await mount(t, () => inventory([account('Studio', 91, 25)]))
  await ui.input('weekly', '11')
  await ui.chooseLanguage('vi')
  assert.match(ui.text(), /Hạn mức|hạn mức/)
  assert.equal(ui.chip().textContent, 'Codex 1 cảnh báo')
  assert.equal(document.querySelector('input[name="weekly"]').value, '11')
  await ui.click('Lưu ngưỡng')
  await ui.switchTo(routeB)
  assert.equal(document.querySelector('input[name="weekly"]').value, '6')
  await ui.switchTo(routeA)
  assert.equal(document.querySelector('input[name="weekly"]').value, '11')
  await ui.chooseLanguage('en')
  assert.match(ui.text(), /Low-quota alerts/)
})

test('first launch uses English even on a Vietnamese host, with explicit follow-Hermes mode', async t => {
  const options = { locale: 'vi-VN' }
  const ui = await mount(t, () => inventory([account('Work', 91, 25)]), options)
  assert.match(ui.text(), /Codex accounts/)
  assert.equal(ui.language().value, 'en')
  assert.equal(ui.storage.size, 0)
  await ui.chooseLanguage('auto')
  assert.equal(ui.storage.get('language'), 'auto')
  assert.match(ui.text(), /Tài khoản Codex/)
  for (const [locale, title] of [['zh_Hans_CN', 'Codex 账户'], ['pt-BR', 'Contas Codex'], ['de-AT', 'Codex-Konten'], ['pl-PL', 'Codex accounts']]) {
    options.locale = locale
    await ui.render()
    assert.equal(document.querySelector('h2').textContent, title)
    assert.equal(ui.language().value, 'auto')
  }
  await ui.chooseLanguage('en')
  options.locale = 'vi'
  await ui.render()
  assert.equal(document.querySelector('h2').textContent, 'Codex accounts')
  assert.equal(ui.calls.length, 1)
})

test('all languages update the page, quota, alerts and status bar without refetching', async t => {
  const ui = await mount(t, () => inventory([account('Studio', 91.5, 25), account('Other', 40, 94)]))
  const cases = [
    ['vi', 'Tài khoản Codex', '2 cảnh báo', '8,5% còn lại'],
    ['es', 'Cuentas de Codex', '2 alertas', 'Queda un 8,5 %'],
    ['fr', 'Comptes Codex', '2 alertes', '8,5 % restants'],
    ['de', 'Codex-Konten', '2 Warnungen', '8,5 % übrig'],
    ['pt-BR', 'Contas Codex', '2 alertas', '8,5% restantes'],
    ['zh-CN', 'Codex 账户', '2 条提醒', '剩余 8.5%'],
    ['ja', 'Codex アカウント', 'アラート 2 件', '残り 8.5%'],
    ['ko', 'Codex 계정', '알림 2개', '8.5% 남음'],
    ['en', 'Codex accounts', '2 alerts', '8.5% left']
  ]
  for (const [locale, heading, alerts, left] of cases) {
    await ui.chooseLanguage(locale)
    assert.equal(ui.storage.get('language'), locale)
    assert.equal(document.querySelector('h2').textContent, heading)
    assert.equal(ui.chip().textContent, 'Codex ' + alerts)
    assert.equal(document.querySelector('article strong').textContent.replaceAll('\u00a0', ' '), left)
    assert.deepEqual(ui.meters(), [8.5, 75, 60, 6])
  }
  assert.equal(ui.calls.length, 1)
})

test('a previously saved language survives host changes and stays selected on a failed write', async t => {
  const storage = new Map([['language', 'vi']])
  const ui = await mount(t, () => inventory([]), { storage, locale: 'ja-JP', readOnly: true })
  assert.equal(ui.language().value, 'vi')
  await ui.chooseLanguage('fr')
  assert.equal(ui.language().value, 'vi')
  assert.equal(storage.get('language'), 'vi')
  assert.match(document.querySelector('[role="alert"]').textContent, /Chưa lưu/)
})

test('invalid saved locale falls back to English and the language picker works without an owner', async t => {
  const storage = new Map([['language', 'constructor']])
  const ui = await mount(t, () => inventory([]), { storage, locale: 'vi' })
  await ui.switchTo(null)
  assert.equal(ui.language().value, 'en')
  await ui.chooseLanguage('es')
  assert.match(ui.text(), /Selecciona un perfil/)
  assert.equal(ui.chip(), null)
  await ui.switchTo(routeA)
  assert.equal(document.querySelector('h2').textContent, 'Cuentas de Codex')
})
