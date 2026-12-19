import { createElement as h, useState } from 'react'
import {
  Badge,
  Button,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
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
    name: 'English',
    language: 'Language',
    auto: 'Follow Hermes',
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
    remaining: value => value + ' left',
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
    name: 'Tiếng Việt',
    language: 'Ngôn ngữ',
    auto: 'Theo Hermes',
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
    remaining: value => value + ' còn lại',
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
  },
  es: {
    name: 'Español',
    language: 'Idioma',
    auto: 'Usar el idioma de Hermes',
    heading: 'Cuentas de Codex',
    profile: 'Perfil',
    refresh: 'Actualizar',
    refreshing: 'Actualizando…',
    accounts: 'Gestionar cuentas',
    account: 'Cuenta',
    checking: 'Consultando el uso de Codex en Hermes…',
    empty: 'Conecta una cuenta de Codex en Hermes para ver el uso.',
    failed: 'Hermes no ha podido obtener los datos de uso. Intenta actualizar de nuevo.',
    missingOwner: 'Selecciona un perfil en Hermes para ver sus cuentas.',
    session: '5 horas',
    weekly: 'Semanal',
    remaining: value => 'Queda un ' + value,
    resets: 'Se restablece el',
    ready: 'Por encima de los umbrales',
    low: 'Poca cuota',
    limited: 'Uso limitado',
    unavailable: 'Inicia sesión',
    unknown: 'Esperando datos',
    incomplete: 'Datos parciales',
    thresholds: 'Alertas de cuota baja',
    hint: 'Se marca la cuenta cuando la cuota restante de cualquiera de los dos períodos llega al umbral. Hermes decide qué cuenta usar.',
    save: 'Guardar alertas',
    saved: 'Alertas guardadas',
    invalid: 'Introduce porcentajes enteros del 1 al 99.',
    saveError: 'No se ha podido guardar la configuración. Inténtalo de nuevo.',
    alerts: count => count + (count === 1 ? ' alerta' : ' alertas'),
    unavailableValue: 'Sin datos',
    above: 'por encima de los umbrales'
  },
  fr: {
    name: 'Français',
    language: 'Langue',
    auto: 'Suivre la langue de Hermes',
    heading: 'Comptes Codex',
    profile: 'Profil',
    refresh: 'Actualiser',
    refreshing: 'Actualisation…',
    accounts: 'Gérer les comptes',
    account: 'Compte',
    checking: 'Lecture des quotas Codex dans Hermes…',
    empty: 'Connectez un compte Codex dans Hermes pour voir votre consommation.',
    failed: 'Hermes n’a pas pu récupérer les derniers relevés. Réessayez d’actualiser.',
    missingOwner: 'Sélectionnez un profil dans Hermes pour voir ses comptes.',
    session: '5 heures',
    weekly: 'Semaine',
    remaining: value => value + ' restants',
    resets: 'Réinitialisation le',
    ready: 'Au-dessus des seuils',
    low: 'Quota faible',
    limited: 'Usage limité',
    unavailable: 'Connexion requise',
    unknown: 'En attente',
    incomplete: 'Données partielles',
    thresholds: 'Alertes de quota faible',
    hint: 'Un compte est signalé dès que le quota restant atteint le seuil d’une des deux périodes. Hermes choisit le compte à utiliser.',
    save: 'Enregistrer les alertes',
    saved: 'Alertes enregistrées',
    invalid: 'Saisissez des pourcentages entiers de 1 à 99.',
    saveError: 'Échec de l’enregistrement des paramètres. Réessayez.',
    alerts: count => count + (count === 1 ? ' alerte' : ' alertes'),
    unavailableValue: 'Aucun relevé',
    above: 'au-dessus des seuils'
  },
  de: {
    name: 'Deutsch',
    language: 'Sprache',
    auto: 'Sprache von Hermes',
    heading: 'Codex-Konten',
    profile: 'Profil',
    refresh: 'Aktualisieren',
    refreshing: 'Wird aktualisiert…',
    accounts: 'Konten verwalten',
    account: 'Konto',
    checking: 'Codex-Nutzung wird von Hermes abgerufen…',
    empty: 'Verbinde ein Codex-Konto in Hermes, um die Nutzung zu sehen.',
    failed: 'Hermes konnte die aktuellen Nutzungsdaten nicht laden. Versuche es erneut.',
    missingOwner: 'Wähle in Hermes ein Profil aus, um dessen Konten zu sehen.',
    session: '5 Stunden',
    weekly: 'Woche',
    remaining: value => value + ' übrig',
    resets: 'Zurücksetzung am',
    ready: 'Über den Schwellenwerten',
    low: 'Wenig Kontingent',
    limited: 'Eingeschränkt',
    unavailable: 'Anmeldung erforderlich',
    unknown: 'Warte auf Daten',
    incomplete: 'Unvollständige Daten',
    thresholds: 'Warnungen bei knappem Kontingent',
    hint: 'Ein Konto wird markiert, sobald das Restkontingent in einem der beiden Zeiträume den Schwellenwert erreicht. Hermes wählt das Konto aus.',
    save: 'Warnungen speichern',
    saved: 'Warnungen gespeichert',
    invalid: 'Gib ganze Prozentwerte von 1 bis 99 ein.',
    saveError: 'Die Einstellungen konnten nicht gespeichert werden. Versuche es erneut.',
    alerts: count => count + (count === 1 ? ' Warnung' : ' Warnungen'),
    unavailableValue: 'Keine Angabe',
    above: 'über den Schwellenwerten'
  },
  'pt-BR': {
    name: 'Português (Brasil)',
    language: 'Idioma',
    auto: 'Usar idioma do Hermes',
    heading: 'Contas Codex',
    profile: 'Perfil',
    refresh: 'Atualizar',
    refreshing: 'Atualizando…',
    accounts: 'Gerenciar contas',
    account: 'Conta',
    checking: 'Consultando o uso do Codex no Hermes…',
    empty: 'Conecte uma conta Codex no Hermes para ver seu consumo.',
    failed: 'O Hermes não conseguiu carregar os dados de uso. Tente atualizar novamente.',
    missingOwner: 'Selecione um perfil no Hermes para ver as contas.',
    session: '5 horas',
    weekly: 'Semanal',
    remaining: value => value + ' restantes',
    resets: 'Renova em',
    ready: 'Acima dos limites de alerta',
    low: 'Cota baixa',
    limited: 'Uso limitado',
    unavailable: 'Login necessário',
    unknown: 'Aguardando dados',
    incomplete: 'Dados parciais',
    thresholds: 'Alertas de cota baixa',
    hint: 'A conta é sinalizada quando a cota restante de um dos períodos atinge o limite de alerta. O Hermes escolhe qual conta usar.',
    save: 'Salvar alertas',
    saved: 'Alertas salvos',
    invalid: 'Digite porcentagens inteiras de 1 a 99.',
    saveError: 'Não foi possível salvar as configurações. Tente novamente.',
    alerts: count => count + (count === 1 ? ' alerta' : ' alertas'),
    unavailableValue: 'Sem dados',
    above: 'acima dos limites de alerta'
  },
  'zh-CN': {
    name: '简体中文',
    language: '语言',
    auto: '跟随 Hermes',
    heading: 'Codex 账户',
    profile: '配置文件',
    refresh: '刷新',
    refreshing: '正在刷新…',
    accounts: '管理账户',
    account: '账户',
    checking: '正在从 Hermes 读取 Codex 用量…',
    empty: '请在 Hermes 中连接 Codex 账户以查看用量。',
    failed: 'Hermes 未能获取最新用量，请重新刷新。',
    missingOwner: '请在 Hermes 中选择配置文件以查看对应的账户。',
    session: '5 小时',
    weekly: '每周',
    remaining: value => '剩余 ' + value,
    resets: '重置时间',
    ready: '高于提醒阈值',
    low: '额度不足',
    limited: '已受限',
    unavailable: '需要登录',
    unknown: '等待数据',
    incomplete: '数据不完整',
    thresholds: '低额度提醒',
    hint: '任一周期的剩余额度达到提醒阈值时，系统会标记该账户。由 Hermes 决定使用哪个账户。',
    save: '保存提醒',
    saved: '提醒已保存',
    invalid: '请输入 1 到 99 之间的整数百分比。',
    saveError: '无法保存设置，请重试。',
    alerts: count => count + ' 条提醒',
    unavailableValue: '暂无数据',
    above: '高于阈值'
  },
  ja: {
    name: '日本語',
    language: '言語',
    auto: 'Hermes の言語に合わせる',
    heading: 'Codex アカウント',
    profile: 'プロファイル',
    refresh: '更新',
    refreshing: '更新中…',
    accounts: 'アカウントを管理',
    account: 'アカウント',
    checking: 'Hermes から Codex の使用状況を取得中…',
    empty: 'Hermes で Codex アカウントを接続すると、使用状況が表示されます。',
    failed: '最新の使用状況を取得できませんでした。もう一度更新してください。',
    missingOwner: 'Hermes でプロファイルを選択すると、アカウントが表示されます。',
    session: '5 時間',
    weekly: '週間',
    remaining: value => '残り ' + value,
    resets: 'リセット',
    ready: '残量に余裕あり',
    low: '残量わずか',
    limited: '制限中',
    unavailable: 'ログインが必要',
    unknown: 'データ待ち',
    incomplete: '一部のデータのみ',
    thresholds: '残量アラート',
    hint: 'いずれかの期間の残量がしきい値に達すると、そのアカウントにアラートが表示されます。使用するアカウントは Hermes が選択します。',
    save: 'アラートを保存',
    saved: 'アラートを保存しました',
    invalid: '1 から 99 までの整数で割合を入力してください。',
    saveError: '設定を保存できませんでした。もう一度お試しください。',
    alerts: count => 'アラート ' + count + ' 件',
    unavailableValue: 'データなし',
    above: '残量に余裕あり'
  },
  ko: {
    name: '한국어',
    language: '언어',
    auto: 'Hermes 언어 설정 따르기',
    heading: 'Codex 계정',
    profile: '프로필',
    refresh: '새로고침',
    refreshing: '새로고침 중…',
    accounts: '계정 관리',
    account: '계정',
    checking: 'Hermes에서 Codex 사용량을 불러오는 중…',
    empty: 'Hermes에서 Codex 계정을 연결하면 사용량을 확인할 수 있습니다.',
    failed: '최신 사용량을 불러오지 못했습니다. 다시 새로고침해 주세요.',
    missingOwner: 'Hermes에서 프로필을 선택하면 계정이 표시됩니다.',
    session: '5시간',
    weekly: '주간',
    remaining: value => value + ' 남음',
    resets: '초기화',
    ready: '잔여량 충분',
    low: '잔여량 부족',
    limited: '사용 제한',
    unavailable: '로그인 필요',
    unknown: '데이터 대기 중',
    incomplete: '일부 데이터만 표시',
    thresholds: '잔여량 부족 알림',
    hint: '두 기간 중 하나라도 잔여량이 기준치에 도달하면 해당 계정에 알림이 표시됩니다. 사용할 계정은 Hermes가 선택합니다.',
    save: '알림 저장',
    saved: '알림을 저장했습니다',
    invalid: '1부터 99까지의 정수로 백분율을 입력하세요.',
    saveError: '설정을 저장하지 못했습니다. 다시 시도해 주세요.',
    alerts: count => '알림 ' + count + '개',
    unavailableValue: '데이터 없음',
    above: '잔여량 충분'
  }
}

