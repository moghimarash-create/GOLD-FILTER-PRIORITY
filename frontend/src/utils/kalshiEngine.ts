import {
  KalshiAdverseBound,
  KalshiBasePriceSource,
  KalshiScalingMode,
  KalshiStrikeRow,
  KalshiTargetLevel,
  KalshiTargetsPayload,
  KalshiTwinPoint,
} from '../types';

function roundTo(val: number, decimals: number): number {
  const factor = Math.pow(10, decimals);
  return Math.round((val + Number.EPSILON) * factor) / factor;
}

interface InternalTwinCalc extends KalshiTwinPoint {
  proj_close: number;
  proj_delta: number;
  mag: number;
}

export interface RecomputedKalshiView {
  base_price: number;
  base_price_source: KalshiBasePriceSource;
  default_base_price: number;
  default_base_price_source: KalshiBasePriceSource;
  scaling_mode: KalshiScalingMode;
  strike_step: number;
  k_center: number;
  tp1: KalshiTargetLevel | null;
  tp2: KalshiTargetLevel | null;
  tp3: KalshiTargetLevel | null;
  min_twin: KalshiTargetLevel | null;
  best_twin: KalshiTargetLevel | null;
  adverse_bound: KalshiAdverseBound | null;
  strike_ladder: KalshiStrikeRow[];
  custom_strike_eval: KalshiStrikeRow | null;
}

/**
 * Pure 100% empirical client-side mirror of backend `_compute_kalshi_empirical_targets`.
 * Enables 0ms instant UI updates when editing P0, toggling pct/dollar, switching strike_step, or testing a custom strike,
 * strictly over the leak-free `Date < Target` Excel twins returned by the backend.
 */
