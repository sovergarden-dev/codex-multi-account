import { createElement as h, Fragment, useEffect, useMemo, useRef, useState } from 'react'
import {
  Badge,
  Button,
  ConfirmDialog,
  CopyButton,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  ErrorState,
  Input,
  ListRow,
  Loader,
  MODEL_MENU_ROW_AREA,
  PALETTE_AREA,
  STATUSBAR_AREAS,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  StatusDot,
  Textarea,
  Tip,
  ToggleRow,
  cn,
  host,
  icons,
  isSubmitEnter,
  pluginSettingsHref,
  queryClient,
  useI18n,
  useMutation,
  useQuery,
  useQueryClient,
  useValue
} from '@hermes/plugin-sdk'

const PLUGIN_ID = 'codex-multi-account'
const PROTOCOL = 10
const DESKTOP_VERSION = '1.6.3'
const SETTINGS_PAGE_ID = 'accounts'
const QUERY_ROOT = ['plugin', PLUGIN_ID, 'state']
const REFRESH_INTERVAL_PRESETS = [1, 3, 5, 10, 15, 30, 60]
const LOW_QUOTA_WARN_PCT = 10
const PREFETCH_COOLDOWN_MS = 30_000
const DIALOG_MAX_HEIGHT_CLASS = 'max-h-[90vh]'
const useSafeI18n = typeof useI18n === 'function' ? useI18n : () => null
const lastPrefetchByProfile = new Map()
const pendingUpdates = new Map()

