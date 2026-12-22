import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  BookOpen,
  Briefcase,
  Calculator,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Crosshair,
  ExternalLink,
  KeyRound,
  Radio,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Target,
  TrendingDown,
  TrendingUp,
  XCircle,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import {
  ConsensusSizingMeta,
  ConsensusSizingTier,
  DUAL_PULLBACK_BADGE_FA,
  KalshiBarbellLeg,
  KalshiBasePriceSource,
  KalshiBoardTab,
  KalshiEdgeSide,
  KalshiExecutionMode,
  KalshiLiveMarketRow,
  KalshiLiveMarketsResponse,
  KalshiOrderbookResponse,
  KalshiPortfolioResponse,
  KalshiScalingMode,
  KalshiStatusResponse,
  KalshiStrikeRow,
  KalshiTargetLevel,
  KalshiTargetsPayload,
  ManualFilterInput,
  TimeframeMode,
} from '../types';
import {
  computeEdgeAndQuarterKelly,
  computeKalshiFeeAdjustedMetrics,
  recomputeKalshiEmpiricalView,
} from '../utils/kalshiEngine';
import { CollapsibleBox, useCollapsibleGlobal } from './CollapsibleBox';
import { KalshiAccountModal } from './KalshiAccountModal';
import {
  BarbellLegDraft,
  KalshiOrderConfirmModal,
  OrderModalDraft,
} from './KalshiOrderConfirmModal';
import { formatPrice } from './TableBadges';

interface Props {
  kalshi: KalshiTargetsPayload | null | undefined;
  profileId?: string;
  chainId?: string;
  timeframe?: TimeframeMode;
  onSwitchTimeframe?: (next: TimeframeMode, targetDate?: string) => void;
  sourceMode?: 'auto' | 'manual';
  manualFilters?: ManualFilterInput[];
  dayFilter?: string;
  customBasePrice?: number | null;
  onChangeCustomBasePrice?: (next: number | null) => void;
  scalingMode?: KalshiScalingMode;
  onChangeScalingMode?: (mode: KalshiScalingMode) => void;
  strikeStep?: number;
  onChangeStrikeStep?: (step: number) => void;
  collapsible?: boolean;
  defaultExpanded?: boolean;
  storageKeyPrefix?: string;
  titlePrefix?: string;
  onSelectRefDate?: (date: string) => void;
  onNotify?: (msg: string, isError?: boolean) => void;
}

const PRESET_STEPS = [5, 10, 15, 20, 25];

const SOURCE_LABELS: Record<KalshiBasePriceSource, { text: string; badgeClass: string }> = {
  actual_open: {
    text: 'Open واقعی اکسل',
    badgeClass: 'bg-emerald-50 text-emerald-800 border-emerald-300',
  },
  week_open: {
    text: 'Open ابتدای هفته (تسویه جمعه ۱۷:۰۰ قبل)',
    badgeClass: 'bg-indigo-50 text-indigo-900 border-indigo-300',
  },
  latest_settled_close: {
    text: 'آخرین Close تسویه‌شده اکسل',
    badgeClass: 'bg-sky-50 text-sky-800 border-sky-300',
  },
  kalshi_implied_spot: {
    text: 'قیمت ضمنی لحظه‌ای کالشی (شیت عقب‌تر)',
    badgeClass: 'bg-emerald-100 text-emerald-950 border-emerald-400',
  },
  user_override: {
    text: 'دستی کاربر',
    badgeClass: 'bg-amber-100 text-amber-950 border-amber-400',
  },
};

function toPersianDigits(val: string | number): string {
  return String(val).replace(/\d/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[Number(d)]);
}

function formatSignedPct(pct: number | null | undefined): string {
  if (pct === null || pct === undefined || Number.isNaN(pct)) return '—';
  return `${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`;
}

