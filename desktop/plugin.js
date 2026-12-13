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
  relativeTime,
  useI18n,
  useMutation,
  useQuery,
  useQueryClient,
  useValue
} from '@hermes/plugin-sdk'

const PLUGIN_ID = 'codex-multi-account'
const PROTOCOL = 2
const DESKTOP_VERSION = '1.3.0'
const SETTINGS_PAGE_ID = 'accounts'
const QUERY_ROOT = ['plugin', PLUGIN_ID, 'state']
const REFRESH_INTERVAL_PRESETS = [1, 3, 5, 10, 15, 30, 60]
const LOW_QUOTA_WARN_PCT = 10
const PREFETCH_COOLDOWN_MS = 30_000
const lastPrefetchByProfile = new Map()

const MESSAGES = {
  en: {
    pageTitle: 'ChatGPT / Codex Credential Pool',
    pageSubtitle: 'Manage ChatGPT accounts, quota windows and fallback priority.',
    readyBadge: (ok, total) => `${ok}/${total} Ready`,
    quotaZeroBadge: n => `${n} Quota 0%`,
    cooldownBadge: n => `${n} Cooldown`,
    parkedBadge: n => `${n} Parked`,
    checkingBtn: 'Checking...',
    refreshAllBtn: 'Refresh All Quotas',
    balanceBtn: 'Balance Least-Used',
    addAccountBtn: '+ Add ChatGPT Account',
    emptyTitle: 'No ChatGPT / Codex accounts in pool yet',
    emptyDesc: 'Click "+ Add ChatGPT Account" above to connect your first or second subscription.',
    errorTitle: 'Could not load Codex Multi-Account pool',
    errorDesc: 'Ensure the Python plugin codex-multi-account is enabled and Hermes backend is running.',
    retryBtn: 'Retry',
    next: 'Next priority',
    fallback: slot => `Next priority #${slot} · backup`,
    unknown: 'Quota unknown',
    uncertain: 'Quota pending verification',
    restricted: 'Model restricted',
    entitlement: 'Plan restriction',
    clearModel: 'Clear this model limit',
    history: 'Availability and priority history',
    historyEmpty: 'No changes recorded yet.',
    events: {
      preferred: 'Next priority', ok: 'Available again', quota_exhausted: 'Quota exhausted',
      exhausted: 'Runtime cooldown', parked: 'Parked', dead: 'Sign-in required',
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
    autoReset: 'Automatically redeem one reset',
    autoResetDesc: 'For shared Codex chat, verify all accounts are exhausted first. Parked, disconnected or unverified accounts pause automatic redemption.',
    reviewOrder: 'Use the arrows to set priority, even while an account is out of quota.',
    partial: count => `Could not update ${count} account(s). Last known values are shown.`,
    expected: (slot, label) => `Next priority #${slot} · ${label}`,
    resetTime: when => `Resets ${when}`,
    emptyQuota: 'No eligible account',
    clearLimit: 'Clear restriction',
    resetSuggestion: slot => `Pool exhausted. A reset is available on #${slot}.`,
    standby: 'Standby',
    quotaZero: detail => (detail ? `Quota 0% (${detail})` : 'Quota 0%'),
    parked: 'Parked',
    reauthRequired: 'Re-auth Required',
    cooldown: wait => (wait ? `Cooldown (${wait})` : 'Cooldown'),
    primarySlot: 'Primary Slot',
    primarySlotTip: 'Seeded from Settings > Providers > Accounts. Can be reordered, renamed, or parked here.',
    poolSlot: 'Pool Slot',
    seatActiveTip: 'Selectable as an independent provider in Models, True-MoA, and Subagent Delegation.',
    seatPausedTip: 'Virtual provider is paused automatically while quota is at 0% so True-MoA and pickers avoid 429s.',
    turnsServed: n => `${n} turns served`,
    resetsBanked: n => `${n} reset${n === 1 ? '' : 's'} banked`,
    quotaChecked: rel => `quota checked ${rel}`,
    useNextBtn: 'Use Next (#1)',
    moveUpTip: slot => `Move up to #${slot}`,
    moveDownTip: slot => `Move down to #${slot}`,
    redeemBtn: n => `Redeem Reset (${n})`,
    unparkBtn: 'Unpark',
    parkBtn: 'Park',
    resetCooldownBtn: 'Reset Cooldown',
    reauthBtn: 'Re-auth',
    checkQuotaBtn: 'Check Quota',
    renameBtn: 'Rename',
    removeBtn: 'Remove',
    sessionWindowLabel: '5h Session Window',
    weeklyWindowLabel: '7d Weekly Window',
    notFetchedYet: 'Not fetched yet',
    pausedUntilWeekly: 'Paused until 7d reset',
    notReported: 'Not reported by OpenAI',
    barSummary: (left, used, rel) => `${left}% left (${used}% used)${rel ? ` · resets ${rel}` : ''}`,
    exactResetTip: wall => `Exact local reset time: ${wall}`,
    lastPoolNote: msg => `Last pool note: ${msg}`,
    quotaNote: msg => `Quota note: ${msg}`,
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
    strategyDesc: 'Fill First skips unavailable accounts and returns to the first eligible slot on the next turn. Balance changes priority.',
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
    refreshIntervalDesc: 'Check quota on session open, after a turn and in Desktop. A window reset triggers an earlier check.',
    intervalLabel: mins => (mins === 5 ? '5 minutes (Default)' : `${mins} minute${mins === 1 ? '' : 's'}`),
    languageTitle: 'Plugin Interface Language',
    languageDesc: 'Choose Vietnamese or English for this Codex Multi-Account management page and dialogs.',
    languageChoices: {
      auto: 'Auto (Follow system / Hermes)',
      vi: 'Tiếng Việt',
      en: 'English'
    },
    refreshedToast: 'Refreshed ChatGPT 5h / 7d usage windows.',
    addModalTitle: 'Add ChatGPT / Codex Account',
    reauthModalTitle: label => `Re-authenticate "${label}"`,
    addModalDesc: 'Adds an independent OAuth credential directly into Hermes credential_pool["openai-codex"] without overwriting existing accounts.',
    reauthModalDesc: 'Sign in again to refresh this pooled account without affecting your other connected ChatGPT accounts.',
    browserTipLead: 'Multi-account browser tip: ',
    browserTipBody1: 'Your default browser is likely still signed into Account #1. Copy the verification link and open it in an ',
    browserTipHighlight: 'Incognito / Private window',
    browserTipBody2: ' (or another browser profile) so you sign into your second ChatGPT subscription.',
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
    fallbackBadge: 'Fallback',
    fallbackNote: 'Port 1455 was already in use, so Hermes switched automatically to Device Code sign-in.',
    deviceStep1: '1. Copy this one-time code and open the OpenAI verification page (ideally in an Incognito window):',
    copyCodeBtn: 'Copy code',
    openDeviceBtn: 'Open OpenAI Device Page',
    copyIncognitoUrlBtn: 'Copy URL for Incognito',
    waitingVerify: 'Waiting for OpenAI verification... this dialog closes automatically once approved.',
    openAuthLinkBtn: 'Open Authorization Link',
    copyIncognitoLinkBtn: 'Copy Link for Incognito',
    listeningCallback: 'Listening on http://127.0.0.1:1455/auth/callback...',
    duplicateBadge: 'Duplicate',
    duplicateTitle: 'Same ChatGPT account detected',
    tryAnotherBtn: 'Try Again with Another Account',
    cancelBtn: 'Cancel',
    startingBtn: 'Starting...',
    startReauthBtn: 'Start Re-auth',
    startSigninBtn: 'Start Sign-In',
    renameTitle: 'Rename Account',
    renameDesc: 'Updates the display label and regenerates its virtual provider slug if enabled.',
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
    removeDesc: 'This deletes the pooled OAuth token from Hermes credential_pool["openai-codex"]. Other connected ChatGPT accounts will not be affected.',
    removeConfirmBtn: 'Remove Account',
  },
  vi: {
    pageTitle: 'Dàn Tài Khoản ChatGPT / Codex',
    pageSubtitle: 'Quản lý tài khoản ChatGPT, hạn mức và thứ tự ưu tiên.',
    readyBadge: (ok, total) => `${ok}/${total} khả dụng`,
    quotaZeroBadge: n => `${n} hết hạn mức`,
    cooldownBadge: n => `${n} Đang nghỉ`,
    parkedBadge: n => `${n} Tạm cất`,
    checkingBtn: 'Đang kiểm tra...',
    refreshAllBtn: 'Làm mới hạn mức',
    balanceBtn: 'Cân bằng',
    addAccountBtn: '+ Thêm tài khoản ChatGPT',
    emptyTitle: 'Chưa có tài khoản ChatGPT / Codex nào trong Pool',
    emptyDesc: 'Bấm "+ Thêm tài khoản ChatGPT" ở góc trên để kết nối tài khoản đầu tiên hoặc tài khoản thứ hai.',
    errorTitle: 'Không tải được trạng thái Codex Multi-Account',
    errorDesc: 'Hãy kiểm tra plugin Python codex-multi-account đã bật và dịch vụ nền Hermes đang chạy.',
    retryBtn: 'Thử lại',
    next: 'Ưu tiên tiếp theo',
    fallback: slot => `Ưu tiên tiếp theo #${slot} · dự phòng`,
    unknown: 'Chưa rõ hạn mức',
    uncertain: 'Hạn mức chờ xác minh',
    restricted: 'Model bị giới hạn',
    entitlement: 'Gói chưa hỗ trợ',
    clearModel: 'Gỡ giới hạn riêng của model này',
    history: 'Lịch sử hạn mức và ưu tiên',
    historyEmpty: 'Chưa có thay đổi.',
    events: {
      preferred: 'Ưu tiên tiếp theo', ok: 'Có thể dùng lại', quota_exhausted: 'Hết hạn mức',
      exhausted: 'Hermes tạm ngưng', parked: 'Đã tạm cất', dead: 'Cần đăng nhập lại',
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
    autoReset: 'Tự động dùng một vé Reset',
    autoResetDesc: 'Áp dụng cho chat mặc định qua Codex Pool khi mọi tài khoản đều đã xác nhận hết hạn mức. Tự dừng nếu có tài khoản tạm cất, mất kết nối hoặc thiếu dữ liệu.',
    reviewOrder: 'Dùng mũi tên để đặt thứ tự ưu tiên, kể cả khi tài khoản đang hết hạn mức.',
    partial: count => `Chưa cập nhật được ${count} tài khoản. Đang hiển thị số liệu gần nhất.`,
    expected: (slot, label) => `Ưu tiên tiếp theo #${slot} · ${label}`,
    resetTime: when => `Hồi lúc ${when}`,
    emptyQuota: 'Chưa có tài khoản phù hợp',
    clearLimit: 'Gỡ giới hạn',
    resetSuggestion: slot => `Cả Pool đã hết hạn mức. Tài khoản #${slot} có vé Reset.`,
    standby: 'Dự phòng',
    quotaZero: detail => (detail ? `Hết hạn mức (${detail})` : 'Hết hạn mức'),
    parked: 'Đã tạm cất',
    reauthRequired: 'Cần đăng nhập lại',
    cooldown: wait => (wait ? `Tạm nghỉ (${wait})` : 'Tạm nghỉ'),
    primarySlot: 'Khe gốc',
    primarySlotTip: 'Đồng bộ từ Settings > Providers > Accounts. Có thể đổi tên, đổi thứ tự hoặc tạm cất ngay tại đây.',
    poolSlot: 'Khe Pool',
    seatActiveTip: 'Có thể chọn làm nhà cung cấp độc lập trong Models, True-MoA và Subagent.',
    seatPausedTip: 'Ghế riêng tự động tạm ẩn khi tài khoản cạn 0% để True-MoA và bảng chọn Model không đâm vào lỗi 429.',
    turnsServed: n => `${n} lượt đã chạy`,
    resetsBanked: n => `Có ${n} vé Reset`,
    quotaChecked: rel => `kiểm tra ${rel}`,
    useNextBtn: 'Đẩy lên #1',
    moveUpTip: slot => `Đẩy lên vị trí #${slot}`,
    moveDownTip: slot => `Hạ xuống vị trí #${slot}`,
    redeemBtn: n => `Dùng vé Reset (${n})`,
    unparkBtn: 'Mở lại',
    parkBtn: 'Tạm cất',
    resetCooldownBtn: 'Xóa thời gian chờ',
    reauthBtn: 'Đăng nhập lại',
    checkQuotaBtn: 'Kiểm tra hạn mức',
    renameBtn: 'Đổi tên',
    removeBtn: 'Gỡ bỏ',
    sessionWindowLabel: 'Hạn mức phiên 5 giờ',
    weeklyWindowLabel: 'Hạn mức tuần 7 ngày',
    notFetchedYet: 'Chưa kiểm tra',
    pausedUntilWeekly: 'Tạm khóa chờ mở lại tuần 7d',
    notReported: 'OpenAI không trả số liệu',
    barSummary: (left, used, rel) => `Còn ${left}% (đã dùng ${used}%)${rel ? ` · mở lại ${rel}` : ''}`,
    exactResetTip: wall => `Giờ mở lại chính xác: ${wall}`,
    lastPoolNote: msg => `Ghi chú Pool: ${msg}`,
    quotaNote: msg => `Ghi chú hạn mức: ${msg}`,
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
    strategyDesc: 'Fill First giữ thứ tự đã đặt và quay về tài khoản ưu tiên khi dùng được ở lượt tiếp theo. Bấm Cân bằng để đổi thứ tự.',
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
    refreshIntervalDesc: 'Kiểm tra khi mở phiên, sau mỗi lượt chat và trên Desktop. Kiểm tra sớm hơn khi đến giờ hồi.',
    intervalLabel: mins => (mins === 5 ? '5 phút (Mặc định)' : `${mins} phút`),
    languageTitle: 'Ngôn ngữ trang quản lý Plugin',
    languageDesc: 'Chọn Tiếng Việt hoặc Tiếng Anh cho toàn bộ nút bấm, giải thích và hộp thoại trong trang Codex Multi-Account.',
    languageChoices: {
      auto: 'Tự động (Theo hệ thống / Hermes)',
      vi: 'Tiếng Việt',
      en: 'English'
    },
    refreshedToast: 'Đã cập nhật số liệu hạn mức 5 giờ / 7 ngày từ OpenAI.',
    addModalTitle: 'Thêm tài khoản ChatGPT / Codex',
    reauthModalTitle: label => `Đăng nhập lại "${label}"`,
    addModalDesc: 'Thêm tài khoản OAuth độc lập trực tiếp vào kho credential_pool["openai-codex"] mà không ghi đè các tài khoản đang có.',
    reauthModalDesc: 'Đăng nhập lại để làm mới phiên của tài khoản này mà không ảnh hưởng các tài khoản ChatGPT khác.',
    browserTipLead: 'Mẹo tránh đăng nhập trùng nick #1: ',
    browserTipBody1: 'Trình duyệt mặc định thường vẫn đang lưu nick ChatGPT số 1. Hãy bấm sao chép đường dẫn và dán vào ',
    browserTipHighlight: 'Cửa sổ ẩn danh (Incognito / Private)',
    browserTipBody2: ' hoặc hồ sơ trình duyệt khác để đăng nhập đúng nick ChatGPT thứ 2.',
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
    fallbackBadge: 'Tự chuyển đổi',
    fallbackNote: 'Cổng 1455 đang bận nên Hermes tự động chuyển sang phương thức nhập Mã thiết bị.',
    deviceStep1: '1. Sao chép mã 1 lần bên dưới và mở trang xác nhận của OpenAI (nên mở bằng Cửa sổ ẩn danh):',
    copyCodeBtn: 'Chép mã',
    openDeviceBtn: 'Mở trang nhập mã OpenAI',
    copyIncognitoUrlBtn: 'Chép link mở tab ẩn danh',
    waitingVerify: 'Đang chờ bạn xác nhận trên OpenAI... hộp thoại sẽ tự đóng ngay khi hoàn tất.',
    openAuthLinkBtn: 'Mở trang xác thực',
    copyIncognitoLinkBtn: 'Chép link mở tab ẩn danh',
    listeningCallback: 'Đang lắng nghe phản hồi tại http://127.0.0.1:1455/auth/callback...',
    duplicateBadge: 'Trùng tài khoản',
    duplicateTitle: 'Phát hiện trùng tài khoản ChatGPT đã có',
    tryAnotherBtn: 'Thử lại bằng tài khoản khác',
    cancelBtn: 'Hủy',
    startingBtn: 'Đang khởi tạo...',
    startReauthBtn: 'Bắt đầu đăng nhập lại',
    startSigninBtn: 'Bắt đầu đăng nhập',
    renameTitle: 'Đổi tên hiển thị tài khoản',
    renameDesc: 'Cập nhật tên hiển thị và tự tạo lại mã ghế riêng (codex-...) tương ứng nếu đang bật.',
    renamePlaceholder: 'Nhập tên tài khoản',
    emptyLabelErr: 'Tên tài khoản không được để trống.',
    savingBtn: 'Đang lưu...',
    saveBtn: 'Lưu tên',
    redeemTitle: label => (label ? `Dùng 1 vé Reset hạn mức cho "${label}"?` : 'Dùng vé Reset hạn mức?'),
    redeemDesc: n => `Tiêu 1 vé mở lại hạn mức của OpenAI (tài khoản này đang có ${n} vé) để khôi phục ngay cả thanh 5 giờ và thanh 7 ngày về 100%.`,
    redeemEarlyWarn: 'Tài khoản này chưa cạn hết về 0%. Nếu dùng sớm ngay lúc này bạn vẫn mất trọn 1 vé Reset.',
    redeemForceLabel: 'Vẫn dùng vé Reset dù chưa hết 0%',
    redeemForceDesc: 'Xác nhận tiêu 1 vé dự trữ ngay cả khi tài khoản vẫn còn hạn mức.',
    redeemingBtn: 'Đang kích hoạt...',
    redeemConfirmBtn: 'Xác nhận dùng 1 vé Reset',
    removeTitle: label => (label ? `Gỡ "${label}" khỏi Codex Pool?` : 'Gỡ tài khoản?'),
    removeDesc: 'Thao tác này xóa khóa đăng nhập của tài khoản này khỏi kho credential_pool["openai-codex"]. Các tài khoản ChatGPT khác vẫn giữ nguyên.',
    removeConfirmBtn: 'Gỡ tài khoản',
  }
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

function tightestRemainingPct(quota) {
  if (!quota || quota.uncertain || typeof quota !== 'object') return null
  const s = clampPct(quota.session_used_pct)
  const w = clampPct(quota.weekly_used_pct)
  const candidates = []
  if (s !== null) candidates.push(100 - s)
  if (w !== null) candidates.push(100 - w)
  if (candidates.length === 0) return null
  return Math.min(...candidates)
}

function formatResetCountdown(isoStr) {
  if (!isoStr) return ''
  try {
    const dt = new Date(isoStr)
    if (Number.isNaN(dt.getTime())) return ''
    return relativeTime(dt)
  } catch {
    return ''
  }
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

function formatCooldownSeconds(seconds) {
  if (typeof seconds !== 'number' || seconds <= 0) return ''
  if (seconds >= 86400) {
    const days = Math.floor(seconds / 86400)
    const hrs = Math.floor((seconds % 86400) / 3600)
    return hrs > 0 ? `${days}d ${hrs}h` : `${days}d`
  }
  if (seconds >= 3600) {
    const hrs = Math.floor(seconds / 3600)
    const mins = Math.floor((seconds % 3600) / 60)
    return mins > 0 ? `${hrs}h ${mins}m` : `${hrs}h`
  }
  const mins = Math.max(1, Math.ceil(seconds / 60))
  return `${mins}m`
}

function statusMeta(account, nextSlot, copy) {
  if (account.status === 'ok') {
    if (account.model_blocked) return { tone: 'warn', badge: 'warn', text: copy.restricted }
    if (account.index === nextSlot) {
      return { tone: 'good', badge: 'success', text: nextSlot === 1 ? copy.next : copy.fallback(nextSlot) }
    }
    return { tone: 'muted', badge: 'muted', text: copy.standby }
  }
  if (account.status === 'quota_exhausted') {
    const wait = formatCooldownSeconds(account.cooldown_remaining_seconds)
    const win = account.status_detail ? `${account.status_detail}` : ''
    const detail = [win, wait].filter(Boolean).join(' · ')
    return {
      tone: 'warn',
      badge: 'warn',
      text: copy.quotaZero(detail)
    }
  }
  if (account.status === 'parked') {
    return { tone: 'muted', badge: 'muted', text: copy.parked }
  }
  if (account.status === 'dead') {
    return { tone: 'bad', badge: 'destructive', text: copy.reauthRequired }
  }
  const wait = formatCooldownSeconds(account.cooldown_remaining_seconds)
  return {
    tone: 'warn',
    badge: 'warn',
    text: copy.cooldown(wait)
  }
}

function QuotaBar({ label, usedPct, resetIso, fetchedAt, blockedByWeekly, copy, lang }) {
  const pct = clampPct(usedPct)
  const fillTone =
    pct === null
      ? 'bg-muted-foreground/30'
      : pct >= 85
        ? 'bg-destructive'
        : 'bg-primary'
  const resetText = formatResetCountdown(resetIso)
  const exactWall = formatExactResetWallClock(resetIso, lang)
  let summaryText = copy.notFetchedYet
  if (pct !== null) {
    summaryText = copy.barSummary(displayPercent(100 - pct), displayPercent(pct), resetText)
  } else if (blockedByWeekly) {
    summaryText = copy.pausedUntilWeekly
  } else if (fetchedAt) {
    summaryText = copy.notReported
  }

  const summaryNode = h('span', { className: 'tabular-nums text-muted-foreground' }, summaryText)

  return h(
    'div',
    { className: 'grid gap-1' },
    h(
      'div',
      { className: 'flex items-center justify-between gap-2 text-xs' },
      h('span', { className: 'font-medium text-foreground/85' }, label),
      exactWall ? h(Tip, { label: copy.exactResetTip(exactWall) }, summaryNode) : summaryNode
    ),
    h(
      'div',
      { className: 'h-1.5 w-full overflow-hidden rounded-full bg-muted' },
      h('div', {
        className: cn('h-full rounded-full transition-all duration-300', fillTone),
        style: { width: `${pct === null ? 0 : pct}%` }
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
        'flex flex-wrap items-center justify-between gap-3 rounded-xl border border-(--ui-stroke-secondary) px-4 py-3 text-xs',
        isHealthyCodex ? 'bg-(--ui-bg-secondary)/40' : 'bg-(--ui-bg-secondary)'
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

function AddAccountDialog({ ctx, open, onClose, targetAccount, onSuccess, copy }) {
  const [draftLabel, setDraftLabel] = useState('')
  const [flow, setFlow] = useState('device_code')
  const [session, setSession] = useState(null)
  const [jsonFiles, setJsonFiles] = useState([])
  const [jsonText, setJsonText] = useState('')
  const [importReport, setImportReport] = useState(null)
  const [starting, setStarting] = useState(false)
  const [localError, setLocalError] = useState('')
  const fileInputRef = useRef(null)

  useEffect(() => {
    if (open) {
      setDraftLabel(targetAccount ? targetAccount.label || '' : '')
      setFlow('device_code')
      setSession(null)
      setJsonFiles([])
      setJsonText('')
      setImportReport(null)
      setStarting(false)
      setLocalError('')
    }
  }, [open, targetAccount])

  useEffect(() => {
    if (!open || !session || session.status !== 'pending') return undefined
    let cancelled = false
    const dispose = ctx.setInterval(async () => {
      try {
        const latest = await ctx.rest(`/oauth/${encodeURIComponent(session.session_id)}`)
        if (cancelled) return
        setSession(latest)
        if (latest.status === 'approved') {
          host.notify(latest.message || 'Connected ChatGPT account.')
          onSuccess()
          onClose()
        }
      } catch (err) {
        if (!cancelled) {
          setLocalError(err instanceof Error ? err.message : 'Lost connection to OAuth session.')
        }
      }
    }, 2000)
    return () => {
      cancelled = true
      dispose()
    }
  }, [ctx, open, session?.session_id, session?.status, onClose, onSuccess])

  async function handleCancel() {
    if (session && session.status === 'pending') {
      await ctx.rest(`/oauth/${encodeURIComponent(session.session_id)}`, { method: 'DELETE' }).catch(() => undefined)
    }
    onClose()
  }

  async function handleJsonFilesSelected(e) {
    const fileList = Array.from(e.target.files || [])
    e.target.value = ''
    if (fileList.length === 0) return
    setLocalError('')
    setImportReport(null)
    const parsed = []
    for (const file of fileList) {
      try {
        const text = await file.text()
        parsed.push({ name: file.name, payload: JSON.parse(text) })
      } catch {
        setLocalError(copy.jsonParseErr(file.name))
        return
      }
    }
    setJsonFiles(parsed)
  }

  async function handleJsonImport() {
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
        setLocalError(copy.jsonParseErr('JSON'))
        return
      }
    }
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
      const rep = res?.import_result || null
      if (rep && (rep.added > 0 || rep.reauthenticated > 0) && rep.failed === 0 && rep.already_exists === 0) {
        host.notify(rep.message || 'Imported ChatGPT account(s).')
        onClose()
      } else if (rep) {
        setImportReport(rep)
        if (rep.added > 0 || rep.reauthenticated > 0) {
          host.notify(rep.message)
        }
      } else {
        onClose()
      }
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : 'Could not import JSON.')
    } finally {
      setStarting(false)
    }
  }

  async function handleStart() {
    setStarting(true)
    setLocalError('')
    try {
      const normalizedLabel = draftLabel.normalize('NFC').trim()
      const started = await ctx.rest('/oauth/start', {
        method: 'POST',
        body: {
          flow,
          label: normalizedLabel,
          target_entry_id: targetAccount ? targetAccount.id : null
        }
      })
      setSession(started)
      if (started.authorize_url) {
        await ctx.os.openExternal(started.authorize_url)
      }
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : 'Could not start OpenAI sign-in.')
    } finally {
      setStarting(false)
    }
  }

  const isReauth = Boolean(targetAccount)
  const isJsonFlow = flow === 'json'
  const pendingDevice = session && session.status === 'pending' && session.flow === 'device_code'
  const pendingBrowser = session && session.status === 'pending' && session.flow === 'browser'
  const duplicateHit = session && session.status === 'already_exists'
  const failedSession = session && (session.status === 'error' || session.status === 'expired')

  return h(
    Dialog,
    { open, onOpenChange: next => !next && void handleCancel() },
    h(
      DialogContent,
      { className: 'max-w-lg' },
      h(
        DialogHeader,
        null,
        h(DialogTitle, null, isReauth ? copy.reauthModalTitle(targetAccount.label) : copy.addModalTitle),
        h(DialogDescription, null, isReauth ? copy.reauthModalDesc : copy.addModalDesc)
      ),
      h(
        'div',
        { className: 'grid gap-4 py-1' },
        isJsonFlow
          ? h(
              'div',
              {
                className:
                  'rounded-lg border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) px-3 py-2.5 text-xs leading-relaxed text-muted-foreground'
              },
              h('span', { className: 'font-medium text-foreground' }, copy.jsonTipLead),
              copy.jsonTipBody
            )
          : h(
              'div',
              {
                className:
                  'rounded-lg border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) px-3 py-2.5 text-xs leading-relaxed text-muted-foreground'
              },
              h('span', { className: 'font-medium text-foreground' }, copy.browserTipLead),
              copy.browserTipBody1,
              h('span', { className: 'font-medium text-foreground' }, copy.browserTipHighlight),
              copy.browserTipBody2
            ),
        !session &&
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
                  onValueChange: val => {
                    setFlow(val)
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
                        onChange: e => setJsonText(e.target.value)
                      })
                    )
              )
          ),
        importReport &&
          h(
            'div',
            { className: 'grid gap-2.5 rounded-xl border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) p-3.5 text-xs' },
            h('div', { className: 'font-medium text-foreground' }, importReport.message),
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
                  h('span', { className: 'truncate text-foreground' }, item.email || item.label || item.error || 'Entry'),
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
            session.port_busy_fallback &&
              h(
                'div',
                { className: 'flex items-center gap-2 text-xs text-muted-foreground' },
                h(Badge, { variant: 'warn' }, copy.fallbackBadge),
                copy.fallbackNote
              ),
            h('div', { className: 'text-xs text-muted-foreground' }, copy.deviceStep1),
            h(
              'div',
              { className: 'flex items-center justify-between gap-2 rounded-lg border border-(--ui-stroke-secondary) bg-background px-3 py-2.5' },
              h('code', { className: 'font-mono text-lg font-semibold tracking-widest text-foreground' }, session.user_code),
              h(CopyButton, { text: session.user_code || '', label: copy.copyCodeBtn, buttonVariant: 'secondary', buttonSize: 'sm' })
            ),
            h(
              'div',
              { className: 'flex flex-wrap items-center gap-2' },
              h(
                Button,
                {
                  size: 'sm',
                  onClick: () => void ctx.os.openExternal(session.verification_url || 'https://auth.openai.com/codex/device')
                },
                copy.openDeviceBtn
              ),
              h(CopyButton, {
                text: session.verification_url || 'https://auth.openai.com/codex/device',
                label: copy.copyIncognitoUrlBtn,
                buttonVariant: 'outline',
                buttonSize: 'sm'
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
            h('div', { className: 'text-xs text-muted-foreground' }, session.message),
            h(
              'div',
              { className: 'flex flex-wrap items-center gap-2' },
              h(
                Button,
                { size: 'sm', onClick: () => session.authorize_url && void ctx.os.openExternal(session.authorize_url) },
                copy.openAuthLinkBtn
              ),
              session.authorize_url &&
                h(CopyButton, {
                  text: session.authorize_url,
                  label: copy.copyIncognitoLinkBtn,
                  buttonVariant: 'outline',
                  buttonSize: 'sm'
                })
            ),
            h(
              'div',
              { className: 'flex items-center gap-2 text-xs text-muted-foreground' },
              h(StatusDot, { tone: 'good', className: 'animate-pulse' }),
              copy.listeningCallback
            )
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
            h('div', { className: 'leading-relaxed text-muted-foreground' }, session.message),
            h(
              'div',
              { className: 'flex flex-wrap gap-2' },
              h(
                Button,
                {
                  size: 'sm',
                  variant: 'secondary',
                  onClick: () => {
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
            { className: 'rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive' },
            localError || session?.error || session?.message || 'Sign-in failed.'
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
              h(Button, { variant: 'ghost', onClick: () => void handleCancel(), type: 'button' }, copy.cancelBtn),
              (!session || failedSession) &&
                (isJsonFlow
                  ? h(
                      Button,
                      { disabled: starting, onClick: () => void handleJsonImport(), type: 'button' },
                      starting ? copy.importingBtn : copy.importJsonBtn
                    )
                  : h(
                      Button,
                      { disabled: starting, onClick: () => void handleStart(), type: 'button' },
                      starting ? copy.startingBtn : isReauth ? copy.startReauthBtn : copy.startSigninBtn
                    ))
            )
      )
    )
  )
}

function RenameAccountDialog({ account, open, onClose, onRename, copy }) {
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
      setErr(e instanceof Error ? e.message : 'Rename failed.')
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
        h(DialogTitle, null, copy.renameTitle),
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

function RedeemResetDialog({ account, open, onClose, onRedeem, copy }) {
  const [forceRedeem, setForceRedeem] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [err, setErr] = useState('')

  const banked = account?.quota?.banked_resets || 0
  const isExhausted = account?.status === 'quota_exhausted'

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
      setErr(e instanceof Error ? e.message : 'Could not redeem banked reset credit.')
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
        h(DialogTitle, null, copy.redeemTitle(account?.label)),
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

function AccountCard({
  account,
  totalAccounts,
  nextSlot,
  resetPending,
  busy,
  copy,
  lang,
  onMovePriority,
  onPark,
  onUnpark,
  onReset,
  onRedeemClick,
  onReauth,
  onRenameClick,
  onRemoveClick,
  onRefreshOne
}) {
  const meta = statusMeta(account, nextSlot, copy)
  const q = account.quota || {}
  const bankedResets = typeof q.banked_resets === 'number' ? q.banked_resets : 0
  const details = Array.isArray(q.details) ? q.details : []
  const weeklyExhausted = typeof q.weekly_used_pct === 'number' && q.weekly_used_pct >= 100
  const exactExhaustedWall =
    account.status === 'quota_exhausted'
      ? formatExactResetWallClock(
          account.status_detail === '5h' ? q.session_reset_at : q.weekly_reset_at || q.session_reset_at,
          lang
        )
      : ''
  const UpIcon = icons.ArrowUp || icons.ChevronUp
  const DownIcon = icons.ArrowDown || icons.ChevronDown

  const statusBadgeNode = h(Badge, { variant: meta.badge }, meta.text)

  return h(
    'div',
    {
      className: cn(
        'grid gap-3 rounded-xl border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary)/60 p-4 transition-colors',
        account.status === 'parked' && 'opacity-70'
      )
    },
    h(
      'div',
      { className: 'flex flex-wrap items-start justify-between gap-3' },
      h(
        'div',
        { className: 'min-w-0 grid gap-1' },
        h(
          'div',
          { className: 'flex flex-wrap items-center gap-2' },
          h(StatusDot, { tone: meta.tone }),
          h('span', { className: 'text-xs font-mono text-muted-foreground tabular-nums' }, `#${account.index}`),
          h('span', { className: 'text-sm font-semibold text-foreground truncate' }, account.label),
          exactExhaustedWall ? h(Tip, { label: copy.exactResetTip(exactExhaustedWall) }, statusBadgeNode) : statusBadgeNode,
          account.plan && h(Badge, { variant: 'default' }, account.plan),
          account.is_primary_singleton
            ? h(
                Tip,
                { label: copy.primarySlotTip },
                h(Badge, { variant: 'outline' }, copy.primarySlot)
              )
            : h(Badge, { variant: 'muted' }, copy.poolSlot),
          account.virtual_provider_id
            ? h(
                Tip,
                { label: copy.seatActiveTip },
                h(Badge, { variant: 'outline', className: 'font-mono' }, account.virtual_provider_id)
              )
            : account.assigned_seat_id &&
              account.status === 'quota_exhausted' &&
              h(
                Tip,
                { label: copy.seatPausedTip },
                h(Badge, { variant: 'muted', className: 'font-mono line-through opacity-70' }, account.assigned_seat_id)
              )
        ),
        h(
          'div',
          { className: 'flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground' },
          account.email && h('span', null, account.email),
          h('span', { className: 'font-mono text-xs' }, `id:${account.id}`),
          h('span', { className: 'tabular-nums' }, copy.turnsServed(account.request_count || 0)),
          exactExhaustedWall && h('span', null, copy.resetTime(exactExhaustedWall)),
          q.uncertain && account.status !== 'parked' && h(Badge, { variant: 'warn' }, q.fetched_at ? copy.uncertain : copy.unknown),
          bankedResets > 0 &&
            h('span', { className: 'font-medium text-foreground/85 tabular-nums' }, copy.resetsBanked(bankedResets)),
          q.fetched_at &&
            h('span', null, copy.quotaChecked(relativeTime(new Date(q.fetched_at * 1000))))
        )
      ),
      h(
        'div',
        { className: 'flex flex-wrap items-center gap-1.5' },
        totalAccounts >= 2 &&
          account.status !== 'dead' &&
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
                  disabled: busy || account.index <= 1,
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
                  disabled: busy || account.index >= totalAccounts,
                  onClick: () => onMovePriority(account.id, account.index)
                },
                DownIcon ? h(DownIcon, { className: 'size-3.5' }) : '↓'
              )
            )
          ),
        account.index > 1 &&
          account.status !== 'dead' &&
          account.status !== 'parked' &&
          h(
            Button,
            { size: 'sm', variant: 'secondary', disabled: busy, onClick: () => onMovePriority(account.id, 0) },
            copy.useNextBtn
          ),
        bankedResets > 0 &&
          account.status !== 'dead' &&
          h(
            Button,
            {
              size: 'sm',
              variant: account.status === 'quota_exhausted' ? 'default' : 'outline',
              disabled: busy || resetPending || account.status === 'parked',
              onClick: () => onRedeemClick(account.id)
            },
            copy.redeemBtn(bankedResets)
          ),
        account.status === 'parked'
          ? h(
              Button,
              { size: 'sm', variant: 'outline', disabled: busy, onClick: () => onUnpark(account.id) },
              copy.unparkBtn
            )
          : h(
              Button,
              { size: 'sm', variant: 'ghost', disabled: busy, onClick: () => onPark(account.id) },
              copy.parkBtn
            ),
        account.status === 'exhausted' &&
          h(
            Button,
            { size: 'sm', variant: 'outline', disabled: busy, onClick: () => onReset(account.id) },
            copy.resetCooldownBtn
          ),
        !account.is_primary_singleton &&
          account.status === 'dead' &&
          h(
            Button,
            { size: 'sm', variant: 'default', disabled: busy, onClick: () => onReauth(account) },
            copy.reauthBtn
          ),
        h(
          Button,
          { size: 'sm', variant: 'ghost', disabled: busy, onClick: () => onRefreshOne(account.id) },
          copy.checkQuotaBtn
        ),
        h(
          Button,
          { size: 'sm', variant: 'ghost', disabled: busy, onClick: () => onRenameClick(account) },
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
              onClick: () => onRemoveClick(account)
            },
            copy.removeBtn
          )
      )
    ),
    h(
      'div',
      { className: 'grid gap-2.5 pt-1 sm:grid-cols-2 sm:gap-4' },
      h(QuotaBar, {
        label: copy.sessionWindowLabel,
        usedPct: q.session_used_pct,
        resetIso: q.session_reset_at,
        fetchedAt: q.fetched_at,
        blockedByWeekly: weeklyExhausted,
        copy,
        lang
      }),
      h(QuotaBar, {
        label: copy.weeklyWindowLabel,
        usedPct: q.weekly_used_pct,
        resetIso: q.weekly_reset_at,
        fetchedAt: q.fetched_at,
        blockedByWeekly: false,
        copy,
        lang
      })
    ),
    ...(account.model_cooldowns || []).map(limit =>
      h('div', { key: limit.model, className: 'flex flex-wrap items-center gap-2 text-xs' },
        h(Badge, { variant: 'warn' }, limit.model),
        h('span', null, limit.kind === 'entitlement' ? copy.entitlement : copy.resetTime(formatExactResetWallClock(limit.until * 1000, lang))),
        account.status !== 'parked' && account.status !== 'dead' &&
          h(Button, { variant: 'ghost', size: 'sm', disabled: busy, title: copy.clearModel, onClick: () => onReset(account.id, limit.model) }, copy.clearLimit)
      )
    ),
    (details.length > 0 || account.last_error_message || q.last_error) &&
      h(
        'div',
        { className: 'flex flex-wrap items-center gap-x-4 gap-y-1 pt-0.5 text-xs text-muted-foreground' },
        ...details.map((line, idx) => h('span', { key: `d-${idx}` }, line)),
        account.last_error_message &&
          h(
            'span',
            { className: 'inline-flex items-center gap-1.5 text-foreground/85' },
            h(StatusDot, { tone: 'warn' }),
            copy.lastPoolNote(account.last_error_message)
          ),
        q.last_error && h('span', { className: 'text-muted-foreground/80' }, copy.quotaNote(q.last_error))
      )
  )
}

function usePoolState(ctx, queryKey) {
  const query = useQuery({
    queryKey,
    queryFn: () => ctx.rest('/state'),
    staleTime: 15_000,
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
        await ctx.rest('/refresh-quota', { method: 'POST', body: { force: false } })
        await queryClient.invalidateQueries({ queryKey, exact: true })
        return true
      }
    }).catch(() => queryClient.invalidateQueries({ queryKey, exact: true, refetchType: 'none' }))
  }, [ctx, queryKey, due, query.dataUpdatedAt])
  return query
}

function modelBlocked(account, model) {
  return account.model_cooldowns?.some(limit => limit.model === model && limit.until * 1000 > Date.now())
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
      h('div', { className: 'mt-2 grid max-h-60 gap-2 overflow-auto' },
        history.length === 0 && copy.historyEmpty,
        ...history.map((event, index) =>
          h('div', { key: index, className: 'flex flex-wrap gap-3 tabular-nums' },
            h('time', null, formatExactResetWallClock(event.at * 1000, lang)),
            h('span', null, '#' + event.slot),
            h('span', null, copy.events[event.kind])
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
  const qc = useQueryClient()
  const i18nCtx = typeof useI18n === 'function' ? useI18n() : null
  const appLocale = i18nCtx?.locale || 'en'
  const activeProfile = useValue(host.state.profile)
  const queryKey = useMemo(() => [...QUERY_ROOT, activeProfile || 'default'], [activeProfile])

  const [addModalOpen, setAddModalOpen] = useState(false)
  const [reauthTarget, setReauthTarget] = useState(null)
  const [renameTarget, setRenameTarget] = useState(null)
  const [removeTarget, setRemoveTarget] = useState(null)
  const [redeemTarget, setRedeemTarget] = useState(null)

  const stateQuery = usePoolState(ctx, queryKey)

  const data = stateQuery.data || {}
  const settings = data.settings || {
    expose_account_providers: true,
    auto_promote_least_used: false,
    quota_refresh_minutes: 5,
    ui_language: 'auto'
  }
  const lang = resolveUiLang(settings.ui_language, appLocale)
  const copy = MESSAGES[lang] || MESSAGES.en

  const refreshPoolState = (nextData, triggerReadinessCheck = false) => {
    if (nextData && typeof nextData === 'object' && Array.isArray(nextData.accounts)) {
      qc.setQueryData(queryKey, nextData)
    } else {
      qc.invalidateQueries({ queryKey: QUERY_ROOT })
    }
    invalidateModelAndReadinessCaches(qc, triggerReadinessCheck)
  }

  const runAction = useMutation({
    mutationFn: ({ path, method = 'POST', body }) => ctx.rest(path, { method, body }),
    onSuccess: nextData => refreshPoolState(nextData, false),
    onError: err => {
      host.notifyError(err instanceof Error ? err.message : 'Action failed.')
    }
  })

  const activateModelMutation = useMutation({
    mutationFn: ({ provider, model }) =>
      ctx.rest('/activate-model', {
        method: 'POST',
        body: { provider, model }
      }),
    onSuccess: nextData => {
      refreshPoolState(nextData, true)
      const activeRes = nextData?.activate_result
      if (activeRes?.provider && activeRes?.model) {
        host.notify(copy.switchedChatToast(activeRes.provider, activeRes.model))
      }
    },
    onError: err => {
      host.notifyError(err instanceof Error ? err.message : 'Could not switch main chat model.')
    }
  })

  const refreshQuotasMutation = useMutation({
    mutationFn: ({ entryId = null, force = true, silent = false } = {}) =>
      ctx.rest('/refresh-quota', {
        method: 'POST',
        body: { entry_id: entryId, force }
      }).then(res => ({ res, silent })),
    onSuccess: ({ res, silent }) => {
      refreshPoolState(res, false)
      if (!silent) {
        const failed = Object.keys(res?.refresh_result?.errors || {}).length
        if (failed) host.notifyError(copy.partial(failed))
        else host.notify(copy.refreshedToast)
      }
    },
    onError: (err, vars) => {
      if (!vars?.silent) {
        host.notifyError(err instanceof Error ? err.message : 'Could not refresh quota windows.')
      }
    }
  })

  const balanceMutation = useMutation({
    mutationFn: () => ctx.rest('/balance', { method: 'POST', body: {} }),
    onSuccess: nextData => {
      refreshPoolState(nextData, false)
      const msg = nextData?.balance_result?.message || 'Balanced Codex pool priority.'
      host.notify(msg)
    },
    onError: err => {
      host.notifyError(err instanceof Error ? err.message : 'Could not balance pool.')
    }
  })

  const accounts = Array.isArray(data.accounts) ? data.accounts : []

  if (stateQuery.isLoading) {
    return h(
      'div',
      { className: 'grid min-h-60 place-items-center py-12' },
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
          description: stateQuery.error instanceof Error ? stateQuery.error.message : copy.errorDesc
        },
        h(
          'div',
          { className: 'flex justify-center' },
          h(Button, { onClick: () => void stateQuery.refetch(), variant: 'secondary', size: 'sm' }, copy.retryBtn)
        )
      )
    )
  }

  const summary = data.summary || { total: 0, healthy: 0, parked: 0, quota_exhausted: 0, exhausted: 0, dead: 0 }
  const strategy = data.strategy || 'fill_first'
  const anyBusy =
    runAction.isPending ||
    refreshQuotasMutation.isPending ||
    balanceMutation.isPending ||
    activateModelMutation.isPending
  const activeSeatIds = accounts.map(a => a.virtual_provider_id).filter(Boolean)
  const resetOption = accounts.every(a => a.status === 'quota_exhausted' && !a.quota?.uncertain)
    ? accounts.find(a => !a.model_blocked && a.quota?.banked_resets > 0)
    : null
  const redeemAccount = accounts.find(a => a.id === redeemTarget)
  const currentRefreshMin = Number(settings.quota_refresh_minutes) || 5
  const intervalChoices = REFRESH_INTERVAL_PRESETS.includes(currentRefreshMin)
    ? REFRESH_INTERVAL_PRESETS
    : [...REFRESH_INTERVAL_PRESETS, currentRefreshMin].sort((a, b) => a - b)
  const nextToggleLang = lang === 'vi' ? 'en' : 'vi'

  return h(
    'div',
    { className: 'mx-auto grid max-w-4xl gap-5 pb-16 pt-2' },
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
            { variant: summary.healthy > 0 ? 'success' : summary.total > 0 ? 'warn' : 'muted' },
            copy.readyBadge(summary.eligible ?? summary.healthy, summary.total)
          ),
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
              onClick: () => refreshQuotasMutation.mutate({ entryId: null, force: true, silent: false })
            },
            refreshQuotasMutation.isPending ? copy.checkingBtn : copy.refreshAllBtn
          ),
        accounts.length > 1 &&
          h(
            Button,
            {
              size: 'sm',
              variant: 'secondary',
              disabled: anyBusy,
              onClick: () => balanceMutation.mutate()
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
    h(ChatModelBanner, {
      chatModel: data.chat_model,
      accounts,
      busy: anyBusy,
      copy,
      onActivate: (provider, model) => activateModelMutation.mutate({ provider, model })
    }),
    accounts.length > 0 && h('div', { className: 'grid gap-1 text-xs text-muted-foreground' },
      summary.model && h('span', null, copy.selection(summary.model)),
      strategy === 'fill_first' && accounts.length > 1 && h('span', null, copy.reviewOrder),
      data.reset_pending && data.reset_status !== 'reset' && h('span', { role: 'status' }, copy.resetPending),
      data.reset_pending && data.reset_status === 'reset' && summary.unknown > 0 && h('span', { role: 'status' }, copy.resetDone),
      !data.reset_pending && resetOption && h('span', { role: 'status' }, copy.resetSuggestion(resetOption.index))
    ),
    accounts.length === 0
      ? h(
          'div',
          { className: 'rounded-xl border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary)/40 p-6' },
          h(EmptyState, {
            title: copy.emptyTitle,
            description: copy.emptyDesc
          })
        )
      : h(
          'div',
          { className: 'grid gap-3' },
          ...accounts.map(acc =>
            h(AccountCard, {
              key: acc.id,
              account: acc,
              totalAccounts: accounts.length,
              nextSlot: summary.next_slot,
              resetPending: data.reset_pending,
              busy: anyBusy,
              copy,
              lang,
              onMovePriority: (id, priority) =>
                runAction.mutate({ path: `/accounts/${encodeURIComponent(id)}/promote`, body: { priority } }),
              onPark: id => runAction.mutate({ path: `/accounts/${encodeURIComponent(id)}/park`, body: {} }),
              onUnpark: id => runAction.mutate({ path: `/accounts/${encodeURIComponent(id)}/unpark`, body: {} }),
              onReset: (id, model) => runAction.mutate({ path: `/accounts/${encodeURIComponent(id)}/reset`, body: { model } }),
              onRedeemClick: target => setRedeemTarget(target),
              onReauth: target => {
                setReauthTarget(target)
                setAddModalOpen(true)
              },
              onRenameClick: target => setRenameTarget(target),
              onRemoveClick: target => setRemoveTarget(target),
              onRefreshOne: id => refreshQuotasMutation.mutate({ entryId: id, force: true, silent: false })
            })
          )
        ),
    h(Separator, null),
    h(
      'div',
      { className: 'grid divide-y divide-(--ui-stroke-secondary)' },
      h(ListRow, {
        title: copy.strategyTitle,
        description: copy.strategyDesc,
        hint: 'credential_pool_strategies.openai-codex',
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
        description: copy.autoResetDesc,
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
        hint: 'plugins.entries.codex-multi-account.settings.quota_refresh_minutes',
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
      h(ListRow, {
        title: copy.languageTitle,
        description: copy.languageDesc,
        hint: 'plugins.entries.codex-multi-account.settings.ui_language',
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
      targetAccount: reauthTarget,
      copy,
      onClose: () => {
        setAddModalOpen(false)
        setReauthTarget(null)
      },
      onSuccess: nextData => refreshPoolState(nextData, true)
    }),
    h(RenameAccountDialog, {
      account: renameTarget,
      open: Boolean(renameTarget),
      copy,
      onClose: () => setRenameTarget(null),
      onRename: async (id, label) => {
        const updated = await ctx.rest(`/accounts/${encodeURIComponent(id)}/label`, {
          method: 'POST',
          body: { label }
        })
        refreshPoolState(updated, false)
      }
    }),
    h(RedeemResetDialog, {
      account: redeemAccount,
      open: Boolean(redeemAccount),
      copy,
      onClose: () => setRedeemTarget(null),
      onRedeem: async (id, force) => {
        const updated = await ctx.rest(`/accounts/${encodeURIComponent(id)}/redeem-reset`, {
          method: 'POST',
          body: { force }
        })
        refreshPoolState(updated, true)
        host.notify(updated?.redeem_result?.message || 'Redeemed banked reset credit.')
      }
    }),
    h(ConfirmDialog, {
      open: Boolean(removeTarget),
      onClose: () => setRemoveTarget(null),
      title: copy.removeTitle(removeTarget?.label),
      description: copy.removeDesc,
      confirmLabel: copy.removeConfirmBtn,
      destructive: true,
      onConfirm: async () => {
        if (!removeTarget) return
        const updated = await ctx.rest(`/accounts/${encodeURIComponent(removeTarget.id)}`, {
          method: 'DELETE'
        })
        refreshPoolState(updated, true)
      }
    })
  )
}

function CodexPoolStatusbarChip({ ctx }) {
  const i18nCtx = typeof useI18n === 'function' ? useI18n() : null
  const appLocale = i18nCtx?.locale || 'en'
  const activeProfile = useValue(host.state.profile)
  const queryKey = useMemo(() => [...QUERY_ROOT, activeProfile || 'default'], [activeProfile])

  const stateQuery = usePoolState(ctx, queryKey)

  const data = stateQuery.data
  const total = data?.summary?.total ?? 0
  if (!total) return null

  const lang = resolveUiLang(data?.settings?.ui_language, appLocale)
  const copy = MESSAGES[lang] || MESSAGES.en
  const healthy = data.summary.eligible ?? data.summary.healthy
  const accounts = data.accounts || []
  const preferred = accounts.find(a => a.index === data.summary.next_slot)
  const minLeft = tightestRemainingPct(preferred?.quota)
  const next = preferred ? ' · → #' + preferred.index : ''
  const leftText = next + (minLeft !== null ? ' · ' + displayPercent(minLeft) + '%' : '')
  const low = minLeft !== null && minLeft <= LOW_QUOTA_WARN_PCT
  const tone = healthy === 0 ? 'bad' : low || preferred?.quota?.uncertain ? 'warn' : 'good'
  const primary = accounts[0]
  const tipText = [
    preferred ? copy.expected(preferred.index, preferred.label) : copy.readyBadge(healthy, total),
    preferred?.index > 1 && '#1 ' + statusMeta(primary, data.summary.next_slot, copy).text,
    data.summary.model,
    data.chat_model?.provider && copy.defaultProvider + ' · ' + data.chat_model.provider,
    primary?.status === 'quota_exhausted' && primary.cooldown_remaining_seconds &&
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
      h('span', { className: 'tabular-nums' }, `Codex ${healthy}/${total}${leftText}`)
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
    const total = accounts.length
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
    const syncUiCaches = () => {
      queryClient.invalidateQueries({ queryKey: QUERY_ROOT })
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
          label: 'Codex Multi-Account: Manage ChatGPT Pool & Quotas',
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
          label: 'Codex Multi-Account: Switch Main Chat to Codex Pool',
          icon: icons.Cpu || icons.Check,
          keywords: ['codex', 'chatgpt', 'model', 'main', 'switch', 'pool'],
          run: () => {
            ctx
              .rest('/activate-model', { method: 'POST', body: { provider: 'openai-codex', model: '' } })
              .then(res => {
                syncUiCaches()
                if (typeof window !== 'undefined') window.dispatchEvent(new Event('focus'))
                const info = res?.activate_result
                host.notify(
                  info ? `Switched Main Chat to ${info.provider} / ${info.model}.` : 'Switched Main Chat to Codex Pool.'
                )
              })
              .catch(err => host.notifyError(err instanceof Error ? err.message : 'Switch failed.'))
          }
        }
      },
      {
        id: 'balance-pool',
        area: PALETTE_AREA,
        data: {
          id: 'balance-pool',
          label: 'Codex Multi-Account: Balance to Least-Used Account',
          icon: icons.RefreshCw,
          keywords: ['codex', 'chatgpt', 'balance', 'quota', 'rotate'],
          run: () => {
            ctx
              .rest('/balance', { method: 'POST', body: {} })
              .then(res => {
                syncUiCaches()
                host.notify(res?.balance_result?.message || 'Balanced Codex pool.')
              })
              .catch(err => host.notifyError(err instanceof Error ? err.message : 'Balance failed.'))
          }
        }
      },
      {
        id: 'refresh-quotas',
        area: PALETTE_AREA,
        data: {
          id: 'refresh-quotas',
          label: 'Codex Multi-Account: Refresh All 5h / 7d Quotas',
          icon: icons.RefreshCw,
          keywords: ['codex', 'chatgpt', 'quota', 'usage', 'refresh'],
          run: () => {
            ctx
              .rest('/refresh-quota', { method: 'POST', body: { entry_id: null, force: true } })
              .then(res => {
                syncUiCaches()
                const copy = MESSAGES[resolveUiLang(res.settings?.ui_language, 'en')] || MESSAGES.en
                const failed = Object.keys(res.refresh_result?.errors || {}).length
                if (failed) host.notifyError(copy.partial(failed))
                else host.notify(copy.refreshedToast)
              })
              .catch(err => host.notifyError(err instanceof Error ? err.message : 'Quota refresh failed.'))
          }
        }
      }
    ])
  }
}