const MESSAGES = {
  en: {
    pageTitle: 'ChatGPT / Codex Credential Pool',
    pageSubtitle: 'Manage ChatGPT accounts, quota windows and fallback priority.',
    readyBadge: (ok, total) => `${ok}/${total} Ready`,
    quotaReservedBadge: n => `${n} Reserved`,
    quotaZeroBadge: n => `${n} Quota 0%`,
    cooldownBadge: n => `${n} Cooldown`,
    parkedBadge: n => `${n} off`,
    reauthBadge: n => `${n} Re-auth`,
    checkingBtn: 'Checking...',
    refreshAllBtn: 'Refresh All Quotas',
    balanceBtn: 'Balance Least-Used',
    addAccountBtn: '+ Add ChatGPT Account',
    emptyTitle: 'No ChatGPT / Codex accounts in pool yet',
    emptyDesc: 'Click "+ Add ChatGPT Account" above to connect your first or second subscription.',
    errorTitle: 'Could not load Codex Multi-Account pool',
    errorDesc: 'Ensure the Python plugin codex-multi-account is enabled and Hermes backend is running.',
    retryBtn: 'Retry',
    stateUnavailable: 'Cannot read state.json. Check file access and JSON contents, then retry.',
    loginLost: 'Lost connection to sign-in. Try again.',
    signInFailed: 'Sign-in failed. Check your account and try again.',
    browserExpired: 'Browser sign-in timed out after 5 minutes. Start sign-in again.',
    deviceExpired: 'Device verification code expired after 15 minutes. Start sign-in again.',
    startFailed: 'Could not start sign-in. Retry or switch methods.',
    importFailed: 'Could not import accounts. Check the JSON and account selection.',
    importEntry: n => `Entry ${n}`,
    importSummary: r => `Added ${r.added} · reconnected ${r.reauthenticated} · duplicates ${r.already_exists} · failed ${r.failed} · skipped ${r.skipped}`,
    browserPending: 'Open the link here or copy it to another device.',
    duplicateHint: 'Choose a different account or workspace.',
    renameFailed: 'Could not save this label. Refresh the list and retry.',
    resetFailed: 'Reset unconfirmed. Refresh quota before trying again.',
    resetSuccess: 'Reset redeemed.',
    actionFailed: 'Action failed. Refresh the account list and retry.',
    accountGone: 'This account is no longer in the list. Check the updated accounts.',
    orderChanged: 'The order changed. Check the updated list before moving this account.',
    parkChanged: 'Account availability changed. Review the updated warning before turning the account off.',
    selectionChanged: 'This account or model is no longer available. Choose again.',
    switchFailed: 'Could not switch chat. Check account and model availability.',
    switchDone: 'Main chat now uses the Codex pool.',
    quotaFailed: 'Could not update quota. Check your connection and retry.',
    refreshBusy: 'A quota check is already in progress.',
    refreshSkipped: 'No quota updates were needed or available.',
    balanceFailed: 'Could not balance the pool. Check for an account with verified quota.',
    balanceDone: 'Updated the preferred account.',
    historyFailed: 'Priority changed. Could not save the history entry.',
    incomparable: 'Priority kept. These accounts have no shared quota window to compare.',
    balanceSame: 'Priority already matches the available accounts.',
    paletteManage: 'Manage ChatGPT accounts and quotas',
    paletteSwitch: 'Use Codex Pool for main chat',
    paletteBalance: 'Prioritize the least-used account',
    paletteRefresh: 'Refresh all quotas',
    next: 'Next priority',
    fallback: slot => `Next #${slot}`,
    quotaWindowShort: { '5h': '5h', '7d': '7d' },
    unknown: 'Quota unknown',
    uncertain: 'Quota pending verification',
    restricted: 'Model restricted',
    entitlement: 'Plan restriction',
    clearModel: 'Clear this model limit',
    history: 'Availability and priority history',
    historyEmpty: 'No changes recorded yet.',
    events: {
      preferred: 'Next priority', ok: 'Available again', quota_reserved: 'Reserve floor reached', quota_exhausted: 'Quota exhausted',
      arrow: 'Moved with arrows', move: 'Moved to slot', promote: 'Use Next', balance: 'Balanced by quota', backup: 'Next priority · backup',
      exhausted: 'Runtime cooldown', parked: 'Off', dead: 'Sign-in required',
      reset: 'Reset redeemed', auto_reset: 'Auto reset redeemed', reset_unknown: 'Reset awaiting confirmation'
    },
    diagnostics: 'Plugin diagnostics',
    restart: 'Plugin files changed. Restart Hermes Gateway and reopen Desktop.',
    sources: { hermes: 'Hermes catalog', seat: 'Account catalog', local: 'Local model list' },
    lastChecked: 'Last quota check',
    defaultProvider: 'Default provider',
    focusedModel: 'Selected model',
    selection: model => `Pool priority for ${model}`,
    resetDone: 'Reset redeemed. Confirming the new quota.',
    resetPending: 'Reset pending. Refresh quota before redeeming again.',
    resetOwner: slot => 'Waiting for Reset verification on account #' + slot + '.',
    resetParked: 'To verify, re-enable this account when ready and refresh its quota.',
    resetReconnect: 'Reconnect this account and refresh its quota.',
    resetRefresh: 'Refresh its quota before redeeming again.',
    autoReset: 'Automatically redeem one reset',
    autoResetDesc: 'Only after the default Codex pool returns HTTP 429 for a request and every account is confirmed exhausted. Other cases require manual confirmation.',
    reviewOrder: 'Fill First applies to new shared Codex chats and the next Messaging Gateway turn. Already-open Desktop or TUI tabs may stay on their current account until rebuilt or rotated by Hermes.',
    partial: count => `Could not update ${count} account(s). Last known values are shown.`,
    expected: (slot, label) => 'Pool priority #' + slot + ' · ' + label,
    pinnedChat: slot => 'Main chat pinned to #' + slot,
    pinUnavailable: 'The pinned account is unavailable.',
    externalChat: provider => 'Main chat uses ' + provider + '. Quotas refer to the Codex pool.',
    resetTime: when => `Resets ${when}`,
    emptyQuota: 'No eligible account',
    clearLimit: 'Clear restriction',
    resetSuggestion: slot => `Pool exhausted. A reset is available on #${slot}.`,
    standby: 'Standby',
    quotaReserved: detail => (detail ? `Reserved (${detail})` : 'Reserved'),
    quotaZero: detail => (detail ? `Quota 0% (${detail})` : 'Quota 0%'),
    parkedSlot: n => 'slot #' + n,
    reauthRequired: 'Re-auth required',
    cooldown: wait => (wait ? `Cooldown (${wait})` : 'Cooldown'),
    primarySlot: 'Primary',
    primarySlotTip: 'Seeded from Settings → Providers → Accounts. Can be reordered, renamed, or switched off here.',
    pendingTag: 'Pending',
    activeReserveLabel: 'Reserve',
    reserveHeadroomAbove: n => `${n}% above floor`,
    reserveHeadroomAt: 'At reserve floor',
    reserveHeadroomBelow: n => `${n}% below floor`,
    staleQuotaLabel: 'Cached quota (unverified)',
    pingState: { active: 'On', stopped: 'Paused', off: 'Off' },
    seatActiveTip: 'Selectable as an independent provider in Models, True-MoA, and Subagent Delegation.',
    seatReservedTip: 'Virtual provider is paused while remaining quota is within your reserve floor.',
    seatPausedTip: 'Virtual provider is paused automatically while quota is at 0% so True-MoA and pickers avoid 429s.',
    turnsServed: n => `${n} turns served`,
    resetsBanked: n => `${n} reset${n === 1 ? '' : 's'} banked`,
    quotaChecked: rel => `quota checked ${rel}`,
    useNextBtn: 'Use Next (#1)',
    moveUpTip: slot => `Move up to #${slot}`,
    moveDownTip: slot => `Move down to #${slot}`,
    redeemBtn: n => `Redeem Reset (${n})`,
    enableAccount: label => 'Enable account ' + label,
    turnOff: 'Turn off',
    turnOffTitle: label => 'Turn off ' + label + '?',
    turnOffPin: 'Main chat is pinned to this account. This seat will pause until you turn it back on.',
    turnOffLast: 'This is the last account ready for the selected model. New requests will have to wait.',
    resetPaused: 'Automatic Reset pauses while any account is off.',
    poolCounts: (total, enabled, ready) => `${total} saved · ${enabled} on · ${ready} ready for this model`,
    pingHelp: 'After two idle readings, Gateway can ping once every 5 hours. Avoid duplicate schedules in 9Router.',
    pingCost: 'Each ping sends a real request and may use quota.',
    pingMode: 'Mode',
    startTime: 'First time',
    slotCount: 'Times per day',
    timeZone: 'Time zone',
    catchUp: 'Allow the latest missed slot for up to 30 minutes',
    upcoming: 'Scheduled times',
    earliestPing: 'Earliest possible ping',
    previewInterval: 'At least 5 hours between attempts.',
    previewSkipped: 'The previous check skipped a slot.',
    previewCurrent: 'The current slot is still open.',
    poolMaximum: n => `Pool limit · up to ${n} attempts per day`,
    scheduleError: 'Check the time and time zone.',
    previewFailed: 'Could not load the schedule preview. Your edits are still here.',
    savedPing: 'Saved settings',
    draftKept: 'Your draft is below. Saving will replace these settings.',
    unverified: n => n + ' eligible with unverified quota',
    scheduleHelp: 'Slots are 5 hours apart. The Gateway skips active windows. Schedule each account in one app to avoid duplicate pings from 9Router.',
    resumePings: 'Resume auto-ping',
    pausePings: 'Pause all auto-pings',
    moreActions: 'Details',
    reconnectPrimary: 'Reconnect in Settings → Providers → Accounts.',
    quota401Hint: 'Paused after HTTP 401. Automatic quota checks back off for 30 minutes; sign in again or use Check Quota to recheck early.',
    pingModel: 'Model for this account',
    autoChange: (saved, next) => 'Saved model: ' + saved + '. Saving will switch to ' + next + '.',
    checkingModels: 'Checking available models…',
    unavailableModel: 'This model is unavailable. Choose another model or Auto.',
    modelChanged: 'The model list changed. Refresh it before saving.',
    pingChanged: 'Auto-ping settings changed in another window. Reload them before saving.',
    cooldownChanged: 'Account cooldown changed. Check the updated status before clearing.',
    recoveredCooldownNote: 'Quota has recovered. Hermes is still holding a prior cooldown.',
    reloadPing: 'Reload settings',
    lastPing: 'Last attempt',
    checkNext: 'Next check',
    pingToday: n => `Attempts today · ${n}`,
    ping: {
      off: 'Off', reset: 'After reset', schedule: 'Scheduled', scheduled: 'Waiting for slot', paused: 'Paused for all accounts', baseline: 'Waiting for a second reading', checking: 'Checking the new window',
      interval: 'Waiting for the next window', quota: 'Missing fresh 5-hour or weekly quota', weekly: 'Waiting for weekly quota',
      active: 'Window already active', parked: 'Account off', cooldown: 'Cooling down', restricted: 'Model restricted',
      login: 'Sign-in in progress', borrowed: 'Open the profile that owns this pool', reconnect: 'Reconnect this account',
      preparation_failed: 'Account check failed. Will retry automatically.',
      endpoint: 'Requires the official Codex endpoint', reset_pending: 'Reset pending', catalog: 'Could not verify models for this account.',
      attempt: 'Attempt recorded', answered: 'Model replied', confirmed: 'New window confirmed', unknown: 'Unconfirmed', failed: 'Request failed', limited: 'Rate limited'
    },
    pingError: {
      cooldown: wall => (wall ? `This account is cooling down until ${wall}. Close this dialog and use Reset Cooldown on the card, or wait until the cooldown ends.` : 'This account is cooling down. Close this dialog and use Reset Cooldown on the card, or wait until the cooldown ends.'),
      reconnect: 'This account needs sign-in again. Close this dialog and click Re-auth on the card.',
      parked: 'This account is turned off. Turn it back on from the card before enabling Auto-ping.',
      endpoint: 'Auto-ping requires the official Codex endpoint for this account.',
      borrowed: 'This account belongs to another profile pool. Open the profile that owns it.',
      login: 'A sign-in is currently in progress. Finish or cancel sign-in, then retry.',
      reset_pending: 'A Reset credit is awaiting verification. Refresh quota, then retry.',
      restricted: 'This model is restricted on this account. Choose another model or Auto.',
      catalog_auth: 'OpenAI rejected model verification for this account. Close this dialog and re-authenticate the account.',
      catalog_rate_limited: 'Model verification was rate limited by OpenAI. Wait a moment and retry.',
      catalog_unreachable: 'Could not reach OpenAI to verify models. Check your connection and retry.',
      catalog: 'No verifiable models were returned for this account. Retry or check account access.',
      mode: 'Choose Off, After reset, or Scheduled before saving.',
      consent: 'Confirm Auto-ping settings before saving.',
      conflict: 'Auto-ping settings changed elsewhere. Reload them before saving.',
      rateLimited: 'Too many requests. Wait a moment and retry.',
      server: 'Could not complete the request. Check your connection and retry.'
    },
    resetCooldownBtn: 'Reset Cooldown',
    resetCooldownTitle: label => (label ? `Reset Cooldown for "${label}"?` : 'Reset Cooldown?'),
    resetCooldownDesc: {
      legacy_runtime: 'Hermes is holding an older runtime cooldown with no remaining failure detail. Clearing this only lifts the Hermes runtime pause, does not spend a banked Reset credit, and keeps any model-specific restrictions intact.',
      billing: 'This account was paused for a billing or credit limit error. If the issue persists, new requests may pause again. Clearing this only lifts the Hermes runtime pause, does not spend a banked Reset credit, and keeps any model-specific restrictions intact.',
      auth: 'This account was paused after an authorization error (HTTP 401 or 403). If sign-in has not been refreshed, new requests may fail again. Clearing this only lifts the Hermes runtime pause, does not spend a banked Reset credit, and keeps any model-specific restrictions intact.',
      rate_limit: 'This account was paused after a runtime rate limit or HTTP 429 cooldown. Clearing this only lifts the Hermes runtime pause, does not spend a banked Reset credit, and keeps any model-specific restrictions intact.',
      runtime: 'This account is in a temporary Hermes runtime cooldown. Clearing this only lifts the Hermes runtime pause, does not spend a banked Reset credit, and keeps any model-specific restrictions intact.'
    },
    reauthBtn: 'Re-auth',
    checkQuotaBtn: 'Check Quota',
    renameBtn: 'Rename',
    removeBtn: 'Remove',
    sessionWindowLabel: '5h Session Window',
    weeklyWindowLabel: '7d Weekly Window',
    notFetchedYet: 'Not fetched yet',
    pausedUntilWeekly: 'Paused until 7d reset',
    notReported: 'Not reported by OpenAI',
    notApplicable: 'No separate window',
    sessionShort: '5 hours',
    weeklyShort: 'Week',
    quotaLeft: left => left + '% left',
    resetIn: rel => 'Resets ' + rel,
    usedLabel: used => used + '% used',
    exactResetTip: wall => `Exact local reset time: ${wall}`,
    lastPoolNote: msg => `Last pool note: ${msg}`,
    quotaNote: msg => `Quota note: ${msg}`,
    quotaErrors: {},
    signInCancelled: 'Sign-in was cancelled. Start again to connect this account.',
    chatBannerUsingPool: model => `Main Chat is active on Shared Codex Pool (openai-codex)${model ? ` · ${model}` : ''}`,
    chatBannerUsingSeat: (seat, label, model) => `Main Chat is pinned to ${label ? `${label} (${seat})` : seat}${model ? ` · ${model}` : ''}`,
    chatBannerPausedSeat: seat => `Main Chat is pinned to "${seat}", which is currently at 0% quota or paused. Switch to the shared pool below to keep chatting.`,
    chatBannerOtherProvider: (prov, model) => `Main Chat is currently routed to "${prov}"${model ? ` (${model})` : ''}, not this Codex pool.`,
    chatTargetPoolOption: 'Shared Pool (openai-codex)',
    chatTargetSeatOption: (label, seat) => `Pin: ${label} (${seat})`,
    useForChatBtn: 'Use for Main Chat',
    applyChatModelBtn: 'Apply',
    switchingBtn: 'Switching...',
    switchedChatToast: (prov, model) => `Main Chat switched to ${prov} / ${model}.`,
    strategyTitle: 'Pool Selection Strategy',
    strategyDesc: 'Fill First skips unavailable accounts and uses the first eligible slot for new chats and the next Messaging Gateway turn; already-open Desktop/TUI tabs may stay on their current account until rebuilt or rotated by Hermes. Balance changes priority.',
    strategyLabels: {
      fill_first: 'Fill First (Prompt Cache optimal)',
      least_used: 'Least Used (lowest requests)',
      round_robin: 'Round Robin (rotate per turn)',
      random: 'Random'
    },
    virtualTitle: 'Expose Per-Account Virtual Model Providers',
    virtualDesc: 'Registers each healthy, non-exhausted account as its own provider (e.g. codex-work, codex-personal) for Models, True-MoA, and Subagent Delegation.',
    virtualHintActive: list => `Active providers: ${list}`,
    virtualHintEmpty: 'No healthy accounts with remaining quota to expose right now',
    virtualHintOff: 'Disabled - only shared openai-codex pool is listed',
    autoPromoteTitle: 'Auto-Promote Least-Used Account on New Session',
    autoPromoteDesc: 'Before a new chat session sends its first message, promotes the healthy account with the most remaining 7d/5h quota to #1 without switching mid-conversation.',
    refreshIntervalTitle: 'Quota Cache Refresh Interval',
    refreshIntervalDesc: 'Check quota on session open, during Codex runs, after turns and in Desktop. Polls every 1 minute during active Codex traffic when a reserve floor is enabled (30 seconds near the floor), and 1 minute near an enabled floor or window reset.',
    intervalLabel: mins => (mins === 5 ? '5 minutes (Default)' : `${mins} minute${mins === 1 ? '' : 's'}`),
    reserve5hTitle: 'Keep minimum 5h quota remaining',
    reserve5hDesc: 'Automatically skip an account when remaining 5h quota reaches or drops below this percentage.',
    reserve7dTitle: 'Keep minimum 7d quota remaining',
    reserve7dDesc: 'Automatically skip an account when remaining 7d quota reaches or drops below this percentage.',
    reserveInputLabel: title => `${title} (%)`,
    reserveSaveBtn: 'Save %',
    reserveFloorHint: pct => `Reserve floor <=${pct}%`,
    reserveInvalidPct: 'Enter a whole number between 1 and 99.',
    reserveCaveat: 'Usage is checked on each refresh cycle (quota_refresh_minutes), during Codex runs, on session open and after turns, tightening to 1 minute during active Codex traffic when a reserve floor is enabled (30 seconds near the floor). An already-running single turn with multiple tool calls keeps its current account until the turn ends or hits HTTP 429, while new turns, chats and subagents skip reserved accounts. If every pooled account is off or reserved, Hermes can fall back to the single primary login.',
    languageTitle: 'Plugin Interface Language',
    languageDesc: 'Choose Vietnamese or English for this Codex Multi-Account management page and dialogs.',
    languageChoices: {
      auto: 'Auto (Follow system / Hermes)',
      vi: 'Tiếng Việt',
      en: 'English'
    },
    refreshedToast: 'Refreshed ChatGPT 5h / 7d usage windows.',
    refreshMixed: (updated, pending) => 'Updated: ' + updated + ' · Still checking: ' + pending,
    addModalTitle: 'Add ChatGPT / Codex Account',
    reauthModalTitle: label => `Re-authenticate "${label}"`,
    addModalDesc: 'Adds an independent OAuth credential directly into Hermes credential_pool["openai-codex"] without overwriting existing accounts.',
    reauthModalDesc: 'Sign in again to refresh this pooled account without affecting your other connected ChatGPT accounts.',
    browserTipLead: 'Multi-account browser tip: ',
    browserTipBody1: 'Your default browser is likely still signed into Account #1. Copy the verification link and open it in an ',
    browserTipHighlight: 'Incognito / Private window',
    browserTipBody2: ' (or another browser profile) so you sign into your second ChatGPT subscription.',
    reauthTipLead: 'Same-account check: ',
    reauthTipBody: 'Sign in with the same ChatGPT account and workspace for this slot. If your browser is signed into a different account, open the link in an Incognito / Private window.',
    labelInputTitle: 'Account label (optional)',
    labelInputPlaceholder: 'e.g. Work Pro, Personal Plus',
    methodTitle: 'Sign-in method',
    methodDevice: 'Device Code (Recommended - easy to paste in Incognito)',
    methodBrowser: 'Browser PKCE (localhost:1455 callback)',
    methodJson: 'JSON File / Paste JSON (Single or Bulk Import)',
    jsonTipLead: 'Single-use token warning: ',
    jsonTipBody: 'OpenAI Codex rotates and invalidates each refresh token after one use. If importing accounts copied from 9Router or another client, disable those accounts in the other app afterwards so token refreshes do not collide.',
    chooseJsonFilesBtn: 'Choose JSON File(s)...',
    clearFilesBtn: 'Clear',
    selectedFilesSummary: (names, count) => `Selected ${count} file(s): ${names}`,
    jsonPasteLabel: 'Or paste JSON directly',
    jsonPastePlaceholder: '{"accounts": [{"access_token": "...", "refresh_token": "..."}]}',
    importJsonBtn: 'Import JSON',
    importingBtn: 'Importing...',
    jsonEmptyErr: 'Select at least one JSON file or paste JSON content.',
    jsonParseErr: name => `Invalid JSON in "${name}".`,
    jsonDoneBtn: 'Done',
    jsonOutcomeAdded: 'Added',
    jsonOutcomeReauth: 'Updated',
    jsonOutcomeExists: 'Already in pool',
    jsonOutcomeError: 'Error',
    callbackErrors: {
      address_in_use: port => `Port ${port} is already in use. Close the other sign-in window and retry.`,
      access_denied: port => `The operating system denied access to port ${port}. Check whether the port is reserved.`,
      unavailable: port => `Could not open port ${port} for browser sign-in. Retry or choose another method.`
    },
    callbackCode: code => `OS error ${code}`,
    useDeviceCode: 'Use Device Code',
    deviceStep1: '1. Copy this one-time code and open the OpenAI verification page (ideally in an Incognito window):',
    copyCodeBtn: 'Copy code',
    openDeviceBtn: 'Open OpenAI Device Page',
    copyIncognitoUrlBtn: 'Copy URL for Incognito',
    waitingVerify: 'Waiting for OpenAI verification... this dialog closes automatically once approved.',
    openAuthLinkBtn: 'Open Authorization Link',
    copyIncognitoLinkBtn: 'Copy sign-in link',
    listeningCallback: 'Waiting for the browser to return…',
    manualCallback: 'Paste the callback URL (optional)',
    remoteHint: 'On another device, copy the full localhost URL after signing in, even if the page fails to load. Paste it here within 5 minutes.',
    confirmCallback: 'Confirm',
    callbackInvalid: 'Paste the full localhost URL for this sign-in.',
    callbackClosed: 'This sign-in has ended or already received a response.',
    callbackRetry: 'Could not submit the URL. Check the connection and try again.',
    callbackProcessing: 'Checking the sign-in…',
    duplicateBadge: 'Duplicate',
    duplicateTitle: 'Same ChatGPT account detected',
    tryAnotherBtn: 'Try Again with Another Account',
    cancelBtn: 'Cancel',
    signInSaved: 'Sign-in completed and the account was saved.',
    cancelFailed: 'Could not confirm cancellation. Check sign-in status and retry.',
    startingBtn: 'Starting...',
    startReauthBtn: 'Start Re-auth',
    startSigninBtn: 'Start Sign-In',
    renameTitle: 'Rename Account',
    renameDesc: 'Changes the display name. Existing pins keep their provider ID.',
    renamePlaceholder: 'Account label',
    emptyLabelErr: 'Label cannot be empty.',
    savingBtn: 'Saving...',
    saveBtn: 'Save',
    redeemTitle: label => (label ? `Redeem Banked Reset for "${label}"?` : 'Redeem Banked Reset?'),
    redeemDesc: n => `Spends 1 banked OpenAI reset credit (${n} available on this account) to restore both 5h Session and 7d Weekly limits back to 100%.`,
    redeemEarlyWarn: 'This account is not at 0% remaining yet. Redeeming early spends a full reset credit while allowance still remains.',
    redeemForceLabel: 'Force redeem before 0% exhaustion',
    redeemForceDesc: 'Allow spending 1 banked credit even though quota is not fully used.',
    redeemingBtn: 'Redeeming...',
    redeemConfirmBtn: 'Redeem 1 Reset Credit',
    removeTitle: label => (label ? `Remove "${label}" from Codex Pool?` : 'Remove Account?'),
    removeDesc: 'Removing this account retires its provider ID. Add it again as a new seat and choose it explicitly to pin it.',
    removeConfirmBtn: 'Remove Account',
  },
  vi: {
    pageTitle: 'Dàn Tài Khoản ChatGPT / Codex',
    pageSubtitle: 'Quản lý tài khoản ChatGPT, hạn mức và thứ tự ưu tiên.',
    readyBadge: (ok, total) => `${ok}/${total} khả dụng`,
    quotaReservedBadge: n => `${n} giữ hạn mức`,
    quotaZeroBadge: n => `${n} hết hạn mức`,
    cooldownBadge: n => `${n} đang nghỉ`,
    parkedBadge: n => `${n} đã tắt`,
    reauthBadge: n => `${n} cần đăng nhập lại`,
    checkingBtn: 'Đang kiểm tra...',
    refreshAllBtn: 'Làm mới hạn mức',
    balanceBtn: 'Cân bằng',
    addAccountBtn: '+ Thêm tài khoản ChatGPT',
    emptyTitle: 'Chưa có tài khoản ChatGPT / Codex nào trong Pool',
    emptyDesc: 'Bấm "+ Thêm tài khoản ChatGPT" ở góc trên để kết nối tài khoản đầu tiên hoặc tài khoản thứ hai.',
    errorTitle: 'Không tải được trạng thái Codex Multi-Account',
    errorDesc: 'Hãy kiểm tra plugin Python codex-multi-account đã bật và dịch vụ nền Hermes đang chạy.',
    retryBtn: 'Thử lại',
    stateUnavailable: 'Không đọc được state.json. Kiểm tra quyền đọc và nội dung JSON rồi thử lại.',
    loginLost: 'Mất kết nối khi đăng nhập. Hãy thử lại.',
    signInFailed: 'Đăng nhập thất bại. Hãy kiểm tra tài khoản rồi thử lại.',
    browserExpired: 'Phiên đăng nhập trình duyệt đã hết hạn sau 5 phút. Hãy bắt đầu đăng nhập lại.',
    deviceExpired: 'Mã xác nhận thiết bị đã hết hạn sau 15 phút. Hãy bắt đầu đăng nhập lại.',
    startFailed: 'Chưa thể bắt đầu đăng nhập. Hãy thử lại hoặc đổi phương thức.',
    importFailed: 'Chưa nhập được tài khoản. Hãy kiểm tra JSON và tài khoản đã chọn.',
    importEntry: n => `Mục ${n}`,
    importSummary: r => `Đã thêm ${r.added} · đăng nhập lại ${r.reauthenticated} · trùng ${r.already_exists} · lỗi ${r.failed} · bỏ qua ${r.skipped}`,
    browserPending: 'Mở liên kết tại đây hoặc sao chép sang máy khác.',
    duplicateHint: 'Hãy chọn tài khoản hoặc không gian làm việc khác.',
    renameFailed: 'Chưa lưu được tên. Hãy làm mới danh sách rồi thử lại.',
    resetFailed: 'Chưa xác nhận được vé Reset. Hãy làm mới hạn mức trước khi thử lại.',
    resetSuccess: 'Đã dùng vé Reset.',
    actionFailed: 'Thao tác thất bại. Hãy làm mới danh sách tài khoản rồi thử lại.',
    accountGone: 'Tài khoản này đã bị gỡ. Hãy kiểm tra lại danh sách tài khoản.',
    orderChanged: 'Thứ tự đã thay đổi. Kiểm tra danh sách mới trước khi di chuyển tài khoản.',
    parkChanged: 'Trạng thái tài khoản đã đổi. Kiểm tra lại cảnh báo trước khi tắt.',
    selectionChanged: 'Tài khoản hoặc model vừa chọn đã ngừng khả dụng. Hãy chọn lại.',
    switchFailed: 'Chưa chuyển được cuộc trò chuyện. Hãy kiểm tra tài khoản và model.',
    switchDone: 'Chat mặc định đã chuyển sang Codex Pool.',
    quotaFailed: 'Chưa cập nhật được hạn mức. Hãy kiểm tra kết nối rồi thử lại.',
    refreshBusy: 'Đang có lượt kiểm tra hạn mức.',
    refreshSkipped: 'Chưa có hạn mức nào cần cập nhật hoặc đủ điều kiện để kiểm tra.',
    balanceFailed: 'Chưa thể cân bằng. Hãy kiểm tra lại hạn mức các tài khoản.',
    balanceDone: 'Đã cập nhật tài khoản ưu tiên.',
    historyFailed: 'Đã đổi thứ tự ưu tiên nhưng chưa lưu được lịch sử.',
    incomparable: 'Giữ thứ tự vì các tài khoản thiếu dữ liệu cùng cửa sổ hạn mức để so sánh.',
    balanceSame: 'Thứ tự ưu tiên đã phù hợp.',
    paletteManage: 'Quản lý tài khoản và hạn mức ChatGPT',
    paletteSwitch: 'Dùng Codex Pool cho chat mặc định',
    paletteBalance: 'Ưu tiên tài khoản ít sử dụng nhất',
    paletteRefresh: 'Làm mới tất cả hạn mức',
    next: 'Kế tiếp',
    fallback: slot => `Kế tiếp #${slot}`,
    quotaWindowShort: { '5h': '5 giờ', '7d': 'Tuần' },
    unknown: 'Chưa rõ hạn mức',
    uncertain: 'Hạn mức chờ xác minh',
    restricted: 'Model bị giới hạn',
    entitlement: 'Gói chưa hỗ trợ',
    clearModel: 'Gỡ giới hạn riêng của model này',
    history: 'Lịch sử hạn mức và ưu tiên',
    historyEmpty: 'Chưa có thay đổi.',
    events: {
      preferred: 'Ưu tiên tiếp theo', ok: 'Có thể dùng lại', quota_reserved: 'Chạm ngưỡng giữ lại', quota_exhausted: 'Hết hạn mức',
      arrow: 'Đổi vị trí bằng mũi tên', move: 'Đổi vị trí', promote: 'Đẩy lên #1', balance: 'Cân bằng theo hạn mức', backup: 'Ưu tiên tiếp theo · dự phòng',
      exhausted: 'Hermes tạm ngưng', parked: 'Đã tắt', dead: 'Cần đăng nhập lại',
      reset: 'Đã dùng vé Reset', auto_reset: 'Đã tự dùng vé Reset', reset_unknown: 'Đang xác minh vé Reset'
    },
    diagnostics: 'Chẩn đoán plugin',
    restart: 'Các bản plugin đang lệch nhau. Hãy khởi động lại Hermes Gateway rồi mở lại Desktop.',
    sources: { hermes: 'Danh sách từ Hermes', seat: 'Danh sách từ tài khoản', local: 'Danh sách cục bộ' },
    lastChecked: 'Lần kiểm tra hạn mức gần nhất',
    defaultProvider: 'Nhà cung cấp mặc định',
    focusedModel: 'Model đang chọn',
    selection: model => `Ưu tiên trong Pool cho ${model}`,
    resetDone: 'Đã dùng vé Reset. Đang kiểm tra hạn mức mới.',
    resetPending: 'Đang xác minh vé Reset. Hãy làm mới hạn mức trước khi dùng tiếp.',
    resetOwner: slot => 'Đang chờ xác minh vé Reset của tài khoản #' + slot + '.',
    resetParked: 'Bật lại tài khoản này khi sẵn sàng rồi làm mới hạn mức.',
    resetReconnect: 'Đăng nhập lại tài khoản này rồi làm mới hạn mức.',
    resetRefresh: 'Làm mới hạn mức của tài khoản này trước khi dùng vé tiếp.',
    autoReset: 'Tự động dùng một vé Reset',
    autoResetDesc: 'Chỉ dùng vé khi yêu cầu qua Codex Pool mặc định gặp lỗi 429 và tất cả tài khoản đều đã xác nhận hết hạn mức. Trường hợp khác cần bạn xác nhận.',
    reviewOrder: 'Fill First áp dụng cho phiên chat Codex dùng chung mới và từ lượt chat kế tiếp trên Messaging Gateway. Tab chat Desktop hoặc TUI đang mở có thể giữ tài khoản hiện tại đến khi phiên được tạo lại hoặc Hermes xoay vòng.',
    partial: count => `Chưa cập nhật được ${count} tài khoản. Đang hiển thị số liệu gần nhất.`,
    expected: (slot, label) => 'Ưu tiên nhóm #' + slot + ' · ' + label,
    pinnedChat: slot => 'Chat chính ghim #' + slot,
    pinUnavailable: 'Tài khoản đã ghim hiện chưa dùng được.',
    externalChat: provider => 'Chat chính dùng ' + provider + '. Hạn mức hiển thị thuộc nhóm Codex.',
    resetTime: when => `Hồi lúc ${when}`,
    emptyQuota: 'Chưa có tài khoản phù hợp',
    clearLimit: 'Gỡ giới hạn',
    resetSuggestion: slot => `Cả Pool đã hết hạn mức. Tài khoản #${slot} có vé Reset.`,
    standby: 'Dự phòng',
    quotaReserved: detail => (detail ? `Giữ hạn mức (${detail})` : 'Đang giữ hạn mức'),
    quotaZero: detail => (detail ? `Hết hạn mức (${detail})` : 'Hết hạn mức'),
    parkedSlot: n => 'giữ vị trí #' + n,
    reauthRequired: 'Cần đăng nhập lại',
    cooldown: wait => (wait ? `Tạm nghỉ (${wait})` : 'Tạm nghỉ'),
    primarySlot: 'Khe gốc',
    primarySlotTip: 'Đồng bộ từ Cài đặt → Nhà cung cấp → Tài khoản. Có thể đổi tên, đổi thứ tự hoặc tắt ngay tại đây.',
    pendingTag: 'Chờ xác minh',
    activeReserveLabel: 'Giữ lại',
    reserveHeadroomAbove: n => `Cách ngưỡng ${n}%`,
    reserveHeadroomAt: 'Đúng ngưỡng giữ lại',
    reserveHeadroomBelow: n => `Dưới ngưỡng ${n}%`,
    staleQuotaLabel: 'Hạn mức cũ (chưa xác minh)',
    pingState: { active: 'Đang bật', stopped: 'Tạm dừng', off: 'Tắt' },
    seatActiveTip: 'Có thể chọn làm nhà cung cấp độc lập trong Models, True-MoA và Subagent.',
    seatReservedTip: 'Ghế riêng tự động tạm ẩn khi tài khoản chạm ngưỡng giữ hạn mức.',
    seatPausedTip: 'Ghế riêng tự động tạm ẩn khi tài khoản cạn 0% để True-MoA và bảng chọn Model không đâm vào lỗi 429.',
    turnsServed: n => `${n} lượt đã chạy`,
    resetsBanked: n => `Có ${n} vé Reset`,
    quotaChecked: rel => `Cập nhật ${rel}`,
    useNextBtn: 'Đẩy lên #1',
    moveUpTip: slot => `Đẩy lên vị trí #${slot}`,
    moveDownTip: slot => `Hạ xuống vị trí #${slot}`,
    redeemBtn: n => `Dùng vé Reset (${n})`,
    enableAccount: label => 'Bật tài khoản ' + label,
    turnOff: 'Tắt tài khoản',
    turnOffTitle: label => 'Tắt ' + label + '?',
    turnOffPin: 'Chat chính đang ghim tài khoản này. Ghế ghim sẽ tạm dừng đến khi bạn bật lại.',
    turnOffLast: 'Đây là tài khoản khả dụng cuối cùng cho model đang chọn. Yêu cầu mới sẽ phải chờ.',
    resetPaused: 'Tự động dùng vé Reset tạm dừng khi có tài khoản đang tắt.',
    poolCounts: (total, enabled, ready) => `${total} đã lưu · ${enabled} bật · ${ready} khả dụng cho model đang chọn`,
    pingHelp: 'Gateway kiểm tra hai lần trước khi ping, tối đa một lượt mỗi 5 giờ. Tránh bật trùng trên 9Router.',
    pingCost: 'Mỗi lượt ping gửi một yêu cầu thật và có thể dùng hạn mức.',
    pingMode: 'Chế độ',
    startTime: 'Giờ đầu tiên',
    slotCount: 'Số mốc mỗi ngày',
    timeZone: 'Múi giờ',
    catchUp: 'Cho phép bù mốc gần nhất trong vòng 30 phút',
    upcoming: 'Các giờ đã đặt',
    earliestPing: 'Sớm nhất có thể ping',
    previewInterval: 'Mỗi lượt cách nhau ít nhất 5 giờ.',
    previewSkipped: 'Lần kiểm tra trước đã bỏ qua một mốc.',
    previewCurrent: 'Vẫn còn trong thời gian cho phép của mốc hiện tại.',
    poolMaximum: n => `Tối đa ${n} lượt thử mỗi ngày cho cả pool`,
    scheduleError: 'Kiểm tra lại giờ và múi giờ.',
    previewFailed: 'Chưa tải được lịch xem trước. Nội dung vừa nhập vẫn được giữ.',
    savedPing: 'Cấu hình đã lưu',
    draftKept: 'Bản nháp của bạn ở bên dưới. Bấm Lưu để thay thế cấu hình này.',
    unverified: n => n + ' tài khoản khả dụng chưa xác minh hạn mức',
    scheduleHelp: 'Các mốc cách nhau 5 giờ. Gateway bỏ qua cửa sổ đang hoạt động. Chỉ đặt lịch ở một ứng dụng để tránh ping trùng với 9Router.',
    resumePings: 'Tiếp tục Auto-ping',
    pausePings: 'Dừng toàn bộ Auto-ping',
    moreActions: 'Chi tiết',
    reconnectPrimary: 'Kết nối lại trong Cài đặt → Nhà cung cấp → Tài khoản.',
    quota401Hint: 'Tài khoản tạm dừng sau lỗi HTTP 401. Tự động kiểm tra hạn mức giãn cách 30 phút; hãy đăng nhập lại hoặc bấm Kiểm tra hạn mức để kiểm tra sớm.',
    pingModel: 'Model cho tài khoản này',
    autoChange: (saved, next) => 'Đang dùng ' + saved + '. Khi lưu sẽ chuyển sang ' + next + '.',
    checkingModels: 'Đang kiểm tra model…',
    unavailableModel: 'Model này chưa khả dụng. Hãy chọn model khác hoặc Auto.',
    modelChanged: 'Danh sách model đã thay đổi. Hãy tải lại trước khi lưu.',
    pingChanged: 'Cấu hình Auto-ping đã thay đổi ở nơi khác. Hãy tải lại trước khi lưu.',
    cooldownChanged: 'Trạng thái tạm nghỉ của tài khoản đã thay đổi. Hãy kiểm tra trạng thái mới trước khi xóa.',
    recoveredCooldownNote: 'Hạn mức đã hồi. Hermes vẫn đang giữ thời gian nghỉ cũ.',
    reloadPing: 'Tải lại cấu hình',
    lastPing: 'Lần thử cuối',
    checkNext: 'Kiểm tra tiếp',
    pingToday: n => `Hôm nay · ${n} lượt`,
    ping: {
      off: 'Tắt', reset: 'Sau khi hồi', schedule: 'Theo lịch', scheduled: 'Chờ đến giờ', paused: 'Đã dừng toàn pool', baseline: 'Chờ mẫu thứ hai', checking: 'Đang kiểm tra cửa sổ mới',
      interval: 'Chờ cửa sổ tiếp theo', quota: 'Thiếu số liệu mới của 5 giờ hoặc tuần', weekly: 'Chờ hạn mức tuần',
      active: 'Cửa sổ đang hoạt động', parked: 'Tài khoản đang tắt', cooldown: 'Đang chờ hồi', restricted: 'Model bị giới hạn',
      login: 'Đang đăng nhập', borrowed: 'Mở hồ sơ sở hữu pool', reconnect: 'Đăng nhập lại tài khoản',
      preparation_failed: 'Kiểm tra tài khoản thất bại. Gateway sẽ tự thử lại.',
      endpoint: 'Cần kết nối trực tiếp với Codex', reset_pending: 'Chờ xác nhận Reset', catalog: 'Chưa xác minh được model của tài khoản này.',
      attempt: 'Đã ghi nhận lượt thử', answered: 'Model đã trả lời', confirmed: 'Đã xác nhận cửa sổ mới', unknown: 'Chưa xác nhận', failed: 'Yêu cầu thất bại', limited: 'Bị giới hạn lượt gọi'
    },
    pingError: {
      cooldown: wall => (wall ? `Tài khoản này đang tạm nghỉ đến ${wall}. Đóng hộp thoại và bấm Xóa tạm nghỉ trên thẻ tài khoản, hoặc chờ hết thời gian nghỉ.` : 'Tài khoản này đang tạm nghỉ. Đóng hộp thoại và bấm Xóa tạm nghỉ trên thẻ tài khoản, hoặc chờ hết thời gian nghỉ.'),
      reconnect: 'Tài khoản này cần đăng nhập lại. Đóng hộp thoại và bấm Đăng nhập lại trên thẻ tài khoản.',
      parked: 'Tài khoản này đang tắt. Hãy bật lại tài khoản trên thẻ trước khi bật Auto-ping.',
      endpoint: 'Auto-ping chỉ hỗ trợ khi tài khoản dùng điểm cuối Codex chính thức.',
      borrowed: 'Tài khoản này thuộc hồ sơ khác. Hãy mở đúng hồ sơ sở hữu pool để cấu hình.',
      login: 'Đang có phiên đăng nhập chạy dở. Hãy hoàn tất hoặc hủy đăng nhập rồi thử lại.',
      reset_pending: 'Đang chờ xác minh vé Reset. Hãy làm mới hạn mức rồi thử lại.',
      restricted: 'Model đang chọn bị giới hạn trên tài khoản này. Hãy chọn model khác hoặc Auto.',
      catalog_auth: 'OpenAI từ chối xác thực danh sách model cho tài khoản này. Đóng hộp thoại và đăng nhập lại tài khoản.',
      catalog_rate_limited: 'OpenAI đang giới hạn lượt kiểm tra danh sách model. Đợi một lát rồi thử lại.',
      catalog_unreachable: 'Không thể kết nối OpenAI để kiểm tra model. Kiểm tra mạng rồi thử lại.',
      catalog: 'Không có model khả dụng được xác minh cho tài khoản này. Hãy thử lại hoặc kiểm tra quyền tài khoản.',
      mode: 'Hãy chọn Tắt, Sau khi hồi hoặc Theo lịch trước khi lưu.',
      consent: 'Hãy xác nhận cấu hình Auto-ping trước khi lưu.',
      conflict: 'Cấu hình Auto-ping đã thay đổi ở nơi khác. Hãy tải lại trước khi lưu.',
      rateLimited: 'Quá nhiều yêu cầu trong lúc kiểm tra. Đợi một lát rồi thử lại.',
      server: 'Chưa thể hoàn thành yêu cầu. Kiểm tra kết nối rồi thử lại.'
    },
    resetCooldownBtn: 'Xóa tạm nghỉ',
    resetCooldownTitle: label => (label ? `Xóa tạm nghỉ cho "${label}"?` : 'Xóa tạm nghỉ?'),
    resetCooldownDesc: {
      legacy_runtime: 'Hermes đang giữ thời gian tạm nghỉ cũ chưa rõ nguyên nhân chi tiết. Thao tác này chỉ gỡ trạng thái tạm nghỉ của Hermes, không tốn vé Reset và vẫn giữ nguyên các giới hạn riêng theo từng model.',
      billing: 'Tài khoản này từng bị tạm nghỉ do lỗi hạn mức thanh toán hoặc hết credit. Nếu lỗi bên OpenAI chưa được xử lý, lượt gọi mới có thể bị tạm nghỉ lại. Thao tác này chỉ gỡ trạng thái tạm nghỉ của Hermes, không tốn vé Reset và vẫn giữ nguyên các giới hạn riêng theo từng model.',
      auth: 'Tài khoản này từng bị tạm nghỉ do lỗi xác thực (HTTP 401 hoặc 403). Nếu chưa đăng nhập lại, lượt gọi mới có thể tiếp tục lỗi. Thao tác này chỉ gỡ trạng thái tạm nghỉ của Hermes, không tốn vé Reset và vẫn giữ nguyên các giới hạn riêng theo từng model.',
      rate_limit: 'Tài khoản này đang tạm nghỉ sau khi gặp giới hạn lượt gọi (HTTP 429). Thao tác này chỉ gỡ trạng thái tạm nghỉ của Hermes, không tốn vé Reset và vẫn giữ nguyên các giới hạn riêng theo từng model.',
      runtime: 'Tài khoản này đang trong thời gian tạm nghỉ của Hermes. Thao tác này chỉ gỡ trạng thái tạm nghỉ của Hermes, không tốn vé Reset và vẫn giữ nguyên các giới hạn riêng theo từng model.'
    },
    reauthBtn: 'Đăng nhập lại',
    checkQuotaBtn: 'Kiểm tra hạn mức',
    renameBtn: 'Đổi tên',
    removeBtn: 'Gỡ bỏ',
    sessionWindowLabel: 'Hạn mức phiên 5 giờ',
    weeklyWindowLabel: 'Hạn mức tuần 7 ngày',
    notFetchedYet: 'Chưa kiểm tra',
    pausedUntilWeekly: 'Chờ hồi hạn mức tuần',
    notReported: 'OpenAI không trả số liệu',
    notApplicable: 'Không có cửa sổ riêng',
    sessionShort: '5 giờ',
    weeklyShort: 'Tuần',
    quotaLeft: left => 'Còn ' + left + '%',
    resetIn: rel => 'Hồi ' + rel,
    usedLabel: used => 'Đã dùng ' + used + '%',
    exactResetTip: wall => `Giờ mở lại chính xác: ${wall}`,
    lastPoolNote: msg => `Ghi chú Pool: ${msg}`,
    quotaNote: msg => `Ghi chú hạn mức: ${msg}`,
    quotaErrors: {
      'Quota check returned HTTP 401. Sign in again.': 'Máy chủ từ chối kiểm tra hạn mức (HTTP 401). Hãy đăng nhập lại.',
      'Invalid quota record': 'Dữ liệu hạn mức bị lỗi. Hãy làm mới hạn mức của tài khoản này.',
      'Missing access token': 'Thiếu thông tin đăng nhập. Hãy kết nối lại tài khoản.',
      'Usage snapshot unavailable': 'Chưa đọc được hạn mức. Hãy thử lại sau.',
      'Usage identity changed': 'Tài khoản trả về khác với tài khoản đã chọn. Hãy kiểm tra lại đăng nhập.',
      'Usage windows unavailable': 'Chưa có dữ liệu về các khoảng hạn mức.',
      'Waiting for a complete quota update': 'Đang chờ cập nhật đủ các khoảng hạn mức.',
      'Waiting for reset confirmation': 'Đang xác minh hạn mức sau khi dùng vé Reset.'
    },
    signInCancelled: 'Phiên đăng nhập đã bị hủy. Hãy bắt đầu lại để kết nối tài khoản.',
    chatBannerUsingPool: model => `Khung Chat chính đang dùng: Codex Pool tự xoay vòng (openai-codex)${model ? ` · ${model}` : ''}`,
    chatBannerUsingSeat: (seat, label, model) => `Khung Chat chính đang ghim cố định: ${label ? `${label} (${seat})` : seat}${model ? ` · ${model}` : ''}`,
    chatBannerPausedSeat: seat => `Khung Chat chính đang ghim vào "${seat}" hiện đã cạn 0% hoặc tạm dừng. Bấm chuyển sang Codex Pool bên phải để chat tiếp ngay.`,
    chatBannerOtherProvider: (prov, model) => `Khung Chat chính hiện đang trỏ vào "${prov}"${model ? ` (${model})` : ''}, chưa dùng dàn tài khoản Codex này.`,
    chatTargetPoolOption: 'Codex Pool tự xoay vòng (openai-codex)',
    chatTargetSeatOption: (label, seat) => `Ghim riêng: ${label} (${seat})`,
    useForChatBtn: 'Dùng cho Chat ngay',
    applyChatModelBtn: 'Áp dụng',
    switchingBtn: 'Đang chuyển...',
    switchedChatToast: (prov, model) => `Đã chuyển khung Chat chính sang ${prov} / ${model}.`,
    strategyTitle: 'Chế độ xoay vòng tài khoản',
    strategyDesc: 'Fill First bỏ qua tài khoản chưa khả dụng và dùng khe ưu tiên đầu tiên cho phiên mới và từ lượt chat kế tiếp trên Messaging Gateway; tab Desktop/TUI đang mở có thể giữ tài khoản hiện tại đến khi tạo lại hoặc Hermes xoay vòng. Bấm Cân bằng để đổi thứ tự.',
    strategyLabels: {
      fill_first: 'Fill First (Ưu tiên #1, tối ưu bộ nhớ đệm)',
      least_used: 'Least Used (Chọn tài khoản ít lượt gọi nhất)',
      round_robin: 'Round Robin (Chia đều xoay tua từng câu)',
      random: 'Random (Chọn ngẫu nhiên)'
    },
    virtualTitle: 'Tách từng tài khoản thành nhà cung cấp riêng (Ghế ảo)',
    virtualDesc: 'Đăng ký mỗi tài khoản còn hạn mức thành một nhà cung cấp riêng (ví dụ codex-work, codex-personal) để gán song song trong Models, True-MoA và Subagent.',
    virtualHintActive: list => `Đang mở: ${list}`,
    virtualHintEmpty: 'Hiện chưa có tài khoản nào còn hạn mức để tách riêng',
    virtualHintOff: 'Đang tắt - chỉ hiển thị mục chung openai-codex',
    autoPromoteTitle: 'Tự đẩy tài khoản còn nhiều hạn mức nhất lên #1 khi mở cuộc trò chuyện mới',
    autoPromoteDesc: 'Trước tin nhắn đầu tiên của phiên chat mới, tự đưa tài khoản còn dư nhiều hạn mức 7d/5h nhất lên #1 mà không ngắt quãng giữa cuộc trò chuyện đang chạy.',
    refreshIntervalTitle: 'Chu kỳ tự cập nhật hạn mức',
    refreshIntervalDesc: 'Kiểm tra khi mở phiên, trong lúc chạy Codex, sau mỗi lượt chat và trên Desktop. Tự rút về 1 phút trong lúc chạy Codex khi bật ngưỡng giữ lại (30 giây khi gần ngưỡng), và 1 phút khi gần ngưỡng giữ lại hoặc gần giờ hồi.',
    intervalLabel: mins => (mins === 5 ? '5 phút (Mặc định)' : `${mins} phút`),
    reserve5hTitle: 'Giữ lại tối thiểu hạn mức 5 giờ',
    reserve5hDesc: 'Tự động bỏ qua tài khoản khi phần hạn mức 5 giờ còn lại chạm hoặc xuống dưới mức này.',
    reserve7dTitle: 'Giữ lại tối thiểu hạn mức tuần 7 ngày',
    reserve7dDesc: 'Tự động bỏ qua tài khoản khi phần hạn mức tuần 7 ngày còn lại chạm hoặc xuống dưới mức này.',
    reserveInputLabel: title => `${title} (%)`,
    reserveSaveBtn: 'Lưu %',
    reserveFloorHint: pct => `Ngưỡng giữ lại <=${pct}%`,
    reserveInvalidPct: 'Hãy nhập số nguyên từ 1 đến 99.',
    reserveCaveat: 'Hạn mức được kiểm tra theo chu kỳ làm mới (quota_refresh_minutes), trong lúc chạy Codex, khi mở phiên và sau mỗi lượt chat, tự rút về 1 phút trong lúc chạy Codex khi bật ngưỡng giữ lại (30 giây khi gần ngưỡng). Một lượt chat đang chạy dở nhiều bước gọi công cụ vẫn giữ tài khoản hiện tại đến khi kết thúc lượt hoặc gặp HTTP 429, còn lượt mới, phiên mới và subagent sẽ tự bỏ qua tài khoản chạm ngưỡng. Nếu mọi tài khoản trong Pool đều tắt hoặc chạm ngưỡng giữ lại, Hermes có thể quay về tài khoản đăng nhập gốc.',
    languageTitle: 'Ngôn ngữ trang quản lý Plugin',
    languageDesc: 'Chọn Tiếng Việt hoặc Tiếng Anh cho toàn bộ nút bấm, giải thích và hộp thoại trong trang Codex Multi-Account.',
    languageChoices: {
      auto: 'Tự động (Theo hệ thống / Hermes)',
      vi: 'Tiếng Việt',
      en: 'English'
    },
    refreshedToast: 'Đã cập nhật số liệu hạn mức 5 giờ / 7 ngày từ OpenAI.',
    refreshMixed: (updated, pending) => 'Đã cập nhật ' + updated + ' · Đang kiểm tra ' + pending,
    addModalTitle: 'Thêm tài khoản ChatGPT / Codex',
    reauthModalTitle: label => `Đăng nhập lại "${label}"`,
    addModalDesc: 'Thêm tài khoản OAuth độc lập trực tiếp vào kho credential_pool["openai-codex"] mà không ghi đè các tài khoản đang có.',
    reauthModalDesc: 'Đăng nhập lại để làm mới phiên của tài khoản này mà không ảnh hưởng các tài khoản ChatGPT khác.',
    browserTipLead: 'Mẹo tránh đăng nhập trùng nick #1: ',
    browserTipBody1: 'Trình duyệt mặc định thường vẫn đang lưu nick ChatGPT số 1. Hãy bấm sao chép đường dẫn và dán vào ',
    browserTipHighlight: 'Cửa sổ ẩn danh (Incognito / Private)',
    browserTipBody2: ' hoặc hồ sơ trình duyệt khác để đăng nhập đúng nick ChatGPT thứ 2.',
    reauthTipLead: 'Lưu ý đăng nhập đúng tài khoản: ',
    reauthTipBody: 'Hãy đăng nhập đúng tài khoản ChatGPT và không gian làm việc của khe này. Nếu trình duyệt đang đăng nhập tài khoản khác, hãy mở liên kết trong Cửa sổ ẩn danh (Incognito / Private).',
    labelInputTitle: 'Tên gợi nhớ cho tài khoản (không bắt buộc)',
    labelInputPlaceholder: 'Ví dụ: Nick Chính, Công Việc Pro',
    methodTitle: 'Phương thức đăng nhập',
    methodDevice: 'Mã thiết bị - Device Code (Khuyên dùng, dễ dán vào tab ẩn danh)',
    methodBrowser: 'Trình duyệt trực tiếp - Browser PKCE (cổng localhost:1455)',
    methodJson: 'Chọn tệp JSON / Dán JSON (Nhập 1 hoặc nhiều tài khoản)',
    jsonTipLead: 'Lưu ý tránh xung đột token: ',
    jsonTipBody: 'OpenAI Codex hủy refresh_token cũ ngay sau mỗi lần làm mới phiên. Nếu bạn nhập tài khoản trích từ 9Router hoặc app khác, hãy tắt (disable) các tài khoản đó bên app kia sau khi nhập xong để không bị văng đăng nhập.',
    chooseJsonFilesBtn: 'Chọn tệp JSON từ máy...',
    clearFilesBtn: 'Bỏ chọn',
    selectedFilesSummary: (names, count) => `Đã chọn ${count} tệp: ${names}`,
    jsonPasteLabel: 'Hoặc dán nội dung JSON trực tiếp',
    jsonPastePlaceholder: '{"accounts": [{"access_token": "...", "refresh_token": "..."}]}',
    importJsonBtn: 'Nhập từ JSON',
    importingBtn: 'Đang nhập...',
    jsonEmptyErr: 'Hãy chọn ít nhất 1 tệp JSON hoặc dán nội dung JSON.',
    jsonParseErr: name => `Nội dung trong "${name}" không phải JSON hợp lệ.`,
    jsonDoneBtn: 'Xong',
    jsonOutcomeAdded: 'Đã thêm',
    jsonOutcomeReauth: 'Đã cập nhật',
    jsonOutcomeExists: 'Đã có sẵn',
    jsonOutcomeError: 'Lỗi',
    callbackErrors: {
      address_in_use: port => `Cổng ${port} đang được sử dụng. Hãy đóng phiên đăng nhập khác rồi thử lại.`,
      access_denied: port => `Hệ điều hành từ chối mở cổng ${port}. Hãy kiểm tra xem hệ thống có dành riêng cổng này không.`,
      unavailable: port => `Chưa mở được cổng ${port} để đăng nhập qua trình duyệt. Hãy thử lại hoặc chọn cách khác.`
    },
    callbackCode: code => `Mã lỗi hệ thống ${code}`,
    useDeviceCode: 'Dùng mã thiết bị',
    deviceStep1: '1. Sao chép mã 1 lần bên dưới và mở trang xác nhận của OpenAI (nên mở bằng Cửa sổ ẩn danh):',
    copyCodeBtn: 'Chép mã',
    openDeviceBtn: 'Mở trang nhập mã OpenAI',
    copyIncognitoUrlBtn: 'Sao chép liên kết cho tab ẩn danh',
    waitingVerify: 'Đang chờ bạn xác nhận trên OpenAI... hộp thoại sẽ tự đóng ngay khi hoàn tất.',
    openAuthLinkBtn: 'Mở trang xác thực',
    copyIncognitoLinkBtn: 'Sao chép liên kết',
    listeningCallback: 'Đang chờ trình duyệt phản hồi…',
    manualCallback: 'Dán URL callback (tùy chọn)',
    remoteHint: 'Nếu đăng nhập trên máy khác, hãy sao chép toàn bộ URL localhost sau khi đăng nhập, kể cả khi trang báo lỗi kết nối. Dán vào đây trong vòng 5 phút.',
    confirmCallback: 'Xác nhận',
    callbackInvalid: 'Hãy dán đầy đủ URL localhost của đúng phiên đăng nhập này.',
    callbackClosed: 'Phiên đã kết thúc hoặc đã nhận được phản hồi.',
    callbackRetry: 'Chưa gửi được URL. Kiểm tra kết nối rồi thử lại.',
    callbackProcessing: 'Đang xác minh đăng nhập…',
    duplicateBadge: 'Trùng tài khoản',
    duplicateTitle: 'Phát hiện trùng tài khoản ChatGPT đã có',
    tryAnotherBtn: 'Thử lại bằng tài khoản khác',
    cancelBtn: 'Hủy',
    signInSaved: 'Đăng nhập đã hoàn tất và tài khoản đã được lưu.',
    cancelFailed: 'Chưa xác nhận được thao tác hủy. Hãy kiểm tra trạng thái rồi thử lại.',
    startingBtn: 'Đang khởi tạo...',
    startReauthBtn: 'Bắt đầu đăng nhập lại',
    startSigninBtn: 'Bắt đầu đăng nhập',
    renameTitle: 'Đổi tên hiển thị tài khoản',
    renameDesc: 'Đổi tên hiển thị. Các ghế đã ghim vẫn dùng mã nhà cung cấp hiện tại.',
    renamePlaceholder: 'Nhập tên tài khoản',
    emptyLabelErr: 'Tên tài khoản không được để trống.',
    savingBtn: 'Đang lưu...',
    saveBtn: 'Lưu',
    redeemTitle: label => (label ? `Dùng 1 vé Reset hạn mức cho "${label}"?` : 'Dùng vé Reset hạn mức?'),
    redeemDesc: n => `Tiêu 1 vé mở lại hạn mức của OpenAI (tài khoản này đang có ${n} vé) để khôi phục ngay cả thanh 5 giờ và thanh 7 ngày về 100%.`,
    redeemEarlyWarn: 'Tài khoản này chưa cạn hết về 0%. Nếu dùng sớm ngay lúc này bạn vẫn mất trọn 1 vé Reset.',
    redeemForceLabel: 'Vẫn dùng vé Reset dù chưa hết 0%',
    redeemForceDesc: 'Xác nhận tiêu 1 vé dự trữ ngay cả khi tài khoản vẫn còn hạn mức.',
    redeemingBtn: 'Đang kích hoạt...',
    redeemConfirmBtn: 'Xác nhận dùng 1 vé Reset',
    removeTitle: label => (label ? `Gỡ "${label}" khỏi Codex Pool?` : 'Gỡ tài khoản?'),
    removeDesc: 'Khi gỡ tài khoản, mã ghế cũ sẽ ngừng hoạt động. Nếu thêm lại, bạn sẽ nhận ghế mới và có thể ghim lại theo ý muốn.',
    removeConfirmBtn: 'Gỡ tài khoản',
  }
}

