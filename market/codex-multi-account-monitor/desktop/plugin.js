import { createElement as h, useState } from 'react'
import {
  Badge,
  Button,
  Input,
  STATUSBAR_AREAS,
  host,
  icons,
  pluginSettingsHref,
  useGatewayActivationEpoch,
  useI18n,
  useQuery,
  useQueryClient,
  useValue
} from '@hermes/plugin-sdk'

const ID = 'codex-multi-account-monitor'
const TITLE = 'Codex Multi-Account Monitor'
const DEFAULT_ALERTS = { session: 9, weekly: 6 }
const WINDOWS = ['session', 'weekly']
const REFRESH_MS = 60_000

const messages = {
  en: {
    heading: 'Codex accounts',
    profile: 'Profile',
    refresh: 'Refresh',
    refreshing: 'Refreshing…',
    accounts: 'Manage accounts',
    account: 'Account',
    checking: 'Reading Codex usage from Hermes…',
    empty: 'Connect a Codex account in Hermes to see your usage here.',
    failed: 'Hermes could not load the latest usage. Try refreshing.',
    missingOwner: 'Select a profile in Hermes to see its accounts.',
    session: '5 hours',
    weekly: 'Weekly',
    left: 'left',
    resets: 'Resets',
    ready: 'Above thresholds',
    low: 'Low quota',
    limited: 'Limited',
    unavailable: 'Sign-in needed',
    unknown: 'Awaiting data',
    incomplete: 'Partial data',
    thresholds: 'Low-quota alerts',
    hint: 'Flags an account when either remaining balance reaches its threshold. Hermes controls routing.',
    save: 'Save alerts',
    saved: 'Alerts saved',
    invalid: 'Enter whole percentages from 1 to 99.',
    saveError: 'Could not save your settings. Try again.',
    alerts: count => count + (count === 1 ? ' alert' : ' alerts'),
    unavailableValue: 'No reading',
    above: 'above thresholds'
  },
  vi: {
    heading: 'Tài khoản Codex',
    profile: 'Hồ sơ',
    refresh: 'Làm mới',
    refreshing: 'Đang cập nhật…',
    accounts: 'Quản lý tài khoản',
    account: 'Tài khoản',
    checking: 'Đang đọc hạn mức Codex từ Hermes…',
    empty: 'Kết nối tài khoản Codex trong Hermes để xem hạn mức tại đây.',
    failed: 'Hermes chưa tải được hạn mức mới nhất. Hãy thử làm mới.',
    missingOwner: 'Chọn hồ sơ trong Hermes để xem danh sách tài khoản.',
    session: '5 giờ',
    weekly: 'Tuần',
    left: 'còn lại',
    resets: 'Đặt lại',
    ready: 'Trên ngưỡng',
    low: 'Sắp hết',
    limited: 'Đang giới hạn',
    unavailable: 'Cần đăng nhập',
    unknown: 'Chờ dữ liệu',
    incomplete: 'Thiếu dữ liệu',
    thresholds: 'Cảnh báo hạn mức',
    hint: 'Đánh dấu tài khoản khi một trong hai hạn mức còn lại chạm ngưỡng. Hermes quyết định tài khoản được dùng.',
    save: 'Lưu ngưỡng',
    saved: 'Đã lưu ngưỡng',
    invalid: 'Nhập số nguyên từ 1 đến 99 cho mỗi ngưỡng.',
    saveError: 'Chưa lưu được tùy chọn. Hãy thử lại.',
    alerts: count => count + ' cảnh báo',
    unavailableValue: 'Chưa có số liệu',
    above: 'trên ngưỡng'
  }
}

function readWindows(windows) {
  const readings = {}
  for (const window of Array.isArray(windows) ? windows : []) {
    if (!window || (window.scope !== undefined && window.scope !== 'account')) continue
    const key = String(window.label).trim().toLowerCase()
    const used = window.used_percent
    if (!WINDOWS.includes(key) || !Number.isFinite(used) || used < 0) continue
    const reset = Date.parse(window.resets_at)
    if (reset <= Date.now()) continue
    const remaining = Math.max(0, 100 - used)
    if (!readings[key] || remaining < readings[key].remaining) readings[key] = { remaining, reset }
  }
  return readings
}

