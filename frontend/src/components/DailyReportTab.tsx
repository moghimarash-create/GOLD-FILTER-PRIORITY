import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Download,
  ExternalLink,
  FileSpreadsheet,
  Play,
  RefreshCw,
  Save,
  ShieldAlert,
  ShieldCheck,
  Target,
  TrendingDown,
  TrendingUp,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import {
  AutoPilotConfig,
  AutoPilotExecutionMode,
  AutoPilotMinConsensus,
  AutoPilotStatusResponse,
  DUAL_PULLBACK_BADGE_FA,
  DailyPositionReport,
  DailyReportLeg,
  DailyReportsKpiSummary,
  PriorityChain,
  TimeframeMode,
} from '../types';
import { CollapsibleBox } from './CollapsibleBox';
import { formatPrice } from './TableBadges';

interface Props {
  dailyChains: PriorityChain[];
  weeklyChains: PriorityChain[];
  onAutoPilotStateChange?: (summary: {
    enabled: boolean;
    executionMode: AutoPilotExecutionMode;
    openPositionsCount: number;
  }) => void;
  onJumpToTargetDate?: (timeframe: TimeframeMode, targetDate: string) => void;
  onNotify?: (msg: string, isError?: boolean) => void;
}

const DEFAULT_KPI: DailyReportsKpiSummary = {
  total_reports: 0,
  executed_positions_count: 0,
  open_count: 0,
  waiting_count: 0,
  tp_hit_count: 0,
  settled_count: 0,
  settled_win_count: 0,
  settled_loss_count: 0,
  skipped_count: 0,
  closed_count: 0,
  win_count: 0,
  loss_count: 0,
  win_rate_pct: 0,
  total_fees_usd: 0,
  total_invested_usd: 0,
  open_exposure_usd: 0,
  unrealized_pnl_usd: 0,
  realized_pnl_usd: 0,
  net_total_pnl_usd: 0,
};

function toPersianDigits(val: string | number): string {
  return String(val).replace(/\d/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[Number(d)]);
}

function formatSignedUsd(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  const sign = val > 0 ? '+' : val < 0 ? '-' : '';
  return `${sign}$${Math.abs(val).toFixed(2)}`;
}

function formatSignedPct(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  const sign = val > 0 ? '+' : '';
  return `${sign}${val.toFixed(2)}%`;
}

function resolveLegPullbackBadge(lg: DailyReportLeg): { text: string; cls: string } | null {
  const isPullbackRole =
    lg.role === 'pullback_limit' || Boolean(lg.cancel_after_et);
  if (!isPullbackRole && !lg.order_status_label) {
    return null;
  }
  const ordSt = String(lg.order_status || lg.leg_status || '').toUpperCase();
  const expEt = lg.cancel_after_et || '11:30';
  if (ordSt === 'RESTING' || lg.leg_status === 'RESTING') {
    return {
      text: lg.order_status_label || `RESTING @ ${lg.entry_price_cents}¢ تا ${expEt} ET`,
      cls: 'bg-amber-100 text-amber-950 border-amber-400',
    };
  }
  if (ordSt === 'CANCELED' || lg.leg_status === 'CANCELED') {
    return {
      text: lg.order_status_label || 'CANCELED 11:30',
      cls: 'bg-slate-200 text-slate-700 border-slate-300',
    };
  }
  if (ordSt === 'PARTIAL_CANCELED_1130') {
    const filledCnt = lg.filled_contracts ?? lg.contracts;
    return {
      text: lg.order_status_label || `FILLED در پولبک (${filledCnt}×) · CANCELED 11:30`,
      cls: 'bg-emerald-100 text-emerald-950 border-emerald-400',
    };
  }
  if (isPullbackRole) {
    return {
      text: lg.order_status_label || 'FILLED در پولبک',
      cls: 'bg-emerald-100 text-emerald-950 border-emerald-400',
    };
  }
  return null;
}

function resolveLegStrategy4Meta(lg: DailyReportLeg): {
  evPct: number;
  tpContracts: number;
  runnerContracts: number;
  isFreeRoll: boolean;
  pullbackBadge: { text: string; cls: string } | null;
} {
  let evPct = 0;
  if (typeof lg.ev_per_dollar_pct === 'number' && Number.isFinite(lg.ev_per_dollar_pct)) {
    evPct = lg.ev_per_dollar_pct;
  } else if (typeof lg.ev_per_dollar === 'number' && Number.isFinite(lg.ev_per_dollar)) {
    evPct = lg.ev_per_dollar * 100;
  } else {
    const contracts = Math.max(1, Number(lg.contracts) || 1);
    const cEff =
      (Number(lg.entry_price_cents) || 0) / 100 +
      (Number(lg.fee_dollars) || 0) / contracts;
    const qModel = (Number(lg.fair_cents) || 0) / 100;
    evPct = cEff > 0 ? ((qModel - cEff) / cEff) * 100 : 0;
  }

  const isRestingOrCanceled =
    lg.leg_status === 'RESTING' ||
    lg.leg_status === 'CANCELED' ||
    String(lg.order_status || '').toUpperCase() === 'RESTING' ||
    String(lg.order_status || '').toUpperCase() === 'CANCELED';
  const totalContracts = isRestingOrCanceled
    ? Math.max(0, Number(lg.filled_contracts ?? 0))
    : Math.max(0, Number(lg.contracts) || 0);
  const tpContracts =
    typeof lg.tp_sell_contracts === 'number' && Number.isFinite(lg.tp_sell_contracts)
      ? Math.max(0, Math.min(totalContracts, lg.tp_sell_contracts))
      : lg.auto_tp_cents
      ? totalContracts
      : 0;
  const runnerContracts = isRestingOrCanceled
    ? totalContracts
    : typeof lg.runner_contracts === 'number' && Number.isFinite(lg.runner_contracts)
    ? Math.max(0, lg.runner_contracts)
    : Math.max(0, totalContracts - tpContracts);
  const isFreeRoll =
    (lg.freeroll_sell_count ?? 0) > 0 ||
    lg.exit_strategy === 'FREEROLL_PARTIAL_PLUS_RUNNER' ||
    lg.exit_strategy === 'FREEROLL_FULL_LEG1' ||
    (lg.role === 'safe_anchor' && tpContracts > 0) ||
    (tpContracts > 0 && runnerContracts > 0);

  return {
    evPct,
    tpContracts,
    runnerContracts,
    isFreeRoll,
    pullbackBadge: resolveLegPullbackBadge(lg),
  };
}

function formatLiveNyClock(offsetMs: number): string {
  const dt = new Date(Date.now() + offsetMs);
  try {
    const fmt = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'America/New_York',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
      timeZoneName: 'short',
    });
    return fmt.format(dt).replace(',', '');
  } catch {
    return dt.toISOString();
  }
}

function statusBadgeStyle(status: string): string {
  switch (status) {
    case 'OPEN':
      return 'bg-sky-100 text-sky-950 border-sky-300';
    case 'FREEROLL_RUNNER':
      return 'bg-indigo-100 text-indigo-950 border-indigo-300';
    case 'TP_HIT':
      return 'bg-emerald-100 text-emerald-950 border-emerald-400';
    case 'SETTLED_WIN':
      return 'bg-emerald-600 text-white border-emerald-700';
    case 'SETTLED_LOSS':
      return 'bg-rose-100 text-rose-900 border-rose-300';
    case 'WAITING_PULLBACK_ANTI_CHASE':
      return 'bg-rose-100 text-rose-950 border-rose-400';
    case 'WAITING_FOR_WINDOW':
    case 'WAITING_FOR_EDGE':
    case 'MARKET_DATA_UNAVAILABLE':
      return 'bg-amber-100 text-amber-950 border-amber-300';
    case 'SKIPPED_ANTI_CHASE':
    case 'T2_SKIPPED_ANTI_CHASE':
      return 'bg-rose-50 text-rose-900 border-rose-300';
    case 'SKIPPED_LOW_CONSENSUS':
    case 'SKIPPED_NO_EDGE':
      return 'bg-slate-100 text-slate-700 border-slate-300';
    default:
      return 'bg-slate-100 text-slate-700 border-slate-300';
  }
}

