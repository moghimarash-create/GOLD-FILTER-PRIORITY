import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { X } from 'lucide-react';
import { api } from './api';
import { AutoRunTab } from './components/AutoRunTab';
import { CollapsibleProvider } from './components/CollapsibleBox';
import { DailyReportTab } from './components/DailyReportTab';
import { HeaderBar } from './components/HeaderBar';
import { ManualDayTab } from './components/ManualDayTab';
import { PriorityFormulaPanel } from './components/PriorityFormulaPanel';
import { PriorityOptimizerTab } from './components/PriorityOptimizerTab';
import { ProfileSettingsModal } from './components/ProfileSettingsModal';
import { StickyTargetNavBar } from './components/StickyTargetNavBar';
import { WeeklyScheduleTab } from './components/WeeklyScheduleTab';
import {
  ActiveTab,
  AutoPilotExecutionMode,
  AutoRunResponse,
  ChainStep,
  ColumnDefaultTolerance,
  ColumnSchemaItem,
  DatasetAudit,
  DatasetProfile,
  KalshiScalingMode,
  ManualDayResponse,
  ManualFilterInput,
  PriceSyncStatus,
  PriorityChain,
  PriorityChainSavePayload,
  PriorityChainSaveResponse,
  TimeframeMode,
  WeeklyScheduleResponse,
} from './types';

interface WorkingChainDraft {
  chainId: string;
  steps: ChainStep[];
  order_mode: 'priority' | 'largest_freq';
  min_samples: number;
}

const LEGACY_CHAIN_STORAGE_KEYS = [
  'priority_chains',
  'active_chain_id',
  'active_daily_chain_id',
  'active_weekly_chain_id',
  'daily_discovery_1',
  'daily_discovery_2',
  'weekly_discovery_1',
  'weekly_discovery_2',
  'gold_fp_priority_chains',
  'gold_fp_active_chain',
];

