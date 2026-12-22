import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ShieldCheck,
  Target,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import {
  KalshiExecutionMode,
  KalshiOrderbookResponse,
} from '../types';
import {
  computeKalshiFeeAdjustedMetrics,
  previewKalshiV2OrderConversion,
} from '../utils/kalshiEngine';

export interface SingleOrderDraft {
  kind: 'single';
  ticker: string;
  strikeDisplay: string;
  side: 'YES' | 'NO';
  action: 'buy' | 'sell';
  count: number;
  priceCents: number;
  fairCents: number;
  enableAutoTp: boolean;
  autoTpCents: number;
  targetDate?: string;
  predictedDir?: string;
  strikeType?: string | null;
  floorStrike?: number | null;
  capStrike?: number | null;
  totalTwins?: number | null;
  winTwins?: number | null;
}

export interface BarbellLegDraft {
  role: string;
  roleLabel: string;
  ticker: string;
  strikeDisplay: string;
  side: 'YES' | 'NO';
  count: number;
  priceCents: number;
  bidCents?: number | null;
  currentAskCents?: number | null;
  targetLimitCents?: number | null;
  cancelAfterEt?: string | null;
  isRestingPullback?: boolean;
  fairCents: number;
  enableAutoTp: boolean;
  autoTpCents: number | null;
  tpSellCount?: number | null;
  runnerContracts?: number;
  evPerDollarPct?: number | null;
  strikeType?: string | null;
  floorStrike?: number | null;
  capStrike?: number | null;
  totalTwins?: number | null;
  winTwins?: number | null;
}

export interface BarbellOrderDraft {
  kind: 'barbell';
  targetDate?: string;
  predictedDir?: string;
  splitLabel?: string;
  sizingMultiplier?: number;
  consensusBadgeText?: string;
  strategyBadgeFa?: string;
  legs: BarbellLegDraft[];
}

export type OrderModalDraft = SingleOrderDraft | BarbellOrderDraft;

interface Props {
  isOpen: boolean;
  mode: KalshiExecutionMode;
  maxOrderUsd: number;
  draft: OrderModalDraft | null;
  onClose: () => void;
  onExecuted: (message: string) => void;
}

