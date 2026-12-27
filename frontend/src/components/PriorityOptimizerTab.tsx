import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  CheckCircle2,
  GitMerge,
  Layers,
  Plus,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import {
  ChainStep,
  ColumnSchemaItem,
  EnsembleLeaderboardItem,
  EnsembleLeaderboardResponse,
  OptimizedChainCandidate,
  PriorityChain,
  PriorityChainSavePayload,
  PriorityChainSaveResponse,
  TimeframeMode,
} from '../types';
import { CollapsibleBox } from './CollapsibleBox';
import { ResultBadge, formatPrice } from './TableBadges';

interface Props {
  profileId: string;
  timeframe?: TimeframeMode;
  targetDate?: string;
  allColumns: ColumnSchemaItem[];
  activeChain: PriorityChain | null;
  chains: PriorityChain[];
  onSaveChain: (payload: PriorityChainSavePayload) => Promise<PriorityChainSaveResponse | void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

type EnsembleSortKey =
  | 'composite'
  | 'w1'
  | 'w2'
  | 'w3'
  | 'w4'
  | 'tp1'
  | 'pnl_1y'
  | 'confidence';

const FAMILY_BADGE_STYLES: Record<string, string> = {
  astro_power: 'bg-purple-100 text-purple-900 border-purple-300',
  bcd_channel: 'bg-sky-100 text-sky-900 border-sky-300',
  elements_prim_p: 'bg-amber-100 text-amber-950 border-amber-300',
  planets_fast_outer: 'bg-indigo-100 text-indigo-900 border-indigo-300',
  interaction: 'bg-teal-100 text-teal-900 border-teal-300',
  dom_elements: 'bg-emerald-100 text-emerald-900 border-emerald-300',
  geomancy: 'bg-fuchsia-100 text-fuchsia-900 border-fuchsia-300',
  polarity_5x5: 'bg-rose-100 text-rose-900 border-rose-300',
  calendar_ruler: 'bg-slate-200 text-slate-800 border-slate-300',
};

function stepsSignature(
  steps: ChainStep[] | undefined,
  minRows?: number,
  orderMode?: string
): string {
  if (!steps || steps.length === 0) return '';
  const stepPart = steps
    .filter((s) => s.enabled !== false)
    .map((s) => {
      const tol = Math.max(0, Number(s.tolerance || 0));
      const md = tol > 0 ? 'range' : 'exact';
      return `${s.col_key}:${md}:${tol.toFixed(4)}`;
    })
    .join('|');
  const effMin = typeof minRows === 'number' && minRows >= 1 ? minRows : 5;
  const effOrd = orderMode === 'largest_freq' ? 'largest_freq' : 'priority';
  return `${stepPart}|min:${effMin}|ord:${effOrd}`;
}

export const PriorityOptimizerTab: React.FC<Props> = ({
  profileId,
  timeframe = 'daily',
  targetDate,
  activeChain,
  chains,
  onSaveChain,
  onNotify,
}) => {
  const isWeekly = timeframe === 'weekly';
  const [minSamples, setMinSamples] = useState<number>(() => {
    const initMin = activeChain?.min_rows ?? activeChain?.min_samples;
    return typeof initMin === 'number' && initMin >= 1 ? initMin : isWeekly ? 4 : 5;
  });
  const [maxSteps, setMaxSteps] = useState<number>(isWeekly ? 5 : 6);
  const [requireDayFirst, setRequireDayFirst] = useState<boolean>(true);
  const [targetWindow, setTargetWindow] = useState<string>('composite');
  const [diversifyFamilies, setDiversifyFamilies] = useState<boolean>(true);
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [results, setResults] = useState<OptimizedChainCandidate[]>([]);
  const [metaInfo, setMetaInfo] = useState<{
    ms: number;
    candidates: number;
    windowLabels: string[];
  } | null>(null);

  // Live 6-Ensemble 4-Horizon Leaderboard state
  const [ensembleBoard, setEnsembleBoard] = useState<EnsembleLeaderboardResponse | null>(null);
  const [loadingEnsembles, setLoadingEnsembles] = useState<boolean>(false);
  const [ensembleSortBy, setEnsembleSortBy] = useState<EnsembleSortKey>('composite');

  // Reset optimizer workspace ONLY when switching timeframe (never wipe results or overwrite user minSamples on slot save!)
  useEffect(() => {
    setResults([]);
    setMetaInfo(null);
    setMinSamples(isWeekly ? 4 : 5);
    setMaxSteps(isWeekly ? 5 : 6);
    setTargetWindow('composite');
  }, [timeframe, isWeekly]);

  const disc1Id = isWeekly ? 'weekly_discovery_1' : 'daily_discovery_1';
  const disc2Id = isWeekly ? 'weekly_discovery_2' : 'daily_discovery_2';

  const disc1Sig = useMemo(() => {
    const ch = chains.find((c) => c.id === disc1Id);
    if (!ch || ch.is_empty) return '';
    return stepsSignature(ch.steps, ch.min_rows ?? ch.min_samples, ch.order_mode);
  }, [chains, disc1Id]);

  const disc2Sig = useMemo(() => {
    const ch = chains.find((c) => c.id === disc2Id);
    if (!ch || ch.is_empty) return '';
    return stepsSignature(ch.steps, ch.min_rows ?? ch.min_samples, ch.order_mode);
  }, [chains, disc2Id]);

  const refreshEnsembleLeaderboard = useCallback(async () => {
    if (!profileId) return;
    setLoadingEnsembles(true);
    try {
      const res = await api.getEnsembleLeaderboard({
        profile_id: profileId,
        timeframe,
        target_date: targetDate,
        include_self: false,
      });
      setEnsembleBoard(res);
    } catch (err: unknown) {
      onNotify(
        err instanceof Error ? err.message : 'خطا در بارگذاری جدول مقایسه ۶ فرمول توافقی',
        true
      );
    } finally {
      setLoadingEnsembles(false);
    }
  }, [profileId, timeframe, targetDate, onNotify]);

  // Auto-refresh 6-ensemble leaderboard on mount, timeframe change, targetDate change, or Discovery 1/2 updates
  useEffect(() => {
    refreshEnsembleLeaderboard();
  }, [refreshEnsembleLeaderboard, disc1Sig, disc2Sig]);

  const sortedEnsembles = useMemo<EnsembleLeaderboardItem[]>(() => {
    const arr = [...(ensembleBoard?.ensembles || [])];
    arr.sort((a, b) => {
      let diff = 0;
      if (ensembleSortBy === 'w1') diff = b.w1_win_rate - a.w1_win_rate;
      else if (ensembleSortBy === 'w2') diff = b.w2_win_rate - a.w2_win_rate;
      else if (ensembleSortBy === 'w3') diff = b.w3_win_rate - a.w3_win_rate;
      else if (ensembleSortBy === 'w4') diff = b.w4_win_rate - a.w4_win_rate;
      else if (ensembleSortBy === 'tp1') diff = b.tp1_hit_pct - a.tp1_hit_pct;
      else if (ensembleSortBy === 'pnl_1y') diff = b.pnl_1y_usd - a.pnl_1y_usd;
      else if (ensembleSortBy === 'confidence') diff = b.avg_confidence_pct - a.avg_confidence_pct;
      else diff = b.composite_score - a.composite_score;
      if (Math.abs(diff) > 1e-6) return diff;
      return b.composite_score - a.composite_score || b.tp1_hit_pct - a.tp1_hit_pct;
    });
    return arr;
  }, [ensembleBoard?.ensembles, ensembleSortBy]);

  const handleActivateEnsemble = async (item: EnsembleLeaderboardItem) => {
    await onSaveChain({ timeframe, chain_id: item.chain_id, active_chain_id: item.chain_id });
    onNotify(`فرمول توافقی «${item.name}» به عنوان فرمول اولویت فعال انتخاب شد.`);
  };

  const visibleResults = useMemo(() => {
    if (!diversifyFamilies) return results;
    const colCounts: Record<string, number> = {};
    const out: OptimizedChainCandidate[] = [];
    for (const c of results) {
      const leadKey = c.lead_col_key || c.steps[0]?.col_key || String(c.rank);
      const cur = colCounts[leadKey] || 0;
      if (cur < 2) {
        colCounts[leadKey] = cur + 1;
        out.push(c);
      }
    }
    return out;
  }, [results, diversifyFamilies]);

  const handleRunOptimizer = async () => {
    setIsRunning(true);
    const runMinRows = minSamples;
    try {
      const res = await api.runPriorityOptimizer({
        profile_id: profileId,
        timeframe,
        min_samples: runMinRows,
        min_rows: runMinRows,
        max_steps: maxSteps,
        require_day_first: isWeekly ? false : requireDayFirst,
        target_window: targetWindow,
      });
      const resolvedMin = res.min_rows ?? res.min_samples ?? runMinRows;
      setResults(
        (res.chains || []).map((c) => ({
          ...c,
          order_mode: c.order_mode || 'priority',
          min_samples: c.min_samples ?? c.min_rows ?? resolvedMin,
          min_rows: c.min_rows ?? c.min_samples ?? resolvedMin,
        }))
      );
      setMetaInfo({
        ms: res.query_ms,
        candidates: res.evaluated_candidates,
        windowLabels: res.window_labels || [],
      });
      onNotify(
        `بهینه‌سازی چندبازه Walk-Forward (${isWeekly ? 'هفتگی 13W/26W/52W/104W' : 'روزانه'}) با حداقل ${resolvedMin} ردیف روی ${res.evaluated_candidates} کاندید ۹۴ ستونی در ${res.query_ms} میلی‌ثانیه کامل شد.`
      );
    } catch (err: unknown) {
      onNotify(err instanceof Error ? err.message : 'خطا در اجرای بهینه‌ساز', true);
    } finally {
      setIsRunning(false);
    }
  };

  const normalizeCandidateSteps = (rawSteps: ChainStep[]): ChainStep[] =>
    rawSteps.map((s) => {
      const tol = Math.max(0, Number(s.tolerance || 0));
      return {
        col_key: s.col_key,
        mode: tol > 0 ? 'range' : 'exact',
        tolerance: tol > 0 ? tol : 0,
        enabled: s.enabled !== false,
        ...(s.label ? { label: s.label } : {}),
      };
    });

  const handleSaveToDiscoverySlot = async (cand: OptimizedChainCandidate, slotNum: 1 | 2) => {
    const slotId = isWeekly ? `weekly_discovery_${slotNum}` : `daily_discovery_${slotNum}`;
    const candMinRows = cand.min_rows ?? cand.min_samples ?? minSamples;
    const exactSteps = normalizeCandidateSteps(cand.steps);
    const ordMode = cand.order_mode || 'priority';

    const saved = await onSaveChain({
      timeframe,
      chain_id: slotId,
      active_chain_id: slotId,
      method_badge: isWeekly ? `WEEKLY-DISC-${slotNum}` : `DAILY-DISC-${slotNum}`,
      order_mode: ordMode,
      min_samples: candMinRows,
      min_rows: candMinRows,
      steps: exactSteps,
    });
    const verifiedMin = saved?.saved_chain?.min_rows ?? saved?.saved_chain?.min_samples ?? candMinRows;
    onNotify(
      `فرمول ردیف #${cand.rank} با حداقل ${verifiedMin} ردیف به صورت اتمیک در اسلات «🧪 فرمول کشف ${slotNum}» روی دیسک ذخیره و فعال شد.`
    );
  };

  const handleAddAsNewCustomFormula = async (cand: OptimizedChainCandidate) => {
    const candMinRows = cand.min_rows ?? cand.min_samples ?? minSamples;
    const exactSteps = normalizeCandidateSteps(cand.steps);
    await onSaveChain({
      timeframe,
      order_mode: cand.order_mode || 'priority',
      min_samples: candMinRows,
      min_rows: candMinRows,
      steps: exactSteps,
    });
    onNotify(
      `فرمول ردیف #${cand.rank} با حداقل ${candMinRows} ردیف به عنوان فرمول جدید در دیسک ذخیره و فعال شد.`
    );
  };

  const hdrW1 = isWeekly ? 'برد ۳ ماه (۱۳ هفته)' : 'برد ۱ ماه (~۲۲ روز)';
  const hdrW2 = isWeekly ? 'برد ۶ ماه (۲۶ هفته)' : 'برد ۳ ماه (~۶۵ روز)';
  const hdrW3 = isWeekly ? 'برد ۱ سال (۵۲ هفته)' : 'برد ۶ ماه (~۱۳۰ روز)';
  const hdrW4 = isWeekly ? 'برد ۲ سال (۱۰۴ هفته)' : 'برد ۱ سال (~۲۶۰ روز)';

  const ensembleSummaryPills = useMemo(() => {
    if (!sortedEnsembles.length) {
      return <span className="text-slate-500">در حال محاسبه کارنامه ۶ فرمول توافقی...</span>;
    }
    const top1 = sortedEnsembles[0];
    return (
      <>
        <span className="rounded bg-indigo-100 border border-indigo-300 text-indigo-950 px-2 py-0.5 font-mono font-extrabold ltr-num">
          #1 {top1.method_badge}: Score {top1.composite_score.toFixed(1)} · TP1 {top1.tp1_hit_pct.toFixed(1)}%
        </span>
        <span className="rounded bg-emerald-50 border border-emerald-300 text-emerald-900 px-2 py-0.5 font-mono font-bold ltr-num">
          6 فرمول · 0 حذف · {ensembleBoard?.query_ms ?? 0} ms
        </span>
      </>
    );
  }, [sortedEnsembles, ensembleBoard?.query_ms]);

  const paramsSummaryPills = (
    <>
      <span className="rounded bg-slate-900 text-amber-300 px-2 py-0.5 font-mono font-bold">
        MIN-{minSamples} · DEPTH-{maxSteps}
      </span>
      <span className="rounded bg-indigo-50 border border-indigo-200 text-indigo-900 px-2 py-0.5 font-bold">
        {isWeekly ? 'هفتگی 13W/26W/52W/104W' : 'روزانه ۴ بازه'}
      </span>
    </>
  );

  const resultsSummaryPills =
    visibleResults.length > 0 ? (
      <>
        <span className="rounded bg-emerald-100 border border-emerald-300 text-emerald-950 px-2 py-0.5 font-mono font-extrabold ltr-num">
          Top #1: {visibleResults[0].w2_win_rate ?? visibleResults[0].win_rate_3m}% (
          {visibleResults[0].w2_wins ?? visibleResults[0].wins_3m}/
          {visibleResults[0].w2_days ?? visibleResults[0].days_3m})
        </span>
        <span className="rounded bg-sky-50 border border-sky-200 text-sky-900 px-2 py-0.5 font-mono font-bold ltr-num">
          {visibleResults.length} فرمول · {metaInfo?.ms ?? 0} ms
        </span>
      </>
    ) : (
      <span className="text-slate-500">آماده اجرای جستجوی ۹۴ ستونی</span>
    );

