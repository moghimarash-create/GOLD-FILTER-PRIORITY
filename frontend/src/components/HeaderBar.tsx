import React, { useRef } from 'react';
import {
  CalendarDays,
  CalendarRange,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileSpreadsheet,
  Filter,
  FolderUp,
  RefreshCw,
  Settings,
  Sparkles,
  Zap,
} from 'lucide-react';
import {
  ActiveTab,
  DatasetAudit,
  DatasetProfile,
  PriceSyncStatus,
  PriorityChain,
  TimeframeMode,
} from '../types';
import { useCollapsibleGlobal } from './CollapsibleBox';

interface Props {
  timeframe: TimeframeMode;
  onChangeTimeframe: (next: TimeframeMode) => void;
  activeTab: ActiveTab;
  onChangeTab: (tab: ActiveTab) => void;
  includeToday: boolean;
  onToggleIncludeToday: () => void;
  onSync: () => void;
  isSyncing: boolean;
  onSyncPrices?: () => void;
  isSyncingPrices?: boolean;
  priceSync?: PriceSyncStatus | null;
  onUploadFile: (file: File) => void;
  isUploading: boolean;
  onOpenSettings: () => void;
  activeProfile: DatasetProfile | null;
  audit: DatasetAudit | null;
  activeChain: PriorityChain | null;
  authEnabled?: boolean;
  onLogout?: () => void;
  isLoggingOut?: boolean;
  autoPilotEnabled?: boolean;
  autoPilotMode?: 'DRY_RUN' | 'LIVE';
  openReportsCount?: number;
}

const PriorityFunnelLogo: React.FC = () => (
  <svg width="30" height="30" viewBox="0 0 28 28" fill="none" className="shrink-0">
    <rect x="1" y="1" width="26" height="26" rx="6" className="fill-sky-600/10 stroke-sky-600/40" strokeWidth="1.2" />
    <path d="M5 7h18l-6.5 7.5v5.5l-5 2v-7.5L5 7z" className="stroke-sky-700 fill-sky-600/15" strokeWidth="1.6" strokeLinejoin="round" />
    <circle cx="20.5" cy="19.5" r="2.3" className="fill-amber-500" />
  </svg>
);