export function recomputeKalshiEmpiricalView(
  kalshi: KalshiTargetsPayload | null | undefined,
  opts: {
    customBasePrice?: number | null;
    scalingMode: KalshiScalingMode;
    strikeStep: number;
    customStrike?: number | null;
  }
): RecomputedKalshiView | null {
  if (!kalshi) return null;

  const hasValidOverride =
    opts.customBasePrice !== null &&
    opts.customBasePrice !== undefined &&
    Number.isFinite(opts.customBasePrice) &&
    opts.customBasePrice > 0;

  const basePrice = hasValidOverride
    ? roundTo(Number(opts.customBasePrice), 2)
    : kalshi.default_base_price;
  const basePriceSource: KalshiBasePriceSource = hasValidOverride
    ? 'user_override'
    : kalshi.default_base_price_source;

  const cleanMode: KalshiScalingMode = opts.scalingMode === 'dollar' ? 'dollar' : 'pct';
  const cleanStep =
    Number.isFinite(opts.strikeStep) && opts.strikeStep > 0
      ? Math.max(0.01, roundTo(opts.strikeStep, 4))
      : 10;

  // Fast path: if parameters match backend's precomputed payload and no custom strike is requested
  const preMode = kalshi.modes?.[cleanMode];
  const hasCustomStrike =
    opts.customStrike !== null &&
    opts.customStrike !== undefined &&
    Number.isFinite(opts.customStrike) &&
    opts.customStrike > 0;

  if (
    !hasValidOverride &&
    preMode &&
    Math.abs(basePrice - kalshi.base_price) < 1e-6 &&
    Math.abs(cleanStep - kalshi.strike_step) < 1e-6 &&
    !hasCustomStrike
  ) {
    return {
      base_price: basePrice,
      base_price_source: basePriceSource,
      default_base_price: kalshi.default_base_price,
      default_base_price_source: kalshi.default_base_price_source,
      scaling_mode: cleanMode,
      strike_step: cleanStep,
      k_center: preMode.k_center,
      tp1: preMode.tp1,
      tp2: preMode.tp2,
      tp3: preMode.tp3,
      min_twin: preMode.min_twin,
      best_twin: preMode.best_twin,
      adverse_bound: preMode.adverse_bound,
      strike_ladder: preMode.strike_ladder,
      custom_strike_eval: null,
    };
  }

  const priceDec = basePrice >= 50 ? 2 : 4;
  const effDir = kalshi.predicted_dir;
  const isSettled =
    (kalshi.actual_dir === 'UP' || kalshi.actual_dir === 'DOWN') &&
    kalshi.actual_close_price !== null &&
    kalshi.actual_close_price > 0;
  const actualClose = kalshi.actual_close_price;

  const alignedItems: InternalTwinCalc[] = [];
  const adverseItems: InternalTwinCalc[] = [];
  const allProjCloses: number[] = [];

  for (const tw of kalshi.twins || []) {
    const pClose =
      cleanMode === 'pct'
        ? basePrice * (1.0 + tw.return_pct / 100.0)
        : basePrice + tw.price_change;
    const pDelta = cleanMode === 'pct' ? pClose - basePrice : tw.price_change;
    allProjCloses.push(pClose);

    if (tw.actual_dir === effDir) {
      alignedItems.push({
        ...tw,
        proj_close: pClose,
        proj_delta: pDelta,
        mag: effDir === 'DOWN' ? -pDelta : pDelta,
      });
    } else {
      adverseItems.push({
        ...tw,
        proj_close: pClose,
        proj_delta: pDelta,
        mag: effDir === 'UP' ? -pDelta : pDelta,
      });
    }
  }

  const sortByMagThenDate = (a: InternalTwinCalc, b: InternalTwinCalc) => {
    if (Math.abs(a.mag - b.mag) > 1e-12) return a.mag - b.mag;
    return a.date.localeCompare(b.date);
  };
  alignedItems.sort(sortByMagThenDate);
  adverseItems.sort(sortByMagThenDate);

  const extractQuantileTarget = (
    sortedItems: InternalTwinCalc[],
    q: number,
    moveIsDown: boolean
  ): KalshiTargetLevel | null => {
    const mLen = sortedItems.length;
    if (mLen === 0 || basePrice <= 0) return null;
    const posF = q * (mLen - 1);
    const lo = Math.floor(posF);
    const hi = Math.ceil(posF);
    const frac = posF - lo;
    const magQ = sortedItems[lo].mag + frac * (sortedItems[hi].mag - sortedItems[lo].mag);
    const rawDelta = moveIsDown ? -magQ : magQ;
    const rawPrice = basePrice + rawDelta;
    const rawPct = basePrice > 0 ? (rawDelta / basePrice) * 100.0 : 0.0;

    const tPrice = roundTo(rawPrice, priceDec);
    const tDelta = roundTo(rawDelta, priceDec);
    const tPct = roundTo(rawPct, 3);

    let bestRef = sortedItems[0];
    let bestDist = Math.abs(bestRef.proj_close - rawPrice);
    for (let i = 1; i < mLen; i++) {
      const cand = sortedItems[i];
      const dCand = Math.abs(cand.proj_close - rawPrice);
      if (
        dCand < bestDist - 1e-12 ||
        (Math.abs(dCand - bestDist) <= 1e-12 && cand.date > bestRef.date)
      ) {
        bestDist = dCand;
        bestRef = cand;
      }
    }

    let hitVal: boolean | null = null;
    if (isSettled && actualClose !== null) {
      hitVal = moveIsDown ? actualClose <= tPrice + 1e-9 : actualClose >= tPrice - 1e-9;
    }

    return {
      price: tPrice,
      delta: tDelta,
      pct: tPct,
      ref_date: bestRef.date,
      ref_return_pct: roundTo(bestRef.return_pct, 3),
      ref_price_change: roundTo(bestRef.price_change, 2),
      ref_open_price: roundTo(bestRef.open_price, 2),
      ref_close_price: roundTo(bestRef.close_price, 2),
      hit: hitVal,
    };
  };

  const isDownSig = effDir === 'DOWN';
  const tp1 = extractQuantileTarget(alignedItems, 0.25, isDownSig);
  const tp2 = extractQuantileTarget(alignedItems, 0.5, isDownSig);
  const tp3 = extractQuantileTarget(alignedItems, 0.75, isDownSig);
  const minTwin = extractQuantileTarget(alignedItems, 0.0, isDownSig);
  const bestTwin = extractQuantileTarget(alignedItems, 1.0, isDownSig);

  let adverseBound: KalshiAdverseBound | null = null;
  if (adverseItems.length > 0) {
    const advQ = extractQuantileTarget(adverseItems, 0.5, effDir === 'UP');
    if (advQ) {
      adverseBound = {
        ...advQ,
        adverse_count: adverseItems.length,
        is_pure_fallback: false,
        label: 'میانه همزادهای خلاف‌جهت (Adverse P50)',
      };
    }
  } else if (minTwin) {
    adverseBound = {
      ...minTwin,
      adverse_count: 0,
      is_pure_fallback: true,
      label: 'کف محافظه‌کارانه هم‌جهت (زیرمجموعه ۱۰۰٪ خالص)',
    };
  }

  const kCenter = basePrice > 0 ? roundTo(Math.floor(basePrice / cleanStep + 0.5) * cleanStep, 4) : 0;

  const evalStrike = (kRaw: number): KalshiStrikeRow => {
    const kVal = roundTo(kRaw, 4);
    const kUpper = roundTo(kVal + cleanStep, 4);
    const offUsd = basePrice > 0 ? roundTo(kVal - basePrice, priceDec) : 0;
    const offPct = basePrice > 0 ? roundTo(((kVal - basePrice) / basePrice) * 100.0, 2) : 0;
    const nTot = allProjCloses.length;

    if (nTot === 0 || basePrice <= 0) {
      return {
        strike: kVal,
        bracket_upper: kUpper,
        offset_from_p0: offUsd,
        offset_pct: offPct,
        total_count: 0,
        above_count: 0,
        below_count: 0,
        bracket_count: 0,
        prob_above: 0,
        prob_below: 0,
        prob_bracket: 0,
        fair_yes_cents: 0,
        fair_no_cents: 0,
        fair_bracket_cents: 0,
        is_center: Math.abs(kVal - kCenter) < 1e-6,
        tags: Math.abs(kVal - kCenter) < 1e-6 ? ['P0'] : [],
        actual_settled_above: null,
        actual_in_bracket: null,
      };
    }

    let abCnt = 0;
    let brCnt = 0;
    for (const c of allProjCloses) {
      if (c >= kVal) abCnt++;
      if (c >= kVal && c < kUpper) brCnt++;
    }
    const blCnt = nTot - abCnt;
    const pAb = roundTo((abCnt / nTot) * 100.0, 2);
    const pBl = roundTo(100.0 - pAb, 2);
    const pBr = roundTo((brCnt / nTot) * 100.0, 2);

    const tags: string[] = [];
    if (Math.abs(kVal - kCenter) < 1e-6) tags.push('P0');
    const halfSt = cleanStep * 0.5;
    if (tp1 && Math.abs(kVal - tp1.price) <= halfSt) tags.push('TP1');
    if (tp2 && Math.abs(kVal - tp2.price) <= halfSt) tags.push('TP2');
    if (tp3 && Math.abs(kVal - tp3.price) <= halfSt) tags.push('TP3');
    if (adverseBound && !adverseBound.is_pure_fallback && Math.abs(kVal - adverseBound.price) <= halfSt) {
      tags.push('ADV');
    }

    let actAb: boolean | null = null;
    let actBr: boolean | null = null;
    if (isSettled && actualClose !== null) {
      actAb = actualClose >= kVal;
      actBr = actualClose >= kVal && actualClose < kUpper;
    }

    return {
      strike: kVal,
      bracket_upper: kUpper,
      offset_from_p0: offUsd,
      offset_pct: offPct,
      total_count: nTot,
      above_count: abCnt,
      below_count: blCnt,
      bracket_count: brCnt,
      prob_above: pAb,
      prob_below: pBl,
      prob_bracket: pBr,
      fair_yes_cents: pAb,
      fair_no_cents: pBl,
      fair_bracket_cents: pBr,
      is_center: Math.abs(kVal - kCenter) < 1e-6,
      tags,
      actual_settled_above: actAb,
      actual_in_bracket: actBr,
    };
  };

  const strikeLadder: KalshiStrikeRow[] = [];
  if (basePrice > 0) {
    const startOff = effDir === 'UP' ? -3 : -6;
    const endOff = effDir === 'UP' ? 6 : 3;
    for (let off = startOff; off <= endOff; off++) {
      const kCand = roundTo(kCenter + off * cleanStep, 4);
      if (kCand > 0) {
        strikeLadder.push(evalStrike(kCand));
      }
    }
  }

  const customStrikeEval = hasCustomStrike ? evalStrike(Number(opts.customStrike)) : null;

  return {
    base_price: basePrice,
    base_price_source: basePriceSource,
    default_base_price: kalshi.default_base_price,
    default_base_price_source: kalshi.default_base_price_source,
    scaling_mode: cleanMode,
    strike_step: cleanStep,
    k_center: kCenter,
    tp1,
    tp2,
    tp3,
    min_twin: minTwin,
    best_twin: bestTwin,
    adverse_bound: adverseBound,
    strike_ladder: strikeLadder,
    custom_strike_eval: customStrikeEval,
  };
}

