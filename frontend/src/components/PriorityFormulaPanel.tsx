import React, { useMemo, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpLeft,
  BarChart3,
  CheckCircle2,
  CopyCheck,
  GitMerge,
  Layers,
  Lock,
  Plus,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
  XCircle,
  Zap,
} from 'lucide-react';
import {
  AutoRunResponse,
  ChainStep,
  ColumnDefaultTolerance,
  ColumnSchemaItem,
  FormulaConsensusPayload,
  PriorityChain,
  PriorityChainSavePayload,
  PriorityChainSaveResponse,
  TimeframeMode,
  WeeklyScheduleResponse,
} from '../types';
import { CollapsibleBox } from './CollapsibleBox';
import { FormulaConsensusBadge } from './FormulaConsensusBadge';
import { ResultBadge } from './TableBadges';

interface Props {
  timeframe?: TimeframeMode;
  allColumns: ColumnSchemaItem[];
  columnDefaults?: Record<string, ColumnDefaultTolerance>;
  chains: PriorityChain[];
  activeChain: PriorityChain | null;
  liveAuto?: AutoRunResponse | null;
  workingSteps: ChainStep[];
  workingOrderMode: 'priority' | 'largest_freq';
  isLockedDraftModified?: boolean;
  onRevertLockedDraft?: () => void;
  formulaConsensus?: FormulaConsensusPayload | null;
  scorecardWindow: string;
  onChangeScorecardWindow: (w: string) => void;
  scorecardData: WeeklyScheduleResponse | null;
  minSamples: number;
  onChangeMinSamples: (n: number) => void;
  onUpdateWorkingChain: (patch: {
    steps?: ChainStep[];
    min_samples?: number;
    order_mode?: 'priority' | 'largest_freq';
  }) => Promise<void>;
  onSaveChain: (payload: PriorityChainSavePayload) => Promise<PriorityChainSaveResponse | void>;
  onCopyChainToManualFilters: () => void;
  onOpenWeeklyTab: () => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

function formatChainOptionLabel(ch: PriorityChain): string {
  if (ch.name.startsWith('🔒')) return ch.name;
  if (ch.locked_builtin) return `🔒 ${ch.name}`;
  return ch.name;
}

export const PriorityFormulaPanel: React.FC<Props> = ({
  timeframe = 'daily',
  allColumns,
  columnDefaults = {},
  chains,
  activeChain,
  liveAuto = null,
  workingSteps,
  workingOrderMode,
  isLockedDraftModified = false,
  onRevertLockedDraft,
  formulaConsensus,
  scorecardWindow,
  onChangeScorecardWindow,
  scorecardData,
  minSamples,
  onChangeMinSamples,
  onUpdateWorkingChain,
  onSaveChain,
  onCopyChainToManualFilters,
  onOpenWeeklyTab,
  onNotify,
}) => {
  const [addColKey, setAddColKey] = useState<string>('');
  const [addTol, setAddTol] = useState<string>('0');
  const [saveNewName, setSaveNewName] = useState<string>('');
  const [showSaveModal, setShowSaveModal] = useState<boolean>(false);

  const isWeekly = timeframe === 'weekly';
  const isEnsembleActive = Boolean(activeChain?.is_ensemble);
  const ensembleMeta = isEnsembleActive ? liveAuto?.ensemble ?? null : null;
  const steps = workingSteps;
  const summary = scorecardData?.summary;

  const groupedChains = useMemo(() => {
    const baseBuiltins: PriorityChain[] = [];
    const discoveryAndCustom: PriorityChain[] = [];
    const ensembles: PriorityChain[] = [];
    for (const ch of chains) {
      if (ch.is_ensemble) {
        ensembles.push(ch);
      } else if (ch.locked_builtin) {
        baseBuiltins.push(ch);
      } else {
        discoveryAndCustom.push(ch);
      }
    }
    return { baseBuiltins, discoveryAndCustom, ensembles };
  }, [chains]);

  const colMap = useMemo(() => {
    const m: Record<string, ColumnSchemaItem> = {};
    for (const c of allColumns) m[c.col_key] = c;
    return m;
  }, [allColumns]);

  // Allowed predictive columns (A..CI, excluding outcome CJ..CP, blank separators, raw date/row IDs, and constant A:DAY in weekly)
  const predictiveCols = useMemo(
    () =>
      allColumns.filter((c) => {
        if (c.kind === 'blank' || c.kind === 'date' || c.is_outcome) return false;
        if (c.col_key === 'Row') return false;
        if (isWeekly && (c.col_key === 'DAY' || c.col_key === 'Weekday')) return false;
        if (!isWeekly && c.col_key === 'Is_Same_Weekday') return false;
        return true;
      }),
    [allColumns, isWeekly]
  );

  const resolveEmpiricalStepDefault = (colKey: string): { mode: 'exact' | 'range'; tolerance: number } => {
    const emp = columnDefaults[colKey];
    if (emp) {
      return {
        mode: emp.mode,
        tolerance: emp.mode === 'range' ? emp.tolerance : 0,
      };
    }
    const meta = colMap[colKey];
    if (meta?.has_numeric) {
      return { mode: 'range', tolerance: 1 };
    }
    return { mode: 'exact', tolerance: 0 };
  };

  const handleToggleStep = async (idx: number) => {
    const next = steps.map((s, i) => (i === idx ? { ...s, enabled: !s.enabled } : s));
    await onUpdateWorkingChain({ steps: next });
  };

  const handleMoveStep = async (idx: number, dir: -1 | 1) => {
    const target = idx + dir;
    if (target < 0 || target >= steps.length) return;
    const next = [...steps];
    const [picked] = next.splice(idx, 1);
    next.splice(target, 0, picked);
    await onUpdateWorkingChain({ steps: next });
  };

  const handleRemoveStep = async (idx: number) => {
    const next = steps.filter((_, i) => i !== idx);
    await onUpdateWorkingChain({ steps: next });
  };

  const handleChangeStepColumn = async (idx: number, nextColKey: string) => {
    if (!nextColKey) return;
    const def = resolveEmpiricalStepDefault(nextColKey);
    const next = steps.map((s, i) =>
      i === idx
        ? {
            ...s,
            col_key: nextColKey,
            mode: def.mode,
            tolerance: def.tolerance,
            label: undefined,
          }
        : s
    );
    await onUpdateWorkingChain({ steps: next });
  };

  const handleChangeStepTol = async (idx: number, nextTol: number) => {
    const next = steps.map((s, i) =>
      i === idx
        ? {
            ...s,
            tolerance: nextTol,
            mode: (nextTol > 0 ? 'range' : 'exact') as 'exact' | 'range',
          }
        : s
    );
    await onUpdateWorkingChain({ steps: next });
  };

  const handleSelectAddCol = (nextColKey: string) => {
    setAddColKey(nextColKey);
    if (!nextColKey) {
      setAddTol('0');
      return;
    }
    const def = resolveEmpiricalStepDefault(nextColKey);
    setAddTol(String(def.tolerance));
  };

  const handleAddStep = async () => {
    if (!addColKey) return;
    const meta = colMap[addColKey];
    const emp = columnDefaults[addColKey];
    const canNum = emp ? emp.has_numeric_bounds : Boolean(meta?.has_numeric);
    const t = canNum ? Math.max(0, Number(addTol) || 0) : 0;
    const next: ChainStep[] = [
      ...steps,
      {
        col_key: addColKey,
        mode: t > 0 ? 'range' : 'exact',
        tolerance: t,
        enabled: true,
      },
    ];
    await onUpdateWorkingChain({ steps: next });
    setAddColKey('');
    setAddTol('0');
  };

  const normalizePanelSteps = (rawSteps: ChainStep[]): ChainStep[] =>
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

  const handleSaveIntoDiscoverySlot = async (slotNum: 1 | 2) => {
    if (!activeChain || activeChain.is_ensemble) return;
    const slotId = isWeekly ? `weekly_discovery_${slotNum}` : `daily_discovery_${slotNum}`;
    const exactSteps = normalizePanelSteps(steps);
    const saved = await onSaveChain({
      timeframe,
      chain_id: slotId,
      active_chain_id: slotId,
      method_badge: isWeekly ? `WEEKLY-DISC-${slotNum}` : `DAILY-DISC-${slotNum}`,
      order_mode: workingOrderMode,
      min_samples: minSamples,
      min_rows: minSamples,
      max_cap: activeChain.max_cap ?? null,
      steps: exactSteps,
    });
    const verifiedMin = saved?.saved_chain?.min_rows ?? saved?.saved_chain?.min_samples ?? minSamples;
    onNotify(
      `فرمول فعلی با حداقل ${verifiedMin} ردیف به صورت اتمیک در اسلات «🧪 فرمول کشف ${slotNum}» روی دیسک ذخیره و فعال شد.`
    );
  };

  const handleSaveAsNewFormula = async () => {
    if (!activeChain || activeChain.is_ensemble) return;
    const cleanName = saveNewName.trim();
    const exactSteps = normalizePanelSteps(steps);
    await onSaveChain({
      timeframe,
      name: cleanName || undefined,
      method_badge: isWeekly ? 'WEEKLY-USER' : 'USER-PRIO',
      order_mode: workingOrderMode,
      min_samples: minSamples,
      min_rows: minSamples,
      max_cap: activeChain.max_cap ?? null,
      steps: exactSteps,
    });
    setSaveNewName('');
    setShowSaveModal(false);
    onNotify(
      isWeekly
        ? 'فرمول اولویت هفتگی جدید به لیست فرمول‌ها اضافه و فعال شد.'
        : 'فرمول اولویت جدید در بانک فرمول‌ها ذخیره و فعال شد.'
    );
  };

  const handleDeleteOrClearSlot = async () => {
    if (!activeChain || activeChain.locked_builtin || activeChain.is_ensemble) return;
    const wasDisc = Boolean(activeChain.is_discovery_slot);
    await onSaveChain({ timeframe, delete_chain_id: activeChain.id });
    onNotify(
      wasDisc
        ? 'اسلات کشف پاک‌سازی شد و آماده ذخیره فرمول جدید است.'
        : 'فرمول سفارشی حذف شد.'
    );
  };

  const windowOptions: ReadonlyArray<readonly [string, string]> = isWeekly
    ? [
        ['3m', '۳ ماه اخیر (~۱۳ هفته)'],
        ['6m', '۶ ماه اخیر (~۲۶ هفته)'],
        ['1y', '۱ سال اخیر (~۵۲ هفته)'],
        ['2y', '۲ سال اخیر (~۱۰۴ هفته)'],
      ]
    : [
        ['1m', '۱ ماه اخیر (~۲۲ روز)'],
        ['3m', '۳ ماه اخیر (~۶۵ روز)'],
        ['6m', '۶ ماه اخیر (~۱۳۰ روز)'],
        ['1y', '۱ سال اخیر (~۲۶۰ روز)'],
      ];

  const pendingCount = summary?.pending_days ?? (isWeekly ? 11 : 52);

  const kpiCollapsedPills = summary ? (
    <>
      <span className="rounded bg-amber-100 border border-amber-300 text-amber-950 px-2 py-0.5 font-mono font-extrabold ltr-num">
        Win: {summary.overall_win_rate_pct.toFixed(1)}%
      </span>
      <span className="rounded bg-emerald-50 border border-emerald-300 text-emerald-900 px-2 py-0.5 font-mono font-bold ltr-num">
        {summary.settled_wins}W / {summary.settled_losses}L
      </span>
      <span
        dir="ltr"
        className={`rounded border px-2 py-0.5 font-mono font-bold ${
          summary.total_pnl_usd >= 0
            ? 'bg-teal-50 border-teal-300 text-teal-900'
            : 'bg-rose-50 border-rose-300 text-rose-800'
        }`}
      >
        {summary.total_pnl_usd >= 0 ? '+' : ''}${summary.total_pnl_usd.toFixed(1)}
      </span>
      {summary.overall_tp1_hit_pct !== undefined && (
        <span className="rounded bg-sky-50 border border-sky-200 text-sky-900 px-2 py-0.5 font-mono font-bold ltr-num">
          TP1: {summary.overall_tp1_hit_pct.toFixed(1)}%
        </span>
      )}
    </>
  ) : null;

  const enabledStepsPreview = steps
    .filter((s) => s.enabled)
    .map((s) => s.col_key.replace('ELE-', ''))
    .slice(0, 5)
    .join(' → ');

  const chainCollapsedPills = activeChain ? (
    <>
      <span className="rounded bg-slate-900 text-amber-300 px-2 py-0.5 font-bold">
        {activeChain.method_badge}
      </span>
      {isEnsembleActive ? (
        <span className="rounded bg-indigo-50 border border-indigo-300 text-indigo-950 px-2 py-0.5 font-bold">
          {ensembleMeta
            ? `${ensembleMeta.vote_badge} · ${
                ensembleMeta.pool_mode === 'aligned' ? 'Aligned' : 'Union'
              } · N=${ensembleMeta.unique_twins_count}`
            : activeChain.pool_mode === 'aligned'
            ? 'استخر هم‌جهت اکثریت (Aligned)'
            : 'استخر یکتای کل (Union)'}
        </span>
      ) : (
        <span dir="ltr" className="rounded bg-white border border-slate-300 text-slate-800 px-2 py-0.5 font-mono font-bold">
          {enabledStepsPreview || '—'}
        </span>
      )}
    </>
  ) : null;

  return (
    <section
      id="priority-winloss-scorecard"
      data-testid="priority-winloss-scorecard"
      className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-xs space-y-2.5"
    >
      {/* Top Bar: Title + Window Switcher + Walk-Forward Badge + Live Formula Consensus + Copy to Manual */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5">
            <Sparkles className="h-4 w-4 text-amber-500" />
            <h2 className="text-xs sm:text-sm font-extrabold text-slate-900">
              {isWeekly
                ? 'کارنامه برد و باخت هفتگی (جمع خام ۷۹۰ هفته ↔ KXGOLDW) و زنجیره اولویت هفتگی'
                : 'کارنامه برد و باخت بدون نشت داده و زنجیره اولویت ستون‌ها (100% Excel Bounds)'}
            </h2>
          </div>

          <div className="inline-flex rounded-lg border border-slate-300 bg-slate-100 p-0.5 text-[11px]">
            {windowOptions.map(([wk, lbl]) => (
              <button
                key={wk}
                id={`scorecard-window-${wk}`}
                type="button"
                onClick={() => onChangeScorecardWindow(wk)}
                className={`px-2.5 py-1 rounded-md font-bold transition-colors ${
                  scorecardWindow === wk
                    ? 'bg-slate-900 text-amber-300 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-950'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>

          <span
            className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-bold ${
              isWeekly
                ? 'bg-indigo-50 border-indigo-200 text-indigo-900'
                : 'bg-sky-50 border-sky-200 text-sky-800'
            }`}
          >
            <ShieldCheck className="h-3.5 w-3.5 text-sky-600" />
            <span>
              {isWeekly
                ? 'Walk-Forward (Week_End < Target) · پوشش ۱۰۰٪ هفته‌ها'
                : 'Walk-Forward (< Target) · پوشش ۱۰۰٪ روزها'}
            </span>
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {formulaConsensus && (
            <FormulaConsensusBadge
              consensus={formulaConsensus}
              activeChainId={activeChain?.id}
              onSelectChainId={(cid) => onSaveChain({ chain_id: cid })}
              variant="light"
            />
          )}

          <button
            id="copy-chain-to-manual-btn"
            type="button"
            disabled={isEnsembleActive}
            onClick={onCopyChainToManualFilters}
            className="h-7 px-2.5 rounded-md border border-sky-300 bg-sky-50 hover:bg-sky-100 text-sky-900 text-[11px] font-bold flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed"
            title={
              isEnsembleActive
                ? 'در حالت فرمول توافقی چندپایه، کپی مستقیم پله‌ها غیرفعال است (با دکمه پرش به هر عضو سوییچ کنید)'
                : 'کپی مقادیر هدف در ستون‌های زنجیره اولویت فعال به پنل فیلتر دستی اکسل'
            }
          >
            <CopyCheck className="h-3.5 w-3.5 text-sky-700" />
            <span>
              {isWeekly ? 'کپی پله‌ها به فیلتر دستی هفته هدف' : 'کپی پله‌ها به فیلتر دستی روز هدف'}
            </span>
          </button>
        </div>
      </div>

      {/* Box 1: Collapsible 4 KPI Scorecard Cards */}
      <CollapsibleBox
        storageKey="top_kpi_cards"
        title={isWeekly ? '۴ کارت خلاصه کارنامه برد/باخت و اصابت تارگت هفتگی' : '۴ کارت خلاصه کارنامه برد/باخت و اصابت تارگت روزانه'}
        icon={<BarChart3 className="h-3.5 w-3.5 text-emerald-700" />}
        summaryPills={kpiCollapsedPills}
        className="rounded-lg border border-slate-200 bg-white overflow-hidden"
        headerClassName="px-3 py-1.5 bg-slate-50/80 hover:bg-slate-100/70 transition-colors"
        bodyClassName="p-2.5 border-t border-slate-200/70"
      >
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
          <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3.5 py-2 flex items-center justify-between">
            <div>
              <div className="text-[11px] font-bold text-emerald-900">
                {isWeekly ? 'هفته‌های برد (WIN)' : 'برد (WIN)'}
              </div>
              <div className="text-[10px] text-emerald-800/80 font-mono mt-0.5" dir="ltr">
                UP: {summary?.up_signals?.wins ?? 0}W · DN: {summary?.down_signals?.wins ?? 0}W
              </div>
              {summary?.win_day_tp1_hit_pct !== undefined && (
                <div
                  className="text-[10px] text-emerald-900 font-bold mt-0.5"
                  title="نرخ اصابت شرطی تارگت‌ها در بردها (بدون نشت داده)"
                >
                  در بردها — TP1: <span className="ltr-num">{summary.win_day_tp1_hit_pct.toFixed(1)}%</span> | TP2:{' '}
                  <span className="ltr-num">{(summary.win_day_tp2_hit_pct ?? 0).toFixed(1)}%</span>
                </div>
              )}
            </div>
            <div
              data-testid="scorecard-kpi-wins"
              className="font-mono text-xl sm:text-2xl font-extrabold text-emerald-800 tabular-nums"
            >
              {(summary?.settled_wins ?? 0).toLocaleString()}
            </div>
          </div>

          <div className="rounded-lg border border-rose-200 bg-rose-50/70 px-3.5 py-2 flex items-center justify-between">
            <div>
              <div className="text-[11px] font-bold text-rose-900">
                {isWeekly ? 'هفته‌های باخت (LOSS)' : 'باخت (LOSS)'}
              </div>
              <div className="text-[10px] text-rose-800/80 font-mono mt-0.5" dir="ltr">
                UP: {summary?.up_signals?.losses ?? 0}L · DN: {summary?.down_signals?.losses ?? 0}L
              </div>
            </div>
            <div
              data-testid="scorecard-kpi-losses"
              className="font-mono text-xl sm:text-2xl font-extrabold text-rose-800 tabular-nums"
            >
              {(summary?.settled_losses ?? 0).toLocaleString()}
            </div>
          </div>

          <div
            onClick={onOpenWeeklyTab}
            className="rounded-lg border border-amber-200 bg-amber-50/70 hover:bg-amber-100/60 px-3.5 py-2 flex items-center justify-between cursor-pointer transition-colors"
            title="کلیک برای مشاهده تفکیک کامل هفته‌به‌هفته و اصابت تارگت‌های ۱۷:۰۰"
          >
            <div>
              <div className="text-[11px] font-bold text-amber-950">درصد برد (Win Rate %)</div>
              <div className="text-[10px] text-amber-900/90 mt-0.5 font-semibold">
                {isWeekly ? (
                  <>
                    هفته‌های تسویه‌شده بازه:{' '}
                    <b className="font-mono">{summary?.settled_days ?? 0} هفته</b>
                  </>
                ) : (
                  <>
                    هفته‌های ≥۸۰٪:{' '}
                    <b className="font-mono">
                      {summary?.weeks_80_plus ?? 0}/{summary?.settled_weeks_count ?? 0}
                    </b>
                    {summary?.weeks_90_plus !== undefined && (
                      <span>
                        {' '}
                        (≥۹۰٪: <b className="font-mono">{summary.weeks_90_plus}</b>)
                      </span>
                    )}
                  </>
                )}
              </div>
              {summary?.overall_tp1_hit_pct !== undefined && (
                <div
                  data-testid="scorecard-kpi-tp-hitrate"
                  className="text-[10px] text-amber-950 font-extrabold mt-0.5"
                >
                  اصابت TP1: <span className="ltr-num">{summary.overall_tp1_hit_pct.toFixed(1)}%</span> | اصابت TP2:{' '}
                  <span className="ltr-num">{(summary.overall_tp2_hit_pct ?? 0).toFixed(1)}%</span>
                </div>
              )}
            </div>
            <div
              data-testid="scorecard-kpi-winrate"
              dir="ltr"
              className="font-mono text-xl sm:text-2xl font-extrabold text-amber-950 tabular-nums"
            >
              {summary ? `${summary.overall_win_rate_pct.toFixed(1)}%` : '—'}
            </div>
          </div>

          <div className="rounded-lg border border-teal-200 bg-teal-50/70 px-3.5 py-2 flex items-center justify-between">
            <div>
              <div className="text-[11px] font-bold text-teal-950">
                {isWeekly
                  ? `برآیند دلاری و ${pendingCount} هفته پیش‌رو`
                  : 'برآیند دلاری و ۵۲ روز پیش‌رو'}
              </div>
              <div className="text-[10px] text-teal-900/85 font-mono mt-0.5" dir="ltr">
                {pendingCount} PENDING: {summary?.pending_up ?? 0}U / {summary?.pending_down ?? 0}D · 0 Dropped
              </div>
              {summary?.overall_tp3_hit_pct !== undefined && (
                <div className="text-[10px] text-teal-900 font-bold mt-0.5">
                  اصابت اسنایپر TP3: <span className="ltr-num">{summary.overall_tp3_hit_pct.toFixed(1)}%</span>
                </div>
              )}
            </div>
            <div
              data-testid="scorecard-kpi-pnl"
              dir="ltr"
              className={`font-mono text-lg sm:text-xl font-extrabold tabular-nums ${
                (summary?.total_pnl_usd ?? 0) >= 0 ? 'text-teal-800' : 'text-rose-700'
              }`}
            >
              {(summary?.total_pnl_usd ?? 0) >= 0 ? '+' : ''}$
              {(summary?.total_pnl_usd ?? 0).toFixed(1)}
            </div>
          </div>
        </div>
      </CollapsibleBox>

      {/* Box 2: Collapsible Interactive Priority Formula / Virtual Ensemble Anatomy */}
      {activeChain && (
        <CollapsibleBox
          storageKey="top_priority_chain"
          title={
            isEnsembleActive
              ? 'فرمول اولویت فعال و کالبدشکافی زنده اعضای فرمول توافقی چندپایه (Read-Only Ensemble)'
              : 'فرمول اولویت فعال، اسلات‌های کشف ۱ و ۲ و باکس‌های انتخاب ستون (#1..#N)'
          }
          icon={
            isEnsembleActive ? (
              <GitMerge className="h-3.5 w-3.5 text-indigo-700" />
            ) : (
              <Layers className="h-3.5 w-3.5 text-sky-700" />
            )
          }
          summaryPills={chainCollapsedPills}
          className="rounded-lg border border-slate-200 bg-slate-50/90 overflow-hidden"
          headerClassName="px-3 py-1.5 bg-slate-100/80 hover:bg-slate-200/50 transition-colors"
          bodyClassName="p-2.5 border-t border-slate-200 space-y-2.5"
        >
          {/* Preset, Discovery & Virtual Ensemble Selector + Controls */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-extrabold text-slate-800">فرمول اولویت فعال:</span>
              <select
                id="active-priority-chain-select"
                data-testid="active-priority-chain-select"
                value={activeChain.id}
                onChange={(e) =>
                  onSaveChain({
                    timeframe,
                    chain_id: e.target.value,
                    active_chain_id: e.target.value,
                  })
                }
                className="h-7 rounded-md border border-slate-300 bg-white px-2 text-xs font-bold text-slate-900 focus:outline-none focus:ring-1 focus:ring-sky-600 max-w-lg"
              >
                <optgroup label="🔒 فرمول‌های پایه قفل‌شده">
                  {groupedChains.baseBuiltins.map((ch) => (
                    <option key={ch.id} value={ch.id}>
                      {formatChainOptionLabel(ch)}
                    </option>
                  ))}
                </optgroup>

                {groupedChains.discoveryAndCustom.length > 0 && (
                  <optgroup label="🧪 اسلات‌های کشف و فرمول‌های سفارشی">
                    {groupedChains.discoveryAndCustom.map((ch) => (
                      <option key={ch.id} value={ch.id}>
                        {formatChainOptionLabel(ch)}
                      </option>
                    ))}
                  </optgroup>
                )}

                {groupedChains.ensembles.length > 0 && (
                  <optgroup label="🤝 فرمول‌های توافقی چندپایه">
                    {groupedChains.ensembles.map((ch) => (
                      <option key={ch.id} value={ch.id}>
                        {formatChainOptionLabel(ch)}
                      </option>
                    ))}
                  </optgroup>
                )}
              </select>

              {isEnsembleActive ? (
                <span
                  data-testid="locked-ensemble-badge"
                  className="inline-flex items-center gap-1 rounded border border-indigo-300 bg-indigo-50 px-2 py-0.5 text-[10px] font-extrabold text-indigo-950"
                  title="فرمول توافقی مجازی قفل است و هر عضو را دقیقاً با تنظیمات مستقل خودش بدون نشت داده اجرا می‌کند"
                >
                  <Lock className="h-3 w-3 text-indigo-700" />
                  <span>توافقی قفل‌شده (Read-Only)</span>
                </span>
              ) : activeChain.locked_builtin ? (
                <span
                  data-testid="locked-builtin-badge"
                  className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-0.5 text-[10px] font-bold text-slate-700"
                  title="فرمول پایه قفل است و هرگز با ذخیره فرمول‌های جدید بازنویسی یا حذف نمی‌شود"
                >
                  <Lock className="h-3 w-3 text-amber-600" />
                  <span>پایه قفل‌شده</span>
                </span>
              ) : null}

              {!isEnsembleActive && isLockedDraftModified && (
                <span className="inline-flex items-center gap-1.5 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-950">
                  <span>ویرایش موقت فعال (برای ماندگاری در کشف ۱ یا ۲ ذخیره کنید)</span>
                  {onRevertLockedDraft && (
                    <button
                      type="button"
                      onClick={onRevertLockedDraft}
                      className="underline text-sky-800 hover:text-sky-950"
                    >
                      بازگشت به پایه
                    </button>
                  )}
                </span>
              )}

              {!isEnsembleActive && (
                <>
                  <div className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2 h-7 text-[11px]">
                    <span className="text-slate-600 font-medium">حداقل ردیف مشابه اکسل:</span>
                    <select
                      id="priority-min-samples-select"
                      value={minSamples}
                      onChange={(e) => {
                        const n = Number(e.target.value);
                        onUpdateWorkingChain({ min_samples: n });
                      }}
                      className="font-mono font-extrabold text-sky-800 bg-transparent focus:outline-none"
                    >
                      {[1, 2, 3, 4, 5, 7, 10].map((n) => (
                        <option key={n} value={n}>
                          {n} ردیف
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2 h-7 text-[11px]">
                    <span className="text-slate-600 font-medium">ترتیب اعمال:</span>
                    <select
                      id="priority-order-mode-select"
                      value={workingOrderMode}
                      onChange={(e) =>
                        onUpdateWorkingChain({
                          order_mode: e.target.value as 'priority' | 'largest_freq',
                        })
                      }
                      className="font-bold text-slate-800 bg-transparent focus:outline-none"
                    >
                      <option value="priority">به ترتیب اولویت ۱ ← ۲ ← ۳</option>
                      <option value="largest_freq">گام‌به‌گام بیشترین تکرار همزادها</option>
                    </select>
                  </div>
                </>
              )}
            </div>

            {/* Quick Save Into Discovery 1 / Discovery 2 / + New Formula / Clear or Delete Slot */}
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                id="btn-panel-save-disc1"
                data-testid="btn-panel-save-disc1"
                type="button"
                disabled={isEnsembleActive}
                onClick={() => handleSaveIntoDiscoverySlot(1)}
                className="h-7 px-2.5 rounded-md border border-indigo-300 bg-indigo-50 hover:bg-indigo-100 text-indigo-950 text-[11px] font-extrabold flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed"
                title={
                  isEnsembleActive
                    ? 'فرمول توافقی چندپایه قابل ذخیره در اسلات کشف ۱ نیست'
                    : 'ذخیره مستقیم پله‌های فعلی در اسلات دائمی «🧪 فرمول کشف ۱» بدون دست‌خوردن به فرمول‌های پایه'
                }
              >
                <Zap className="h-3 w-3 text-indigo-700" />
                <span>ذخیره تغییرات در کشف ۱</span>
              </button>

              <button
                id="btn-panel-save-disc2"
                data-testid="btn-panel-save-disc2"
                type="button"
                disabled={isEnsembleActive}
                onClick={() => handleSaveIntoDiscoverySlot(2)}
                className="h-7 px-2.5 rounded-md border border-violet-300 bg-violet-50 hover:bg-violet-100 text-violet-950 text-[11px] font-extrabold flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed"
                title={
                  isEnsembleActive
                    ? 'فرمول توافقی چندپایه قابل ذخیره در اسلات کشف ۲ نیست'
                    : 'ذخیره مستقیم پله‌های فعلی در اسلات دائمی «🧪 فرمول کشف ۲» بدون دست‌خوردن به فرمول‌های پایه یا کشف ۱'
                }
              >
                <Zap className="h-3 w-3 text-violet-700" />
                <span>ذخیره در کشف ۲</span>
              </button>

              <button
                id="btn-panel-save-new"
                data-testid="btn-panel-save-new"
                type="button"
                disabled={isEnsembleActive}
                onClick={() => setShowSaveModal((v) => !v)}
                className="h-7 px-2.5 rounded-md border border-emerald-300 bg-emerald-50 hover:bg-emerald-100 text-emerald-900 text-[11px] font-bold flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <Plus className="h-3 w-3" />
                <span>+ فرمول جدید</span>
              </button>

              {!activeChain.locked_builtin &&
                !isEnsembleActive &&
                (!activeChain.is_discovery_slot || !activeChain.is_empty) && (
                  <button
                    id="btn-panel-delete-or-clear"
                    data-testid="btn-panel-delete-or-clear"
                    type="button"
                    onClick={handleDeleteOrClearSlot}
                    className="h-7 px-2 rounded-md border border-rose-300 bg-white hover:bg-rose-50 text-rose-700 text-[11px] font-bold flex items-center gap-1"
                    title={
                      activeChain.is_discovery_slot
                        ? 'پاک‌سازی این اسلات کشف (برگشت به حالت خالی)'
                        : 'حذف این فرمول سفارشی'
                    }
                  >
                    <Trash2 className="h-3 w-3" />
                    <span>{activeChain.is_discovery_slot ? 'پاک‌سازی اسلات' : 'حذف'}</span>
                  </button>
                )}

              <button
                type="button"
                onClick={() => onSaveChain({ reset_defaults: true })}
                className="h-7 px-2 rounded-md border border-slate-300 bg-white hover:bg-slate-100 text-slate-600 text-[11px] flex items-center gap-1"
                title="بازنشانی اسلات‌ها و برگشت به فرمول پایه پیش‌فرض طلا"
              >
                <RotateCcw className="h-3 w-3" />
              </button>
            </div>
          </div>

          {!isEnsembleActive && showSaveModal && (
            <div className="flex flex-wrap items-center gap-2 rounded-md bg-white border border-emerald-300 p-2">
              <input
                type="text"
                value={saveNewName}
                onChange={(e) => setSaveNewName(e.target.value)}
                placeholder="نام دلخواه (خالی بگذارید تا خودکار «فرمول کشف ۳/۴...» نام‌گذاری شود)..."
                className="h-7 flex-1 min-w-[240px] rounded border border-slate-300 px-2.5 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-600"
              />
              <button
                type="button"
                onClick={handleSaveAsNewFormula}
                className="h-7 px-3 rounded bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold"
              >
                ثبت فرمول جدید
              </button>
              <button
                type="button"
                onClick={() => setShowSaveModal(false)}
                className="h-7 px-2 rounded text-xs text-slate-500 hover:text-slate-800"
              >
                انصراف
              </button>
            </div>
          )}

          {/* Mode A: Live Ensemble Member Anatomy Card (when activeChain.is_ensemble is true) */}
          {isEnsembleActive ? (
            <div
              data-testid="ensemble-anatomy-card"
              className="rounded-xl border border-indigo-200 bg-white p-3 space-y-2.5 shadow-2xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-100 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-extrabold text-slate-900 flex items-center gap-1.5">
                    <GitMerge className="h-4 w-4 text-indigo-700" />
                    <span>کالبدشکافی زنده اعضای فرمول توافقی</span>
                    {liveAuto?.target_date && (
                      <span dir="ltr" className="font-mono text-sky-800">
                        ({liveAuto.target_date})
                      </span>
                    )}
                  </span>

                  {ensembleMeta && (
                    <>
                      <span
                        data-testid="ensemble-vote-badge"
                        className={`rounded-full border px-2.5 py-0.5 font-extrabold text-[11px] ${
                          ensembleMeta.predicted_dir === 'UP'
                            ? 'bg-emerald-100 border-emerald-400 text-emerald-950'
                            : 'bg-rose-100 border-rose-400 text-rose-950'
                        }`}
                      >
                        {ensembleMeta.vote_badge}
                      </span>

                      <span
                        data-testid="ensemble-pool-mode-badge"
                        className={`rounded border px-2 py-0.5 font-mono text-[11px] font-extrabold ${
                          ensembleMeta.pool_mode === 'aligned'
                            ? 'bg-teal-50 border-teal-300 text-teal-900'
                            : 'bg-sky-50 border-sky-300 text-sky-900'
                        }`}
                      >
                        {ensembleMeta.pool_mode === 'aligned'
                          ? 'ALIGNED · استخر هم‌جهت اکثریت'
                          : 'UNION · استخر یکتای کل اعضا'}
                      </span>
                    </>
                  )}
                </div>

                {ensembleMeta && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    <span
                      data-testid="ensemble-unique-twins-pill"
                      className="rounded bg-slate-900 text-amber-300 px-2.5 py-0.5 font-mono font-extrabold ltr-num"
                    >
                      همزاد یکتای نهایی: {ensembleMeta.unique_twins_count} ({liveAuto?.up_count ?? 0}U /{' '}
                      {liveAuto?.down_count ?? 0}D)
                    </span>
                    <span
                      data-testid="ensemble-dedup-pill"
                      className="rounded bg-amber-50 border border-amber-300 text-amber-950 px-2 py-0.5 font-bold"
                    >
                      اشتراک حذف‌شده: <b className="font-mono">{ensembleMeta.deduplicated_overlap_removed}</b> از{' '}
                      <b className="font-mono">{ensembleMeta.raw_twins_sum}</b> همزاد خام
                    </span>
                    {ensembleMeta.empty_discovery_slots.length > 0 && (
                      <span className="rounded bg-slate-100 border border-slate-300 text-slate-600 px-2 py-0.5 font-semibold">
                        اسلات خالی فعلی: {ensembleMeta.empty_discovery_slots.join(' ، ')}
                      </span>
                    )}
                  </div>
                )}
              </div>

              {ensembleMeta ? (
                <div className="grid grid-cols-1 md:grid-cols-3 lg:grid-cols-5 gap-2">
                  {ensembleMeta.members.map((m) => {
                    const isIncluded = m.pool_status === 'INCLUDED';
                    return (
                      <div
                        key={m.chain_id}
                        data-testid={`ensemble-member-card-${m.chain_id}`}
                        className={`rounded-lg border p-2.5 flex flex-col justify-between gap-2 text-[11px] transition ${
                          m.is_aligned
                            ? 'border-emerald-300 bg-emerald-50/40'
                            : isIncluded
                            ? 'border-amber-300 bg-amber-50/40'
                            : 'border-slate-200 bg-slate-100/75 opacity-85'
                        }`}
                      >
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between gap-1">
                            <span className="font-extrabold text-slate-900">{m.short_label}</span>
                            {m.is_aligned ? (
                              <span className="inline-flex items-center gap-0.5 rounded bg-emerald-600 text-white px-1.5 py-0.2 text-[10px] font-extrabold">
                                <CheckCircle2 className="h-3 w-3" />
                                <span>✓ هم‌سو</span>
                              </span>
                            ) : (
                              <span
                                className={`inline-flex items-center gap-0.5 rounded px-1.5 py-0.2 text-[10px] font-extrabold ${
                                  isIncluded
                                    ? 'bg-amber-200 text-amber-950'
                                    : 'bg-rose-100 text-rose-800 border border-rose-300'
                                }`}
                              >
                                <XCircle className="h-3 w-3" />
                                <span>{isIncluded ? '✕ اقلیت (در Union)' : '✕ اقلیت (حذف)'}</span>
                              </span>
                            )}
                          </div>

                          <div
                            className="text-[10px] text-slate-600 font-medium line-clamp-1"
                            title={m.name}
                          >
                            {m.name}
                          </div>

                          <div className="flex items-center justify-between gap-1 pt-0.5">
                            <ResultBadge dir={m.predicted_dir} />
                            <span dir="ltr" className="font-mono font-extrabold text-slate-900">
                              {m.confidence_pct.toFixed(1)}%
                            </span>
                            <span dir="ltr" className="font-mono text-[10px] text-slate-600">
                              N={m.final_count} ({m.up_count}U/{m.down_count}D)
                            </span>
                          </div>
                        </div>

                        <div className="flex items-center justify-between gap-1 pt-1.5 border-t border-slate-200/70">
                          <span dir="ltr" className="font-mono text-[10px] text-slate-500">
                            min={m.min_rows ?? m.min_samples} · {m.order_mode === 'largest_freq' ? 'freq' : 'prio'}
                          </span>
                          <button
                            type="button"
                            data-testid={`jump-to-member-${m.chain_id}`}
                            onClick={() =>
                              onSaveChain({
                                timeframe,
                                chain_id: m.chain_id,
                                active_chain_id: m.chain_id,
                              })
                            }
                            className="px-2 py-0.5 rounded border border-sky-300 bg-white hover:bg-sky-50 text-sky-900 text-[10px] font-extrabold inline-flex items-center gap-0.5"
                            title={`سوییچ فوری فرمول اولویت فعال به «${m.short_label}»`}
                          >
                            <span>پرش به عضو</span>
                            <ArrowUpLeft className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="py-3 text-center text-xs text-slate-500">
                  در حال بارگذاری کالبدشکافی زنده اعضای فرمول توافقی...
                </div>
              )}
            </div>
          ) : (
            /* Mode B: Ordered Priority Step Boxes (#1 -> #2 -> #3 ...) with Direct In-Place Column Dropdowns */
            <div className="flex flex-wrap items-center gap-1.5">
              {steps.map((st, idx) => {
                const meta = colMap[st.col_key];
                const emp = columnDefaults[st.col_key];
                const isNum = emp ? emp.has_numeric_bounds : Boolean(meta?.has_numeric);
                const inList = predictiveCols.some((c) => c.col_key === st.col_key);
                const selectCols = inList || !meta ? predictiveCols : [meta, ...predictiveCols];

                return (
                  <div
                    key={`step-box-${idx}`}
                    data-testid={`priority-step-box-${idx}`}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] transition-all ${
                      st.enabled
                        ? 'bg-white border-sky-300 text-slate-900 shadow-2xs'
                        : 'bg-slate-100 border-slate-200 text-slate-400 opacity-75'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={st.enabled}
                      onChange={() => handleToggleStep(idx)}
                      className="h-3.5 w-3.5 accent-sky-700 cursor-pointer"
                      title="روشن/خاموش موقت این اولویت بدون حذف از فرمول"
                    />

                    <span className="px-1.5 py-0.2 rounded bg-slate-900 text-amber-300 font-mono text-[10px] font-extrabold">
                      #{idx + 1}
                    </span>

                    {/* Direct In-Place Column Selector Dropdown */}
                    <select
                      dir="ltr"
                      data-testid={`priority-step-col-select-${idx}`}
                      value={st.col_key}
                      onChange={(e) => handleChangeStepColumn(idx, e.target.value)}
                      title={
                        meta
                          ? `تغییر مستقیم ستون پله #${idx + 1}: ${meta.excel_letter}:${meta.name} (${meta.persian_label})`
                          : `تغییر مستقیم ستون پله #${idx + 1}`
                      }
                      className="h-5 rounded border border-slate-200 bg-slate-50/80 hover:bg-sky-50/70 px-1 font-mono text-[11px] font-bold text-slate-900 focus:outline-none focus:ring-1 focus:ring-sky-600 max-w-[175px] cursor-pointer"
                    >
                      {selectCols.map((c) => (
                        <option key={c.col_key} value={c.col_key}>
                          {c.excel_letter}:{c.name.replace('ELE-', '')} — {c.persian_label}
                        </option>
                      ))}
                    </select>

                    {isNum ? (
                      <input
                        dir="ltr"
                        data-testid={`priority-step-tol-input-${idx}`}
                        type="number"
                        step="any"
                        min={0}
                        value={st.tolerance}
                        onChange={(e) =>
                          handleChangeStepTol(idx, Math.max(0, Number(e.target.value) || 0))
                        }
                        title="دامنه عددی اطراف مقدار هدف (±0 برای تطبیق دقیق)"
                        className="h-5 w-14 rounded border border-slate-300 bg-slate-50 px-1 font-mono text-[10px] font-bold text-sky-800"
                      />
                    ) : (
                      <span
                        data-testid={`priority-step-exact-badge-${idx}`}
                        className="rounded bg-slate-100 px-1 text-[10px] text-slate-600 font-bold"
                      >
                        دقیق
                      </span>
                    )}

                    <div className="inline-flex items-center border-r border-slate-200 pr-1 gap-0.5">
                      <button
                        type="button"
                        disabled={idx === 0}
                        onClick={() => handleMoveStep(idx, -1)}
                        className="p-0.5 hover:bg-slate-100 rounded disabled:opacity-25"
                        title="افزایش اولویت"
                      >
                        <ArrowRight className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        disabled={idx === steps.length - 1}
                        onClick={() => handleMoveStep(idx, 1)}
                        className="p-0.5 hover:bg-slate-100 rounded disabled:opacity-25"
                        title="کاهش اولویت"
                      >
                        <ArrowLeft className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleRemoveStep(idx)}
                        className="p-0.5 hover:bg-rose-50 text-slate-400 hover:text-rose-600 rounded"
                        title="حذف از زنجیره اولویت"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                );
              })}

              {/* Inline + Add Any Predictive Column to Priority Chain */}
              <div className="inline-flex items-center gap-1 rounded-lg border border-dashed border-slate-300 bg-white px-2 py-1">
                <select
                  id="priority-add-column-select"
                  value={addColKey}
                  onChange={(e) => handleSelectAddCol(e.target.value)}
                  className="h-5 text-[11px] bg-transparent text-slate-700 focus:outline-none max-w-[180px]"
                >
                  <option value="">+ افزودن ستون از ۹۴ ستون...</option>
                  {predictiveCols.map((c) => (
                    <option key={c.col_key} value={c.col_key}>
                      {c.excel_letter}:{c.name} ({c.persian_label})
                    </option>
                  ))}
                </select>
                {addColKey &&
                  (columnDefaults[addColKey]
                    ? columnDefaults[addColKey].has_numeric_bounds
                    : colMap[addColKey]?.has_numeric) && (
                    <input
                      dir="ltr"
                      type="number"
                      step="any"
                      min={0}
                      value={addTol}
                      onChange={(e) => setAddTol(e.target.value)}
                      placeholder="±Tol"
                      className="h-5 w-14 rounded border border-slate-300 px-1 font-mono text-[10px]"
                    />
                  )}
                <button
                  type="button"
                  disabled={!addColKey}
                  onClick={handleAddStep}
                  className="h-5 px-2 rounded bg-sky-700 hover:bg-sky-800 text-white text-[10px] font-bold flex items-center gap-0.5 disabled:opacity-35"
                >
                  <Plus className="h-3 w-3" />
                  <span>افزودن</span>
                </button>
              </div>
            </div>
          )}
        </CollapsibleBox>
      )}
    </section>
  );
};