function validLanguage(value) {
  return typeof value === 'string' && (value === 'auto' || Object.hasOwn(messages, value))
}

function resolveLanguage(preference, appLocale) {
  if (preference !== 'auto') return preference
  const tag = String(appLocale || '').trim().replaceAll('_', '-').toLowerCase()
  const [language] = tag.split('-')
  if (language === 'pt') return 'pt-BR'
  if (language === 'zh') return /^zh-(hant|tw|hk|mo)(-|$)/.test(tag) ? 'en' : 'zh-CN'
  return Object.hasOwn(messages, language) ? language : 'en'
}

function LanguagePicker({ copy, preference, setLocale }) {
  const [failed, setFailed] = useState(false)
  return h('div', { className: 'grid min-w-0 gap-1' },
    h(Select, { value: preference, onValueChange: value => setFailed(!setLocale(value)) },
      h(SelectTrigger, { 'aria-label': copy.language, size: 'sm' }, h(SelectValue)),
      h(SelectContent, null,
        ...Object.entries(messages).map(([code, translation]) =>
          h(SelectItem, { key: code, value: code, lang: code }, translation.name)
        ),
        h(SelectItem, { value: 'auto' }, copy.auto)
      )
    ),
    failed && h('p', { role: 'alert', className: 'text-xs text-destructive' }, copy.saveError)
  )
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

function formatBalance(left, locale) {
  const tiny = left > 0 && left < 0.1
  const fraction = (tiny ? 0.1 : left) / 100
  const percent = fraction.toLocaleString(locale, { style: 'percent', maximumFractionDigits: 1 })
  return tiny ? '<' + percent : percent
}

function Gauge({ copy, locale, name, label, reading, threshold }) {
  const left = reading?.remaining
  const low = left <= threshold
  const reset = reading?.reset
  const percentage = reading && formatBalance(left, locale)
  const color = low ? 'var(--ui-status-warning)' : 'var(--ui-green)'
  return h('div', { className: 'grid min-w-0 gap-1.5' },
    h('div', { className: 'flex flex-wrap items-center justify-between gap-1 text-xs' },
      h('span', { className: 'text-muted-foreground' }, label),
      h('strong', { className: 'tabular-nums' }, reading ? copy.remaining(percentage) : '—')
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

function Monitor({ ctx, owner, epoch, compact, copy, locale, picker }) {
  const { query, accounts, alerts, save, attention, above } = useMonitor(ctx, owner, epoch)
  const total = accounts.length
  const summary = above + '/' + total + ' ' + copy.above
  const status = attention > 0 ? copy.alerts(attention) : summary
  let message = ''
  if (query.isPending) message = copy.checking
  else if (query.isError) message = copy.failed
  else if (!total) message = copy.empty

  if (compact) {
    return h('button', {
      type: 'button', lang: locale, className: 'inline-flex items-center gap-1 text-xs tabular-nums',
      title: TITLE + ' · ' + owner.profile + ' · ' + (message || status),
      onClick: () => host.navigate(pluginSettingsHref(ID + ':accounts'))
    }, 'Codex ', message ? '—' : status)
  }

  return h('div', { lang: locale, className: 'mx-auto grid max-w-3xl gap-3 py-4' },
    h('div', { className: 'flex flex-wrap items-center justify-between gap-3' },
      h('div', { className: 'grid min-w-0 gap-1' },
        h('h2', { className: 'text-lg font-semibold text-foreground' }, copy.heading),
        h('span', { className: 'truncate text-xs text-muted-foreground' }, copy.profile + ' · ' + owner.profile)
      ),
      h('div', { className: 'flex min-w-0 flex-wrap items-center gap-2' },
        picker,
        h(Button, { size: 'sm', variant: 'outline', disabled: query.isFetching, onClick: () => query.refetch() },
          h(icons.RefreshCw, { className: 'size-3.5', 'aria-hidden': true }), query.isFetching ? copy.refreshing : copy.refresh),
        h(Button, { size: 'sm', variant: 'secondary', onClick: () => host.navigate('/settings?tab=providers&pview=accounts') }, copy.accounts)
      )
    ),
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
  const [savedLanguage, setLocale] = usePreference(ctx, 'language', 'en', validLanguage)
  const preference = savedLanguage ?? 'en'
  const locale = resolveLanguage(preference, useI18n()?.locale)
  const copy = messages[locale]
  const picker = !compact && h(LanguagePicker, { copy, preference, setLocale })
  if (!owner?.connectionId || !owner.profile) {
    return compact ? null : h('div', { lang: locale, className: 'grid gap-3' }, picker, h('p', { role: 'status' }, copy.missingOwner))
  }
  return h(Monitor, { key: JSON.stringify([owner.connectionId, owner.profile, epoch]), ctx, owner, epoch, compact, copy, locale, picker })
}

export default {
  id: ID,
  name: TITLE,
  register(ctx) {
    ctx.registerSettingsPage({ id: 'accounts', title: TITLE, icon: 'account', render: () => h(Surface, { ctx }) })
    ctx.register({ area: STATUSBAR_AREAS.right, id: 'quota', order: 46, render: () => h(Surface, { ctx, compact: true }) })
  }
}