function accountRows(payload) {
  if (!Array.isArray(payload?.providers)) throw new Error('Invalid inventory')
  const provider = payload.providers.find(row => row?.slug === 'openai-codex' && !row.is_user_defined)
  if (!provider || provider.authenticated === false) return []
  const usage = provider.usage
  if (Array.isArray(usage?.accounts)) {
    return usage.accounts.map(row => ({
      label: typeof row?.label === 'string' ? row.label.trim() : '',
      state: row?.state,
      reset: Date.parse(row?.resets_at),
      windows: ['ready', 'limited'].includes(row?.state) ? readWindows(row.windows) : {}
    }))
  }
  const limited = provider.limit?.scope === 'account'
  const windows = usage?.last_known || usage?.unavailable ? {} : readWindows(usage?.windows)
  return [{ label: 'Codex', state: limited ? 'limited' : 'ready', windows, reset: Date.parse(provider.limit?.resets_at) }]
}

async function loadAccounts(connectionId, profile, signal) {
  const routes = await host.profileRoutes(connectionId)
  const route = routes.find(item => item.connectionId === connectionId && item.profile === profile)
  if (!route || signal.aborted) throw new Error('Profile unavailable')
  const payload = await host.requestProfile(route, 'model.options', {})
  return accountRows(payload)
}

function validAlerts(alerts) {
  return WINDOWS.every(key => Number.isInteger(alerts?.[key]) && alerts[key] >= 1 && alerts[key] <= 99)
}

function usePreference(ctx, key, fallback, valid) {
  const client = useQueryClient()
  const queryKey = [ID, 'preference', key]
  function read() {
    try {
      const saved = ctx.storage.get(key, null)
      return valid(saved) ? saved : fallback
    } catch {
      return fallback
    }
  }
  const { data } = useQuery({ queryKey, queryFn: read, initialData: read, staleTime: Infinity })
  function save(next) {
    try {
      ctx.storage.set(key, next)
      if (JSON.stringify(ctx.storage.get(key, null)) !== JSON.stringify(next)) return false
      client.setQueryData(queryKey, next)
      return true
    } catch {
      return false
    }
  }
  return [data, save]
}

function useMonitor(ctx, owner, epoch) {
  const { connectionId, profile } = owner
  const scope = JSON.stringify([connectionId, profile])
  const [alerts, save] = usePreference(ctx, 'alerts.' + scope, DEFAULT_ALERTS, validAlerts)
  const query = useQuery({
    queryKey: [ID, 'usage', scope, epoch],
    queryFn: ({ signal }) => loadAccounts(connectionId, profile, signal),
    gcTime: 0,
    staleTime: 15_000,
    retry: false,
    refetchInterval: REFRESH_MS,
    refetchIntervalInBackground: false
  })

  const now = Date.now()
  const accounts = (query.isError ? [] : query.data ?? []).map(account => {
    const readings = {}
    for (const key of WINDOWS) {
      const reading = account.windows[key]
      if (reading && (!Number.isFinite(reading.reset) || reading.reset > now)) readings[key] = reading
    }
    const count = Object.keys(readings).length
    let status = account.state
    if (status !== 'limited' && status !== 'unavailable') {
      if (WINDOWS.some(key => readings[key]?.remaining === 0)) status = 'limited'
      else if (WINDOWS.some(key => readings[key]?.remaining <= alerts[key])) status = 'low'
      else if (!count) status = 'unknown'
      else status = count === WINDOWS.length ? 'ready' : 'incomplete'
    }
    return { label: account.label, status, readings, reset: account.reset }
  })
  const attention = accounts.filter(row => ['low', 'limited', 'unavailable'].includes(row.status)).length
  const above = accounts.filter(row => row.status === 'ready').length
  return { query, accounts, alerts, save, attention, above }
}

