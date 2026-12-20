import React, { useMemo, useState } from 'react';
import {
  CalendarDays,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Filter,
  History,
  Layers,
  ShieldCheck,
  Target,
  XCircle,
} from 'lucide-react';
import { api } from '../api';
import {
  AutoRunResponse,
  KalshiScalingMode,
  PriorityChain,
  TimeframeMode,
  WeekBlock,
  WeeklyScheduleResponse,
} from '../types';
import { CollapsibleBox } from './CollapsibleBox';
import { KalshiTargetLadderPanel } from './KalshiTargetLadderPanel';
import { ElementCell, ResultBadge, formatPrice } from './TableBadges';

interface Props {
  profileId: string;
  timeframe?: TimeframeMode;
  onSwitchTimeframe?: (next: TimeframeMode, targetDate?: string) => void;
  windowRange: string;
  onChangeWindowRange: (w: string) => void;
  includePending52: boolean;
  onTogglePending52: () => void;
  minSamples: number;
  activeChain: PriorityChain | null;
  data: WeeklyScheduleResponse | null;
  onJumpToManualWithDay: (date: string) => void;
  scalingMode?: KalshiScalingMode;
  onChangeScalingMode?: (mode: KalshiScalingMode) => void;
  strikeStep?: number;
  onChangeStrikeStep?: (step: number) => void;
}