export const KalshiOrderConfirmModal: React.FC<Props> = ({
  isOpen,
  mode,
  maxOrderUsd,
  draft,
  onClose,
  onExecuted,
}) => {
  const [count, setCount] = useState<number>(1);
  const [priceCents, setPriceCents] = useState<number>(50);
  const [timeInForce, setTimeInForce] = useState<
    'good_till_canceled' | 'immediate_or_cancel' | 'fill_or_kill'
  >('good_till_canceled');
  const [enableAutoTp, setEnableAutoTp] = useState<boolean>(false);
  const [autoTpCents, setAutoTpCents] = useState<number>(65);
  const [orderbook, setOrderbook] = useState<KalshiOrderbookResponse | null>(null);
  const [loadingOb, setLoadingOb] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen || !draft) return;
    setErrorMsg(null);
    if (draft.kind === 'single') {
      setCount(Math.max(1, Math.floor(draft.count || 1)));
      setPriceCents(Math.min(99, Math.max(1, Math.round(draft.priceCents || 50))));
      setEnableAutoTp(Boolean(draft.enableAutoTp && draft.action === 'buy'));
      setAutoTpCents(
        Math.min(99, Math.max(2, Math.round(draft.autoTpCents || Math.max(draft.priceCents + 5, draft.fairCents))))
      );
      setTimeInForce('good_till_canceled');

      setLoadingOb(true);
      api
        .getKalshiOrderbook(draft.ticker)
        .then((ob) => setOrderbook(ob))
        .catch(() => setOrderbook(null))
        .finally(() => setLoadingOb(false));
    } else {
      setOrderbook(null);
    }
  }, [isOpen, draft]);

  const singleMetrics = useMemo(() => {
    if (!draft || draft.kind !== 'single') return null;
    return computeKalshiFeeAdjustedMetrics({
      fairCents: draft.fairCents,
      priceCents,
      contracts: count,
      isMaker: draft.action === 'sell',
    });
  }, [draft, priceCents, count]);

  const singleV2Preview = useMemo(() => {
    if (!draft || draft.kind !== 'single') return null;
    return previewKalshiV2OrderConversion({
      action: draft.action,
      outcome: draft.side,
      priceCents,
      count,
    });
  }, [draft, priceCents, count]);

  if (!isOpen || !draft) return null;

  const isLive = mode === 'live';

  const handleConfirmSubmit = async () => {
    setSubmitting(true);
    setErrorMsg(null);
    try {
      if (draft.kind === 'single') {
        const res = await api.placeKalshiOrder({
          mode,
          ticker: draft.ticker,
          side: draft.side,
          action: draft.action,
          count: Math.max(1, Math.floor(count)),
          price_cents: Math.min(99, Math.max(1, Math.round(priceCents))),
          time_in_force: timeInForce,
          confirm_live: isLive,
          auto_tp_cents:
            draft.action === 'buy' && enableAutoTp
              ? Math.min(99, Math.max(priceCents + 1, Math.round(autoTpCents)))
              : null,
          target_date: draft.targetDate,
          predicted_dir: draft.predictedDir,
          strike_type: draft.strikeType,
          floor_strike: draft.floorStrike,
          cap_strike: draft.capStrike,
          fair_cents: draft.fairCents,
          total_twins: draft.totalTwins,
          win_twins: draft.winTwins,
        });
        onExecuted(res.message);
        onClose();
      } else {
        const legTotals = draft.legs.map((lg) =>
          computeKalshiFeeAdjustedMetrics({
            fairCents: lg.fairCents,
            priceCents: lg.priceCents,
            contracts: lg.count,
            isMaker: Boolean(lg.isRestingPullback || lg.role === 'pullback_limit'),
          }).totalCostDollars
        );
        const totalBasketCost = legTotals.reduce((acc, v) => acc + v, 0);
        if (totalBasketCost > maxOrderUsd + 1e-6) {
          setErrorMsg(
            `مجموع هزینه سبد ($${totalBasketCost.toFixed(2)} با کارمزد) از سقف امنیتی مجاز ($${maxOrderUsd.toFixed(2)}) بیشتر است.`
          );
          setSubmitting(false);
          return;
        }
        const res = await api.placeKalshiBarbell({
          mode,
          confirm_live: isLive,
          target_date: draft.targetDate,
          predicted_dir: draft.predictedDir,
          legs: draft.legs.map((lg) => ({
            role: lg.role,
            ticker: lg.ticker,
            side: lg.side,
            count: lg.count,
            price_cents: lg.priceCents,
            bid_cents: lg.bidCents ?? null,
            current_ask_cents: lg.currentAskCents ?? null,
            target_limit_cents: lg.targetLimitCents ?? null,
            cancel_after_et: lg.cancelAfterEt ?? null,
            time_in_force: 'good_till_canceled',
            auto_tp_cents: lg.enableAutoTp && lg.autoTpCents ? lg.autoTpCents : null,
            tp_sell_count: lg.enableAutoTp && lg.autoTpCents ? (lg.tpSellCount ?? null) : null,
            strike_type: lg.strikeType,
            floor_strike: lg.floorStrike,
            cap_strike: lg.capStrike,
            fair_cents: lg.fairCents,
            total_twins: lg.totalTwins,
            win_twins: lg.winTwins,
          })),
        });
        onExecuted(res.message);
        onClose();
      }
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : 'خطا در ثبت سفارش');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      dir="rtl"
      data-testid="kalshi-order-confirm-modal"
      className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div className="w-full max-w-xl bg-white border border-slate-200 rounded-2xl shadow-2xl overflow-hidden text-slate-900">
        {/* Header */}
        <div
          className={`px-5 py-3.5 flex items-center justify-between text-white ${
            isLive ? 'bg-gradient-to-l from-rose-700 to-amber-600' : 'bg-slate-900'
          }`}
        >
          <div className="flex items-center gap-2">
            {isLive ? (
              <AlertTriangle className="w-4 h-4 text-amber-200" />
            ) : (
              <ShieldCheck className="w-4 h-4 text-emerald-400" />
            )}
            <h3 className="text-sm font-extrabold">
              {isLive
                ? 'تایید نهایی ارسال سفارش واقعی (LIVE) به صرافی Kalshi'
                : 'برگه ثبت سفارش کاغذی امن (Dry-Run · بدون ارسال به صرافی)'}
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded-lg hover:bg-black/20 text-white/80"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4 max-h-[82vh] overflow-y-auto text-xs">
          {isLive && (
            <div className="rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-950 flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 text-rose-700 shrink-0 mt-0.5" />
              <div>
                <div className="font-extrabold">هشدار حالت LIVE:</div>
                <div className="text-[11px] mt-0.5">
                  با تایید این پنجره، سفارش مستقیماً به اندپوینت رسمی{' '}
                  <span className="font-mono ltr-num">POST /trade-api/v2/portfolio/events/orders</span> در حساب
                  کالشی شما ارسال می‌شود.
                </div>
              </div>
            </div>
          )}

          {draft.kind === 'single' ? (
            singleMetrics && singleV2Preview && (
            <>
              {/* Ticker & Side Summary */}
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="font-mono font-extrabold text-sm text-slate-950 ltr-num">
                    {draft.ticker}
                  </div>
                  <div className="text-[11px] text-slate-600 mt-0.5">
                    استرایک: <span className="font-mono font-bold ltr-num">{draft.strikeDisplay}</span> | ارزش
                    منصفانه اکسل:{' '}
                    <span className="font-mono font-extrabold text-sky-900 ltr-num">
                      {draft.fairCents.toFixed(1)}¢
                    </span>
                  </div>
                </div>

                <span
                  className={`px-3 py-1 rounded-lg font-mono text-xs font-extrabold border ${
                    draft.side === 'YES'
                      ? 'bg-emerald-100 text-emerald-900 border-emerald-300'
                      : 'bg-rose-100 text-rose-900 border-rose-300'
                  }`}
                >
                  {draft.action === 'sell' ? 'SELL (حد سود TP)' : 'BUY'} {draft.side}
                </span>
              </div>

              {/* Live Orderbook Depth Strip */}
              <div className="rounded-xl border border-slate-200 p-2.5 bg-white space-y-1.5">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="font-extrabold text-slate-700 inline-flex items-center gap-1">
                    <BookOpen className="w-3.5 h-3.5 text-sky-700" />
                    <span>بهترین سطوح نقدینگی لحظه‌ای اردربوک ({draft.side}):</span>
                  </span>
                  {loadingOb && <span className="text-slate-400">در حال دریافت عمق بوک...</span>}
                </div>
                {orderbook ? (
                  <div className="grid grid-cols-2 gap-2 text-[11px] font-mono ltr-num">
                    <div className="rounded bg-emerald-50/70 border border-emerald-200 p-2">
                      <div className="font-bold text-emerald-900 mb-1">
                        Best {draft.side} Bids (فروش آنی)
                      </div>
                      {(draft.side === 'YES' ? orderbook.yes_bids : orderbook.no_bids)
                        .slice(0, 3)
                        .map((lv, i) => (
                          <button
                            key={i}
                            type="button"
                            onClick={() => setPriceCents(Math.round(lv.price_cents))}
                            className="w-full flex justify-between hover:bg-emerald-100 px-1 rounded"
                          >
                            <span>{lv.price_cents}¢</span>
                            <span className="text-slate-600">{lv.count}×</span>
                          </button>
                        ))}
                      {(draft.side === 'YES' ? orderbook.yes_bids : orderbook.no_bids).length === 0 && (
                        <div className="text-slate-400">بدون Bid فعال</div>
                      )}
                    </div>
                    <div className="rounded bg-rose-50/70 border border-rose-200 p-2">
                      <div className="font-bold text-rose-900 mb-1">
                        Best {draft.side} Asks (خرید آنی)
                      </div>
                      {(draft.side === 'YES' ? orderbook.yes_asks : orderbook.no_asks)
                        .slice(0, 3)
                        .map((lv, i) => (
                          <button
                            key={i}
                            type="button"
                            onClick={() => setPriceCents(Math.round(lv.price_cents))}
                            className="w-full flex justify-between hover:bg-rose-100 px-1 rounded"
                          >
                            <span>{lv.price_cents}¢</span>
                            <span className="text-slate-600">{lv.count}×</span>
                          </button>
                        ))}
                      {(draft.side === 'YES' ? orderbook.yes_asks : orderbook.no_asks).length === 0 && (
                        <div className="text-slate-400">بدون Ask فعال</div>
                      )}
                    </div>
                  </div>
                ) : (
                  !loadingOb && (
                    <div className="text-[11px] text-slate-400">اطلاعات عمق اردربوک در دسترس نیست.</div>
                  )
                )}
              </div>

              {/* Editable Order Controls */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="block text-[11px] font-bold text-slate-700 mb-1">
                    تعداد قرارداد (Contracts):
                  </label>
                  <input
                    dir="ltr"
                    type="number"
                    min={1}
                    step={1}
                    value={count}
                    onChange={(e) => setCount(Math.max(1, Math.floor(Number(e.target.value) || 1)))}
                    data-testid="kalshi-modal-count-input"
                    className="w-full px-3 py-2 rounded-lg border border-slate-300 font-mono font-extrabold text-xs"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-bold text-slate-700 mb-1">
                    قیمت لیمیت ({draft.side} ¢):
                  </label>
                  <input
                    dir="ltr"
                    type="number"
                    min={1}
                    max={99}
                    step={1}
                    value={priceCents}
                    onChange={(e) =>
                      setPriceCents(Math.min(99, Math.max(1, Math.round(Number(e.target.value) || 1))))
                    }
                    data-testid="kalshi-modal-price-input"
                    className="w-full px-3 py-2 rounded-lg border border-slate-300 font-mono font-extrabold text-xs"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-bold text-slate-700 mb-1">
                    اعتبار زمانی (TIF):
                  </label>
                  <select
                    dir="ltr"
                    value={timeInForce}
                    onChange={(e) =>
                      setTimeInForce(
                        e.target.value as
                          | 'good_till_canceled'
                          | 'immediate_or_cancel'
                          | 'fill_or_kill'
                      )
                    }
                    className="w-full px-2.5 py-2 rounded-lg border border-slate-300 font-mono font-bold text-xs bg-white"
                  >
                    <option value="good_till_canceled">GTC (Good-Till-Canceled)</option>
                    <option value="immediate_or_cancel">IOC (Immediate-Or-Cancel)</option>
                    <option value="fill_or_kill">FOK (Fill-Or-Kill)</option>
                  </select>
                </div>
              </div>

              {/* Optional Auto-Take-Profit on Buy Orders */}
              {draft.action === 'buy' && (
                <div className="rounded-xl border border-amber-200 bg-amber-50/60 p-3 flex flex-wrap items-center justify-between gap-2">
                  <label className="inline-flex items-center gap-2 font-bold text-amber-950 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={enableAutoTp}
                      onChange={(e) => setEnableAutoTp(e.target.checked)}
                      data-testid="kalshi-modal-autotp-checkbox"
                      className="accent-amber-600"
                    />
                    <Target className="w-3.5 h-3.5 text-amber-700" />
                    <span>ثبت خودکار حد سود استراحت‌کننده (Auto-TP GTC) پس از پر شدن خرید</span>
                  </label>
                  {enableAutoTp && (
                    <div className="inline-flex items-center gap-1.5" dir="ltr">
                      <span className="text-[11px] font-bold text-amber-900">TP ¢:</span>
                      <input
                        type="number"
                        min={priceCents + 1}
                        max={99}
                        value={autoTpCents}
                        onChange={(e) => setAutoTpCents(Number(e.target.value) || priceCents + 1)}
                        className="w-18 px-2 py-1 rounded border border-amber-400 bg-white font-mono font-extrabold text-xs text-center"
                      />
                    </div>
                  )}
                </div>
              )}

              {/* Exact Financial & V2 Schema Breakdown */}
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center">
                  <div className="rounded-lg bg-white border border-slate-200 p-2">
                    <div className="text-[10px] text-slate-500">کارمزد تخمینی کالشی</div>
                    <div className="font-mono font-extrabold text-slate-900 ltr-num mt-0.5">
                      ${singleMetrics.activeFeeDollars.toFixed(2)}
                    </div>
                  </div>
                  <div className="rounded-lg bg-white border border-slate-200 p-2">
                    <div className="text-[10px] text-slate-500">حداکثر ریسک دلاری</div>
                    <div
                      className={`font-mono font-extrabold ltr-num mt-0.5 ${
                        draft.action === 'buy' && singleMetrics.totalCostDollars > maxOrderUsd
                          ? 'text-rose-700'
                          : 'text-slate-950'
                      }`}
                    >
                      {draft.action === 'buy'
                        ? `$${singleMetrics.totalCostDollars.toFixed(2)}`
                        : `${count}× پوزیشن`}
                    </div>
                  </div>
                  <div className="rounded-lg bg-white border border-slate-200 p-2">
                    <div className="text-[10px] text-slate-500">تسویه ۱۷:۰۰ (حداکثر بازده)</div>
                    <div className="font-mono font-extrabold text-emerald-700 ltr-num mt-0.5">
                      {draft.action === 'buy'
                        ? `$${singleMetrics.maxPayoutDollars.toFixed(2)} (+$${singleMetrics.maxProfitDollars.toFixed(2)})`
                        : `$${((count * priceCents) / 100).toFixed(2)}`}
                    </div>
                  </div>
                  <div className="rounded-lg bg-white border border-slate-200 p-2">
                    <div className="text-[10px] text-slate-500">Net Edge خالص</div>
                    <div
                      className={`font-mono font-extrabold ltr-num mt-0.5 ${
                        singleMetrics.netEdgeCents > 0 ? 'text-emerald-700' : 'text-rose-600'
                      }`}
                    >
                      {singleMetrics.netEdgeCents >= 0 ? '+' : ''}
                      {singleMetrics.netEdgeCents.toFixed(2)}¢
                    </div>
                  </div>
                </div>

                <div
                  dir="ltr"
                  className="text-[10px] font-mono text-slate-500 bg-white border border-slate-200 rounded px-2.5 py-1.5 flex flex-wrap items-center justify-between gap-2"
                >
                  <span>
                    Kalshi V2 Payload (YES-basis): side=&quot;{singleV2Preview.side}&quot;, price=&quot;
                    {singleV2Preview.price}&quot;, count=&quot;{singleV2Preview.count}&quot;
                  </span>
                  <span>¼Kelly: {singleMetrics.quarterKellyPct.toFixed(2)}%</span>
                </div>
              </div>
            </>
            )
          ) : (
            /* DUAL_ATM_PULLBACK_V1 Basket Summary */
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-extrabold text-slate-800">
                  خلاصه سبد دو پوزیشنی {draft.splitLabel ? `(${draft.splitLabel})` : ''} · {draft.legs.length}{' '}
                  پله هم‌جهت با سیگنال {draft.predictedDir}:
                </div>
                {draft.strategyBadgeFa && (
                  <span className="rounded-lg border border-emerald-400 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-extrabold text-emerald-950">
                    {draft.strategyBadgeFa}
                  </span>
                )}
                {draft.consensusBadgeText && (
                  <span className="rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-[11px] font-extrabold text-amber-950">
                    {draft.consensusBadgeText}
                  </span>
                )}
              </div>
              {draft.legs.map((lg) => {
                const isPullbackLeg = Boolean(lg.isRestingPullback || lg.role === 'pullback_limit');
                const met = computeKalshiFeeAdjustedMetrics({
                  fairCents: lg.fairCents,
                  priceCents: lg.priceCents,
                  contracts: lg.count,
                  isMaker: isPullbackLeg,
                });
                const v2 = previewKalshiV2OrderConversion({
                  action: 'buy',
                  outcome: lg.side,
                  priceCents: lg.priceCents,
                  count: lg.count,
                });
                const cEff = lg.priceCents / 100 + met.activeFeeDollars / Math.max(1, lg.count);
                const evPct =
                  typeof lg.evPerDollarPct === 'number'
                    ? lg.evPerDollarPct
                    : cEff > 0
                    ? ((lg.fairCents / 100 - cEff) / cEff) * 100
                    : 0;
                const effTpCnt =
                  lg.enableAutoTp && lg.autoTpCents
                    ? Math.min(lg.count, Math.max(1, lg.tpSellCount ?? lg.count))
                    : 0;
                const effRunnerCnt = Math.max(0, lg.count - effTpCnt);
                return (
                  <div
                    key={lg.ticker}
                    className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1.5"
                  >
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <span className="font-extrabold text-slate-900">{lg.roleLabel}</span>
                      <div className="flex items-center gap-1.5">
                        {isPullbackLeg && (
                          <span className="rounded bg-amber-100 border border-amber-400 px-1.5 py-0.2 font-mono text-[10px] font-extrabold text-amber-950 ltr-num">
                            RESTING @ {lg.priceCents}¢ تا {lg.cancelAfterEt || '11:30'} ET
                          </span>
                        )}
                        <span className="rounded bg-emerald-100 border border-emerald-300 px-1.5 py-0.2 font-mono text-[10px] font-extrabold text-emerald-950 ltr-num">
                          EV/$: {evPct >= 0 ? '+' : ''}
                          {evPct.toFixed(1)}%
                        </span>
                        <span className="font-mono font-bold text-xs ltr-num">{lg.ticker}</span>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono ltr-num">
                      <span>
                        BUY {lg.count}× {lg.side} @ {lg.priceCents}¢
                        {isPullbackLeg && lg.currentAskCents
                          ? ` (Ask فعلی: ${lg.currentAskCents}¢)`
                          : ''}{' '}
                        (Fair: {lg.fairCents.toFixed(1)}¢)
                      </span>
                      <span>
                        {isPullbackLeg ? 'Maker Fee' : 'Fee'}: ${met.activeFeeDollars.toFixed(2)} |{' '}
                        {isPullbackLeg ? 'Committed' : 'Cost'}: ${met.totalCostDollars.toFixed(2)} | Payout: $
                        {met.maxPayoutDollars.toFixed(2)}
                      </span>
                    </div>
                    <div className="text-[10px] font-mono text-slate-500 ltr-num flex flex-wrap justify-between gap-1">
                      <span>
                        V2: side=&quot;{v2.side}&quot;, price=&quot;{v2.price}&quot;, count=&quot;{v2.count}&quot;
                      </span>
                      {effTpCnt > 0 && lg.autoTpCents ? (
                        <span className="text-amber-900 font-bold">
                          {lg.role === 'safe_anchor' ? 'Free-Roll Sell' : 'Auto-TP'}: {effTpCnt}× @{' '}
                          {lg.autoTpCents}¢
                          {effRunnerCnt > 0 ? ` | Runner: ${effRunnerCnt}× → $1.00` : ''}
                        </span>
                      ) : isPullbackLeg ? (
                        <span className="text-amber-900 font-bold">
                          ⏳ Resting Maker · انقضای خودکار {lg.cancelAfterEt || '11:30'} ET · بدون TP
                        </span>
                      ) : (
                        <span className="text-indigo-800 font-bold">
                          🔒 بدون TP · نگهداری {lg.count}× تا تسویه ۱۷:۰۰ ($0 کارمزد خروج)
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
              <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 flex items-center justify-between text-[11px]">
                <span className="font-bold text-slate-600">
                  مجموع کل بودجه درگیر سبد (پله ۱ + تعهد لیمیت پله ۲ با کارمزد کالشی):
                </span>
                <span className="font-mono font-extrabold text-slate-950 ltr-num">
                  $
                  {draft.legs
                    .reduce(
                      (sum, lg) =>
                        sum +
                        computeKalshiFeeAdjustedMetrics({
                          fairCents: lg.fairCents,
                          priceCents: lg.priceCents,
                          contracts: lg.count,
                          isMaker: Boolean(lg.isRestingPullback || lg.role === 'pullback_limit'),
                        }).totalCostDollars,
                      0
                    )
                    .toFixed(2)}{' '}
                  <span className="text-slate-500 font-normal">
                    (سقف امنیتی max_order_usd: ${maxOrderUsd.toFixed(2)})
                  </span>
                </span>
              </div>
            </div>
          )}

          {errorMsg && (
            <div className="rounded-xl border border-rose-300 bg-rose-50 p-2.5 text-rose-900 font-bold">
              {errorMsg}
            </div>
          )}

          {/* Footer Buttons */}
          <div className="pt-2 border-t border-slate-200 flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 rounded-lg border border-slate-300 font-bold text-slate-700 hover:bg-slate-50"
            >
              انصراف
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={handleConfirmSubmit}
              data-testid="kalshi-confirm-submit-btn"
              className={`px-4 py-2 rounded-lg font-extrabold text-white inline-flex items-center gap-1.5 shadow-xs disabled:opacity-50 ${
                isLive
                  ? 'bg-rose-600 hover:bg-rose-700'
                  : 'bg-emerald-600 hover:bg-emerald-700'
              }`}
            >
              {isLive ? <Zap className="w-3.5 h-3.5" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
              <span>
                {submitting
                  ? 'در حال ثبت...'
                  : isLive
                  ? 'تایید نهایی و ارسال واقعی به Kalshi'
                  : 'ثبت سفارش کاغذی امن (Dry-Run)'}
              </span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