function AlertForm({ copy, alerts, save }) {
  const [draft, setDraft] = useState(alerts)
  const [notice, setNotice] = useState('')
  const next = { session: Number(draft.session), weekly: Number(draft.weekly) }
  const changed = WINDOWS.some(key => next[key] !== alerts[key])
  const valid = validAlerts(next)
  function submit(event) {
    event.preventDefault()
    if (valid && changed) setNotice(save(next) ? 'saved' : 'saveError')
  }

  return h('form', { onSubmit: submit, className: 'grid gap-3 rounded-xl border border-border p-4' },
    h('div', { className: 'grid gap-1' },
      h('h3', { className: 'text-sm font-semibold text-foreground' }, copy.thresholds),
      h('p', { className: 'text-xs leading-relaxed text-muted-foreground' }, copy.hint)
    ),
    h('div', { className: 'flex flex-wrap items-center gap-3' },
      ...WINDOWS.map(key => h('label', { key, className: 'flex items-center gap-1.5 text-xs font-medium' },
        copy[key],
        h(Input, {
          name: key, type: 'number', min: 1, max: 99, step: 1, required: true, className: 'w-16 tabular-nums',
          value: draft[key], 'aria-label': copy[key] + ' (%)',
          onChange: event => {
            setDraft({ ...draft, [key]: event.target.value })
            setNotice('')
          }
        }), '%'
      )),
      h(Button, { type: 'submit', size: 'sm', disabled: !changed || !valid }, copy.save),
      (!valid || notice) && h('span', { role: 'status', className: 'text-xs' }, valid ? copy[notice] : copy.invalid)
    )
  )
}