export const DailyReportTab: React.FC<Props> = ({
  dailyChains,
  weeklyChains,
  onAutoPilotStateChange,
  onJumpToTargetDate,
  onNotify,
}) => {
  const [statusData, setStatusData] = useState<AutoPilotStatusResponse | null>(null);
  const [configDraft, setConfigDraft] = useState<AutoPilotConfig>({
    enabled: false,
    execution_mode: 'DRY_RUN',
    daily_enabled: true,
    weekly_enabled: true,
    daily_chain_id: 'ens_ref3_aligned',
    weekly_chain_id: 'weekly_ens_ref3_aligned',
    entry_window_start_et: '20:00',
    entry_window_cutoff_et: '15:45',
    poll_interval_sec: 60,
    min_consensus_level: 'CAUTIOUS',
    min_net_edge_cents: 2.0,
    max_budget_usd: 50.0,
    weekly_max_budget_usd: 100.0,
    consensus_sizing_enabled: true,
    auto_tp_enabled: false,
    auto_sync_sheets: true,
    auto_price_sync_enabled: true,
    anchor_two_tranche_enabled: true,
    tranche1_weight: 0.6,
    anti_chase_max_atr: 0.6,
    gift_boost_atr: 0.25,
  });
  const draftLoadedRef = useRef<boolean>(false);

  // Live NY clock offset vs browser clock
  const [serverClockOffsetMs, setServerClockOffsetMs] = useState<number>(0);
  const [liveNyClock, setLiveNyClock] = useState<string>(() => formatLiveNyClock(0));

  // Reports & Filters
  const [filterTimeframe, setFilterTimeframe] = useState<string>('all');
  const [filterMode, setFilterMode] = useState<string>('all');
  const [filterStatus, setFilterStatus] = useState<string>('all');
  const [filterSource, setFilterSource] = useState<string>('all');

  const [reports, setReports] = useState<DailyPositionReport[]>([]);
  const [kpi, setKpi] = useState<DailyReportsKpiSummary>(DEFAULT_KPI);
  const [expandedReportId, setExpandedReportId] = useState<string | null>(null);

  const [isSavingConfig, setIsSavingConfig] = useState<boolean>(false);
  const [isRunningNow, setIsRunningNow] = useState<boolean>(false);
  const [isReconciling, setIsReconciling] = useState<boolean>(false);
  const [isSyncingPrices, setIsSyncingPrices] = useState<boolean>(false);
  const [isExporting, setIsExporting] = useState<boolean>(false);
  const [isLoadingReports, setIsLoadingReports] = useState<boolean>(false);
  const [deletingReportId, setDeletingReportId] = useState<string | null>(null);

  const notify = useCallback(
    (msg: string, isError = false) => {
      if (onNotify) onNotify(msg, isError);
    },
    [onNotify]
  );

  const syncParentBadge = useCallback(
    (st: AutoPilotStatusResponse) => {
      if (onAutoPilotStateChange) {
        onAutoPilotStateChange({
          enabled: st.config.enabled,
          executionMode: st.config.execution_mode,
          openPositionsCount: st.open_positions_count,
        });
      }
    },
    [onAutoPilotStateChange]
  );

  const fetchStatus = useCallback(
    async (overwriteForm = false) => {
      try {
        const st = await api.getAutoPilotStatus();
        setStatusData(st);
        syncParentBadge(st);
        if (st.now_utc) {
          const srvMs = Date.parse(st.now_utc);
          if (Number.isFinite(srvMs)) {
            setServerClockOffsetMs(srvMs - Date.now());
          }
        }
        if (!draftLoadedRef.current || overwriteForm) {
          setConfigDraft(st.config);
          draftLoadedRef.current = true;
        }
      } catch (err: unknown) {
        notify(err instanceof Error ? err.message : 'خطا در دریافت وضعیت اتوپایلوت', true);
      }
    },
    [notify, syncParentBadge]
  );

  const fetchReports = useCallback(async () => {
    setIsLoadingReports(true);
    try {
      const res = await api.getDailyReports({
        timeframe: filterTimeframe,
        mode: filterMode,
        status: filterStatus,
        source: filterSource,
        limit: 250,
      });
      setReports(res.reports);
      setKpi(res.kpi_summary);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در دریافت لیست گزارش روزانه', true);
    } finally {
      setIsLoadingReports(false);
    }
  }, [filterTimeframe, filterMode, filterStatus, filterSource, notify]);

  useEffect(() => {
    fetchStatus(true);
  }, [fetchStatus]);

  useEffect(() => {
    fetchReports();
  }, [fetchReports]);

  // 1-second live NY ET clock + 20-second background status/reports refresh
  useEffect(() => {
    const clockTimer = window.setInterval(() => {
      setLiveNyClock(formatLiveNyClock(serverClockOffsetMs));
    }, 1000);
    const pollTimer = window.setInterval(() => {
      fetchStatus(false);
      fetchReports();
    }, 20000);
    return () => {
      window.clearInterval(clockTimer);
      window.clearInterval(pollTimer);
    };
  }, [serverClockOffsetMs, fetchStatus, fetchReports]);

  const handleSaveConfig = async (overridePatch?: Partial<AutoPilotConfig>) => {
    const nextCfg: AutoPilotConfig = { ...configDraft, ...(overridePatch || {}) };
    setIsSavingConfig(true);
    try {
      const res = await api.saveAutoPilotConfig(nextCfg);
      setConfigDraft(res.config);
      setStatusData(res.status);
      syncParentBadge(res.status);
      notify(res.message);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در ذخیره تنظیمات اتوپایلوت', true);
    } finally {
      setIsSavingConfig(false);
    }
  };

  const handleRunNow = async () => {
    setIsRunningNow(true);
    try {
      const res = await api.runAutoPilotNow({
        ignore_time_window: true,
        reset_day_lock: false,
      });
      setStatusData(res.status);
      syncParentBadge(res.status);
      await fetchReports();

      const tfOutcomes = (res.cycle?.timeframes || {}) as Record<
        string,
        { action?: string; message?: string; report_id?: string }
      >;
      const firstOutcome = tfOutcomes.daily || tfOutcomes.weekly;
      if (firstOutcome?.report_id) {
        setExpandedReportId(firstOutcome.report_id);
      }
      notify(
        firstOutcome?.message ||
          (res.cycle?.reason as string) ||
          'چرخه بررسی فوری اتوپایلوت با موفقیت اجرا شد.'
      );
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در اجرای فوری اتوپایلوت', true);
    } finally {
      setIsRunningNow(false);
    }
  };

  const handleReconcile = async () => {
    setIsReconciling(true);
    try {
      const res = await api.reconcileDailyReports();
      await fetchReports();
      await fetchStatus(false);
      notify(res.message);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در همگام‌سازی پوزیشن‌ها', true);
    } finally {
      setIsReconciling(false);
    }
  };

  const handleSyncPrices = async () => {
    setIsSyncingPrices(true);
    try {
      const res = await api.syncGoldPrices({ force: true });
      await fetchStatus(false);
      await fetchReports();
      notify(res.message);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در تسویه قیمت ۱۷:۰۰ نیویورک طلا', true);
    } finally {
      setIsSyncingPrices(false);
    }
  };

  const handleDownloadXlsx = async () => {
    setIsExporting(true);
    try {
      await api.downloadDailyReportsXlsx({
        timeframe: filterTimeframe,
        mode: filterMode,
        status: filterStatus,
        source: filterSource,
      });
      notify('فایل اکسل گزارش روزانه پوزیشن‌ها دانلود شد.');
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در دانلود اکسل گزارش روزانه', true);
    } finally {
      setIsExporting(false);
    }
  };

  const handleDeleteReport = async (rep: DailyPositionReport) => {
    setDeletingReportId(rep.report_id);
    try {
      const res = await api.deleteDailyReport(rep.report_id);
      if (expandedReportId === rep.report_id) {
        setExpandedReportId(null);
      }
      if (res.status) {
        setStatusData(res.status);
        syncParentBadge(res.status);
      } else {
        await fetchStatus(false);
      }
      await fetchReports();
      notify(res.message);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در بازنشانی قفل و حذف رکورد', true);
    } finally {
      setDeletingReportId(null);
    }
  };

  const renderChainOptions = useCallback((chainsList: PriorityChain[], isWeekly: boolean) => {
    const ensembles = chainsList.filter((c) => c.is_ensemble);
    const nonEnsembles = chainsList.filter((c) => !c.is_ensemble && !c.is_empty);
    return (
      <>
        <option value="auto_top1_ensemble">
          ★ برترین فرمول توافقی {isWeekly ? 'هفته' : 'روز'} از تب ۴ (رتبه #1 خودکار)
        </option>
        {ensembles.length > 0 && (
          <optgroup label="🤝 فرمول‌های توافقی چندپایه قفل‌شده (۶ فرمول)">
            {ensembles.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </optgroup>
        )}
        {nonEnsembles.length > 0 && (
          <optgroup label="📌 فرمول‌های پایه و اسلات‌های کشف">
            {nonEnsembles.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </optgroup>
        )}
      </>
    );
  }, []);

  const botActiveState = useMemo(() => {
    const cfg = statusData?.config || configDraft;
    if (!cfg.enabled) {
      return {
        label: 'خاموش (غیرفعال)',
        cls: 'bg-slate-200 text-slate-800 border-slate-300',
        dotCls: 'bg-slate-500',
      };
    }
    if (cfg.execution_mode === 'LIVE') {
      return {
        label: 'فعال LIVE (ارسال واقعی به کالشی)',
        cls: 'bg-rose-100 text-rose-950 border-rose-400',
        dotCls: 'bg-rose-600 animate-pulse',
      };
    }
    return {
      label: 'فعال DRY-RUN (معامله کاغذی خودکار)',
      cls: 'bg-emerald-100 text-emerald-950 border-emerald-400',
      dotCls: 'bg-emerald-600 animate-pulse',
    };
  }, [statusData?.config, configDraft]);

  const cycleBadgeCls = useMemo(() => {
    const st = statusData?.today_cycle_state;
    if (st === 'POSITION_ENTERED') return 'bg-emerald-100 text-emerald-950 border-emerald-400';
    if (st === 'TRANCHE_1_OPEN') return 'bg-sky-100 text-sky-950 border-sky-400';
    if (st === 'WAITING_PULLBACK_ANTI_CHASE') return 'bg-rose-100 text-rose-950 border-rose-400';
    if (st === 'WAITING_FOR_EDGE' || st === 'SCANNING_WINDOW')
      return 'bg-amber-100 text-amber-950 border-amber-400';
    if (st === 'SKIPPED_BY_GATE') return 'bg-rose-100 text-rose-900 border-rose-300';
    return 'bg-slate-100 text-slate-800 border-slate-300';
  }, [statusData?.today_cycle_state]);

  return (
    <div data-testid="daily-report-tab" className="space-y-3.5">
      {/* =====================================================================
          BOX 1: AUTOPILOT COMMAND & SCHEDULER CENTER
         ===================================================================== */}
      <CollapsibleBox
        storageKey="daily_report_autopilot_cmd"
        testId="autopilot-command-box"
        defaultExpanded={true}
        className="rounded-xl border-2 border-amber-300 bg-white shadow-xs overflow-hidden"
        headerClassName="px-3.5 py-2.5 bg-gradient-to-l from-amber-50/90 via-slate-50 to-emerald-50/50 hover:bg-amber-100/50 transition-colors"
        bodyClassName="p-3.5 border-t border-amber-200 space-y-3.5"
        icon={<Bot className="h-4 w-4 text-amber-700" />}
        title="🤖 مرکز فرماندهی و زمان‌بندی ربات اتوپایلوت (۱۰۰٪ خودکار بدون کلیک)"
        summaryPills={
          <>
            <span
              data-testid="autopilot-strategy4-badge"
              className="inline-flex items-center gap-1 rounded-md border border-indigo-300 bg-indigo-50 text-indigo-950 px-2 py-0.5 text-[10px] font-extrabold"
            >
              {statusData?.strategy_badge_fa || DUAL_PULLBACK_BADGE_FA}
            </span>
            <span
              data-testid="autopilot-status-pill"
              className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-extrabold ${botActiveState.cls}`}
            >
              <span className={`h-2 w-2 rounded-full ${botActiveState.dotCls}`} />
              <span>{botActiveState.label}</span>
            </span>
            <span className="inline-flex items-center gap-1 rounded-md bg-slate-900 text-amber-300 px-2 py-0.5 font-mono text-[11px] font-bold ltr-num">
              <Clock className="h-3 w-3" />
              <span>NY: {statusData?.now_et || liveNyClock}</span>
            </span>
            {statusData?.today_cycle_label_fa && (
              <span
                className={`rounded-md border px-2 py-0.5 text-[10px] font-extrabold ${cycleBadgeCls}`}
              >
                {statusData.today_cycle_label_fa}
              </span>
            )}
          </>
        }
        headerRight={
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleRunNow}
              disabled={isRunningNow}
              data-testid="autopilot-run-now-header-btn"
              className="h-7 px-2.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-amber-300 text-[11px] font-extrabold inline-flex items-center gap-1 shadow-2xs disabled:opacity-50"
            >
              <Zap className={`h-3.5 w-3.5 ${isRunningNow ? 'animate-pulse' : ''}`} />
              <span>{isRunningNow ? 'در حال بررسی...' : '⚡ اجرای فوری بررسی الان'}</span>
            </button>
          </div>
        }
      >
        {/* Top Live Telemetry Strip */}
        <div
          data-testid="autopilot-telemetry-strip"
          className="rounded-xl border border-slate-200 bg-slate-900 text-slate-100 p-3 grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-2.5 text-xs"
        >
          <div className="rounded-lg bg-slate-800/90 border border-slate-700 px-3 py-2 flex flex-col gap-1">
            <span className="text-[10px] text-slate-400 font-bold">ساعت زنده سرور به وقت نیویورک (ET)</span>
            <div
              dir="ltr"
              data-testid="autopilot-ny-clock"
              className="font-mono text-sm font-extrabold text-amber-300 ltr-num"
            >
              {liveNyClock}
            </div>
          </div>

          <div className="rounded-lg bg-slate-800/90 border border-slate-700 px-3 py-2 flex flex-col gap-1">
            <span className="text-[10px] text-slate-400 font-bold">وضعیت فعلی ربات پس‌زمینه</span>
            <div className="flex items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-[11px] font-extrabold border ${botActiveState.cls}`}
              >
                <span className={`h-2 w-2 rounded-full ${botActiveState.dotCls}`} />
                <span>{botActiveState.label}</span>
              </span>
            </div>
          </div>

          <div className="rounded-lg bg-slate-800/90 border border-slate-700 px-3 py-2 flex flex-col gap-1">
            <span className="text-[10px] text-slate-400 font-bold">زمان آخرین تیک زمان‌بند</span>
            <div dir="ltr" className="font-mono text-xs font-bold text-sky-300 ltr-num">
              {statusData?.last_check_et || 'هنوز تیکی ثبت نشده'}
            </div>
          </div>

          <div className="rounded-lg bg-slate-800/90 border border-slate-700 px-3 py-2 flex flex-col gap-1">
            <span className="text-[10px] text-slate-400 font-bold">وضعیت چرخه امروز</span>
            <div className="text-xs font-extrabold text-emerald-300">
              {statusData?.today_cycle_label_fa || 'آماده بررسی'}
            </div>
          </div>
        </div>

        {/* Phase 2.5 Live Anchor P0 + anchor_ticker, P0 Implied Cents, Live Implied Move $, & 2-Tranche Anti-Chase Strip */}
        {(() => {
          const p2 = statusData?.phase2_telemetry;
          const p0Cents = typeof p2?.p0_implied_cents === 'number' ? p2.p0_implied_cents : null;
          const volSource = p2?.volatility_source || 'PARQUET_ATR_FALLBACK';
          const isKalshiLive = volSource === 'KALSHI_LIVE_LADDER';
          const liveMoveUsd =
            typeof p2?.live_implied_move_usd === 'number'
              ? p2.live_implied_move_usd
              : p2?.atr_14d ?? 38.0;
          const lockCents = p2?.p0_anti_chase_lock_cents ?? 68;
          const unlockCents = p2?.p0_anti_chase_unlock_cents ?? 63;
          const giftMinC = p2?.p0_gift_boost_min_cents ?? 18;
          const giftMaxC = p2?.p0_gift_boost_max_cents ?? 38;
          const favMove = p2?.favorable_move_atr ?? null;
          const maxAtr = p2?.anti_chase_max_atr ?? configDraft.anti_chase_max_atr ?? 0.6;
          const giftAtr = p2?.gift_boost_atr ?? configDraft.gift_boost_atr ?? 0.25;

          const antiChaseActive =
            Boolean(p2?.anti_chase_active) ||
            (isKalshiLive && p0Cents !== null
              ? p0Cents > lockCents
              : favMove !== null && favMove > maxAtr);
          const isGiftDiscount =
            isKalshiLive && p0Cents !== null
              ? p0Cents >= giftMinC && p0Cents <= giftMaxC
              : favMove !== null && favMove <= -giftAtr;
          const isShockBelow18 = isKalshiLive && p0Cents !== null && p0Cents < giftMinC;

          // Card 2 badge color: emerald discount 18..38¢, sky normal 38..68¢, amber lock > 68¢ (rose if < 18¢ shock)
          const p0BadgeCls =
            p0Cents === null
              ? 'bg-slate-100 text-slate-700 border-slate-300'
              : p0Cents > lockCents || antiChaseActive
              ? 'bg-amber-100 text-amber-950 border-amber-400'
              : isGiftDiscount
              ? 'bg-emerald-100 text-emerald-950 border-emerald-400'
              : isShockBelow18
              ? 'bg-rose-100 text-rose-950 border-rose-400'
              : 'bg-sky-100 text-sky-950 border-sky-400';

          const p0ZoneLabel =
            p0Cents === null
              ? 'در انتظار درونیابی تابلو...'
              : p0Cents > lockCents || antiChaseActive
              ? `🔒 کهربایی قفل (> ${lockCents}¢ · منتظر ≤ ${unlockCents}¢)`
              : isGiftDiscount
              ? `🎁 سبز تخفیف (${giftMinC}..${giftMaxC}¢ ➔ ورود ۱۰۰٪ Gift Boost)`
              : isShockBelow18
              ? `⚠️ شوک خبری (< ${giftMinC}¢ · عدم بوست)`
              : `📘 آبی نرمال (${giftMaxC}..${lockCents}¢ · ورود پله‌ای ۶۰/۴۰)`;

          return (
            <div
              data-testid="autopilot-phase2-telemetry-strip"
              className="rounded-xl border border-amber-300 bg-gradient-to-l from-amber-50/90 via-white to-sky-50/60 p-3 grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-2.5 text-xs"
            >
              {/* Card 1: Daily Anchor P0 + anchor_ticker */}
              <div className="rounded-lg border border-amber-200 bg-white px-3 py-2 flex flex-col justify-between gap-1">
                <div className="flex items-center justify-between text-[10px] font-extrabold text-amber-950">
                  <span>⚓ لنگر روزانه P₀</span>
                  <span className="font-mono text-slate-500 ltr-num">
                    {p2?.target_date || statusData?.today_et_date || '—'}
                  </span>
                </div>
                <div dir="ltr" className="flex items-baseline justify-between font-mono ltr-num">
                  <span
                    data-testid="phase2-anchor-p0"
                    className="text-sm font-extrabold text-slate-950"
                  >
                    {p2?.anchor_price_p0 ? `$${formatPrice(p2.anchor_price_p0)}` : 'در انتظار ۱۸:۰۵ ET'}
                  </span>
                  <span className="text-[10px] font-bold text-sky-800">
                    {p2?.spot_price_now ? `Spot: $${formatPrice(p2.spot_price_now)}` : ''}
                  </span>
                </div>
                <div
                  dir="ltr"
                  data-testid="phase2-anchor-ticker"
                  className="text-[10px] font-mono font-bold text-indigo-900 ltr-num truncate"
                  title={p2?.anchor_ticker || p2?.anchor_source || ''}
                >
                  {p2?.anchor_ticker
                    ? `Ticker: ${p2.anchor_ticker}`
                    : p2?.anchor_source
                    ? `Source: ${p2.anchor_source}`
                    : 'فایل: /app/data/daily_anchors.json'}
                </div>
              </div>

              {/* Card 2: Live Anchor Implied Probability (P0 Implied ¢) */}
              <div className="rounded-lg border border-sky-200 bg-white px-3 py-2 flex flex-col justify-between gap-1">
                <div className="flex items-center justify-between text-[10px] font-extrabold text-sky-950">
                  <span>🎯 احتمال زنده لنگر (P₀ Implied ¢)</span>
                  {p2?.predicted_dir && (
                    <span
                      className={`rounded px-1.5 py-0.2 font-mono text-[10px] font-extrabold ${
                        p2.predicted_dir === 'UP'
                          ? 'bg-emerald-100 text-emerald-900'
                          : 'bg-rose-100 text-rose-900'
                      }`}
                    >
                      {p2.predicted_dir}
                    </span>
                  )}
                </div>
                <div dir="ltr" className="flex items-baseline justify-between font-mono ltr-num">
                  <span
                    data-testid="phase2-p0-implied-cents"
                    className={`rounded px-2 py-0.5 text-sm font-extrabold border ${p0BadgeCls}`}
                  >
                    {p0Cents !== null ? `${p0Cents.toFixed(1)}¢` : '— ¢'}
                  </span>
                  <span className="text-[10px] font-bold text-slate-500">
                    Ref: 50.0¢ @ P₀
                  </span>
                </div>
                <div className="text-[10px] text-slate-700 font-semibold truncate">
                  {p0ZoneLabel}
                </div>
              </div>

              {/* Card 3: Live Ladder Implied Move ($) + Source Badge (KALSHI LIVE / ATR Fallback) */}
              <div className="rounded-lg border border-indigo-200 bg-white px-3 py-2 flex flex-col justify-between gap-1">
                <div className="flex items-center justify-between gap-1 text-[10px] font-extrabold text-indigo-950">
                  <span className="truncate">📐 دامنه نوسان ضمنی تابلو (Live Implied Move $)</span>
                  <span
                    data-testid="phase2-volatility-source"
                    className={`shrink-0 rounded px-1.5 py-0.2 font-mono text-[9px] font-extrabold border ltr-num ${
                      isKalshiLive
                        ? 'bg-emerald-100 text-emerald-950 border-emerald-400'
                        : 'bg-amber-100 text-amber-950 border-amber-300'
                    }`}
                  >
                    {isKalshiLive ? 'KALSHI LIVE' : 'ATR Fallback'}
                  </span>
                </div>
                <div dir="ltr" className="flex items-baseline justify-between font-mono ltr-num">
                  <span
                    data-testid="phase2-live-implied-move"
                    className="text-sm font-extrabold text-slate-950"
                  >
                    ±${liveMoveUsd.toFixed(2)}
                  </span>
                  <span className="text-[10px] font-bold text-slate-600">
                    ATR₁₄: ${(p2?.atr_14d ?? 38.0).toFixed(2)}
                  </span>
                </div>
                <div className="text-[10px] text-slate-600 font-semibold truncate">
                  {isKalshiLive
                    ? `نردبان زنده کالشی (${toPersianDigits(p2?.liquid_strikes_count ?? 2)} استرایک نقد · |K₂₅−K₇₅|×1.15)`
                    : 'پشتیبان Tier-3 از ۱۴ روز تسویه‌شده Parquet'}
                </div>
              </div>

              {/* Card 4: Leg 1 ATM (~50¢) & Leg 2 Pullback Limit Live Status + Native Anti-Chase Guard */}
              <div
                data-testid="phase2-antichase-card"
                className={`rounded-lg border px-3 py-2 flex flex-col justify-between gap-1 ${
                  antiChaseActive
                    ? 'border-amber-400 bg-amber-50/95 text-amber-950'
                    : 'border-emerald-300 bg-emerald-50/60 text-slate-950'
                }`}
              >
                <div className="flex items-center justify-between gap-1 text-[10px] font-extrabold">
                  <span>🛡️ وضعیت پله ۱ / پله ۲ و ضدتعقیب</span>
                  <span
                    dir="ltr"
                    data-testid="phase2-tranche-stage"
                    className="rounded bg-white/90 border border-slate-300 text-slate-900 px-1.5 py-0.2 font-mono text-[9px] ltr-num"
                  >
                    {p2?.tranche_stage || 'NO_POSITION'}
                  </span>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] font-mono ltr-num">
                  <span className="rounded border border-teal-300 bg-teal-50 px-1.5 py-0.5 font-extrabold text-teal-950 truncate">
                    {p2?.tranche1_label || 'پله ۱ · ATM (~50¢)'}:{' '}
                    {p2?.leg1_status_label || p2?.tranche1_status || 'WAITING'}
                    {p2 && p2.tranche1_cost_usd > 0 ? ` ($${p2.tranche1_cost_usd.toFixed(0)})` : ''}
                  </span>
                  <span
                    data-testid="phase2-leg2-live-status"
                    className={`rounded border px-1.5 py-0.5 font-extrabold truncate ${
                      String(p2?.leg2_order_status || '').toUpperCase() === 'RESTING'
                        ? 'border-amber-400 bg-amber-100 text-amber-950'
                        : String(p2?.leg2_order_status || '').toUpperCase() === 'CANCELED'
                        ? 'border-slate-300 bg-slate-200 text-slate-700'
                        : String(p2?.leg2_order_status || '').toUpperCase() === 'FILLED' ||
                          String(p2?.leg2_order_status || '').toUpperCase() === 'PARTIAL_CANCELED_1130'
                        ? 'border-emerald-400 bg-emerald-100 text-emerald-950'
                        : 'border-slate-200 bg-white text-slate-900'
                    }`}
                  >
                    {p2?.leg2_status_label ||
                      `${p2?.tranche2_label || 'پله ۲ · لیمیت پولبک'}: ${
                        p2?.tranche2_status || 'WAITING'
                      }`}
                  </span>
                </div>
                <div
                  dir="ltr"
                  className={`text-[10px] font-mono font-extrabold ltr-num flex items-center justify-between ${
                    antiChaseActive ? 'text-amber-950' : 'text-emerald-900'
                  }`}
                >
                  <span>
                    {antiChaseActive ? '⛔ LOCKED (Anti-Chase)' : '✅ Anti-Chase Ready'}
                  </span>
                  <span>
                    Lock &gt; {lockCents}¢ | Unlock ≤ {unlockCents}¢
                  </span>
                </div>
              </div>
            </div>
          );
        })()}

        {/* Settings Form Grid */}
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3 text-xs">
          {/* Col 1: Master Switch + Mode + Horizons */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="font-extrabold text-slate-900">۱. روشن / خاموش و حالت اجرا</span>
              <button
                type="button"
                role="switch"
                aria-checked={configDraft.enabled}
                data-testid="autopilot-enabled-toggle"
                onClick={() =>
                  setConfigDraft((prev) => ({ ...prev, enabled: !prev.enabled }))
                }
                className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                  configDraft.enabled ? 'bg-emerald-600' : 'bg-slate-300'
                }`}
              >
                <span
                  className={`inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform ${
                    configDraft.enabled ? '-translate-x-5' : '-translate-x-0.5'
                  }`}
                />
              </button>
            </div>

            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                data-testid="autopilot-mode-dryrun"
                onClick={() =>
                  setConfigDraft((prev) => ({ ...prev, execution_mode: 'DRY_RUN' }))
                }
                className={`px-2 py-1.5 rounded-lg border text-[11px] font-extrabold inline-flex items-center justify-center gap-1 transition ${
                  configDraft.execution_mode === 'DRY_RUN'
                    ? 'bg-emerald-600 text-white border-emerald-700 shadow-2xs'
                    : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
                }`}
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                <span>DRY-RUN (کاغذی امن)</span>
              </button>

              <button
                type="button"
                data-testid="autopilot-mode-live"
                onClick={() =>
                  setConfigDraft((prev) => ({ ...prev, execution_mode: 'LIVE' }))
                }
                className={`px-2 py-1.5 rounded-lg border text-[11px] font-extrabold inline-flex items-center justify-center gap-1 transition ${
                  configDraft.execution_mode === 'LIVE'
                    ? 'bg-rose-600 text-white border-rose-700 shadow-2xs'
                    : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
                }`}
              >
                <Zap className="h-3.5 w-3.5" />
                <span>LIVE (واقعی)</span>
              </button>
            </div>

            {configDraft.execution_mode === 'LIVE' && !statusData?.kalshi_connected && (
              <div className="rounded-md bg-rose-50 border border-rose-300 px-2 py-1 text-[10px] font-bold text-rose-800">
                ⚠️ کلید Kalshi API هنوز متصل نیست؛ ابتدا کلید حساب را در پنل کالشی ثبت کنید.
              </div>
            )}

            <div className="pt-1 border-t border-slate-200 flex flex-col gap-1.5">
              <span className="text-[11px] font-bold text-slate-700">افق‌های فعال شکار:</span>
              <div className="flex flex-wrap items-center gap-3">
                <label className="inline-flex items-center gap-1.5 font-bold text-slate-800 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={configDraft.daily_enabled}
                    onChange={(e) =>
                      setConfigDraft((prev) => ({ ...prev, daily_enabled: e.target.checked }))
                    }
                    data-testid="autopilot-daily-checkbox"
                    className="accent-sky-700 h-3.5 w-3.5"
                  />
                  <span>روزانه (KXGOLDD)</span>
                </label>

                <label className="inline-flex items-center gap-1.5 font-bold text-slate-800 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={configDraft.weekly_enabled}
                    onChange={(e) =>
                      setConfigDraft((prev) => ({ ...prev, weekly_enabled: e.target.checked }))
                    }
                    data-testid="autopilot-weekly-checkbox"
                    className="accent-indigo-700 h-3.5 w-3.5"
                  />
                  <span>هفتگی (KXGOLDW)</span>
                </label>
              </div>
            </div>
          </div>

          {/* Col 2: Reference Formula Selectors */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3 space-y-2.5">
            <div className="font-extrabold text-slate-900">۲. فرمول مرجع تصمیم‌گیری (بدون نشت داده)</div>

            <div className="space-y-1">
              <label className="block text-[11px] font-bold text-slate-700">
                فرمول افق روزانه (DAILY ↔ KXGOLDD):
              </label>
              <select
                value={configDraft.daily_chain_id}
                onChange={(e) =>
                  setConfigDraft((prev) => ({ ...prev, daily_chain_id: e.target.value }))
                }
                data-testid="autopilot-daily-chain-select"
                className="h-8 w-full rounded-lg border border-slate-300 bg-white px-2 text-[11px] font-bold text-slate-900 focus:outline-none focus:ring-1 focus:ring-sky-600"
              >
                {renderChainOptions(dailyChains, false)}
              </select>
            </div>

            <div className="space-y-1">
              <label className="block text-[11px] font-bold text-slate-700">
                فرمول افق هفتگی (WEEKLY ↔ KXGOLDW):
              </label>
              <select
                value={configDraft.weekly_chain_id}
                onChange={(e) =>
                  setConfigDraft((prev) => ({ ...prev, weekly_chain_id: e.target.value }))
                }
                data-testid="autopilot-weekly-chain-select"
                className="h-8 w-full rounded-lg border border-slate-300 bg-white px-2 text-[11px] font-bold text-slate-900 focus:outline-none focus:ring-1 focus:ring-indigo-600"
              >
                {renderChainOptions(weeklyChains, true)}
              </select>
            </div>
          </div>

          {/* Col 3: Entry Window (ET) & Minimum Consensus */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3 space-y-2.5">
            <div className="font-extrabold text-slate-900">۳. پنجره زمانی ورود (ET) و گیت توافق</div>

            <div className="grid grid-cols-3 gap-1.5">
              <div>
                <label className="block text-[10px] font-bold text-slate-600 mb-0.5">
                  شروع (ET)
                </label>
                <input
                  dir="ltr"
                  type="text"
                  value={configDraft.entry_window_start_et}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      entry_window_start_et: e.target.value,
                    }))
                  }
                  placeholder="20:00"
                  data-testid="autopilot-window-start-input"
                  className="h-8 w-full rounded-lg border border-slate-300 bg-white px-2 font-mono text-xs font-extrabold text-center ltr-num"
                />
              </div>

              <div>
                <label className="block text-[10px] font-bold text-slate-600 mb-0.5">
                  پایان (ET)
                </label>
                <input
                  dir="ltr"
                  type="text"
                  value={configDraft.entry_window_cutoff_et}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      entry_window_cutoff_et: e.target.value,
                    }))
                  }
                  placeholder="15:45"
                  data-testid="autopilot-window-cutoff-input"
                  className="h-8 w-full rounded-lg border border-slate-300 bg-white px-2 font-mono text-xs font-extrabold text-center ltr-num"
                />
              </div>

              <div>
                <label className="block text-[10px] font-bold text-slate-600 mb-0.5">
                  تیک (ثانیه)
                </label>
                <input
                  dir="ltr"
                  type="number"
                  min={5}
                  max={3600}
                  step="1"
                  value={configDraft.poll_interval_sec}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      poll_interval_sec: Math.max(5, Number(e.target.value) || 60),
                    }))
                  }
                  className="h-8 w-full rounded-lg border border-slate-300 bg-white px-2 font-mono text-xs font-extrabold text-center ltr-num"
                />
              </div>
            </div>

            {(() => {
              const parseMins = (s: string): number | null => {
                const m = /^([01]\d|2[0-3]):([0-5]\d)$/.exec((s || '').trim());
                return m ? Number(m[1]) * 60 + Number(m[2]) : null;
              };
              const sMins = parseMins(configDraft.entry_window_start_et);
              const cMins = parseMins(configDraft.entry_window_cutoff_et);
              if (sMins !== null && cMins !== null && sMins > cMins) {
                if (sMins >= 18 * 60) {
                  return (
                    <div
                      data-testid="autopilot-overnight-window-hint"
                      className="rounded-md bg-indigo-50 border border-indigo-200 px-2 py-1 text-[10px] font-bold text-indigo-900"
                    >
                      🌙 پنجره شبِ قبل (T-1 → T): از{' '}
                      <span className="font-mono ltr-num">{configDraft.entry_window_start_et}</span> عصر روز قبل تا{' '}
                      <span className="font-mono ltr-num">{configDraft.entry_window_cutoff_et}</span> روز هدف (ET)
                    </div>
                  );
                }
                return (
                  <div className="rounded-md bg-rose-50 border border-rose-300 px-2 py-1 text-[10px] font-bold text-rose-800">
                    ⚠️ برای پنجره شبِ قبل (T-1 → T)، ساعت شروع باید از ۱۸:۰۰ ET به بعد باشد.
                  </div>
                );
              }
              return null;
            })()}

            <div className="space-y-1">
              <label className="block text-[11px] font-bold text-slate-700">
                حداقل قدرت توافق مجاز برای شلیک سفارش:
              </label>
              <select
                value={configDraft.min_consensus_level}
                onChange={(e) =>
                  setConfigDraft((prev) => ({
                    ...prev,
                    min_consensus_level: e.target.value as AutoPilotMinConsensus,
                  }))
                }
                data-testid="autopilot-min-consensus-select"
                className="h-8 w-full rounded-lg border border-slate-300 bg-white px-2 text-[11px] font-bold text-slate-900"
              >
                <option value="CAUTIOUS">حداقل ۲ از ۳ یا ۳ از ۵ (CAUTIOUS · پیشنهادی)</option>
                <option value="STRONG">حداقل ۴ از ۵ یا توافق کامل ۳ از ۳ (STRONG)</option>
                <option value="FULL">فقط توافق کامل ۳ از ۳ یا ۵ از ۵ (FULL)</option>
                <option value="ANY">بدون محدودیت توافق (ANY · با ضریب دفاعی)</option>
              </select>
            </div>
          </div>

          {/* Col 4: Min Net Edge, Daily $50 & Weekly $100 Budgets, 2-Tranche & Auto Price Sync Switches */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3 space-y-2.5">
            <div className="font-extrabold text-slate-900">۴. بودجه روزانه/هفتگی، ۲ قسط و محافظ ATR</div>

            <div className="grid grid-cols-3 gap-1.5">
              <div>
                <label className="block text-[10px] font-bold text-slate-600 mb-0.5">
                  Min Edge (¢)
                </label>
                <input
                  dir="ltr"
                  type="number"
                  min={0}
                  max={95}
                  step="0.5"
                  value={configDraft.min_net_edge_cents}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      min_net_edge_cents: Math.max(0, Number(e.target.value) || 0),
                    }))
                  }
                  data-testid="autopilot-min-edge-input"
                  className="h-8 w-full rounded-lg border border-slate-300 bg-white px-2 font-mono text-xs font-extrabold text-center ltr-num"
                />
              </div>

              <div>
                <label className="block text-[10px] font-bold text-sky-900 mb-0.5">
                  روزانه KXGOLDD ($)
                </label>
                <input
                  dir="ltr"
                  type="number"
                  min={1}
                  step="1"
                  value={configDraft.max_budget_usd}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      max_budget_usd: Math.max(1, Number(e.target.value) || 50),
                    }))
                  }
                  data-testid="autopilot-max-budget-input"
                  className="h-8 w-full rounded-lg border border-sky-300 bg-white px-2 font-mono text-xs font-extrabold text-center ltr-num"
                />
              </div>

              <div>
                <label className="block text-[10px] font-bold text-indigo-900 mb-0.5">
                  هفتگی KXGOLDW ($)
                </label>
                <input
                  dir="ltr"
                  type="number"
                  min={1}
                  step="1"
                  value={configDraft.weekly_max_budget_usd ?? 100}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      weekly_max_budget_usd: Math.max(1, Number(e.target.value) || 100),
                    }))
                  }
                  data-testid="autopilot-weekly-max-budget-input"
                  className="h-8 w-full rounded-lg border border-indigo-300 bg-white px-2 font-mono text-xs font-extrabold text-center ltr-num"
                />
              </div>
            </div>

            <div className="grid grid-cols-3 gap-1.5">
              <div>
                <label className="block text-[9px] font-bold text-slate-600 mb-0.5">
                  وزن قسط ۱
                </label>
                <input
                  dir="ltr"
                  type="number"
                  min={0.1}
                  max={0.9}
                  step="0.05"
                  value={configDraft.tranche1_weight ?? 0.6}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      tranche1_weight: Math.min(0.9, Math.max(0.1, Number(e.target.value) || 0.6)),
                    }))
                  }
                  data-testid="autopilot-tranche1-weight-input"
                  className="h-7 w-full rounded-md border border-slate-300 bg-white px-1.5 font-mono text-[11px] font-extrabold text-center ltr-num"
                />
              </div>
              <div>
                <label className="block text-[9px] font-bold text-slate-600 mb-0.5">
                  Anti-Chase ATR
                </label>
                <input
                  dir="ltr"
                  type="number"
                  min={0.1}
                  max={5}
                  step="0.05"
                  value={configDraft.anti_chase_max_atr ?? 0.6}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      anti_chase_max_atr: Math.max(0.1, Number(e.target.value) || 0.6),
                    }))
                  }
                  data-testid="autopilot-antichase-atr-input"
                  className="h-7 w-full rounded-md border border-slate-300 bg-white px-1.5 font-mono text-[11px] font-extrabold text-center ltr-num"
                />
              </div>
              <div>
                <label className="block text-[9px] font-bold text-slate-600 mb-0.5">
                  Gift Boost ATR
                </label>
                <input
                  dir="ltr"
                  type="number"
                  min={0.05}
                  max={3}
                  step="0.05"
                  value={configDraft.gift_boost_atr ?? 0.25}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      gift_boost_atr: Math.max(0.05, Number(e.target.value) || 0.25),
                    }))
                  }
                  data-testid="autopilot-gift-atr-input"
                  className="h-7 w-full rounded-md border border-slate-300 bg-white px-1.5 font-mono text-[11px] font-extrabold text-center ltr-num"
                />
              </div>
            </div>

            <div className="space-y-1 pt-0.5 text-[11px]">
              <label className="flex items-center gap-1.5 font-bold text-amber-950 cursor-pointer">
                <input
                  type="checkbox"
                  checked={configDraft.anchor_two_tranche_enabled ?? true}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      anchor_two_tranche_enabled: e.target.checked,
                    }))
                  }
                  data-testid="autopilot-two-tranche-checkbox"
                  className="accent-amber-600 h-3.5 w-3.5"
                />
                <span>ورود دوپله‌ای لنگرمحور (۶۰٪ شب + ۴۰٪ لندن/COMEX) + قفل Anti-Chase</span>
              </label>

              <label className="flex items-center gap-1.5 font-bold text-slate-800 cursor-pointer">
                <input
                  type="checkbox"
                  checked={configDraft.consensus_sizing_enabled}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      consensus_sizing_enabled: e.target.checked,
                    }))
                  }
                  className="accent-emerald-600 h-3.5 w-3.5"
                />
                <span>ضریب سایز هوشمند توافق (روزانه $50/$25 · هفتگی $100/$50)</span>
              </label>

              <label className="flex items-center gap-1.5 font-bold text-emerald-950 cursor-pointer">
                <input
                  type="checkbox"
                  checked={configDraft.auto_price_sync_enabled ?? true}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      auto_price_sync_enabled: e.target.checked,
                    }))
                  }
                  data-testid="autopilot-auto-price-sync-checkbox"
                  className="accent-emerald-600 h-3.5 w-3.5"
                />
                <span>آپدیت خودکار روزانه قیمت طلا (GC=F · ۱۷:۰۵ / ۱۷:۲۰ / ۱۸:۰۰ NY)</span>
              </label>

              <label className="flex items-center gap-1.5 font-bold text-slate-800 cursor-pointer">
                <input
                  type="checkbox"
                  checked={configDraft.auto_tp_enabled}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      auto_tp_enabled: e.target.checked,
                    }))
                  }
                  className="accent-amber-600 h-3.5 w-3.5"
                />
                <span>ثبت خودکار خروج Free-Roll و سقف محافظ سود (۷۸¢–۹۰¢)</span>
              </label>

              <label className="flex items-center gap-1.5 font-bold text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={configDraft.auto_sync_sheets}
                  onChange={(e) =>
                    setConfigDraft((prev) => ({
                      ...prev,
                      auto_sync_sheets: e.target.checked,
                    }))
                  }
                  className="accent-sky-600 h-3.5 w-3.5"
                />
                <span>همگام‌سازی خودکار روزانه Google Sheet</span>
              </label>
            </div>

            <div className="rounded-lg border border-indigo-200 bg-indigo-50/75 px-2.5 py-1.5 text-[10px] font-bold text-indigo-950 leading-relaxed">
              پله ۱: <span className="font-mono ltr-num">ATM [38¢–64¢]</span> بدون TP · پله ۲:{' '}
              <span className="font-mono ltr-num">Resting Limit [35¢–48¢]</span> · انقضا{' '}
              <span className="font-mono ltr-num">11:30 ET</span>
            </div>
          </div>
        </div>

        {/* Save & Run Now Action Bar + Price Sync Status + Recent Scheduler Events */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 pt-2 border-t border-slate-200">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => handleSaveConfig()}
              disabled={isSavingConfig}
              data-testid="autopilot-save-config-btn"
              className="h-9 px-4 rounded-lg bg-amber-500 hover:bg-amber-600 text-slate-950 text-xs font-extrabold inline-flex items-center gap-1.5 shadow-xs disabled:opacity-50"
            >
              <Save className="h-4 w-4" />
              <span>{isSavingConfig ? 'در حال ذخیره...' : '💾 ذخیره تنظیمات اتوپایلوت'}</span>
            </button>

            <button
              type="button"
              onClick={handleRunNow}
              disabled={isRunningNow}
              data-testid="autopilot-run-now-btn"
              className="h-9 px-4 rounded-lg bg-slate-900 hover:bg-slate-800 text-amber-300 text-xs font-extrabold inline-flex items-center gap-1.5 shadow-xs disabled:opacity-50"
            >
              <Play className="h-4 w-4" />
              <span>{isRunningNow ? 'در حال اجرای بررسی...' : '⚡ اجرای فوری بررسی الان'}</span>
            </button>

            <button
              type="button"
              onClick={handleSyncPrices}
              disabled={isSyncingPrices}
              data-testid="autopilot-sync-prices-btn"
              className="h-9 px-3.5 rounded-lg border border-emerald-400 bg-emerald-50 hover:bg-emerald-100 text-emerald-950 text-xs font-extrabold inline-flex items-center gap-1.5 shadow-2xs disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 text-emerald-700 ${isSyncingPrices ? 'animate-spin' : ''}`} />
              <span>{isSyncingPrices ? 'در حال تسویه...' : '⚡ تسویه قیمت ۱۷:۰۰ NY (GC=F)'}</span>
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-700 font-semibold">
            {statusData?.price_sync && (
              <span
                data-testid="autopilot-price-sync-indicator"
                className="px-2.5 py-1 rounded-md border border-emerald-300 bg-emerald-50 text-emerald-950 font-bold"
              >
                آخرین تسویه قیمت طلا (<span className="font-mono">GC=F 17:00 NY</span>):{' '}
                <span dir="ltr" className="font-mono font-extrabold ltr-num">
                  {statusData.price_sync.last_settled_date || '—'}
                </span>
                {statusData.price_sync.last_settled_close
                  ? ` ($${formatPrice(statusData.price_sync.last_settled_close)})`
                  : ''}
                {statusData.price_sync.last_success_et
                  ? ` · آپدیت: ${statusData.price_sync.last_success_et}`
                  : ''}
              </span>
            )}
            <span>قفل ضدتکرار قطعی (gfp): هر رویداد کالشی حداکثر یک‌بار معامله می‌شود.</span>
          </div>
        </div>

        {statusData?.recent_events && statusData.recent_events.length > 0 && (
          <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 space-y-1 max-h-28 overflow-y-auto text-[11px]">
            <div className="font-extrabold text-slate-700">آخرین رویدادهای زمان‌بند اتوپایلوت:</div>
            {statusData.recent_events.slice(0, 5).map((ev, idx) => (
              <div key={`${ev.timestamp_utc}-${idx}`} className="flex items-start gap-2 text-slate-700">
                <span dir="ltr" className="font-mono text-[10px] text-slate-500 shrink-0 ltr-num">
                  [{ev.timestamp_et}]
                </span>
                <span
                  className={
                    ev.level === 'ERROR'
                      ? 'text-rose-700 font-bold'
                      : ev.level === 'SUCCESS'
                      ? 'text-emerald-800 font-bold'
                      : ev.level === 'WARN'
                      ? 'text-amber-800 font-semibold'
                      : 'text-slate-700'
                  }
                >
                  {ev.message}
                </span>
              </div>
            ))}
          </div>
        )}
      </CollapsibleBox>

      {/* =====================================================================
          BOX 2: 4 DAILY REPORT PERFORMANCE KPI CARDS
         ===================================================================== */}
      <CollapsibleBox
        storageKey="daily_report_kpi_cards"
        testId="daily-report-kpi-box"
        defaultExpanded={true}
        className="rounded-xl border border-slate-200 bg-white shadow-xs overflow-hidden"
        headerClassName="px-3.5 py-2.5 bg-slate-50 hover:bg-slate-100/80 transition-colors"
        bodyClassName="p-3.5 border-t border-slate-200"
        icon={<Activity className="h-4 w-4 text-sky-700" />}
        title="📊 کارت‌های خلاصه عملکرد گزارش روزانه پوزیشن‌ها"
        summaryPills={
          <>
            <span className="rounded bg-sky-100 text-sky-900 border border-sky-300 px-2 py-0.5 text-[10px] font-extrabold">
              باز: <span className="font-mono ltr-num">{kpi.open_count}</span>
            </span>
            <span className="rounded bg-emerald-100 text-emerald-900 border border-emerald-300 px-2 py-0.5 text-[10px] font-extrabold">
              Win Rate: <span className="font-mono ltr-num">{kpi.win_rate_pct.toFixed(1)}%</span>
            </span>
            <span
              className={`rounded border px-2 py-0.5 font-mono text-[10px] font-extrabold ltr-num ${
                kpi.realized_pnl_usd >= 0
                  ? 'bg-emerald-50 text-emerald-900 border-emerald-300'
                  : 'bg-rose-50 text-rose-900 border-rose-300'
              }`}
            >
              Realized: {formatSignedUsd(kpi.realized_pnl_usd)}
            </span>
          </>
        }
      >
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 text-xs">
          {/* KPI 1: Position Lifecycle Counts */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3 flex flex-col justify-between gap-2">
            <div className="text-[11px] font-extrabold text-slate-700">
              ۱. وضعیت پوزیشن‌ها و چرخه‌ها
            </div>
            <div className="flex items-baseline justify-between">
              <span className="text-2xl font-extrabold font-mono text-slate-950 ltr-num">
                {kpi.total_reports}
              </span>
              <span className="text-[11px] font-bold text-sky-800">
                باز فعلی: <b className="font-mono ltr-num">{kpi.open_count}</b>
              </span>
            </div>
            <div className="pt-1.5 border-t border-slate-200/80 flex flex-wrap items-center justify-between gap-1 text-[10px] font-bold text-slate-600">
              <span className="text-emerald-800">Auto-TP: {kpi.tp_hit_count}</span>
              <span>|</span>
              <span className="text-slate-800">تسویه ۱۷:۰۰: {kpi.settled_count}</span>
              <span>|</span>
              <span className="text-amber-800">ردشده: {kpi.skipped_count}</span>
            </div>
          </div>

          {/* KPI 2: Realized Win Rate */}
          <div className="rounded-xl border border-emerald-200 bg-emerald-50/40 p-3 flex flex-col justify-between gap-2">
            <div className="text-[11px] font-extrabold text-emerald-950">
              ۲. درصد برد واقعی پوزیشن‌های بسته‌شده
            </div>
            <div dir="ltr" className="flex items-baseline justify-between">
              <span className="text-2xl font-extrabold font-mono text-emerald-900 ltr-num">
                {kpi.win_rate_pct.toFixed(1)}%
              </span>
              <span className="font-mono text-xs font-extrabold text-slate-800 ltr-num">
                {kpi.win_count}W / {kpi.loss_count}L
              </span>
            </div>
            <div className="pt-1.5 border-t border-emerald-200/70 flex items-center justify-between text-[10px] text-emerald-900 font-semibold">
              <span>کل بسته‌شده: {kpi.closed_count} پوزیشن</span>
              <span>اجراشده کل: {kpi.executed_positions_count}</span>
            </div>
          </div>

          {/* KPI 3: Open Exposure & Unrealized PnL */}
          <div className="rounded-xl border border-sky-200 bg-sky-50/45 p-3 flex flex-col justify-between gap-2">
            <div className="text-[11px] font-extrabold text-sky-950">
              ۳. سرمایه درگیر و سود/زیان شناور لحظه‌ای
            </div>
            <div dir="ltr" className="flex items-baseline justify-between">
              <span className="text-xl font-extrabold font-mono text-slate-950 ltr-num">
                ${kpi.open_exposure_usd.toFixed(2)}
              </span>
              <span
                className={`font-mono text-sm font-extrabold ltr-num ${
                  kpi.unrealized_pnl_usd >= 0 ? 'text-emerald-700' : 'text-rose-700'
                }`}
              >
                {formatSignedUsd(kpi.unrealized_pnl_usd)}
              </span>
            </div>
            <div className="pt-1.5 border-t border-sky-200/70 flex items-center justify-between text-[10px] text-sky-900 font-semibold">
              <span>سرمایه کل واردشده:</span>
              <span dir="ltr" className="font-mono font-bold ltr-num">
                ${kpi.total_invested_usd.toFixed(2)}
              </span>
            </div>
          </div>

          {/* KPI 4: Net Realized PnL & Total Kalshi Fees */}
          <div
            className={`rounded-xl border p-3 flex flex-col justify-between gap-2 ${
              kpi.realized_pnl_usd >= 0
                ? 'border-amber-300 bg-amber-50/50'
                : 'border-rose-200 bg-rose-50/50'
            }`}
          >
            <div className="text-[11px] font-extrabold text-slate-900">
              ۴. سود/زیان خالص تحقق‌یافته (Realized PnL)
            </div>
            <div dir="ltr" className="flex items-baseline justify-between">
              <span
                className={`text-2xl font-extrabold font-mono ltr-num ${
                  kpi.realized_pnl_usd >= 0 ? 'text-emerald-800' : 'text-rose-700'
                }`}
              >
                {formatSignedUsd(kpi.realized_pnl_usd)}
              </span>
              <span className="font-mono text-xs font-bold text-slate-700 ltr-num">
                Net: {formatSignedUsd(kpi.net_total_pnl_usd)}
              </span>
            </div>
            <div className="pt-1.5 border-t border-slate-200/80 flex items-center justify-between text-[10px] text-slate-700 font-semibold">
              <span>کل کارمزدهای کالشی:</span>
              <span dir="ltr" className="font-mono font-bold ltr-num">
                ${kpi.total_fees_usd.toFixed(2)}
              </span>
            </div>
          </div>
        </div>
      </CollapsibleBox>

      {/* =====================================================================
          BOX 3: FULL DAILY POSITION REPORT JOURNAL & INLINE ANATOMY DRAWER
         ===================================================================== */}
      <CollapsibleBox
        storageKey="daily_report_journal_table"
        testId="daily-report-table-box"
        defaultExpanded={true}
        className="rounded-xl border border-slate-200 bg-white shadow-xs overflow-hidden"
        headerClassName="px-3.5 py-2.5 bg-slate-50 hover:bg-slate-100/80 transition-colors"
        bodyClassName="p-0 border-t border-slate-200"
        icon={<FileSpreadsheet className="h-4 w-4 text-amber-700" />}
        title="📋 دفتر گزارش کامل روزانه پوزیشن‌ها و اسنپ‌شات سیگنال‌ها"
        summaryPills={
          <>
            <span
              data-testid="daily-report-table-strategy4-badge"
              className="rounded border border-indigo-300 bg-indigo-50 text-indigo-950 px-2 py-0.5 text-[10px] font-extrabold"
            >
              {statusData?.strategy_badge_fa || DUAL_PULLBACK_BADGE_FA}
            </span>
            <span className="rounded bg-slate-200 text-slate-900 px-2 py-0.5 font-mono text-[10px] font-extrabold ltr-num">
              {reports.length} گزارش
            </span>
          </>
        }
        headerRight={
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={handleReconcile}
              disabled={isReconciling}
              data-testid="daily-report-reconcile-btn"
              className="h-7 px-2.5 rounded-lg border border-sky-300 bg-sky-50 hover:bg-sky-100 text-sky-950 text-[11px] font-extrabold inline-flex items-center gap-1 disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${isReconciling ? 'animate-spin' : ''}`} />
              <span>↻ همگام‌سازی تسویه و قیمت لحظه‌ای</span>
            </button>

            <button
              type="button"
              onClick={handleDownloadXlsx}
              disabled={isExporting}
              data-testid="daily-report-export-xlsx-btn"
              className="h-7 px-2.5 rounded-lg border border-emerald-400 bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-extrabold inline-flex items-center gap-1 shadow-2xs disabled:opacity-50"
            >
              <Download className="h-3 w-3" />
              <span>📥 دانلود اکسل گزارش روزانه (.xlsx)</span>
            </button>
          </div>
        }
      >
        {/* Filter Bar */}
        <div className="p-3 bg-slate-50/90 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <div className="flex flex-wrap items-center gap-2">
            {/* Timeframe Filter */}
            <select
              value={filterTimeframe}
              onChange={(e) => setFilterTimeframe(e.target.value)}
              data-testid="daily-report-filter-timeframe"
              className="h-7 rounded-md border border-slate-300 bg-white px-2 font-bold text-slate-800"
            >
              <option value="all">افق: همه (روزانه + هفتگی)</option>
              <option value="daily">فقط روزانه (KXGOLDD)</option>
              <option value="weekly">فقط هفتگی (KXGOLDW)</option>
            </select>

            {/* Mode Filter */}
            <select
              value={filterMode}
              onChange={(e) => setFilterMode(e.target.value)}
              data-testid="daily-report-filter-mode"
              className="h-7 rounded-md border border-slate-300 bg-white px-2 font-bold text-slate-800"
            >
              <option value="all">حالت: همه (DRY-RUN + LIVE)</option>
              <option value="DRY_RUN">فقط DRY-RUN (کاغذی)</option>
              <option value="LIVE">فقط LIVE (واقعی)</option>
            </select>

            {/* Status Filter */}
            <select
              value={filterStatus}
              onChange={(e) => setFilterStatus(e.target.value)}
              data-testid="daily-report-filter-status"
              className="h-7 rounded-md border border-slate-300 bg-white px-2 font-bold text-slate-800"
            >
              <option value="all">وضعیت: همه رکوردها</option>
              <option value="open">فقط پوزیشن‌های باز / در رصد</option>
              <option value="settled">فقط بسته‌شده (Auto-TP / تسویه ۱۷:۰۰)</option>
              <option value="skipped">فقط ردشده توسط گیت ایمنی</option>
            </select>

            {/* Source Filter */}
            <select
              value={filterSource}
              onChange={(e) => setFilterSource(e.target.value)}
              data-testid="daily-report-filter-source"
              className="h-7 rounded-md border border-slate-300 bg-white px-2 font-bold text-slate-800"
            >
              <option value="all">منبع: همه (اتوپایلوت + دستی)</option>
              <option value="AUTOPILOT">🤖 فقط ربات اتوپایلوت</option>
              <option value="MANUAL">👆 فقط ثبت دستی کاربر</option>
            </select>
          </div>

          <div className="text-slate-500 font-semibold">
            برای مشاهده کالبدشکافی کامل اعضا، سطوح TP1..TP3 و ریز پایه‌های سفارش روی هر ردیف کلیک کنید.
          </div>
        </div>

        {/* Main Position Reports Table */}
        {reports.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500 space-y-2">
            <div className="font-extrabold text-slate-700">
              {isLoadingReports
                ? 'در حال بارگذاری گزارش‌های روزانه...'
                : 'هنوز هیچ گزارشی با فیلتر فعلی ثبت نشده است.'}
            </div>
            <div>
              می‌توانید از باکس بالا روی دکمه <b>«⚡ اجرای فوری بررسی الان»</b> کلیک کنید یا از پنل کالشی یک سفارش Dry-Run ثبت نمایید.
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-right border-collapse" dir="rtl">
              <thead className="bg-slate-100 border-b border-slate-200 text-slate-700 text-[11px] font-extrabold">
                <tr>
                  <th className="px-2.5 py-2">تاریخ هدف و افق</th>
                  <th className="px-2 py-2">ساعت ثبت (ET) و منبع</th>
                  <th className="px-2.5 py-2">فرمول و توافق اعضا</th>
                  <th className="px-2.5 py-2 text-center">سیگنال و تارگت میانه TP2 (روی P₀ ورود)</th>
                  <th className="px-2 py-2 text-center">ضریب سایز و هیبرید</th>
                  <th className="px-2.5 py-2">استرایک‌ها، EV/$ و قراردادها</th>
                  <th className="px-2 py-2 text-center">هزینه کل، Free-Roll و Runner</th>
                  <th className="px-2.5 py-2 text-center">وضعیت / نحوه خروج</th>
                  <th className="px-2.5 py-2 text-center">سود و زیان خالص ($ و ROI %)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {reports.map((rep) => {
                  const isExp = expandedReportId === rep.report_id;
                  const isUp = rep.predicted_dir === 'UP';
                  const cs = rep.consensus_sizing;
                  const splitFa = toPersianDigits(cs?.barbell_split_label || '60/40');
                  const isDualV1 =
                    rep.strategy_id === 'DUAL_ATM_PULLBACK_V1' ||
                    rep.tranche_code === 'DUAL_V1' ||
                    rep.legs.some((l) => l.role === 'atm_50' || l.role === 'pullback_limit');
                  const effMult = cs?.effective_multiplier ?? 1.0;
                  const isClosed =
                    rep.status === 'TP_HIT' ||
                    rep.status === 'SETTLED_WIN' ||
                    rep.status === 'SETTLED_LOSS';
                  const isSkipped =
                    rep.status === 'SKIPPED_LOW_CONSENSUS' ||
                    rep.status === 'SKIPPED_NO_EDGE' ||
                    rep.status === 'SKIPPED_ANTI_CHASE' ||
                    rep.status === 'T2_SKIPPED_ANTI_CHASE' ||
                    rep.status === 'WAITING_FOR_EDGE' ||
                    rep.status === 'WAITING_PULLBACK_ANTI_CHASE' ||
                    rep.status === 'WAITING_FOR_WINDOW' ||
                    rep.status === 'MARKET_DATA_UNAVAILABLE';
                  const canDeleteOrReset =
                    rep.execution_mode === 'DRY_RUN' ||
                    rep.status.startsWith('SKIPPED_') ||
                    rep.status.startsWith('T2_SKIPPED_') ||
                    rep.status.startsWith('WAITING_') ||
                    rep.status === 'MARKET_DATA_UNAVAILABLE';
                  const isDeletingThis = deletingReportId === rep.report_id;
                  const displayPnl = isClosed ? rep.realized_pnl_usd : rep.net_pnl_usd;
                  const legMetas = rep.legs.map((lg) => ({
                    lg,
                    meta: resolveLegStrategy4Meta(lg),
                  }));
                  const totalFreeRollContracts = legMetas.reduce(
                    (acc, item) =>
                      acc + (item.meta.isFreeRoll ? item.meta.tpContracts : 0),
                    0
                  );
                  const totalRunnerContracts = legMetas.reduce(
                    (acc, item) => acc + item.meta.runnerContracts,
                    0
                  );
                  const firstFreeRollLeg = legMetas.find(
                    (item) => item.meta.isFreeRoll && item.meta.tpContracts > 0
                  );

                  return (
                    <React.Fragment key={rep.report_id}>
                      <tr
                        data-testid={`daily-report-row-${rep.report_id}`}
                        onClick={() =>
                          setExpandedReportId((prev) =>
                            prev === rep.report_id ? null : rep.report_id
                          )
                        }
                        className={`cursor-pointer transition-colors ${
                          isExp
                            ? 'bg-amber-50/80'
                            : 'bg-white hover:bg-slate-50/90'
                        }`}
                      >
                        {/* 1. Target Date & Timeframe */}
                        <td className="px-2.5 py-2.5 whitespace-nowrap">
                          <div className="flex items-center gap-1.5">
                            {isExp ? (
                              <ChevronUp className="h-3.5 w-3.5 text-amber-700 shrink-0" />
                            ) : (
                              <ChevronDown className="h-3.5 w-3.5 text-slate-400 shrink-0" />
                            )}
                            <div>
                              <div className="flex items-center gap-1.5">
                                <span className="font-mono font-extrabold text-slate-950 ltr-num">
                                  {rep.target_date}
                                </span>
                                <span
                                  className={`rounded px-1.5 py-0.2 text-[10px] font-extrabold ${
                                    rep.timeframe === 'weekly'
                                      ? 'bg-indigo-100 text-indigo-900'
                                      : 'bg-amber-100 text-amber-950'
                                  }`}
                                >
                                  {rep.timeframe === 'weekly' ? 'هفتگی' : 'روزانه'}
                                </span>
                                {rep.tranche_label && (
                                  <span
                                    className={`rounded border px-1.5 py-0.2 font-mono text-[10px] font-extrabold ltr-num ${
                                      rep.tranche_code === 'T2'
                                        ? 'bg-sky-100 text-sky-950 border-sky-300'
                                        : rep.gift_boost_triggered
                                        ? 'bg-indigo-100 text-indigo-950 border-indigo-300'
                                        : 'bg-emerald-50 text-emerald-950 border-emerald-300'
                                    }`}
                                  >
                                    {rep.tranche_label}
                                  </span>
                                )}
                              </div>
                              <div className="font-mono text-[10px] text-sky-800 font-bold ltr-num">
                                {rep.event_ticker}
                              </div>
                            </div>
                          </div>
                        </td>

                        {/* 2. Created ET & Source / Mode */}
                        <td className="px-2 py-2.5 whitespace-nowrap">
                          <div dir="ltr" className="font-mono text-[11px] font-bold text-slate-800 ltr-num">
                            {rep.created_at_et}
                          </div>
                          <div className="flex items-center gap-1 mt-0.5">
                            <span className="rounded bg-slate-100 border border-slate-300 px-1.5 py-0.2 text-[10px] font-bold text-slate-800">
                              {rep.source === 'AUTOPILOT' ? '🤖 اتوپایلوت' : '👆 دستی'}
                            </span>
                            <span
                              className={`rounded px-1.5 py-0.2 font-mono text-[10px] font-extrabold ${
                                rep.execution_mode === 'LIVE'
                                  ? 'bg-rose-600 text-white'
                                  : 'bg-emerald-100 text-emerald-900 border border-emerald-300'
                              }`}
                            >
                              {rep.execution_mode}
                            </span>
                          </div>
                        </td>

                        {/* 3. Formula & Member Consensus */}
                        <td className="px-2.5 py-2.5 max-w-[230px]">
                          <div className="font-extrabold text-slate-900 truncate" title={rep.chain_name}>
                            {rep.chain_name}
                          </div>
                          <div className="flex items-center gap-1.5 text-[10px] text-slate-600 mt-0.5">
                            <span className="rounded bg-slate-100 border border-slate-300 px-1.5 py-0.2 font-bold">
                              توافق: <span className="font-mono ltr-num">{cs?.vote_ratio_label || '—'}</span> ({cs?.tier || 'FULL'})
                            </span>
                            <span className="font-mono ltr-num">N={rep.unique_twins_count}</span>
                          </div>
                        </td>

                        {/* 4. Signal & TP2 Median on Entry P0 + ATR / Move ATR */}
                        <td className="px-2.5 py-2.5 text-center whitespace-nowrap">
                          <div className="inline-flex items-center gap-1.5">
                            <span
                              className={`inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 font-mono text-[10px] font-extrabold ${
                                isUp
                                  ? 'bg-emerald-100 text-emerald-900 border border-emerald-300'
                                  : 'bg-rose-100 text-rose-900 border border-rose-300'
                              }`}
                            >
                              {isUp ? (
                                <TrendingUp className="h-3 w-3" />
                              ) : (
                                <TrendingDown className="h-3 w-3" />
                              )}
                              <span>{rep.predicted_dir}</span>
                            </span>
                            <span dir="ltr" className="font-mono text-[11px] font-bold text-slate-700 ltr-num">
                              P₀:${formatPrice(rep.anchor_price_p0 ?? rep.base_price)}
                            </span>
                          </div>
                          {rep.tp2 && (
                            <div dir="ltr" className="font-mono text-[11px] font-extrabold text-slate-950 ltr-num mt-0.5">
                              TP2 ★ ${formatPrice(rep.tp2.price)} ({formatSignedPct(rep.tp2.pct)})
                            </div>
                          )}
                          {typeof rep.p0_implied_cents === 'number' ? (
                            <div
                              dir="ltr"
                              className={`font-mono text-[10px] font-bold ltr-num mt-0.5 ${
                                rep.anti_chase_triggered || rep.p0_implied_cents > 68
                                  ? 'text-amber-700'
                                  : rep.p0_implied_cents >= 18 && rep.p0_implied_cents <= 38
                                  ? 'text-emerald-700'
                                  : rep.p0_implied_cents < 18
                                  ? 'text-rose-700'
                                  : 'text-sky-800'
                              }`}
                            >
                              P₀ Implied: {rep.p0_implied_cents.toFixed(1)}¢
                              {typeof rep.live_implied_move_usd === 'number'
                                ? ` (Move:±$${rep.live_implied_move_usd.toFixed(0)})`
                                : ''}
                            </div>
                          ) : (
                            typeof rep.favorable_move_atr === 'number' && (
                              <div
                                dir="ltr"
                                className={`font-mono text-[10px] font-bold ltr-num mt-0.5 ${
                                  rep.anti_chase_triggered || rep.favorable_move_atr > 0.6
                                    ? 'text-rose-700'
                                    : rep.favorable_move_atr <= -0.25
                                    ? 'text-indigo-700'
                                    : 'text-slate-600'
                                }`}
                              >
                                Move: {rep.favorable_move_atr >= 0 ? '+' : ''}
                                {rep.favorable_move_atr.toFixed(2)} ATR
                                {rep.atr_14d ? ` (ATR:$${rep.atr_14d.toFixed(0)})` : ''}
                              </div>
                            )
                          )}
                        </td>

                        {/* 5. Consensus Multiplier & Dual-Position / Hybrid Split */}
                        <td className="px-2 py-2.5 text-center whitespace-nowrap">
                          <div className="font-mono text-xs font-extrabold text-slate-900 ltr-num">
                            {effMult.toFixed(2)}x
                          </div>
                          <div className="text-[10px] font-bold text-amber-900">
                            {isDualV1 ? `دو پوزیشنی ${splitFa}` : `هیبرید ${splitFa}`}
                          </div>
                          {rep.legs.length > 0 && (
                            <div className="text-[9px] font-bold text-indigo-800 mt-0.5">
                              {toPersianDigits(rep.legs.length)} پله فعال
                            </div>
                          )}
                        </td>

                        {/* 6. Strikes, EV/$ %, Contracts & Live Leg 2 Status */}
                        <td className="px-2.5 py-2.5 whitespace-nowrap">
                          {legMetas.length > 0 ? (
                            <div className="space-y-0.5">
                              {legMetas.map(({ lg, meta }, legIdx) => (
                                <div
                                  key={`${rep.report_id}-${lg.ticker}-${lg.role}-${legIdx}`}
                                  dir="ltr"
                                  className="font-mono text-[11px] text-slate-900 ltr-num flex items-center gap-1 flex-wrap"
                                >
                                  <span className="text-[9px] font-extrabold text-slate-400">
                                    L{legIdx + 1}
                                  </span>
                                  <span className="font-extrabold">{lg.contracts}×</span>
                                  <span
                                    className={`px-1 rounded text-[9px] font-extrabold ${
                                      lg.side === 'YES'
                                        ? 'bg-emerald-100 text-emerald-900'
                                        : 'bg-rose-100 text-rose-900'
                                    }`}
                                  >
                                    {lg.side}
                                  </span>
                                  <span className="font-semibold">{lg.strike_display}</span>
                                  <span className="text-slate-500">@{lg.entry_price_cents}¢</span>
                                  <span
                                    className={`px-1 rounded text-[9px] font-extrabold ${
                                      meta.evPct >= 15
                                        ? 'bg-teal-50 text-teal-900 border border-teal-200'
                                        : 'bg-slate-100 text-slate-700'
                                    }`}
                                  >
                                    EV/$:{meta.evPct >= 0 ? '+' : ''}
                                    {meta.evPct.toFixed(1)}%
                                  </span>
                                  {meta.pullbackBadge && (
                                    <span
                                      data-testid={`daily-report-leg2-badge-${rep.report_id}`}
                                      className={`px-1.5 py-0.2 rounded border text-[9px] font-extrabold ${meta.pullbackBadge.cls}`}
                                    >
                                      {meta.pullbackBadge.text}
                                    </span>
                                  )}
                                </div>
                              ))}
                            </div>
                          ) : rep.best_candidate_snapshot ? (
                            <div className="text-[10px] text-slate-500">
                              بهترین کاندیدا:{' '}
                              <span dir="ltr" className="font-mono ltr-num">
                                {rep.best_candidate_snapshot.strike_display} (
                                {rep.best_candidate_snapshot.net_edge_cents >= 0 ? '+' : ''}
                                {rep.best_candidate_snapshot.net_edge_cents.toFixed(1)}¢
                                {typeof rep.best_candidate_snapshot.ev_per_dollar_pct ===
                                  'number' &&
                                  ` · EV/$:${
                                    rep.best_candidate_snapshot.ev_per_dollar_pct >= 0
                                      ? '+'
                                      : ''
                                  }${rep.best_candidate_snapshot.ev_per_dollar_pct.toFixed(1)}%`}
                                )
                              </span>
                            </div>
                          ) : (
                            <span className="text-[11px] text-slate-400">بدون سفارش</span>
                          )}
                        </td>

                        {/* 7. Filled Cost, Resting Commitment & No-TP / Free-Roll */}
                        <td className="px-2 py-2.5 text-center whitespace-nowrap font-mono ltr-num">
                          {legMetas.length > 0 ? (
                            <div className="space-y-0.5">
                              <div className="font-extrabold text-slate-950">
                                ${rep.total_cost_usd.toFixed(2)}
                              </div>
                              {(rep.committed_resting_cost_usd ?? 0) > 0 && (
                                <div className="text-[9px] font-extrabold text-amber-950 bg-amber-50 border border-amber-300 rounded px-1.5 py-0.2 inline-block">
                                  Resting: ${rep.committed_resting_cost_usd!.toFixed(2)}
                                </div>
                              )}
                              {totalFreeRollContracts > 0 ? (
                                <div className="text-[10px] font-extrabold text-amber-900 bg-amber-50 border border-amber-200 rounded px-1.5 py-0.2 inline-block">
                                  Free-Roll: {totalFreeRollContracts}×
                                  {firstFreeRollLeg?.lg.auto_tp_cents
                                    ? ` @${firstFreeRollLeg.lg.auto_tp_cents}¢`
                                    : ''}
                                </div>
                              ) : rep.legs.some((l) => l.auto_tp_cents) ? (
                                <div className="text-[10px] text-amber-800 font-bold">
                                  TP:{' '}
                                  {rep.legs
                                    .map((l) => (l.auto_tp_cents ? `${l.auto_tp_cents}¢` : '—'))
                                    .join(' / ')}
                                </div>
                              ) : (
                                <div className="text-[9px] text-teal-900 font-extrabold">
                                  🔒 بدون TP (تسویه ۱۷:۰۰)
                                </div>
                              )}
                              {totalRunnerContracts > 0 && (
                                <div className="text-[10px] font-extrabold text-indigo-900 bg-indigo-50 border border-indigo-200 rounded px-1.5 py-0.2 block">
                                  Runner: {totalRunnerContracts}× → $1.00
                                </div>
                              )}
                            </div>
                          ) : (
                            <span className="text-slate-400">$0.00</span>
                          )}
                        </td>

                        {/* 8. Status / Exit Mode + Unlock / Delete Test Button */}
                        <td className="px-2.5 py-2.5 text-center whitespace-nowrap">
                          <div className="inline-flex flex-col items-center gap-1">
                            <span
                              className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-extrabold ${statusBadgeStyle(
                                rep.status
                              )}`}
                            >
                              <span>{rep.status_label_fa || rep.status}</span>
                            </span>
                            {canDeleteOrReset && (
                              <button
                                type="button"
                                data-testid={`daily-report-delete-btn-${rep.report_id}`}
                                disabled={isDeletingThis}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleDeleteReport(rep);
                                }}
                                title="بازنشانی قفل ضدتکرار و حذف رکورد تست / ردشده"
                                className="px-1.5 py-0.5 rounded border border-amber-300 bg-amber-50 hover:bg-rose-50 hover:border-rose-300 hover:text-rose-800 text-amber-950 text-[10px] font-extrabold inline-flex items-center gap-0.5 transition-colors disabled:opacity-50"
                              >
                                <span>
                                  {isDeletingThis ? 'در حال حذف...' : '🔓 ریست قفل / حذف تست'}
                                </span>
                              </button>
                            )}
                          </div>
                        </td>

                        {/* 9. Net PnL & ROI % */}
                        <td className="px-2.5 py-2.5 text-center whitespace-nowrap font-mono ltr-num">
                          {isSkipped ? (
                            <span className="text-[11px] text-slate-400">—</span>
                          ) : (
                            <>
                              <div
                                className={`font-extrabold text-xs ${
                                  (displayPnl || 0) > 0
                                    ? 'text-emerald-700'
                                    : (displayPnl || 0) < 0
                                    ? 'text-rose-700'
                                    : 'text-slate-700'
                                }`}
                              >
                                {formatSignedUsd(displayPnl)}
                              </div>
                              <div className="text-[10px] text-slate-500">
                                {isClosed ? 'قطعی' : 'شناور'} · {formatSignedPct(rep.roi_pct)}
                              </div>
                            </>
                          )}
                        </td>
                      </tr>

                      {/* INLINE EXPANDABLE FULL POSITION REPORT CARD */}
                      {isExp && (
                        <tr
                          data-testid={`daily-report-inline-detail-${rep.report_id}`}
                          className="bg-amber-50/35"
                        >
                          <td colSpan={9} className="p-4 border-t border-b border-amber-300">
                            <div className="space-y-3.5 text-xs">
                              {/* Detail Header */}
                              <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-amber-200">
                                <div className="flex flex-wrap items-center gap-2">
                                  <Target className="h-4 w-4 text-amber-700" />
                                  <span className="font-extrabold text-slate-950 text-sm">
                                    کالبدشکافی کامل گزارش پوزیشن {rep.target_date} ({rep.event_ticker})
                                  </span>
                                  <span className="rounded bg-white border border-slate-300 px-2 py-0.5 font-mono text-[10px] text-slate-600 ltr-num">
                                    ID: {rep.report_id}
                                  </span>
                                  {rep.settlement_gold_price !== null && (
                                    <span className="rounded bg-slate-900 text-amber-300 px-2 py-0.5 font-mono text-[11px] font-extrabold ltr-num">
                                      تسویه طلا ۱۷:۰۰: ${formatPrice(rep.settlement_gold_price)}
                                    </span>
                                  )}
                                </div>

                                <div className="flex flex-wrap items-center gap-1.5">
                                  {canDeleteOrReset && (
                                    <button
                                      type="button"
                                      data-testid={`daily-report-detail-delete-btn-${rep.report_id}`}
                                      disabled={isDeletingThis}
                                      onClick={() => handleDeleteReport(rep)}
                                      className="px-2.5 py-1 rounded-lg border border-amber-300 bg-amber-50 hover:bg-rose-50 hover:border-rose-300 hover:text-rose-800 text-amber-950 text-[11px] font-extrabold inline-flex items-center gap-1 transition-colors disabled:opacity-50"
                                    >
                                      <span>
                                        {isDeletingThis
                                          ? 'در حال حذف...'
                                          : '🔓 ریست قفل / حذف تست'}
                                      </span>
                                    </button>
                                  )}

                                  {onJumpToTargetDate && (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        onJumpToTargetDate(rep.timeframe, rep.target_date)
                                      }
                                      className="px-2.5 py-1 rounded-lg border border-sky-300 bg-sky-50 hover:bg-sky-100 text-sky-900 text-[11px] font-extrabold inline-flex items-center gap-1"
                                    >
                                      <span>بازکردن این تاریخ در تب اجرای خودکار</span>
                                      <ExternalLink className="h-3 w-3" />
                                    </button>
                                  )}
                                </div>
                              </div>

                              {/* Section A: 4 Empirical Target Levels Snapshot at Entry P0 */}
                              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                                <div className="rounded-lg border border-teal-200 bg-white p-2.5">
                                  <div className="text-[10px] font-extrabold text-teal-900">
                                    TP1 · لنگر امن (P25) روی P₀=${formatPrice(rep.base_price)}
                                  </div>
                                  <div dir="ltr" className="font-mono text-sm font-extrabold text-teal-950 ltr-num mt-0.5">
                                    {rep.tp1
                                      ? `$${formatPrice(rep.tp1.price)} (${formatSignedPct(rep.tp1.pct)})`
                                      : '—'}
                                  </div>
                                </div>

                                <div className="rounded-lg border-2 border-amber-400 bg-white p-2.5">
                                  <div className="text-[10px] font-extrabold text-amber-950">
                                    ★ TP2 · تارگت میانه ۱۷:۰۰ (Median)
                                  </div>
                                  <div dir="ltr" className="font-mono text-sm font-extrabold text-slate-950 ltr-num mt-0.5">
                                    {rep.tp2
                                      ? `$${formatPrice(rep.tp2.price)} (${formatSignedPct(rep.tp2.pct)})`
                                      : '—'}
                                  </div>
                                </div>

                                <div className="rounded-lg border border-indigo-200 bg-white p-2.5">
                                  <div className="text-[10px] font-extrabold text-indigo-900">
                                    TP3 · اسنایپر باربل (P75)
                                  </div>
                                  <div dir="ltr" className="font-mono text-sm font-extrabold text-indigo-950 ltr-num mt-0.5">
                                    {rep.tp3
                                      ? `$${formatPrice(rep.tp3.price)} (${formatSignedPct(rep.tp3.pct)})`
                                      : '—'}
                                  </div>
                                </div>

                                <div className="rounded-lg border border-rose-200 bg-white p-2.5">
                                  <div className="text-[10px] font-extrabold text-rose-900">
                                    مرز خلاف‌جهت (Adverse) · همزاد یکتا N={rep.unique_twins_count}
                                  </div>
                                  <div dir="ltr" className="font-mono text-sm font-extrabold text-rose-950 ltr-num mt-0.5">
                                    {rep.adverse_bound
                                      ? `$${formatPrice(rep.adverse_bound.price)} (${formatSignedPct(
                                          rep.adverse_bound.pct
                                        )})`
                                      : '—'}
                                  </div>
                                </div>
                              </div>

                              {/* Section B: Member Formula Votes Anatomy at Entry */}
                              {rep.member_votes && rep.member_votes.length > 0 && (
                                <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2">
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="font-extrabold text-slate-900">
                                      کالبدشکافی آرای اعضای فرمول در لحظه ورود ({cs?.effective_badge_text || cs?.badge_text}):
                                    </span>
                                    <span dir="ltr" className="font-mono text-[11px] text-slate-600 ltr-num">
                                      Twins: {rep.up_twins} UP / {rep.down_twins} DOWN ({rep.confidence_pct.toFixed(1)}%)
                                    </span>
                                  </div>
                                  <div className="flex flex-wrap items-center gap-2">
                                    {rep.member_votes.map((mv, mIdx) => (
                                      <div
                                        key={`${mv.chain_id}-${mIdx}`}
                                        className={`rounded-lg border px-2.5 py-1.5 text-[11px] flex items-center gap-1.5 ${
                                          mv.is_aligned
                                            ? 'bg-emerald-50/80 border-emerald-300 text-emerald-950'
                                            : 'bg-rose-50/70 border-rose-300 text-rose-950'
                                        }`}
                                      >
                                        <span className="font-extrabold">
                                          {mv.short_label || mv.name}:
                                        </span>
                                        <span className="font-mono font-extrabold ltr-num">
                                          {mv.predicted_dir} {mv.confidence_pct.toFixed(0)}%
                                        </span>
                                        <span className="font-mono text-[10px] text-slate-500 ltr-num">
                                          ({mv.up_count}U/{mv.down_count}D)
                                        </span>
                                        <span className="text-[10px] font-extrabold">
                                          {mv.is_aligned ? '✓ هم‌سو' : '✕ اقلیت'}
                                        </span>
                                      </div>
                                    ))}
                                  </div>
                                </div>
                              )}

                              {/* Section C: Strike Order Legs Breakdown Table */}
                              {rep.legs && rep.legs.length > 0 && (
                                <div className="rounded-lg border border-slate-200 bg-white overflow-hidden">
                                  <div className="px-3 py-2 bg-slate-100 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 font-extrabold text-slate-800">
                                    <span>
                                      جدول ریز پایه‌های سفارش و استرایک‌های کالشی ({rep.legs.length} پله)
                                    </span>
                                    <span className="rounded border border-indigo-300 bg-indigo-50 text-indigo-950 px-2 py-0.5 text-[10px]">
                                      {rep.strategy_badge_fa || DUAL_PULLBACK_BADGE_FA}
                                    </span>
                                  </div>
                                  <div className="overflow-x-auto">
                                    <table className="w-full text-[11px] text-right" dir="rtl">
                                      <thead className="bg-slate-50 border-b border-slate-200 font-bold text-slate-700">
                                        <tr>
                                          <th className="px-2.5 py-1.5">نقش پله و تیکر رسمی کالشی</th>
                                          <th className="px-2 py-1.5 text-center">سمت</th>
                                          <th className="px-2 py-1.5 text-center">تعداد (خام ← تعدیل)</th>
                                          <th className="px-2 py-1.5 text-center">خرید / لیمیت (¢)</th>
                                          <th className="px-2 py-1.5 text-center">Fair Value ¢ (x/N)</th>
                                          <th className="px-2 py-1.5 text-center">Net Edge ¢ و EV/$</th>
                                          <th className="px-2 py-1.5 text-center">کارمزد / هزینه پرشده ($)</th>
                                          <th className="px-2 py-1.5 text-center">وضعیت خروج / انقضای ۱۱:۳۰</th>
                                          <th className="px-2 py-1.5 text-center">نگهداری تا تسویه ۱۷:۰۰</th>
                                          <th className="px-2 py-1.5 text-center">Bid فعلی / خروج</th>
                                          <th className="px-2.5 py-1.5 text-center">وضعیت و PnL پایه</th>
                                        </tr>
                                      </thead>
                                      <tbody className="divide-y divide-slate-100">
                                        {rep.legs.map((lg, lIdx) => {
                                          const legMeta = resolveLegStrategy4Meta(lg);
                                          const legClosed =
                                            lg.leg_status === 'TP_HIT' ||
                                            lg.leg_status === 'SETTLED_WIN' ||
                                            lg.leg_status === 'SETTLED_LOSS';
                                          const legPnl =
                                            lg.leg_status === 'FREEROLL_RUNNER'
                                              ? (lg.realized_pnl_usd || 0) +
                                                (lg.unrealized_pnl_usd || 0)
                                              : lg.leg_status === 'CANCELED'
                                              ? 0
                                              : legClosed
                                              ? lg.realized_pnl_usd
                                              : lg.unrealized_pnl_usd;
                                          return (
                                            <tr key={`${lg.ticker}-${lIdx}`}>
                                              <td className="px-2.5 py-1.5">
                                                <div className="font-extrabold text-slate-900 flex items-center gap-1.5 flex-wrap">
                                                  <span>{lg.role_label}</span>
                                                  {lg.bucket_label ? (
                                                    <span className="font-mono text-[10px] text-slate-500 ltr-num">
                                                      [{lg.bucket_label}]
                                                    </span>
                                                  ) : null}
                                                  {legMeta.pullbackBadge && (
                                                    <span
                                                      className={`rounded border px-1.5 py-0.2 font-mono text-[9px] font-extrabold ltr-num ${legMeta.pullbackBadge.cls}`}
                                                    >
                                                      {legMeta.pullbackBadge.text}
                                                    </span>
                                                  )}
                                                </div>
                                                <div dir="ltr" className="font-mono text-[10px] text-sky-800 ltr-num">
                                                  {lg.ticker} ({lg.strike_display})
                                                </div>
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono font-extrabold">
                                                <span
                                                  className={`px-1.5 py-0.5 rounded ${
                                                    lg.side === 'YES'
                                                      ? 'bg-emerald-100 text-emerald-900'
                                                      : 'bg-rose-100 text-rose-900'
                                                  }`}
                                                >
                                                  {lg.side}
                                                </span>
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono ltr-num">
                                                {lg.leg_status === 'CANCELED' ? (
                                                  <span className="text-slate-400">
                                                    0× (لغو {lg.canceled_contracts ?? lg.requested_contracts ?? 0}×)
                                                  </span>
                                                ) : lg.raw_contracts !== lg.contracts ? (
                                                  <span>
                                                    <span className="text-slate-400">
                                                      {lg.raw_contracts}×
                                                    </span>{' '}
                                                    ➔ <b>{lg.contracts}×</b>
                                                  </span>
                                                ) : (
                                                  <b>{lg.contracts}×</b>
                                                )}
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono font-bold ltr-num">
                                                {lg.entry_price_cents}¢
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono ltr-num">
                                                <b>{lg.fair_cents.toFixed(1)}¢</b>{' '}
                                                <span className="text-slate-500">
                                                  ({lg.win_twins}/{lg.total_twins})
                                                </span>
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono font-bold text-emerald-800 ltr-num">
                                                <div>
                                                  {lg.net_edge_cents >= 0 ? '+' : ''}
                                                  {lg.net_edge_cents.toFixed(1)}¢
                                                </div>
                                                <div className="text-[10px] text-teal-900">
                                                  EV/$:{legMeta.evPct >= 0 ? '+' : ''}
                                                  {legMeta.evPct.toFixed(1)}%
                                                </div>
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono ltr-num">
                                                <div>
                                                  ${lg.fee_dollars.toFixed(2)} /{' '}
                                                  <b>${lg.total_cost_usd.toFixed(2)}</b>
                                                </div>
                                                {lg.leg_status === 'RESTING' &&
                                                  (lg.committed_cost_usd ?? 0) > 0 && (
                                                    <div className="text-[9px] text-amber-900 font-bold">
                                                      (تعهد: ${lg.committed_cost_usd!.toFixed(2)})
                                                    </div>
                                                  )}
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono font-bold text-amber-900 ltr-num">
                                                {lg.auto_tp_cents && legMeta.tpContracts > 0 ? (
                                                  <span className="inline-block rounded bg-amber-50 border border-amber-200 px-1.5 py-0.5 text-[10px]">
                                                    {legMeta.isFreeRoll ? 'Free-Roll: ' : 'TP: '}
                                                    {legMeta.tpContracts}× @{lg.auto_tp_cents}¢
                                                  </span>
                                                ) : legMeta.pullbackBadge ? (
                                                  <span
                                                    className={`inline-block rounded border px-1.5 py-0.5 text-[10px] ${legMeta.pullbackBadge.cls}`}
                                                  >
                                                    {legMeta.pullbackBadge.text}
                                                  </span>
                                                ) : (
                                                  <span className="text-[10px] text-teal-900 font-extrabold">
                                                    🔒 بدون TP (تسویه ۱۷:۰۰)
                                                  </span>
                                                )}
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono font-bold text-indigo-900 ltr-num">
                                                {legMeta.runnerContracts > 0 ? (
                                                  <span className="inline-block rounded bg-indigo-50 border border-indigo-200 px-1.5 py-0.5 text-[10px]">
                                                    {legMeta.runnerContracts}× → $1.00 ($0 Exit)
                                                  </span>
                                                ) : (
                                                  <span className="text-slate-400">0×</span>
                                                )}
                                              </td>
                                              <td className="px-2 py-1.5 text-center font-mono ltr-num">
                                                {lg.exit_price_cents !== null
                                                  ? `خروج: ${lg.exit_price_cents}¢`
                                                  : lg.current_bid_cents !== null
                                                  ? `Bid: ${lg.current_bid_cents}¢`
                                                  : '—'}
                                              </td>
                                              <td className="px-2.5 py-1.5 text-center font-mono ltr-num">
                                                <span className="font-bold">{lg.leg_status}</span>
                                                {' · '}
                                                <b
                                                  className={
                                                    (legPnl || 0) >= 0
                                                      ? 'text-emerald-700'
                                                      : 'text-rose-700'
                                                  }
                                                >
                                                  {formatSignedUsd(legPnl)}
                                                </b>
                                              </td>
                                            </tr>
                                          );
                                        })}
                                      </tbody>
                                    </table>
                                  </div>
                                </div>
                              )}

                              {/* Section D: Timestamped Bot Decision Audit Log */}
                              <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-1">
                                <div className="font-extrabold text-slate-800 flex items-center gap-1.5">
                                  {rep.status.startsWith('SKIPPED') ? (
                                    <ShieldAlert className="h-3.5 w-3.5 text-amber-600" />
                                  ) : (
                                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                                  )}
                                  <span>لاگ تصمیم‌گیری و چرخه عمر پوزیشن:</span>
                                </div>
                                {(rep.decision_log || []).map((line, idx) => (
                                  <div key={idx} className="text-[11px] text-slate-700 leading-relaxed">
                                    • {line}
                                  </div>
                                ))}
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </CollapsibleBox>
    </div>
  );
};