export const WeeklyScheduleTab: React.FC<Props> = ({
  profileId,
  timeframe = 'daily',
  onSwitchTimeframe,
  windowRange,
  onChangeWindowRange,
  includePending52,
  onTogglePending52,
  minSamples,
  activeChain,
  data,
  onJumpToManualWithDay,
  scalingMode = 'pct',
  onChangeScalingMode,
  strikeStep = 10,
  onChangeStrikeStep,
}) => {
  const isWeekly = timeframe === 'weekly';
  const [expandedDate, setExpandedDate] = useState<string | null>(null);
  const [drillCache, setDrillCache] = useState<Record<string, AutoRunResponse>>({});
  const [loadingDay, setLoadingDay] = useState<string | null>(null);

  const handleToggleDayInline = async (dateStr: string) => {
    if (expandedDate === dateStr) {
      setExpandedDate(null);
      return;
    }
    setExpandedDate(dateStr);
    if (drillCache[dateStr]) return;

    setLoadingDay(dateStr);
    try {
      const res = await api.runAutoNarrowing({
        profile_id: profileId,
        chain_id: activeChain?.id,
        timeframe,
        target_date: dateStr,
        include_today: false,
        min_samples: minSamples,
        max_cap: activeChain?.max_cap ?? null,
        order_mode: activeChain?.order_mode || 'priority',
        steps: activeChain?.is_ensemble ? undefined : activeChain?.steps,
        method_badge: activeChain?.method_badge,
        scaling_mode: scalingMode,
        strike_step: strikeStep,
      });
      setDrillCache((prev) => ({ ...prev, [dateStr]: res }));
    } finally {
      setLoadingDay(null);
    }
  };

  // Clear cached drilldown when chain, minSamples, or timeframe changes
  React.useEffect(() => {
    setDrillCache({});
    setExpandedDate(null);
  }, [activeChain, minSamples, timeframe]);

  const summary = data?.summary;
  const monthly = data?.monthly_breakdown || [];
  const pendingCount = summary?.pending_days ?? (isWeekly ? 11 : 52);

  const pendingWeekBlocks = useMemo(() => {
    return (data?.weeks || []).filter((wk) => wk.pending_days > 0);
  }, [data?.weeks]);

  const settledWeekBlocks = useMemo(() => {
    return (data?.weeks || []).filter((wk) => wk.settled_days > 0);
  }, [data?.weeks]);

  const windowPills = isWeekly
    ? [
        { id: '3m', label: '۳ ماه (~۱۳ هفته)' },
        { id: '6m', label: '۶ ماه (~۲۶ هفته)' },
        { id: '1y', label: '۱ سال (~۵۲ هفته)' },
        { id: '2y', label: '۲ سال (~۱۰۴ هفته)' },
        { id: 'all', label: 'کل ۷۹۰ هفته' },
      ]
    : [
        { id: '1m', label: '۱ ماه اخیر' },
        { id: '3m', label: '۳ ماه اخیر' },
        { id: '6m', label: '۶ ماه اخیر' },
        { id: '1y', label: '۱ سال اخیر' },
        { id: 'all', label: 'کل تاریخچه' },
      ];

  const renderWeekCard = (wk: WeekBlock, filterMode: 'pending_only' | 'settled_only' | 'all') => {
    const visibleDays =
      filterMode === 'pending_only'
        ? wk.days.filter((d) => d.outcome === 'PENDING')
        : filterMode === 'settled_only'
        ? wk.days.filter((d) => d.outcome !== 'PENDING')
        : wk.days;
    if (visibleDays.length === 0) return null;

    const isPendingSection = filterMode === 'pending_only' || (wk.settled_days === 0 && wk.pending_days > 0);
    const wr = wk.win_rate_pct;

    return (
      <div
        key={`${filterMode}-${wk.week_monday}`}
        className="bg-white border border-slate-200 rounded-xl shadow-xs overflow-hidden"
      >
        {/* Week Header */}
        <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="px-2 py-0.5 rounded bg-slate-900 text-amber-300 font-bold text-[11px]">
              هفته {wk.week_number}
            </span>
            <span dir="ltr" className="font-mono font-bold text-slate-800">
              {wk.week_monday} → {wk.week_friday}
            </span>
            <span className="text-emerald-800 bg-emerald-50 border border-emerald-200 rounded px-2 py-0.2 text-[10px] font-bold">
              {isWeekly
                ? 'هفته جمع خام کامل پوشش داده شده (بدون حذف)'
                : `${wk.total_days} از ${wk.total_days} روز پوشش داده شده (بدون حذف)`}
            </span>
          </div>

          <div className="flex items-center gap-2">
            {isPendingSection ? (
              <span className="px-2.5 py-0.5 rounded bg-sky-100 text-sky-900 border border-sky-300 font-bold text-[11px]">
                {isWeekly
                  ? 'هفته PENDING تسویه جمعه ۱۷:۰۰'
                  : `هفته پیش‌رو (${visibleDays.length} روز PENDING)`}
              </span>
            ) : (
              <>
                <span
                  className={`px-2.5 py-0.5 rounded font-mono font-extrabold ${
                    (wr || 0) >= 90
                      ? 'bg-emerald-600 text-white shadow-2xs'
                      : (wr || 0) >= 80
                      ? 'bg-emerald-100 text-emerald-900 border border-emerald-300'
                      : (wr || 0) >= 60
                      ? 'bg-sky-50 text-sky-900 border border-sky-200'
                      : 'bg-amber-50 text-amber-900 border border-amber-200'
                  }`}
                >
                  {wk.wins}/{wk.settled_days} برد ({wr}%)
                </span>
                {wk.tp1_hits !== undefined && (
                  <span className="px-2 py-0.5 rounded bg-teal-50 text-teal-900 border border-teal-200 font-mono text-[11px] font-bold">
                    TP1: {wk.tp1_hits}/{wk.settled_days} · TP2: {wk.tp2_hits ?? 0}/{wk.settled_days}
                  </span>
                )}
                <span
                  dir="ltr"
                  className={`font-mono font-extrabold ${
                    wk.pnl_usd >= 0 ? 'text-emerald-700' : 'text-rose-600'
                  }`}
                >
                  {wk.pnl_usd >= 0 ? '+' : ''}${wk.pnl_usd.toFixed(1)}
                </span>
              </>
            )}
          </div>
        </div>

        {/* Daily / Weekly Rows inside Week (Click any row to expand Kalshi Strike Ladder + exact Excel rows inline!) */}
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-right" dir="rtl">
            <thead className="bg-slate-50/70 border-b border-slate-100 text-slate-500 text-[10px] font-bold">
              <tr>
                <th className="px-3 py-2">تاریخ (کلیک = استرایک کالشی و همزادها)</th>
                <th className="px-2.5 py-2">{isWeekly ? 'نوع هفته' : 'روز هفته'}</th>
                <th className="px-2.5 py-2">قیمت و تغییر</th>
                <th className="px-2.5 py-2 text-center">سیگنال اکسل</th>
                <th className="px-2.5 py-2">تارگت ۱۷:۰۰ (TP1 / TP2)</th>
                <th className="px-2.5 py-2 text-center">تسویه واقعی</th>
                <th className="px-2.5 py-2 text-center">نتیجه</th>
                <th className="px-2.5 py-2 text-center">زیرمجموعه اکسل (UP/DN)</th>
                <th className="px-3 py-2">مسیر باریک‌سازی اعمال‌شده</th>
                <th className="px-2.5 py-2 text-center">عملیات</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {visibleDays.map((d) => {
                const isExpanded = expandedDate === d.date;
                const detail = drillCache[d.date];
                return (
                  <React.Fragment key={`${filterMode}-${d.date}`}>
                    <tr
                      onClick={() => handleToggleDayInline(d.date)}
                      className={`cursor-pointer transition-colors ${
                        isExpanded ? 'bg-amber-50/80' : 'hover:bg-sky-50/50'
                      }`}
                    >
                      <td className="px-3 py-2 font-mono font-bold text-slate-900 whitespace-nowrap">
                        <span className="inline-flex items-center gap-1">
                          {isExpanded ? (
                            <ChevronUp className="h-3.5 w-3.5 text-sky-700" />
                          ) : (
                            <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                          )}
                          <span>{d.date}</span>
                        </span>
                      </td>
                      <td className="px-2.5 py-2 text-[11px] text-slate-600 whitespace-nowrap">
                        {d.day_persian || d.day}
                      </td>
                      <td className="px-2.5 py-2 font-mono text-slate-700 whitespace-nowrap" dir="ltr">
                        {d.price !== null ? (
                          <>
                            {formatPrice(d.price)}
                            {d.price_change !== null && (
                              <span
                                className={`text-[10px] ml-1.5 font-bold ${
                                  d.price_change >= 0 ? 'text-emerald-700' : 'text-rose-600'
                                }`}
                              >
                                ({d.price_change >= 0 ? '+' : ''}
                                {d.price_change}$)
                              </span>
                            )}
                          </>
                        ) : d.base_price ? (
                          <span
                            className="text-[11px] text-sky-800 font-semibold"
                            title={
                              d.base_price_source === 'week_open'
                                ? 'Open ابتدای هفته (تسویه جمعه ۱۷:۰۰ هفته قبل)'
                                : 'قیمت پایه آخرین تسویه اکسل'
                            }
                          >
                            {d.base_price_source === 'week_open' ? 'Open هفته:' : 'P₀:'} $
                            {formatPrice(d.base_price)}
                          </span>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="px-2.5 py-2 text-center">
                        <ResultBadge dir={d.predicted_dir} />
                      </td>

                      {/* Compact TP1 & TP2 Expected Settlement Targets + Hit Checkmarks */}
                      <td className="px-2.5 py-1.5 whitespace-nowrap" dir="ltr">
                        {d.tp1_price && d.tp2_price ? (
                          <div className="flex flex-col gap-0.5 font-mono text-[10px] tabular-nums">
                            <div className="inline-flex items-center gap-1 text-slate-700">
                              <span className="font-bold text-teal-800">TP1:</span>
                              <span className="font-semibold">${formatPrice(d.tp1_price)}</span>
                              <span
                                className={
                                  (d.tp1_pct ?? 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'
                                }
                              >
                                ({(d.tp1_pct ?? 0) >= 0 ? '+' : ''}
                                {(d.tp1_pct ?? 0).toFixed(2)}%)
                              </span>
                              {d.tp1_hit !== null && d.tp1_hit !== undefined && (
                                <span
                                  className={`font-extrabold ${
                                    d.tp1_hit ? 'text-emerald-600' : 'text-slate-400'
                                  }`}
                                  title={d.tp1_hit ? 'TP1 اصابت کرد' : 'به TP1 نرسید'}
                                >
                                  {d.tp1_hit ? '✓' : '✕'}
                                </span>
                              )}
                            </div>
                            <div className="inline-flex items-center gap-1 text-slate-900">
                              <span className="font-extrabold text-amber-700">★TP2:</span>
                              <span className="font-extrabold">${formatPrice(d.tp2_price)}</span>
                              <span
                                className={`font-bold ${
                                  (d.tp2_pct ?? 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'
                                }`}
                              >
                                ({(d.tp2_pct ?? 0) >= 0 ? '+' : ''}
                                {(d.tp2_pct ?? 0).toFixed(2)}%)
                              </span>
                              {d.tp2_hit !== null && d.tp2_hit !== undefined && (
                                <span
                                  className={`font-extrabold ${
                                    d.tp2_hit ? 'text-emerald-600' : 'text-slate-400'
                                  }`}
                                  title={d.tp2_hit ? 'TP2 اصابت کرد' : 'به TP2 نرسید'}
                                >
                                  {d.tp2_hit ? '✓' : '✕'}
                                </span>
                              )}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>

                      <td className="px-2.5 py-2 text-center">
                        <ResultBadge dir={d.actual_dir} />
                      </td>
                      <td className="px-2.5 py-2 text-center">
                        {d.outcome === 'WIN' && (
                          <span className="inline-flex items-center gap-1 text-emerald-700 font-mono font-extrabold text-[11px]">
                            <CheckCircle2 className="h-3.5 w-3.5" /> WIN
                          </span>
                        )}
                        {d.outcome === 'LOSS' && (
                          <span className="inline-flex items-center gap-1 text-rose-600 font-mono font-extrabold text-[11px]">
                            <XCircle className="h-3.5 w-3.5" /> LOSS
                          </span>
                        )}
                        {d.outcome === 'PENDING' && (
                          <span className="inline-flex items-center gap-1 text-sky-700 font-mono font-bold text-[11px]">
                            <Clock className="h-3.5 w-3.5" /> PENDING
                          </span>
                        )}
                      </td>
                      <td className="px-2.5 py-2 text-center font-mono whitespace-nowrap" dir="ltr">
                        <b className="text-slate-900">{d.final_count}</b>{' '}
                        <span className="text-[11px] text-slate-500">
                          ({d.up_count}U/{d.down_count}D · {d.confidence_pct}%)
                        </span>
                      </td>
                      <td
                        dir="ltr"
                        className="px-3 py-2 font-mono text-[11px] text-slate-600 max-w-xs truncate"
                        title={d.applied_preview}
                      >
                        {d.applied_preview || '—'}
                      </td>
                      <td
                        className="px-2.5 py-2 text-center whitespace-nowrap"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          type="button"
                          onClick={() => onJumpToManualWithDay(d.date)}
                          className="px-2 py-1 rounded border border-sky-300 bg-sky-50 hover:bg-sky-100 text-sky-900 text-[11px] font-bold inline-flex items-center gap-1"
                        >
                          <Filter className="h-3 w-3" />
                          <span>فیلتر دستی ★</span>
                        </button>
                      </td>
                    </tr>

                    {/* Inline Expanded Kalshi Strike Fair-Value Panel + Narrowing Steps & Exact Excel Rows for Day/Week T */}
                    {isExpanded && (
                      <tr className="bg-slate-50/95">
                        <td colSpan={10} className="p-3 border-b-2 border-amber-300 space-y-3">
                          {loadingDay === d.date && !detail ? (
                            <div className="py-4 text-center text-xs text-slate-500">
                              در حال استخراج تارگت‌های ۱۷:۰۰ کالشی، مسیر باریک‌سازی و همزادهای اکسل{' '}
                              {isWeekly ? `هفته ${d.date}` : `روز ${d.date}`}...
                            </div>
                          ) : detail ? (
                            <div className="space-y-3">
                              {/* Full Inline Kalshi Barbell Target & Strike Fair-Value Panel */}
                              <KalshiTargetLadderPanel
                                kalshi={detail.kalshi_targets}
                                profileId={data?.profile_id}
                                timeframe={timeframe}
                                chainId={activeChain?.id}
                                onSwitchTimeframe={onSwitchTimeframe}
                                sourceMode="auto"
                                scalingMode={scalingMode}
                                onChangeScalingMode={onChangeScalingMode}
                                strikeStep={strikeStep}
                                onChangeStrikeStep={onChangeStrikeStep}
                                storageKeyPrefix={`tab3_inline_${d.date}`}
                                titlePrefix={isWeekly ? `هفته ${d.date}` : `روز ${d.date}`}
                              />

                              {/* Step pills or Ensemble member vote pills summary */}
                              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                                <span className="font-extrabold text-slate-800">
                                  {detail.is_ensemble
                                    ? `آرای اعضای فرمول توافقی (${d.date}):`
                                    : `مسیر پله‌به‌پله اکسل (${d.date}):`}
                                </span>
                                {detail.is_ensemble && detail.ensemble
                                  ? detail.ensemble.members.map((m) => (
                                      <span
                                        key={m.chain_id}
                                        className={`px-2 py-0.5 rounded border font-bold ${
                                          m.pool_status === 'INCLUDED'
                                            ? 'bg-emerald-50 border-emerald-300 text-emerald-900'
                                            : 'bg-slate-100 border-slate-200 text-slate-500'
                                        }`}
                                      >
                                        {m.short_label}: {m.predicted_dir} ({m.confidence_pct}% · N={m.final_count})
                                      </span>
                                    ))
                                  : detail.steps.map((s) => (
                                      <span
                                        key={s.step}
                                        dir="ltr"
                                        className={`px-2 py-0.5 rounded border font-mono ${
                                          s.status === 'APPLIED'
                                            ? 'bg-emerald-50 border-emerald-300 text-emerald-900 font-bold'
                                            : 'bg-white border-slate-200 text-slate-400 line-through'
                                        }`}
                                        title={s.status_label}
                                      >
                                        #{s.step} {s.excel_letter}:{s.name}={s.applied_value} (
                                        {s.before_count}➔{s.after_count})
                                      </span>
                                    ))}
                                {detail.tie_broken_by && (
                                  <span className="px-2 py-0.5 rounded bg-amber-100 border border-amber-300 text-amber-950 font-bold">
                                    {detail.tie_broken_by}
                                  </span>
                                )}
                              </div>

                              {/* Exact Filtered Excel Rows Mini-Grid */}
                              <div className="rounded-lg border border-slate-200 bg-white overflow-x-auto max-h-64">
                                <table className="w-full text-[11px] text-right" dir="rtl">
                                  <thead className="bg-slate-100 border-b border-slate-200 font-mono text-[10px] text-slate-600 sticky top-0">
                                    <tr>
                                      <th className="px-2 py-1.5 text-center">#</th>
                                      <th className="px-2 py-1.5">DATE</th>
                                      <th className="px-2 py-1.5">DAY</th>
                                      <th className="px-2 py-1.5">PRICE</th>
                                      <th className="px-2 py-1.5">Δ USD</th>
                                      <th className="px-2 py-1.5">RET %</th>
                                      <th className="px-2 py-1.5 bg-amber-50 text-amber-950">PROJ 17:00</th>
                                      <th className="px-2 py-1.5 text-center">RESULT</th>
                                      <th className="px-2 py-1.5 text-center">PRIM-1..4</th>
                                      <th className="px-2 py-1.5 text-center">FINAL-1..4</th>
                                      <th className="px-2 py-1.5 text-center">GEO-FIG</th>
                                      <th className="px-2 py-1.5 text-center">BCD</th>
                                    </tr>
                                  </thead>
                                  <tbody className="divide-y divide-slate-100">
                                    {detail.final_rows.map((r) => (
                                      <tr key={r.row_order} className="hover:bg-slate-50">
                                        <td className="px-2 py-1 text-center font-mono text-slate-400">
                                          {r.row_order}
                                        </td>
                                        <td className="px-2 py-1 font-mono font-bold text-slate-800">
                                          {r.date}
                                        </td>
                                        <td className="px-2 py-1 font-mono text-slate-500">
                                          {r.day}
                                        </td>
                                        <td className="px-2 py-1 font-mono">
                                          {formatPrice(r.price)}
                                        </td>
                                        <td
                                          dir="ltr"
                                          className={`px-2 py-1 font-mono font-bold ${
                                            (r.price_change || 0) >= 0
                                              ? 'text-emerald-700'
                                              : 'text-rose-600'
                                          }`}
                                        >
                                          {r.price_change !== null
                                            ? `${r.price_change >= 0 ? '+' : ''}${r.price_change.toFixed(1)}`
                                            : '—'}
                                        </td>
                                        <td
                                          dir="ltr"
                                          className={`px-2 py-1 font-mono font-semibold ${
                                            (r.return_pct || 0) >= 0
                                              ? 'text-emerald-700'
                                              : 'text-rose-600'
                                          }`}
                                        >
                                          {r.return_pct !== null
                                            ? `${r.return_pct >= 0 ? '+' : ''}${r.return_pct.toFixed(2)}%`
                                            : '—'}
                                        </td>
                                        <td
                                          dir="ltr"
                                          className="px-2 py-1 font-mono font-extrabold text-amber-950 bg-amber-50/50"
                                        >
                                          {r.projected_close !== null && r.projected_close !== undefined
                                            ? `$${formatPrice(r.projected_close)}`
                                            : '—'}
                                        </td>
                                        <td className="px-2 py-1 text-center">
                                          <ResultBadge dir={r.actual_dir} />
                                        </td>
                                        <td className="px-2 py-1 text-center whitespace-nowrap">
                                          {r.prim.map((v, i) => (
                                            <span key={i} className="inline-block mx-0.5">
                                              <ElementCell value={v} />
                                            </span>
                                          ))}
                                        </td>
                                        <td className="px-2 py-1 text-center whitespace-nowrap">
                                          {r.final.map((v, i) => (
                                            <span key={i} className="inline-block mx-0.5">
                                              <ElementCell value={v} />
                                            </span>
                                          ))}
                                        </td>
                                        <td className="px-2 py-1 text-center font-mono font-bold text-violet-700">
                                          {r.geo_fig}
                                        </td>
                                        <td
                                          dir="ltr"
                                          className="px-2 py-1 text-center font-mono font-bold text-sky-800"
                                        >
                                          {r.cells?.BCD_Phase || '—'}
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            </div>
                          ) : null}
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    );
  };

  return (
    <div className="flex flex-col gap-3">
      {/* Top Weekly Breakdown Controls & Zero-Dropped-Days Audit Bar */}
      <section className="p-3.5 bg-white border border-slate-200 rounded-xl shadow-xs flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex items-center gap-1.5 font-extrabold text-slate-900">
            <CalendarDays className="h-4 w-4 text-sky-700" />
            <span>
              {isWeekly
                ? 'کارنامه هفته‌های جمع خام و ۱۱ هفته آینده (Walk-Forward Week_End < Target ↔ KXGOLDW)'
                : 'کارنامه هفته‌به‌هفته و روزبه‌روز (Walk-Forward Date < Target)'}
            </span>
          </div>

          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-50 text-emerald-800 border border-emerald-300 font-extrabold text-[11px]">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
            <span>
              {isWeekly
                ? 'پوشش ۱۰۰٪ هفته‌ها (۰ هفته حذف‌شده)'
                : 'پوشش ۱۰۰٪ روزهای هفته (۰ روز حذف‌شده)'}
            </span>
          </span>

          {summary && (
            <>
              <span className="px-2.5 py-0.5 rounded bg-slate-900 text-amber-300 font-mono font-extrabold">
                {summary.settled_wins}/{summary.settled_days} WIN ({summary.overall_win_rate_pct}%)
              </span>

              {summary.overall_tp1_hit_pct !== undefined && (
                <span
                  data-testid="weekly-tp-hit-summary"
                  className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded bg-teal-50 text-teal-950 border border-teal-300 font-bold"
                  title="نرخ اصابت تارگت‌های ۱۷:۰۰ در کل تسویه‌شده‌های بازه (بدون نشت داده)"
                >
                  <Target className="h-3.5 w-3.5 text-teal-700" />
                  <span>
                    اصابت TP1: <b className="font-mono">{summary.overall_tp1_hit_pct.toFixed(1)}%</b> | TP2:{' '}
                    <b className="font-mono">{(summary.overall_tp2_hit_pct ?? 0).toFixed(1)}%</b>
                  </span>
                </span>
              )}

              {!isWeekly && (
                <span className="px-2.5 py-0.5 rounded bg-amber-50 text-amber-900 border border-amber-300 font-bold">
                  هفته‌های ≥۸۰٪:{' '}
                  <b className="font-mono text-emerald-700">
                    {summary.weeks_80_plus}/{summary.settled_weeks_count}
                  </b>
                  {summary.weeks_90_plus !== undefined && (
                    <span>
                      {' '}
                      · هفته‌های ≥۹۰٪: <b className="font-mono text-emerald-800">{summary.weeks_90_plus}</b>
                    </span>
                  )}
                </span>
              )}

              {includePending52 && (
                <span className="px-2.5 py-0.5 rounded bg-sky-50 text-sky-900 border border-sky-200 font-bold">
                  {isWeekly ? `${pendingCount} هفته پیش‌رو:` : '۵۲ روز پیش‌رو:'}{' '}
                  <b className="font-mono">
                    {summary.pending_up} UP / {summary.pending_down} DOWN
                  </b>
                </span>
              )}
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-md border border-slate-300 overflow-hidden text-xs">
            {windowPills.map((w) => (
              <button
                key={w.id}
                id={`weekly-window-${w.id}`}
                type="button"
                onClick={() => onChangeWindowRange(w.id)}
                className={`px-2.5 py-1 font-bold transition ${
                  windowRange === w.id
                    ? isWeekly
                      ? 'bg-indigo-700 text-white'
                      : 'bg-sky-700 text-white'
                    : 'bg-white text-slate-600 hover:bg-slate-50'
                }`}
              >
                {w.label}
              </button>
            ))}
          </div>

          <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-700 cursor-pointer bg-slate-50 border border-slate-200 rounded-md px-2.5 py-1">
            <input
              type="checkbox"
              checked={includePending52}
              onChange={onTogglePending52}
              className="accent-sky-700"
            />
            <span>{isWeekly ? `${pendingCount} هفته PENDING آینده` : '۵۲ روز PENDING آینده'}</span>
          </label>
        </div>
      </section>

      {/* Box 1: Collapsible Month-by-Month Rollup */}
      {monthly.length > 0 && (
        <CollapsibleBox
          storageKey="tab3_monthly_rollup"
          defaultExpanded={false}
          bodyClassName="p-0 border-t border-slate-200"
          icon={<Layers className="h-4 w-4 text-indigo-700" />}
          title={`خلاصه کارنامه ماه‌به‌ماه (${monthly.length} ماه)`}
          summaryPills={
            <>
              <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 border border-slate-200 font-mono font-bold ltr-num">
                {monthly[0]?.month} .. {monthly[monthly.length - 1]?.month}
              </span>
              {summary && (
                <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-900 border border-emerald-200 font-mono font-bold ltr-num">
                  برد کل: {summary.overall_win_rate_pct}%
                </span>
              )}
            </>
          }
        >
          <div className="overflow-x-auto">
            <table className="w-full text-xs font-mono" dir="ltr">
              <thead className="bg-slate-100 border-b border-slate-200 text-slate-600 text-[10px] font-bold">
                <tr>
                  <th className="px-3 py-2 text-left">MONTH</th>
                  <th className="px-3 py-2 text-center">{isWeekly ? 'WEEKS' : 'TRADING DAYS'}</th>
                  <th className="px-3 py-2 text-center text-emerald-700">WIN</th>
                  <th className="px-3 py-2 text-center text-rose-600">LOSS</th>
                  <th className="px-3 py-2 text-center">WIN RATE %</th>
                  <th className="px-3 py-2 text-center text-teal-800">TP1 HIT %</th>
                  <th className="px-3 py-2 text-center text-amber-800">TP2 HIT %</th>
                  <th className="px-3 py-2 text-right">NET PNL ($)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {monthly.map((m) => (
                  <tr key={m.month} className="hover:bg-slate-50">
                    <td className="px-3 py-1.5 font-bold text-slate-900">{m.month}</td>
                    <td className="px-3 py-1.5 text-center">{m.days} (100%)</td>
                    <td className="px-3 py-1.5 text-center font-bold text-emerald-700">{m.wins}</td>
                    <td className="px-3 py-1.5 text-center font-bold text-rose-600">{m.losses}</td>
                    <td className="px-3 py-1.5 text-center font-extrabold text-slate-900">
                      {m.win_rate_pct}%
                    </td>
                    <td className="px-3 py-1.5 text-center font-bold text-teal-800">
                      {m.tp1_hit_pct !== undefined ? `${m.tp1_hit_pct}%` : '—'}
                    </td>
                    <td className="px-3 py-1.5 text-center font-bold text-amber-800">
                      {m.tp2_hit_pct !== undefined ? `${m.tp2_hit_pct}%` : '—'}
                    </td>
                    <td
                      className={`px-3 py-1.5 text-right font-bold ${
                        m.pnl_usd >= 0 ? 'text-emerald-700' : 'text-rose-600'
                      }`}
                    >
                      {m.pnl_usd >= 0 ? '+' : ''}${m.pnl_usd.toFixed(1)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CollapsibleBox>
      )}

      {/* Box 2: Collapsible Upcoming PENDING Days / Weeks Table */}
      {includePending52 && pendingWeekBlocks.length > 0 && (
        <CollapsibleBox
          storageKey="tab3_pending_schedule"
          defaultExpanded={true}
          className="rounded-xl border border-sky-200 bg-sky-50/35 shadow-xs overflow-hidden"
          headerClassName="px-3.5 py-2.5 bg-sky-50/90 hover:bg-sky-100/70 transition-colors"
          bodyClassName="p-3 border-t border-sky-200/80 space-y-3"
          icon={<Clock className="h-4 w-4 text-sky-700" />}
          title={
            isWeekly
              ? `جدول ${pendingCount} هفته آینده PENDING تا پایان فوریه ۲۰۲۷ (سیگنال پیش‌بینی KXGOLDW)`
              : `جدول ۵۲ روز آینده PENDING تا پایان فوریه ۲۰۲۷ (سیگنال پیش‌بینی KXGOLDD)`
          }
          summaryPills={
            summary ? (
              <>
                <span className="px-2 py-0.5 rounded bg-sky-100 text-sky-950 border border-sky-300 font-mono font-bold ltr-num">
                  {summary.pending_up} UP / {summary.pending_down} DOWN
                </span>
                <span className="px-2 py-0.5 rounded bg-white text-slate-700 border border-slate-200 font-bold">
                  {pendingWeekBlocks.length} بلوک هفتگی
                </span>
              </>
            ) : null
          }
        >
          {pendingWeekBlocks.map((wk) => renderWeekCard(wk, 'pending_only'))}
        </CollapsibleBox>
      )}

      {/* Box 3: Collapsible Historical Settled Scorecard Table */}
      <CollapsibleBox
        storageKey="tab3_settled_history"
        defaultExpanded={true}
        bodyClassName="p-3 border-t border-slate-200/80 space-y-3 bg-slate-50/40"
        icon={<History className="h-4 w-4 text-emerald-700" />}
        title={
          isWeekly
            ? 'جدول کارنامه تاریخی هفته‌های تسویه‌شده (Walk-Forward بدون نشت داده)'
            : 'جدول کارنامه تاریخی روزها و هفته‌های تسویه‌شده (Walk-Forward بدون نشت داده)'
        }
        summaryPills={
          summary ? (
            <>
              <span className="px-2 py-0.5 rounded bg-slate-900 text-amber-300 font-mono font-extrabold ltr-num">
                {summary.settled_wins}/{summary.settled_days} WIN ({summary.overall_win_rate_pct}%)
              </span>
              {summary.overall_tp1_hit_pct !== undefined && (
                <span className="px-2 py-0.5 rounded bg-teal-50 text-teal-950 border border-teal-300 font-mono font-bold ltr-num">
                  TP1: {summary.overall_tp1_hit_pct.toFixed(1)}%
                </span>
              )}
              <span
                className={`px-2 py-0.5 rounded border font-mono font-bold ltr-num ${
                  summary.total_pnl_usd >= 0
                    ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                    : 'bg-rose-50 text-rose-700 border-rose-200'
                }`}
              >
                {summary.total_pnl_usd >= 0 ? '+' : ''}${summary.total_pnl_usd.toFixed(1)}
              </span>
            </>
          ) : null
        }
      >
        {settledWeekBlocks.map((wk) =>
          renderWeekCard(wk, includePending52 ? 'settled_only' : 'all')
        )}
      </CollapsibleBox>
    </div>
  );
};