  return (
    <div className="flex flex-col gap-3">
      {/* Box 0 (Top of Tab 4): Collapsible Live 4-Horizon Comparison of All 6 Virtual Ensemble Formulas */}
      <CollapsibleBox
        storageKey="tab4_ensemble_leaderboard"
        defaultExpanded={true}
        title="🤝 مقایسه زنده کارنامه ۴ بازه برای ۶ فرمول توافقی چندپایه (Union vs Aligned)"
        icon={<GitMerge className="h-4 w-4 text-indigo-700" />}
        summaryPills={ensembleSummaryPills}
        headerRight={
          <button
            type="button"
            onClick={refreshEnsembleLeaderboard}
            disabled={loadingEnsembles}
            className="h-7 px-2.5 rounded-md border border-indigo-200 bg-indigo-50 hover:bg-indigo-100 text-[11px] font-bold text-indigo-950 flex items-center gap-1 disabled:opacity-50"
          >
            <RefreshCw className={`h-3 w-3 ${loadingEnsembles ? 'animate-spin' : ''}`} />
            <span>بروزرسانی زنده</span>
          </button>
        }
        bodyClassName="p-3.5 border-t border-slate-200/80 space-y-2.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-2 text-slate-600">
            <span>
              ارزیابی ۱۰۰٪ Walk-Forward (<b className="font-mono">{isWeekly ? 'Week_End < Target' : 'Date < Target'}</b>) بدون نشت داده و با{' '}
              <b>پوشش ۱۰۰٪ (0 حذف)</b> روی ۶ فرمول توافقی قفل‌شده
              {ensembleBoard && (
                <>
                  {' '}
                  (تغییرات <b className="text-indigo-800">کشف ۱</b> و <b className="text-violet-800">کشف ۲</b> به‌طور خودکار در{' '}
                  <span className="font-mono font-bold">ens_ref3_*</span> اعمال می‌شوند).
                </>
              )}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-slate-50 px-2.5 h-7 text-[11px]">
              <span className="text-slate-600 font-semibold">مرتب‌سازی ۶ فرمول توافقی:</span>
              <select
                id="ensemble-leaderboard-sort"
                data-testid="ensemble-leaderboard-sort"
                value={ensembleSortBy}
                onChange={(e) => setEnsembleSortBy(e.target.value as EnsembleSortKey)}
                className="bg-transparent font-bold text-slate-900 focus:outline-none cursor-pointer"
              >
                <option value="composite">امتیاز ترکیبی ضد-Overfit (Composite ★)</option>
                <option value="w1">{hdrW1}</option>
                <option value="w2">{hdrW2}</option>
                <option value="w3">{hdrW3}</option>
                <option value="w4">{hdrW4}</option>
                <option value="tp1">اصابت تارگت امن TP1 (%)</option>
                <option value="pnl_1y">برآیند دلاری ۱ سال ($)</option>
                <option value="confidence">خلوص همزادها (Confidence %)</option>
              </select>
            </div>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 overflow-x-auto" data-testid="ensemble-leaderboard-table">
          <table className="w-full text-xs text-right" dir="rtl">
            <thead className="bg-slate-100 border-b border-slate-200 text-slate-700 font-extrabold text-[11px]">
              <tr>
                <th className="px-2.5 py-2 w-10">#</th>
                <th className="px-2.5 py-2">نام فرمول توافقی و مد استخر (Union / Aligned)</th>
                <th className="px-2 py-2 text-center whitespace-nowrap">{hdrW1}</th>
                <th className="px-2 py-2 text-center whitespace-nowrap">{hdrW2}</th>
                <th className="px-2 py-2 text-center whitespace-nowrap">{hdrW3}</th>
                <th className="px-2 py-2 text-center whitespace-nowrap">{hdrW4}</th>
                <th className="px-2 py-2 text-center whitespace-nowrap">اصابت TP1 / TP2 (%)</th>
                <th className="px-2 py-2 text-center whitespace-nowrap">خلوص / برآیند ۱سال ($)</th>
                <th className="px-2.5 py-2 text-center whitespace-nowrap">
                  سیگنال تاریخ هدف ({ensembleBoard?.target_date || targetDate || '—'})
                </th>
                <th className="px-2.5 py-2 text-center whitespace-nowrap">عملیات</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {sortedEnsembles.map((item, idx) => {
                const displayRank = idx + 1;
                const isSelected = activeChain?.id === item.chain_id;
                const tp = item.target_preview;
                return (
                  <tr
                    key={item.chain_id}
                    data-testid={`ensemble-lb-row-${item.chain_id}`}
                    className={
                      isSelected
                        ? 'bg-indigo-50/75 hover:bg-indigo-50'
                        : 'bg-white hover:bg-sky-50/40'
                    }
                  >
                    <td className="px-2.5 py-2.5 font-mono font-extrabold text-slate-600">
                      #{displayRank}
                    </td>

                    <td className="px-2.5 py-2.5 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`rounded border px-1.5 py-0.2 font-mono text-[10px] font-extrabold ${
                            item.pool_mode === 'aligned'
                              ? 'bg-teal-100 border-teal-300 text-teal-950'
                              : 'bg-sky-100 border-sky-300 text-sky-950'
                          }`}
                        >
                          {item.pool_mode === 'aligned' ? 'ALIGNED' : 'UNION'}
                        </span>
                        <span className="rounded bg-slate-900 text-amber-300 px-1.5 py-0.2 font-mono text-[10px] font-bold ltr-num">
                          Score {item.composite_score.toFixed(1)}
                        </span>
                        <span className="text-[10px] text-slate-500 font-semibold">
                          اعضا: {item.member_labels.join(' + ')}
                        </span>
                        {item.empty_discovery_slots.length > 0 && (
                          <span className="rounded bg-amber-50 border border-amber-200 text-amber-900 px-1.5 py-0.2 text-[10px] font-semibold">
                            خالی: {item.empty_discovery_slots.join('، ')}
                          </span>
                        )}
                        {isSelected && (
                          <span
                            data-testid={`ensemble-active-pill-${item.chain_id}`}
                            className="inline-flex items-center gap-0.5 rounded bg-indigo-700 text-white px-1.5 py-0.2 text-[10px] font-extrabold"
                          >
                            <CheckCircle2 className="h-3 w-3" />
                            <span>✓ فرمول فعال</span>
                          </span>
                        )}
                      </div>
                      <div className="font-bold text-slate-900 text-xs">{item.name}</div>
                    </td>

                    <td className="px-2 py-2.5 text-center font-mono font-extrabold text-emerald-700 whitespace-nowrap ltr-num">
                      {item.w1_win_rate.toFixed(1)}% ({item.w1_wins}/{item.w1_days})
                    </td>

                    <td className="px-2 py-2.5 text-center font-mono font-extrabold text-teal-800 whitespace-nowrap ltr-num">
                      {item.w2_win_rate.toFixed(1)}% ({item.w2_wins}/{item.w2_days})
                    </td>

                    <td className="px-2 py-2.5 text-center font-mono font-bold text-sky-800 whitespace-nowrap ltr-num">
                      {item.w3_win_rate.toFixed(1)}% ({item.w3_wins}/{item.w3_days})
                    </td>

                    <td className="px-2 py-2.5 text-center font-mono font-bold text-indigo-900 whitespace-nowrap ltr-num">
                      {item.w4_win_rate.toFixed(1)}% ({item.w4_wins}/{item.w4_days})
                    </td>

                    <td className="px-2 py-2.5 text-center font-mono whitespace-nowrap ltr-num">
                      <div className="font-extrabold text-amber-950">
                        TP1: {item.tp1_hit_pct.toFixed(1)}%
                      </div>
                      <div className="text-[10px] text-slate-500">
                        TP2: {item.tp2_hit_pct.toFixed(1)}%
                      </div>
                    </td>

                    <td className="px-2 py-2.5 text-center font-mono whitespace-nowrap ltr-num">
                      <div className="font-extrabold text-slate-900">
                        Conf: {item.avg_confidence_pct.toFixed(1)}% · N≈{item.avg_unique_twins.toFixed(0)}
                      </div>
                      <div
                        className={`text-[10px] font-bold ${
                          item.pnl_1y_usd >= 0 ? 'text-emerald-700' : 'text-rose-600'
                        }`}
                      >
                        1Y: {item.pnl_1y_usd >= 0 ? '+' : ''}${item.pnl_1y_usd.toFixed(1)}
                      </div>
                    </td>

                    <td className="px-2.5 py-2.5 text-center whitespace-nowrap">
                      <div className="inline-flex flex-col items-center gap-0.5">
                        <div className="inline-flex items-center gap-1">
                          <ResultBadge dir={tp.predicted_dir} />
                          <span className="rounded bg-slate-100 border border-slate-300 px-1.5 py-0.2 font-mono text-[10px] font-bold text-slate-800">
                            {tp.vote_badge}
                          </span>
                          <span dir="ltr" className="font-mono text-[10px] font-bold text-slate-600">
                            N={tp.unique_twins}
                          </span>
                        </div>
                        {tp.tp2_price !== null && (
                          <span dir="ltr" className="font-mono text-[10px] text-amber-900 font-bold">
                            TP2: ${formatPrice(tp.tp2_price)}
                          </span>
                        )}
                      </div>
                    </td>

                    <td className="px-2.5 py-2.5 text-center whitespace-nowrap">
                      <button
                        type="button"
                        data-testid={`activate-ensemble-btn-${item.chain_id}`}
                        onClick={() => handleActivateEnsemble(item)}
                        className={`px-2.5 py-1 rounded text-[10px] font-extrabold inline-flex items-center gap-1 transition shadow-2xs ${
                          isSelected
                            ? 'bg-emerald-600 text-white'
                            : 'bg-indigo-700 hover:bg-indigo-800 text-white'
                        }`}
                      >
                        <Zap className="h-3 w-3" />
                        <span>{isSelected ? '✓ فرمول فعال' : '⚡ انتخاب به عنوان فرمول فعال'}</span>
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </CollapsibleBox>

      {/* Box 1: Collapsible Optimizer Parameters & Settings */}
      <CollapsibleBox
        storageKey="tab4_optimizer_params"
        title={
          isWeekly
            ? '۱. پارامترها و تنظیمات موتور کشف چندبازه هفتگی روی ۷۹۰ هفته جمع خام (13W / 26W / 52W / 104W ↔ KXGOLDW)'
            : '۱. پارامترها و تنظیمات موتور کشف بهترین ستون‌های اولویت‌دار از ۹۴ ستون شیت (پوشش ۱۰۰٪ روزها)'
        }
        icon={<SlidersHorizontal className="h-4 w-4 text-amber-600" />}
        summaryPills={paramsSummaryPills}
        headerRight={
          <button
            type="button"
            onClick={() => onSaveChain({ reset_defaults: true })}
            className="h-7 px-2.5 rounded-md border border-slate-300 bg-white hover:bg-slate-50 text-[11px] font-semibold text-slate-700 flex items-center gap-1"
          >
            <RotateCcw className="h-3 w-3" />
            <span>
              {isWeekly ? 'بازنشانی اسلات‌های هفتگی' : 'بازنشانی اسلات‌های روزانه'}
            </span>
          </button>
        }
        bodyClassName="p-4 border-t border-slate-200/80 space-y-3"
      >
        <p className="text-xs text-slate-600 leading-relaxed">
          {isWeekly ? (
            <>
              این موتور بدون هیچ فرمول خطی یا حذف هفته، تمام ستون‌های پیش‌بین جمع خام هفتگی (
              <span className="font-mono">A..CI</span> بدون ستون ثابت <span className="font-mono">DAY</span>) را با شرط اکید{' '}
              <b className="font-mono">Week_End_Date &lt; Target</b> به‌طور هم‌زمان در ۴ افق واقعی{' '}
              <b>۱۳ هفته، ۲۶ هفته، ۵۲ هفته و ۱۰۴ هفته</b> آزمایش کرده و بر اساس پایداری چندبازه، نرخ اصابت{' '}
              <b className="font-mono">TP1</b>، برآیند دلاری ۱ ساله و خلوص همزادها رتبه‌بندی می‌کند.
            </>
          ) : (
            <>
              این موتور بدون هیچ فرمول خطی یا حذف روز، تمام ستون‌های پیش‌بین شیت ۹۴ ستونی (
              <span className="font-mono">A..CI</span>) را با شرط سخت‌گیرانه{' '}
              <b className="font-mono">Date &lt; Target</b> در ۴ افق واقعی ۱ ماه، ۳ ماه، ۶ ماه و ۱ سال آزمایش و رتبه‌بندی می‌کند.
            </>
          )}
        </p>

        <div className="flex flex-wrap items-center gap-3 pt-1">
          <div className="flex items-center gap-1.5 bg-slate-50 border border-slate-200 rounded-md px-2.5 h-8 text-xs">
            <span className="text-slate-600">
              {isWeekly ? 'حداقل هفته مشابه اکسل:' : 'حداقل ردیف مشابه اکسل:'}
            </span>
            <select
              value={minSamples}
              onChange={(e) => setMinSamples(Number(e.target.value))}
              className="bg-transparent font-mono font-extrabold text-sky-800 focus:outline-none"
            >
              <option value={3}>3 {isWeekly ? 'هفته' : 'ردیف'}</option>
              <option value={4}>4 {isWeekly ? 'هفته' : 'ردیف'}</option>
              <option value={5}>5 {isWeekly ? 'هفته' : 'ردیف'}</option>
              <option value={7}>7 {isWeekly ? 'هفته' : 'ردیف'}</option>
              <option value={10}>10 {isWeekly ? 'هفته' : 'ردیف'}</option>
            </select>
          </div>

          <div className="flex items-center gap-1.5 bg-slate-50 border border-slate-200 rounded-md px-2.5 h-8 text-xs">
            <span className="text-slate-600">حداکثر عمق اولویت:</span>
            <select
              value={maxSteps}
              onChange={(e) => setMaxSteps(Number(e.target.value))}
              className="bg-transparent font-mono font-extrabold text-sky-800 focus:outline-none"
            >
              <option value={3}>3 ستون</option>
              <option value={4}>4 ستون</option>
              <option value={5}>5 ستون</option>
              <option value={6}>6 ستون</option>
              <option value={7}>7 ستون</option>
            </select>
          </div>

          <div className="flex items-center gap-1.5 bg-slate-50 border border-slate-200 rounded-md px-2.5 h-8 text-xs">
            <span className="text-slate-600">معیار رتبه‌بندی:</span>
            <select
              id="optimizer-target-window-select"
              value={targetWindow}
              onChange={(e) => setTargetWindow(e.target.value)}
              className="bg-transparent font-bold text-slate-800 focus:outline-none"
            >
              {isWeekly ? (
                <>
                  <option value="composite">
                    ترکیبی ضد-Overfit (13W + 26W ➔ 52W ➔ 104W ➔ TP1%) ★ پیشنهادی
                  </option>
                  <option value="6m_1y">ترکیبی ۶ ماه (۲۶ هفته) + ۱ سال (۵۲ هفته)</option>
                  <option value="6m">حداکثر برد ۶ ماه (۲۶ هفته)</option>
                  <option value="1y">پایداری ۱ سال (۵۲ هفته)</option>
                  <option value="2y">پایداری ۲ سال (۱۰۴ هفته)</option>
                </>
              ) : (
                <>
                  <option value="composite">
                    ترکیبی چندبازه ضد-Overfit (1M + 3M + 6M + 1Y + TP1%) ★ پیشنهادی
                  </option>
                  <option value="1m">حداکثر برد ۱ ماه اخیر (~۲۲ روز)</option>
                  <option value="3m">پایداری ۳ ماه اخیر (~۶۵ روز)</option>
                  <option value="1y">پایداری ۱ سال اخیر (~۲۶۰ روز)</option>
                </>
              )}
            </select>
          </div>

          {!isWeekly && (
            <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-700 cursor-pointer">
              <input
                type="checkbox"
                checked={requireDayFirst}
                onChange={(e) => setRequireDayFirst(e.target.checked)}
                className="accent-sky-700"
              />
              <span>شروع با ستون DAY (هم‌روز هفته)</span>
            </label>
          )}

          <button
            id="run-priority-optimizer-btn"
            type="button"
            onClick={handleRunOptimizer}
            disabled={isRunning}
            className={`h-8 px-4 rounded-md text-white text-xs font-extrabold flex items-center gap-1.5 shadow-2xs transition disabled:opacity-50 mr-auto ${
              isWeekly ? 'bg-indigo-700 hover:bg-indigo-800' : 'bg-sky-700 hover:bg-sky-800'
            }`}
          >
            <Zap className="h-3.5 w-3.5" />
            <span>
              {isRunning
                ? 'در حال جستجوی ۴ بازه Walk-Forward روی ۹۴ ستون...'
                : isWeekly
                ? 'اجرای کشف بهترین فرمول ۹۴ ستونی هفتگی'
                : 'اجرای کشف بهترین اولویت ۹۴ ستون'}
            </span>
          </button>
        </div>
      </CollapsibleBox>

      {/* Box 2: Collapsible Discovered Priority Chains Table */}
      <CollapsibleBox
        storageKey="tab4_optimizer_results"
        title={
          isWeekly
            ? '۲. جدول زنجیره‌های اولویت کشف‌شده هفتگی (۴ بازه واقعی ۱۳ / ۲۶ / ۵۲ / ۱۰۴ هفته + اصابت TP1 و نشاندن در کشف ۱ و ۲)'
            : '۲. جدول زنجیره‌های اولویت کشف‌شده روزانه (۴ بازه واقعی + اصابت TP1 و نشاندن در کشف ۱ و ۲)'
        }
        icon={<Layers className="h-4 w-4 text-indigo-700" />}
        summaryPills={resultsSummaryPills}
        bodyClassName="p-3.5 border-t border-slate-200/80 space-y-2.5"
      >
        {results.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-500 flex flex-col items-center gap-2">
            <Sparkles className="h-5 w-5 text-amber-500" />
            <span>
              روی دکمه «اجرای کشف بهترین فرمول ۹۴ ستونی» در باکس بالا کلیک کنید تا بهترین فرمول‌ها در ۴ بازه زمانی استخراج شوند و بتوانید دو خانواده مستقل را در <b>کشف ۱</b> و <b>کشف ۲</b> بنشانید.
            </span>
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-3">
                <label
                  htmlFor="chk-optimizer-family-diversity"
                  className="inline-flex items-center gap-1.5 rounded-md border border-indigo-200 bg-indigo-50/70 px-2.5 py-1 font-bold text-indigo-950 cursor-pointer"
                >
                  <input
                    id="chk-optimizer-family-diversity"
                    data-testid="chk-optimizer-family-diversity"
                    type="checkbox"
                    checked={diversifyFamilies}
                    onChange={(e) => setDiversifyFamilies(e.target.checked)}
                    className="accent-indigo-700"
                  />
                  <span>تنوع خانواده ستون‌ها (حداکثر ۲ فرمول از هر ستون آغازین)</span>
                </label>

                <span className="text-slate-500">
                  پوشش ۱۰۰٪ ({isWeekly ? '۰ هفته حذف‌شده' : '۰ روز حذف‌شده'}) · فرمول‌های پایه ۱، ۲ و ۳ کاملاً قفل و محافظت‌شده هستند.
                </span>
              </div>

              {metaInfo && (
                <span dir="ltr" className="font-mono text-emerald-700 font-bold">
                  {metaInfo.candidates} candidates · {metaInfo.ms} ms
                </span>
              )}
            </div>

            <div className="rounded-lg border border-slate-200 overflow-x-auto">
              <table className="w-full text-xs text-right" dir="rtl">
                <thead className="bg-slate-100 border-b border-slate-200 text-slate-700 font-extrabold text-[11px]">
                  <tr>
                    <th className="px-2.5 py-2 w-10">#</th>
                    <th className="px-2.5 py-2">خانواده ستون آغازین و ترتیب اولویت ستون‌ها</th>
                    <th className="px-2 py-2 text-center whitespace-nowrap">{hdrW1}</th>
                    <th className="px-2 py-2 text-center whitespace-nowrap">{hdrW2}</th>
                    <th className="px-2 py-2 text-center whitespace-nowrap">{hdrW3}</th>
                    <th className="px-2 py-2 text-center whitespace-nowrap">{hdrW4}</th>
                    <th className="px-2 py-2 text-center whitespace-nowrap">اصابت TP1 (%)</th>
                    <th className="px-2 py-2 text-center whitespace-nowrap">
                      خلوص همزادها / برآیند ۱سال
                    </th>
                    <th className="px-2.5 py-2 text-center whitespace-nowrap">
                      عملیات ذخیره تک‌کلیکی (کشف ۱ / کشف ۲ / جدید)
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {visibleResults.map((cand) => {
                    const sig = stepsSignature(
                      cand.steps,
                      cand.min_rows ?? cand.min_samples ?? minSamples,
                      cand.order_mode
                    );
                    const inDisc1 = Boolean(sig && disc1Sig === sig);
                    const inDisc2 = Boolean(sig && disc2Sig === sig);
                    const famCls =
                      FAMILY_BADGE_STYLES[cand.lead_family_key || ''] ||
                      'bg-slate-100 text-slate-800 border-slate-300';

                    const w1Wr = cand.w1_win_rate ?? cand.win_rate_1m;
                    const w1Wins = cand.w1_wins ?? cand.wins_1m;
                    const w1Days = cand.w1_days ?? cand.days_1m;

                    const w2Wr = cand.w2_win_rate ?? cand.win_rate_3m;
                    const w2Wins = cand.w2_wins ?? cand.wins_3m;
                    const w2Days = cand.w2_days ?? cand.days_3m;

                    const w3Wr = cand.w3_win_rate ?? 0;
                    const w3Wins = cand.w3_wins ?? 0;
                    const w3Days = cand.w3_days ?? 0;

                    const w4Wr = cand.w4_win_rate ?? 0;
                    const w4Wins = cand.w4_wins ?? 0;
                    const w4Days = cand.w4_days ?? 0;

                    const pnl1y = isWeekly
                      ? cand.pnl_1y_usd ?? cand.w3_pnl_usd ?? 0
                      : cand.w4_pnl_usd ?? cand.pnl_1y_usd ?? 0;

                    return (
                      <tr
                        key={cand.rank}
                        data-testid={`optimizer-row-${cand.rank}`}
                        className={
                          inDisc1 || inDisc2
                            ? 'bg-emerald-50/55 hover:bg-emerald-50'
                            : 'hover:bg-sky-50/40'
                        }
                      >
                        <td className="px-2.5 py-2.5 font-mono font-extrabold text-slate-500">
                          #{cand.rank}
                        </td>

                        <td className="px-2.5 py-2.5 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            {cand.lead_family_label && (
                              <span
                                data-testid={`optimizer-family-badge-${cand.rank}`}
                                className={`rounded border px-1.5 py-0.2 text-[10px] font-extrabold ${famCls}`}
                              >
                                {cand.lead_family_label}
                              </span>
                            )}
                            {inDisc1 && (
                              <span
                                data-testid="badge-active-disc1"
                                className="inline-flex items-center gap-0.5 rounded bg-emerald-600 text-white px-1.5 py-0.2 text-[10px] font-extrabold"
                              >
                                <CheckCircle2 className="h-3 w-3" />
                                <span>✓ فعال در کشف ۱</span>
                              </span>
                            )}
                            {inDisc2 && (
                              <span
                                data-testid="badge-active-disc2"
                                className="inline-flex items-center gap-0.5 rounded bg-teal-700 text-white px-1.5 py-0.2 text-[10px] font-extrabold"
                              >
                                <CheckCircle2 className="h-3 w-3" />
                                <span>✓ فعال در کشف ۲</span>
                              </span>
                            )}
                            <span className="text-[10px] font-mono text-emerald-700 font-bold">
                              100% (0 حذف)
                            </span>
                          </div>
                          <div className="font-mono text-[11px] font-bold text-slate-900">
                            {cand.chain_title}
                          </div>
                        </td>

                        <td className="px-2 py-2.5 text-center font-mono font-extrabold text-emerald-700 whitespace-nowrap ltr-num">
                          {w1Wr}% ({w1Wins}/{w1Days})
                        </td>

                        <td className="px-2 py-2.5 text-center font-mono font-extrabold text-teal-800 whitespace-nowrap ltr-num">
                          {w2Wr}% ({w2Wins}/{w2Days})
                        </td>

                        <td className="px-2 py-2.5 text-center font-mono font-bold text-sky-800 whitespace-nowrap ltr-num">
                          {w3Wr}% ({w3Wins}/{w3Days})
                        </td>

                        <td className="px-2 py-2.5 text-center font-mono font-bold text-indigo-900 whitespace-nowrap ltr-num">
                          {w4Wr}% ({w4Wins}/{w4Days})
                        </td>

                        <td className="px-2 py-2.5 text-center font-mono whitespace-nowrap ltr-num">
                          <div className="font-extrabold text-amber-950">
                            {(cand.tp1_hit_pct ?? 0).toFixed(1)}%
                          </div>
                          {cand.tp1_hit_pct_6m !== undefined && (
                            <div className="text-[10px] text-slate-500">
                              {isWeekly ? '26W' : '3M'}: {cand.tp1_hit_pct_6m.toFixed(1)}%
                            </div>
                          )}
                        </td>

                        <td className="px-2 py-2.5 text-center font-mono whitespace-nowrap ltr-num">
                          <div className="font-extrabold text-slate-900">
                            Conf: {(cand.avg_confidence_pct ?? 0).toFixed(1)}%
                          </div>
                          <div
                            className={`text-[10px] font-bold ${
                              pnl1y >= 0 ? 'text-emerald-700' : 'text-rose-600'
                            }`}
                          >
                            1Y: {pnl1y >= 0 ? '+' : ''}${pnl1y.toFixed(1)}
                          </div>
                        </td>

                        <td className="px-2.5 py-2.5 text-center whitespace-nowrap">
                          <div className="inline-flex flex-wrap items-center justify-center gap-1">
                            <button
                              type="button"
                              data-testid={`opt-save-disc1-${cand.rank}`}
                              onClick={() => handleSaveToDiscoverySlot(cand, 1)}
                              className={`px-2 py-1 rounded text-[10px] font-extrabold inline-flex items-center gap-0.5 transition ${
                                inDisc1
                                  ? 'bg-emerald-600 text-white'
                                  : 'bg-indigo-700 hover:bg-indigo-800 text-white'
                              }`}
                              title="ذخیره مستقیم در اسلات 🧪 فرمول کشف ۱ و فعال‌سازی فوری"
                            >
                              <span>⚡ نشاندن در کشف ۱</span>
                            </button>

                            <button
                              type="button"
                              data-testid={`opt-save-disc2-${cand.rank}`}
                              onClick={() => handleSaveToDiscoverySlot(cand, 2)}
                              className={`px-2 py-1 rounded text-[10px] font-extrabold inline-flex items-center gap-0.5 transition ${
                                inDisc2
                                  ? 'bg-teal-700 text-white'
                                  : 'bg-violet-700 hover:bg-violet-800 text-white'
                              }`}
                              title="ذخیره مستقیم در اسلات 🧪 فرمول کشف ۲ و فعال‌سازی فوری"
                            >
                              <span>⚡ نشاندن در کشف ۲</span>
                            </button>

                            <button
                              type="button"
                              data-testid={`opt-save-new-${cand.rank}`}
                              onClick={() => handleAddAsNewCustomFormula(cand)}
                              className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-slate-800 text-[10px] font-extrabold inline-flex items-center gap-0.5 transition"
                              title="افزودن به انتهای لیست فرمول‌ها بدون تغییر در کشف ۱ و کشف ۲"
                            >
                              <Plus className="h-3 w-3" />
                              <span>فرمول جدید</span>
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}
      </CollapsibleBox>
    </div>
  );
};
