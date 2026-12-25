import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowUpLeft,
  Bot,
  CheckCircle2,
  CopyCheck,
  GitMerge,
  Layers,
  ListFilter,
  Save,
  Scale,
  ShieldCheck,
  XCircle,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import {
  AutoPilotStatusResponse,
  AutoRunResponse,
  KalshiScalingMode,
  PriceSyncStatus,
  TimeframeMode,
} from '../types';
import { CollapsibleBox } from './CollapsibleBox';
import { KalshiTargetLadderPanel } from './KalshiTargetLadderPanel';
import { ElementCell, ResultBadge, formatPrice } from './TableBadges';

interface Props {
  timeframe?: TimeframeMode;
  activeChainId?: string;
  onSelectChainId?: (chainId: string) => void;
  onSwitchTimeframe?: (next: TimeframeMode, targetDate?: string) => void;
  targetDate: string;
  onChangeTargetDate: (d: string) => void;
  data: AutoRunResponse | null;
  onCopyToManualFilters: () => void;
  customBasePrice?: number | null;
  onChangeCustomBasePrice?: (next: number | null) => void;
  scalingMode?: KalshiScalingMode;
  onChangeScalingMode?: (mode: KalshiScalingMode) => void;
  strikeStep?: number;
  onChangeStrikeStep?: (step: number) => void;
  priceSync?: PriceSyncStatus | null;
  onBudgetsSaved?: () => void;
  onNotify?: (msg: string, isError?: boolean) => void;
}