function errorText(error, fallback) {
  const detail = error?.message
  return detail && detail !== fallback ? fallback + ' ' + detail : fallback
}

function notifyRefresh(result, copy) {
  const failed = Object.keys(result?.errors || {}).length
  const mixed = result?.updated > 0 && result.in_progress > 0
  if (mixed) host.notify(copy.refreshMixed(result.updated, result.in_progress))
  if (failed) host.notifyError(copy.partial(failed))
  if (failed || mixed) return
  if (result?.updated > 0) host.notify(copy.refreshedToast)
  else host.notify(result?.in_progress ? copy.refreshBusy : copy.refreshSkipped)
}

function balanceMessage(result, copy) {
  if (result?.reason === 'incomparable') return copy.incomparable
  if (result?.history_saved === false) return copy.historyFailed
  return result?.changed ? copy.balanceDone : copy.balanceSame
}

function paletteCopy() {
  const profile = host.state.profile?.get?.() || 'default'
  const state = queryClient.getQueryData([...QUERY_ROOT, profile])
  return MESSAGES[resolveUiLang(state?.settings?.ui_language, 'auto')]
}

function resolveUiLang(settingLang, appLocale) {
  if (settingLang === 'vi' || settingLang === 'en') return settingLang
  const appTag = String(appLocale || '').toLowerCase()
  if (appTag.startsWith('vi')) return 'vi'
  if (typeof navigator !== 'undefined' && String(navigator.language || '').toLowerCase().startsWith('vi')) {
    return 'vi'
  }
  return 'en'
}

function invalidateModelAndReadinessCaches(qc, triggerReadinessCheck = false) {
  qc.invalidateQueries({
    predicate: q => {
      const first = String(q.queryKey?.[0] ?? '').toLowerCase()
      return (
        first.includes('model') ||
        first.includes('moa') ||
        first.includes('provider') ||
        first.includes('config') ||
        first.includes('status') ||
        first.includes('setup')
      )
    }
  })
  if (triggerReadinessCheck && typeof window !== 'undefined') {
    window.dispatchEvent(new Event('focus'))
  }
}

function clampPct(val) {
  if (typeof val !== 'number' || Number.isNaN(val)) return null
  return Math.max(0, Math.min(100, val))
}

function displayPercent(value) {
  if (value > 0 && value < 1) return '<1'
  if (value > 99 && value < 100) return '>99'
  return Math.round(value)
}

function remainingWindows(quota) {
  if (!quota || quota.uncertain) return []
  const session = clampPct(quota.session_used_pct)
  const weekly = clampPct(quota.weekly_used_pct)
  const windows = []
  if (session !== null) windows.push({ label: 'sessionWindowLabel', left: 100 - session })
  if (weekly !== null) windows.push({ label: 'weeklyWindowLabel', left: 100 - weekly })
  return windows
}

function tightestRemainingPct(quota) {
  const windows = remainingWindows(quota)
  return windows.length ? Math.min(...windows.map(window => window.left)) : null
}

const relativeClock = {
  en: new Intl.RelativeTimeFormat('en', { numeric: 'always' }),
  vi: new Intl.RelativeTimeFormat('vi', { numeric: 'always' })
}

function relativeQuotaTime(value, lang) {
  if (!value) return ''
  const delta = (new Date(value).getTime() - Date.now()) / 1000
  if (!Number.isFinite(delta)) return ''
  const seconds = Math.abs(delta)
  const [divisor, unit] = Math.round(seconds / 3600) >= 24 ? [86400, 'day']
    : Math.round(seconds / 60) >= 60 ? [3600, 'hour']
    : Math.round(seconds) >= 60 ? [60, 'minute'] : [1, 'second']
  const count = Math.sign(delta) * Math.round(seconds / divisor)
  return relativeClock[lang].format(count, unit)
}

function formatExactResetWallClock(isoStr, lang) {
  if (!isoStr) return ''
  try {
    const dt = new Date(isoStr)
    if (Number.isNaN(dt.getTime())) return ''
    return new Intl.DateTimeFormat(lang === 'vi' ? 'vi-VN' : 'en-US', {
      weekday: 'short',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit'
    }).format(dt)
  } catch {
    return ''
  }
}

const STOPPED_PING_REASONS = new Set(['paused', 'parked', 'reconnect', 'borrowed', 'endpoint'])
const KNOWN_API_ERROR_CODES = [
  'catalog_rate_limited',
  'catalog_unreachable',
  'selection_changed',
  'cooldown_changed',
  'account_not_found',
  'catalog_changed',
  'reset_pending',
  'catalog_auth',
  'ping_changed',
  'park_changed',
  'order_changed',
  'restricted',
  'reconnect',
  'borrowed',
  'cooldown',
  'endpoint',
  'schedule',
  'consent',
  'catalog',
  'parked',
  'login',
  'mode'
]
const KNOWN_API_ERROR_SET = new Set(KNOWN_API_ERROR_CODES)
const CONTEXT_SENSITIVE_CODES = new Set(['login', 'mode'])
const NETWORK_ERROR_RE = /ECONNREFUSED|ECONNRESET|ETIMEDOUT|EAI_AGAIN|ENOTFOUND|EHOSTUNREACH|ENETUNREACH|socket hang up|timed?\s*out|offline|disconnected|network|failed to fetch|load failed/i

function normalizedAccountLabel(label) {
  return String(label || '').normalize('NFC').trim().toLocaleLowerCase()
}

function duplicateLabelSet(accounts) {
  const counts = new Map()
  for (const acc of accounts) {
    const norm = normalizedAccountLabel(acc.label)
    if (norm) counts.set(norm, (counts.get(norm) || 0) + 1)
  }
  return new Set([...counts.entries()].filter(([, n]) => n >= 2).map(([key]) => key))
}

function accountControlLabel(account, duplicateLabelsOrFlag) {
  if (!account) return ''
  const norm = normalizedAccountLabel(account.label)
  const isDuplicate = typeof duplicateLabelsOrFlag === 'boolean'
    ? duplicateLabelsOrFlag
    : Boolean(norm && duplicateLabelsOrFlag?.has(norm))
  return isDuplicate ? `${account.label} (#${account.index})` : account.label
}

function localizedQuotaErrorText(lastError, copy) {
  if (!lastError) return ''
  return Object.hasOwn(copy.quotaErrors, lastError) ? copy.quotaErrors[lastError] : lastError
}

function pingStateMeta(account, enabled, ping, copy, controlLabel = account.label, lang = 'en') {
  const pingOn = Boolean(ping && ping.mode !== 'off')
  const reason = ping?.reason || ''
  const running = pingOn && enabled && account.status !== 'dead' && !STOPPED_PING_REASONS.has(reason)
  const state = !pingOn ? 'off' : !running ? 'stopped' : 'active'
  const nextWall = ping?.next
    ? formatExactResetWallClock(typeof ping.next === 'number' ? ping.next * 1000 : ping.next, lang)
    : ''
  const title = [
    'Auto-ping · ' + controlLabel,
    copy.ping[ping?.mode || 'off'],
    reason && copy.ping[reason],
    ping?.model,
    nextWall && `${copy.checkNext} ${nextWall}`
  ].filter(Boolean).join(' · ')
  return { pingOn, running, state, word: copy.pingState[state], title }
}