function ResetTime({ copy, locale, reset }) {
  const date = new Date(reset)
  return h('time', { dateTime: date.toISOString(), className: 'text-xs text-muted-foreground' },
    copy.resets + ' ' + date.toLocaleString(locale, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
  )
}

function Gauge({ copy, locale, name, label, reading, threshold }) {
  const left = reading?.remaining
  const low = left <= threshold
  const reset = reading?.reset
  const percentage = left > 0 && left < 0.1 ? '<0.1' : left?.toLocaleString(locale, { maximumFractionDigits: 1 })
  const color = low ? 'var(--ui-status-warning)' : 'var(--ui-green)'
  return h('div', { className: 'grid min-w-0 gap-1.5' },
    h('div', { className: 'flex flex-wrap items-center justify-between gap-1 text-xs' },
      h('span', { className: 'text-muted-foreground' }, label),
      h('strong', { className: 'tabular-nums' }, reading ? percentage + '% ' + copy.left : '—')
    ),
    reading && h('div', {
      role: 'meter', 'aria-label': name + ' · ' + label, 'aria-valuemin': 0, 'aria-valuemax': 100,
      'aria-valuenow': left, className: 'relative h-2 w-full overflow-hidden rounded-full bg-muted'
    },
      h('div', { className: 'h-full rounded-full', style: { width: left + '%', backgroundColor: color } }),
      h('span', { className: 'absolute top-0 bottom-0 w-px bg-foreground', style: { left: threshold + '%' } })
    ),
    !reading && h('span', { className: 'text-xs text-muted-foreground' }, copy.unavailableValue),
    Number.isFinite(reset) && h(ResetTime, { copy, locale, reset })
  )
}

const variants = { ready: 'success', low: 'warn', limited: 'destructive', unavailable: 'destructive' }

function Account({ row, index, copy, locale, alerts }) {
  const name = row.label || copy.account + ' ' + (index + 1)
  return h('article', { className: 'grid min-w-0 gap-3 rounded-xl border border-border p-4' },
    h('div', { className: 'flex min-w-0 flex-wrap items-center gap-2' },
      h('span', { className: 'text-xs tabular-nums text-muted-foreground' }, '#' + (index + 1)),
      h('h3', { className: 'min-w-0 truncate text-sm font-semibold text-foreground', title: name }, name),
      h(Badge, { variant: variants[row.status] || 'muted' }, copy[row.status]),
      row.status === 'limited' && row.reset > Date.now() && h(ResetTime, { copy, locale, reset: row.reset })
    ),
    h('div', { className: 'grid grid-cols-2 gap-4' },
      ...WINDOWS.map(key => h(Gauge, { key, copy, locale, name, label: copy[key], reading: row.readings[key], threshold: alerts[key] }))
    )
  )
}

function Monitor({ ctx, owner, epoch, compact, copy, locale, setLocale }) {
  const { query, accounts, alerts, save, attention, above } = useMonitor(ctx, owner, epoch)
  const [languageError, setLanguageError] = useState(false)
  const total = accounts.length
  const summary = above + '/' + total + ' ' + copy.above
  const status = attention > 0 ? copy.alerts(attention) : summary
  let message = ''
  if (query.isPending) message = copy.checking
  else if (query.isError) message = copy.failed
  else if (!total) message = copy.empty

  if (compact) {
    return h('button', {
      type: 'button', className: 'inline-flex items-center gap-1 text-xs tabular-nums',
      title: TITLE + ' · ' + owner.profile + ' · ' + (message || status),
      onClick: () => host.navigate(pluginSettingsHref(ID + ':accounts'))
    }, 'Codex ', message ? '—' : status)
  }

  return h('div', { className: 'mx-auto grid max-w-3xl gap-3 py-4' },
    h('div', { className: 'flex flex-wrap items-center justify-between gap-3' },
      h('div', { className: 'grid min-w-0 gap-1' },
        h('h2', { className: 'text-lg font-semibold text-foreground' }, copy.heading),
        h('span', { className: 'truncate text-xs text-muted-foreground' }, copy.profile + ' · ' + owner.profile)
      ),
      h('div', { className: 'flex flex-wrap gap-2' },
        h(Button, { size: 'sm', variant: 'ghost', onClick: () => setLanguageError(!setLocale(locale === 'vi' ? 'en' : 'vi')) },
          locale === 'vi' ? 'English' : 'Tiếng Việt'),
        h(Button, { size: 'sm', variant: 'outline', disabled: query.isFetching, onClick: () => query.refetch() },
          h(icons.RefreshCw, { className: 'size-3.5', 'aria-hidden': true }), query.isFetching ? copy.refreshing : copy.refresh),
        h(Button, { size: 'sm', variant: 'secondary', onClick: () => host.navigate('/settings?tab=providers&pview=accounts') }, copy.accounts)
      )
    ),
    languageError && h('p', { role: 'alert' }, copy.saveError),
    message ? h('p', { role: 'status', className: 'py-4 text-sm text-muted-foreground' }, message) :
      h('div', { className: 'flex flex-wrap items-center gap-2', role: 'status' },
        h(Badge, { variant: 'default' }, summary),
        attention > 0 && h(Badge, { variant: 'warn' }, copy.alerts(attention))
      ),
    ...accounts.map((row, index) => h(Account, { key: index, row, index, copy, locale, alerts })),
    h(AlertForm, { copy, alerts, save })
  )
}

function Surface({ ctx, compact }) {
  const owner = useValue(host.state.focusedSessionOwner)
  const epoch = useGatewayActivationEpoch()
  const language = useI18n().locale?.startsWith('vi') ? 'vi' : 'en'
  const [preference, setLocale] = usePreference(ctx, 'language', null, value => value === 'en' || value === 'vi')
  const locale = preference || language
  const copy = messages[locale]
  if (!owner?.connectionId || !owner.profile) return compact ? null : h('p', { role: 'status' }, copy.missingOwner)
  return h(Monitor, { key: JSON.stringify([owner.connectionId, owner.profile, epoch]), ctx, owner, epoch, compact, copy, locale, setLocale })
}

export default {
  id: ID,
  name: TITLE,
  register(ctx) {
    ctx.registerSettingsPage({ id: 'accounts', title: TITLE, icon: 'account', render: () => h(Surface, { ctx }) })
    ctx.register({ area: STATUSBAR_AREAS.right, id: 'quota', order: 46, render: () => h(Surface, { ctx, compact: true }) })
  }
}