function formatSignedUsd(delta: number | null | undefined): string {
  if (delta === null || delta === undefined || Number.isNaN(delta)) return '—';
  const sign = delta >= 0 ? '+' : '-';
  return `${sign}$${Math.abs(delta).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatCentsQuote(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return `${Math.round(val)}¢`;
}

export const KalshiTargetLadderPanel: React.FC<Props> = ({
  kalshi,
  profileId = 'gold',
  chainId,
  timeframe = 'daily',
  onSwitchTimeframe,
  sourceMode = 'auto',
  manualFilters,
  dayFilter = 'TARGET_DAY',
  customBasePrice,
  onChangeCustomBasePrice,
  scalingMode: controlledScalingMode,
  onChangeScalingMode,
  strikeStep: controlledStrikeStep,
  onChangeStrikeStep,
  collapsible: _collapsible = true,
  defaultExpanded = true,
  storageKeyPrefix = 'kalshi',
  titlePrefix,
  onSelectRefDate,
  onNotify,
}) => {
  const isWeekly = timeframe === 'weekly';
  const outerStorageKey = `gfp_collapsible_v1_${storageKeyPrefix}_panel`;
  const { signal: globalCollapseSignal } = useCollapsibleGlobal();
  const [expanded, setExpanded] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem(outerStorageKey);
      if (saved === '1') return true;
      if (saved === '0') return false;
    } catch {
      // ignore
    }
    return defaultExpanded;
  });

  useEffect(() => {
    if (!globalCollapseSignal) return;
    setExpanded(globalCollapseSignal.expanded);
    try {
      window.localStorage.setItem(outerStorageKey, globalCollapseSignal.expanded ? '1' : '0');
    } catch {
      // ignore
    }
  }, [globalCollapseSignal, outerStorageKey]);

  const toggleOuterPanel = () => {
    setExpanded((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(outerStorageKey, next ? '1' : '0');
      } catch {
        // ignore
      }
      return next;
    });
  };

  // Support both controlled (shared across App) and uncontrolled (inline per-day Weekly drilldown) modes
  const [localBaseOverride, setLocalBaseOverride] = useState<number | null>(null);
  const [localScalingMode, setLocalScalingMode] = useState<KalshiScalingMode>('pct');
  const [localStrikeStep, setLocalStrikeStep] = useState<number>(isWeekly ? 25 : 10);

  const effCustomBase = customBasePrice !== undefined ? customBasePrice : localBaseOverride;
  const setEffCustomBase = onChangeCustomBasePrice || setLocalBaseOverride;

  const effScalingMode = controlledScalingMode ?? localScalingMode;
  const setEffScalingMode = onChangeScalingMode || setLocalScalingMode;

  const effStrikeStep = controlledStrikeStep ?? localStrikeStep;
  const setEffStrikeStep = onChangeStrikeStep || setLocalStrikeStep;

  const [p0Draft, setP0Draft] = useState<string>('');
  const [customStepDraft, setCustomStepDraft] = useState<string>('');
  const [customStrikeInput, setCustomStrikeInput] = useState<string>('');
  const [customMarketCents, setCustomMarketCents] = useState<string>('');
  const [marketPricesByStrike, setMarketPricesByStrike] = useState<Record<string, string>>({});
  const [edgeSide, setEdgeSide] = useState<KalshiEdgeSide>(
    kalshi?.predicted_dir === 'DOWN' ? 'NO' : 'YES'
  );

  // ---- Level 2: Live Kalshi Trade API v2 States ----
  const [executionMode, setExecutionMode] = useState<KalshiExecutionMode>('dry_run');
  const [boardTab, setBoardTab] = useState<KalshiBoardTab>('live_board');
  const [userPickedTab, setUserPickedTab] = useState<boolean>(false);
  const [selectedEventTicker, setSelectedEventTicker] = useState<string | null>(null);
  const [autoRefresh15s, setAutoRefresh15s] = useState<boolean>(false);
  const [showAllLiveStrikes, setShowAllLiveStrikes] = useState<boolean>(false);

  const [kalshiStatus, setKalshiStatus] = useState<KalshiStatusResponse | null>(null);
  const [portfolio, setPortfolio] = useState<KalshiPortfolioResponse | null>(null);
  const [liveBoard, setLiveBoard] = useState<KalshiLiveMarketsResponse | null>(null);
  const [loadingBoard, setLoadingBoard] = useState<boolean>(false);
  const [panelFeedback, setPanelFeedback] = useState<{ msg: string; isError: boolean } | null>(
    null
  );

  const [accountModalOpen, setAccountModalOpen] = useState<boolean>(false);
  const [orderDraft, setOrderDraft] = useState<OrderModalDraft | null>(null);
  const [blotterExpandSeq, setBlotterExpandSeq] = useState<number>(0);
  const [inlineOrderbookTicker, setInlineOrderbookTicker] = useState<string | null>(null);
  const [inlineOrderbook, setInlineOrderbook] = useState<KalshiOrderbookResponse | null>(null);

  // Consensus-Scaled Quarter-Kelly & Dynamic Strategy 4 Hybrid Split toggle (default enabled)
  const [consensusSizingEnabled, setConsensusSizingEnabled] = useState<boolean>(true);

  // Editable DUAL_ATM_PULLBACK_V1 2-leg overrides keyed by market ticker (No-TP by default)
  const [legOverridesByTicker, setLegOverridesByTicker] = useState<
    Record<string, { count?: number; priceCents?: number; tpCents?: number | null }>
  >({});
  const [barbellAutoTp, setBarbellAutoTp] = useState<boolean>(false);

  const handleToggleConsensusSizing = useCallback((next: boolean) => {
    setConsensusSizingEnabled(next);
    setLegOverridesByTicker({});
  }, []);

  const emitFeedback = useCallback(
    (msg: string, isError = false) => {
      setPanelFeedback({ msg, isError });
      if (onNotify) onNotify(msg, isError);
      setTimeout(() => {
        setPanelFeedback((prev) => (prev?.msg === msg ? null : prev));
      }, 6000);
    },
    [onNotify]
  );

  // Reset selected event & user tab preference when target_date or timeframe changes
  useEffect(() => {
    if (!kalshi) return;
    setEdgeSide(kalshi.predicted_dir === 'DOWN' ? 'NO' : 'YES');
    setSelectedEventTicker(null);
    setUserPickedTab(false);
    setLegOverridesByTicker({});
  }, [kalshi?.target_date, kalshi?.predicted_dir, timeframe]);

  const manualFiltersKey = useMemo(
    () => (sourceMode === 'manual' ? JSON.stringify(manualFilters || []) : ''),
    [sourceMode, manualFilters]
  );

  const refreshStatusAndPortfolio = useCallback(async () => {
    try {
      const [st, pf] = await Promise.all([
        api.getKalshiStatus(),
        api.getKalshiPortfolio(profileId),
      ]);
      setKalshiStatus(st);
      setPortfolio(pf);
      if (!st.connected) {
        setExecutionMode('dry_run');
      }
    } catch {
      // Soft ignore on initial mount
    }
  }, [profileId]);

  const refreshLiveMarkets = useCallback(
    async (force = false) => {
      if (!kalshi?.target_date) return;
      setLoadingBoard(true);
      try {
        const res = await api.getKalshiMarkets({
          profile_id: profileId,
          timeframe,
          target_date: kalshi.target_date,
          chain_id: sourceMode === 'auto' ? chainId : undefined,
          event_ticker: selectedEventTicker,
          scaling_mode: effScalingMode,
          custom_base_price: effCustomBase,
          execution_mode: executionMode,
          source_mode: sourceMode,
          filters: sourceMode === 'manual' ? manualFilters : undefined,
          day_filter: sourceMode === 'manual' ? dayFilter : undefined,
          consensus_sizing_enabled: consensusSizingEnabled,
          force_refresh: force,
        });
        setLiveBoard(res);
        // Auto-select tab when user hasn't manually switched tabs for this target_date
        if (!userPickedTab) {
          if (
            res.market_board_status === 'open_matched' ||
            res.market_board_status === 'open_selected' ||
            res.market_board_status === 'settled_matched' ||
            res.market_board_status === 'settled_selected' ||
            res.market_board_status === 'horizon_mismatch_use_weekly'
          ) {
            setBoardTab('live_board');
          } else {
            setBoardTab('simulator');
          }
        }
      } catch (err: unknown) {
        if (force) {
          emitFeedback(
            err instanceof Error ? err.message : 'خطا در بروزرسانی تابلوی زنده کالشی',
            true
          );
        }
      } finally {
        setLoadingBoard(false);
      }
    },
    [
      kalshi?.target_date,
      profileId,
      timeframe,
      chainId,
      selectedEventTicker,
      effScalingMode,
      effCustomBase,
      executionMode,
      sourceMode,
      manualFilters,
      dayFilter,
      consensusSizingEnabled,
      userPickedTab,
      emitFeedback,
    ]
  );

  useEffect(() => {
    if (!expanded) return;
    refreshStatusAndPortfolio();
  }, [expanded, refreshStatusAndPortfolio]);

  useEffect(() => {
    if (!expanded || !kalshi?.target_date) return;
    refreshLiveMarkets(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    expanded,
    kalshi?.target_date,
    kalshi?.total_twins,
    kalshi?.predicted_dir,
    profileId,
    timeframe,
    chainId,
    selectedEventTicker,
    effScalingMode,
    effCustomBase,
    executionMode,
    sourceMode,
    manualFiltersKey,
    dayFilter,
    consensusSizingEnabled,
  ]);

  // Optional 15-second live auto-refresh timer
  useEffect(() => {
    if (!expanded || !autoRefresh15s) return;
    const timer = window.setInterval(() => {
      refreshLiveMarkets(true);
      refreshStatusAndPortfolio();
    }, 15000);
    return () => window.clearInterval(timer);
  }, [expanded, autoRefresh15s, refreshLiveMarkets, refreshStatusAndPortfolio]);

  const parsedCustomStrike = useMemo(() => {
    const n = Number(customStrikeInput);
    return Number.isFinite(n) && n > 0 ? n : null;
  }, [customStrikeInput]);

  // When daily mode auto-anchors a stale sheet (2+ trading days behind) to live Kalshi implied spot,
  // synchronize the empirical target cards & P0 source badge automatically (unless user manually overrode P0).
  const effectiveKalshi = useMemo(() => {
    if (
      !effCustomBase &&
      liveBoard?.updated_kalshi_targets &&
      liveBoard.updated_kalshi_targets.target_date === kalshi?.target_date
    ) {
      return liveBoard.updated_kalshi_targets;
    }
    return kalshi;
  }, [kalshi, effCustomBase, liveBoard?.updated_kalshi_targets]);

  const activeConsensusSizing = useMemo(() => {
    const baseMeta: ConsensusSizingMeta | undefined =
      (liveBoard?.target_date === kalshi?.target_date ? liveBoard?.consensus_sizing : undefined) ??
      kalshi?.consensus_sizing;
    const tier: ConsensusSizingTier = (baseMeta?.tier as ConsensusSizingTier) || 'FULL';
    const rawMult = Number.isFinite(baseMeta?.raw_multiplier) ? Number(baseMeta!.raw_multiplier) : 1.0;
    const defaultRawAnchor = tier === 'CAUTIOUS' ? 50 : tier === 'CONTRARIAN' ? 100 : 60;
    const defaultRawSplit = tier === 'CAUTIOUS' ? '50/50' : tier === 'CONTRARIAN' ? '100/0' : '60/40';
    const rawAnchorPct = Number.isFinite(baseMeta?.raw_anchor_weight_pct)
      ? Number(baseMeta!.raw_anchor_weight_pct)
      : defaultRawAnchor;
    const rawSniperPct = Number.isFinite(baseMeta?.raw_sniper_weight_pct)
      ? Number(baseMeta!.raw_sniper_weight_pct)
      : 100 - rawAnchorPct;
    const effMult = consensusSizingEnabled ? rawMult : 1.0;
    const anchorWeightPct = consensusSizingEnabled ? rawAnchorPct : 60;
    const sniperWeightPct = consensusSizingEnabled ? rawSniperPct : 40;
    const rawSplitLabel = baseMeta?.raw_barbell_split_label || defaultRawSplit;
    const splitLabel = consensusSizingEnabled
      ? baseMeta?.barbell_split_label || rawSplitLabel
      : '60/40';
    const splitLabelFa = toPersianDigits(splitLabel);
    const rawBadgeText =
      baseMeta?.badge_text || 'توافق کامل ۳ از ۳ ★ · سایز ۱۰۰٪ (1.00x) · دو پوزیشنی ۶۰/۴۰';
    const effectiveBadgeText = consensusSizingEnabled
      ? baseMeta?.effective_badge_text || rawBadgeText
      : `ضریب هوشمند غیرفعال · سایز ۱۰۰٪ (1.00x) · دو پوزیشنی ۶۰/۴۰ (بدون TP)`;
    const strategyBadgeFa =
      baseMeta?.strategy_badge_fa ||
      liveBoard?.barbell_recommendation?.strategy_badge_fa ||
      DUAL_PULLBACK_BADGE_FA;

    const tierVisuals: Record<
      ConsensusSizingTier,
      { barCls: string; badgeCls: string; pillCls: string }
    > = {
      FULL: {
        barCls:
          'border-emerald-400 bg-gradient-to-l from-emerald-50/95 via-amber-50/65 to-emerald-50/80 text-emerald-950',
        badgeCls:
          'bg-gradient-to-l from-emerald-100 to-amber-100 border-emerald-400 text-emerald-950',
        pillCls: 'bg-emerald-100 border-emerald-400 text-emerald-950',
      },
      STRONG: {
        barCls: 'border-sky-400 bg-sky-50/90 text-sky-950',
        badgeCls: 'bg-sky-100 border-sky-400 text-sky-950',
        pillCls: 'bg-sky-100 border-sky-400 text-sky-950',
      },
      CAUTIOUS: {
        barCls: 'border-amber-400 bg-amber-50/90 text-amber-950',
        badgeCls: 'bg-amber-100 border-amber-400 text-amber-950',
        pillCls: 'bg-amber-100 border-amber-400 text-amber-950',
      },
      CONTRARIAN: {
        barCls: 'border-rose-400 bg-rose-50/90 text-rose-950',
        badgeCls: 'bg-rose-100 border-rose-400 text-rose-950',
        pillCls: 'bg-rose-100 border-rose-400 text-rose-950',
      },
    };
    const vis = tierVisuals[tier] || tierVisuals.FULL;

    return {
      enabled: consensusSizingEnabled,
      tier,
      voteRatioLabel: baseMeta?.vote_ratio_label || '3/3',
      source: baseMeta?.source || 'reference_consensus',
      strategyBadgeFa,
      rawMultiplier: rawMult,
      effectiveMultiplier: effMult,
      rawAnchorWeightPct: rawAnchorPct,
      rawSniperWeightPct: rawSniperPct,
      anchorWeightPct,
      sniperWeightPct,
      rawSplitLabel,
      splitLabel,
      splitLabelFa,
      rawBadgeText,
      effectiveBadgeText,
      barCls: consensusSizingEnabled
        ? vis.barCls
        : 'border-slate-300 bg-slate-100/90 text-slate-800',
      badgeCls: consensusSizingEnabled
        ? vis.badgeCls
        : 'bg-white border-slate-300 text-slate-700',
      pillCls: consensusSizingEnabled
        ? vis.pillCls
        : 'bg-slate-100 border-slate-300 text-slate-700',
    };
  }, [
    liveBoard?.target_date,
    liveBoard?.consensus_sizing,
    liveBoard?.barbell_recommendation?.strategy_badge_fa,
    kalshi?.target_date,
    kalshi?.consensus_sizing,
    consensusSizingEnabled,
  ]);

  const activeBankrollUsd = useMemo(() => {
    if (executionMode === 'live' && kalshiStatus?.connected && portfolio?.balance) {
      return Math.max(0, portfolio.balance.balance_dollars);
    }
    return Math.max(
      0,
      portfolio?.paper_summary?.available_cash_usd ??
        kalshiStatus?.paper_available_usd ??
        1000
    );
  }, [executionMode, kalshiStatus, portfolio]);

  const activeMaxOrderUsd = kalshiStatus?.max_order_usd ?? 50;

  const view = useMemo(
    () =>
      recomputeKalshiEmpiricalView(effectiveKalshi, {
        customBasePrice: effCustomBase,
        scalingMode: effScalingMode,
        strikeStep: effStrikeStep,
        customStrike: parsedCustomStrike,
      }),
    [effectiveKalshi, effCustomBase, effScalingMode, effStrikeStep, parsedCustomStrike]
  );

  useEffect(() => {
    if (view) {
      setP0Draft(String(view.base_price));
    }
  }, [view?.base_price, kalshi?.target_date, timeframe]);

  // Filter live Kalshi strikes to focused liquid/near-target band unless "show all" is toggled
  const visibleLiveMarkets = useMemo(() => {
    const mkts = liveBoard?.markets || [];
    if (showAllLiveStrikes || mkts.length <= 16) return mkts;
    const p0 = view?.base_price || liveBoard?.implied_spot_price || 0;
    const tp3Price = view?.tp3?.price || p0;
    const bandRadius = Math.max(85, Math.abs(tp3Price - p0) * 1.45);
    const recTickers = new Set<string>(
      (liveBoard?.barbell_recommendation?.legs || []).map((l) => l.ticker)
    );
    if (liveBoard?.barbell_recommendation?.safe_anchor?.ticker) {
      recTickers.add(liveBoard.barbell_recommendation.safe_anchor.ticker);
    }
    if (liveBoard?.barbell_recommendation?.sniper_leg?.ticker) {
      recTickers.add(liveBoard.barbell_recommendation.sniper_leg.ticker);
    }
    const filtered = mkts.filter((m) => {
      if (m.tags.length > 0) return true;
      if (recTickers.has(m.ticker)) return true;
      if (p0 > 0 && Math.abs(m.sort_strike - p0) <= bandRadius) return true;
      if (
        m.yes_bid_cents !== null &&
        m.yes_ask_cents !== null &&
        m.yes_bid_cents >= 2 &&
        m.yes_ask_cents <= 98
      ) {
        return true;
      }
      return false;
    });
    return filtered.length >= 6 ? filtered : mkts;
  }, [liveBoard, showAllLiveStrikes, view]);

  if (!kalshi || !view) return null;

  const isUp = kalshi.predicted_dir === 'UP';
  const isSettled =
    (kalshi.actual_dir === 'UP' || kalshi.actual_dir === 'DOWN') &&
    kalshi.actual_close_price !== null;
  const srcMeta = SOURCE_LABELS[view.base_price_source];

  const handleP0InputChange = (raw: string) => {
    setP0Draft(raw);
    const trimmed = raw.trim();
    if (!trimmed) {
      setEffCustomBase(null);
      return;
    }
    const parsed = Number(trimmed);
    if (Number.isFinite(parsed) && parsed > 0) {
      if (Math.abs(parsed - view.default_base_price) < 0.005) {
        setEffCustomBase(null);
      } else {
        setEffCustomBase(parsed);
      }
    }
  };

  const handleResetP0 = () => {
    setEffCustomBase(null);
    setP0Draft(String(view.default_base_price));
  };

  const handleSyncP0FromImpliedKalshi = () => {
    if (!liveBoard?.implied_spot_price) return;
    setEffCustomBase(liveBoard.implied_spot_price);
    setP0Draft(String(liveBoard.implied_spot_price));
    emitFeedback(
      `قیمت پایه P₀ از قیمت ضمنی تابلوی زنده کالشی ($${formatPrice(liveBoard.implied_spot_price)}) همگام‌سازی شد.`
    );
  };

  const handleCustomStepChange = (raw: string) => {
    setCustomStepDraft(raw);
    const n = Number(raw);
    if (Number.isFinite(n) && n > 0) {
      setEffStrikeStep(n);
    }
  };

  const handleToggleInlineOrderbook = async (ticker: string) => {
    if (inlineOrderbookTicker === ticker) {
      setInlineOrderbookTicker(null);
      setInlineOrderbook(null);
      return;
    }
    setInlineOrderbookTicker(ticker);
    setInlineOrderbook(null);
    try {
      const ob = await api.getKalshiOrderbook(ticker, true);
      setInlineOrderbook(ob);
    } catch (err: unknown) {
      emitFeedback(err instanceof Error ? err.message : 'خطا در دریافت اردربوک', true);
    }
  };

  const handleOpenSingleOrderModal = (
    mkt: KalshiLiveMarketRow,
    side: 'YES' | 'NO',
    action: 'buy' | 'sell' = 'buy'
  ) => {
    const rawAsk = side === 'YES' ? mkt.yes_ask_cents : mkt.no_ask_cents;
    const priceCents =
      rawAsk !== null && rawAsk >= 1 && rawAsk <= 99 ? Math.round(rawAsk) : 50;
    const fairCents = side === 'YES' ? mkt.fair_yes_cents : mkt.fair_no_cents;
    const met = side === 'YES' ? mkt.yes_metrics : mkt.no_metrics;
    const recContracts = Math.max(1, met.recommended_contracts || 1);
    const suggestedTp = Math.min(99, Math.max(priceCents + 1, Math.round(fairCents)));

    setOrderDraft({
      kind: 'single',
      ticker: mkt.ticker,
      strikeDisplay: mkt.strike_display,
      side,
      action,
      count: recContracts,
      priceCents,
      fairCents,
      enableAutoTp: action === 'buy' && fairCents > priceCents + 1,
      autoTpCents: suggestedTp,
      targetDate: kalshi.target_date,
      predictedDir: kalshi.predicted_dir,
      strikeType: mkt.strike_type,
      floorStrike: mkt.floor_strike,
      capStrike: mkt.cap_strike,
      totalTwins: mkt.total_twins,
      winTwins: side === 'YES' ? mkt.yes_win_count : mkt.no_win_count,
    });
  };

  const handleOpenPositionTpModal = (
    ticker: string,
    side: 'YES' | 'NO',
    contracts: number
  ) => {
    const matchedMkt = liveBoard?.markets?.find((m) => m.ticker === ticker);
    const fairC = matchedMkt
      ? side === 'YES'
        ? matchedMkt.fair_yes_cents
        : matchedMkt.fair_no_cents
      : 70;
    const tpDefault = Math.min(99, Math.max(5, Math.round(fairC)));
    setOrderDraft({
      kind: 'single',
      ticker,
      strikeDisplay: matchedMkt?.strike_display || ticker,
      side,
      action: 'sell',
      count: Math.max(1, contracts),
      priceCents: tpDefault,
      fairCents: fairC,
      enableAutoTp: false,
      autoTpCents: tpDefault,
      targetDate: kalshi.target_date,
      predictedDir: kalshi.predicted_dir,
    });
  };

  const handleExecuteBarbellClick = () => {
    const bb = liveBoard?.barbell_recommendation;
    if (!bb?.available) return;
    const rawPlanLegs: KalshiBarbellLeg[] =
      bb.legs && bb.legs.length > 0
        ? bb.legs
        : ([
            bb.safe_anchor,
            (bb.sniper_weight_pct ?? activeConsensusSizing.sniperWeightPct) > 0
              ? bb.sniper_leg
              : null,
          ].filter(Boolean) as KalshiBarbellLeg[]);

    const legs: BarbellLegDraft[] = [];
    for (const planLg of rawPlanLegs) {
      const ov = legOverridesByTicker[planLg.ticker] || {};
      const p = ov.priceCents ?? planLg.price_cents;
      const c = ov.count ?? planLg.contracts;
      const rawTp = ov.tpCents !== undefined ? ov.tpCents : planLg.auto_tp_cents;
      const hasTp = barbellAutoTp && rawTp !== null && rawTp !== undefined && rawTp > p;
      const clampedTp = hasTp ? Math.min(98, Math.max(p + 1, Math.round(rawTp!))) : null;
      const tpSellCnt =
        hasTp && planLg.tp_sell_contracts
          ? Math.min(c, Math.max(1, planLg.tp_sell_contracts))
          : hasTp
          ? c
          : 0;
      if (c >= 1) {
        legs.push({
          role: planLg.role,
          roleLabel: planLg.role_label,
          ticker: planLg.ticker,
          strikeDisplay: planLg.strike_display,
          side: planLg.side,
          count: Math.max(1, c),
          priceCents: Math.min(99, Math.max(1, p)),
          bidCents: planLg.bid_cents ?? null,
          currentAskCents: planLg.current_ask_cents ?? planLg.price_cents,
          targetLimitCents: planLg.target_limit_cents ?? null,
          cancelAfterEt: planLg.cancel_after_et ?? null,
          isRestingPullback: planLg.role === 'pullback_limit',
          fairCents: planLg.fair_cents,
          enableAutoTp: Boolean(hasTp),
          autoTpCents: clampedTp,
          tpSellCount: hasTp ? tpSellCnt : null,
          runnerContracts: Math.max(0, c - tpSellCnt),
          evPerDollarPct: planLg.ev_per_dollar_pct ?? null,
          strikeType: planLg.strike_type,
          floorStrike: planLg.floor_strike,
          capStrike: planLg.cap_strike,
          totalTwins: planLg.total_twins,
          winTwins: planLg.win_twins,
        });
      }
    }
    if (legs.length === 0) return;
    setOrderDraft({
      kind: 'barbell',
      targetDate: kalshi.target_date,
      predictedDir: kalshi.predicted_dir,
      splitLabel: bb.split_label || activeConsensusSizing.splitLabel,
      sizingMultiplier: bb.sizing_multiplier ?? activeConsensusSizing.effectiveMultiplier,
      consensusBadgeText: activeConsensusSizing.effectiveBadgeText,
      strategyBadgeFa: bb.strategy_badge_fa || activeConsensusSizing.strategyBadgeFa,
      legs,
    });
  };

  const handleCancelOrder = async (orderId: string, marketTicker?: string) => {
    try {
      const res = await api.cancelKalshiOrder(orderId, marketTicker);
      emitFeedback(res.message);
      refreshStatusAndPortfolio();
      refreshLiveMarkets(false);
    } catch (err: unknown) {
      emitFeedback(err instanceof Error ? err.message : 'خطا در لغو سفارش', true);
    }
  };

  const renderHitBadge = (level: KalshiTargetLevel | null, isAdverseCard = false) => {
    if (!isSettled || !level || level.hit === null) return null;
    if (level.hit) {
      return (
        <span
          className={`inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px] font-extrabold border ${
            isAdverseCard
              ? 'bg-rose-100 text-rose-800 border-rose-300'
              : 'bg-emerald-100 text-emerald-800 border-emerald-300'
          }`}
          title={`تسویه واقعی ۱۷:۰۰ اکسل: $${formatPrice(kalshi.actual_close_price)}`}
        >
          <CheckCircle2 className="h-3 w-3" />
          <span>✓ اصابت کرد</span>
        </span>
      );
    }
    return (
      <span
        className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 text-slate-600 border border-slate-300"
        title={`تسویه واقعی ۱۷:۰۰ اکسل: $${formatPrice(kalshi.actual_close_price)}`}
      >
        <XCircle className="h-3 w-3 text-slate-400" />
        <span>✕ نرسید</span>
      </span>
    );
  };

  const renderSimulatorStrikeRow = (row: KalshiStrikeRow, isCustomRow = false) => {
    const key = isCustomRow ? 'custom' : String(row.strike);
    const rawMkt = isCustomRow ? customMarketCents : marketPricesByStrike[key] || '';
    const fairForSelectedSide = edgeSide === 'YES' ? row.fair_yes_cents : row.fair_no_cents;
    const edgeCalc = computeEdgeAndQuarterKelly(fairForSelectedSide, rawMkt, {
      sizingMultiplier: activeConsensusSizing.effectiveMultiplier,
      bankrollUsd: activeBankrollUsd,
      maxOrderUsd: activeMaxOrderUsd,
    });

    const hasTp2 = row.tags.includes('TP2');
    const hasTp1 = row.tags.includes('TP1');
    const hasTp3 = row.tags.includes('TP3');
    const hasP0 = row.tags.includes('P0');
    const hasAdv = row.tags.includes('ADV');

    const rowBg = edgeCalc.isPositiveEv
      ? 'bg-emerald-50/80 hover:bg-emerald-100/60'
      : isCustomRow
      ? 'bg-sky-50/70'
      : hasTp2
      ? 'bg-amber-50/80 hover:bg-amber-100/50'
      : hasP0
      ? 'bg-slate-50/90 hover:bg-slate-100/70'
      : 'bg-white hover:bg-slate-50/80';

    const sidePassCount = edgeSide === 'YES' ? row.above_count : row.below_count;

    return (
      <tr key={key} className={`transition-colors ${rowBg}`}>
        <td className="px-2.5 py-2 whitespace-nowrap">
          <div className="flex items-center gap-1.5 flex-wrap">
            {isCustomRow ? (
              <div className="inline-flex items-center gap-1">
                <span className="text-[10px] font-extrabold text-sky-800 bg-sky-100 border border-sky-300 rounded px-1.5 py-0.5">
                  تست دلخواه
                </span>
                <span dir="ltr" className="ltr-num font-extrabold text-slate-900 text-xs">
                  ${formatPrice(row.strike)}
                </span>
              </div>
            ) : (
              <span dir="ltr" className="ltr-num font-extrabold text-slate-900 text-xs">
                ${formatPrice(row.strike)}
              </span>
            )}

            <span
              dir="ltr"
              className={`ltr-num text-[10px] font-semibold ${
                row.offset_from_p0 > 0
                  ? 'text-emerald-700'
                  : row.offset_from_p0 < 0
                  ? 'text-rose-600'
                  : 'text-slate-500'
              }`}
            >
              ({row.offset_from_p0 >= 0 ? '+' : ''}
              {row.offset_from_p0.toFixed(1)}$ · {formatSignedPct(row.offset_pct)})
            </span>

            {hasP0 && (
              <span className="rounded bg-slate-800 text-slate-100 px-1.5 py-0.2 font-mono text-[9px] font-bold">
                P₀ Center
              </span>
            )}
            {hasTp1 && (
              <span className="rounded bg-teal-100 text-teal-900 border border-teal-300 px-1.5 py-0.2 font-mono text-[9px] font-extrabold">
                ≈ TP1
              </span>
            )}
            {hasTp2 && (
              <span className="rounded bg-amber-300 text-amber-950 border border-amber-400 px-1.5 py-0.2 font-mono text-[9px] font-extrabold">
                ★ TP2
              </span>
            )}
            {hasTp3 && (
              <span className="rounded bg-indigo-100 text-indigo-900 border border-indigo-300 px-1.5 py-0.2 font-mono text-[9px] font-extrabold">
                ≈ TP3
              </span>
            )}
            {hasAdv && (
              <span className="rounded bg-rose-100 text-rose-800 border border-rose-300 px-1.5 py-0.2 font-mono text-[9px] font-bold">
                Adverse
              </span>
            )}
          </div>
        </td>

        <td className="px-2.5 py-2 text-center whitespace-nowrap">
          <div dir="ltr" className="inline-flex items-center gap-1.5 font-mono text-xs">
            <span className="font-extrabold text-slate-900">
              {sidePassCount} / {row.total_count}
            </span>
            <span className="text-[10px] text-slate-500">
              (≥K:{row.above_count} · &lt;K:{row.below_count})
            </span>
          </div>
        </td>

        <td className="px-2.5 py-2 text-center whitespace-nowrap">
          <div
            dir="ltr"
            className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 font-mono text-xs ${
              edgeSide === 'YES'
                ? 'bg-emerald-50 border border-emerald-200 font-extrabold text-emerald-900'
                : 'text-emerald-800 font-semibold'
            }`}
          >
            <span>{row.fair_yes_cents.toFixed(1)}¢</span>
            <span className="text-[10px] text-emerald-700/80">({row.prob_above.toFixed(1)}%)</span>
            {isSettled && row.actual_settled_above === true && (
              <span
                className="text-[10px] text-emerald-700 font-extrabold"
                title="در تسویه واقعی ۱۷:۰۰ بالای K بسته شد"
              >
                ✓
              </span>
            )}
          </div>
        </td>

        <td className="px-2.5 py-2 text-center whitespace-nowrap">
          <div
            dir="ltr"
            className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 font-mono text-xs ${
              edgeSide === 'NO'
                ? 'bg-rose-50 border border-rose-200 font-extrabold text-rose-900'
                : 'text-rose-800 font-semibold'
            }`}
          >
            <span>{row.fair_no_cents.toFixed(1)}¢</span>
            <span className="text-[10px] text-rose-700/80">({row.prob_below.toFixed(1)}%)</span>
            {isSettled && row.actual_settled_above === false && (
              <span
                className="text-[10px] text-rose-700 font-extrabold"
                title="در تسویه واقعی ۱۷:۰۰ زیر K بسته شد"
              >
                ✓
              </span>
            )}
          </div>
        </td>

        <td className="px-2.5 py-2 text-center whitespace-nowrap">
          <div
            dir="ltr"
            className="font-mono text-[11px] text-slate-700 flex items-center justify-center gap-1"
          >
            <span className="text-[10px] text-slate-400">
              [{row.strike}, {row.bracket_upper})
            </span>
            <span className="font-bold text-slate-800">{row.fair_bracket_cents.toFixed(1)}¢</span>
            <span className="text-[10px] text-slate-500">
              ({row.bracket_count}/{row.total_count})
            </span>
            {isSettled && row.actual_in_bracket && (
              <span className="rounded bg-amber-200 text-amber-950 px-1 text-[9px] font-extrabold">
                ★ تسویه
              </span>
            )}
          </div>
        </td>

        <td className="px-2.5 py-2 text-center whitespace-nowrap">
          <div dir="ltr" className="inline-flex items-center gap-1">
            <input
              type="number"
              min={1}
              max={99}
              step="any"
              value={rawMkt}
              onChange={(e) => {
                const v = e.target.value;
                if (isCustomRow) setCustomMarketCents(v);
                else setMarketPricesByStrike((prev) => ({ ...prev, [key]: v }));
              }}
              placeholder={`${edgeSide} ¢`}
              aria-label={`Kalshi ${edgeSide} market cents for strike ${row.strike}`}
              className="h-7 w-20 rounded border border-slate-300 bg-white px-2 font-mono text-xs font-bold text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-1 focus:ring-sky-600 text-center"
            />
            <span className="font-mono text-[11px] text-slate-400">¢</span>
          </div>
        </td>

        <td className="px-2.5 py-2 text-center whitespace-nowrap">
          {edgeCalc.valid && edgeCalc.edgeCents !== null && edgeCalc.quarterKellyPct !== null ? (
            edgeCalc.isPositiveEv ? (
              <div className="inline-flex flex-col items-center">
                <div
                  dir="ltr"
                  className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 text-white px-2.5 py-0.5 font-mono text-[11px] font-extrabold shadow-2xs"
                >
                  <span>+EV</span>
                  <span>+{edgeCalc.edgeCents.toFixed(1)}¢</span>
                  <span className="opacity-75">|</span>
                  <span>¼Kelly: {edgeCalc.quarterKellyPct.toFixed(1)}%</span>
                  {edgeCalc.recommendedContracts > 0 && (
                    <span className="rounded bg-emerald-800/80 px-1 py-0.2 text-[10px]">
                      {edgeCalc.recommendedContracts}×
                    </span>
                  )}
                </div>
                {activeConsensusSizing.effectiveMultiplier < 1.0 &&
                  (edgeCalc.rawQuarterKellyPct ?? 0) > 0 && (
                    <div
                      data-testid={`sim-raw-kelly-sub-${key}`}
                      className="text-[10px] text-slate-500 font-normal mt-0.5"
                    >
                      خام:{' '}
                      <span className="font-mono ltr-num">
                        {edgeCalc.rawQuarterKellyPct!.toFixed(1)}%
                        {edgeCalc.rawRecommendedContracts > 0
                          ? ` (${edgeCalc.rawRecommendedContracts}×)`
                          : ''}
                      </span>
                    </div>
                  )}
              </div>
            ) : (
              <div
                dir="ltr"
                className="inline-flex items-center gap-1.5 rounded-md bg-slate-100 border border-slate-300 text-slate-600 px-2 py-0.5 font-mono text-[11px] font-semibold"
              >
                <span>{edgeCalc.edgeCents.toFixed(1)}¢</span>
                <span className="text-slate-400">|</span>
                <span>0.0% (No Bet)</span>
              </div>
            )
          ) : (
            <span className="text-[11px] text-slate-400">قیمت ¢ وارد کنید</span>
          )}
        </td>
      </tr>
    );
  };

  const dailySeriesLabel = liveBoard?.daily_series || 'KXGOLDD';
  const weeklySeriesLabel = liveBoard?.weekly_series || 'KXGOLDW';
  const bbRec = liveBoard?.barbell_recommendation;
  const openPaperCount = portfolio?.paper_summary?.open_trades_count ?? 0;
  const openLivePositionsCount = portfolio?.positions?.length ?? 0;
  const restingLiveOrdersCount = portfolio?.resting_orders?.length ?? 0;

  return (
    <section
      data-testid="kalshi-target-ladder-panel"
      className="rounded-xl border border-slate-200 bg-white shadow-xs overflow-hidden"
    >
      {/* Header / Collapsible Summary Bar */}
      <div
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        data-testid={`collapsible-toggle-${storageKeyPrefix}_panel`}
        onClick={toggleOuterPanel}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            toggleOuterPanel();
          }
        }}
        className="px-3.5 py-2.5 bg-gradient-to-l from-slate-50 via-amber-50/40 to-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 cursor-pointer hover:bg-amber-50/60 transition-colors select-none"
      >
        <div className="flex flex-wrap items-center gap-2">
          <span
            className="inline-flex items-center justify-center h-5 w-5 rounded border border-slate-300 bg-white text-slate-700 shrink-0"
            title={expanded ? 'بستن کشویی پنل کالشی (▲)' : 'باز کردن کشویی پنل کالشی (▼)'}
          >
            {expanded ? (
              <ChevronUp className="h-3.5 w-3.5" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" />
            )}
          </span>
          <Target className="h-4 w-4 text-amber-600 shrink-0" />
          <h3 className="text-xs sm:text-sm font-extrabold text-slate-900">
            {titlePrefix ? `${titlePrefix} · ` : ''}
            تارگت پرایس ۳ پله‌ای باربل و تابلوی زنده استرایک ۱۷:۰۰ کالشی (Kalshi Trade API v2)
          </h3>

          <span
            dir="ltr"
            className={`inline-flex items-center gap-1 rounded px-2 py-0.5 font-mono text-[11px] font-extrabold ${
              isUp
                ? 'bg-emerald-100 text-emerald-800 border border-emerald-300'
                : 'bg-rose-100 text-rose-800 border border-rose-300'
            }`}
          >
            {isUp ? <TrendingUp className="h-3 w-3" /> : <TrendingDown className="h-3 w-3" />}
            <span>{kalshi.predicted_dir}</span>
          </span>

          <span className="inline-flex items-center gap-1 rounded bg-sky-50 border border-sky-200 px-2 py-0.5 text-[10px] font-bold text-sky-900">
            <ShieldCheck className="h-3 w-3 text-sky-600" />
            <span>
              <span className="ltr-num">N={kalshi.total_twins}</span> همزاد بدون نشت (
              <span className="ltr-num">Date &lt; {kalshi.target_date}</span>)
            </span>
          </span>

          <span
            className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10px] font-extrabold ${activeConsensusSizing.pillCls}`}
            title={activeConsensusSizing.effectiveBadgeText}
          >
            <span className="ltr-num font-mono">
              {activeConsensusSizing.effectiveMultiplier.toFixed(2)}x
            </span>
            <span>·</span>
            <span>باربل {activeConsensusSizing.splitLabelFa}</span>
          </span>

          {view.tp2 && (
            <div
              dir="ltr"
              className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 text-amber-300 px-2.5 py-0.5 font-mono text-[11px] font-extrabold"
            >
              <span>P₀: ${formatPrice(view.base_price)}</span>
              <span className="text-slate-500">➔</span>
              <span>
                TP2 ★ ${formatPrice(view.tp2.price)} ({formatSignedPct(view.tp2.pct)})
              </span>
            </div>
          )}
        </div>

        <div className="flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
          {isSettled && (
            <span className="rounded bg-slate-100 border border-slate-300 px-2 py-0.5 text-[11px] font-bold text-slate-800 inline-flex items-center gap-1">
              <span>تسویه واقعی ۱۷:۰۰:</span>
              <span className="ltr-num font-extrabold">
                ${formatPrice(kalshi.actual_close_price)}
              </span>
            </span>
          )}
          <button
            type="button"
            onClick={toggleOuterPanel}
            className="h-7 px-2.5 rounded-md border border-slate-300 bg-white hover:bg-slate-50 text-[11px] font-bold text-slate-700 inline-flex items-center gap-1"
          >
            <span>{expanded ? 'بستن پنل کالشی ▲' : 'بازکردن تارگت و استرایک کالشی ▼'}</span>
          </button>
        </div>
      </div>

      {expanded && (
        <div className="p-3.5 space-y-3.5">
          {/* 0. Kalshi Live Header Bar (Status, 15s Auto-Refresh, Account Modal, Wallet/Paper Balance & DRY-RUN / LIVE Safety Switch) */}
          <div
            data-testid="kalshi-live-header-bar"
            className="rounded-xl border border-slate-300 bg-gradient-to-l from-slate-900 via-slate-800 to-slate-900 text-white p-2.5 flex flex-wrap items-center justify-between gap-2.5 text-xs"
          >
            {/* Left/Right Group 1: Live Board Badge + Refresh + Account Modal Button */}
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 font-bold text-[11px] border ${
                  liveBoard?.market_board_status === 'offline'
                    ? 'bg-amber-950/80 border-amber-500/60 text-amber-200'
                    : 'bg-emerald-950/80 border-emerald-500/60 text-emerald-200'
                }`}
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    liveBoard?.market_board_status === 'offline'
                      ? 'bg-amber-400'
                      : 'bg-emerald-400 animate-pulse'
                  }`}
                />
                <span>
                  {liveBoard?.market_board_status === 'offline'
                    ? 'تابلوی کالشی آفلاین (شبیه‌ساز فعال)'
                    : `تابلوی زنده کالشی متصل (${dailySeriesLabel} / ${weeklySeriesLabel})`}
                </span>
              </span>

              <button
                type="button"
                onClick={() => {
                  refreshLiveMarkets(true);
                  refreshStatusAndPortfolio();
                }}
                disabled={loadingBoard}
                data-testid="kalshi-live-refresh-btn"
                className="h-7 px-2.5 rounded-lg bg-slate-700 hover:bg-slate-600 border border-slate-600 text-[11px] font-bold inline-flex items-center gap-1 disabled:opacity-50"
              >
                <RefreshCw className={`h-3 w-3 ${loadingBoard ? 'animate-spin' : ''}`} />
                <span>رفرش زنده</span>
              </button>

              <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-300 cursor-pointer select-none px-1.5">
                <input
                  type="checkbox"
                  checked={autoRefresh15s}
                  onChange={(e) => setAutoRefresh15s(e.target.checked)}
                  className="accent-emerald-500"
                />
                <span>۱۵ثانیه خودکار</span>
              </label>

              <button
                type="button"
                onClick={() => setAccountModalOpen(true)}
                data-testid="kalshi-open-account-modal-btn"
                className="h-7 px-2.5 rounded-lg bg-amber-400 hover:bg-amber-300 text-slate-950 text-[11px] font-extrabold inline-flex items-center gap-1 shadow-2xs"
              >
                <KeyRound className="h-3.5 w-3.5" />
                <span>
                  تنظیمات حساب Kalshi API
                  {kalshiStatus?.connected ? ` (${kalshiStatus.key_type})` : ''}
                </span>
              </button>
            </div>

            {/* Group 2: Live Balance / Paper Bankroll Telemetry */}
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              {kalshiStatus?.connected && portfolio?.balance ? (
                <div className="inline-flex flex-wrap items-center gap-2 rounded-lg bg-slate-800/90 border border-slate-600 px-2.5 py-1">
                  <span>
                    موجودی نقد:{' '}
                    <b className="font-mono text-emerald-300 ltr-num">
                      ${portfolio.balance.balance_dollars.toFixed(2)}
                    </b>
                  </span>
                  <span className="text-slate-600">|</span>
                  <span>
                    ارزش پورتفو:{' '}
                    <b className="font-mono text-amber-300 ltr-num">
                      ${portfolio.balance.portfolio_value_dollars.toFixed(2)}
                    </b>
                  </span>
                  <span className="text-slate-600">|</span>
                  <span>
                    پوزیشن باز طلا:{' '}
                    <b className="font-mono text-sky-300 ltr-num">{portfolio.gold_positions_count}</b>
                  </span>
                </div>
              ) : (
                <div className="inline-flex flex-wrap items-center gap-2 rounded-lg bg-slate-800/90 border border-slate-600 px-2.5 py-1">
                  <span>
                    موجودی کاغذی Dry-Run:{' '}
                    <b className="font-mono text-emerald-300 ltr-num">
                      $
                      {(
                        portfolio?.paper_summary?.available_cash_usd ??
                        kalshiStatus?.paper_available_usd ??
                        1000
                      ).toFixed(2)}
                    </b>
                  </span>
                  {openPaperCount > 0 && (
                    <>
                      <span className="text-slate-600">|</span>
                      <span>
                        پوزیشن کاغذی باز:{' '}
                        <b className="font-mono text-amber-300 ltr-num">{openPaperCount}</b>
                      </span>
                    </>
                  )}
                </div>
              )}

              {/* Group 3: Execution Safety Mode Switch (DRY-RUN vs LIVE) */}
              <div
                data-testid="kalshi-execution-mode-switch"
                className="inline-flex rounded-lg bg-slate-950 border border-slate-700 p-0.5"
              >
                <button
                  type="button"
                  data-testid="kalshi-mode-dryrun-btn"
                  onClick={() => setExecutionMode('dry_run')}
                  className={`px-2.5 py-1 rounded-md text-[11px] font-extrabold inline-flex items-center gap-1 transition ${
                    executionMode === 'dry_run'
                      ? 'bg-emerald-600 text-white shadow-2xs'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>DRY-RUN (کاغذی امن)</span>
                </button>
                <button
                  type="button"
                  data-testid="kalshi-mode-live-btn"
                  disabled={!kalshiStatus?.connected}
                  onClick={() => {
                    if (kalshiStatus?.connected) setExecutionMode('live');
                  }}
                  title={
                    kalshiStatus?.connected
                      ? 'ارسال سفارش واقعی به حساب متصل کالشی (با پنجره تایید)'
                      : 'برای فعال‌سازی حالت LIVE ابتدا کلید Kalshi API را در تنظیمات حساب متصل کنید'
                  }
                  className={`px-2.5 py-1 rounded-md text-[11px] font-extrabold inline-flex items-center gap-1 transition ${
                    executionMode === 'live'
                      ? 'bg-rose-600 text-white shadow-2xs'
                      : kalshiStatus?.connected
                      ? 'text-amber-300 hover:text-white'
                      : 'text-slate-600 cursor-not-allowed'
                  }`}
                >
                  <Zap className="h-3.5 w-3.5" />
                  <span>LIVE (واقعی)</span>
                </button>
              </div>
            </div>
          </div>

          {panelFeedback && (
            <div
              className={`rounded-lg px-3 py-2 text-xs font-bold border flex items-center justify-between ${
                panelFeedback.isError
                  ? 'bg-rose-50 border-rose-300 text-rose-900'
                  : 'bg-emerald-50 border-emerald-300 text-emerald-900'
              }`}
            >
              <span>{panelFeedback.msg}</span>
              <button
                type="button"
                onClick={() => setPanelFeedback(null)}
                className="text-slate-400 hover:text-slate-700 px-1"
              >
                ×
              </button>
            </div>
          )}

          {/* 1. Top Control Bar: Base Price P0 + Sync from Implied Kalshi + Scaling Mode + Strike Step */}
          <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-slate-200 bg-slate-50/90 p-2.5 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-extrabold text-slate-800">قیمت پایه ۱۷:۰۰ (P₀ $):</span>
              <input
                dir="ltr"
                type="number"
                step="0.1"
                min={0.01}
                value={p0Draft}
                onChange={(e) => handleP0InputChange(e.target.value)}
                data-testid="kalshi-p0-input"
                className="h-7 w-28 rounded-md border border-amber-400 bg-white px-2 font-mono text-xs font-extrabold text-slate-900 focus:outline-none focus:ring-1 focus:ring-amber-500"
              />

              <span className={`rounded border px-2 py-0.5 text-[10px] font-bold ${srcMeta.badgeClass}`}>
                {srcMeta.text}
                {view.base_price_source === 'latest_settled_close' && kalshi.latest_settled_date
                  ? ` (${kalshi.latest_settled_date})`
                  : ''}
              </span>

              {liveBoard?.implied_spot_price && (
                <button
                  type="button"
                  onClick={handleSyncP0FromImpliedKalshi}
                  data-testid="kalshi-sync-implied-p0-btn"
                  className="h-7 px-2 rounded-md border border-emerald-300 bg-emerald-50 hover:bg-emerald-100 text-[11px] font-bold text-emerald-900 inline-flex items-center gap-1"
                  title={`پر کردن قیمت پایه P₀ از قیمت ضمنی تابلوی زنده کالشی (${liveBoard.implied_spot_event || ''})`}
                >
                  <Radio className="h-3 w-3 text-emerald-600" />
                  <span>
                    P₀ ضمنی کالشی:{' '}
                    <b className="font-mono ltr-num">${formatPrice(liveBoard.implied_spot_price)}</b>
                  </span>
                </button>
              )}

              {view.base_price_source === 'user_override' && (
                <button
                  type="button"
                  onClick={handleResetP0}
                  data-testid="kalshi-reset-p0-btn"
                  className="h-7 px-2 rounded-md border border-slate-300 bg-white hover:bg-slate-100 text-[11px] font-bold text-slate-700 inline-flex items-center gap-1"
                  title={`بازگشت به مقدار پیش‌فرض اکسل ($${formatPrice(view.default_base_price)})`}
                >
                  <RotateCcw className="h-3 w-3" />
                  <span>پیش‌فرض اکسل</span>
                </button>
              )}
            </div>

            <div className="inline-flex rounded-lg border border-slate-300 bg-white p-0.5 text-[11px]">
              <button
                type="button"
                data-testid="kalshi-mode-pct-btn"
                onClick={() => setEffScalingMode('pct')}
                className={`px-2.5 py-1 rounded-md font-bold transition-colors ${
                  effScalingMode === 'pct'
                    ? 'bg-slate-900 text-amber-300 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                مقیاس درصدی (Return_Pct ★ پیشنهادی)
              </button>
              <button
                type="button"
                data-testid="kalshi-mode-dollar-btn"
                onClick={() => setEffScalingMode('dollar')}
                className={`px-2.5 py-1 rounded-md font-bold transition-colors ${
                  effScalingMode === 'dollar'
                    ? 'bg-slate-900 text-amber-300 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                تغییر دلاری خام (Price_Change)
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-1">
              <span className="text-[11px] font-bold text-slate-600 ml-1">گام شبیه‌ساز:</span>
              {PRESET_STEPS.map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => {
                    setCustomStepDraft('');
                    setEffStrikeStep(st);
                  }}
                  className={`h-7 px-2 rounded border font-mono text-[11px] font-extrabold transition ${
                    Math.abs(effStrikeStep - st) < 1e-6 && !customStepDraft
                      ? 'bg-sky-700 text-white border-sky-700'
                      : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
                  }`}
                >
                  ${st}
                </button>
              ))}
              <input
                dir="ltr"
                type="number"
                min={0.05}
                step="any"
                value={customStepDraft}
                onChange={(e) => handleCustomStepChange(e.target.value)}
                placeholder="دلخواه $"
                title="گام استرایک دلخواه (متناسب با GOLD / SILVER / BTC)"
                className="h-7 w-18 rounded border border-slate-300 bg-white px-1.5 font-mono text-[11px] font-bold text-slate-800 focus:outline-none focus:ring-1 focus:ring-sky-600"
              />
            </div>
          </div>

          {/* 1B. Consensus-Scaled Strategy 4 Adaptive Hybrid & Free-Roll Bar */}
          <div
            data-testid="kalshi-consensus-sizing-bar"
            className={`rounded-xl border px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs transition-colors ${activeConsensusSizing.barCls}`}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span
                data-testid="kalshi-strategy4-badge"
                className="inline-flex items-center rounded-lg bg-slate-900 text-amber-300 border border-amber-500/60 px-2.5 py-1 font-extrabold text-[11px] shadow-2xs"
              >
                {activeConsensusSizing.strategyBadgeFa}
              </span>

              <label className="inline-flex items-center gap-1.5 font-extrabold cursor-pointer select-none rounded-lg border border-slate-300/80 bg-white/95 px-2.5 py-1 text-slate-900 shadow-2xs">
                <input
                  type="checkbox"
                  checked={consensusSizingEnabled}
                  onChange={(e) => handleToggleConsensusSizing(e.target.checked)}
                  data-testid="kalshi-consensus-sizing-toggle"
                  className="accent-emerald-600 h-3.5 w-3.5"
                />
                <span>ضریب سایز هوشمند توافق</span>
              </label>

              <span
                data-testid="kalshi-consensus-sizing-badge"
                className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 font-extrabold text-[11px] shadow-2xs ${activeConsensusSizing.badgeCls}`}
              >
                <span>{activeConsensusSizing.effectiveBadgeText}</span>
              </span>

              {!consensusSizingEnabled && activeConsensusSizing.rawMultiplier < 1.0 && (
                <span className="text-[11px] text-slate-600 font-semibold">
                  (در صورت فعال‌سازی:{' '}
                  <span className="font-mono ltr-num">
                    {activeConsensusSizing.rawMultiplier.toFixed(2)}x
                  </span>{' '}
                  · هیبرید {toPersianDigits(activeConsensusSizing.rawSplitLabel)})
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold">
              <span className="rounded bg-white/90 border border-slate-300/80 px-2 py-0.5 text-slate-700">
                ضریب سایز فعلی:{' '}
                <b className="font-mono ltr-num text-slate-950">
                  {activeConsensusSizing.effectiveMultiplier.toFixed(2)}x
                </b>
              </span>
              <span className="rounded bg-white/90 border border-slate-300/80 px-2 py-0.5 text-slate-700">
                چینش پله‌ها:{' '}
                <b className="text-slate-950">
                  هیبرید {activeConsensusSizing.splitLabelFa} (بازه ۱۴¢ تا ۶۲¢)
                </b>
              </span>
              <span className="text-[10px] text-slate-600">
                (رتبه‌بندی کوانت بر پایه EV/$ و خروج Free-Roll)
              </span>
            </div>
          </div>

          {/* 2. Row of 4 Empirical Barbell Summary Cards */}
          {kalshi.total_twins === 0 || !view.tp1 || !view.tp2 || !view.tp3 ? (
            <div className="rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-xs text-amber-900 font-semibold">
              برای ترکیب فیلتر فعلی هیچ ردیف تسویه‌شده‌ای با شرط{' '}
              <span dir="ltr" className="font-mono">
                Date &lt; {kalshi.target_date}
              </span>{' '}
              در دیتابیس یافت نشد.
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-2.5">
              {/* Card 1: TP1 · Conservative Anchor (P25) */}
              <div
                data-testid="kalshi-card-tp1"
                className="rounded-xl border border-teal-200 bg-teal-50/55 p-3 flex flex-col justify-between gap-2"
              >
                <div className="flex items-start justify-between gap-1.5">
                  <div>
                    <div className="text-xs font-extrabold text-teal-950">TP1 · لنگر امن (P25)</div>
                    <div className="text-[10px] text-teal-800/85 mt-0.5">
                      در ۷۵٪ روزهای هم‌جهت ({kalshi.aligned_count} ردیف) لمس شده
                    </div>
                  </div>
                  {renderHitBadge(view.tp1)}
                </div>

                <div dir="ltr" className="flex items-baseline justify-between gap-2 pt-1">
                  <span className="ltr-num text-lg sm:text-xl font-extrabold text-teal-950">
                    ${formatPrice(view.tp1.price)}
                  </span>
                  <span
                    className={`ltr-num text-xs font-extrabold ${
                      view.tp1.delta >= 0 ? 'text-emerald-700' : 'text-rose-700'
                    }`}
                  >
                    {formatSignedPct(view.tp1.pct)} ({formatSignedUsd(view.tp1.delta)})
                  </span>
                </div>

                <div className="pt-1.5 border-t border-teal-200/70 flex items-center justify-between text-[10px] text-teal-900/90">
                  <span>مرجع اکسل:</span>
                  <button
                    type="button"
                    disabled={!onSelectRefDate}
                    onClick={() => onSelectRefDate && onSelectRefDate(view.tp1!.ref_date)}
                    dir="ltr"
                    className={`font-mono font-bold ${
                      onSelectRefDate ? 'hover:underline text-sky-800 cursor-pointer' : ''
                    }`}
                  >
                    {view.tp1.ref_date} ({formatSignedPct(view.tp1.ref_return_pct)} /{' '}
                    {formatSignedUsd(view.tp1.ref_price_change)})
                  </button>
                </div>
              </div>

              {/* Card 2: TP2 · Primary 17:00 Median Settlement (P50) */}
              <div
                data-testid="kalshi-card-tp2"
                className={`rounded-xl border-2 p-3 flex flex-col justify-between gap-2 shadow-xs ${
                  isUp
                    ? 'border-emerald-500 bg-gradient-to-b from-emerald-50/90 to-amber-50/50'
                    : 'border-rose-500 bg-gradient-to-b from-rose-50/85 to-amber-50/50'
                }`}
              >
                <div className="flex items-start justify-between gap-1.5">
                  <div>
                    <div className="text-xs font-extrabold text-slate-950 flex items-center gap-1">
                      <span className="rounded bg-amber-400 text-slate-950 px-1.5 py-0.2 font-mono text-[10px]">
                        ★ TP2
                      </span>
                      <span>تارگت میانه ۱۷:۰۰ (Median)</span>
                    </div>
                    <div className="text-[10px] text-slate-700 mt-0.5 font-medium">
                      محتمل‌ترین نقطه تسویه ۱۷:۰۰ (مقاوم به پرت خبری)
                    </div>
                  </div>
                  {renderHitBadge(view.tp2)}
                </div>

                <div dir="ltr" className="flex items-baseline justify-between gap-2 pt-1">
                  <span className="ltr-num text-xl sm:text-2xl font-extrabold text-slate-950">
                    ${formatPrice(view.tp2.price)}
                  </span>
                  <span
                    className={`ltr-num text-xs font-extrabold ${
                      view.tp2.delta >= 0 ? 'text-emerald-700' : 'text-rose-700'
                    }`}
                  >
                    {formatSignedPct(view.tp2.pct)} ({formatSignedUsd(view.tp2.delta)})
                  </span>
                </div>

                <div className="pt-1.5 border-t border-slate-300/70 flex items-center justify-between text-[10px] text-slate-800">
                  <span className="font-semibold">مرجع اکسل:</span>
                  <button
                    type="button"
                    disabled={!onSelectRefDate}
                    onClick={() => onSelectRefDate && onSelectRefDate(view.tp2!.ref_date)}
                    dir="ltr"
                    className={`font-mono font-extrabold ${
                      onSelectRefDate ? 'hover:underline text-sky-900 cursor-pointer' : ''
                    }`}
                  >
                    {view.tp2.ref_date} ({formatSignedPct(view.tp2.ref_return_pct)} /{' '}
                    {formatSignedUsd(view.tp2.ref_price_change)})
                  </button>
                </div>
              </div>

              {/* Card 3: TP3 · Sniper Stretch (P75) */}
              <div
                data-testid="kalshi-card-tp3"
                className="rounded-xl border border-indigo-200 bg-indigo-50/55 p-3 flex flex-col justify-between gap-2"
              >
                <div className="flex items-start justify-between gap-1.5">
                  <div>
                    <div className="text-xs font-extrabold text-indigo-950 flex items-center gap-1">
                      <Crosshair className="h-3.5 w-3.5 text-indigo-700" />
                      <span>TP3 · اسنایپر باربل (P75)</span>
                    </div>
                    <div className="text-[10px] text-indigo-900/80 mt-0.5">
                      شکار استرایک‌های دور و ارزان کالشی
                      {view.best_twin ? ` · سقف: $${formatPrice(view.best_twin.price)}` : ''}
                    </div>
                  </div>
                  {renderHitBadge(view.tp3)}
                </div>

                <div dir="ltr" className="flex items-baseline justify-between gap-2 pt-1">
                  <span className="ltr-num text-lg sm:text-xl font-extrabold text-indigo-950">
                    ${formatPrice(view.tp3.price)}
                  </span>
                  <span
                    className={`ltr-num text-xs font-extrabold ${
                      view.tp3.delta >= 0 ? 'text-emerald-700' : 'text-rose-700'
                    }`}
                  >
                    {formatSignedPct(view.tp3.pct)} ({formatSignedUsd(view.tp3.delta)})
                  </span>
                </div>

                <div className="pt-1.5 border-t border-indigo-200/70 flex items-center justify-between text-[10px] text-indigo-950/90">
                  <span>مرجع اکسل:</span>
                  <button
                    type="button"
                    disabled={!onSelectRefDate}
                    onClick={() => onSelectRefDate && onSelectRefDate(view.tp3!.ref_date)}
                    dir="ltr"
                    className={`font-mono font-bold ${
                      onSelectRefDate ? 'hover:underline text-sky-800 cursor-pointer' : ''
                    }`}
                  >
                    {view.tp3.ref_date} ({formatSignedPct(view.tp3.ref_return_pct)} /{' '}
                    {formatSignedUsd(view.tp3.ref_price_change)})
                  </button>
                </div>
              </div>

              {/* Card 4: Adverse Bound */}
              {view.adverse_bound && (
                <div
                  data-testid="kalshi-card-adverse"
                  className={`rounded-xl border p-3 flex flex-col justify-between gap-2 ${
                    view.adverse_bound.is_pure_fallback
                      ? 'border-emerald-200 bg-emerald-50/40'
                      : 'border-rose-200 bg-rose-50/55'
                  }`}
                >
                  <div className="flex items-start justify-between gap-1.5">
                    <div>
                      <div className="text-xs font-extrabold text-slate-900 flex items-center gap-1">
                        <ShieldAlert
                          className={`h-3.5 w-3.5 ${
                            view.adverse_bound.is_pure_fallback
                              ? 'text-emerald-700'
                              : 'text-rose-600'
                          }`}
                        />
                        <span>مرز خلاف‌جهت (Adverse)</span>
                      </div>
                      <div className="text-[10px] text-slate-600 mt-0.5">
                        {view.adverse_bound.is_pure_fallback
                          ? 'زیرمجموعه ۱۰۰٪ خالص (۰ مخالف) · کف هم‌جهت'
                          : `میانه ${view.adverse_bound.adverse_count} ردیف مخالف در زیرمجموعه`}
                      </div>
                    </div>
                    {renderHitBadge(view.adverse_bound, !view.adverse_bound.is_pure_fallback)}
                  </div>

                  <div dir="ltr" className="flex items-baseline justify-between gap-2 pt-1">
                    <span className="ltr-num text-lg sm:text-xl font-extrabold text-slate-900">
                      ${formatPrice(view.adverse_bound.price)}
                    </span>
                    <span
                      className={`ltr-num text-xs font-extrabold ${
                        view.adverse_bound.delta >= 0 ? 'text-emerald-700' : 'text-rose-700'
                      }`}
                    >
                      {formatSignedPct(view.adverse_bound.pct)} (
                      {formatSignedUsd(view.adverse_bound.delta)})
                    </span>
                  </div>

                  <div className="pt-1.5 border-t border-slate-200/80 flex items-center justify-between text-[10px] text-slate-700">
                    <span>مرجع اکسل:</span>
                    <span dir="ltr" className="font-mono font-bold">
                      {view.adverse_bound.ref_date} (
                      {formatSignedPct(view.adverse_bound.ref_return_pct)} /{' '}
                      {formatSignedUsd(view.adverse_bound.ref_price_change)})
                    </span>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 3. Strike Source 2-Tab Switcher: Live Kalshi Board vs Excel Simulator Ladder */}
          {kalshi.total_twins > 0 && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
                <div className="inline-flex rounded-xl border border-slate-300 bg-slate-100 p-0.5 text-xs">
                  <button
                    type="button"
                    data-testid="kalshi-tab-live-board"
                    onClick={() => {
                      setUserPickedTab(true);
                      setBoardTab('live_board');
                    }}
                    className={`px-3 py-1.5 rounded-lg font-extrabold inline-flex items-center gap-1.5 transition ${
                      boardTab === 'live_board'
                        ? 'bg-slate-900 text-amber-300 shadow-xs'
                        : 'text-slate-700 hover:text-slate-950'
                    }`}
                  >
                    <Radio className="h-3.5 w-3.5" />
                    <span>
                      {isWeekly
                        ? `تابلوی زنده هفتگی کالشی (${weeklySeriesLabel} تسویه جمعه ۱۷:۰۰)`
                        : `تابلوی زنده کالشی (${dailySeriesLabel} روزانه ۱۷:۰۰ | ${weeklySeriesLabel} هفتگی)`}
                    </span>
                    {liveBoard?.markets && liveBoard.markets.length > 0 && (
                      <span className="rounded bg-amber-400/20 text-amber-300 px-1.5 py-0.2 font-mono text-[10px] ltr-num">
                        {liveBoard.markets.length}
                      </span>
                    )}
                  </button>

                  <button
                    type="button"
                    data-testid="kalshi-tab-simulator"
                    onClick={() => {
                      setUserPickedTab(true);
                      setBoardTab('simulator');
                    }}
                    className={`px-3 py-1.5 rounded-lg font-extrabold inline-flex items-center gap-1.5 transition ${
                      boardTab === 'simulator'
                        ? 'bg-slate-900 text-amber-300 shadow-xs'
                        : 'text-slate-700 hover:text-slate-950'
                    }`}
                  >
                    <Calculator className="h-3.5 w-3.5" />
                    <span>نردبان شبیه‌ساز اکسل ($5/$10/$25)</span>
                  </button>
                </div>

                {/* Quick 1-Click Open Kalshi Event Switcher Pills */}
                {liveBoard?.open_events && liveBoard.open_events.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    <span className="text-slate-500 font-bold">
                      {isWeekly ? 'رویدادهای باز هفتگی کالشی:' : 'رویدادهای باز امروز کالشی:'}
                    </span>
                    {liveBoard.open_events.map((ev) => {
                      const isCurrent =
                        liveBoard.active_event?.event_ticker === ev.event_ticker;
                      const needsWeekly = Boolean(ev.requires_weekly_mode && !isWeekly);
                      return (
                        <button
                          key={ev.event_ticker}
                          type="button"
                          data-testid={`kalshi-open-event-btn-${ev.event_ticker}`}
                          onClick={() => {
                            if (needsWeekly && onSwitchTimeframe) {
                              onSwitchTimeframe('weekly', ev.settlement_date || undefined);
                              return;
                            }
                            setSelectedEventTicker(ev.event_ticker);
                            setUserPickedTab(true);
                            setBoardTab('live_board');
                          }}
                          title={
                            needsWeekly
                              ? 'قرارداد چندروزه هفتگی — کلیک برای سوییچ مستقیم به حالت هفتگی WEEKLY'
                              : undefined
                          }
                          className={`px-2.5 py-1 rounded-lg border font-mono text-[11px] font-extrabold inline-flex items-center gap-1 transition ${
                            isCurrent
                              ? 'bg-emerald-600 text-white border-emerald-700 shadow-2xs'
                              : needsWeekly
                              ? 'bg-indigo-50 hover:bg-indigo-100 text-indigo-900 border-indigo-300'
                              : 'bg-emerald-50 hover:bg-emerald-100 text-emerald-900 border-emerald-300'
                          }`}
                        >
                          {needsWeekly && <span className="font-sans text-[10px]">📆 WEEKLY:</span>}
                          <span className="ltr-num">{ev.event_ticker}</span>
                          {ev.settlement_date && (
                            <span className="text-[10px] opacity-85 ltr-num">
                              ({ev.settlement_date})
                            </span>
                          )}
                        </button>
                      );
                    })}
                    {selectedEventTicker && (
                      <button
                        type="button"
                        onClick={() => setSelectedEventTicker(null)}
                        className="px-2 py-1 rounded border border-slate-300 bg-white text-[10px] font-bold text-slate-600 hover:bg-slate-50"
                      >
                        تطبیق خودکار هدف
                      </button>
                    )}
                  </div>
                )}
              </div>

              {/* TAB 1: LIVE KALSHI MARKET BOARD + BARBELL 70/30 EXECUTION CARD */}
              {boardTab === 'live_board' && (
                <div data-testid="kalshi-live-board-view" className="space-y-3">
                  {/* Event Status / Horizon Protection Banner */}
                  {liveBoard?.market_board_message && (
                    <div
                      data-testid="kalshi-board-status-banner"
                      className={`rounded-xl border px-3 py-2.5 text-xs flex flex-wrap items-center justify-between gap-2 ${
                        liveBoard.market_board_status === 'horizon_mismatch_use_weekly'
                          ? 'bg-indigo-50/95 border-indigo-300 text-indigo-950'
                          : liveBoard.active_event?.is_open
                          ? 'bg-emerald-50/70 border-emerald-200 text-emerald-950'
                          : 'bg-amber-50/80 border-amber-200 text-amber-950'
                      }`}
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-bold">{liveBoard.market_board_message}</span>
                        {liveBoard.active_event && (
                          <a
                            href={liveBoard.active_event.kalshi_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 rounded bg-white border border-slate-300 px-2 py-0.5 font-mono text-[11px] font-extrabold text-sky-800 hover:underline ltr-num"
                          >
                            <span>{liveBoard.active_event.event_ticker}</span>
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>

                      {!liveBoard.active_event?.is_open && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          {(liveBoard.market_board_status === 'horizon_mismatch_use_weekly' ||
                            liveBoard.suggest_switch_timeframe === 'weekly') &&
                            onSwitchTimeframe && (
                              <button
                                type="button"
                                data-testid="kalshi-switch-to-weekly-btn"
                                onClick={() =>
                                  onSwitchTimeframe(
                                    'weekly',
                                    liveBoard.blocked_weekly_event?.settlement_date || undefined
                                  )
                                }
                                className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white font-extrabold text-[11px] shadow-xs"
                              >
                                📆 سوییچ فوری به حالت هفتگی (WEEKLY · {weeklySeriesLabel})
                              </button>
                            )}
                          {liveBoard.open_events?.find((e) => !e.requires_weekly_mode) && (
                            <button
                              type="button"
                              onClick={() => {
                                const compat = liveBoard.open_events.find(
                                  (e) => !e.requires_weekly_mode
                                );
                                if (compat) setSelectedEventTicker(compat.event_ticker);
                              }}
                              className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-[11px]"
                            >
                              سوییچ به تابلوی باز سازگار (
                              {
                                liveBoard.open_events.find((e) => !e.requires_weekly_mode)
                                  ?.event_ticker
                              }
                              )
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              setUserPickedTab(true);
                              setBoardTab('simulator');
                            }}
                            className="px-2.5 py-1 rounded-lg bg-white border border-slate-300 text-slate-800 font-bold text-[11px]"
                          >
                            مشاهده نردبان شبیه‌ساز اکسل
                          </button>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Dynamic Consensus-Scaled DUAL_ATM_PULLBACK_V1 One-Click Execution Card */}
                  {bbRec?.available && ((bbRec.legs && bbRec.legs.length > 0) || bbRec.safe_anchor || bbRec.sniper_leg) && (() => {
                    const bbSniperPct =
                      bbRec.sniper_weight_pct ?? activeConsensusSizing.sniperWeightPct;
                    const planLegs: KalshiBarbellLeg[] =
                      bbRec.legs && bbRec.legs.length > 0
                        ? bbRec.legs
                        : ([
                            bbRec.safe_anchor,
                            bbSniperPct > 0 ? bbRec.sniper_leg : null,
                          ].filter(Boolean) as KalshiBarbellLeg[]);
                    const bbSplitFa = toPersianDigits(
                      bbRec.split_label || activeConsensusSizing.splitLabel
                    );
                    const bbMult =
                      bbRec.sizing_multiplier ?? activeConsensusSizing.effectiveMultiplier;
                    const stratBadge =
                      bbRec.strategy_badge_fa || activeConsensusSizing.strategyBadgeFa;
                    const gridColsCls =
                      planLegs.length >= 3
                        ? 'grid-cols-1 lg:grid-cols-3'
                        : 'grid-cols-1 lg:grid-cols-2';

                    const resolveLiveLeg2Badge = (lg: KalshiBarbellLeg, effPrc: number) => {
                      const expEt = lg.cancel_after_et || '11:30';
                      if (executionMode === 'live' && kalshiStatus?.connected) {
                        const livePos = (portfolio?.positions || []).find(
                          (p) => p.ticker === lg.ticker && p.side === lg.side && p.contracts > 0
                        );
                        const liveRest = (portfolio?.resting_orders || []).find(
                          (o) =>
                            o.ticker === lg.ticker &&
                            String(o.action || '').toLowerCase() === 'buy' &&
                            o.remaining_count > 0
                        );
                        if (livePos && !liveRest) {
                          return {
                            text: 'FILLED در پولبک',
                            cls: 'bg-emerald-100 text-emerald-950 border-emerald-400',
                          };
                        }
                        if (liveRest) {
                          return {
                            text: `RESTING @ ${liveRest.price_cents ?? effPrc}¢ تا ${expEt} ET`,
                            cls: 'bg-amber-100 text-amber-950 border-amber-400',
                          };
                        }
                      } else {
                        const matchingPaper = (portfolio?.paper_trades || []).find(
                          (pt) =>
                            pt.ticker === lg.ticker &&
                            pt.side === lg.side &&
                            (pt.target_date === kalshi.target_date || !pt.target_date) &&
                            (pt.barbell_leg === 'pullback_limit' || pt.status === 'resting' || pt.status === 'canceled')
                        );
                        if (matchingPaper) {
                          if (matchingPaper.status === 'open' || matchingPaper.status === 'settled') {
                            return {
                              text: 'FILLED در پولبک',
                              cls: 'bg-emerald-100 text-emerald-950 border-emerald-400',
                            };
                          }
                          if (matchingPaper.status === 'canceled') {
                            return {
                              text: 'CANCELED 11:30',
                              cls: 'bg-slate-200 text-slate-700 border-slate-300',
                            };
                          }
                          if (matchingPaper.status === 'resting') {
                            return {
                              text: `RESTING @ ${matchingPaper.price_cents}¢ تا ${expEt} ET`,
                              cls: 'bg-amber-100 text-amber-950 border-amber-400',
                            };
                          }
                        }
                      }
                      return {
                        text: `RESTING @ ${effPrc}¢ تا ${expEt} ET`,
                        cls: 'bg-amber-100 text-amber-950 border-amber-400',
                      };
                    };

                    return (
                      <CollapsibleBox
                        storageKey={`${storageKeyPrefix}_barbell_70_30`}
                        testId="kalshi-barbell-execution-card"
                        defaultExpanded={true}
                        className="rounded-xl border-2 border-amber-400 bg-gradient-to-l from-amber-50/90 via-white to-emerald-50/50 shadow-2xs overflow-hidden"
                        headerClassName="px-3 py-2.5 bg-amber-50/70 hover:bg-amber-100/60 transition-colors"
                        bodyClassName="p-3 border-t border-amber-300/70 space-y-2.5"
                        icon={<Sparkles className="h-4 w-4 text-amber-600" />}
                        title={
                          <span>
                            پیشنهاد خودکار دو پوزیشنی {bbSplitFa} از تابلوی زنده کالشی (هم‌جهت با
                            سیگنال <span className="font-mono">{kalshi.predicted_dir}</span> ➔ خرید{' '}
                            <span className="font-mono">{bbRec.side}</span> · بدون TP)
                          </span>
                        }
                        summaryPills={
                          <>
                            <span
                              data-testid="kalshi-active-strategy-badge"
                              className="px-2 py-0.5 rounded bg-slate-900 text-amber-300 text-[10px] font-extrabold"
                            >
                              {stratBadge}
                            </span>
                            <span
                              className={`px-2 py-0.5 rounded border text-[10px] font-extrabold ${activeConsensusSizing.pillCls}`}
                            >
                              <span className="font-mono ltr-num">{bbMult.toFixed(2)}x</span> ·{' '}
                              نسبت {bbSplitFa}
                            </span>
                            {planLegs.map((pl) => (
                              <span
                                key={pl.ticker}
                                className={`px-2 py-0.5 rounded border font-mono font-bold ltr-num ${
                                  pl.role === 'atm_50' || pl.role === 'safe_anchor'
                                    ? 'bg-teal-100 text-teal-950 border-teal-300'
                                    : pl.role === 'pullback_limit'
                                    ? 'bg-amber-100 text-amber-950 border-amber-400'
                                    : pl.role === 'accelerator'
                                    ? 'bg-sky-100 text-sky-950 border-sky-300'
                                    : 'bg-indigo-100 text-indigo-950 border-indigo-300'
                                }`}
                              >
                                {toPersianDigits(pl.weight_pct)}٪: {pl.ticker} @{' '}
                                {pl.role === 'pullback_limit' ? `Limit ${pl.price_cents}¢` : `${pl.price_cents}¢`}
                              </span>
                            ))}
                            {bbSniperPct === 0 && planLegs.length === 1 && (
                              <span className="px-2 py-0.5 rounded bg-rose-100 text-rose-900 border border-rose-300 text-[10px] font-extrabold">
                                ۰٪ پله پولبک (دفاعی ۱۰۰/۰)
                              </span>
                            )}
                          </>
                        }
                        headerRight={
                          <div className="flex flex-wrap items-center gap-2 text-[11px]">
                            <span className="rounded border border-indigo-300 bg-indigo-50 px-2 py-0.5 text-[10px] font-extrabold text-indigo-950">
                              🔒 بدون TP · تسویه ۱۷:۰۰ ($0 کارمزد خروج)
                            </span>

                            <button
                              type="button"
                              onClick={handleExecuteBarbellClick}
                              data-testid="kalshi-execute-barbell-btn"
                              className={`px-3 py-1 rounded-lg font-extrabold text-white inline-flex items-center gap-1.5 shadow-xs ${
                                executionMode === 'live'
                                  ? 'bg-rose-600 hover:bg-rose-700'
                                  : 'bg-slate-900 hover:bg-slate-800 text-amber-300'
                              }`}
                            >
                              <Zap className="h-3.5 w-3.5" />
                              <span>
                                {executionMode === 'live'
                                  ? `بررسی و اجرای دو پوزیشنی (${planLegs.length} پله · LIVE)`
                                  : `اجرای دو پوزیشنی (${planLegs.length} پله · Dry-Run)`}
                              </span>
                            </button>
                          </div>
                        }
                      >
                        {/* Consensus Sizing Strip inside Barbell Card */}
                        <div
                          data-testid="kalshi-barbell-consensus-strip"
                          className={`rounded-lg border px-2.5 py-2 flex flex-wrap items-center justify-between gap-2 text-[11px] ${activeConsensusSizing.barCls}`}
                        >
                          <div className="flex flex-wrap items-center gap-2">
                            <label className="inline-flex items-center gap-1.5 font-extrabold cursor-pointer select-none rounded border border-slate-300 bg-white px-2 py-0.5 text-slate-900">
                              <input
                                type="checkbox"
                                checked={consensusSizingEnabled}
                                onChange={(e) => handleToggleConsensusSizing(e.target.checked)}
                                data-testid="kalshi-barbell-consensus-toggle"
                                className="accent-emerald-600 h-3.5 w-3.5"
                              />
                              <span>ضریب سایز هوشمند توافق</span>
                            </label>
                            <span
                              data-testid="kalshi-barbell-consensus-badge"
                              className={`inline-flex items-center rounded border px-2 py-0.5 font-extrabold ${activeConsensusSizing.badgeCls}`}
                            >
                              {activeConsensusSizing.effectiveBadgeText}
                            </span>
                          </div>

                          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                            {typeof bbRec.signal_win_prob_q === 'number' && (
                              <span className="rounded bg-white/95 border border-emerald-300 px-2 py-0.5 text-emerald-950 ltr-num">
                                q={(bbRec.signal_win_prob_q * 100).toFixed(1)}%
                              </span>
                            )}
                            {bbRec.recommended_budget_usd !== undefined && (
                              <span className="rounded bg-white/95 border border-slate-300 px-2 py-0.5 text-slate-800">
                                بودجه سبد:{' '}
                                <b className="text-slate-950 ltr-num">
                                  ${bbRec.recommended_budget_usd.toFixed(2)}
                                </b>
                                {bbMult < 1.0 &&
                                  bbRec.raw_budget_usd !== undefined &&
                                  bbRec.raw_budget_usd > 0 && (
                                    <span className="text-[10px] text-slate-500 mr-1.5">
                                      (خام: ${bbRec.raw_budget_usd.toFixed(2)})
                                    </span>
                                  )}
                              </span>
                            )}
                            <span className="rounded bg-white/95 border border-slate-300 px-2 py-0.5 text-slate-700 ltr-num">
                              سقف مجاز: ${activeMaxOrderUsd.toFixed(2)}
                            </span>
                          </div>
                        </div>

                        <div className={`grid ${gridColsCls} gap-2.5 text-xs`}>
                          {planLegs.map((lg) => {
                            const isPullbackLeg = lg.role === 'pullback_limit';
                            const ov = legOverridesByTicker[lg.ticker] || {};
                            const effCnt = ov.count ?? lg.contracts;
                            const effPrc = ov.priceCents ?? lg.price_cents;
                            const effTp = ov.tpCents !== undefined ? ov.tpCents : lg.auto_tp_cents;
                            const liveMet = computeKalshiFeeAdjustedMetrics({
                              fairCents: lg.fair_cents,
                              priceCents: effPrc,
                              contracts: effCnt,
                              isMaker: isPullbackLeg,
                            });
                            const cEff = effPrc / 100 + liveMet.activeFeeDollars / Math.max(1, effCnt);
                            const evPct =
                              typeof lg.ev_per_dollar_pct === 'number' &&
                              effPrc === lg.price_cents &&
                              effCnt === lg.contracts
                                ? lg.ev_per_dollar_pct
                                : cEff > 0
                                ? ((lg.fair_cents / 100 - cEff) / cEff) * 100
                                : 0;
                            const tpSellCnt =
                              barbellAutoTp && effTp !== null && effTp !== undefined
                                ? Math.min(effCnt, Math.max(1, lg.tp_sell_contracts ?? effCnt))
                                : 0;
                            const leg2Badge = isPullbackLeg ? resolveLiveLeg2Badge(lg, effPrc) : null;
                            const borderCls =
                              lg.role === 'atm_50' || lg.role === 'safe_anchor'
                                ? 'border-teal-300 bg-teal-50/50'
                                : isPullbackLeg
                                ? 'border-amber-400 bg-amber-50/55'
                                : lg.role === 'accelerator'
                                ? 'border-sky-300 bg-sky-50/50'
                                : 'border-indigo-300 bg-indigo-50/50';
                            return (
                              <div
                                key={lg.ticker}
                                className={`rounded-xl border p-2.5 space-y-2 ${borderCls}`}
                              >
                                <div className="flex items-center justify-between gap-2 flex-wrap">
                                  <span className="font-extrabold text-slate-900">
                                    {lg.role_label} ({toPersianDigits(lg.weight_pct)}٪)
                                  </span>
                                  <div className="flex items-center gap-1 flex-wrap">
                                    {leg2Badge && (
                                      <span
                                        data-testid="kalshi-leg2-live-status-badge"
                                        className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-extrabold ltr-num ${leg2Badge.cls}`}
                                      >
                                        {leg2Badge.text}
                                      </span>
                                    )}
                                    <span className="rounded bg-emerald-600 text-white px-1.5 py-0.5 font-mono text-[10px] font-extrabold ltr-num">
                                      EV/$: {evPct >= 0 ? '+' : ''}
                                      {evPct.toFixed(1)}%
                                    </span>
                                    <span className="font-mono font-bold text-[11px] bg-white border border-slate-300 rounded px-2 py-0.5 ltr-num">
                                      {lg.ticker} ({lg.strike_display})
                                    </span>
                                  </div>
                                </div>

                                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                                  <div className="flex items-center gap-1.5 flex-wrap">
                                    <span className="text-slate-600">تعداد:</span>
                                    <input
                                      dir="ltr"
                                      type="number"
                                      min={1}
                                      step={1}
                                      value={effCnt}
                                      onChange={(e) =>
                                        setLegOverridesByTicker((prev) => ({
                                          ...prev,
                                          [lg.ticker]: {
                                            ...prev[lg.ticker],
                                            count: Math.max(1, Math.floor(Number(e.target.value) || 1)),
                                          },
                                        }))
                                      }
                                      className="h-6 w-16 rounded border border-slate-300 bg-white px-1.5 font-mono font-bold text-center"
                                    />
                                    {bbMult < 1.0 &&
                                      lg.raw_contracts !== undefined &&
                                      lg.raw_contracts > 0 && (
                                        <span className="text-[10px] text-slate-500 font-normal">
                                          (خام:{' '}
                                          <span className="font-mono ltr-num">
                                            {lg.raw_contracts}×
                                          </span>
                                          )
                                        </span>
                                      )}
                                    <span className="text-slate-600">
                                      {isPullbackLeg ? 'لیمیت ¢:' : 'قیمت ¢:'}
                                    </span>
                                    <input
                                      dir="ltr"
                                      type="number"
                                      min={1}
                                      max={99}
                                      step={1}
                                      value={effPrc}
                                      onChange={(e) =>
                                        setLegOverridesByTicker((prev) => ({
                                          ...prev,
                                          [lg.ticker]: {
                                            ...prev[lg.ticker],
                                            priceCents: Math.min(
                                              99,
                                              Math.max(1, Math.round(Number(e.target.value) || 1))
                                            ),
                                          },
                                        }))
                                      }
                                      className="h-6 w-14 rounded border border-slate-300 bg-white px-1 font-mono font-bold text-center"
                                    />
                                    {isPullbackLeg && lg.current_ask_cents && (
                                      <span className="text-[10px] font-mono text-amber-900 ltr-num">
                                        (مظنه فعلی: {lg.bid_cents ?? '—'}¢/{lg.current_ask_cents}¢)
                                      </span>
                                    )}
                                  </div>

                                  <div className="font-mono ltr-num text-[11px] font-bold text-slate-800">
                                    Fair:{lg.fair_cents.toFixed(0)}¢ ({lg.win_twins}/
                                    {lg.total_twins}) · Net:
                                    {liveMet.netEdgeCents >= 0 ? '+' : ''}
                                    {liveMet.netEdgeCents.toFixed(1)}¢ ·{' '}
                                    {isPullbackLeg ? 'Committed' : 'Cost'}:$
                                    {liveMet.totalCostDollars.toFixed(2)} (
                                    {isPullbackLeg ? 'MakerFee' : 'Fee'}:$
                                    {liveMet.activeFeeDollars.toFixed(2)})
                                  </div>
                                </div>

                                <div className="pt-1 border-t border-slate-200/80 flex flex-wrap items-center justify-between gap-1 text-[10px] font-bold">
                                  {tpSellCnt > 0 && effTp !== null && effTp !== undefined ? (
                                    <span className="text-amber-900">
                                      🎯 فروش محافظ سود: {tpSellCnt}× @ {effTp}¢
                                    </span>
                                  ) : isPullbackLeg ? (
                                    <span className="text-amber-950">
                                      ⏳ سفارش استراحت‌کننده Resting Maker · انقضای خودکار{' '}
                                      {lg.cancel_after_et || '11:30'} ET · بدون TP
                                    </span>
                                  ) : (
                                    <span className="text-teal-950">
                                      🔒 ورود فوری ATM (~۵۰¢) · بدون TP · نگهداری تا ۱۷:۰۰ ET
                                    </span>
                                  )}
                                  <span className="rounded bg-indigo-100 text-indigo-950 border border-indigo-300 px-1.5 py-0.2 font-mono ltr-num">
                                    No-TP: {effCnt}× → $1.00 ($0 Exit Fee)
                                  </span>
                                </div>
                              </div>
                            );
                          })}

                          {bbSniperPct === 0 && planLegs.length === 1 && (
                            <div
                              data-testid="kalshi-barbell-contrarian-zero-sniper"
                              className="rounded-xl border border-rose-300 bg-rose-50/70 p-2.5 flex flex-col justify-center gap-1 text-[11px] text-rose-950"
                            >
                              <div className="font-extrabold">
                                پله ۲ پولبک (۰٪ — غیرفعال در حالت خلاف اجماع مرجع ⛔)
                              </div>
                              <div className="text-rose-800 font-medium">
                                ۰ قرارداد لیمیت پولبک · ۱۰۰٪ بودجه دفاعی تعدیل‌شده (
                                <span className="font-mono ltr-num">0.25x</span>) صرفاً روی پله ۱
                                ATM (~۵۰¢) متمرکز شده است.
                              </div>
                            </div>
                          )}
                        </div>
                      </CollapsibleBox>
                    );
                  })()}

                  {/* Live Kalshi Strikes Table */}
                  {liveBoard?.markets && liveBoard.markets.length > 0 && (
                    <CollapsibleBox
                      storageKey={`${storageKeyPrefix}_strikes_table`}
                      defaultExpanded={true}
                      bodyClassName="p-0 border-t border-slate-200"
                      icon={<Radio className="h-4 w-4 text-emerald-700" />}
                      title={
                        <span>
                          استرایک‌های واقعی کالشی · تطبیق مستقیم با{' '}
                          <span className="font-mono ltr-num">N={kalshi.total_twins}</span> همزاد اکسل
                        </span>
                      }
                      summaryPills={
                        <>
                          {liveBoard.active_event?.event_ticker && (
                            <span className="px-2 py-0.5 rounded bg-slate-900 text-amber-300 font-mono font-bold ltr-num">
                              {liveBoard.active_event.event_ticker}
                            </span>
                          )}
                          <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-900 border border-emerald-200 font-mono font-bold ltr-num">
                            {visibleLiveMarkets.length}/{liveBoard.markets.length} استرایک
                          </span>
                          <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 border border-slate-200 font-mono ltr-num">
                            {kalshi.up_twins}U + {kalshi.down_twins}D
                          </span>
                        </>
                      }
                      headerRight={
                        <div className="flex flex-wrap items-center gap-2">
                          <div className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white p-0.5 text-[11px]">
                            <span className="px-1.5 text-slate-600 font-bold">سمت نمایش Net Edge:</span>
                            <button
                              type="button"
                              onClick={() => setEdgeSide('YES')}
                              className={`px-2 py-0.5 rounded font-extrabold ${
                                edgeSide === 'YES'
                                  ? 'bg-emerald-600 text-white'
                                  : 'text-slate-600 hover:text-slate-900'
                              }`}
                            >
                              YES
                            </button>
                            <button
                              type="button"
                              onClick={() => setEdgeSide('NO')}
                              className={`px-2 py-0.5 rounded font-extrabold ${
                                edgeSide === 'NO'
                                  ? 'bg-rose-600 text-white'
                                  : 'text-slate-600 hover:text-slate-900'
                              }`}
                            >
                              NO
                            </button>
                          </div>

                          {liveBoard.markets.length > visibleLiveMarkets.length ||
                          showAllLiveStrikes ? (
                            <button
                              type="button"
                              onClick={() => setShowAllLiveStrikes((v) => !v)}
                              className="px-2.5 py-1 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-[11px] font-bold text-slate-700"
                            >
                              {showAllLiveStrikes
                                ? 'فقط استرایک‌های نزدیک قیمت / نقدشونده'
                                : `نمایش همه استرایک‌ها (${liveBoard.markets.length})`}
                            </button>
                          ) : null}
                        </div>
                      }
                    >
                      <div className="overflow-x-auto">
                        <table className="w-full text-xs text-right border-collapse" dir="rtl">
                          <thead className="bg-slate-100 border-b border-slate-200 text-slate-700 text-[11px] font-extrabold">
                            <tr>
                              <th className="px-2.5 py-2 text-right">تیکر رسمی و استرایک کالشی</th>
                              <th className="px-2 py-2 text-center text-emerald-800">
                                YES Bid / Ask
                              </th>
                              <th className="px-2 py-2 text-center text-rose-800">NO Bid / Ask</th>
                              <th className="px-2 py-2 text-center">حجم</th>
                              <th className="px-2.5 py-2 text-center">
                                ارزش منصفانه اکسل ({edgeSide} · x/N)
                              </th>
                              <th className="px-2.5 py-2 text-center">
                                کارمزد، Net Edge و EV/$ ({edgeSide})
                              </th>
                              <th className="px-2.5 py-2 text-center">
                                <span dir="ltr" className="ltr-num">
                                  ¼Kelly %
                                </span>{' '}
                                (قرارداد پیشنهادی)
                              </th>
                              <th className="px-2.5 py-2 text-center">ثبت سریع سفارش</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {visibleLiveMarkets.map((mkt) => {
                              const sideMet =
                                edgeSide === 'YES' ? mkt.yes_metrics : mkt.no_metrics;
                              const fairSideCents =
                                edgeSide === 'YES' ? mkt.fair_yes_cents : mkt.fair_no_cents;
                              const winSideCnt =
                                edgeSide === 'YES' ? mkt.yes_win_count : mkt.no_win_count;
                              const matchedPlanLeg = (bbRec?.legs || []).find(
                                (l) => l.ticker === mkt.ticker
                              );
                              const isAnchor =
                                matchedPlanLeg?.role === 'atm_50' ||
                                matchedPlanLeg?.role === 'safe_anchor' ||
                                (!bbRec?.legs && bbRec?.safe_anchor?.ticker === mkt.ticker);
                              const isPullbackLeg = matchedPlanLeg?.role === 'pullback_limit';
                              const isAccel = matchedPlanLeg?.role === 'accelerator';
                              const rowSniperPct =
                                bbRec?.sniper_weight_pct ?? activeConsensusSizing.sniperWeightPct;
                              const rowAnchorPct =
                                matchedPlanLeg?.weight_pct ??
                                bbRec?.anchor_weight_pct ??
                                activeConsensusSizing.anchorWeightPct;
                              const isRunner =
                                matchedPlanLeg?.role === 'convex_runner' ||
                                (!bbRec?.legs &&
                                  rowSniperPct > 0 &&
                                  bbRec?.sniper_leg?.ticker === mkt.ticker);
                              const posNet = sideMet.is_positive_net_edge;
                              const rawKellyPct =
                                sideMet.raw_quarter_kelly_pct ?? sideMet.quarter_kelly_pct;
                              const serverMatchesToggle =
                                liveBoard.consensus_sizing_enabled === consensusSizingEnabled;
                              const adjKellyPct = serverMatchesToggle
                                ? sideMet.adjusted_quarter_kelly_pct ?? sideMet.quarter_kelly_pct
                                : Number(
                                    (
                                      rawKellyPct * activeConsensusSizing.effectiveMultiplier
                                    ).toFixed(2)
                                  );
                              const rowEffMult = serverMatchesToggle
                                ? sideMet.sizing_multiplier ??
                                  activeConsensusSizing.effectiveMultiplier
                                : activeConsensusSizing.effectiveMultiplier;
                              const rawRecContracts =
                                sideMet.raw_recommended_contracts ?? sideMet.recommended_contracts;
                              const adjRecContracts = serverMatchesToggle
                                ? sideMet.recommended_contracts
                                : consensusSizingEnabled
                                ? sideMet.recommended_contracts
                                : rawRecContracts;

                              return (
                                <React.Fragment key={mkt.ticker}>
                                  <tr
                                    className={`transition-colors ${
                                      isAnchor || isPullbackLeg || isAccel || isRunner
                                        ? 'bg-amber-50/80 hover:bg-amber-100/60'
                                        : posNet
                                        ? 'bg-emerald-50/60 hover:bg-emerald-100/50'
                                        : 'bg-white hover:bg-slate-50'
                                    }`}
                                  >
                                    {/* 1. Official Ticker & Strike + Link + Book Depth Button */}
                                    <td className="px-2.5 py-2 whitespace-nowrap">
                                      <div className="flex items-center gap-1.5 flex-wrap">
                                        <span className="font-mono font-extrabold text-slate-950 ltr-num">
                                          {mkt.strike_display}
                                        </span>
                                        <a
                                          href={mkt.kalshi_url}
                                          target="_blank"
                                          rel="noreferrer"
                                          title="مشاهده مستقیم در سایت Kalshi.com"
                                          className="inline-flex items-center gap-0.5 font-mono text-[10px] text-sky-700 hover:underline ltr-num"
                                        >
                                          <span>{mkt.ticker}</span>
                                          <ExternalLink className="h-2.5 w-2.5" />
                                        </a>
                                        <button
                                          type="button"
                                          onClick={() => handleToggleInlineOrderbook(mkt.ticker)}
                                          className="px-1.5 py-0.2 rounded border border-slate-300 bg-white hover:bg-slate-100 text-[10px] font-bold text-slate-600 inline-flex items-center gap-0.5"
                                          title="مشاهده عمق لحظه‌ای اردربوک"
                                        >
                                          <BookOpen className="h-2.5 w-2.5" />
                                          <span>بوک</span>
                                        </button>
                                        {isAnchor && (
                                          <span className="rounded bg-teal-600 text-white px-1.5 py-0.2 text-[9px] font-extrabold">
                                            ★ پله ۱ ATM ~50¢ ({toPersianDigits(rowAnchorPct)}٪)
                                          </span>
                                        )}
                                        {isPullbackLeg && (
                                          <span className="rounded bg-amber-600 text-white px-1.5 py-0.2 text-[9px] font-extrabold">
                                            ⏳ پله ۲ لیمیت پولبک @{matchedPlanLeg?.price_cents}¢ ({toPersianDigits(matchedPlanLeg?.weight_pct ?? rowSniperPct)}٪ · انقضا ۱۱:۳۰)
                                          </span>
                                        )}
                                        {isAccel && (
                                          <span className="rounded bg-sky-600 text-white px-1.5 py-0.2 text-[9px] font-extrabold">
                                            ⚡ پله ۲ Accel {toPersianDigits(matchedPlanLeg?.weight_pct ?? 30)}٪
                                          </span>
                                        )}
                                        {isRunner && (
                                          <span className="rounded bg-indigo-600 text-white px-1.5 py-0.2 text-[9px] font-extrabold">
                                            🚀 پله ۳ Runner {toPersianDigits(matchedPlanLeg?.weight_pct ?? rowSniperPct)}٪
                                          </span>
                                        )}
                                        {mkt.tags.map((tg) => (
                                          <span
                                            key={tg}
                                            className="rounded bg-amber-200 text-amber-950 px-1 py-0.2 font-mono text-[9px] font-extrabold"
                                          >
                                            ≈{tg}
                                          </span>
                                        ))}
                                        {!mkt.is_tradable && mkt.result && (
                                          <span className="rounded bg-slate-200 text-slate-800 px-1.5 py-0.2 font-mono text-[9px] font-extrabold uppercase">
                                            Settled: {mkt.result}
                                          </span>
                                        )}
                                      </div>
                                    </td>

                                    {/* 2. YES Bid / Ask */}
                                    <td className="px-2 py-2 text-center whitespace-nowrap font-mono ltr-num">
                                      <span className="text-slate-500">
                                        {formatCentsQuote(mkt.yes_bid_cents)}
                                      </span>
                                      <span className="text-slate-300 mx-0.5">/</span>
                                      <span className="font-extrabold text-emerald-800">
                                        {formatCentsQuote(mkt.yes_ask_cents)}
                                      </span>
                                    </td>

                                    {/* 3. NO Bid / Ask */}
                                    <td className="px-2 py-2 text-center whitespace-nowrap font-mono ltr-num">
                                      <span className="text-slate-500">
                                        {formatCentsQuote(mkt.no_bid_cents)}
                                      </span>
                                      <span className="text-slate-300 mx-0.5">/</span>
                                      <span className="font-extrabold text-rose-800">
                                        {formatCentsQuote(mkt.no_ask_cents)}
                                      </span>
                                    </td>

                                    {/* 4. Volume */}
                                    <td className="px-2 py-2 text-center whitespace-nowrap font-mono text-[11px] text-slate-600 ltr-num">
                                      {Math.round(mkt.volume).toLocaleString()}
                                    </td>

                                    {/* 5. Excel Twins Fair Value */}
                                    <td className="px-2.5 py-2 text-center whitespace-nowrap font-mono ltr-num">
                                      <span className="font-extrabold text-slate-950">
                                        {fairSideCents.toFixed(1)}¢
                                      </span>{' '}
                                      <span className="text-[10px] text-slate-500">
                                        ({winSideCnt}/{mkt.total_twins})
                                      </span>
                                    </td>

                                    {/* 6. Kalshi Fee, Net Edge & EV/$ */}
                                    <td className="px-2.5 py-2 text-center whitespace-nowrap font-mono ltr-num">
                                      {sideMet.valid_price && sideMet.net_edge_cents !== null ? (
                                        <div className="inline-flex flex-col items-center gap-0.5">
                                          <span
                                            className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-extrabold ${
                                              posNet
                                                ? 'bg-emerald-600 text-white'
                                                : 'bg-slate-100 text-slate-600 border border-slate-200'
                                            }`}
                                          >
                                            <span>
                                              {sideMet.net_edge_cents >= 0 ? '+' : ''}
                                              {sideMet.net_edge_cents.toFixed(1)}¢
                                            </span>
                                            <span className="text-[9px] opacity-80">
                                              (Fee:{sideMet.fee_per_contract_cents.toFixed(1)}¢)
                                            </span>
                                          </span>
                                          {typeof sideMet.ev_per_dollar_pct === 'number' && (
                                            <span
                                              className={`text-[10px] font-bold ${
                                                sideMet.ev_per_dollar_pct >= 15
                                                  ? 'text-emerald-800'
                                                  : sideMet.ev_per_dollar_pct > 0
                                                  ? 'text-amber-800'
                                                  : 'text-slate-500'
                                              }`}
                                            >
                                              EV/$: {sideMet.ev_per_dollar_pct >= 0 ? '+' : ''}
                                              {sideMet.ev_per_dollar_pct.toFixed(1)}%
                                            </span>
                                          )}
                                        </div>
                                      ) : (
                                        <span className="text-[10px] text-slate-400">بدون Ask</span>
                                      )}
                                    </td>

                                    {/* 7. Consensus-Scaled Quarter-Kelly & Recommended Contracts */}
                                    <td className="px-2.5 py-2 text-center whitespace-nowrap">
                                      {posNet ? (
                                        <div className="inline-flex flex-col items-center">
                                          <div className="inline-flex items-center gap-1 font-mono ltr-num text-[11px] font-extrabold text-emerald-900">
                                            <span>{adjKellyPct.toFixed(1)}%</span>
                                            {adjRecContracts > 0 && (
                                              <span className="rounded bg-emerald-100 border border-emerald-300 px-1.5 py-0.2 text-[10px]">
                                                {adjRecContracts}× قرارداد
                                              </span>
                                            )}
                                          </div>
                                          {rowEffMult < 1.0 && rawKellyPct > 0 && (
                                            <div
                                              data-testid={`kalshi-raw-kelly-sub-${mkt.ticker}`}
                                              className="text-[10px] text-slate-500 font-normal mt-0.5"
                                            >
                                              خام:{' '}
                                              <span className="font-mono ltr-num">
                                                {rawKellyPct.toFixed(1)}%
                                                {rawRecContracts > 0
                                                  ? ` (${rawRecContracts}×)`
                                                  : ''}
                                              </span>
                                            </div>
                                          )}
                                        </div>
                                      ) : (
                                        <span className="font-mono ltr-num text-[10px] text-slate-400">
                                          0.0%
                                        </span>
                                      )}
                                    </td>

                                    {/* 8. Quick Buy YES / Buy NO Action Buttons */}
                                    <td className="px-2.5 py-2 text-center whitespace-nowrap">
                                      <div className="inline-flex items-center gap-1">
                                        <button
                                          type="button"
                                          disabled={!mkt.is_tradable}
                                          onClick={() => handleOpenSingleOrderModal(mkt, 'YES', 'buy')}
                                          data-testid={`kalshi-buy-yes-${mkt.ticker}`}
                                          className="px-2 py-1 rounded bg-emerald-600 hover:bg-emerald-700 text-white text-[10px] font-extrabold disabled:opacity-40"
                                        >
                                          خرید YES
                                        </button>
                                        <button
                                          type="button"
                                          disabled={!mkt.is_tradable}
                                          onClick={() => handleOpenSingleOrderModal(mkt, 'NO', 'buy')}
                                          data-testid={`kalshi-buy-no-${mkt.ticker}`}
                                          className="px-2 py-1 rounded bg-rose-600 hover:bg-rose-700 text-white text-[10px] font-extrabold disabled:opacity-40"
                                        >
                                          خرید NO
                                        </button>
                                      </div>
                                    </td>
                                  </tr>

                                  {/* Inline Live Orderbook Depth Drawer */}
                                  {inlineOrderbookTicker === mkt.ticker && (
                                    <tr className="bg-slate-900 text-slate-100">
                                      <td colSpan={8} className="px-3 py-2.5">
                                        {inlineOrderbook ? (
                                          <div className="flex flex-wrap items-center justify-between gap-3 text-[11px] font-mono ltr-num">
                                            <span className="font-extrabold text-amber-300">
                                              Orderbook {inlineOrderbook.ticker}:
                                            </span>
                                            <span>
                                              YES Bids:{' '}
                                              {inlineOrderbook.yes_bids
                                                .slice(0, 4)
                                                .map((l) => `${l.price_cents}¢(${l.count})`)
                                                .join(' · ') || '—'}
                                            </span>
                                            <span>
                                              YES Asks:{' '}
                                              {inlineOrderbook.yes_asks
                                                .slice(0, 4)
                                                .map((l) => `${l.price_cents}¢(${l.count})`)
                                                .join(' · ') || '—'}
                                            </span>
                                            <span>
                                              NO Asks:{' '}
                                              {inlineOrderbook.no_asks
                                                .slice(0, 4)
                                                .map((l) => `${l.price_cents}¢(${l.count})`)
                                                .join(' · ') || '—'}
                                            </span>
                                          </div>
                                        ) : (
                                          <div className="text-[11px] text-slate-300">
                                            در حال دریافت عمق لحظه‌ای اردربوک از کالشی...
                                          </div>
                                        )}
                                      </td>
                                    </tr>
                                  )}
                                </React.Fragment>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </CollapsibleBox>
                  )}
                </div>
              )}

              {/* TAB 2: EXCEL SIMULATOR STRIKE FAIR-VALUE LADDER */}
              {boardTab === 'simulator' && (
                <CollapsibleBox
                  storageKey={`${storageKeyPrefix}_strikes_table`}
                  testId="kalshi-simulator-view"
                  defaultExpanded={true}
                  bodyClassName="p-0 border-t border-slate-200"
                  icon={<Calculator className="h-4 w-4 text-sky-700" />}
                  title="جدول نردبان شبیه‌ساز استرایک ۱۷:۰۰ کالشی (17:00 ET Strike Fair-Value Ladder)"
                  summaryPills={
                    <>
                      <span
                        dir="ltr"
                        className="rounded bg-white border border-slate-300 px-2 py-0.5 font-mono text-[10px] font-bold text-slate-700 ltr-num"
                      >
                        N = {kalshi.total_twins} ({kalshi.up_twins} UP + {kalshi.down_twins} DOWN)
                      </span>
                      <span className="rounded bg-sky-50 border border-sky-200 px-2 py-0.5 font-mono text-[10px] font-bold text-sky-900 ltr-num">
                        گام ${view.strike_step}
                      </span>
                    </>
                  }
                  headerRight={
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white p-0.5 text-[11px]">
                        <span className="px-1.5 text-slate-600 font-bold">سمت محاسبه Edge:</span>
                        <button
                          type="button"
                          data-testid="kalshi-edge-side-yes"
                          onClick={() => setEdgeSide('YES')}
                          className={`px-2 py-0.5 rounded font-extrabold transition ${
                            edgeSide === 'YES'
                              ? 'bg-emerald-600 text-white'
                              : 'text-slate-600 hover:text-slate-900'
                          }`}
                        >
                          قرارداد YES (≥ K)
                        </button>
                        <button
                          type="button"
                          data-testid="kalshi-edge-side-no"
                          onClick={() => setEdgeSide('NO')}
                          className={`px-2 py-0.5 rounded font-extrabold transition ${
                            edgeSide === 'NO'
                              ? 'bg-rose-600 text-white'
                              : 'text-slate-600 hover:text-slate-900'
                          }`}
                        >
                          قرارداد NO (&lt; K)
                        </button>
                      </div>

                      <div className="inline-flex items-center gap-1 rounded-lg border border-sky-300 bg-sky-50/70 px-2 py-0.5">
                        <span className="text-[11px] font-bold text-sky-900">
                          تست استرایک دلخواه:
                        </span>
                        <input
                          dir="ltr"
                          type="number"
                          step="any"
                          min={0.01}
                          value={customStrikeInput}
                          onChange={(e) => setCustomStrikeInput(e.target.value)}
                          placeholder={`مثلاً ${view.k_center}`}
                          data-testid="kalshi-custom-strike-input"
                          className="h-6 w-24 rounded border border-sky-300 bg-white px-1.5 font-mono text-[11px] font-bold text-slate-900 focus:outline-none focus:ring-1 focus:ring-sky-600"
                        />
                        {customStrikeInput && (
                          <button
                            type="button"
                            onClick={() => {
                              setCustomStrikeInput('');
                              setCustomMarketCents('');
                            }}
                            className="text-slate-400 hover:text-rose-600 font-bold px-1"
                            title="پاک‌کردن استرایک دلخواه"
                          >
                            ×
                          </button>
                        )}
                      </div>
                    </div>
                  }
                >
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-right border-collapse" dir="rtl">
                      <thead className="bg-slate-100 border-b border-slate-200 text-slate-700 text-[11px] font-extrabold">
                        <tr>
                          <th className="px-2.5 py-2 text-right">سطح استرایک (K)</th>
                          <th className="px-2.5 py-2 text-center">
                            عبور همزادها ({edgeSide === 'YES' ? '≥ K' : '< K'} از N)
                          </th>
                          <th className="px-2.5 py-2 text-center text-emerald-800">
                            ارزش منصفانه YES بالای K (¢ / %)
                          </th>
                          <th className="px-2.5 py-2 text-center text-rose-800">
                            ارزش منصفانه NO زیر K (¢ / %)
                          </th>
                          <th className="px-2.5 py-2 text-center">
                            داخل براکت [K , K+{view.strike_step}) (¢ / %)
                          </th>
                          <th className="px-2.5 py-2 text-center">
                            قیمت بازار کالشی ({edgeSide} ¢)
                          </th>
                          <th className="px-2.5 py-2 text-center">
                            برتری Edge (¢) و ۱/۴ کلی (Quarter-Kelly %)
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {view.custom_strike_eval &&
                          renderSimulatorStrikeRow(view.custom_strike_eval, true)}
                        {view.strike_ladder.map((stRow) =>
                          renderSimulatorStrikeRow(stRow, false)
                        )}
                      </tbody>
                    </table>
                  </div>
                </CollapsibleBox>
              )}
            </div>
          )}

          {/* 4. Collapsible Bottom Live & Dry-Run Blotter (Open Positions, Resting Orders & Paper Trades) */}
          <CollapsibleBox
            storageKey={`${storageKeyPrefix}_blotter`}
            testId="kalshi-blotter-section"
            defaultExpanded={false}
            forceExpandSeq={blotterExpandSeq}
            alwaysShowSummary
            className="rounded-xl border border-slate-200 bg-slate-50/70 overflow-hidden"
            headerClassName="px-3.5 py-2.5 hover:bg-slate-100/80 transition-colors"
            bodyClassName="p-3 border-t border-slate-200 bg-white space-y-3 text-xs"
            icon={<Briefcase className="h-4 w-4 text-slate-700" />}
            title="سبد سفارش‌ها، پوزیشن‌های باز و دفتر معاملات کاغذی (Live & Dry-Run Blotter)"
            summaryPills={
              <>
                {kalshiStatus?.connected && (
                  <>
                    <span className="rounded bg-sky-100 text-sky-900 border border-sky-300 px-2 py-0.5 text-[10px] font-bold">
                      پوزیشن باز کالشی: <span className="ltr-num">{openLivePositionsCount}</span>
                    </span>
                    <span className="rounded bg-amber-100 text-amber-900 border border-amber-300 px-2 py-0.5 text-[10px] font-bold">
                      سفارش استراحت‌کننده: <span className="ltr-num">{restingLiveOrdersCount}</span>
                    </span>
                  </>
                )}
                <span className="rounded bg-emerald-100 text-emerald-900 border border-emerald-300 px-2 py-0.5 text-[10px] font-bold">
                  معاملات کاغذی Dry-Run:{' '}
                  <span className="ltr-num">{portfolio?.paper_trades?.length ?? 0}</span>
                </span>
              </>
            }
          >
            {/* 4A. Live Open Positions (When Connected) */}
            {kalshiStatus?.connected && (
              <div className="space-y-1.5">
                <div className="font-extrabold text-slate-800">
                  پوزیشن‌های باز حساب کالشی ({openLivePositionsCount}):
                </div>
                {openLivePositionsCount === 0 ? (
                  <div className="text-[11px] text-slate-400">
                    هیچ پوزیشن تسویه‌نشده‌ای در حساب کالشی یافت نشد.
                  </div>
                ) : (
                  <div className="overflow-x-auto rounded-lg border border-slate-200">
                    <table className="w-full text-[11px] text-right" dir="rtl">
                      <thead className="bg-slate-100 font-bold text-slate-700">
                        <tr>
                          <th className="px-2.5 py-1.5">تیکر</th>
                          <th className="px-2 py-1.5 text-center">سمت</th>
                          <th className="px-2 py-1.5 text-center">تعداد</th>
                          <th className="px-2 py-1.5 text-center">ریسک ($)</th>
                          <th className="px-2 py-1.5 text-center">سود تحقق‌یافته ($)</th>
                          <th className="px-2.5 py-1.5 text-center">عملیات حد سود</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {(portfolio?.positions || []).map((pos) => (
                          <tr key={pos.ticker}>
                            <td className="px-2.5 py-1.5 font-mono font-bold ltr-num">
                              {pos.ticker}
                            </td>
                            <td className="px-2 py-1.5 text-center font-mono font-extrabold">
                              {pos.side}
                            </td>
                            <td className="px-2 py-1.5 text-center font-mono ltr-num">
                              {pos.contracts}
                            </td>
                            <td className="px-2 py-1.5 text-center font-mono ltr-num">
                              ${pos.market_exposure_dollars.toFixed(2)}
                            </td>
                            <td className="px-2 py-1.5 text-center font-mono ltr-num">
                              ${pos.realized_pnl_dollars.toFixed(2)}
                            </td>
                            <td className="px-2.5 py-1.5 text-center">
                              <button
                                type="button"
                                onClick={() =>
                                  handleOpenPositionTpModal(
                                    pos.ticker,
                                    pos.side,
                                    pos.contracts
                                  )
                                }
                                className="px-2 py-0.5 rounded bg-amber-100 hover:bg-amber-200 text-amber-950 border border-amber-300 font-bold"
                              >
                                🎯 ثبت حد سود TP
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            {/* 4B. Live Resting Orders (When Connected) */}
            {kalshiStatus?.connected && (
              <div className="space-y-1.5">
                <div className="font-extrabold text-slate-800">
                  سفارش‌های باز استراحت‌کننده در کالشی ({restingLiveOrdersCount}):
                </div>
                {restingLiveOrdersCount === 0 ? (
                  <div className="text-[11px] text-slate-400">
                    هیچ سفارش استراحت‌کننده‌ای (Resting) وجود ندارد.
                  </div>
                ) : (
                  <div className="overflow-x-auto rounded-lg border border-slate-200">
                    <table className="w-full text-[11px] text-right" dir="rtl">
                      <thead className="bg-slate-100 font-bold text-slate-700">
                        <tr>
                          <th className="px-2.5 py-1.5">تیکر</th>
                          <th className="px-2 py-1.5 text-center">عملیات / سمت</th>
                          <th className="px-2 py-1.5 text-center">قیمت</th>
                          <th className="px-2 py-1.5 text-center">باقی‌مانده</th>
                          <th className="px-2.5 py-1.5 text-center">لغو سفارش</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {(portfolio?.resting_orders || []).map((od) => (
                          <tr key={od.order_id}>
                            <td className="px-2.5 py-1.5 font-mono font-bold ltr-num">
                              {od.ticker}
                            </td>
                            <td className="px-2 py-1.5 text-center font-mono font-bold uppercase">
                              {od.action} {od.side}
                            </td>
                            <td className="px-2 py-1.5 text-center font-mono ltr-num">
                              {formatCentsQuote(od.price_cents)}
                            </td>
                            <td className="px-2 py-1.5 text-center font-mono ltr-num">
                              {od.remaining_count} / {od.initial_count}
                            </td>
                            <td className="px-2.5 py-1.5 text-center">
                              <button
                                type="button"
                                onClick={() => handleCancelOrder(od.order_id, od.ticker)}
                                className="px-2 py-0.5 rounded bg-rose-50 hover:bg-rose-100 text-rose-800 border border-rose-300 font-bold"
                              >
                                ✕ لغو سفارش
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            {/* 4C. Dry-Run Paper Trades Blotter */}
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-extrabold text-slate-800">
                  دفتر معاملات کاغذی Dry-Run ({portfolio?.paper_trades?.length ?? 0}):
                </span>
                {portfolio?.paper_summary && (
                  <div className="font-mono text-[11px] text-slate-600 ltr-num">
                    Cash: ${portfolio.paper_summary.available_cash_usd.toFixed(2)} | Open
                    Exposure: ${portfolio.paper_summary.open_exposure_usd.toFixed(2)} |
                    Realized PnL:{' '}
                    <b
                      className={
                        portfolio.paper_summary.realized_pnl_usd >= 0
                          ? 'text-emerald-700'
                          : 'text-rose-600'
                      }
                    >
                      {portfolio.paper_summary.realized_pnl_usd >= 0 ? '+' : ''}$
                      {portfolio.paper_summary.realized_pnl_usd.toFixed(2)}
                    </b>
                  </div>
                )}
              </div>

              {!portfolio?.paper_trades || portfolio.paper_trades.length === 0 ? (
                <div className="text-[11px] text-slate-400">
                  هنوز معامله کاغذی ثبت نشده است. از تابلوی زنده بالا روی «خرید YES / NO» یا «اجرای یکجای باربل» در حالت DRY-RUN کلیک کنید.
                </div>
              ) : (
                <div className="overflow-x-auto rounded-lg border border-slate-200 max-h-60">
                  <table className="w-full text-[11px] text-right" dir="rtl">
                    <thead className="bg-slate-100 font-bold text-slate-700 sticky top-0">
                      <tr>
                        <th className="px-2.5 py-1.5">تیکر / تاریخ هدف</th>
                        <th className="px-2 py-1.5 text-center">سمت</th>
                        <th className="px-2 py-1.5 text-center">تعداد × قیمت</th>
                        <th className="px-2 py-1.5 text-center">کارمزد / کل ($)</th>
                        <th className="px-2 py-1.5 text-center">Auto-TP</th>
                        <th className="px-2 py-1.5 text-center">وضعیت / سود</th>
                        <th className="px-2.5 py-1.5 text-center">عملیات</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {portfolio.paper_trades.map((tr) => (
                        <tr key={tr.order_id} className="hover:bg-slate-50">
                          <td className="px-2.5 py-1.5 font-mono ltr-num">
                            <div className="font-bold text-slate-900">{tr.ticker}</div>
                            <div className="text-[10px] text-slate-500">
                              {tr.target_date || '—'}
                              {tr.barbell_leg ? ` · ${tr.barbell_leg}` : ''}
                            </div>
                          </td>
                          <td className="px-2 py-1.5 text-center">
                            <span
                              className={`px-1.5 py-0.5 rounded font-mono font-extrabold text-[10px] ${
                                tr.side === 'YES'
                                  ? 'bg-emerald-100 text-emerald-900'
                                  : 'bg-rose-100 text-rose-900'
                              }`}
                            >
                              {tr.side}
                            </span>
                          </td>
                          <td className="px-2 py-1.5 text-center font-mono ltr-num font-bold">
                            {tr.count}× @ {tr.price_cents}¢
                          </td>
                          <td className="px-2 py-1.5 text-center font-mono ltr-num">
                            ${tr.fee_dollars.toFixed(2)} / <b>${tr.total_cost_usd.toFixed(2)}</b>
                          </td>
                          <td className="px-2 py-1.5 text-center font-mono ltr-num">
                            {tr.auto_tp_cents ? `${tr.auto_tp_cents}¢` : '—'}
                          </td>
                          <td className="px-2 py-1.5 text-center font-mono ltr-num">
                            {tr.status === 'settled' ? (
                              <span
                                className={`font-extrabold ${
                                  (tr.pnl_usd || 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'
                                }`}
                              >
                                {tr.outcome} ({(tr.pnl_usd || 0) >= 0 ? '+' : ''}$
                                {(tr.pnl_usd || 0).toFixed(2)})
                              </span>
                            ) : tr.status === 'canceled' ? (
                              <span className="text-slate-400">لغو شد</span>
                            ) : (
                              <span className="rounded bg-sky-100 text-sky-900 px-1.5 py-0.5 text-[10px] font-bold uppercase">
                                {tr.status}
                              </span>
                            )}
                          </td>
                          <td className="px-2.5 py-1.5 text-center">
                            {(tr.status === 'open' || tr.status === 'resting') && (
                              <button
                                type="button"
                                data-testid={`kalshi-cancel-paper-${tr.order_id}`}
                                onClick={() => handleCancelOrder(tr.order_id, tr.ticker)}
                                className="px-2 py-0.5 rounded bg-rose-50 hover:bg-rose-100 text-rose-800 border border-rose-300 font-bold text-[10px]"
                              >
                                ✕ لغو سفارش
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </CollapsibleBox>
        </div>
      )}

      {/* Modals */}
      <KalshiAccountModal
        isOpen={accountModalOpen}
        onClose={() => setAccountModalOpen(false)}
        status={kalshiStatus}
        onSaved={(nextStatus, msg) => {
          setKalshiStatus(nextStatus);
          if (!nextStatus.connected) setExecutionMode('dry_run');
          emitFeedback(msg);
          refreshStatusAndPortfolio();
          refreshLiveMarkets(true);
        }}
      />

      <KalshiOrderConfirmModal
        isOpen={orderDraft !== null}
        mode={executionMode}
        maxOrderUsd={kalshiStatus?.max_order_usd ?? 50}
        draft={orderDraft}
        onClose={() => setOrderDraft(null)}
        onExecuted={(msg) => {
          emitFeedback(msg);
          setBlotterExpandSeq((s) => s + 1);
          refreshStatusAndPortfolio();
          refreshLiveMarkets(false);
        }}
      />
    </section>
  );
};