export const AutoRunTab: React.FC<Props> = ({
  timeframe = 'daily',
  activeChainId,
  onSelectChainId,
  onSwitchTimeframe,
  onChangeTargetDate,
  data,
  onCopyToManualFilters,
  customBasePrice = null,
  onChangeCustomBasePrice,
  scalingMode = 'pct',
  onChangeScalingMode,
  strikeStep = 10,
  onChangeStrikeStep,
  priceSync = null,
  onBudgetsSaved,
  onNotify,
}) => {
  const isWeekly = timeframe === 'weekly';
  const isEnsemble = Boolean(data?.is_ensemble && data?.ensemble);
  const ensMeta = data?.ensemble ?? null;

  const [apStatus, setApStatus] = useState<AutoPilotStatusResponse | null>(null);
  const [dailyEnabledDraft, setDailyEnabledDraft] = useState<boolean>(true);
  const [weeklyEnabledDraft, setWeeklyEnabledDraft] = useState<boolean>(true);
  const [dailyBudgetDraft, setDailyBudgetDraft] = useState<number>(50);
  const [weeklyBudgetDraft, setWeeklyBudgetDraft] = useState<number>(100);
  const [savingBudgets, setSavingBudgets] = useState<boolean>(false);
  const [budgetRefreshTick, setBudgetRefreshTick] = useState<number>(0);

  const loadAutoPilotBudgets = useCallback(async () => {
    try {
      const st = await api.getAutoPilotStatus();
      setApStatus(st);
      setDailyEnabledDraft(Boolean(st.config?.daily_enabled ?? true));
      setWeeklyEnabledDraft(Boolean(st.config?.weekly_enabled ?? true));
      setDailyBudgetDraft(Number(st.config?.max_budget_usd ?? 50));
      setWeeklyBudgetDraft(Number(st.config?.weekly_max_budget_usd ?? 100));
    } catch {
      // Non-fatal initial load
    }
  }, []);

  useEffect(() => {
    loadAutoPilotBudgets();
  }, [loadAutoPilotBudgets]);

  const handleSaveAutoPilotBudgets = async () => {
    setSavingBudgets(true);
    try {
      const cleanDaily = Math.max(1, Number(dailyBudgetDraft) || 50);
      const cleanWeekly = Math.max(1, Number(weeklyBudgetDraft) || 100);
      const res = await api.saveAutoPilotConfig({
        daily_enabled: dailyEnabledDraft,
        weekly_enabled: weeklyEnabledDraft,
        max_budget_usd: cleanDaily,
        weekly_max_budget_usd: cleanWeekly,
      });
      setApStatus(res.status);
      setDailyEnabledDraft(Boolean(res.config.daily_enabled));
      setWeeklyEnabledDraft(Boolean(res.config.weekly_enabled));
      setDailyBudgetDraft(Number(res.config.max_budget_usd));
      setWeeklyBudgetDraft(Number(res.config.weekly_max_budget_usd ?? 100));
      setBudgetRefreshTick((t) => t + 1);
      if (onBudgetsSaved) onBudgetsSaved();
      if (onNotify) {
        onNotify(
          `بودجه اتوپایلوت طلا ذخیره شد · روزانه KXGOLDD: $${res.config.max_budget_usd.toFixed(0)} · هفتگی KXGOLDW: $${(res.config.weekly_max_budget_usd ?? 100).toFixed(0)}`
        );
      }
    } catch (err: unknown) {
      if (onNotify) {
        onNotify(err instanceof Error ? err.message : 'خطا در ذخیره بودجه روزانه و هفتگی', true);
      }
    } finally {
      setSavingBudgets(false);
    }
  };

  const effectiveP0 = useMemo(() => {
    if (customBasePrice !== null && customBasePrice !== undefined && customBasePrice > 0) {
      return customBasePrice;
    }
    return data?.kalshi_targets?.base_price ?? 0;
  }, [customBasePrice, data?.kalshi_targets?.base_price]);

  const appliedStepsCount = useMemo(
    () => (data?.steps || []).filter((s) => s.status === 'APPLIED').length,
    [data?.steps]
  );

  const stepsSummaryPills = data ? (
    isEnsemble && ensMeta ? (
      <>
        <span className="rounded bg-indigo-50 border border-indigo-300 text-indigo-950 px-2 py-0.5 font-extrabold">
          {ensMeta.vote_badge} · {ensMeta.pool_mode === 'aligned' ? 'Aligned' : 'Union'}
        </span>
        <span className="rounded bg-emerald-50 border border-emerald-300 text-emerald-900 px-2 py-0.5 font-bold">
          {ensMeta.included_members_count} از {ensMeta.total_members} عضو در استخر (حذف اشتراک:{' '}
          {ensMeta.deduplicated_overlap_removed})
        </span>
        <span className="rounded bg-slate-900 text-amber-300 px-2 py-0.5 font-mono font-extrabold ltr-num">
          {data.final_count} {isWeekly ? 'هفته یکتا' : 'همزاد یکتا'} ({data.up_count}U/{data.down_count}D)
        </span>
      </>
    ) : (
      <>
        <span className="rounded bg-emerald-50 border border-emerald-300 text-emerald-900 px-2 py-0.5 font-bold">
          {appliedStepsCount} از {data.steps.length} پله اعمال شد
        </span>
        <span className="rounded bg-slate-900 text-amber-300 px-2 py-0.5 font-mono font-extrabold ltr-num">
          {data.final_count} {isWeekly ? 'هفته همزاد' : 'همزاد'} ({data.up_count}U/{data.down_count}D)
        </span>
      </>
    )
  ) : null;

  const twinsSummaryPills = data ? (
    <>
      <span className="rounded bg-sky-50 border border-sky-200 text-sky-900 px-2 py-0.5 font-mono font-bold ltr-num">
        N={data.final_count} ({data.up_count} UP / {data.down_count} DOWN)
      </span>
      {isEnsemble && ensMeta && (
        <span className="rounded bg-indigo-50 border border-indigo-200 text-indigo-900 px-2 py-0.5 font-bold">
          Overlap 1..{ensMeta.included_members_count}
        </span>
      )}
      <span
        dir="ltr"
        className={`rounded border px-2 py-0.5 font-mono font-bold ${
          data.predicted_dir === 'UP'
            ? 'bg-emerald-50 border-emerald-300 text-emerald-900'
            : 'bg-rose-50 border-rose-300 text-rose-800'
        }`}
      >
        {data.predicted_dir} {data.win_rate_pct}%
      </span>
    </>
  ) : null;

  const effPriceSync = priceSync || apStatus?.price_sync || null;

  return (
    <div className="flex flex-col gap-3">
      {/* Top Auto-Narrowing Summary Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3.5 bg-white border border-slate-200 rounded-xl shadow-xs text-xs">
        <div className="flex flex-wrap items-center gap-2">
          {isEnsemble ? (
            <GitMerge className="h-4 w-4 text-indigo-700 shrink-0" />
          ) : (
            <Zap className="h-4 w-4 text-sky-700 shrink-0" />
          )}
          <span className="text-slate-500 font-medium">
            {isEnsemble ? 'فرمول توافقی فعال:' : 'فرمول اولویت:'}
          </span>
          <span
            className={`font-mono font-extrabold px-2 py-0.5 rounded text-[11px] border ${
              isEnsemble
                ? 'bg-indigo-100 text-indigo-950 border-indigo-300'
                : 'bg-amber-100 text-amber-900 border-amber-300'
            }`}
          >
            {data?.method_badge || (isWeekly ? 'GOLD-WEEKLY-RAW-DEFAULT' : 'GOLD-WEEKLY-90+')}
          </span>

          <span className="inline-flex items-center gap-1 rounded bg-sky-50 border border-sky-200 px-2 py-0.5 text-[11px] font-bold text-sky-800">
            <ShieldCheck className="h-3 w-3 text-sky-600" />
            <span>
              {isWeekly ? 'Week_End' : 'Date'} &lt; {data?.target_date}
            </span>
          </span>

          <span className="text-slate-300">|</span>
          <span dir="ltr" className="font-mono text-emerald-700 font-extrabold">
            UP {data?.up_count ?? 0} (AVG +{data?.avg_up ?? 0}$)
          </span>
          <span className="text-slate-300">/</span>
          <span dir="ltr" className="font-mono text-rose-600 font-extrabold">
            DOWN {data?.down_count ?? 0} (AVG {data?.avg_down ?? 0}$)
          </span>
          <span className="text-slate-300">|</span>
          <span className="text-slate-800 font-bold">
            <b className="font-mono">{data?.final_count ?? 0}</b>{' '}
            {isEnsemble
              ? isWeekly
                ? 'هفته یکتای نهایی اکسل'
                : 'همزاد یکتای نهایی اکسل'
              : isWeekly
              ? 'هفته نهایی اکسل'
              : 'ردیف نهایی اکسل'}
          </span>

          {data && (
            <>
              <span className="text-slate-300">|</span>
              <span className="text-slate-500">
                {isWeekly ? 'سیگنال قطعی هفته:' : 'سیگنال قطعی روز:'}
              </span>
              <ResultBadge dir={data.predicted_dir} />
              <span dir="ltr" className="font-mono font-bold text-slate-700">
                ({data.win_rate_pct}%)
              </span>

              {data.outcome === 'WIN' && (
                <span className="px-2 py-0.5 rounded bg-emerald-100 text-emerald-800 border border-emerald-300 font-mono font-extrabold text-[11px]">
                  ✓ WIN (Actual: {data.actual_dir})
                </span>
              )}
              {data.outcome === 'LOSS' && (
                <span className="px-2 py-0.5 rounded bg-rose-100 text-rose-800 border border-rose-300 font-mono font-extrabold text-[11px]">
                  ✗ LOSS (Actual: {data.actual_dir})
                </span>
              )}
              {data.outcome === 'PENDING' && (
                <span className="px-2 py-0.5 rounded bg-sky-100 text-sky-800 border border-sky-300 font-mono font-extrabold text-[11px]">
                  ⏳ PENDING (پیش‌رو)
                </span>
              )}
            </>
          )}
        </div>

        <button
          type="button"
          disabled={isEnsemble}
          onClick={onCopyToManualFilters}
          className="h-8 px-3 rounded-md bg-sky-700 hover:bg-sky-800 text-white text-xs font-bold flex items-center gap-1.5 shadow-2xs disabled:opacity-40 disabled:cursor-not-allowed"
          title={
            isEnsemble
              ? 'در حالت فرمول توافقی چندپایه، ابتدا با دکمه پرش روی یکی از فرمول‌های عضو سوییچ کنید'
              : 'انتقال پله‌های اعمال‌شده به تب ۱ (Excel AutoFilter)'
          }
        >
          <CopyCheck className="h-3.5 w-3.5" />
          <span>بازکردن همین پله‌ها در فیلتر دستی AutoFilter</span>
        </button>
      </div>

      {/* Dedicated Daily ($50 KXGOLDD) & Weekly ($100 KXGOLDW) AutoPilot Budget Bar */}
      <div
        data-testid="autorun-autopilot-budgets-bar"
        className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl border border-amber-300 bg-gradient-to-l from-amber-50/90 via-white to-indigo-50/70 text-xs shadow-2xs"
      >
        <div className="flex flex-wrap items-center gap-2">
          <Bot className="h-4 w-4 text-amber-700 shrink-0" />
          <span className="font-extrabold text-slate-900">
            بودجه‌های فعال اتوپایلوت طلا (DUAL_ATM_PULLBACK_V1 · ایزوله gfp):
          </span>
          <span
            data-testid="autorun-autopilot-mode-badge"
            className={`px-2 py-0.5 rounded border text-[11px] font-extrabold ${
              apStatus?.config?.enabled
                ? apStatus.config.execution_mode === 'LIVE'
                  ? 'bg-rose-100 text-rose-900 border-rose-300'
                  : 'bg-emerald-100 text-emerald-900 border-emerald-300'
                : 'bg-slate-100 text-slate-700 border-slate-300'
            }`}
          >
            {apStatus?.config?.enabled
              ? `اتوپایلوت ${apStatus.config.execution_mode} فعال`
              : 'اتوپایلوت آماده'}
          </span>
          {effPriceSync?.last_settled_date && (
            <span
              dir="ltr"
              data-testid="autorun-price-sync-pill"
              className="px-2 py-0.5 rounded bg-emerald-50 border border-emerald-300 text-emerald-900 font-mono text-[11px] font-extrabold ltr-num"
            >
              GC=F 17:00 NY ≤ {effPriceSync.last_settled_date}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Daily KXGOLDD Base Budget ($50 -> 3/3=$50, 2/3=$25) */}
          <div className="flex items-center gap-1.5 rounded-lg border border-sky-300 bg-white px-2.5 py-1">
            <label className="inline-flex items-center gap-1 font-extrabold text-sky-950 cursor-pointer">
              <input
                type="checkbox"
                checked={dailyEnabledDraft}
                onChange={(e) => setDailyEnabledDraft(e.target.checked)}
                data-testid="autorun-daily-enabled-checkbox"
                className="accent-sky-700 h-3.5 w-3.5"
              />
              <span>روزانه KXGOLDD ($):</span>
            </label>
            <input
              dir="ltr"
              type="number"
              min={1}
              step="1"
              value={dailyBudgetDraft}
              onChange={(e) => setDailyBudgetDraft(Math.max(1, Number(e.target.value) || 50))}
              data-testid="autorun-daily-budget-input"
              className="h-7 w-16 rounded border border-sky-300 bg-sky-50/50 px-1.5 font-mono text-xs font-extrabold text-center ltr-num"
            />
            <span dir="ltr" className="text-[10px] font-mono font-bold text-slate-600 ltr-num">
              (3/3=${dailyBudgetDraft} · 2/3=${(dailyBudgetDraft * 0.5).toFixed(0)})
            </span>
          </div>

          {/* Weekly KXGOLDW Base Budget ($100 -> 3/3=$100, 2/3=$50) */}
          <div className="flex items-center gap-1.5 rounded-lg border border-indigo-300 bg-white px-2.5 py-1">
            <label className="inline-flex items-center gap-1 font-extrabold text-indigo-950 cursor-pointer">
              <input
                type="checkbox"
                checked={weeklyEnabledDraft}
                onChange={(e) => setWeeklyEnabledDraft(e.target.checked)}
                data-testid="autorun-weekly-enabled-checkbox"
                className="accent-indigo-700 h-3.5 w-3.5"
              />
              <span>هفتگی KXGOLDW ($):</span>
            </label>
            <input
              dir="ltr"
              type="number"
              min={1}
              step="1"
              value={weeklyBudgetDraft}
              onChange={(e) => setWeeklyBudgetDraft(Math.max(1, Number(e.target.value) || 100))}
              data-testid="autorun-weekly-budget-input"
              className="h-7 w-16 rounded border border-indigo-300 bg-indigo-50/50 px-1.5 font-mono text-xs font-extrabold text-center ltr-num"
            />
            <span dir="ltr" className="text-[10px] font-mono font-bold text-slate-600 ltr-num">
              (3/3=${weeklyBudgetDraft} · 2/3=${(weeklyBudgetDraft * 0.5).toFixed(0)})
            </span>
          </div>

          <button
            type="button"
            onClick={handleSaveAutoPilotBudgets}
            disabled={savingBudgets}
            data-testid="autorun-save-budgets-btn"
            className="h-8 px-3 rounded-lg bg-amber-600 hover:bg-amber-700 text-white text-xs font-extrabold inline-flex items-center gap-1.5 shadow-2xs transition disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" />
            <span>{savingBudgets ? 'در حال ذخیره...' : 'ذخیره بودجه روزانه و هفتگی'}</span>
          </button>
        </div>
      </div>

      {/* Deterministic Excel Tie-Break Banner (when UP == DOWN) */}
      {data?.tie_broken_by && (
        <div className="rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2 text-xs text-amber-950 flex items-center gap-2">
          <Scale className="h-4 w-4 text-amber-700 shrink-0" />
          <span>
            <b>گره‌گشایی قطعی در زیرمجموعه اکسل (بدون حذف {isWeekly ? 'هفته' : 'روز'}):</b>{' '}
            {data.tie_broken_by} ➔ سیگنال نهایی:{' '}
            <b className="font-mono">{data.predicted_dir}</b>
          </span>
        </div>
      )}

      {/* Box 1: Collapsible Progressive Narrowing Trace Table OR Ensemble Member Status Table */}
      <CollapsibleBox
        storageKey="tab2_narrowing_steps"
        title={
          isEnsemble && ensMeta
            ? `۱. وضعیت اجرای Read-Only اعضای فرمول توافقی (${ensMeta.name} — حذف اشتراک تکراری: ${ensMeta.deduplicated_overlap_removed} از ${ensMeta.raw_twins_sum})`
            : `۱. مراحل باریک‌سازی پله‌به‌پله در محدوده دیتای اکسل (حداقل نمونه مجاز: ${
                data?.min_samples ?? 5
              } ${isWeekly ? 'هفته' : 'ردیف'})`
        }
        icon={
          isEnsemble ? (
            <GitMerge className="h-3.5 w-3.5 text-indigo-700" />
          ) : (
            <ListFilter className="h-3.5 w-3.5 text-sky-700" />
          )
        }
        summaryPills={stepsSummaryPills}
        headerRight={
          <span className="font-mono text-[11px] text-slate-400">{data?.query_ms ?? 0} ms</span>
        }
        bodyClassName="p-0 border-t border-slate-200"
      >
        {isEnsemble && ensMeta ? (
          <div className="overflow-x-auto" data-testid="tab2-ensemble-members-table">
            <table className="w-full text-xs" dir="rtl">
              <thead className="bg-slate-100 border-b border-slate-200 text-slate-600 font-bold">
                <tr>
                  <th className="px-3 py-2 text-right w-14">#</th>
                  <th className="px-3 py-2 text-right">فرمول عضو (Read-Only)</th>
                  <th className="px-3 py-2 text-right">خلاصه پله‌های اعمال‌شده عضو</th>
                  <th className="px-3 py-2 text-center w-28">تنظیمات عضو</th>
                  <th className="px-3 py-2 text-center w-32">رأی و خلوص عضو</th>
                  <th className="px-3 py-2 text-center w-32">همزادهای عضو</th>
                  <th className="px-3 py-2 text-center w-48">وضعیت در استخر نهایی</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {ensMeta.members.map((m) => {
                  const included = m.pool_status === 'INCLUDED';
                  return (
                    <tr
                      key={m.chain_id}
                      data-testid={`tab2-ensemble-member-row-${m.chain_id}`}
                      className={
                        included ? 'bg-white hover:bg-slate-50' : 'bg-rose-50/35 text-slate-500'
                      }
                    >
                      <td className="px-3 py-2 font-mono font-bold text-slate-600">
                        M{m.member_index}
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-extrabold text-slate-900">{m.short_label}</span>
                          <span className="rounded bg-slate-900 text-amber-300 px-1.5 py-0.2 font-mono text-[10px] font-bold">
                            {m.method_badge}
                          </span>
                          {onSelectChainId && (
                            <button
                              type="button"
                              onClick={() => onSelectChainId(m.chain_id)}
                              className="px-1.5 py-0.2 rounded border border-sky-300 bg-sky-50 hover:bg-sky-100 text-sky-900 text-[10px] font-bold inline-flex items-center gap-0.5"
                            >
                              <span>پرش</span>
                              <ArrowUpLeft className="h-2.5 w-2.5" />
                            </button>
                          )}
                        </div>
                        <div className="text-[11px] text-slate-500 mt-0.5">{m.name}</div>
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-sky-900" dir="ltr">
                        {m.applied_preview}
                      </td>
                      <td className="px-3 py-2 text-center font-mono text-[11px] text-slate-600" dir="ltr">
                        min={m.min_samples} · {m.order_mode}
                      </td>
                      <td className="px-3 py-2 text-center">
                        <div className="inline-flex items-center gap-1.5">
                          <ResultBadge dir={m.predicted_dir} />
                          <span dir="ltr" className="font-mono font-extrabold text-slate-900">
                            {m.confidence_pct.toFixed(1)}%
                          </span>
                        </div>
                      </td>
                      <td className="px-3 py-2 text-center font-mono font-bold text-slate-800" dir="ltr">
                        {m.final_count} ({m.up_count}U/{m.down_count}D)
                      </td>
                      <td className="px-3 py-2 text-center font-bold">
                        {included ? (
                          <span
                            data-testid="member-status-included"
                            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[11px] font-extrabold ${
                              m.is_aligned
                                ? 'bg-emerald-50 text-emerald-800 border-emerald-300'
                                : 'bg-amber-50 text-amber-900 border-amber-300'
                            }`}
                          >
                            <CheckCircle2 className="h-3 w-3" />
                            <span>
                              {m.is_aligned ? 'INCLUDED (هم‌سو)' : 'INCLUDED (اقلیت در Union)'}
                            </span>
                          </span>
                        ) : (
                          <span
                            data-testid="member-status-excluded"
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-rose-50 text-rose-800 border border-rose-300 text-[11px] font-extrabold"
                          >
                            <XCircle className="h-3 w-3" />
                            <span>EXCLUDED_MINORITY</span>
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs" dir="rtl">
              <thead className="bg-slate-100 border-b border-slate-200 text-slate-600 font-bold">
                <tr>
                  <th className="px-3 py-2 text-right w-16">مرحله</th>
                  <th className="px-3 py-2 text-right">ستون اولویت</th>
                  <th className="px-3 py-2 text-right">
                    {isWeekly ? 'مقدار هفته هدف / بازه مقید به اکسل' : 'مقدار روز هدف / بازه مقید به اکسل'}
                  </th>
                  <th className="px-3 py-2 text-center w-24">ردیف قبل</th>
                  <th className="px-3 py-2 text-center w-28">ردیف بعد</th>
                  <th className="px-3 py-2 text-center w-40">وضعیت اعمال</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.steps || []).map((st) => {
                  const applied = st.status === 'APPLIED';
                  return (
                    <tr
                      key={st.step}
                      className={applied ? 'bg-white hover:bg-slate-50' : 'bg-slate-50/60 text-slate-400'}
                    >
                      <td className="px-3 py-2 font-mono font-bold text-slate-600">#{st.step}</td>
                      <td className="px-3 py-2">
                        <span dir="ltr" className="font-mono font-bold text-slate-900">
                          <span className="text-sky-700 mr-1">{st.excel_letter}:</span>
                          {st.name}
                        </span>
                        <span className="text-[11px] text-slate-500 mr-2">({st.persian_label})</span>
                      </td>
                      <td className="px-3 py-2 font-mono font-bold text-sky-800" dir="ltr">
                        {st.applied_value}
                      </td>
                      <td className="px-3 py-2 text-center font-mono text-slate-600">
                        {st.before_count.toLocaleString()}
                      </td>
                      <td
                        className={`px-3 py-2 text-center font-mono font-extrabold ${
                          applied ? 'text-emerald-700' : 'text-amber-600'
                        }`}
                      >
                        {applied
                          ? st.after_count.toLocaleString()
                          : `${st.after_count.toLocaleString()} (خام: ${st.raw_candidate_count})`}
                      </td>
                      <td className="px-3 py-2 text-center font-bold">
                        {applied ? (
                          <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px]">
                            {st.status_label}
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200 text-[11px]">
                            {st.status_label}
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </CollapsibleBox>

      {/* Box 2: Collapsible Kalshi 17:00 ET Barbell Targets, Live Board & Blotter */}
      <KalshiTargetLadderPanel
        key={`tab2-kalshi-${budgetRefreshTick}`}
        kalshi={data?.kalshi_targets}
        profileId={data?.profile_id}
        chainId={activeChainId}
        timeframe={timeframe}
        onSwitchTimeframe={onSwitchTimeframe}
        sourceMode="auto"
        collapsible
        defaultExpanded={true}
        storageKeyPrefix="tab2_kalshi"
        customBasePrice={customBasePrice}
        onChangeCustomBasePrice={onChangeCustomBasePrice}
        scalingMode={scalingMode}
        onChangeScalingMode={onChangeScalingMode}
        strikeStep={strikeStep}
        onChangeStrikeStep={onChangeStrikeStep}
        onSelectRefDate={onChangeTargetDate}
      />

      {/* Box 3: Collapsible Exact Surviving Excel Rows (with Overlap 1..5 & Projected_Close columns) */}
      <CollapsibleBox
        storageKey="tab2_final_twins"
        title={
          <>
            ۲.{' '}
            {isEnsemble
              ? isWeekly
                ? 'استخر یکتای هفته‌های همزاد نهایی (بدون تکرار تاریخ)'
                : 'استخر یکتای همزادهای نهایی اکسل (بدون تکرار تاریخ)'
              : isWeekly
              ? 'هفته‌های نهایی فیلترشده از دیتابیس اکسل'
              : 'ردیف‌های نهایی فیلترشده از دیتابیس اکسل'}{' '}
            (<span className="font-mono">{data?.final_count ?? 0}</span>{' '}
            {isWeekly ? 'هفته همزاد جمع خام' : 'ردیف مشابه واقعی'})
          </>
        }
        icon={<Layers className="h-3.5 w-3.5 text-emerald-700" />}
        summaryPills={twinsSummaryPills}
        headerRight={
          <span className="text-[11px] text-slate-500">
            کلیک روی تاریخ هر ردیف = انتخاب به عنوان {isWeekly ? 'هفته هدف ★' : 'روز هدف ★'}
          </span>
        }
        bodyClassName="p-0 border-t border-slate-200"
      >
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-right" dir="rtl">
            <thead className="bg-slate-100 border-b border-slate-200 text-slate-600 font-mono text-[10px] font-bold uppercase">
              <tr>
                <th className="px-2.5 py-2 text-center w-12">#</th>
                <th className="px-2.5 py-2 text-right">{isWeekly ? 'WEEK END' : 'DATE'}</th>
                {isEnsemble && (
                  <th className="px-2.5 py-2 text-center bg-indigo-50 text-indigo-950">
                    OVERLAP (اشتراک)
                  </th>
                )}
                <th className="px-2.5 py-2 text-right">{isWeekly ? 'TYPE' : 'DAY'}</th>
                <th className="px-2.5 py-2 text-right">PRICE</th>
                <th className="px-2.5 py-2 text-right">Δ USD</th>
                <th className="px-2.5 py-2 text-right">RET %</th>
                <th className="px-2.5 py-2 text-right bg-amber-50 text-amber-950">
                  PROJ CLOSE (17:00)
                </th>
                <th className="px-2.5 py-2 text-center">RESULT</th>
                <th className="px-2 py-2 text-center">PRIM-1</th>
                <th className="px-2 py-2 text-center">PRIM-2</th>
                <th className="px-2 py-2 text-center">PRIM-3</th>
                <th className="px-2 py-2 text-center">PRIM-4</th>
                <th className="px-2 py-2 text-center">FINAL-1</th>
                <th className="px-2 py-2 text-center">FINAL-2</th>
                <th className="px-2 py-2 text-center">FINAL-3</th>
                <th className="px-2 py-2 text-center">FINAL-4</th>
                <th className="px-2.5 py-2 text-center">GEO-FIG</th>
                <th className="px-2.5 py-2 text-center">BCD</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.final_rows || []).map((row) => {
                const projClose =
                  effectiveP0 > 0
                    ? scalingMode === 'dollar'
                      ? row.price_change !== null
                        ? effectiveP0 + row.price_change
                        : null
                      : row.return_pct !== null
                      ? effectiveP0 * (1.0 + row.return_pct / 100.0)
                      : null
                    : row.projected_close ?? null;

                const ovCount = row.overlap_count ?? 1;
                const incTotal = ensMeta?.included_members_count ?? ensMeta?.total_members ?? 1;

                return (
                  <tr key={row.row_order} className="hover:bg-sky-50/40">
                    <td className="px-2.5 py-2 text-center text-slate-400 font-mono">{row.row_order}</td>
                    <td className="px-2.5 py-2 font-mono font-bold text-slate-800 whitespace-nowrap">
                      <button
                        type="button"
                        onClick={() => onChangeTargetDate(row.date)}
                        className="hover:text-sky-700 hover:underline"
                      >
                        {row.date}
                      </button>
                    </td>
                    {isEnsemble && (
                      <td className="px-2.5 py-2 text-center bg-indigo-50/40 whitespace-nowrap">
                        <span
                          data-testid="twin-overlap-badge"
                          title={(row.matched_members || []).join(' + ')}
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border font-mono text-[10px] font-extrabold ${
                            ovCount >= 3
                              ? 'bg-emerald-100 border-emerald-400 text-emerald-950'
                              : ovCount === 2
                              ? 'bg-indigo-100 border-indigo-300 text-indigo-950'
                              : 'bg-white border-slate-300 text-slate-700'
                          }`}
                        >
                          <span>
                            Overlap {ovCount}/{incTotal}
                          </span>
                        </span>
                      </td>
                    )}
                    <td className="px-2.5 py-2 font-mono text-[11px] text-slate-500 whitespace-nowrap">
                      {row.day}
                      {isWeekly && (row.days_badge || row.cells?.Is_Same_Weekday) ? (
                        <span className="ml-1 px-1 py-0.2 rounded bg-indigo-50 border border-indigo-200 text-indigo-800 text-[10px] font-extrabold">
                          {row.days_badge || row.cells?.Is_Same_Weekday}
                        </span>
                      ) : null}
                    </td>
                    <td className="px-2.5 py-2 font-mono text-slate-700 whitespace-nowrap">
                      {formatPrice(row.price)}
                    </td>
                    <td
                      dir="ltr"
                      className={`px-2.5 py-2 font-mono font-bold whitespace-nowrap ${
                        (row.price_change || 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'
                      }`}
                    >
                      {row.price_change !== null
                        ? `${row.price_change >= 0 ? '+' : ''}${row.price_change.toFixed(2)}`
                        : '—'}
                    </td>
                    <td
                      dir="ltr"
                      className={`px-2.5 py-2 font-mono font-semibold whitespace-nowrap ${
                        (row.return_pct || 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'
                      }`}
                    >
                      {row.return_pct !== null
                        ? `${row.return_pct >= 0 ? '+' : ''}${row.return_pct.toFixed(2)}%`
                        : '—'}
                    </td>
                    <td
                      dir="ltr"
                      data-testid="twin-projected-close"
                      className="px-2.5 py-2 font-mono font-extrabold text-amber-950 bg-amber-50/55 whitespace-nowrap"
                    >
                      {projClose !== null ? `$${formatPrice(projClose)}` : '—'}
                    </td>
                    <td className="px-2.5 py-2 text-center">
                      <ResultBadge dir={row.actual_dir} />
                    </td>
                    {row.prim.map((v, idx) => (
                      <td key={`ap-${idx}`} className="px-2 py-2 text-center">
                        <ElementCell value={v} />
                      </td>
                    ))}
                    {row.final.map((v, idx) => (
                      <td key={`af-${idx}`} className="px-2 py-2 text-center">
                        <ElementCell value={v} />
                      </td>
                    ))}
                    <td className="px-2.5 py-2 text-center font-mono font-bold tracking-widest text-violet-700">
                      {row.geo_fig || '—'}
                    </td>
                    <td dir="ltr" className="px-2.5 py-2 text-center font-mono font-bold text-sky-800">
                      {row.cells?.BCD_Phase || '—'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </CollapsibleBox>
    </div>
  );
};