export const App: React.FC = () => {
  const [timeframe, setTimeframe] = useState<TimeframeMode>('daily');
  const [activeTab, setActiveTab] = useState<ActiveTab>('manual');
  const [allColumns, setAllColumns] = useState<ColumnSchemaItem[]>([]);

  const [profiles, setProfiles] = useState<DatasetProfile[]>([]);
  const [activeProfileId, setActiveProfileId] = useState<string>('gold');
  const [audit, setAudit] = useState<DatasetAudit | null>(null);
  const [hasServiceAccountEnv, setHasServiceAccountEnv] = useState<boolean>(false);

  // Header switch: شمول تاریخ خودِ روز / هفته (controls Manual grid pool; Auto, Weekly & Kalshi Targets are always leak-safe Date < Target)
  const [includeToday, setIncludeToday] = useState<boolean>(false);
  const [targetDate, setTargetDate] = useState<string>('2026-12-16');

  // Shared Kalshi 17:00 ET Barbell Target & Strike Ladder controls (instant 0ms sync across Sticky Bar, Auto, Manual & Export)
  const [customBasePrice, setCustomBasePrice] = useState<number | null>(null);
  const [kalshiScalingMode, setKalshiScalingMode] = useState<KalshiScalingMode>('pct');
  const [kalshiStrikeStep, setKalshiStrikeStep] = useState<number>(10);

  // Tab 1: فیلتر دستی و Excel AutoFilter states
  const [dayFilter, setDayFilter] = useState<string>('TARGET_DAY');
  const [dateSearch, setDateSearch] = useState<string>('');
  const [manualFilters, setManualFilters] = useState<ManualFilterInput[]>([]);
  const [extraCols, setExtraCols] = useState<string[]>([]);
  const [fullColumns, setFullColumns] = useState<boolean>(false);
  const [page, setPage] = useState<number>(1);
  const [manualData, setManualData] = useState<ManualDayResponse | null>(null);

  // Priority Chains, Empirical Column Defaults & Live Working Draft states (Server = Single Source of Truth)
  const [chainsLoaded, setChainsLoaded] = useState<boolean>(false);
  const [chainsByTf, setChainsByTf] = useState<Record<TimeframeMode, PriorityChain[]>>({
    daily: [],
    weekly: [],
  });
  const [colDefaultsByTf, setColDefaultsByTf] = useState<
    Record<TimeframeMode, Record<string, ColumnDefaultTolerance>>
  >({
    daily: {},
    weekly: {},
  });
  const [activeChainIdByTf, setActiveChainIdByTf] = useState<Record<TimeframeMode, string>>({
    daily: '',
    weekly: '',
  });
  const [chains, setChains] = useState<PriorityChain[]>([]);
  const [activeChainId, setActiveChainId] = useState<string>('');
  const [workingDraft, setWorkingDraft] = useState<WorkingChainDraft | null>(null);
  const [autoData, setAutoData] = useState<AutoRunResponse | null>(null);

  const [weeklyWindow, setWeeklyWindow] = useState<string>('1m');
  const [includePending52, setIncludePending52] = useState<boolean>(true);
  const [weeklyData, setWeeklyData] = useState<WeeklyScheduleResponse | null>(null);

  // Sync / Price Sync / Upload / Settings / Auth Lock / AutoPilot Header Badge states
  const [isSyncing, setIsSyncing] = useState(false);
  const [isSyncingPrices, setIsSyncingPrices] = useState(false);
  const [priceSync, setPriceSync] = useState<PriceSyncStatus | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [isDownloading, setIsDownloading] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [authEnabled, setAuthEnabled] = useState(false);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [autoPilotBadge, setAutoPilotBadge] = useState<{
    enabled: boolean;
    executionMode: AutoPilotExecutionMode;
    openPositionsCount: number;
  }>({
    enabled: false,
    executionMode: 'DRY_RUN',
    openPositionsCount: 0,
  });
  const [toast, setToast] = useState<{ msg: string; isError: boolean } | null>(null);

  const notify = useCallback((msg: string, isError = false) => {
    setToast({ msg, isError });
    setTimeout(() => {
      setToast((prev) => (prev?.msg === msg ? null : prev));
    }, 5000);
  }, []);

  const refreshAutoPilotBadge = useCallback(async () => {
    try {
      const st = await api.getAutoPilotStatus();
      setAutoPilotBadge({
        enabled: Boolean(st.config?.enabled),
        executionMode: st.config?.execution_mode || 'DRY_RUN',
        openPositionsCount: Number(st.open_positions_count || 0),
      });
      if (st.price_sync) {
        setPriceSync(st.price_sync);
      }
    } catch {
      // Non-fatal badge poll
    }
  }, []);

  const handleSelectTargetDate = useCallback((nextDate: string) => {
    setPage(1);
    setCustomBasePrice(null);
    setTargetDate(nextDate);
  }, []);

  const handleSwitchTimeframe = useCallback(
    async (nextTf: TimeframeMode, explicitTargetDate?: string) => {
      if (nextTf === timeframe) {
        if (explicitTargetDate) {
          handleSelectTargetDate(explicitTargetDate);
        }
        return;
      }
      if (nextTf === 'weekly' && audit && (audit.weekly_rows ?? 0) === 0) {
        notify('این دیتاست ردیف WEEKLY ندارد؛ ابتدا دیتاست کامل روزانه+هفتگی را انتخاب کنید.', true);
        return;
      }
      try {
        // Always read authoritative state directly from server (/api/priority-chains)
        const chainRes = await api.getPriorityChains(nextTf);
        const tfChains = chainRes.chains;
        const tfActiveId = chainRes.active_chain_id;

        setChainsByTf((prev) => ({
          daily: chainRes.daily_chains || (nextTf === 'daily' ? tfChains : prev.daily),
          weekly: chainRes.weekly_chains || (nextTf === 'weekly' ? tfChains : prev.weekly),
        }));
        setActiveChainIdByTf((prev) => ({
          daily: chainRes.active_daily_chain_id || (nextTf === 'daily' ? tfActiveId : prev.daily),
          weekly: chainRes.active_weekly_chain_id || (nextTf === 'weekly' ? tfActiveId : prev.weekly),
        }));
        if (chainRes.column_defaults) {
          setColDefaultsByTf((prev) => ({
            ...prev,
            [nextTf]: chainRes.column_defaults || {},
          }));
        }

        const nextTarget =
          explicitTargetDate ||
          (nextTf === 'weekly'
            ? audit?.weekly_first_pending_date ||
              audit?.weekly_last_settled_date ||
              audit?.weekly_max_date ||
              '2026-12-18'
            : audit?.last_settled_date || audit?.max_date || '2026-12-16');

        setWorkingDraft(null);
        setTimeframe(nextTf);
        setChains(tfChains);
        setActiveChainId(tfActiveId);
        setCustomBasePrice(null);
        setManualFilters([]);
        setIncludeToday(false);
        setPage(1);
        setDayFilter(nextTf === 'weekly' ? 'ALL' : 'TARGET_DAY');
        setKalshiStrikeStep(nextTf === 'weekly' ? 25 : 10);
        setWeeklyWindow((prev) => {
          if (nextTf === 'weekly' && prev === '1m') return '3m';
          if (nextTf === 'daily' && prev === '2y') return '1m';
          return prev;
        });
        setTargetDate(nextTarget);
      } catch (err: unknown) {
        notify(err instanceof Error ? err.message : 'خطا در تغییر افق زمانی', true);
      }
    },
    [timeframe, audit, handleSelectTargetDate, notify]
  );

  const loadInitial = useCallback(async () => {
    try {
      // Ensure zero stale localStorage keys can ever shadow server /api/priority-chains state
      if (typeof window !== 'undefined' && window.localStorage) {
        for (const k of LEGACY_CHAIN_STORAGE_KEYS) {
          try {
            window.localStorage.removeItem(k);
          } catch {
            // Ignore storage access errors
          }
        }
      }

      const [schemaRes, profRes, dailyChainRes, weeklyChainRes, authRes, apRes] = await Promise.all([
        api.getSchema(),
        api.getProfiles(),
        api.getPriorityChains('daily'),
        api.getPriorityChains('weekly'),
        api.getAuthStatus().catch(() => ({ auth_enabled: false, authenticated: true })),
        api.getAutoPilotStatus().catch(() => null),
      ]);
      setAuthEnabled(Boolean(authRes.auth_enabled));
      if (apRes) {
        setAutoPilotBadge({
          enabled: Boolean(apRes.config?.enabled),
          executionMode: apRes.config?.execution_mode || 'DRY_RUN',
          openPositionsCount: Number(apRes.open_positions_count || 0),
        });
        if (apRes.price_sync) {
          setPriceSync(apRes.price_sync);
        }
      }
      if (profRes.price_sync) {
        setPriceSync(profRes.price_sync);
      }
      setAllColumns(schemaRes.columns);
      setProfiles(profRes.profiles);
      setActiveProfileId(profRes.active_profile_id);
      setHasServiceAccountEnv(profRes.has_service_account_env);
      if (profRes.active_audit) {
        setAudit(profRes.active_audit);
        setTargetDate(
          profRes.active_audit.last_settled_date || profRes.active_audit.max_date || '2026-12-16'
        );
      }
      setChainsByTf({
        daily: dailyChainRes.chains,
        weekly: weeklyChainRes.chains,
      });
      setColDefaultsByTf({
        daily: dailyChainRes.column_defaults || {},
        weekly: weeklyChainRes.column_defaults || {},
      });
      setActiveChainIdByTf({
        daily: dailyChainRes.active_chain_id,
        weekly: weeklyChainRes.active_chain_id,
      });
      setChains(dailyChainRes.chains);
      setActiveChainId(dailyChainRes.active_chain_id);
      setWorkingDraft(null);
      setChainsLoaded(true);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در راه‌اندازی اولیه', true);
    }
  }, [notify]);

  useEffect(() => {
    loadInitial();
  }, [loadInitial]);

  useEffect(() => {
    refreshAutoPilotBadge();
    const timer = window.setInterval(refreshAutoPilotBadge, 30000);
    return () => window.clearInterval(timer);
  }, [activeTab, refreshAutoPilotBadge]);

  const activeChain = chains.find((c) => c.id === activeChainId) || chains[0] || null;
  const hasUnsavedDraft = Boolean(
    workingDraft && activeChain && workingDraft.chainId === activeChain.id
  );

  // Fallback starter steps when user views an empty discovery slot before saving into it
  const starterBuiltinSteps = useMemo(() => {
    const base = chains.find((c) => c.locked_builtin && !c.is_ensemble) || chains[0];
    return base?.steps || [];
  }, [chains]);

  const effectiveSteps = useMemo<ChainStep[]>(() => {
    if (!activeChain || activeChain.is_ensemble) return [];
    if (workingDraft && workingDraft.chainId === activeChain.id) {
      return workingDraft.steps;
    }
    if (activeChain.is_empty && (!activeChain.steps || activeChain.steps.length === 0)) {
      return starterBuiltinSteps;
    }
    return activeChain.steps || [];
  }, [activeChain, workingDraft, starterBuiltinSteps]);

  const effectiveOrderMode = useMemo<'priority' | 'largest_freq'>(() => {
    if (workingDraft && activeChain && workingDraft.chainId === activeChain.id) {
      return workingDraft.order_mode;
    }
    return activeChain?.order_mode || 'priority';
  }, [activeChain, workingDraft]);

  const effectiveMinSamples = useMemo<number>(() => {
    if (workingDraft && activeChain && workingDraft.chainId === activeChain.id) {
      return workingDraft.min_samples;
    }
    const stored = activeChain?.min_rows ?? activeChain?.min_samples;
    return typeof stored === 'number' && stored >= 1
      ? stored
      : timeframe === 'weekly'
      ? 4
      : 5;
  }, [activeChain, workingDraft, timeframe]);

  const effectiveActiveChain = useMemo<PriorityChain | null>(() => {
    if (!activeChain) return null;
    return {
      ...activeChain,
      steps: effectiveSteps,
      order_mode: effectiveOrderMode,
      min_samples: effectiveMinSamples,
      min_rows: effectiveMinSamples,
    };
  }, [activeChain, effectiveSteps, effectiveOrderMode, effectiveMinSamples]);

  // Always keep Live Auto-Narrowing fresh for the Sticky Target Bar AND Auto Tab (~1ms query)
  const refreshAuto = useCallback(async () => {
    if (!chainsLoaded || !activeProfileId || !activeChain) return;
    try {
      const res = await api.runAutoNarrowing({
        profile_id: activeProfileId,
        chain_id: activeChain.id,
        timeframe,
        target_date: targetDate,
        include_today: false,
        min_samples: hasUnsavedDraft ? effectiveMinSamples : undefined,
        min_rows: hasUnsavedDraft ? effectiveMinSamples : undefined,
        max_cap: activeChain.max_cap ?? null,
        order_mode: hasUnsavedDraft ? effectiveOrderMode : undefined,
        method_badge: activeChain.method_badge,
        steps:
          activeChain.is_ensemble || !hasUnsavedDraft
            ? undefined
            : effectiveSteps,
      });
      setAutoData(res);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در اجرای خودکار هدف', true);
    }
  }, [
    chainsLoaded,
    activeProfileId,
    timeframe,
    targetDate,
    hasUnsavedDraft,
    effectiveMinSamples,
    activeChain,
    effectiveOrderMode,
    effectiveSteps,
    notify,
  ]);

  useEffect(() => {
    refreshAuto();
  }, [refreshAuto]);

  // Always keep Live Win/Loss Scorecard & Weekly Schedule synced (~5-8ms query)
  const refreshWeekly = useCallback(async () => {
    if (!chainsLoaded || !activeProfileId || !activeChain) return;
    try {
      const res = await api.getWeeklySchedule({
        profile_id: activeProfileId,
        chain_id: activeChain.id,
        timeframe,
        window: weeklyWindow,
        min_samples: hasUnsavedDraft ? effectiveMinSamples : undefined,
        min_rows: hasUnsavedDraft ? effectiveMinSamples : undefined,
        max_cap: activeChain.max_cap ?? null,
        order_mode: hasUnsavedDraft ? effectiveOrderMode : undefined,
        include_pending_52: includePending52,
        steps:
          activeChain.is_ensemble || !hasUnsavedDraft
            ? undefined
            : effectiveSteps,
        scaling_mode: kalshiScalingMode,
      });
      setWeeklyData(res);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در محاسبه کارنامه', true);
    }
  }, [
    chainsLoaded,
    activeProfileId,
    timeframe,
    weeklyWindow,
    hasUnsavedDraft,
    effectiveMinSamples,
    activeChain,
    effectiveOrderMode,
    effectiveSteps,
    includePending52,
    kalshiScalingMode,
    notify,
  ]);

  useEffect(() => {
    refreshWeekly();
  }, [refreshWeekly]);

  // Refresh Manual Query whenever activeTab is manual (or filters/target/timeframe change)
  const refreshManual = useCallback(async () => {
    if (!activeProfileId) return;
    try {
      const res = await api.queryManualDay({
        profile_id: activeProfileId,
        timeframe,
        target_date: targetDate,
        day_filter: dayFilter,
        include_today: includeToday,
        filters: manualFilters,
        date_search: dateSearch,
        page,
        page_size: 20,
        full_columns: fullColumns,
        extra_dropdown_cols: extraCols,
      });
      setManualData(res);
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در اجرای فیلتر دستی اکسل', true);
    }
  }, [
    activeProfileId,
    timeframe,
    targetDate,
    dayFilter,
    includeToday,
    manualFilters,
    dateSearch,
    page,
    fullColumns,
    extraCols,
    notify,
  ]);

  useEffect(() => {
    if (activeTab === 'manual') {
      refreshManual();
    }
  }, [activeTab, refreshManual]);

  // Copy applied steps of the active Priority Chain on Target Day/Week T directly into Manual Excel AutoFilters!
  const handleCopyChainToManualFilters = useCallback(() => {
    if (!autoData || autoData.is_ensemble || activeChain?.is_ensemble) return;
    const appliedSteps = autoData.steps.filter((s) => s.status === 'APPLIED');
    let nextDayFilter = 'ALL';
    const nextFilters: ManualFilterInput[] = [];
    const nextExtras = new Set<string>(extraCols);

    for (const st of appliedSteps) {
      if (st.col_key === 'DAY' && timeframe === 'daily') {
        nextDayFilter = 'TARGET_DAY';
        continue;
      }
      if (st.tolerance > 0) {
        nextFilters.push({
          col_key: st.col_key,
          mode: 'range',
          values: [],
          tolerance: st.tolerance,
          enabled: true,
        });
      } else {
        const rawTargetVal = autoData.target_row.cells[st.col_key] || st.applied_value;
        if (rawTargetVal) {
          nextFilters.push({
            col_key: st.col_key,
            mode: 'categorical',
            values: [rawTargetVal],
            lock_target: true,
            enabled: true,
          });
        }
      }
      nextExtras.add(st.col_key);
    }

    setDayFilter(nextDayFilter);
    setExtraCols(Array.from(nextExtras));
    setManualFilters(nextFilters);
    setIncludeToday(false);
    setPage(1);
    setActiveTab('manual');
    notify(
      `${appliedSteps.length} پله اعمال‌شده ${timeframe === 'weekly' ? 'هفته' : 'روز'} ${autoData.target_date} (${autoData.up_count}U/${autoData.down_count}D) به پنل فیلتر دستی AutoFilter منتقل شد.`
    );
  }, [autoData, activeChain?.is_ensemble, extraCols, timeframe, notify]);

  const handleSync = async () => {
    setIsSyncing(true);
    try {
      const res = await api.syncDataset(activeProfileId);
      setAudit(res.audit);
      if (res.price_sync) {
        setPriceSync(res.price_sync);
      }
      notify(res.message);
      refreshManual();
      refreshAuto();
      refreshWeekly();
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در به‌روزرسانی از شیت‌ها', true);
    } finally {
      setIsSyncing(false);
    }
  };

  const handleSyncPrices = async () => {
    setIsSyncingPrices(true);
    try {
      const res = await api.syncGoldPrices({ profile_id: activeProfileId, force: true });
      if (res.audit) {
        setAudit(res.audit);
      }
      if (res.price_sync) {
        setPriceSync(res.price_sync);
      }
      notify(res.message);
      refreshManual();
      refreshAuto();
      refreshWeekly();
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در تسویه قیمت ۱۷:۰۰ نیویورک طلا', true);
    } finally {
      setIsSyncingPrices(false);
    }
  };

  const handleUploadFile = async (file: File) => {
    setIsUploading(true);
    try {
      const res = await api.uploadDataset(activeProfileId, file);
      setAudit(res.audit);
      if (timeframe === 'weekly' && (res.audit.weekly_rows ?? 0) === 0) {
        await handleSwitchTimeframe('daily', res.audit.last_settled_date || res.audit.max_date);
      } else if (timeframe === 'weekly') {
        if (res.audit.weekly_first_pending_date || res.audit.weekly_last_settled_date) {
          handleSelectTargetDate(
            res.audit.weekly_first_pending_date || res.audit.weekly_last_settled_date || targetDate
          );
        }
      } else if (res.audit.last_settled_date) {
        handleSelectTargetDate(res.audit.last_settled_date);
      }
      notify(res.message);
      refreshManual();
      refreshAuto();
      refreshWeekly();
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در آپلود فایل اکسل', true);
    } finally {
      setIsUploading(false);
    }
  };

  const handleSaveChain = useCallback(
    async (payload: PriorityChainSavePayload): Promise<PriorityChainSaveResponse> => {
      try {
        const inferredTf: TimeframeMode =
          payload.timeframe ||
          (payload.chain_id?.startsWith('weekly_')
            ? 'weekly'
            : payload.chain_id?.startsWith('daily_')
            ? 'daily'
            : timeframe);
        const res = await api.savePriorityChain({ ...payload, timeframe: inferredTf });
        if (res.persisted === false) {
          throw new Error('ذخیره اتمیک فرمول روی دیسک سرور تأیید نشد.');
        }
        setWorkingDraft(null);

        const nextDailyChains =
          res.daily_chains || (res.timeframe === 'daily' ? res.chains : undefined);
        const nextWeeklyChains =
          res.weekly_chains || (res.timeframe === 'weekly' ? res.chains : undefined);
        const nextDailyActive =
          res.active_daily_chain_id ||
          (res.timeframe === 'daily' ? res.active_chain_id : undefined);
        const nextWeeklyActive =
          res.active_weekly_chain_id ||
          (res.timeframe === 'weekly' ? res.active_chain_id : undefined);

        setChainsByTf((prev) => ({
          daily: nextDailyChains || prev.daily,
          weekly: nextWeeklyChains || prev.weekly,
        }));
        setActiveChainIdByTf((prev) => ({
          daily: nextDailyActive || prev.daily,
          weekly: nextWeeklyActive || prev.weekly,
        }));

        if (res.column_defaults && (res.timeframe || inferredTf) === timeframe) {
          setColDefaultsByTf((prev) => ({
            ...prev,
            [timeframe]: res.column_defaults || prev[timeframe],
          }));
        }

        if (timeframe === 'weekly') {
          if (nextWeeklyChains) setChains(nextWeeklyChains);
          if (nextWeeklyActive) setActiveChainId(nextWeeklyActive);
        } else {
          if (nextDailyChains) setChains(nextDailyChains);
          if (nextDailyActive) setActiveChainId(nextDailyActive);
        }
        return res;
      } catch (err: unknown) {
        notify(err instanceof Error ? err.message : 'خطا در ذخیره فرمول اولویت', true);
        throw err;
      }
    },
    [timeframe, notify]
  );

  const handleUpdateWorkingChain = useCallback(
    async (patch: {
      steps?: ChainStep[];
      min_samples?: number;
      order_mode?: 'priority' | 'largest_freq';
    }) => {
      if (!activeChain || activeChain.is_ensemble) return;
      const nextSteps = patch.steps ?? effectiveSteps;
      const nextOrderMode = patch.order_mode ?? effectiveOrderMode;
      const nextMinSamples = patch.min_samples ?? effectiveMinSamples;

      // Only locked built-in base formulas remain an in-memory draft (never mutating locked_builtin on disk)
      if (activeChain.locked_builtin) {
        setWorkingDraft({
          chainId: activeChain.id,
          steps: nextSteps,
          order_mode: nextOrderMode,
          min_samples: nextMinSamples,
        });
        return;
      }

      // Discovery slots 1 & 2 (even when initially empty!) and custom formulas persist atomically to /app/data/priority_chains.json
      await handleSaveChain({
        timeframe,
        chain_id: activeChain.id,
        active_chain_id: activeChain.id,
        name: activeChain.is_discovery_slot ? undefined : activeChain.name,
        method_badge: activeChain.method_badge,
        order_mode: nextOrderMode,
        min_samples: nextMinSamples,
        min_rows: nextMinSamples,
        max_cap: activeChain.max_cap ?? null,
        steps: nextSteps,
      });
    },
    [activeChain, timeframe, effectiveSteps, effectiveOrderMode, effectiveMinSamples, handleSaveChain]
  );

  const handleDownloadXlsx = async () => {
    setIsDownloading(true);
    try {
      await api.downloadXlsx({
        profile_id: activeProfileId,
        chain_id: activeChain?.id,
        timeframe,
        filters: manualFilters,
        target_date: targetDate,
        walk_forward: !includeToday,
        daily_only: timeframe === 'daily',
        day_filter: dayFilter,
        custom_base_price: customBasePrice,
        scaling_mode: kalshiScalingMode,
        strike_step: kalshiStrikeStep,
      });
      notify('خروجی اکسل ۴شیته (.xlsx شامل شیت Kalshi_Targets_Strikes) با موفقیت دانلود شد.');
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : 'خطا در دانلود اکسل', true);
    } finally {
      setIsDownloading(false);
    }
  };

  const handleLogout = async () => {
    setIsLoggingOut(true);
    try {
      await api.logout();
    } catch {
      // Proceed to reload into login gate regardless
    } finally {
      window.location.replace('/');
    }
  };

  const activeProfile = profiles.find((p) => p.id === activeProfileId) || null;
  const isLockedDraftModified = Boolean(
    activeChain?.locked_builtin &&
      !activeChain?.is_ensemble &&
      workingDraft &&
      workingDraft.chainId === activeChain.id
  );

  return (
    <CollapsibleProvider>
      <div dir="rtl" className="min-h-[100dvh] flex flex-col bg-[#F8FAFC] text-slate-900">
        {toast && (
          <div
            className={`fixed bottom-4 left-4 z-50 max-w-md px-3.5 py-2.5 rounded-lg border shadow-lg text-xs font-bold flex items-center justify-between gap-3 ${
              toast.isError
                ? 'bg-rose-50 border-rose-300 text-rose-800'
                : 'bg-white border-sky-300 text-slate-800'
            }`}
          >
            <span>{toast.msg}</span>
            <button
              type="button"
              onClick={() => setToast(null)}
              className="text-slate-400 hover:text-slate-700"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        <HeaderBar
          timeframe={timeframe}
          onChangeTimeframe={(tf) => handleSwitchTimeframe(tf)}
          activeTab={activeTab}
          onChangeTab={setActiveTab}
          includeToday={includeToday}
          onToggleIncludeToday={() => {
            setPage(1);
            setIncludeToday((v) => !v);
          }}
          onSync={handleSync}
          isSyncing={isSyncing}
          onSyncPrices={handleSyncPrices}
          isSyncingPrices={isSyncingPrices}
          priceSync={priceSync}
          onUploadFile={handleUploadFile}
          isUploading={isUploading}
          onOpenSettings={() => setSettingsOpen(true)}
          activeProfile={activeProfile}
          audit={audit}
          activeChain={effectiveActiveChain}
          authEnabled={authEnabled}
          onLogout={handleLogout}
          isLoggingOut={isLoggingOut}
          autoPilotEnabled={autoPilotBadge.enabled}
          autoPilotMode={autoPilotBadge.executionMode}
          openReportsCount={autoPilotBadge.openPositionsCount}
        />

        <main className="flex-1 max-w-[1640px] mx-auto w-full px-4 py-3 flex flex-col gap-3">
          {/* 1. Win/Loss Scorecard + Ordered Priority Column Chain Panel */}
          <PriorityFormulaPanel
            timeframe={timeframe}
            allColumns={allColumns}
            columnDefaults={colDefaultsByTf[timeframe]}
            chains={chains}
            activeChain={activeChain}
            liveAuto={autoData}
            workingSteps={effectiveSteps}
            workingOrderMode={effectiveOrderMode}
            isLockedDraftModified={isLockedDraftModified}
            onRevertLockedDraft={() => {
              setWorkingDraft(null);
            }}
            formulaConsensus={autoData?.formula_consensus}
            scorecardWindow={weeklyWindow}
            onChangeScorecardWindow={setWeeklyWindow}
            scorecardData={weeklyData}
            minSamples={effectiveMinSamples}
            onChangeMinSamples={(n) => {
              handleUpdateWorkingChain({ min_samples: n }).catch(() => {});
            }}
            onUpdateWorkingChain={handleUpdateWorkingChain}
            onSaveChain={handleSaveChain}
            onCopyChainToManualFilters={handleCopyChainToManualFilters}
            onOpenWeeklyTab={() => setActiveTab('weekly')}
            onNotify={notify}
          />

          {/* 2. Sticky Target Day & Week Navigation + Live Signal, Consensus & TP2 17:00 Strip */}
          <StickyTargetNavBar
            timeframe={timeframe}
            audit={audit}
            targetDate={targetDate}
            onChangeTargetDate={handleSelectTargetDate}
            liveAuto={autoData}
            activeChainId={activeChain?.id}
            onSelectChainId={(cid) => {
              handleSaveChain({ chain_id: cid, active_chain_id: cid }).catch(() => {});
            }}
            customBasePrice={customBasePrice}
            onChangeCustomBasePrice={setCustomBasePrice}
            scalingMode={kalshiScalingMode}
            strikeStep={kalshiStrikeStep}
          />

          {/* 3. Active Mode Content */}
          {activeTab === 'manual' && (
            <ManualDayTab
              profileId={activeProfileId}
              timeframe={timeframe}
              onSwitchTimeframe={handleSwitchTimeframe}
              allColumns={allColumns}
              targetDate={targetDate}
              onChangeTargetDate={handleSelectTargetDate}
              dayFilter={dayFilter}
              onChangeDayFilter={setDayFilter}
              includeToday={includeToday}
              dateSearch={dateSearch}
              onChangeDateSearch={setDateSearch}
              filters={manualFilters}
              onChangeFilters={setManualFilters}
              extraCols={extraCols}
              onChangeExtraCols={setExtraCols}
              fullColumns={fullColumns}
              onSetFullColumns={setFullColumns}
              page={page}
              onChangePage={setPage}
              data={manualData}
              onCopyPriorityChainToManual={handleCopyChainToManualFilters}
              onDownloadXlsx={handleDownloadXlsx}
              isDownloading={isDownloading}
              onNotify={(m) => notify(m)}
              customBasePrice={customBasePrice}
              onChangeCustomBasePrice={setCustomBasePrice}
              scalingMode={kalshiScalingMode}
              onChangeScalingMode={setKalshiScalingMode}
              strikeStep={kalshiStrikeStep}
              onChangeStrikeStep={setKalshiStrikeStep}
            />
          )}

          {activeTab === 'auto' && (
            <AutoRunTab
              timeframe={timeframe}
              activeChainId={activeChain?.id}
              onSelectChainId={(cid) => {
                handleSaveChain({ chain_id: cid, active_chain_id: cid }).catch(() => {});
              }}
              onSwitchTimeframe={handleSwitchTimeframe}
              targetDate={targetDate}
              onChangeTargetDate={handleSelectTargetDate}
              data={autoData}
              onCopyToManualFilters={handleCopyChainToManualFilters}
              customBasePrice={customBasePrice}
              onChangeCustomBasePrice={setCustomBasePrice}
              scalingMode={kalshiScalingMode}
              onChangeScalingMode={setKalshiScalingMode}
              strikeStep={kalshiStrikeStep}
              onChangeStrikeStep={setKalshiStrikeStep}
              priceSync={priceSync}
              onBudgetsSaved={() => {
                refreshAutoPilotBadge();
                refreshAuto();
                refreshManual();
              }}
              onNotify={notify}
            />
          )}

          {activeTab === 'weekly' && (
            <WeeklyScheduleTab
              profileId={activeProfileId}
              timeframe={timeframe}
              onSwitchTimeframe={handleSwitchTimeframe}
              windowRange={weeklyWindow}
              onChangeWindowRange={setWeeklyWindow}
              includePending52={includePending52}
              onTogglePending52={() => setIncludePending52((v) => !v)}
              minSamples={effectiveMinSamples}
              activeChain={effectiveActiveChain}
              data={weeklyData}
              onJumpToManualWithDay={(d) => {
                handleSelectTargetDate(d);
                setActiveTab('manual');
              }}
              scalingMode={kalshiScalingMode}
              onChangeScalingMode={setKalshiScalingMode}
              strikeStep={kalshiStrikeStep}
              onChangeStrikeStep={setKalshiStrikeStep}
            />
          )}

          {activeTab === 'optimizer' && (
            <PriorityOptimizerTab
              profileId={activeProfileId}
              timeframe={timeframe}
              targetDate={targetDate}
              allColumns={allColumns}
              activeChain={activeChain}
              chains={chains}
              onSaveChain={handleSaveChain}
              onNotify={notify}
            />
          )}

          {activeTab === 'daily_report' && (
            <DailyReportTab
              dailyChains={chainsByTf.daily}
              weeklyChains={chainsByTf.weekly}
              onAutoPilotStateChange={setAutoPilotBadge}
              onJumpToTargetDate={(tf, dt) => {
                handleSwitchTimeframe(tf, dt).then(() => {
                  setActiveTab('auto');
                });
              }}
              onNotify={notify}
            />
          )}
        </main>

        <ProfileSettingsModal
          isOpen={settingsOpen}
          onClose={() => setSettingsOpen(false)}
          profiles={profiles}
          activeProfileId={activeProfileId}
          hasServiceAccountEnv={hasServiceAccountEnv}
          onSwitchProfile={async (id) => {
            const res = await api.activateProfile(id);
            setWorkingDraft(null);
            setProfiles(res.profiles);
            setActiveProfileId(res.active_profile_id);
            setManualFilters([]);
            setCustomBasePrice(null);
            if (res.active_audit) {
              setAudit(res.active_audit);
              if (timeframe === 'weekly' && (res.active_audit.weekly_rows ?? 0) === 0) {
                await handleSwitchTimeframe(
                  'daily',
                  res.active_audit.last_settled_date || res.active_audit.max_date
                );
              } else if (timeframe === 'weekly') {
                setTargetDate(
                  res.active_audit.weekly_first_pending_date ||
                    res.active_audit.weekly_last_settled_date ||
                    res.active_audit.weekly_max_date ||
                    '2026-12-18'
                );
              } else {
                setTargetDate(res.active_audit.last_settled_date || res.active_audit.max_date);
              }
            }
          }}
          onCreateProfile={async (p) => {
            const res = await api.createProfile(p);
            setProfiles(res.profiles);
            setActiveProfileId(res.active_profile_id);
            setCustomBasePrice(null);
            await loadInitial();
            if (res.sync_error) notify(res.sync_error, true);
            else notify(`پروفایل ${res.profile.name} اضافه شد.`);
          }}
          onDeleteProfile={async (id) => {
            const res = await api.deleteProfile(id);
            setProfiles(res.profiles);
            setActiveProfileId(res.active_profile_id);
            setCustomBasePrice(null);
            await loadInitial();
          }}
        />
      </div>
    </CollapsibleProvider>
  );
};