function parseApiError(err) {
  const raw = String(err?.message ?? (typeof err === 'string' ? err : '')).trim()
  const body = raw.replace(/^(?:Error invoking remote method [^:]+:\s*|Error:\s*)+/i, '').trim()
  const explicitStatus = err?.statusCode ?? err?.status
  let status = Number.isInteger(explicitStatus) && explicitStatus > 0 ? explicitStatus : null
  let rest = body
  const statusMatch = body.match(/^(\d{3})(?:\s*:\s*|\s+|$)/)
  if (statusMatch) {
    if (status === null) status = Number(statusMatch[1])
    rest = body.slice(statusMatch[0].length).trim()
  }
  let detail = rest
  const locTokens = []
  const braceIdx = rest.indexOf('{')
  if (braceIdx >= 0) {
    try {
      const parsed = JSON.parse(rest.slice(braceIdx))
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        if (typeof parsed.detail === 'string') {
          detail = parsed.detail.trim()
        } else if (Array.isArray(parsed.detail)) {
          const msgs = []
          for (const item of parsed.detail) {
            if (typeof item === 'string') {
              msgs.push(item)
            } else if (item && typeof item === 'object') {
              if (typeof item.msg === 'string') msgs.push(item.msg)
              if (Array.isArray(item.loc)) {
                for (const part of item.loc) {
                  if (typeof part === 'string') locTokens.push(part.toLowerCase())
                }
              }
            }
          }
          detail = msgs.join('; ').trim()
        } else if (typeof parsed.error === 'string') {
          detail = parsed.error.trim()
        } else if (typeof parsed.code === 'string') {
          detail = parsed.code.trim()
        }
      }
    } catch {
      // Keep raw trailing detail when the payload is not valid JSON.
    }
  }
  const normDetail = detail.toLowerCase()
  let code = ''
  if (KNOWN_API_ERROR_SET.has(normDetail)) {
    code = normDetail
  } else {
    const locMatch = locTokens.find(tok => KNOWN_API_ERROR_SET.has(tok))
    if (locMatch) {
      code = locMatch
    } else {
      const haystack = normDetail || body.toLowerCase()
      for (const candidate of KNOWN_API_ERROR_CODES) {
        if (CONTEXT_SENSITIVE_CODES.has(candidate)) continue
        const pattern = new RegExp(`(?:^|[^a-z0-9_])${candidate}(?:$|[^a-z0-9_])`)
        if (pattern.test(haystack)) {
          code = candidate
          break
        }
      }
      if (!code && /\baccount\s+not\s+found\b/.test(haystack)) {
        code = 'account_not_found'
      }
    }
  }
  const isNetwork = !code && status === null && NETWORK_ERROR_RE.test(body)
  return { status, code, detail, isNetwork }
}

function pingErrorMeta(err, account, copy, lang = 'en') {
  const { status, code, isNetwork } = parseApiError(err)
  const unlockMs = typeof account?.runtime_cooldown_until === 'number' && Number.isFinite(account.runtime_cooldown_until) && account.runtime_cooldown_until > 0
    ? account.runtime_cooldown_until * 1000
    : typeof account?.cooldown_remaining_seconds === 'number' && account.cooldown_remaining_seconds > 0
      ? Date.now() + account.cooldown_remaining_seconds * 1000
      : 0
  const untilWall = unlockMs ? formatExactResetWallClock(unlockMs, lang) : ''
  const primaryNote = account?.is_primary_singleton ? ` ${copy.reconnectPrimary}` : ''

  if (code === 'ping_changed') {
    return { message: copy.pingChanged, canRetry: false, isConflict: true, isCatalogChanged: false }
  }
  if (code === 'catalog_changed') {
    return { message: copy.modelChanged, canRetry: true, isConflict: false, isCatalogChanged: true }
  }
  if (code === 'catalog') {
    return { message: copy.pingError.catalog, canRetry: true, isConflict: false, isCatalogChanged: true }
  }
  if (code === 'cooldown') {
    return { message: copy.pingError.cooldown(untilWall), canRetry: false, isConflict: false, isCatalogChanged: false }
  }
  if (code === 'reconnect' || code === 'catalog_auth') {
    return { message: copy.pingError[code] + primaryNote, canRetry: false, isConflict: false, isCatalogChanged: false }
  }
  if (code === 'parked' || code === 'endpoint' || code === 'borrowed' || code === 'restricted' || code === 'mode' || code === 'consent') {
    return { message: copy.pingError[code], canRetry: false, isConflict: false, isCatalogChanged: false }
  }
  if (code === 'login' || code === 'reset_pending' || code === 'catalog_rate_limited' || code === 'catalog_unreachable') {
    return { message: copy.pingError[code], canRetry: true, isConflict: false, isCatalogChanged: false }
  }
  if (code === 'schedule') {
    return { message: copy.scheduleError, canRetry: false, isConflict: false, isCatalogChanged: false }
  }
  if (code === 'cooldown_changed') {
    return { message: copy.cooldownChanged, canRetry: false, isConflict: false, isCatalogChanged: false }
  }
  if (code === 'account_not_found' || status === 404) {
    return { message: copy.accountGone, canRetry: false, isConflict: false, isCatalogChanged: false }
  }
  if (status === 401 || status === 403) {
    return { message: copy.pingError.catalog_auth + primaryNote, canRetry: false, isConflict: false, isCatalogChanged: false }
  }
  if (status === 409) {
    return { message: copy.pingError.conflict, canRetry: false, isConflict: true, isCatalogChanged: false }
  }
  if (status === 422) {
    return { message: copy.scheduleError, canRetry: false, isConflict: false, isCatalogChanged: false }
  }
  if (status === 429) {
    return { message: copy.pingError.rateLimited, canRetry: true, isConflict: false, isCatalogChanged: false }
  }
  if ((status !== null && status >= 500) || isNetwork) {
    return { message: copy.pingError.server, canRetry: true, isConflict: false, isCatalogChanged: false }
  }
  return { message: copy.pingError.server, canRetry: status === null || status >= 500, isConflict: false, isCatalogChanged: false }
}

function isQuotaHealthyForReset(account, reserve5hPct, reserve7dPct) {
  const q = account?.quota
  if (!q || !q.fetched_at || q.uncertain || q.last_error || q.quota_exhausted || q.quota_reserved) {
    return false
  }
  const validPct = val => typeof val === 'number' && Number.isFinite(val) && val >= 0 && val <= 100
  const hasSession = validPct(q.session_used_pct)
  const hasWeekly = validPct(q.weekly_used_pct)
  if (!hasSession && !hasWeekly) return false
  if (hasSession) {
    const rem5h = 100 - q.session_used_pct
    if (rem5h <= 0) return false
    if (typeof reserve5hPct === 'number' && reserve5hPct >= 1 && reserve5hPct <= 99 && rem5h <= reserve5hPct) return false
  }
  if (hasWeekly) {
    const rem7d = 100 - q.weekly_used_pct
    if (rem7d <= 0) return false
    if (typeof reserve7dPct === 'number' && reserve7dPct >= 1 && reserve7dPct <= 99 && rem7d <= reserve7dPct) return false
  }
  const extras = Array.isArray(q.extra_windows) ? q.extra_windows : []
  if (extras.some(win => typeof win?.used_percent === 'number' && Number.isFinite(win.used_percent) && win.used_percent >= 100)) {
    return false
  }
  return true
}

function resetRuntimeDescription(account, copy) {
  const prov = account?.runtime_cooldown_provenance
  const key = prov === 'billing' || prov === 'auth' || prov === 'rate_limit' || prov === 'runtime' ? prov : 'legacy_runtime'
  return copy.resetCooldownDesc[key]
}

function resolveQuotaTone(remaining, reserveFloorPct, uncertain) {
  const hasReserve = typeof reserveFloorPct === 'number' && reserveFloorPct >= 1 && reserveFloorPct <= 99
  if (uncertain) return { tone: 'uncertain', fillColor: 'var(--ui-text-tertiary)', textColor: 'var(--ui-text-secondary)' }
  if (remaining <= 0 || (!hasReserve && remaining <= LOW_QUOTA_WARN_PCT)) {
    return {
      tone: 'danger',
      fillColor: 'var(--ui-red, #cf2d56)',
      textColor: 'color-mix(in srgb, var(--ui-red, #e4425e) 60%, var(--ui-text-primary))'
    }
  }
  if (hasReserve && remaining <= reserveFloorPct + LOW_QUOTA_WARN_PCT) {
    return {
      tone: 'warn',
      fillColor: 'var(--ui-status-warning, #b45309)',
      textColor: 'color-mix(in srgb, var(--ui-status-warning, #b45309) 55%, var(--ui-text-primary))'
    }
  }
  return { tone: 'ok', fillColor: 'var(--ui-green)', textColor: 'var(--ui-text-primary)' }
}

function reserveHeadroomText(remaining, reserveFloorPct, copy) {
  if (typeof reserveFloorPct !== 'number' || reserveFloorPct < 1 || reserveFloorPct > 99 || remaining === null) return ''
  const diff = remaining - reserveFloorPct
  if (diff > 0) return copy.reserveHeadroomAbove(displayPercent(diff))
  if (diff === 0) return copy.reserveHeadroomAt
  return copy.reserveHeadroomBelow(displayPercent(Math.abs(diff)))
}

function statusMeta(account, nextSlot, copy, lang) {
  const seconds = account.cooldown_remaining_seconds
  const wait = seconds > 0 ? relativeQuotaTime(Date.now() + seconds * 1000, lang) : ''
  if (account.status === 'ok') {
    if (account.model_blocked) return { tone: 'warn', badge: 'warn', text: copy.restricted }
    if (account.index === nextSlot) {
      return { tone: 'good', badge: 'success', text: nextSlot === 1 ? copy.next : copy.fallback(nextSlot) }
    }
    return { tone: 'muted', badge: 'muted', text: copy.standby }
  }
  if (account.status === 'quota_reserved') {
    const win = { '5h': copy.sessionShort, '7d': copy.weeklyShort }[account.status_detail] || ''
    const floor = typeof account.quota?.reserved_floor_pct === 'number' ? `<=${account.quota.reserved_floor_pct}%` : ''
    const detail = [win, floor].filter(Boolean).join(' · ')
    return {
      tone: 'warn',
      badge: 'warn',
      text: copy.quotaReserved(detail)
    }
  }
  if (account.status === 'quota_exhausted') {
    const win = copy.quotaWindowShort?.[account.status_detail] || ''
    return {
      tone: 'warn',
      badge: 'warn',
      text: copy.quotaZero(win)
    }
  }
  if (account.status === 'parked') {
    return { tone: 'muted', badge: 'muted', text: copy.events.parked + ' · ' + copy.parkedSlot(account.index) }
  }
  if (account.status === 'dead') {
    return { tone: 'bad', badge: 'destructive', text: copy.reauthRequired }
  }
  return {
    tone: 'warn',
    badge: 'warn',
    text: copy.cooldown(wait)
  }
}

function QuotaBar({ label, shortLabel, applicable, usedPct, resetIso, fetchedAt, blockedByWeekly, reserveFloorPct, uncertain = false, copy, lang }) {
  const used = clampPct(usedPct)
  const remaining = used === null ? null : 100 - used
  const exact = formatExactResetWallClock(resetIso, lang)
  const reset = relativeQuotaTime(resetIso, lang)
  const hasReserveFloor = typeof reserveFloorPct === 'number' && reserveFloorPct >= 1 && reserveFloorPct <= 99
  const headroom = reserveHeadroomText(remaining, reserveFloorPct, copy)
  const title = [
    label,
    used !== null && copy.usedLabel(displayPercent(used)),
    hasReserveFloor && copy.reserveFloorHint(reserveFloorPct),
    headroom,
    exact && copy.exactResetTip(exact)
  ].filter(Boolean).join(' · ')
  let summary = fetchedAt ? copy.notReported : copy.notFetchedYet
  if (remaining !== null) summary = copy.quotaLeft(displayPercent(remaining))
  else if (applicable === false) summary = copy.notApplicable
  else if (blockedByWeekly) summary = copy.pausedUntilWeekly

  const toneInfo = remaining !== null ? resolveQuotaTone(remaining, reserveFloorPct, uncertain) : null

  return h('div', { className: 'grid min-w-0 gap-1' },
    h('div', { className: 'flex flex-wrap items-center justify-between gap-x-2 gap-y-1 text-xs' },
      h('span', { className: 'inline-flex items-center gap-1.5 whitespace-nowrap' },
        h('span', { className: 'font-medium', style: { color: 'var(--ui-text-secondary)' } }, shortLabel),
        h('strong', {
          className: 'tabular-nums',
          style: { color: toneInfo ? toneInfo.textColor : 'var(--ui-text-secondary)' }
        }, summary),
        uncertain && remaining !== null && h(Badge, { variant: 'muted', size: 'xs' }, copy.pendingTag)
      ),
      reset && h(Tip, { label: title }, h('span', { className: 'tabular-nums', style: { color: 'var(--ui-text-secondary)' } }, copy.resetIn(reset)))
    ),
    remaining !== null && h('div', {
      role: 'meter', 'aria-label': label, 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': remaining,
      'aria-valuetext': uncertain ? `${summary} · ${copy.pendingTag}` : summary, 'data-quota-tone': toneInfo.tone, title,
      className: 'relative w-full overflow-hidden rounded-full',
      style: { height: '7px', backgroundColor: 'var(--ui-stroke-secondary)' }
    },
      h('div', {
        className: 'h-full rounded-full transition-all duration-300',
        style: { width: remaining + '%', backgroundColor: toneInfo.fillColor }
      }),
      hasReserveFloor && h('span', {
        'data-reserve-marker': reserveFloorPct,
        'aria-hidden': true,
        className: 'pointer-events-none absolute top-0 bottom-0',
        style: {
          left: Math.max(1, Math.min(99, reserveFloorPct)) + '%',
          width: '2px',
          transform: 'translateX(-50%)',
          backgroundColor: 'var(--ui-text-primary)',
          boxShadow: '0 0 0 1px var(--ui-bg-secondary)'
        }
      })
    )
  )
}

function ChatModelBanner({ chatModel, accounts, busy, copy, onActivate }) {
  const activeSeatAccounts = useMemo(
    () => accounts.filter(a => a.status === 'ok' && a.virtual_provider_id),
    [accounts]
  )
  const defaultTarget =
    chatModel?.using_codex_seat && !chatModel?.seat_paused && chatModel?.provider
      ? chatModel.provider
      : 'openai-codex'
  const availableModels = useMemo(() => {
    const base = Array.isArray(chatModel?.available_models) && chatModel.available_models.length > 0
      ? chatModel.available_models
      : ['gpt-6-sol', 'gpt-6-luna', 'gpt-5.6-sol']
    const rec = chatModel?.recommended_model
    return rec && !base.includes(rec) ? [rec, ...base] : base
  }, [chatModel?.available_models, chatModel?.recommended_model])

  const defaultModel = chatModel?.recommended_model || availableModels[0] || 'gpt-6-sol'
  const [draftTarget, setDraftTarget] = useState(defaultTarget)
  const [draftModel, setDraftModel] = useState(defaultModel)

  useEffect(() => {
    setDraftTarget(defaultTarget)
  }, [defaultTarget])

  useEffect(() => {
    if (draftTarget !== 'openai-codex' && !activeSeatAccounts.some(a => a.virtual_provider_id === draftTarget)) {
      setDraftTarget(defaultTarget)
    }
  }, [draftTarget, defaultTarget, activeSeatAccounts])

  useEffect(() => {
    setDraftModel(defaultModel)
  }, [defaultModel])

  if (!chatModel || accounts.length === 0) return null

  const canServe = accounts.some(account =>
    account.status === 'ok' && !modelBlocked(account, draftModel) &&
    (draftTarget === 'openai-codex' || account.virtual_provider_id === draftTarget)
  )
  const isHealthyCodex = Boolean(chatModel.using_any_codex)
  const hasDraftChange =
    !isHealthyCodex || draftTarget !== (chatModel.provider || '') || draftModel !== (chatModel.model || '')

  let statusText = ''
  if (isHealthyCodex) {
    statusText = chatModel.using_codex_pool
      ? copy.chatBannerUsingPool(chatModel.model)
      : copy.chatBannerUsingSeat(chatModel.provider, chatModel.pinned_account_label, chatModel.model)
  } else if (chatModel.seat_paused) {
    statusText = copy.chatBannerPausedSeat(chatModel.provider)
  } else {
    statusText = copy.chatBannerOtherProvider(chatModel.provider || 'auto', chatModel.model)
  }

  return h(
    'div',
    {
      className: cn(
        'flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-(--ui-stroke-secondary) px-3 py-2 text-xs',
        isHealthyCodex ? 'bg-(--ui-bg-tertiary)/40' : 'bg-(--ui-bg-secondary)'
      )
    },
    h(
      'div',
      { className: 'flex min-w-0 flex-1 items-center gap-2.5' },
      h(StatusDot, { tone: isHealthyCodex ? 'good' : 'warn' }),
      h(
        'span',
        { className: cn('leading-relaxed', isHealthyCodex ? 'text-muted-foreground' : 'font-medium text-foreground') },
        statusText
      )
    ),
    h(
      'div',
      { className: 'flex flex-wrap items-center gap-2' },
      activeSeatAccounts.length > 0 &&
        h(
          Select,
          { value: draftTarget, onValueChange: setDraftTarget },
          h(SelectTrigger, { className: 'h-8 w-52 text-xs' }, h(SelectValue, null)),
          h(
            SelectContent,
            null,
            h(SelectItem, { value: 'openai-codex' }, copy.chatTargetPoolOption),
            ...activeSeatAccounts.map(acc =>
              h(
                SelectItem,
                { key: acc.virtual_provider_id, value: acc.virtual_provider_id },
                copy.chatTargetSeatOption(acc.label, acc.virtual_provider_id)
              )
            )
          )
        ),
      h(
        Select,
        { value: draftModel, onValueChange: setDraftModel },
        h(SelectTrigger, { className: 'h-8 w-52 text-xs font-mono' }, h(SelectValue, null)),
        h(
          SelectContent,
          null,
          ...availableModels.map(mid => h(SelectItem, { key: mid, value: mid, className: 'font-mono text-xs' }, mid))
        )
      ),
      !canServe && h('span', { className: 'text-xs text-muted-foreground' }, copy.emptyQuota),
      hasDraftChange &&
        h(
          Button,
          {
            size: 'sm',
            variant: isHealthyCodex ? 'secondary' : 'default',
            disabled: !canServe || busy,
            onClick: () => onActivate(draftTarget, draftModel)
          },
          busy ? copy.switchingBtn : isHealthyCodex ? copy.applyChatModelBtn : copy.useForChatBtn
        )
    )
  )
}

function callbackErrorText(issue, copy) {
  const explain = Object.hasOwn(copy.callbackErrors, issue.reason) ? copy.callbackErrors[issue.reason] : copy.callbackErrors.unavailable
  const message = explain(issue.port)
  return issue.code == null ? message : message + ' (' + copy.callbackCode(issue.code) + ')'
}

function ManualCallback({ ctx, sessionId, copy, cancelling, onAccepted }) {
  const [value, setValue] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const inputRef = useRef(null)
  const disabled = submitting || cancelling
  function clearInput() {
    if (inputRef.current) inputRef.current.value = ''
    setValue('')
  }
  async function confirm() {
    if (!value.trim() || disabled) return
    setSubmitting(true)
    setError('')
    try {
      const res = await ctx.rest('/oauth/' + encodeURIComponent(sessionId) + '/callback', {
        method: 'POST', body: { callback_url: value.trim() }
      })
      if (res?.accepted) {
        clearInput()
        onAccepted?.(sessionId)
      } else {
        setError(copy.callbackRetry)
        setSubmitting(false)
      }
    } catch (err) {
      const message = String(err?.message || '')
      if (/session_closed|session_missing/.test(message)) {
        clearInput()
        setError(copy.callbackClosed)
      } else {
        setError(/invalid_callback|callback_mismatch/.test(message) ? copy.callbackInvalid : copy.callbackRetry)
      }
      setSubmitting(false)
    }
  }
  return h('div', { className: 'grid gap-2 text-xs' },
    h('label', { htmlFor: 'codex-callback-url', className: 'font-medium' }, copy.manualCallback),
    h('div', { className: 'flex items-center gap-2' },
      h('input', {
        ref: inputRef,
        id: 'codex-callback-url', name: 'callback-url', type: 'password', autoComplete: 'off', spellCheck: false,
        className: 'min-w-0 flex-1 rounded-md border border-(--ui-stroke-secondary) bg-(--ui-bg-primary) px-2 py-2',
        placeholder: 'http://localhost:1455/auth/callback?…', value, disabled,
        onInput: e => { setValue(e.currentTarget.value); setError('') },
        onKeyDown: e => {
          if (isSubmitEnter(e)) {
            e.preventDefault()
            void confirm()
          }
        }
      }),
      h(Button, { size: 'sm', type: 'button', disabled: disabled || !value.trim(), onClick: confirm }, copy.confirmCallback)
    ),
    error && h('span', { role: 'alert', className: 'text-destructive' }, error),
    h('span', { className: 'text-muted-foreground' }, copy.remoteHint)
  )
}