/**
 * Exact Kalshi Binary Contract Edge (¢) & Quarter-Kelly (%) calculator:
 *   Edge = Fair_Cents - Market_Cents
 *   Full_Kelly = (p - c) / (1 - c) = (Fair_Cents - Market_Cents) / (100 - Market_Cents)
 *   Quarter_Kelly_% = 0.25 * Full_Kelly * 100  (clamped to >= 0)
 */
export function computeEdgeAndQuarterKelly(
  fairCents: number,
  marketCentsRaw: string | number | null | undefined,
  opts?: {
    sizingMultiplier?: number;
    bankrollUsd?: number;
    maxOrderUsd?: number;
  }
): {
  valid: boolean;
  marketCents: number | null;
  edgeCents: number | null;
  rawQuarterKellyPct: number | null;
  quarterKellyPct: number | null;
  rawRecommendedContracts: number;
  recommendedContracts: number;
  isPositiveEv: boolean;
} {
  if (marketCentsRaw === null || marketCentsRaw === undefined || String(marketCentsRaw).trim() === '') {
    return {
      valid: false,
      marketCents: null,
      edgeCents: null,
      rawQuarterKellyPct: null,
      quarterKellyPct: null,
      rawRecommendedContracts: 0,
      recommendedContracts: 0,
      isPositiveEv: false,
    };
  }
  const m = Number(marketCentsRaw);
  if (!Number.isFinite(m) || m <= 0 || m >= 100) {
    return {
      valid: false,
      marketCents: null,
      edgeCents: null,
      rawQuarterKellyPct: null,
      quarterKellyPct: null,
      rawRecommendedContracts: 0,
      recommendedContracts: 0,
      isPositiveEv: false,
    };
  }
  const multRaw = opts?.sizingMultiplier ?? 1.0;
  const effMult = Number.isFinite(multRaw) ? Math.max(0, Math.min(1, multRaw)) : 1.0;
  const bankroll = Number.isFinite(opts?.bankrollUsd) && (opts?.bankrollUsd || 0) > 0 ? Number(opts!.bankrollUsd) : 1000.0;
  const maxOrd = Number.isFinite(opts?.maxOrderUsd) && (opts?.maxOrderUsd || 0) > 0 ? Number(opts!.maxOrderUsd) : 50.0;

  const edge = roundTo(fairCents - m, 2);
  const fullKelly = edge > 0 ? edge / (100.0 - m) : 0;
  const rawQK = edge > 0 ? 0.25 * fullKelly : 0;
  const rawQKPct = edge > 0 ? roundTo(rawQK * 100.0, 2) : 0;
  const adjQKPct = edge > 0 ? roundTo(rawQKPct * effMult, 2) : 0;

  const pDollars = m / 100.0;
  const solveContracts = (mult: number): number => {
    if (edge <= 0 || mult <= 0 || pDollars <= 0) return 0;
    const cap = Math.min(bankroll * rawQK * mult, maxOrd * mult, bankroll);
    let cTry = Math.floor(cap / pDollars);
    const hardLim = Math.min(maxOrd * mult, bankroll);
    while (cTry > 0) {
      const fee = Math.ceil(0.07 * cTry * pDollars * (1.0 - pDollars) * 100.0 - 1e-12) / 100.0;
      if (cTry * pDollars + fee <= hardLim + 1e-9) return cTry;
      cTry--;
    }
    return 0;
  };

  return {
    valid: true,
    marketCents: m,
    edgeCents: edge,
    rawQuarterKellyPct: rawQKPct,
    quarterKellyPct: adjQKPct,
    rawRecommendedContracts: solveContracts(1.0),
    recommendedContracts: solveContracts(effMult),
    isPositiveEv: edge > 0,
  };
}