export const HeaderBar: React.FC<Props> = ({
  timeframe,
  onChangeTimeframe,
  activeTab,
  onChangeTab,
  includeToday,
  onToggleIncludeToday,
  onSync,
  isSyncing,
  onSyncPrices,
  isSyncingPrices = false,
  priceSync = null,
  onUploadFile,
  isUploading,
  onOpenSettings,
  activeProfile,
  audit,
  activeChain,
  authEnabled = false,
  onLogout,
  isLoggingOut = false,
  autoPilotEnabled = false,
  autoPilotMode = 'DRY_RUN',
  openReportsCount = 0,
}) => {
  const fileRef = useRef<HTMLInputElement | null>(null);
  const { allExpanded, toggleAllBoxes } = useCollapsibleGlobal();
  const isWeekly = timeframe === 'weekly';

  const tabClass = (tab: ActiveTab) =>
    `h-8 px-3 rounded-md text-xs font-bold transition-colors border flex items-center gap-1.5 whitespace-nowrap ${
      activeTab === tab
        ? isWeekly
          ? 'bg-indigo-700 text-white border-indigo-700 shadow-2xs'
          : 'bg-sky-700 text-white border-sky-700 shadow-2xs'
        : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-50'
    }`;

  const chainSteps = activeChain?.steps?.filter((s) => s.enabled) || [];
  const dailySettled = audit?.settled_rows ?? 3862;
  const dailyPending = audit?.pending_rows ?? 52;
  const weeklyTotal = audit?.weekly_rows ?? 790;
  const weeklyPending = audit?.weekly_pending_rows ?? 11;
  const dailySeries = activeProfile?.kalshi_daily_series || 'KXGOLDD';
  const weeklySeries = activeProfile?.kalshi_weekly_series || 'KXGOLDW';

  return (
    <header className="border-b border-slate-200 bg-white shadow-2xs">
      {/* Top-Level Prominent Dual Timeframe Switcher Bar (DAILY 3,914 Rows <-> KXGOLDD | WEEKLY 790 Rows Raw-Sum <-> KXGOLDW) */}
      <div className="bg-slate-900 text-slate-100 border-b border-slate-800">
        <div className="max-w-[1640px] mx-auto px-4 py-1.5 flex flex-wrap items-center justify-between gap-2">
          <div
            data-testid="header-timeframe-toggle"
            className="inline-flex flex-wrap items-center gap-1.5 rounded-xl bg-slate-950/90 border border-slate-700 p-1"
          >
            <button
              id="btn-timeframe-daily"
              data-testid="btn-timeframe-daily"
              type="button"
              onClick={() => onChangeTimeframe('daily')}
              className={`px-3 py-1.5 rounded-lg text-xs font-extrabold flex items-center gap-1.5 transition-all ${
                !isWeekly
                  ? 'bg-amber-400 text-slate-950 shadow-sm'
                  : 'text-slate-300 hover:text-white hover:bg-slate-800'
              }`}
            >
              <CalendarDays className="h-3.5 w-3.5 shrink-0" />
              <span>
                📅 حالت روزانه · <span className="font-mono">DAILY</span> (
                <span dir="ltr" className="font-mono ltr-num">
                  {dailySettled.toLocaleString()} + {dailyPending}
                </span>{' '}
                روز ← <span className="font-mono">{dailySeries}</span>)
              </span>
            </button>

            <button
              id="btn-timeframe-weekly"
              data-testid="btn-timeframe-weekly"
              type="button"
              onClick={() => onChangeTimeframe('weekly')}
              className={`px-3 py-1.5 rounded-lg text-xs font-extrabold flex items-center gap-1.5 transition-all ${
                isWeekly
                  ? 'bg-indigo-500 text-white shadow-sm ring-1 ring-amber-300/60'
                  : 'text-slate-300 hover:text-white hover:bg-slate-800'
              }`}
            >
              <CalendarRange className="h-3.5 w-3.5 shrink-0" />
              <span>
                📆 حالت هفتگی · <span className="font-mono">WEEKLY</span> جمع خام (
                <span dir="ltr" className="font-mono ltr-num">
                  {weeklyTotal.toLocaleString()}
                </span>{' '}
                هفته ← <span className="font-mono">{weeklySeries}</span>)
              </span>
            </button>
          </div>

          <div className="hidden xl:flex items-center gap-2 text-[11px] text-slate-300">
            {isWeekly ? (
              <span className="inline-flex items-center gap-1.5 rounded-md bg-indigo-950/90 border border-indigo-500/50 px-2.5 py-0.5 text-indigo-200 font-bold">
                <span>افق کامل هفته دوشنبه تا جمعه ۱۷:۰۰ نیویورک · جمع خام بدون ضریب تعطیلات</span>
                <span className="text-indigo-400">|</span>
                <span dir="ltr" className="font-mono text-amber-300">
                  P₀ = Week_Open_Price
                </span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 rounded-md bg-slate-800 border border-slate-700 px-2.5 py-0.5 text-slate-200 font-semibold">
                <span>افق ۲۴ ساعته تسویه ۱۷:۰۰ نیویورک</span>
                <span className="text-slate-500">|</span>
                <span dir="ltr" className="font-mono text-amber-300">
                  Date &lt; Target · 100% Day Coverage
                </span>
              </span>
            )}
          </div>
        </div>
      </div>

      <div className="max-w-[1640px] mx-auto px-4 py-2 min-h-[56px] flex flex-wrap items-center justify-between gap-2.5">
        {/* Right / Primary Navigation & Actions (RTL) */}
        <div className="flex items-center gap-1.5 flex-wrap">
          <button
            id="tab-manual-btn"
            type="button"
            onClick={() => onChangeTab('manual')}
            className={tabClass('manual')}
          >
            <Filter className="h-3.5 w-3.5" />
            <span>{isWeekly ? 'فیلتر دستی هفتگی و AutoFilter (★)' : 'فیلتر دستی و AutoFilter (★)'}</span>
          </button>

          <button
            id="tab-auto-btn"
            type="button"
            onClick={() => onChangeTab('auto')}
            className={tabClass('auto')}
          >
            <Zap className="h-3.5 w-3.5" />
            <span>{isWeekly ? 'اجرای خودکار هفته' : 'اجرای خودکار روز'}</span>
          </button>

          <button
            id="tab-weekly-btn"
            type="button"
            onClick={() => onChangeTab('weekly')}
            className={tabClass('weekly')}
          >
            <CalendarDays className="h-3.5 w-3.5" />
            <span>
              {isWeekly
                ? `جدول کارنامه هفته‌ها و ${weeklyPending} هفته آینده`
                : 'جدول هفته‌به‌هفته و ۵۲ روز'}
            </span>
          </button>

          <button
            id="tab-optimizer-btn"
            type="button"
            onClick={() => onChangeTab('optimizer')}
            className={tabClass('optimizer')}
          >
            <Sparkles className="h-3.5 w-3.5" />
            <span>
              {isWeekly ? 'بهینه‌ساز ۹۴ ستون هفتگی' : 'بهینه‌ساز اولویت ۹۴ ستون'}
            </span>
          </button>

          <button
            id="tab-daily-report-btn"
            data-testid="tab-daily-report-btn"
            type="button"
            onClick={() => onChangeTab('daily_report')}
            className={tabClass('daily_report')}
          >
            <span>📋 گزارش روزانه</span>
            {autoPilotEnabled && (
              <span
                data-testid="header-autopilot-active-badge"
                className={`px-1.5 py-0.5 rounded text-[10px] font-extrabold leading-none ${
                  activeTab === 'daily_report'
                    ? 'bg-white/20 text-white border border-white/30'
                    : autoPilotMode === 'LIVE'
                    ? 'bg-rose-100 text-rose-800 border border-rose-300'
                    : 'bg-emerald-100 text-emerald-800 border border-emerald-300'
                }`}
              >
                🤖 فعال
              </span>
            )}
            {openReportsCount > 0 && (
              <span
                data-testid="header-open-reports-badge"
                className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-extrabold leading-none ltr-num ${
                  activeTab === 'daily_report'
                    ? 'bg-amber-300 text-slate-950'
                    : 'bg-amber-100 text-amber-900 border border-amber-300'
                }`}
              >
                {openReportsCount} باز
              </span>
            )}
          </button>

          <div className="h-5 w-px bg-slate-200 mx-1 hidden md:block" />

          {/* Self-Date Inclusion Toggle */}
          <label
            htmlFor="include-today-switch"
            className="flex items-center gap-1.5 cursor-pointer select-none px-1"
            title={
              isWeekly
                ? 'وقتی خاموش باشد، در فیلتر دستی فقط هفته‌های قبل از هفته هدف (Week_End_Date < Target) بررسی می‌شوند'
                : 'وقتی خاموش باشد، در فیلتر دستی هم فقط ردیف‌های قبل از تاریخ هدف (Date < Target · Walk-Forward) بررسی می‌شوند'
            }
          >
            <button
              id="include-today-switch"
              type="button"
              role="switch"
              aria-checked={includeToday}
              onClick={onToggleIncludeToday}
              className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors focus:outline-none ${
                includeToday ? 'bg-sky-700' : 'bg-slate-300'
              }`}
            >
              <span
                className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                  includeToday ? '-translate-x-4' : '-translate-x-0.5'
                }`}
              />
            </button>
            <span className="text-[11px] text-slate-700 font-semibold whitespace-nowrap">
              {isWeekly ? 'شمول خودِ هفته' : 'شمول تاریخ خودِ روز'}
            </span>
          </label>

          <div className="h-5 w-px bg-slate-200 mx-1 hidden md:block" />

          {/* Sync Read-Only from Google Sheets */}
          <button
            id="sync-sheets-btn"
            type="button"
            onClick={onSync}
            disabled={isSyncing}
            className="h-8 px-2.5 rounded-md text-xs font-semibold border border-slate-300 bg-white text-slate-800 hover:bg-slate-50 flex items-center gap-1.5 transition disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 text-sky-600 ${isSyncing ? 'animate-spin' : ''}`} />
            <span>{isSyncing ? 'در حال دریافت...' : 'به‌روزرسانی از شیت‌ها'}</span>
          </button>

          {/* Settle Daily 17:00 NY Gold Candles (GC=F) + Live Last Auto-Sync Indicator */}
          {onSyncPrices && (
            <button
              id="sync-prices-btn"
              data-testid="sync-prices-btn"
              type="button"
              onClick={onSyncPrices}
              disabled={isSyncingPrices}
              title={
                priceSync?.last_success_et
                  ? `آپدیت خودکار قیمت طلا (GC=F · ۱۷:۰۰ NY) · آخرین بررسی: ${priceSync.last_success_et} · زمان‌بند پس‌زمینه: ۱۷:۰۵، ۱۷:۲۰ و ۱۸:۰۰ ET`
                  : 'تسویه خودکار کندل‌های ۱۷:۰۰ نیویورک طلا (GC=F) بدون تغییر ستون‌های نجومی/رمل/جمتریا'
              }
              className="h-8 px-2.5 rounded-md text-xs font-extrabold border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-950 flex items-center gap-1.5 transition disabled:opacity-50 whitespace-nowrap"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 text-amber-700 ${isSyncingPrices ? 'animate-spin' : ''}`}
              />
              <span>{isSyncingPrices ? 'تسویه قیمت...' : '⚡ تسویه قیمت ۱۷:۰۰ NY'}</span>
              {(priceSync?.last_settled_date || audit?.last_settled_date) && (
                <span
                  dir="ltr"
                  data-testid="header-price-sync-badge"
                  className={`px-1.5 py-0.5 rounded font-mono text-[10px] font-extrabold leading-none ltr-num ${
                    priceSync?.up_to_date !== false
                      ? 'bg-emerald-600 text-white'
                      : 'bg-amber-200 text-amber-950'
                  }`}
                >
                  GC=F · {priceSync?.last_settled_date || audit?.last_settled_date}
                </span>
              )}
            </button>
          )}

          {/* Direct XLSX Upload */}
          <input
            ref={fileRef}
            type="file"
            accept=".xlsx,.xlsm,.csv"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) onUploadFile(f);
              e.target.value = '';
            }}
          />
          <button
            id="upload-xlsx-header-btn"
            type="button"
            onClick={() => fileRef.current?.click()}
            disabled={isUploading}
            title="آپلود مستقیم فایل اکسل (.xlsx)"
            className="h-8 px-2.5 rounded-md text-xs font-semibold border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 flex items-center gap-1 transition disabled:opacity-50"
          >
            <FolderUp className="h-3.5 w-3.5 text-amber-600" />
            <span className="hidden lg:inline">{isUploading ? '...' : 'آپلود اکسل'}</span>
          </button>

          {/* Global Expand / Collapse All Section Boxes Toggle */}
          <button
            id="btn-toggle-all-boxes"
            data-testid="btn-toggle-all-boxes"
            type="button"
            onClick={toggleAllBoxes}
            title="باز یا بسته کردن کشویی تمام باکس‌های صفحه (ذخیره در مرورگر)"
            className="h-8 px-2.5 rounded-md text-xs font-bold border border-slate-300 bg-slate-100 hover:bg-slate-200 text-slate-800 flex items-center gap-1 transition whitespace-nowrap"
          >
            {allExpanded ? (
              <>
                <span>بستن باکس‌ها ▴</span>
                <ChevronUp className="h-3.5 w-3.5 text-slate-600" />
              </>
            ) : (
              <>
                <span>باز کردن همه باکس‌ها ▾</span>
                <ChevronDown className="h-3.5 w-3.5 text-slate-600" />
              </>
            )}
          </button>

          {/* Dataset Profile Switcher & Audit Pill */}
          <button
            id="settings-header-btn"
            type="button"
            onClick={onOpenSettings}
            title={`تنظیمات دیتابیس شیت‌ها (${activeProfile?.name || 'GOLD'})`}
            className="h-8 px-2.5 rounded-md text-xs font-semibold border border-slate-300 bg-slate-50 hover:bg-slate-100 text-slate-800 flex items-center gap-1.5 transition"
          >
            <Settings className="h-3.5 w-3.5 text-slate-600" />
            <span dir="ltr" className="font-mono text-[11px] font-bold">
              {activeProfile?.symbol || 'XAUUSD'} ·{' '}
              {isWeekly
                ? `${(audit?.weekly_settled_rows ?? 779).toLocaleString()}+${audit?.weekly_pending_rows ?? 11}W`
                : audit
                ? `${audit.settled_rows.toLocaleString()}+${audit.pending_rows}`
                : '3,862+52'}
            </span>
          </button>

          {/* Direct Read-Only Google Sheet Source Link */}
          {activeProfile?.spreadsheet_url && (
            <a
              href={activeProfile.spreadsheet_url}
              target="_blank"
              rel="noopener noreferrer"
              title={`منبع Read-Only شیت گوگل: ${activeProfile.sheet_tab}`}
              className="hidden 2xl:inline-flex h-8 px-2.5 rounded-md border border-emerald-200 bg-emerald-50/70 hover:bg-emerald-100/70 text-emerald-900 text-[11px] font-semibold items-center gap-1 transition"
            >
              <FileSpreadsheet className="h-3.5 w-3.5 text-emerald-600" />
              <span dir="ltr" className="font-mono">
                {activeProfile.sheet_tab}
              </span>
              <ExternalLink className="h-3 w-3 text-emerald-600" />
            </a>
          )}

          {/* Conditional App Password Logout Button (Shown Only When APP_PASSWORD Is Active) */}
          {authEnabled && onLogout && (
            <button
              id="logout-header-btn"
              data-testid="logout-header-btn"
              type="button"
              onClick={onLogout}
              disabled={isLoggingOut}
              title="خروج امن و قفل مجدد برنامه"
              className="h-8 px-2.5 rounded-md text-xs font-bold border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-950 flex items-center gap-1 transition whitespace-nowrap disabled:opacity-50"
            >
              <span>{isLoggingOut ? '...' : '🔒 خروج'}</span>
            </button>
          )}
        </div>

        {/* Left Side Brand Logo & Live Priority Chain Trail */}
        <div className="flex items-center gap-2.5 shrink-0 mr-auto sm:mr-0" dir="ltr">
          <PriorityFunnelLogo />
          <div className="flex flex-col items-start">
            <div className="flex items-center gap-1.5">
              <h1 className="font-mono text-sm sm:text-base font-extrabold tracking-tight text-slate-900">
                GOLD-FILTER-PRIORITY
              </h1>
              <span
                className={`rounded text-white px-1.5 py-0.5 text-[10px] font-sans font-bold ${
                  isWeekly ? 'bg-indigo-700' : 'bg-sky-700'
                }`}
              >
                {isWeekly ? '94-COL WEEKLY RAW-SUM' : '94-COL EXCEL ENGINE'}
              </span>
            </div>
            <div className="text-[10px] font-mono text-slate-500 flex items-center gap-1 mt-0.2 flex-wrap">
              {chainSteps.length > 0 ? (
                <>
                  {chainSteps.slice(0, 5).map((st, i) => (
                    <React.Fragment key={`${st.col_key}-${i}`}>
                      <span className={i === 0 ? 'font-bold text-slate-800' : ''}>
                        {st.col_key.replace('ELE-', '')}
                      </span>
                      <span>→</span>
                    </React.Fragment>
                  ))}
                  <span className="text-emerald-700 font-extrabold">
                    MIN-{activeChain?.min_samples ?? 5}
                  </span>
                </>
              ) : (
                <>
                  <span className="font-bold text-slate-800">{isWeekly ? 'BCD' : 'DAY'}</span>
                  <span>→</span>
                  <span>PRIM</span>
                  <span>→</span>
                  <span>FINAL</span>
                  <span>→</span>
                  <span className="text-emerald-700 font-extrabold">EXCEL-BOUNDS</span>
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    </header>
  );
};