function AddAccountDialog({ ctx, open, onClose, targetAccount, targetLabel, onSuccess, copy, browserReady }) {
  const [draftLabel, setDraftLabel] = useState('')
  const [flow, setFlow] = useState('device_code')
  const [session, setSession] = useState(null)
  const [jsonFiles, setJsonFiles] = useState([])
  const [jsonText, setJsonText] = useState('')
  const [importReport, setImportReport] = useState(null)
  const [starting, setStarting] = useState(false)
  const [localError, setLocalError] = useState('')
  const fileInputRef = useRef(null)
  const selection = useRef(0)
  const [readingFiles, setReadingFiles] = useState(false)
  const [invalidSelection, setInvalidSelection] = useState(false)
  const signInAttempt = useRef(0)
  const acceptedCallbackSession = useRef(null)
  const [cancelling, setCancelling] = useState(false)

  useEffect(() => {
    if (open) {
      acceptedCallbackSession.current = null
      setDraftLabel(targetAccount ? targetAccount.label || '' : '')
      setFlow('device_code')
      setSession(null)
      setCancelling(false)
      setReadingFiles(false)
      setInvalidSelection(false)
      setJsonFiles([])
      setJsonText('')
      setImportReport(null)
      setStarting(false)
      setLocalError('')
    }
    return () => {
      signInAttempt.current += 1
      selection.current += 1
    }
  }, [open, targetAccount?.id])

  useEffect(() => {
    if (!open || cancelling || session?.status !== 'pending') return undefined
    const attempt = signInAttempt.current
    let cancelled = false
    let checking = false
    const dispose = ctx.setInterval(async () => {
      if (checking) return
      checking = true
      try {
        const latest = await ctx.rest(`/oauth/${encodeURIComponent(session.session_id)}`)
        if (cancelled || attempt !== signInAttempt.current) return
        if (latest.status === 'cancelled') {
          setSession(null)
          setLocalError(copy.signInCancelled)
          return
        }
        setLocalError('')
        setSession(
          latest.status === 'pending' && latest.session_id === acceptedCallbackSession.current
            ? { ...latest, authorize_url: '' }
            : latest
        )
        if (latest.status === 'approved') {
          host.notify(copy.signInSaved)
          onSuccess()
          onClose()
        }
      } catch (err) {
        if (!cancelled && attempt === signInAttempt.current) {
          setLocalError(errorText(err, copy.loginLost))
        }
      } finally {
        checking = false
      }
    }, 2000)
    return () => {
      cancelled = true
      dispose()
    }
  }, [ctx, open, cancelling, session?.session_id, session?.status, onClose, onSuccess, copy])

  async function cancelSignIn(id) {
    try {
      const result = await ctx.rest(`/oauth/${encodeURIComponent(id)}`, { method: 'DELETE' })
      if (result?.status === 'approved') {
        host.notify(copy.signInSaved)
        onSuccess()
      }
      return true
    } catch {
      host.notifyError(copy.cancelFailed)
      return false
    }
  }

  async function handleCancel() {
    if (cancelling) return
    const attempt = ++signInAttempt.current
    if (session?.status === 'pending') {
      setCancelling(true)
      const closed = await cancelSignIn(session.session_id)
      if (attempt !== signInAttempt.current) return
      setCancelling(false)
      if (!closed) return
    }
    onClose()
  }

  async function handleJsonFilesSelected(e) {
    const fileList = Array.from(e.target.files || [])
    e.target.value = ''
    if (!fileList.length) return
    const attempt = ++selection.current
    setJsonFiles([])
    setJsonText('')
    setReadingFiles(true)
    setInvalidSelection(false)
    setLocalError('')
    setImportReport(null)
    const parsed = []
    for (const file of fileList) {
      try {
        const text = await file.text()
        if (selection.current !== attempt) return
        parsed.push({ name: file.name, payload: JSON.parse(text.replace(/^\uFEFF/, '')) })
      } catch {
        if (selection.current !== attempt) return
        setInvalidSelection(true)
        setReadingFiles(false)
        setLocalError(copy.jsonParseErr(file.name))
        return
      }
    }
    setJsonFiles(parsed)
    setReadingFiles(false)
  }

  const canImport = !starting && !readingFiles && !invalidSelection && (jsonFiles.length > 0 || Boolean(jsonText.trim()))

  async function handleJsonImport() {
    if (!canImport) return
    setLocalError('')
    let payload = null
    if (jsonFiles.length === 1) {
      payload = jsonFiles[0].payload
    } else if (jsonFiles.length > 1) {
      payload = jsonFiles.map(f => f.payload)
    } else {
      const trimmed = jsonText.trim()
      if (!trimmed) {
        setLocalError(copy.jsonEmptyErr)
        return
      }
      try {
        payload = JSON.parse(trimmed)
      } catch {
        setInvalidSelection(true)
        setLocalError(copy.jsonParseErr('JSON'))
        return
      }
    }
    const attempt = selection.current
    setStarting(true)
    try {
      const normalizedLabel = draftLabel.normalize('NFC').trim()
      const res = await ctx.rest('/accounts/import-json', {
        method: 'POST',
        body: {
          payload,
          label: normalizedLabel,
          target_entry_id: targetAccount ? targetAccount.id : null
        }
      })
      onSuccess(res)
      if (attempt !== selection.current) return
      const rep = res?.import_result || null
      if (rep && (rep.added > 0 || rep.reauthenticated > 0) && rep.failed === 0 && rep.already_exists === 0) {
        host.notify(copy.importSummary(rep))
        onClose()
      } else if (rep) {
        setImportReport(rep)
        if (rep.added > 0 || rep.reauthenticated > 0) {
          host.notify(copy.importSummary(rep))
        }
      } else {
        onClose()
      }
    } catch (err) {
      if (attempt === selection.current) setLocalError(errorText(err, copy.importFailed))
    } finally {
      if (attempt === selection.current) setStarting(false)
    }
  }

  function handleCallbackAccepted(acceptedId) {
    acceptedCallbackSession.current = acceptedId
    setSession(current =>
      current && current.session_id === acceptedId && current.status === 'pending'
        ? { ...current, authorize_url: '' }
        : current
    )
  }

  async function handleStart(method = flow) {
    if (starting) return
    if (method === 'browser' && !browserReady) {
      setLocalError(copy.restart)
      return
    }
    const attempt = ++signInAttempt.current
    acceptedCallbackSession.current = null
    setFlow(method)
    setSession(null)
    setStarting(true)
    setLocalError('')
    try {
      const normalizedLabel = draftLabel.normalize('NFC').trim()
      const started = await ctx.rest('/oauth/start', {
        method: 'POST',
        body: {
          flow: method,
          label: normalizedLabel,
          target_entry_id: targetAccount ? targetAccount.id : null
        }
      })
      if (attempt !== signInAttempt.current) {
        if (started.status === 'pending') await cancelSignIn(started.session_id)
        return
      }
      setSession(started)
    } catch (err) {
      if (attempt === signInAttempt.current) setLocalError(errorText(err, copy.startFailed))
    } finally {
      if (attempt === signInAttempt.current) setStarting(false)
    }
  }

  const isReauth = Boolean(targetAccount)
  const isJsonFlow = flow === 'json'
  const pendingDevice = session && session.status === 'pending' && session.flow === 'device_code'
  const pendingBrowser = session && session.status === 'pending' && session.flow === 'browser'
  const duplicateHit = session && session.status === 'already_exists'
  const failedSession = session && (session.status === 'error' || session.status === 'expired')
  const callbackIssue = failedSession && session.callback_error
  const expiredMessage = session?.status === 'expired'
    ? (session.flow === 'browser'
      ? copy.browserExpired
      : session.flow === 'device_code'
        ? copy.deviceExpired
        : errorText({ message: session.error || session.message }, copy.signInFailed))
    : ''
  const failureMessage = callbackIssue
    ? callbackErrorText(callbackIssue, copy)
    : expiredMessage || errorText({ message: session?.error || session?.message }, copy.signInFailed)
  const startLabel = isReauth ? copy.startReauthBtn : copy.startSigninBtn
  const tipBoxClass = 'rounded-lg border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) px-3 py-2.5 text-xs leading-relaxed text-muted-foreground'

  return h(
    Dialog,
    { open, onOpenChange: next => !next && void handleCancel() },
    h(
      DialogContent,
      { className: cn(DIALOG_MAX_HEIGHT_CLASS, 'max-w-lg') },
      h(
        DialogHeader,
        null,
        h(DialogTitle, null, isReauth ? copy.reauthModalTitle(targetLabel || targetAccount.label) : copy.addModalTitle),
        h(DialogDescription, null, isReauth ? copy.reauthModalDesc : copy.addModalDesc)
      ),
      h(
        'div',
        { className: 'grid gap-4 py-1' },
        isJsonFlow
          ? h(
              'div',
              { className: tipBoxClass },
              h('span', { className: 'font-medium text-foreground' }, copy.jsonTipLead),
              copy.jsonTipBody
            )
          : isReauth
            ? h(
                'div',
                { className: tipBoxClass },
                h('span', { className: 'font-medium text-foreground' }, copy.reauthTipLead),
                copy.reauthTipBody
              )
            : h(
                'div',
                { className: tipBoxClass },
                h('span', { className: 'font-medium text-foreground' }, copy.browserTipLead),
                copy.browserTipBody1,
                h('span', { className: 'font-medium text-foreground' }, copy.browserTipHighlight),
                copy.browserTipBody2
              ),
        (!session || failedSession) &&
          !importReport &&
          h(
            Fragment,
            null,
            h(
              'div',
              { className: 'grid gap-1.5' },
              h('label', { className: 'text-xs font-medium text-foreground' }, copy.labelInputTitle),
              h(Input, {
                placeholder: copy.labelInputPlaceholder,
                value: draftLabel,
                onChange: e => setDraftLabel(e.target.value),
                onKeyDown: e => {
                  if (isSubmitEnter(e)) {
                    e.preventDefault()
                    if (isJsonFlow) {
                      void handleJsonImport()
                    } else {
                      void handleStart()
                    }
                  }
                }
              })
            ),
            h(
              'div',
              { className: 'grid gap-1.5' },
              h('label', { className: 'text-xs font-medium text-foreground' }, copy.methodTitle),
              h(
                Select,
                {
                  value: flow,
                  disabled: starting,
                  onValueChange: val => {
                    selection.current += 1
                    setReadingFiles(false)
                    setInvalidSelection(false)
                    setJsonFiles([])
                    setJsonText('')
                    setFlow(val)
                    acceptedCallbackSession.current = null
                    setSession(null)
                    setLocalError('')
                  }
                },
                h(SelectTrigger, null, h(SelectValue, null)),
                h(
                  SelectContent,
                  null,
                  h(SelectItem, { value: 'device_code' }, copy.methodDevice),
                  h(SelectItem, { value: 'browser' }, copy.methodBrowser),
                  h(SelectItem, { value: 'json' }, copy.methodJson)
                )
              )
            ),
            isJsonFlow &&
              h(
                'div',
                { className: 'grid gap-2.5' },
                h('input', {
                  ref: fileInputRef,
                  type: 'file',
                  accept: '.json,application/json',
                  multiple: true,
                  className: 'hidden',
                  onChange: e => void handleJsonFilesSelected(e)
                }),
                h(
                  'div',
                  { className: 'flex flex-wrap items-center gap-2' },
                  h(
                    Button,
                    {
                      type: 'button',
                      size: 'sm',
                      variant: 'secondary',
                      disabled: starting,
                      onClick: () => fileInputRef.current?.click()
                    },
                    copy.chooseJsonFilesBtn
                  ),
                  jsonFiles.length > 0 &&
                    h(
                      Button,
                      {
                        type: 'button',
                        size: 'sm',
                        variant: 'ghost',
                        disabled: starting,
                        onClick: () => {
                          setJsonFiles([])
                          setLocalError('')
                        }
                      },
                      copy.clearFilesBtn
                    )
                ),
                jsonFiles.length > 0
                  ? h(
                      'div',
                      { className: 'rounded-lg border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) px-3 py-2 text-xs text-foreground' },
                      copy.selectedFilesSummary(jsonFiles.map(f => f.name).join(', '), jsonFiles.length)
                    )
                  : h(
                      'div',
                      { className: 'grid gap-1.5' },
                      h('label', { className: 'text-xs font-medium text-foreground' }, copy.jsonPasteLabel),
                      h(Textarea, {
                        rows: 4,
                        className: 'font-mono text-xs',
                        placeholder: copy.jsonPastePlaceholder,
                        value: jsonText,
                        disabled: readingFiles || starting,
                        onChange: e => {
                          setInvalidSelection(false)
                          setLocalError('')
                          setJsonText(e.target.value)
                        }
                      })
                    )
              )
          ),
        importReport &&
          h(
            'div',
            { className: 'grid gap-2.5 rounded-xl border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) p-3.5 text-xs' },
            h('div', { className: 'font-medium text-foreground' }, copy.importSummary(importReport)),
            h(
              'div',
              { className: 'grid max-h-48 gap-1.5 overflow-y-auto' },
              ...(importReport.results || []).map((item, idx) => {
                const variant =
                  item.outcome === 'added' || item.outcome === 'reauthenticated'
                    ? 'success'
                    : item.outcome === 'already_exists'
                      ? 'warn'
                      : 'destructive'
                const outcomeText =
                  item.outcome === 'added'
                    ? copy.jsonOutcomeAdded
                    : item.outcome === 'reauthenticated'
                      ? copy.jsonOutcomeReauth
                      : item.outcome === 'already_exists'
                        ? copy.jsonOutcomeExists
                        : copy.jsonOutcomeError
                return h(
                  'div',
                  { key: `imp-${idx}`, className: 'flex items-center justify-between gap-2 rounded-md border border-(--ui-stroke-secondary) bg-background px-2.5 py-1.5' },
                  h('span', { className: 'truncate text-foreground' }, item.email || item.label || item.error || copy.importEntry(idx + 1)),
                  h(Badge, { variant }, outcomeText)
                )
              })
            ),
            h(
              'div',
              { className: 'flex flex-wrap gap-2 pt-1' },
              h(
                Button,
                {
                  type: 'button',
                  size: 'sm',
                  variant: 'secondary',
                  onClick: () => {
                    setImportReport(null)
                    setJsonFiles([])
                    setJsonText('')
                    setLocalError('')
                  }
                },
                copy.tryAnotherBtn
              )
            )
          ),
        pendingDevice &&
          h(
            'div',
            { className: 'grid gap-3 rounded-xl border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) p-4' },
            h('div', { className: 'text-xs text-muted-foreground' }, copy.deviceStep1),
            h(
              'div',
              { className: 'flex items-center justify-between gap-2 rounded-lg border border-(--ui-stroke-secondary) bg-background px-3 py-2.5' },
              h('code', { className: 'font-mono text-lg font-semibold tracking-widest text-foreground' }, session.user_code),
              h(CopyButton, { text: session.user_code || '', label: copy.copyCodeBtn, buttonVariant: 'secondary', buttonSize: 'sm', disabled: cancelling })
            ),
            h(
              'div',
              { className: 'flex flex-wrap items-center gap-2' },
              h(
                Button,
                {
                  size: 'sm',
                  disabled: cancelling,
                  onClick: () => void ctx.os.openExternal(session.verification_url || 'https://auth.openai.com/codex/device')
                },
                copy.openDeviceBtn
              ),
              h(CopyButton, {
                text: session.verification_url || 'https://auth.openai.com/codex/device',
                label: copy.copyIncognitoUrlBtn,
                buttonVariant: 'outline',
                buttonSize: 'sm',
                disabled: cancelling
              })
            ),
            h(
              'div',
              { className: 'flex items-center gap-2 pt-1 text-xs text-muted-foreground' },
              h(StatusDot, { tone: 'good', className: 'animate-pulse' }),
              copy.waitingVerify
            )
          ),
        pendingBrowser &&
          h(
            'div',
            { className: 'grid gap-3 rounded-xl border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) p-4' },
            session.authorize_url && h('div', { className: 'text-xs text-muted-foreground' }, copy.browserPending),
            session.authorize_url && h(
              'div',
              { className: 'flex flex-wrap items-center gap-2' },
              h(
                Button,
                { size: 'sm', disabled: cancelling, onClick: () => session.authorize_url && void ctx.os.openExternal(session.authorize_url) },
                copy.openAuthLinkBtn
              ),
              h(CopyButton, {
                text: session.authorize_url,
                label: copy.copyIncognitoLinkBtn,
                buttonVariant: 'outline',
                buttonSize: 'sm',
                disabled: cancelling
              })
            ),
            h(
              'div',
              { className: 'flex items-center gap-2 text-xs text-muted-foreground' },
              h(StatusDot, { tone: 'good', className: 'animate-pulse' }),
              session.authorize_url ? copy.listeningCallback : copy.callbackProcessing
            ),
            session.manual_callback && session.authorize_url && h(ManualCallback, {
              key: session.session_id, ctx, sessionId: session.session_id, copy, cancelling, onAccepted: handleCallbackAccepted
            })
          ),
        duplicateHit &&
          h(
            'div',
            { className: 'grid gap-3 rounded-xl border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) p-3.5 text-xs' },
            h(
              'div',
              { className: 'flex items-center gap-2 font-medium text-foreground' },
              h(Badge, { variant: 'warn' }, copy.duplicateBadge),
              copy.duplicateTitle
            ),
            h('div', { className: 'leading-relaxed text-muted-foreground' }, copy.duplicateHint),
            h(
              'div',
              { className: 'flex flex-wrap gap-2' },
              h(
                Button,
                {
                  size: 'sm',
                  variant: 'secondary',
                  onClick: () => {
                    acceptedCallbackSession.current = null
                    setSession(null)
                    setLocalError('')
                  }
                },
                copy.tryAnotherBtn
              )
            )
          ),
        (failedSession || localError) &&
          h(
            'div',
            { role: 'alert', className: 'rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive' },
            localError || failureMessage
          )
      ),
      h(
        DialogFooter,
        null,
        importReport
          ? h(Button, { onClick: onClose, type: 'button' }, copy.jsonDoneBtn)
          : h(
              Fragment,
              null,
              h(Button, { variant: 'ghost', disabled: cancelling, onClick: () => void handleCancel(), type: 'button' }, copy.cancelBtn),
              callbackIssue && h(
                Button,
                { variant: 'secondary', disabled: starting, onClick: () => void handleStart('device_code'), type: 'button' },
                copy.useDeviceCode
              ),
              (!session || failedSession) &&
                (isJsonFlow
                  ? h(
                      Button,
                      { disabled: !canImport, onClick: () => void handleJsonImport(), type: 'button' },
                      starting ? copy.importingBtn : copy.importJsonBtn
                    )
                  : h(
                      Button,
                      { disabled: starting, onClick: () => void handleStart(), type: 'button' },
                      starting ? copy.startingBtn : failedSession ? copy.retryBtn : startLabel
                    ))
            )
      )
    )
  )
}

function RenameAccountDialog({ account, accountLabel, open, onClose, onRename, copy }) {
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (open && account) {
      setDraft(account.label || '')
      setSaving(false)
      setErr('')
    }
  }, [open, account])

  async function submit() {
    const clean = draft.normalize('NFC').trim()
    if (!clean) {
      setErr(copy.emptyLabelErr)
      return
    }
    setSaving(true)
    setErr('')
    try {
      await onRename(account.id, clean)
      onClose()
    } catch (e) {
      setErr(errorText(e, copy.renameFailed))
    } finally {
      setSaving(false)
    }
  }

  return h(
    Dialog,
    { open, onOpenChange: next => !next && !saving && onClose() },
    h(
      DialogContent,
      { className: 'max-w-sm' },
      h(
        DialogHeader,
        null,
        h(DialogTitle, null, (accountLabel || account?.label) ? `${copy.renameTitle} · ${accountLabel || account.label}` : copy.renameTitle),
        h(DialogDescription, null, copy.renameDesc)
      ),
      h(
        'div',
        { className: 'grid gap-2 py-1' },
        h(Input, {
          value: draft,
          placeholder: copy.renamePlaceholder,
          onChange: e => setDraft(e.target.value),
          onKeyDown: e => {
            if (isSubmitEnter(e)) {
              e.preventDefault()
              void submit()
            }
          }
        }),
        err && h('div', { className: 'text-xs text-destructive' }, err)
      ),
      h(
        DialogFooter,
        null,
        h(Button, { variant: 'ghost', onClick: onClose, disabled: saving, type: 'button' }, copy.cancelBtn),
        h(Button, { onClick: () => void submit(), disabled: saving, type: 'button' }, saving ? copy.savingBtn : copy.saveBtn)
      )
    )
  )
}

function RedeemResetDialog({ account, accountLabel, open, onClose, onRedeem, copy }) {
  const [forceRedeem, setForceRedeem] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [err, setErr] = useState('')

  const banked = account?.quota?.banked_resets || 0
  const isExhausted = account?.status === 'quota_exhausted' || Boolean(account?.quota?.quota_exhausted)

  useEffect(() => {
    if (open) {
      setForceRedeem(false)
      setSubmitting(false)
      setErr('')
    }
  }, [open, account?.id])

  async function handleConfirm() {
    if (!account) return
    setSubmitting(true)
    setErr('')
    try {
      await onRedeem(account.id, isExhausted ? false : forceRedeem)
      onClose()
    } catch (e) {
      setErr(errorText(e, copy.resetFailed))
    } finally {
      setSubmitting(false)
    }
  }

  return h(
    Dialog,
    { open, onOpenChange: next => !next && !submitting && onClose() },
    h(
      DialogContent,
      { className: 'max-w-md' },
      h(
        DialogHeader,
        null,
        h(DialogTitle, null, copy.redeemTitle(accountLabel || account?.label)),
        h(DialogDescription, null, copy.redeemDesc(banked))
      ),
      h(
        'div',
        { className: 'grid gap-3 py-1' },
        !isExhausted &&
          h(
            'div',
            { className: 'grid gap-2 rounded-lg border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) p-3' },
            h('div', { className: 'text-xs leading-relaxed text-muted-foreground' }, copy.redeemEarlyWarn),
            h(ToggleRow, {
              label: copy.redeemForceLabel,
              description: copy.redeemForceDesc,
              checked: forceRedeem,
              disabled: submitting,
              onChange: setForceRedeem
            })
          ),
        err &&
          h(
            'div',
            { className: 'rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive' },
            err
          )
      ),
      h(
        DialogFooter,
        null,
        h(Button, { variant: 'ghost', onClick: onClose, disabled: submitting, type: 'button' }, copy.cancelBtn),
        h(
          Button,
          {
            onClick: () => void handleConfirm(),
            disabled: submitting || (!isExhausted && !forceRedeem),
            type: 'button'
          },
          submitting ? copy.redeemingBtn : copy.redeemConfirmBtn
        )
      )
    )
  )
}

function pingModel(config) {
  return config.auto_selected || !config.model ? 'auto' : config.model
}