/**
 * Verbatim Kalshi Taker (0.07) & Maker (0.0175) Fee, Net Edge (¢), and Fee-Adjusted Quarter-Kelly (%) calculator:
 *   taker_fee_dollars = ceil(0.07 * C * P * (1 - P) * 100) / 100
 *   maker_fee_dollars = ceil(0.0175 * C * P * (1 - P) * 100) / 100
 *   gross_edge_cents  = (fair_prob - P) * 100
 *   effective_cost    = P + (fee_dollars / C)
 *   net_edge_cents    = (fair_prob - effective_cost) * 100
 *   quarter_kelly     = 0.25 * (fair_prob - effective_cost) / (1 - effective_cost)  if fair_prob > effective_cost else 0
 */
export function computeKalshiFeeAdjustedMetrics(opts: {
  fairCents: number;
  priceCents: number;
  contracts: number;
  isMaker?: boolean;
}): {
  valid: boolean;
  priceDollars: number;
  takerFeeDollars: number;
  makerFeeDollars: number;
  activeFeeDollars: number;
  totalCostDollars: number;
  maxPayoutDollars: number;
  maxProfitDollars: number;
  effectiveCost: number;
  grossEdgeCents: number;
  netEdgeCents: number;
  quarterKellyPct: number;
  isPositiveNetEdge: boolean;
} {
  const c = Math.max(1, Math.floor(Number(opts.contracts) || 1));
  const pCents = Math.round(Number(opts.priceCents) || 0);
  if (pCents < 1 || pCents > 99) {
    return {
      valid: false,
      priceDollars: 0,
      takerFeeDollars: 0,
      makerFeeDollars: 0,
      activeFeeDollars: 0,
      totalCostDollars: 0,
      maxPayoutDollars: c,
      maxProfitDollars: 0,
      effectiveCost: 0,
      grossEdgeCents: 0,
      netEdgeCents: 0,
      quarterKellyPct: 0,
      isPositiveNetEdge: false,
    };
  }
  const p = roundTo(pCents / 100.0, 4);
  const fp = Math.max(0, Math.min(1, (Number(opts.fairCents) || 0) / 100.0));
  const takerFee = Math.ceil(0.07 * c * p * (1.0 - p) * 100.0 - 1e-12) / 100.0;
  const makerFee = Math.ceil(0.0175 * c * p * (1.0 - p) * 100.0 - 1e-12) / 100.0;
  const activeFee = opts.isMaker ? makerFee : takerFee;
  const effCost = p + activeFee / c;
  const grossEdge = (fp - p) * 100.0;
  const netEdge = (fp - effCost) * 100.0;
  const qk =
    fp > effCost && effCost < 1.0 ? 0.25 * ((fp - effCost) / (1.0 - effCost)) : 0.0;
  const totalCost = roundTo(c * p + activeFee, 2);
  return {
    valid: true,
    priceDollars: p,
    takerFeeDollars: roundTo(takerFee, 2),
    makerFeeDollars: roundTo(makerFee, 2),
    activeFeeDollars: roundTo(activeFee, 2),
    totalCostDollars: totalCost,
    maxPayoutDollars: roundTo(c, 2),
    maxProfitDollars: roundTo(c - totalCost, 2),
    effectiveCost: roundTo(effCost, 4),
    grossEdgeCents: roundTo(grossEdge, 2),
    netEdgeCents: roundTo(netEdge, 2),
    quarterKellyPct: roundTo(qk * 100.0, 2),
    isPositiveNetEdge: netEdge > 0 && qk > 0,
  };
}

export function previewKalshiV2OrderConversion(opts: {
  action: 'buy' | 'sell';
  outcome: 'YES' | 'NO';
  priceCents: number;
  count: number;
}): { side: 'bid' | 'ask'; price: string; count: string } {
  const p = Math.min(99, Math.max(1, Math.round(opts.priceCents || 50)));
  const c = Math.max(1, Math.floor(opts.count || 1));
  if (opts.action === 'buy' && opts.outcome === 'YES') {
    return { side: 'bid', price: (p / 100.0).toFixed(4), count: String(c) };
  }
  if (opts.action === 'buy' && opts.outcome === 'NO') {
    return { side: 'ask', price: ((100 - p) / 100.0).toFixed(4), count: String(c) };
  }
  if (opts.action === 'sell' && opts.outcome === 'YES') {
    return { side: 'ask', price: (p / 100.0).toFixed(4), count: String(c) };
  }
  return { side: 'bid', price: ((100 - p) / 100.0).toFixed(4), count: String(c) };
}