function PingDialog({ account, accountLabel, initial, pool, ctx, copy, lang, onClose, onSaved, onReview }) {
  const current = initial.auto_ping || { mode: 'off' }
  const revision = current.revision || ''
  const [conflict, setConflict] = useState(false)
  const stale = conflict || revision !== (account.auto_ping?.revision || '')
  const [mode, setMode] = useState(current.mode)
  const [model, setModel] = useState(pingModel(current))
  const [comparing, setComparing] = useState(false)
  const [catalog, setCatalog] = useState(null)
  const [reload, setReload] = useState(0)
  const models = catalog?.models || []
  const suggested = catalog?.suggested_model
  const resolved = model === 'auto' ? suggested : model
  const available = models.includes(resolved)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [errorRetryable, setErrorRetryable] = useState(false)
  const path = '/accounts/' + encodeURIComponent(account.id)
  const active = mode !== 'off'
  const blockedReason = account.status === 'dead' ? 'reconnect' : account.status === 'parked' ? 'parked' : account.status === 'exhausted' ? 'cooldown' : ''
  const allowed = !blockedReason

  const [schedule, setSchedule] = useState(() => current.schedule || {
    start: '09:30', count: 3, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC', catch_up: false
  })
  const [preview, setPreview] = useState(null)
  const [previewError, setPreviewError] = useState('')
  const [previewAttempt, setPreviewAttempt] = useState(0)
  const retryPreview = () => setPreviewAttempt(n => n + 1)
  const zones = useMemo(() => [...new Set(['Asia/Ho_Chi_Minh', 'UTC', ...(Intl.supportedValuesOf?.('timeZone') || [])])], [])
  const changeSchedule = fields => {
    setPreview(null)
    setSchedule(previous => ({ ...previous, ...fields }))
  }

  useEffect(() => {
    if (mode !== 'schedule' || !allowed || !resolved) return
    let cancelled = false
    setPreview(null)
    setPreviewError('')
    if (!schedule.start || !zones.includes(schedule.timezone)) {
      try {
        if (!schedule.start || !schedule.timezone) throw new Error()
        new Intl.DateTimeFormat('en', { timeZone: schedule.timezone })
      } catch {
        setPreviewError('invalid')
        return
      }
    }
    const body = { entry_id: account.id, schedule, model }
    if (model === 'auto') body.expected_model = resolved
    ctx.rest('/ping-preview', { method: 'POST', body }).then(result => {
      if (cancelled) return
      if (!Array.isArray(result?.times) || !result.times.length) setPreviewError('offline')
      else setPreview(result)
    }).catch(err => {
      if (cancelled) return
      const parsed = parseApiError(err)
      const invalid = [400, 422].includes(parsed.status) || parsed.code === 'schedule'
      setPreviewError(invalid ? 'invalid' : 'offline')
    })
    return () => { cancelled = true }
  }, [mode, schedule, model, resolved, allowed, account.id, account.auto_ping?.last, account.auto_ping?.slot, account.auto_ping?.reason, revision, pool?.paused, pool?.daily_max, pool?.configured, ctx, zones, previewAttempt])

  const expires = preview?.refresh_at * 1000
  const expired = expires <= Date.now()
  useEffect(() => {
    if (mode !== 'schedule' || !allowed || !expires || !resolved) return
    const timer = setTimeout(retryPreview, Math.max(250, expires - Date.now() + 50))
    const onVisible = () => {
      if (!document.hidden && Date.now() >= expires) retryPreview()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [expires, expired, mode, allowed, resolved])

  useEffect(() => {
    if (!active || !allowed) {
      setError('')
      setErrorRetryable(false)
      return
    }
    let cancelled = false
    setCatalog(null)
    setError('')
    setErrorRetryable(false)
    ctx.rest(path + '/ping-models').then(result => {
      if (cancelled) return
      if (result?.models?.length && result.models.includes(result.suggested_model)) {
        setCatalog(result)
      } else {
        setError(copy.pingError.catalog)
        setErrorRetryable(true)
      }
    }).catch(err => {
      if (cancelled) return
      const meta = pingErrorMeta(err, account, copy, lang)
      setError(meta.message)
      setErrorRetryable(meta.canRetry)
    })
    return () => { cancelled = true }
  }, [active, allowed, path, ctx, copy, lang, reload])

  async function review() {
    setSaving(true)
    setError('')
    setErrorRetryable(false)
    try {
      const latest = onReview(await ctx.rest('/state'))
      if (!latest) return
      const saved = latest.auto_ping || { mode: 'off' }
      const edited = mode !== current.mode || model !== pingModel(current) ||
        (mode === 'schedule' && Object.keys(schedule).some(key => schedule[key] !== current.schedule?.[key]))
      if (!edited) {
        setMode(saved.mode)
        setModel(pingModel(saved))
        if (saved.schedule) setSchedule(saved.schedule)
      }
      setComparing(edited)
      setConflict(false)
      if (edited) setReload(n => n + 1)
    } catch (err) {
      const meta = pingErrorMeta(err, account, copy, lang)
      setError(meta.message)
      setErrorRetryable(meta.canRetry)
    } finally {
      setSaving(false)
    }
  }

  const canSave = !saving && !stale && (!active || (allowed && available && (mode !== 'schedule' || (preview && !expired))))
  async function save() {
    if (mode === 'schedule' && expires <= Date.now()) {
      retryPreview()
      return
    }
    if (!canSave) return
    setSaving(true)
    setError('')
    setErrorRetryable(false)
    try {
      const body = { mode, expected_revision: revision }
      if (active) body.model = model
      if (active && model === 'auto') body.expected_model = suggested
      if (mode === 'schedule') body.schedule = schedule
      const updated = await ctx.rest(path + '/auto-ping', { method: 'POST', body })
      onSaved(updated)
      onClose()
    } catch (err) {
      const meta = pingErrorMeta(err, account, copy, lang)
      if (meta.isConflict) {
        setConflict(true)
        return
      }
      if (meta.isCatalogChanged) setCatalog(null)
      setError(meta.message)
      setErrorRetryable(meta.canRetry)
    } finally {
      setSaving(false)
    }
  }

  const previewClock = preview && new Intl.DateTimeFormat(lang === 'vi' ? 'vi-VN' : 'en-US', {
    timeZone: schedule.timezone, weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
  })
  const fieldClass = 'w-full min-w-0 rounded-md border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) px-2 py-2 text-sm'
  const blockedNotice = !allowed ? pingErrorMeta({ message: blockedReason }, account, copy, lang).message : ''
  return h(Dialog, { open: true, onOpenChange: shown => !shown && !saving && onClose() },
    h(DialogContent, { className: cn(DIALOG_MAX_HEIGHT_CLASS, 'max-w-sm') },
      h(DialogHeader, null,
        h(DialogTitle, { className: 'break-all' }, 'Auto-ping · ' + (accountLabel || account.label)),
        h(DialogDescription, null, mode === 'schedule' ? copy.scheduleHelp : copy.pingHelp)
      ),
      h('div', { className: 'grid min-w-0 gap-3 text-sm' },
        comparing && !stale && h('div', { role: 'status', className: 'grid gap-1 rounded-md border p-2 text-xs' },
          h('strong', null, copy.savedPing),
          [copy.ping[current.mode], current.auto_selected && 'Auto', current.model, current.schedule?.start,
            current.schedule?.timezone, current.schedule && '×' + current.schedule.count, current.schedule?.catch_up && copy.catchUp
          ].filter(Boolean).join(' · '),
          copy.draftKept
        ),
        h('label', null, copy.pingMode,
          h('select', { name: 'ping-mode', value: mode, className: fieldClass, disabled: saving, onChange: e => {
            if (e.target.value === 'off') {
              setCatalog(null)
              setError('')
              setErrorRetryable(false)
            }
            setMode(e.target.value)
          } },
            h('option', { value: 'off' }, copy.ping.off),
            h('option', { value: 'reset', disabled: !allowed }, copy.ping.reset),
            h('option', { value: 'schedule', disabled: !allowed }, copy.ping.schedule)
          )
        ),
        mode === 'schedule' && allowed && h(Fragment, null,
          h('div', { className: 'grid grid-cols-2 gap-2' },
            h('label', null, copy.startTime, h('input', {
              className: fieldClass, type: 'time', value: schedule.start, disabled: saving,
              onChange: e => changeSchedule({ start: e.target.value })
            })),
            h('label', null, copy.slotCount, h('select', {
              className: fieldClass, value: schedule.count, disabled: saving,
              onChange: e => changeSchedule({ count: Number(e.target.value) })
            }, ...[1, 2, 3, 4].map(n => h('option', { key: n, value: n }, String(n)))))
          ),
          h('label', null, copy.timeZone, h('input', {
            className: fieldClass, value: schedule.timezone, disabled: saving, maxLength: 80, list: 'codex-timezones',
            onChange: e => changeSchedule({ timezone: e.target.value.trim() })
          })),
          h('datalist', { id: 'codex-timezones' }, ...zones.map(z => h('option', { key: z, value: z }))),
          h('label', { className: 'flex items-start gap-2' },
            h('input', { type: 'checkbox', name: 'ping-catchup', checked: schedule.catch_up, disabled: saving,
              onChange: e => changeSchedule({ catch_up: e.target.checked }) }), copy.catchUp
          ),
          preview && h('div', { 'data-schedule-preview': true, role: 'status', className: 'grid gap-1 rounded-md border p-2 text-xs' },
            h('strong', null, copy.upcoming + ' · ' + schedule.timezone),
            ...preview.times.map(value => {
              const date = new Date(value * 1000)
              return h('time', { key: value, dateTime: date.toISOString() }, previewClock.format(date))
            }),
            preview.reason && h('span', null, {
              interval: copy.previewInterval, skipped: copy.previewSkipped, current: copy.previewCurrent, paused: copy.ping.paused
            }[preview.reason]),
            preview.earliest && preview.earliest !== preview.times[0] && h('strong', null,
              copy.earliestPing + ' · ' + previewClock.format(preview.earliest * 1000)
            ),
            h('span', null, copy.poolMaximum(preview.daily_max))
          )
        ),
        mode === 'schedule' && allowed && previewError && h('div', { role: 'alert', className: 'grid gap-2 text-destructive' },
          previewError === 'invalid' ? copy.scheduleError : copy.previewFailed,
          previewError === 'offline' && h(Button, { size: 'sm', variant: 'outline', onClick: retryPreview }, copy.retryBtn)
        ),
        active && allowed && h(Fragment, null,
          h('label', null, copy.pingModel,
            h('select', { name: 'ping-model', className: fieldClass, disabled: saving || !models.length, value: model,
              onChange: e => setModel(e.target.value) },
              h('option', { value: 'auto' }, suggested ? 'Auto · ' + suggested : 'Auto'),
              model !== 'auto' && !available && h('option', { disabled: true, value: model }, model),
              ...models.map(slug => h('option', { key: slug, value: slug }, slug))
            )
          ),
          model === 'auto' && current.model && suggested && current.model !== suggested &&
            h('p', { role: 'status', className: 'break-all text-xs text-muted-foreground' }, copy.autoChange(current.model, suggested)),
          !catalog && !error && h('span', { role: 'status' }, copy.checkingModels),
          !catalog && error && errorRetryable && h(Button, { size: 'sm', variant: 'outline', onClick: () => setReload(n => n + 1) }, copy.retryBtn),
          catalog && !available && h('span', { role: 'alert' }, copy.unavailableModel),
          h('p', { className: 'text-xs text-muted-foreground' }, copy.pingCost)
        ),
        blockedNotice && h('p', { role: 'status', className: 'rounded-lg border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) px-3 py-2 text-xs leading-relaxed text-foreground' }, blockedNotice),
        stale && h('div', { className: 'grid gap-2', role: 'alert' },
          copy.pingChanged,
          h(Button, { size: 'sm', variant: 'outline', onClick: review, disabled: saving }, copy.reloadPing)
        ),
        error && h('p', { role: 'alert', className: 'text-destructive' }, error)
      ),
      h(DialogFooter, null,
        h(Button, { variant: 'ghost', onClick: onClose, disabled: saving }, copy.cancelBtn),
        h(Button, { onClick: save, disabled: !canSave }, saving ? copy.savingBtn : copy.saveBtn)
      )
    )
  )
}

function PingDetails({ ping, copy, lang }) {
  if (!ping || (ping.mode === 'off' && !ping.last)) return null
  const when = seconds => formatExactResetWallClock(seconds * 1000, lang)
  const compactTime = seconds => new Intl.DateTimeFormat(lang === 'vi' ? 'vi-VN' : 'en-US', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
  }).format(seconds * 1000)
  return h('div', { className: 'flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground' },
    h('span', null, ['Auto-ping', copy.ping[ping.mode], ping.auto_selected && 'Auto', ping.model, copy.ping[ping.reason]].filter(Boolean).join(' · ')),
    ping.next && h('span', { title: when(ping.next) }, copy.checkNext + ' ' + compactTime(ping.next)),
    ping.last && h('span', { title: when(ping.last) }, [copy.lastPing, compactTime(ping.last), copy.ping[ping.result], ping.confirmed && copy.ping.confirmed].filter(Boolean).join(' · ')),
    h('span', null, copy.pingToday(ping.today))
  )
}

function AccountStaleQuota({ quota, copy }) {
  const s = clampPct(quota?.session_used_pct)
  const w = clampPct(quota?.weekly_used_pct)
  if (s === null && w === null) return null
  const parts = [
    s !== null && `${copy.sessionShort} ${copy.quotaLeft(displayPercent(100 - s))}`,
    w !== null && `${copy.weeklyShort} ${copy.quotaLeft(displayPercent(100 - w))}`
  ].filter(Boolean)
  return h('span', { className: 'tabular-nums' }, `${copy.staleQuotaLabel}: ${parts.join(' · ')}`)
}

function AccountCard({
  account,
  totalAccounts,
  nextSlot,
  resetPending,
  busy,
  checking = false,
  exposeProviders = true,
  hasDuplicateLabel = false,
  reserve5hPct = null,
  reserve7dPct = null,
  copy,
  lang,
  onMovePriority,
  onToggle,
  onPing,
  compatible,
  onReset,
  onResetRuntime,
  onRedeemClick,
  onReauth,
  onRenameClick,
  onRemoveClick,
  onRefreshOne
}) {
  const [detailsOpen, setDetailsOpen] = useState(false)
  const meta = statusMeta(account, nextSlot, copy, lang)
  const enabled = account.enabled ?? account.status !== 'parked'
  const isParked = account.status === 'parked'
  const isDead = account.status === 'dead'
  const isNextPriority = account.status === 'ok' && !account.model_blocked && account.index === nextSlot
  const ping = account.auto_ping
  const controlLabel = accountControlLabel(account, hasDuplicateLabel)
  const pingMeta = pingStateMeta(account, enabled, ping, copy, controlLabel, lang)
  const pingLabel = 'Auto-ping · ' + controlLabel
  const pingDescId = 'ping-desc-' + account.id
  const quotaHealthy = account.status === 'exhausted' && isQuotaHealthyForReset(account, reserve5hPct, reserve7dPct)
  const detailsSummaryText = copy.moreActions + (account.model_cooldowns?.length ? ' · ' + copy.restricted + ' (' + account.model_cooldowns.length + ')' : '')
  const checkQuotaText = checking ? copy.checkingBtn : copy.checkQuotaBtn
  const q = account.quota || {}
  const bankedResets = typeof q.banked_resets === 'number' ? q.banked_resets : 0
  const details = Array.isArray(q.details) ? q.details : []
  const weeklyExhausted = typeof q.weekly_used_pct === 'number' && q.weekly_used_pct >= 100
  const exactExhaustedWall =
    account.status === 'quota_exhausted' || account.status === 'quota_reserved'
      ? formatExactResetWallClock(
          account.status_detail === '5h' ? q.session_reset_at : q.weekly_reset_at || q.session_reset_at,
          lang
        )
      : ''
  const localizedQError = localizedQuotaErrorText(q.last_error, copy)
  const deadCalloutText = isDead
    ? (account.is_primary_singleton
        ? [copy.reconnectPrimary, account.status_detail === 'quota_401' ? copy.quota401Hint : localizedQError].filter(Boolean).join(' ')
        : account.status_detail === 'quota_401'
          ? copy.quota401Hint
          : localizedQError || account.last_error_message || copy.reauthRequired)
    : ''
  const showQuotaErrorNote = Boolean(localizedQError && !(isDead && (account.status_detail === 'quota_401' || deadCalloutText.includes(localizedQError))))
  const showPoolErrorNote = Boolean(account.last_error_message && !(isDead && deadCalloutText === account.last_error_message))
  const UpIcon = icons.ArrowUp || icons.ChevronUp
  const DownIcon = icons.ArrowDown || icons.ChevronDown
  const switchGreen = enabled && !isDead

  const statusBadgeNode = h(Badge, { variant: meta.badge }, meta.text)
  const pingButtonStyle = {
    active: {
      backgroundColor: 'color-mix(in srgb, var(--ui-green) 12%, var(--ui-bg-elevated))',
      borderColor: 'color-mix(in srgb, var(--ui-green) 45%, var(--ui-stroke-primary))',
      color: 'var(--ui-text-primary)'
    },
    stopped: {
      backgroundColor: 'var(--ui-bg-elevated)',
      borderColor: 'var(--ui-stroke-primary)',
      color: 'var(--ui-text-secondary)'
    },
    off: {
      backgroundColor: 'transparent',
      borderColor: 'var(--ui-stroke-secondary)',
      color: 'var(--ui-text-secondary)'
    }
  }[pingMeta.state]

  return h(
    'div',
    {
      className: 'grid min-w-0 gap-2 rounded-xl border border-(--ui-stroke-secondary) px-3 py-2.5 transition-colors',
      style: isNextPriority
        ? {
            borderLeft: '3px solid var(--ui-green)',
            backgroundColor: 'color-mix(in srgb, var(--ui-green) 6%, var(--ui-bg-secondary))'
          }
        : {
            backgroundColor: isParked
              ? 'color-mix(in srgb, var(--ui-bg-secondary) 45%, transparent)'
              : 'color-mix(in srgb, var(--ui-bg-secondary) 70%, transparent)'
          }
    },
    h(
      'div',
      { className: 'flex min-w-0 items-center justify-between gap-2' },
      h(
        'div',
        { className: 'min-w-0 flex flex-1 flex-wrap items-center gap-2' },
        h(
          'span',
          {
            'data-account-rank': account.index,
            className: 'inline-flex shrink-0 items-center justify-center rounded-md font-mono font-bold tabular-nums',
            style: {
              minWidth: '2.35rem',
              height: '1.75rem',
              paddingInline: '0.45rem',
              fontSize: '0.9375rem',
              lineHeight: 1,
              fontWeight: 700,
              color: 'var(--ui-text-primary)',
              backgroundColor: isNextPriority
                ? 'color-mix(in srgb, var(--ui-green) 18%, var(--ui-bg-elevated))'
                : 'var(--ui-bg-elevated)',
              border: isNextPriority ? '1px solid var(--ui-green)' : '1px solid var(--ui-stroke-primary)'
            }
          },
          `#${account.index}`
        ),
        h(
          'span',
          {
            title: account.label,
            className: 'min-w-0 max-w-full truncate text-sm font-semibold',
            style: { color: isParked ? 'var(--ui-text-secondary)' : 'var(--ui-text-primary)' }
          },
          account.label
        ),
        account.plan &&
          h('span', { className: 'shrink-0 text-xs font-medium', style: { color: 'var(--ui-text-secondary)' } }, account.plan),
        hasDuplicateLabel &&
          account.email &&
          h(
            'span',
            { title: account.email, className: 'min-w-0 max-w-full truncate text-xs', style: { color: 'var(--ui-text-secondary)' } },
            account.email
          ),
        exactExhaustedWall ? h(Tip, { label: copy.exactResetTip(exactExhaustedWall) }, statusBadgeNode) : statusBadgeNode,
        account.is_primary_singleton &&
          h(
            Tip,
            { label: copy.primarySlotTip },
            h(Badge, { variant: 'outline' }, copy.primarySlot)
          ),
        exposeProviders &&
          (account.virtual_provider_id
            ? h(
                Tip,
                { label: copy.seatActiveTip },
                h(Badge, { variant: 'outline', className: 'font-mono' }, account.virtual_provider_id)
              )
            : account.assigned_seat_id &&
              (account.status === 'quota_exhausted' || account.status === 'quota_reserved') &&
              h(
                Tip,
                { label: account.status === 'quota_reserved' ? copy.seatReservedTip : copy.seatPausedTip },
                h(Badge, { variant: 'muted', className: 'font-mono line-through opacity-70' }, account.assigned_seat_id)
              ))
      ),
      h(
        'div',
        { className: 'flex shrink-0 items-center gap-2' },
        h(
          'button',
          {
            type: 'button',
            disabled: busy || !compatible || (!pingMeta.pingOn && (!enabled || isDead)),
            className: 'inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border px-2 text-xs font-medium transition-colors disabled:opacity-50',
            style: pingButtonStyle,
            'aria-label': pingLabel,
            'aria-describedby': pingDescId,
            'aria-haspopup': 'dialog',
            'data-ping-state': pingMeta.state,
            title: pingMeta.title,
            onClick: onPing
          },
          icons.Zap ? h(icons.Zap, { className: 'size-3.5' }) : '⚡',
          pingMeta.state === 'active' &&
            h('span', {
              'aria-hidden': true,
              className: 'size-1.5 rounded-full bg-(--ui-green)'
            }),
          h('span', null, pingMeta.word)
        ),
        h('span', { id: pingDescId, className: 'sr-only' }, pingMeta.title),
        h(
          'button',
          {
            type: 'button',
            role: 'switch',
            'aria-label': copy.enableAccount(controlLabel),
            'aria-checked': enabled,
            disabled: busy || !compatible || isDead,
            title: copy.enableAccount(controlLabel),
            className: cn(
              'inline-flex h-7 w-12 shrink-0 items-center rounded-full border p-1 transition-colors disabled:opacity-50',
              enabled ? 'justify-end' : 'justify-start'
            ),
            style: {
              backgroundColor: switchGreen ? 'var(--ui-green)' : 'var(--ui-bg-elevated)',
              borderColor: switchGreen ? 'var(--ui-green)' : 'var(--ui-stroke-primary)'
            },
            onClick: () => onToggle(account)
          },
          h('span', {
            className: 'size-4 rounded-full',
            style: { backgroundColor: switchGreen ? 'var(--ui-bg-chrome)' : 'var(--ui-text-secondary)' }
          })
        )
      )
    ),
    isDead
      ? h(
          'div',
          {
            role: 'status',
            className: 'flex items-start gap-2 rounded-lg border px-3 py-2 text-xs leading-relaxed',
            style: {
              borderColor: 'color-mix(in srgb, var(--dt-destructive) 35%, transparent)',
              backgroundColor: 'color-mix(in srgb, var(--dt-destructive) 10%, transparent)',
              color: 'var(--ui-text-primary)'
            }
          },
          icons.AlertCircle && h(icons.AlertCircle, { className: 'mt-0.5 size-3.5 shrink-0', style: { color: 'var(--dt-destructive)' } }),
          h('span', null, deadCalloutText)
        )
      : !isParked &&
        h(
          'div',
          { className: 'grid min-w-0 gap-3 sm:grid-cols-2' },
          h(QuotaBar, {
            label: copy.sessionWindowLabel,
            shortLabel: copy.sessionShort,
            applicable: q.session_applicable,
            usedPct: q.session_used_pct,
            resetIso: q.session_reset_at,
            fetchedAt: q.fetched_at,
            blockedByWeekly: weeklyExhausted,
            reserveFloorPct: reserve5hPct,
            uncertain: Boolean(q.uncertain),
            copy,
            lang
          }),
          h(QuotaBar, {
            label: copy.weeklyWindowLabel,
            shortLabel: copy.weeklyShort,
            applicable: q.weekly_applicable,
            usedPct: q.weekly_used_pct,
            resetIso: q.weekly_reset_at,
            fetchedAt: q.fetched_at,
            blockedByWeekly: false,
            reserveFloorPct: reserve7dPct,
            uncertain: Boolean(q.uncertain),
            copy,
            lang
          })
        ),
    quotaHealthy &&
      h('p', { role: 'status', className: 'text-xs text-(--ui-text-secondary)' }, copy.recoveredCooldownNote),
    h(
      'div',
      { className: 'flex flex-wrap items-center justify-between gap-2 pt-0.5' },
      h(
        'div',
        { className: 'flex min-w-0 flex-1 flex-wrap items-center gap-1.5' },
        totalAccounts >= 2 &&
          !isDead &&
          h(
            Fragment,
            null,
            h(
              Tip,
              { label: copy.moveUpTip(Math.max(1, account.index - 1)) },
              h(
                Button,
                {
                  size: 'sm',
                  variant: 'ghost',
                  className: 'px-2',
                  'aria-label': `${copy.moveUpTip(Math.max(1, account.index - 1))} · ${controlLabel}`,
                  disabled: busy || !compatible || account.index <= 1,
                  onClick: () => onMovePriority(account.id, account.index - 2)
                },
                UpIcon ? h(UpIcon, { className: 'size-3.5' }) : '↑'
              )
            ),
            h(
              Tip,
              { label: copy.moveDownTip(Math.min(totalAccounts, account.index + 1)) },
              h(
                Button,
                {
                  size: 'sm',
                  variant: 'ghost',
                  className: 'px-2',
                  'aria-label': `${copy.moveDownTip(Math.min(totalAccounts, account.index + 1))} · ${controlLabel}`,
                  disabled: busy || !compatible || account.index >= totalAccounts,
                  onClick: () => onMovePriority(account.id, account.index)
                },
                DownIcon ? h(DownIcon, { className: 'size-3.5' }) : '↓'
              )
            )
          ),
        account.index > 1 &&
          !isDead &&
          !isParked &&
          h(
            Button,
            {
              size: 'sm',
              variant: 'secondary',
              disabled: busy,
              'aria-label': `${copy.useNextBtn} · ${controlLabel}`,
              onClick: () => onMovePriority(account.id, 0, 'promote')
            },
            copy.useNextBtn
          ),
        bankedResets > 0 &&
          !isDead &&
          h(
            Button,
            {
              size: 'sm',
              variant: account.status === 'quota_exhausted' ? 'default' : 'outline',
              disabled: busy || resetPending || isParked,
              'aria-label': `${copy.redeemBtn(bankedResets)} · ${controlLabel}`,
              onClick: () => onRedeemClick(account.id)
            },
            copy.redeemBtn(bankedResets)
          ),
        !account.is_primary_singleton &&
          isDead &&
          h(
            Button,
            {
              size: 'sm',
              variant: 'default',
              disabled: busy,
              'aria-label': `${copy.reauthBtn} · ${controlLabel}`,
              onClick: () => onReauth(account)
            },
            copy.reauthBtn
          ),
        account.status === 'exhausted' &&
          h(
            Button,
            {
              size: 'sm',
              variant: quotaHealthy ? 'secondary' : 'outline',
              disabled: busy || !compatible,
              'aria-label': `${copy.resetCooldownBtn} · ${controlLabel}`,
              onClick: () => onResetRuntime?.(account)
            },
            copy.resetCooldownBtn
          )
      ),
      h(
        Button,
        {
          size: 'sm',
          variant: account.status === 'exhausted' && !quotaHealthy ? 'secondary' : 'ghost',
          disabled: busy || !enabled || (isDead && account.status_detail !== 'quota_401'),
          'aria-label': `${checkQuotaText} · ${controlLabel}`,
          onClick: () => onRefreshOne(account.id)
        },
        checkQuotaText
      ),
      h(
        'details',
        {
          'data-account-actions': true,
          className: cn('min-w-0 text-xs', detailsOpen && 'w-full'),
          onToggle: e => setDetailsOpen(e.currentTarget.open)
        },
        h(
          'summary',
          {
            className: 'cursor-pointer whitespace-nowrap py-1 text-muted-foreground',
            'aria-label': `${detailsSummaryText} · ${controlLabel}`
          },
          detailsSummaryText
        ),
        h(
          'div',
          {
            className: 'mt-2 grid gap-2 rounded-lg border border-(--ui-stroke-secondary) px-3 py-2 text-xs',
            style: { backgroundColor: 'var(--ui-bg-primary)' }
          },
          h(
            'div',
            { className: 'flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground' },
            account.email && h('span', null, account.email),
            h('span', { className: 'font-mono text-xs' }, `id:${account.id}`),
            h('span', { className: 'tabular-nums' }, copy.turnsServed(account.request_count || 0)),
            q.fetched_at && h('span', null, copy.quotaChecked(relativeQuotaTime(q.fetched_at * 1000, lang))),
            exactExhaustedWall && h('span', null, copy.resetTime(exactExhaustedWall)),
            bankedResets > 0 && h('span', { className: 'font-medium text-foreground/85 tabular-nums' }, copy.resetsBanked(bankedResets)),
            (isDead || isParked) && h(AccountStaleQuota, { quota: q, copy })
          ),
          h(PingDetails, { ping, copy, lang }),
          (details.length > 0 || showPoolErrorNote || showQuotaErrorNote) &&
            h(
              'div',
              { className: 'flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground' },
              ...details.map((line, idx) => h('span', { key: `d-${idx}` }, line)),
              showPoolErrorNote &&
                h(
                  'span',
                  { className: 'inline-flex items-center gap-1.5 text-foreground/85' },
                  h(StatusDot, { tone: 'warn' }),
                  copy.lastPoolNote(account.last_error_message)
                ),
              showQuotaErrorNote &&
                h('span', { style: { color: isDead ? 'var(--dt-destructive)' : 'var(--ui-text-secondary)' } }, copy.quotaNote(localizedQError))
            ),
          h(
            'div',
            { className: 'flex flex-wrap items-center gap-2 pt-0.5' },
            ...(account.model_cooldowns || []).map(limit =>
              h(
                'div',
                { key: limit.model, className: 'flex flex-wrap items-center gap-2 text-xs' },
                h(Badge, { variant: 'warn' }, limit.model),
                h('span', null, limit.kind === 'entitlement' ? copy.entitlement : copy.resetTime(formatExactResetWallClock(limit.until * 1000, lang))),
                !isParked &&
                  !isDead &&
                  h(
                    Button,
                    {
                      variant: 'ghost',
                      size: 'sm',
                      disabled: busy,
                      title: copy.clearModel,
                      'aria-label': `${copy.clearLimit} · ${limit.model} · ${controlLabel}`,
                      onClick: () => onReset(account.id, limit.model)
                    },
                    copy.clearLimit
                  )
              )
            ),
            h(
              Button,
              {
                size: 'sm',
                variant: 'ghost',
                disabled: busy,
                'aria-label': `${copy.renameBtn} · ${controlLabel}`,
                onClick: () => onRenameClick(account)
              },
              copy.renameBtn
            ),
            account.can_remove &&
              h(
                Button,
                {
                  size: 'sm',
                  variant: 'ghost',
                  className: 'text-destructive hover:text-destructive',
                  disabled: busy,
                  'aria-label': `${copy.removeBtn} · ${controlLabel}`,
                  onClick: () => onRemoveClick(account)
                },
                copy.removeBtn
              )
          )
        )
      )
    )
  )
}

function newestPoolState(current, incoming) {
  return current?.snapshot_us > incoming?.snapshot_us ? current : incoming
}

function applyPoolState(client, queryKey, next) {
  if (!Array.isArray(next?.accounts)) {
    void client.invalidateQueries({ queryKey, exact: true })
    return client.getQueryData(queryKey)
  }
  // Older protocol 7 servers cannot order reads and writes by snapshot time.
  if (next.snapshot_us == null) void client.cancelQueries({ queryKey, exact: true })
  return client.setQueryData(queryKey, current => newestPoolState(current, next))
}

async function postPoolUpdate(ctx, queryKey, path, body, ownMutation = false) {
  const profile = queryKey.at(-1)
  const previous = queryClient.getQueryState(queryKey)
  const group = pendingUpdates.get(profile) || { pending: 0, observed: 0, recheck: false }
  if (group.pending) group.recheck = true
  group.pending++
  pendingUpdates.set(profile, group)
  let next
  try {
    next = await ctx.rest(path, { method: 'POST', body })
    return next
  } finally {
    const current = queryClient.getQueryState(queryKey)
    const result = next?.refresh_result
    const outcome = { '/refresh-quota': result, '/balance': next?.balance_result, '/activate-model': next?.activate_result }[path]
    const complete = outcome && Array.isArray(next?.accounts) && next.accounts.length === next.summary?.total &&
      next.diagnostics?.protocol === PROTOCOL && next.settings && next.chat_model && Number.isFinite(next.snapshot_us)
    const refreshed = path !== '/refresh-quota' || (next?.quota_stale === false &&
      Number.isInteger(result?.updated) && result.updated >= 0 && !result.in_progress && !Object.keys(result.errors || {}).length)
    const concurrent = previous?.dataUpdateCount !== current?.dataUpdateCount ||
      current?.fetchStatus === 'fetching' || queryClient.isMutating() > Number(ownMutation) ||
      group.observed > (next?.snapshot_us || 0) || current?.data?.snapshot_us > next?.snapshot_us
    group.recheck ||= !complete || !refreshed || concurrent
    if (--group.pending === 0) {
      pendingUpdates.delete(profile)
      if (group.recheck) await queryClient.invalidateQueries({ queryKey, exact: true })
      else applyPoolState(queryClient, queryKey, next)
    }
    invalidateModelAndReadinessCaches(queryClient, path === '/activate-model')
  }
}

async function runPoolAction(ctx, path, body, queryKey, copy = paletteCopy()) {
  const key = queryKey || [...QUERY_ROOT, host.state.profile?.get?.() || 'default']
  try {
    const data = await postPoolUpdate(ctx, key, path, body, Boolean(queryKey))
    if (!data?.refresh_result && !data?.balance_result && !data?.activate_result) throw new Error()
    if (path === '/refresh-quota') {
      notifyRefresh(data?.refresh_result, copy)
    } else if (path === '/balance') {
      host.notify(balanceMessage(data?.balance_result, copy))
    } else {
      const info = data?.activate_result
      host.notify(info ? copy.switchedChatToast(info.provider, info.model) : copy.switchDone)
    }
  } catch (err) {
    const fallback = { '/refresh-quota': copy.quotaFailed, '/balance': copy.balanceFailed, '/activate-model': copy.switchFailed }
    if (err?.message?.includes('account_not_found')) host.notifyError(copy.accountGone)
    else if (err?.message?.includes('selection_changed')) host.notifyError(copy.selectionChanged)
    else host.notifyError(errorText(err, fallback[path]))
  }
}

function usePoolState(ctx, queryKey) {
  const query = useQuery({
    queryKey,
    structuralSharing: newestPoolState,
    queryFn: () => ctx.rest('/state'),
    staleTime: 15_000,
    refetchOnWindowFocus: current => {
      const deadline = current.state.data?.next_check_at
      return deadline && deadline * 1000 <= Date.now() ? 'always' : true
    },
    refetchInterval: current => {
      const due = current.state.data?.next_check_at
      return due ? Math.max(5_000, Math.min(60_000, due * 1000 - Date.now() + 500)) : 60_000
    }
  })
  const due = query.data?.diagnostics?.protocol === PROTOCOL && query.data.quota_stale
  useEffect(() => {
    if (!due) return
    void queryClient.fetchQuery({
      queryKey: [...queryKey, 'refresh'],
      staleTime: 10_000,
      retry: false,
      queryFn: async () => {
        await postPoolUpdate(ctx, queryKey, '/refresh-quota', { force: false })
        return true
      }
    }).catch(() => queryClient.invalidateQueries({ queryKey, exact: true, refetchType: 'none' }))
  }, [ctx, queryKey, due, query.dataUpdatedAt])
  return query
}

function modelBlocked(account, model) {
  return account.model_cooldowns?.some(limit => limit.model === model && limit.until * 1000 > Date.now())
}

function eventLabel(event, copy) {
  if (event.kind.startsWith('ping_')) return 'Auto-ping · ' + copy.ping[event.kind.slice(5)]
  if (event.kind === 'preferred' && event.slot > 1) return copy.events.backup
  return copy.events[event.kind]
}

function PoolDetails({ data, lang, copy }) {
  const selected = useValue(host.state.model)
  const info = data.diagnostics
  const history = data.history || []
  const incompatible = info?.protocol !== PROTOCOL || info?.backend_version !== DESKTOP_VERSION || info?.restart_required
  const lastChecked = info?.last_quota_at ? formatExactResetWallClock(info.last_quota_at * 1000, lang) : copy.notFetchedYet
  const rows = [
    ['Desktop', DESKTOP_VERSION],
    ['Backend', info?.backend_version || '–'],
    [copy.defaultProvider, data.chat_model?.provider || '–'],
    [copy.focusedModel, selected || '–'],
    [copy.sources[data.chat_model?.catalog_source] || 'Models', data.chat_model?.available_models?.length ?? '–'],
    [copy.lastChecked, lastChecked]
  ]
  return h('div', { className: 'grid gap-3 text-xs text-muted-foreground' },
    incompatible && h('p', { className: 'text-destructive', role: 'alert' }, copy.restart),
    h('details', null,
      h('summary', { className: 'cursor-pointer text-sm text-foreground' }, copy.history),
      h('div', { className: 'mt-2 grid max-h-64 gap-2 overflow-auto' },
        history.length === 0 && copy.historyEmpty,
        ...history.map((event, index) =>
          h('div', { key: index, className: 'flex flex-wrap gap-3 tabular-nums' },
            h('time', null, formatExactResetWallClock(event.at * 1000, lang)),
            h('span', null, event.from_slot ? '#' + event.from_slot + ' → #' + event.slot : '#' + event.slot),
            h('span', null, eventLabel(event, copy))
          )
        )
      )
    ),
    h('details', { open: incompatible || undefined },
      h('summary', { className: 'cursor-pointer text-sm text-foreground' }, copy.diagnostics),
      h('dl', { className: 'mt-2 grid gap-2 sm:grid-cols-2' },
        ...rows.map(([label, value]) => h('div', { key: label, className: 'flex flex-wrap gap-2' },
          h('dt', null, label), h('dd', { className: 'text-foreground' }, String(value))
        ))
      )
    )
  )
}

function CodexMultiAccountSettingsPage({ ctx }) {
  const activeProfile = useValue(host.state.profile)
  return h(ProfileSettings, { key: activeProfile || 'default', ctx, activeProfile })
}

function parkReasons(account, data) {
  if (!account || account.status === 'parked') return []
  const reasons = []
  if (account.assigned_seat_id && data.chat_model?.provider === account.assigned_seat_id) reasons.push('pinned')
  if (account.status === 'ok' && !account.model_blocked && data.summary?.eligible === 1) reasons.push('last')
  return reasons
}

function ReserveSettingRow({ title, description, hint, enabled, pct, disabled, copy, onChange }) {
  const effectivePct = Number.isInteger(pct) ? pct : 10
  const [draft, setDraft] = useState(String(effectivePct))
  const [error, setError] = useState('')

  useEffect(() => {
    setDraft(String(effectivePct))
    setError('')
  }, [effectivePct])

  const parseDraft = value => {
    const trimmed = String(value || '').trim()
    if (!/^[0-9]+$/.test(trimmed)) return null
    const n = Number(trimmed)
    return n >= 1 && n <= 99 ? n : null
  }

  const commitPct = () => {
    if (disabled) return
    const parsed = parseDraft(draft)
    if (parsed === null) {
      setError(copy.reserveInvalidPct)
      return
    }
    setError('')
    onChange({ pct: parsed })
  }

  const toggle = () => {
    if (disabled) return
    if (!enabled && draft.trim() !== String(effectivePct)) {
      const parsed = parseDraft(draft)
      if (parsed === null) {
        setError(copy.reserveInvalidPct)
        return
      }
      setError('')
      onChange({ enabled: true, pct: parsed })
      return
    }
    setError('')
    onChange({ enabled: !enabled })
  }

  return h(ListRow, {
    title,
    description,
    hint,
    action: h('div', { className: 'grid justify-items-end gap-1' },
      h('div', { className: 'flex items-center gap-2' },
        h(Input, {
          type: 'number',
          min: 1,
          max: 99,
          step: 1,
          inputMode: 'numeric',
          className: 'h-8 w-20 text-right text-xs tabular-nums',
          'aria-label': copy.reserveInputLabel(title),
          value: draft,
          disabled,
          onChange: e => {
            setDraft(e.target.value)
            if (error) setError('')
          },
          onKeyDown: e => {
            if (isSubmitEnter(e)) {
              e.preventDefault()
              commitPct()
            }
          }
        }),
        h('span', { className: 'text-xs text-muted-foreground' }, '%'),
        h(Button, {
          size: 'sm',
          variant: 'secondary',
          disabled: disabled || draft.trim() === String(effectivePct),
          onClick: commitPct
        }, copy.reserveSaveBtn),
        h('button', {
          type: 'button',
          role: 'checkbox',
          'aria-label': title,
          'aria-checked': Boolean(enabled),
          disabled,
          title,
          className: cn('inline-flex h-7 w-12 shrink-0 items-center rounded-full border p-1 transition-colors disabled:opacity-50',
            enabled ? 'justify-end' : 'justify-start'),
          style: {
            backgroundColor: enabled ? 'var(--ui-green)' : 'var(--ui-bg-elevated)',
            borderColor: enabled ? 'var(--ui-green)' : 'var(--ui-stroke-primary)'
          },
          onClick: toggle
        }, h('span', { className: 'size-4 rounded-full', style: { backgroundColor: enabled ? 'var(--ui-bg-chrome)' : 'var(--ui-text-secondary)' } }))
      ),
      error && h('span', { role: 'alert', className: 'text-xs text-destructive' }, error)
    )
  })
}

function ProfileSettings({ ctx, activeProfile }) {
  const qc = useQueryClient()
  const i18nCtx = useSafeI18n()
  const appLocale = i18nCtx?.locale || 'en'
  const queryKey = useMemo(() => [...QUERY_ROOT, activeProfile || 'default'], [activeProfile])

  const [addModalOpen, setAddModalOpen] = useState(false)
  const [reauthTarget, setReauthTarget] = useState(null)
  const [renameTarget, setRenameTarget] = useState(null)
  const [pingTarget, setPingTarget] = useState(null)
  const [parkTarget, setParkTarget] = useState(null)
  const [removeTarget, setRemoveTarget] = useState(null)
  const [redeemTarget, setRedeemTarget] = useState(null)
  const [resetRuntimeTarget, setResetRuntimeTarget] = useState(null)

  const stateQuery = usePoolState(ctx, queryKey)

  const data = stateQuery.data || {}
  const settings = data.settings || {
    expose_account_providers: true,
    auto_promote_least_used: false,
    quota_refresh_minutes: 5,
    reserve_5h_enabled: false,
    reserve_5h_pct: 10,
    reserve_7d_enabled: false,
    reserve_7d_pct: 10,
    ui_language: 'auto'
  }
  const lang = resolveUiLang(settings.ui_language, appLocale)
  const copy = MESSAGES[lang] || MESSAGES.en

  const refreshPoolState = (nextData, triggerReadinessCheck = false) => {
    const latest = applyPoolState(qc, queryKey, nextData)
    invalidateModelAndReadinessCaches(qc, triggerReadinessCheck)
    return latest
  }

  const runAction = useMutation({
    mutationFn: ({ path, method = 'POST', body }) => ctx.rest(path, { method, body }),
    onSuccess: (nextData, { checkReadiness }) => {
      if (nextData?.move_result?.history_saved === false) host.notify(copy.historyFailed)
      return refreshPoolState(nextData, checkReadiness)
    },
    onError: async (err, { inDialog, parkId }) => {
      const parsed = parseApiError(err)
      if (parsed.code === 'park_changed' || err?.message?.includes('park_changed')) {
        setParkTarget(null)
        await qc.invalidateQueries({ queryKey })
        host.notifyError(copy.parkChanged)
        const updated = qc.getQueryData(queryKey)
        const account = updated?.accounts?.find(row => row.id === parkId)
        if (parkReasons(account, updated).length) setParkTarget(parkId)
        return
      }
      if (parsed.code === 'cooldown_changed') {
        setResetRuntimeTarget(null)
        host.notifyError(copy.cooldownChanged)
      } else if (parsed.code === 'order_changed' || err?.message?.includes('order_changed')) {
        host.notifyError(copy.orderChanged)
      } else if (parsed.code === 'account_not_found') {
        setRenameTarget(null)
        setRemoveTarget(null)
        setRedeemTarget(null)
        setParkTarget(null)
        setResetRuntimeTarget(null)
        host.notifyError(copy.accountGone)
      } else if (!inDialog) {
        host.notifyError(errorText(err, copy.actionFailed))
      }
      return qc.invalidateQueries({ queryKey })
    }
  })

  const poolAction = useMutation({
    mutationFn: ({ path, body }) => runPoolAction(ctx, path, body, queryKey, copy)
  })

  const accounts = Array.isArray(data.accounts) ? data.accounts : []
  const duplicateLabels = useMemo(() => duplicateLabelSet(accounts), [accounts])

  if (stateQuery.isLoading) {
    return h(
      'div',
      { className: 'grid min-h-64 place-items-center py-12' },
      h(Loader, null)
    )
  }

  if (stateQuery.isError) {
    return h(
      'div',
      { className: 'py-10' },
      h(
        ErrorState,
        {
          title: copy.errorTitle,
          description: String(stateQuery.error?.message).includes('state.json')
            ? copy.stateUnavailable
            : stateQuery.error?.message || copy.errorDesc
        },
        h(
          'div',
          { className: 'flex justify-center' },
          h(Button, { onClick: () => void stateQuery.refetch(), variant: 'secondary', size: 'sm' }, copy.retryBtn)
        )
      )
    )
  }

  const summary = data.summary || { total: 0, healthy: 0, parked: 0, quota_reserved: 0, quota_exhausted: 0, exhausted: 0, dead: 0 }
  const reserve5hPct = settings.reserve_5h_enabled ? Number(settings.reserve_5h_pct) || null : null
  const reserve7dPct = settings.reserve_7d_enabled ? Number(settings.reserve_7d_pct) || null : null
  const deadCount = summary.dead ?? accounts.filter(a => a.status === 'dead').length
  const strategy = data.strategy || 'fill_first'
  const anyBusy =
    runAction.isPending ||
    poolAction.isPending
  const activeSeatIds = accounts.map(a => a.virtual_provider_id).filter(Boolean)
  const resetOption = accounts.find(a => a.id === data.reset_target)
  const resetOwner = accounts.find(a => a.index === data.reset_owner_slot)
  const redeemAccount = accounts.find(a => a.id === redeemTarget)
  const resetRuntimeAccount = accounts.find(a => a.id === resetRuntimeTarget && a.status === 'exhausted')
  const pingAccount = accounts.find(a => a.id === pingTarget?.id)
  const parkAccount = accounts.find(a => a.id === parkTarget && a.status !== 'parked')
  const parkWarning = account => parkReasons(account, data)
    .map(reason => reason === 'pinned' ? copy.turnOffPin : copy.turnOffLast).join(' ')
  const toggle = account => {
    const action = account.status === 'parked' ? 'unpark' : 'park'
    runAction.mutate({ path: '/accounts/' + encodeURIComponent(account.id) + '/' + action, body: {}, parkId: account.id })
  }
  const currentRefreshMin = Number(settings.quota_refresh_minutes) || 5
  const intervalChoices = REFRESH_INTERVAL_PRESETS.includes(currentRefreshMin)
    ? REFRESH_INTERVAL_PRESETS
    : [...REFRESH_INTERVAL_PRESETS, currentRefreshMin].sort((a, b) => a - b)
  const nextToggleLang = lang === 'vi' ? 'en' : 'vi'
  const activeReserveParts = [
    reserve5hPct && `${copy.sessionShort} ${reserve5hPct}%`,
    reserve7dPct && `${copy.weeklyShort} ${reserve7dPct}%`
  ].filter(Boolean)
  const refreshingTarget = poolAction.isPending && poolAction.variables?.path === '/refresh-quota'
    ? poolAction.variables?.body?.entry_id ?? null
    : undefined
  const poolOrderSummary = strategy === 'fill_first'
    ? ['Pool', summary.model, 'Fill First' + (summary.next_slot ? ' -> #' + summary.next_slot : '')].filter(Boolean).join(' · ')
    : [summary.model && copy.selection(summary.model), copy.strategyLabels[strategy]].filter(Boolean).join(' · ')

  return h(
    'div',
    { className: 'mx-auto grid max-w-3xl gap-3 pt-1 pb-20' },
    h(
      'div',
      { className: 'flex flex-wrap items-center justify-between gap-3' },
      h(
        'div',
        { className: 'grid gap-1' },
        h(
          'div',
          { className: 'flex flex-wrap items-center gap-2' },
          h('h2', { className: 'text-base font-semibold text-foreground' }, copy.pageTitle),
          h(
            Badge,
            {
              variant:
                (summary.eligible ?? summary.healthy) > 0
                  ? 'success'
                  : deadCount > 0
                    ? 'destructive'
                    : summary.total > 0
                      ? 'warn'
                      : 'muted'
            },
            copy.readyBadge(summary.eligible ?? summary.healthy, summary.enabled ?? summary.total)
          ),
          deadCount > 0 && h(Badge, { variant: 'destructive' }, copy.reauthBadge(deadCount)),
          (summary.quota_reserved || 0) > 0 && h(Badge, { variant: 'warn' }, copy.quotaReservedBadge(summary.quota_reserved)),
          (summary.quota_exhausted || 0) > 0 && h(Badge, { variant: 'warn' }, copy.quotaZeroBadge(summary.quota_exhausted)),
          summary.exhausted > 0 && h(Badge, { variant: 'warn' }, copy.cooldownBadge(summary.exhausted)),
          summary.parked > 0 && h(Badge, { variant: 'muted' }, copy.parkedBadge(summary.parked))
        ),
        h('p', { className: 'text-xs text-muted-foreground' }, copy.pageSubtitle)
      ),
      h(
        'div',
        { className: 'flex flex-wrap items-center gap-2' },
        h(
          Button,
          {
            size: 'sm',
            variant: 'ghost',
            disabled: anyBusy,
            onClick: () => runAction.mutate({ path: '/settings', body: { ui_language: nextToggleLang } })
          },
          lang === 'vi' ? 'VI · Tiếng Việt' : 'EN · English'
        ),
        accounts.length > 0 &&
          h(
            Button,
            {
              size: 'sm',
              variant: 'outline',
              disabled: anyBusy,
              onClick: () => poolAction.mutate({ path: '/refresh-quota', body: { entry_id: null, force: true } })
            },
            poolAction.isPending && poolAction.variables?.path === '/refresh-quota' ? copy.checkingBtn : copy.refreshAllBtn
          ),
        accounts.length > 1 &&
          h(
            Button,
            {
              size: 'sm',
              variant: 'secondary',
              disabled: anyBusy,
              onClick: () => poolAction.mutate({ path: '/balance', body: {} })
            },
            copy.balanceBtn
          ),
        h(
          Button,
          {
            size: 'sm',
            onClick: () => {
              setReauthTarget(null)
              setAddModalOpen(true)
            }
          },
          copy.addAccountBtn
        )
      )
    ),
    (data.ping_pool?.configured > 1 || data.ping_pool?.paused) &&
      h('div', { className: 'flex flex-wrap items-center gap-2 text-xs text-muted-foreground' },
        h('button', {
          'data-pause-pings': true, type: 'button', className: 'rounded-md border px-3 py-2 text-foreground',
          disabled: anyBusy || data.diagnostics?.protocol !== PROTOCOL,
          onClick: () => runAction.mutate({ path: '/ping-pause', body: { paused: !data.ping_pool.paused } })
        }, data.ping_pool.paused ? copy.resumePings : copy.pausePings),
        !data.ping_pool.paused && copy.poolMaximum(data.ping_pool.daily_max)
      ),
    h(ChatModelBanner, {
      chatModel: data.chat_model,
      accounts,
      busy: anyBusy || data.diagnostics?.protocol !== PROTOCOL || data.diagnostics?.restart_required,
      copy,
      onActivate: (provider, model) => poolAction.mutate({ path: '/activate-model', body: { provider, model } })
    }),
    accounts.length > 0 && h('div', { className: 'grid gap-1.5 text-xs text-muted-foreground' },
      activeReserveParts.length > 0 &&
        h(
          'div',
          {
            'data-active-reserve': true,
            className: 'flex flex-wrap items-center gap-2 rounded-lg border border-(--ui-stroke-secondary) px-3 py-1.5 text-xs',
            style: { backgroundColor: 'var(--ui-bg-secondary)', color: 'var(--ui-text-primary)' }
          },
          h('span', { 'aria-hidden': true, className: 'size-1.5 rounded-full', style: { backgroundColor: 'var(--ui-status-warning, #b45309)' } }),
          h('span', { className: 'font-medium' }, copy.activeReserveLabel + ':'),
          h('span', { className: 'tabular-nums', style: { color: 'var(--ui-text-secondary)' } }, activeReserveParts.join(' · '))
        ),
      poolOrderSummary &&
        (strategy === 'fill_first' && accounts.length > 1
          ? h(Tip, { label: copy.reviewOrder }, h('span', { style: { color: 'var(--ui-text-secondary)' } }, poolOrderSummary))
          : h('span', null, poolOrderSummary)),
      summary.unknown > 0 && h('span', { role: 'status' }, copy.unverified(summary.unknown)),
      data.reset_pending && h('span', { role: 'status' },
        resetOwner
          ? [copy.resetOwner(resetOwner.index), ({ parked: copy.resetParked, dead: copy.resetReconnect })[resetOwner.status] || copy.resetRefresh].join(' ')
          : data.reset_status === 'reset' ? copy.resetDone : copy.resetPending
      ),
      !data.reset_pending && resetOption && h('span', { role: 'status' }, copy.resetSuggestion(resetOption.index))
    ),
    accounts.length === 0
      ? h(
          'div',
          {
            className: 'rounded-xl border border-(--ui-stroke-secondary) bg-(--ui-bg-tertiary)/40 p-6'
          },
          h(EmptyState, {
            title: copy.emptyTitle,
            description: copy.emptyDesc
          })
        )
      : h(
          'div',
          { className: 'grid gap-2.5' },
          ...accounts.map(acc => {
            const normLabel = normalizedAccountLabel(acc.label)
            const enabled = acc.enabled ?? acc.status !== 'parked'
            const checking = refreshingTarget !== undefined && (refreshingTarget === acc.id || (refreshingTarget === null && enabled && acc.status !== 'dead'))
            return h(AccountCard, {
              key: acc.id,
              account: acc,
              totalAccounts: accounts.length,
              nextSlot: summary.next_slot,
              resetPending: data.reset_pending,
              busy: anyBusy,
              checking,
              exposeProviders: Boolean(settings.expose_account_providers),
              hasDuplicateLabel: Boolean(normLabel && duplicateLabels.has(normLabel)),
              reserve5hPct,
              reserve7dPct,
              copy,
              lang,
              onMovePriority: (id, priority, origin = 'arrow') => {
                const body = { priority, origin }
                if (origin === 'arrow') body.expected_order = accounts.map(row => row.id)
                runAction.mutate({ path: '/accounts/' + encodeURIComponent(id) + '/promote', body })
              },
              compatible: data.diagnostics?.protocol === PROTOCOL && !data.diagnostics?.restart_required,
              onToggle: account => parkWarning(account) ? setParkTarget(account.id) : toggle(account),
              onPing: () => setPingTarget(acc),
              onReset: (id, model) => runAction.mutate({ path: `/accounts/${encodeURIComponent(id)}/reset`, body: { model } }),
              onResetRuntime: target => setResetRuntimeTarget(target.id),
              onRedeemClick: target => setRedeemTarget(target),
              onReauth: target => {
                setReauthTarget(target)
                setAddModalOpen(true)
              },
              onRenameClick: target => setRenameTarget(target),
              onRemoveClick: target => setRemoveTarget(target),
              onRefreshOne: id => poolAction.mutate({ path: '/refresh-quota', body: { entry_id: id, force: true } })
            })
          })
        ),
    h(Separator, null),
    h(
      'div',
      { className: 'grid divide-y divide-border/50' },
      h(ListRow, {
        title: copy.strategyTitle,
        description: copy.strategyDesc,
        action: h(
          Select,
          {
            value: strategy,
            onValueChange: val => runAction.mutate({ path: '/strategy', body: { strategy: val } })
          },
          h(SelectTrigger, { className: 'w-72' }, h(SelectValue, null)),
          h(
            SelectContent,
            null,
            ...Object.entries(copy.strategyLabels).map(([val, text]) => h(SelectItem, { key: val, value: val }, text))
          )
        )
      }),
      h(ToggleRow, {
        label: copy.virtualTitle,
        description: copy.virtualDesc,
        hint:
          activeSeatIds.length > 0
            ? copy.virtualHintActive(activeSeatIds.join(', '))
            : settings.expose_account_providers
              ? copy.virtualHintEmpty
              : copy.virtualHintOff,
        checked: Boolean(settings.expose_account_providers),
        disabled: anyBusy,
        onChange: on =>
          runAction.mutate({
            path: '/settings',
            body: { expose_account_providers: on }
          })
      }),
      h(ToggleRow, {
        label: copy.autoReset,
        description: [copy.autoResetDesc, data.reset_blocked === 'parked' && copy.resetPaused].filter(Boolean).join(' '),
        checked: Boolean(settings.auto_redeem_reset),
        disabled: anyBusy || data.diagnostics?.protocol !== PROTOCOL,
        onChange: on => runAction.mutate({ path: '/settings', body: { auto_redeem_reset: on } })
      }),
      strategy !== 'fill_first' && h(ToggleRow, {
        label: copy.autoPromoteTitle,
        description: copy.autoPromoteDesc,
        checked: Boolean(settings.auto_promote_least_used),
        disabled: anyBusy,
        onChange: on =>
          runAction.mutate({
            path: '/settings',
            body: { auto_promote_least_used: on }
          })
      }),
      h(ListRow, {
        title: copy.refreshIntervalTitle,
        description: copy.refreshIntervalDesc,
        action: h(
          Select,
          {
            value: String(currentRefreshMin),
            onValueChange: val =>
              runAction.mutate({
                path: '/settings',
                body: { quota_refresh_minutes: Number(val) }
              })
          },
          h(SelectTrigger, { className: 'w-48' }, h(SelectValue, null)),
          h(
            SelectContent,
            null,
            ...intervalChoices.map(mins =>
              h(SelectItem, { key: String(mins), value: String(mins) }, copy.intervalLabel(mins))
            )
          )
        )
      }),
      h(ReserveSettingRow, {
        title: copy.reserve5hTitle,
        description: copy.reserve5hDesc,
        enabled: Boolean(settings.reserve_5h_enabled),
        pct: settings.reserve_5h_pct,
        disabled: anyBusy || data.diagnostics?.protocol !== PROTOCOL,
        copy,
        onChange: patch => runAction.mutate({
          path: '/settings',
          body: {
            ...(patch.enabled !== undefined ? { reserve_5h_enabled: patch.enabled } : {}),
            ...(patch.pct !== undefined ? { reserve_5h_pct: patch.pct } : {})
          }
        })
      }),
      h(ReserveSettingRow, {
        title: copy.reserve7dTitle,
        description: copy.reserve7dDesc,
        enabled: Boolean(settings.reserve_7d_enabled),
        pct: settings.reserve_7d_pct,
        disabled: anyBusy || data.diagnostics?.protocol !== PROTOCOL,
        copy,
        onChange: patch => runAction.mutate({
          path: '/settings',
          body: {
            ...(patch.enabled !== undefined ? { reserve_7d_enabled: patch.enabled } : {}),
            ...(patch.pct !== undefined ? { reserve_7d_pct: patch.pct } : {})
          }
        })
      }),
      h('p', { className: 'py-2 text-xs leading-relaxed text-muted-foreground' }, copy.reserveCaveat),
      h(ListRow, {
        title: copy.languageTitle,
        description: copy.languageDesc,
        action: h(
          Select,
          {
            value: String(settings.ui_language || 'auto'),
            onValueChange: val =>
              runAction.mutate({
                path: '/settings',
                body: { ui_language: val }
              })
          },
          h(SelectTrigger, { className: 'w-56' }, h(SelectValue, null)),
          h(
            SelectContent,
            null,
            ...Object.entries(copy.languageChoices).map(([val, text]) => h(SelectItem, { key: val, value: val }, text))
          )
        )
      })
    ),
    h(PoolDetails, { data, copy, lang }),
    h(AddAccountDialog, {
      ctx,
      open: addModalOpen,
      browserReady: data.diagnostics?.protocol === PROTOCOL && !data.diagnostics?.restart_required,
      targetAccount: reauthTarget,
      targetLabel: accountControlLabel(reauthTarget, duplicateLabels),
      copy,
      onClose: () => {
        setAddModalOpen(false)
        setReauthTarget(null)
      },
      onSuccess: nextData => refreshPoolState(nextData, true)
    }),
    h(RenameAccountDialog, {
      account: renameTarget,
      accountLabel: accountControlLabel(renameTarget, duplicateLabels),
      open: Boolean(renameTarget),
      copy,
      onClose: () => setRenameTarget(null),
      onRename: (id, label) => runAction.mutateAsync({
        path: `/accounts/${encodeURIComponent(id)}/label`, body: { label }, inDialog: true
      })
    }),
    h(RedeemResetDialog, {
      account: redeemAccount,
      accountLabel: accountControlLabel(redeemAccount, duplicateLabels),
      open: Boolean(redeemAccount),
      copy,
      onClose: () => setRedeemTarget(null),
      onRedeem: async (id, force) => {
        await runAction.mutateAsync({
          path: `/accounts/${encodeURIComponent(id)}/redeem-reset`, body: { force }, inDialog: true, checkReadiness: true
        })
        host.notify(copy.resetSuccess)
      }
    }),
    pingAccount && data.diagnostics?.protocol === PROTOCOL && !data.diagnostics?.restart_required && h(PingDialog, {
      key: pingAccount.id,
      initial: pingTarget, account: pingAccount, accountLabel: accountControlLabel(pingAccount, duplicateLabels), pool: data.ping_pool, ctx, copy, lang, onSaved: refreshPoolState, onClose: () => setPingTarget(null),
      onReview: updated => {
        const latest = refreshPoolState(updated)
        const row = latest?.accounts?.find(a => a.id === pingAccount.id)
        setPingTarget(row || null)
        return row
      }
    }),
    h(ConfirmDialog, {
      key: parkAccount?.id + ':' + parkWarning(parkAccount),
      open: Boolean(parkAccount && parkWarning(parkAccount)),
      onClose: () => setParkTarget(null),
      title: copy.turnOffTitle(accountControlLabel(parkAccount, duplicateLabels)),
      description: parkWarning(parkAccount),
      confirmLabel: copy.turnOff,
      onConfirm: async () => {
        if (!parkAccount || anyBusy) return
        await runAction.mutateAsync({
          path: '/accounts/' + encodeURIComponent(parkAccount.id) + '/park',
          body: { confirmations: parkReasons(parkAccount, data) }, parkId: parkAccount.id, inDialog: true
        })
        setParkTarget(null)
      }
    }),
    h(ConfirmDialog, {
      open: Boolean(resetRuntimeAccount),
      onClose: () => setResetRuntimeTarget(null),
      title: copy.resetCooldownTitle(accountControlLabel(resetRuntimeAccount, duplicateLabels)),
      description: resetRuntimeDescription(resetRuntimeAccount, copy),
      confirmLabel: copy.resetCooldownBtn,
      onConfirm: async () => {
        if (!resetRuntimeAccount || anyBusy) return
        await runAction.mutateAsync({
          path: `/accounts/${encodeURIComponent(resetRuntimeAccount.id)}/reset-runtime`,
          body: {
            expected_until: resetRuntimeAccount.runtime_cooldown_until ?? undefined,
            expected_reason: resetRuntimeAccount.last_error_reason ?? undefined
          },
          inDialog: true,
          checkReadiness: true
        })
        setResetRuntimeTarget(null)
      }
    }),
    h(ConfirmDialog, {
      open: Boolean(removeTarget),
      onClose: () => setRemoveTarget(null),
      title: copy.removeTitle(accountControlLabel(removeTarget, duplicateLabels)),
      description: copy.removeDesc,
      confirmLabel: copy.removeConfirmBtn,
      destructive: true,
      onConfirm: async () => {
        if (!removeTarget) return
        await runAction.mutateAsync({
          path: `/accounts/${encodeURIComponent(removeTarget.id)}`, method: 'DELETE', inDialog: true, checkReadiness: true
        })
      }
    })
  )
}

function CodexPoolStatusbarChip({ ctx }) {
  const i18nCtx = useSafeI18n()
  const appLocale = i18nCtx?.locale || 'en'
  const activeProfile = useValue(host.state.profile)
  const queryKey = useMemo(() => [...QUERY_ROOT, activeProfile || 'default'], [activeProfile])

  const stateQuery = usePoolState(ctx, queryKey)

  const data = stateQuery.data
  const total = data?.summary?.enabled ?? data?.summary?.total ?? 0
  if (!data?.summary?.total) return null

  const lang = resolveUiLang(data?.settings?.ui_language, appLocale)
  const copy = MESSAGES[lang] || MESSAGES.en
  const healthy = data.summary.eligible ?? data.summary.healthy
  const accounts = data.accounts || []
  const preferred = accounts.find(a => a.index === data.summary.next_slot)
  const windows = remainingWindows(preferred?.quota)
  const percentages = windows.map(({ left }) => displayPercent(left) + '%')
  const next = preferred ? ' · → #' + preferred.index : ''
  const leftText = percentages.length ? ' · ' + percentages.join('/') : ''
  const deadCount = data.summary.dead ?? accounts.filter(a => a.status === 'dead').length
  const reserve5h = data.settings?.reserve_5h_enabled ? Number(data.settings.reserve_5h_pct) || 0 : 0
  const reserve7d = data.settings?.reserve_7d_enabled ? Number(data.settings.reserve_7d_pct) || 0 : 0
  const low = windows.some(({ label, left }) => left <= Math.max(LOW_QUOTA_WARN_PCT, label === 'sessionWindowLabel' ? reserve5h : reserve7d))
  const tone = healthy === 0 ? 'bad' : low || preferred?.quota?.uncertain || deadCount > 0 ? 'warn' : 'good'
  const primary = accounts[0]
  const chat = data.chat_model
  const pinned = chat?.using_codex_seat && accounts.find(a => a.assigned_seat_id === chat.provider)
  const primaryDeadShown = preferred?.index > 1 && deadCount === 1 && primary?.status === 'dead'
  const tipText = [
    copy.poolCounts(data.summary.total, total, healthy),
    preferred ? copy.expected(preferred.index, preferred.label) : copy.readyBadge(healthy, total),
    ...windows.map(({ label, left }) => copy[label] + ' · ' + copy.quotaLeft(displayPercent(left))),
    preferred?.index > 1 && '#1 ' + statusMeta(primary, data.summary.next_slot, copy, lang).text,
    deadCount > 0 && !primaryDeadShown && copy.reauthBadge(deadCount),
    data.summary.model,
    pinned && copy.pinnedChat(pinned.index),
    chat?.seat_paused && copy.pinUnavailable,
    chat?.provider && !chat.using_codex_seat && !chat.using_codex_pool && copy.externalChat(chat.provider),
    (primary?.status === 'quota_exhausted' || primary?.status === 'quota_reserved') && primary.cooldown_remaining_seconds &&
      copy.resetTime(formatExactResetWallClock(Date.now() + primary.cooldown_remaining_seconds * 1000, lang)),
    preferred?.quota?.uncertain && copy.unknown
  ].filter(Boolean).join(' · ')

  return h(
    Tip,
    { label: tipText },
    h(
      'button',
      {
        type: 'button',
        onClick: () => host.navigate(pluginSettingsHref(`${PLUGIN_ID}:${SETTINGS_PAGE_ID}`)),
        className:
          'inline-flex items-center gap-1.5 rounded px-1.5 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-(--chrome-action-hover) hover:text-foreground'
      },
      h(StatusDot, { tone }),
      h('span', { className: 'whitespace-nowrap tabular-nums' }, `GPT ${healthy}/${total}${next}${leftText}`)
    )
  )
}

function decorateCodexModelMenuRow(ctx, row) {
  const providerSlug = String(row?.provider || '').trim().toLowerCase()
  if (providerSlug !== 'openai-codex' && !providerSlug.startsWith('codex-')) {
    return null
  }
  const profileKey = String(host.state.profile?.get?.() || 'default')
  const key = [...QUERY_ROOT, profileKey]
  const cached = queryClient.getQueryData(key)
  if (!cached) {
    const now = Date.now()
    const prev = lastPrefetchByProfile.get(profileKey) || 0
    if (now - prev > PREFETCH_COOLDOWN_MS) {
      lastPrefetchByProfile.set(profileKey, now)
      void queryClient.prefetchQuery({
        queryKey: key,
        structuralSharing: newestPoolState,
        queryFn: () => ctx.rest('/state'),
        staleTime: 60_000
      })
    }
    return null
  }

  const accounts = Array.isArray(cached.accounts) ? cached.accounts : []
  if (accounts.length === 0) return null

  if (providerSlug === 'openai-codex') {
    const eligible = accounts.filter(a => a.status === 'ok' && !modelBlocked(a, row.model))
    const total = cached.summary?.enabled ?? accounts.filter(a => a.status !== 'parked').length
    const first = cached.strategy === 'fill_first' ? eligible[0] : null
    const left = tightestRemainingPct(first?.quota)
    const prefix = left === null ? '' : displayPercent(left) + '% · '
    return { badge: prefix + eligible.length + '/' + total }
  }

  const matchedSeat = accounts.find(
    a => a.virtual_provider_id === providerSlug || a.assigned_seat_id === providerSlug
  )
  if (!matchedSeat) return null
  if (matchedSeat.status === 'quota_exhausted') return { badge: '0%' }
  if (matchedSeat.status !== 'ok' || modelBlocked(matchedSeat, row.model)) return { badge: '—' }
  const seatLeft = tightestRemainingPct(matchedSeat.quota)
  return seatLeft !== null ? { badge: `${displayPercent(seatLeft)}%` } : null
}

export default {
  id: PLUGIN_ID,
  name: 'Codex Multi-Account',
  register(ctx) {
    const syncUiCaches = event => {
      const observed = event?.payload?.observed_us
      queryClient.invalidateQueries({
        queryKey: QUERY_ROOT,
        predicate: query => {
          if (query.queryKey.length !== QUERY_ROOT.length + 1) return false
          if (observed && query.state.data?.snapshot_us >= observed) return false
          const group = pendingUpdates.get(query.queryKey.at(-1))
          if (!group) return true
          if (observed) group.observed = Math.max(group.observed, observed)
          else group.recheck = true
          return false
        }
      })
      invalidateModelAndReadinessCaches(queryClient, false)
    }

    ctx.onEvent(`plugin.${PLUGIN_ID}.updated`, syncUiCaches)
    ctx.onEvent(`plugin.${PLUGIN_ID}.settings.changed`, syncUiCaches)

    ctx.registerSettingsPage?.({
      id: SETTINGS_PAGE_ID,
      title: 'Codex Multi-Account',
      icon: 'account',
      order: 15,
      render: () => h(CodexMultiAccountSettingsPage, { ctx })
    })

    ctx.register({
      id: 'statusbar-chip',
      area: STATUSBAR_AREAS.right,
      order: 45,
      render: () => h(CodexPoolStatusbarChip, { ctx })
    })

    if (MODEL_MENU_ROW_AREA) {
      ctx.register({
        id: 'model-menu-quota-badge',
        area: MODEL_MENU_ROW_AREA,
        data: {
          decorate: row => decorateCodexModelMenuRow(ctx, row)
        }
      })
    }

    ctx.registerMany([
      {
        id: 'open-settings',
        area: PALETTE_AREA,
        data: {
          id: 'open-settings',
          get label() { return 'Codex Multi-Account · ' + paletteCopy().paletteManage },
          icon: icons.Users || icons.KeyRound,
          keywords: ['codex', 'chatgpt', 'oauth', 'account', 'pool', 'quota', 'moa'],
          run: () => host.navigate(pluginSettingsHref(`${PLUGIN_ID}:${SETTINGS_PAGE_ID}`))
        }
      },
      {
        id: 'use-for-main-chat',
        area: PALETTE_AREA,
        data: {
          id: 'use-for-main-chat',
          get label() { return 'Codex Multi-Account · ' + paletteCopy().paletteSwitch },
          icon: icons.Cpu || icons.Check,
          keywords: ['codex', 'chatgpt', 'model', 'main', 'switch', 'pool'],
          run: () => runPoolAction(ctx, '/activate-model', { provider: 'openai-codex', model: '' })
        }
      },
      {
        id: 'balance-pool',
        area: PALETTE_AREA,
        data: {
          id: 'balance-pool',
          get label() { return 'Codex Multi-Account · ' + paletteCopy().paletteBalance },
          icon: icons.RefreshCw,
          keywords: ['codex', 'chatgpt', 'balance', 'quota', 'rotate'],
          run: () => runPoolAction(ctx, '/balance', {})
        }
      },
      {
        id: 'refresh-quotas',
        area: PALETTE_AREA,
        data: {
          id: 'refresh-quotas',
          get label() { return 'Codex Multi-Account · ' + paletteCopy().paletteRefresh },
          icon: icons.RefreshCw,
          keywords: ['codex', 'chatgpt', 'quota', 'usage', 'refresh'],
          run: () => runPoolAction(ctx, '/refresh-quota', { entry_id: null, force: true })
        }
      }
    ])
  }
}
