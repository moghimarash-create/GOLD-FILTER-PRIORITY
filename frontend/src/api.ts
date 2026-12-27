import {
  AutoFilterFacetResponse,
  AutoPilotConfig,
  AutoPilotStatusResponse,
  AutoRunResponse,
  ChainStep,
  ColumnDefaultTolerance,
  ColumnSchemaItem,
  DailyReportsResponse,
  DatasetAudit,
  DatasetProfile,
  EnsembleLeaderboardResponse,
  FormulaConsensusPayload,
  KalshiConfigSaveResponse,
  KalshiExecutionMode,
  KalshiLiveMarketsResponse,
  KalshiOrderbookResponse,
  KalshiPortfolioResponse,
  KalshiScalingMode,
  KalshiStatusResponse,
  ManualDayResponse,
  ManualFilterInput,
  OptimizerResponse,
  PriceSyncResponse,
  PriceSyncStatus,
  PriorityChain,
  TimeframeMode,
  WeeklyScheduleResponse,
} from './types';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    cache: 'no-store',
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      'Cache-Control': 'no-cache',
      ...(init?.headers || {}),
    },
  });
  const data = await res.json().catch(() => null);
  if (res.status === 401 && data && data.auth_locked === true && typeof window !== 'undefined') {
    window.location.reload();
  }
  if (!res.ok || (data && data.ok === false)) {
    const msg = (data && (data.detail || data.message)) || `خطای ارتباط با سرور (${res.status})`;
    throw new Error(msg);
  }
  return data as T;
}

export const api = {
  getAuthStatus(): Promise<{
    auth_enabled: boolean;
    authenticated: boolean;
  }> {
    return requestJson('/api/auth/status');
  },

  logout(): Promise<{
    ok: boolean;
    authenticated: boolean;
    message?: string;
  }> {
    return requestJson('/api/auth/logout', {
      method: 'POST',
    });
  },

  getSchema(): Promise<{
    ok: boolean;
    columns_count: number;
    groups?: Array<{ id: number; title: string }>;
    columns: ColumnSchemaItem[];
  }> {
    return requestJson('/api/schema');
  },

  getProfiles(): Promise<{
    ok: boolean;
    active_profile_id: string;
    profiles: DatasetProfile[];
    active_audit: DatasetAudit | null;
    price_sync?: PriceSyncStatus | null;
    has_service_account_env: boolean;
  }> {
    return requestJson('/api/profiles');
  },

  getPriceSyncStatus(profile_id?: string): Promise<{
    ok: boolean;
    profile_id: string;
    price_sync: PriceSyncStatus;
  }> {
    const qs = profile_id ? `?profile_id=${encodeURIComponent(profile_id)}` : '';
    return requestJson(`/api/prices/status${qs}`);
  },

  syncGoldPrices(payload?: {
    profile_id?: string;
    force?: boolean;
  }): Promise<PriceSyncResponse> {
    return requestJson('/api/prices/sync', {
      method: 'POST',
      body: JSON.stringify(payload ?? { force: true }),
    });
  },

  activateProfile(profile_id: string): Promise<{
    ok: boolean;
    active_profile_id: string;
    profiles: DatasetProfile[];
    active_audit: DatasetAudit | null;
  }> {
    return requestJson('/api/profiles/activate', {
      method: 'POST',
      body: JSON.stringify({ profile_id }),
    });
  },

  createProfile(payload: {
    name: string;
    symbol?: string;
    spreadsheet_url: string;
    sheet_tab: string;
    kalshi_daily_series?: string;
    kalshi_weekly_series?: string;
    auto_sync?: boolean;
  }): Promise<{
    ok: boolean;
    profile: DatasetProfile;
    active_profile_id: string;
    profiles: DatasetProfile[];
    sync_error?: string | null;
  }> {
    return requestJson('/api/profiles', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  deleteProfile(profile_id: string): Promise<{
    ok: boolean;
    active_profile_id: string;
    profiles: DatasetProfile[];
  }> {
    return requestJson(`/api/profiles/${encodeURIComponent(profile_id)}`, {
      method: 'DELETE',
    });
  },

  syncDataset(profile_id: string): Promise<{
    ok: boolean;
    message: string;
    audit: DatasetAudit;
    price_sync?: PriceSyncStatus | null;
    profile: DatasetProfile;
  }> {
    return requestJson(`/api/datasets/${encodeURIComponent(profile_id)}/sync`, {
      method: 'POST',
    });
  },

  uploadDataset(profile_id: string, file: File): Promise<{
    ok: boolean;
    message: string;
    audit: DatasetAudit;
    profile: DatasetProfile;
  }> {
    const fd = new FormData();
    fd.append('file', file);
    return requestJson(`/api/datasets/${encodeURIComponent(profile_id)}/upload`, {
      method: 'POST',
      body: fd,
    });
  },

  getPriorityChains(
    timeframe: TimeframeMode = 'daily',
    profile_id?: string
  ): Promise<{
    ok: boolean;
    timeframe?: TimeframeMode;
    core_3x3_columns: string[];
    column_defaults?: Record<string, ColumnDefaultTolerance>;
    active_chain_id: string;
    active_daily_chain_id?: string;
    active_weekly_chain_id?: string;
    active_chain: PriorityChain;
    chains: PriorityChain[];
    daily_chains?: PriorityChain[];
    weekly_chains?: PriorityChain[];
    all_chains?: PriorityChain[];
    chains_file?: string;
  }> {
    const profParam = profile_id ? `&profile_id=${encodeURIComponent(profile_id)}` : '';
    return requestJson(`/api/priority-chains?timeframe=${encodeURIComponent(timeframe)}${profParam}`);
  },

  savePriorityChain(payload: {
    timeframe?: TimeframeMode;
    chain_id?: string;
    active_chain_id?: string;
    name?: string;
    method_badge?: string;
    order_mode?: 'priority' | 'largest_freq';
    min_samples?: number;
    min_rows?: number;
    max_cap?: number | null;
    steps?: ChainStep[];
    reset_defaults?: boolean;
    delete_chain_id?: string;
  }): Promise<{
    ok: boolean;
    timeframe?: TimeframeMode;
    column_defaults?: Record<string, ColumnDefaultTolerance>;
    active_chain_id: string;
    active_daily_chain_id?: string;
    active_weekly_chain_id?: string;
    active_chain: PriorityChain;
    chains: PriorityChain[];
    daily_chains?: PriorityChain[];
    weekly_chains?: PriorityChain[];
    all_chains?: PriorityChain[];
    persisted?: boolean;
    chains_file?: string;
    chains_file_size_bytes?: number;
    persisted_at?: string;
    saved_chain_id?: string | null;
    saved_chain?: PriorityChain | null;
  }> {
    const isDirectSlotPut = Boolean(
      payload.chain_id &&
        payload.steps &&
        !payload.reset_defaults &&
        !payload.delete_chain_id &&
        (payload.chain_id.startsWith('daily_discovery_') ||
          payload.chain_id.startsWith('weekly_discovery_') ||
          payload.chain_id.startsWith('custom'))
    );
    const url = isDirectSlotPut
      ? `/api/priority-chains/${encodeURIComponent(payload.chain_id!)}`
      : '/api/priority-chains';
    return requestJson(url, {
      method: isDirectSlotPut ? 'PUT' : 'POST',
      body: JSON.stringify(payload),
    });
  },

  getFormulaConsensus(payload: {
    timeframe?: TimeframeMode;
    target_date?: string;
    profile_id?: string;
  }): Promise<FormulaConsensusPayload> {
    const params = new URLSearchParams();
    params.set('timeframe', payload.timeframe || 'daily');
    if (payload.target_date) params.set('target_date', payload.target_date);
    if (payload.profile_id) params.set('profile_id', payload.profile_id);
    return requestJson(`/api/priority-chains/consensus?${params.toString()}`);
  },

  getEnsembleLeaderboard(payload: {
    profile_id?: string;
    timeframe?: TimeframeMode;
    target_date?: string;
    include_self?: boolean;
  }): Promise<EnsembleLeaderboardResponse> {
    const params = new URLSearchParams();
    params.set('timeframe', payload.timeframe || 'daily');
    if (payload.profile_id) params.set('profile_id', payload.profile_id);
    if (payload.target_date) params.set('target_date', payload.target_date);
    if (payload.include_self !== undefined) params.set('include_self', String(payload.include_self));
    return requestJson(`/api/ensemble-leaderboard?${params.toString()}`);
  },

  getAutoFilterFacet(payload: {
    profile_id: string;
    timeframe?: TimeframeMode;
    col_key: string;
    target_date?: string;
    day_filter: string;
    include_today: boolean;
    filters: ManualFilterInput[];
    search?: string;
    limit?: number;
  }): Promise<AutoFilterFacetResponse> {
    const encoded = encodeURIComponent(JSON.stringify(payload));
    return requestJson(`/api/autofilter/facet?q=${encoded}`);
  },

  queryManualDay(payload: {
    profile_id: string;
    timeframe?: TimeframeMode;
    target_date?: string;
    day_filter: string;
    include_today: boolean;
    filters: ManualFilterInput[];
    date_search: string;
    page: number;
    page_size: number;
    full_columns: boolean;
    extra_dropdown_cols: string[];
    custom_base_price?: number | null;
    scaling_mode?: 'pct' | 'dollar';
    strike_step?: number;
    custom_strike?: number | null;
    consensus_sizing_enabled?: boolean;
  }): Promise<ManualDayResponse> {
    const encoded = encodeURIComponent(JSON.stringify(payload));
    return requestJson(`/api/manual/query?q=${encoded}`);
  },

  runAutoNarrowing(payload: {
    profile_id: string;
    chain_id?: string;
    timeframe?: TimeframeMode;
    target_date?: string;
    include_today: boolean;
    min_samples?: number;
    min_rows?: number;
    max_cap?: number | null;
    order_mode?: string;
    method_badge?: string;
    steps?: ChainStep[];
    custom_base_price?: number | null;
    scaling_mode?: 'pct' | 'dollar';
    strike_step?: number;
    custom_strike?: number | null;
    consensus_sizing_enabled?: boolean;
  }): Promise<AutoRunResponse> {
    const encoded = encodeURIComponent(JSON.stringify(payload));
    return requestJson(`/api/auto/run?q=${encoded}`);
  },

  getWeeklySchedule(payload: {
    profile_id: string;
    chain_id?: string;
    timeframe?: TimeframeMode;
    window: string;
    min_samples?: number;
    min_rows?: number;
    max_cap?: number | null;
    order_mode?: string;
    include_pending_52: boolean;
    start_date?: string;
    end_date?: string;
    steps?: ChainStep[];
    scaling_mode?: 'pct' | 'dollar';
  }): Promise<WeeklyScheduleResponse> {
    const encoded = encodeURIComponent(JSON.stringify(payload));
    return requestJson(`/api/weekly/schedule?q=${encoded}`);
  },

  runPriorityOptimizer(payload: {
    profile_id: string;
    timeframe?: TimeframeMode;
    min_samples: number;
    min_rows?: number;
    max_steps: number;
    require_day_first: boolean;
    target_window: string;
  }): Promise<OptimizerResponse> {
    const encoded = encodeURIComponent(JSON.stringify({ ...payload, min_rows: payload.min_rows ?? payload.min_samples }));
    return requestJson(`/api/optimizer/optimize?q=${encoded}`);
  },

  async downloadXlsx(payload: {
    profile_id: string;
    chain_id?: string;
    timeframe?: TimeframeMode;
    filters: ManualFilterInput[];
    target_date?: string;
    walk_forward: boolean;
    daily_only: boolean;
    day_filter?: string;
    custom_base_price?: number | null;
    scaling_mode?: 'pct' | 'dollar';
    strike_step?: number;
  }): Promise<void> {
    const encoded = encodeURIComponent(JSON.stringify(payload));
    const res = await fetch(`/api/export/xlsx?q=${encoded}`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: 'خطا در تولید فایل اکسل' }));
      throw new Error(err.detail || 'خطا در دانلود فایل اکسل');
    }
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const tStr = (payload.target_date || 'export').replace(/-/g, '');
    const tfTag = payload.timeframe === 'weekly' ? 'WEEKLY_' : '';
    a.download = `GOLD_FILTER_PRIORITY_${tfTag}${payload.profile_id.toUpperCase()}_${tStr}.xlsx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  },

  // ---- Level 2: Official Kalshi Trade API v2 Client Methods ----
  getKalshiStatus(): Promise<{ ok: boolean } & KalshiStatusResponse> {
    return requestJson('/api/kalshi/status');
  },

  saveKalshiConfig(payload: {
    api_key_id?: string;
    private_key_pem?: string;
    env?: 'prod' | 'demo';
    paper_bankroll_usd?: number;
    max_order_usd?: number;
    max_daily_exposure_usd?: number;
    test_connection?: boolean;
  }): Promise<KalshiConfigSaveResponse> {
    return requestJson('/api/kalshi/config', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  deleteKalshiConfig(): Promise<{
    ok: boolean;
    status: KalshiStatusResponse;
    message: string;
  }> {
    return requestJson('/api/kalshi/config', {
      method: 'DELETE',
    });
  },

  getKalshiPortfolio(profile_id?: string): Promise<KalshiPortfolioResponse> {
    const qs = profile_id ? `?profile_id=${encodeURIComponent(profile_id)}` : '';
    return requestJson(`/api/kalshi/portfolio${qs}`);
  },

  getKalshiMarkets(payload: {
    profile_id?: string;
    chain_id?: string;
    timeframe?: TimeframeMode;
    target_date?: string;
    event_ticker?: string | null;
    scaling_mode?: KalshiScalingMode;
    custom_base_price?: number | null;
    execution_mode?: KalshiExecutionMode;
    source_mode?: 'auto' | 'manual';
    filters?: ManualFilterInput[];
    day_filter?: string;
    steps?: ChainStep[];
    min_samples?: number;
    max_cap?: number | null;
    order_mode?: string;
    consensus_sizing_enabled?: boolean;
    force_refresh?: boolean;
  }): Promise<KalshiLiveMarketsResponse> {
    const encoded = encodeURIComponent(JSON.stringify(payload));
    return requestJson(`/api/kalshi/markets?q=${encoded}`);
  },

  getKalshiOrderbook(ticker: string, force_refresh = false): Promise<KalshiOrderbookResponse> {
    return requestJson(
      `/api/kalshi/orderbook/${encodeURIComponent(ticker)}?force_refresh=${force_refresh}`
    );
  },

  placeKalshiOrder(payload: {
    mode: KalshiExecutionMode;
    ticker: string;
    side: 'YES' | 'NO';
    action?: 'buy' | 'sell';
    count: number;
    price_cents: number;
    time_in_force?: 'good_till_canceled' | 'immediate_or_cancel' | 'fill_or_kill';
    confirm_live?: boolean;
    auto_tp_cents?: number | null;
    tp_sell_count?: number | null;
    target_date?: string;
    strike_type?: string | null;
    floor_strike?: number | null;
    cap_strike?: number | null;
    fair_cents?: number | null;
    predicted_dir?: string | null;
    total_twins?: number | null;
    win_twins?: number | null;
  }): Promise<{
    ok: boolean;
    mode: KalshiExecutionMode;
    live_sent: boolean;
    order_id?: string;
    fill_count?: number;
    remaining_count?: number;
    message: string;
  }> {
    return requestJson('/api/kalshi/order', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  placeKalshiBarbell(payload: {
    mode: KalshiExecutionMode;
    legs: Array<{
      role?: string;
      ticker: string;
      side: 'YES' | 'NO';
      count: number;
      price_cents: number;
      bid_cents?: number | null;
      current_ask_cents?: number | null;
      target_limit_cents?: number | null;
      cancel_after_et?: string | null;
      time_in_force?: string;
      auto_tp_cents?: number | null;
      tp_sell_count?: number | null;
      strike_type?: string | null;
      floor_strike?: number | null;
      cap_strike?: number | null;
      fair_cents?: number | null;
      total_twins?: number | null;
      win_twins?: number | null;
    }>;
    confirm_live?: boolean;
    target_date?: string;
    predicted_dir?: string;
  }): Promise<{
    ok: boolean;
    mode: KalshiExecutionMode;
    live_sent: boolean;
    legs_executed: number;
    message: string;
  }> {
    return requestJson('/api/kalshi/barbell', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  cancelKalshiOrder(order_id: string, market_ticker?: string): Promise<{
    ok: boolean;
    mode: string;
    order_id: string;
    message: string;
  }> {
    const qs = market_ticker ? `?market_ticker=${encodeURIComponent(market_ticker)}` : '';
    return requestJson(`/api/kalshi/order/${encodeURIComponent(order_id)}${qs}`, {
      method: 'DELETE',
    });
  },

  // ---- Autonomous Background AutoPilot & Tab 5 Daily Position Reports API ----
  getAutoPilotStatus(): Promise<AutoPilotStatusResponse> {
    return requestJson('/api/autopilot/status');
  },

  saveAutoPilotConfig(payload: Partial<AutoPilotConfig>): Promise<{
    ok: boolean;
    config: AutoPilotConfig;
    status: AutoPilotStatusResponse;
    message: string;
  }> {
    return requestJson('/api/autopilot/config', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  runAutoPilotNow(payload?: {
    ignore_time_window?: boolean;
    reset_day_lock?: boolean;
  }): Promise<{
    ok: boolean;
    cycle: Record<string, unknown>;
    status: AutoPilotStatusResponse;
  }> {
    return requestJson('/api/autopilot/run-now', {
      method: 'POST',
      body: JSON.stringify(payload ?? { ignore_time_window: true, reset_day_lock: false }),
    });
  },

  getDailyReports(params?: {
    timeframe?: string;
    mode?: string;
    status?: string;
    source?: string;
    limit?: number;
  }): Promise<DailyReportsResponse> {
    const qs = new URLSearchParams();
    if (params?.timeframe) qs.set('timeframe', params.timeframe);
    if (params?.mode) qs.set('mode', params.mode);
    if (params?.status) qs.set('status', params.status);
    if (params?.source) qs.set('source', params.source);
    if (params?.limit !== undefined) qs.set('limit', String(params.limit));
    const qStr = qs.toString();
    return requestJson(`/api/reports/daily${qStr ? `?${qStr}` : ''}`);
  },

  reconcileDailyReports(): Promise<
    DailyReportsResponse & {
      reconcile: {
        checked_open_reports: number;
        updated_reports: number;
        closed_now: number;
      };
      message: string;
    }
  > {
    return requestJson('/api/reports/reconcile', {
      method: 'POST',
    });
  },

  deleteDailyReport(report_id: string): Promise<
    DailyReportsResponse & {
      deleted_report_id: string;
      released_idempotency_key?: string | null;
      target_date?: string | null;
      event_ticker?: string | null;
      execution_mode: string;
      previous_status: string;
      removed_paper_orders_count: number;
      status: AutoPilotStatusResponse;
      message: string;
    }
  > {
    return requestJson(`/api/reports/daily/${encodeURIComponent(report_id)}`, {
      method: 'DELETE',
    });
  },

  async downloadDailyReportsXlsx(params?: {
    timeframe?: string;
    mode?: string;
    status?: string;
    source?: string;
  }): Promise<void> {
    const qs = new URLSearchParams();
    if (params?.timeframe) qs.set('timeframe', params.timeframe);
    if (params?.mode) qs.set('mode', params.mode);
    if (params?.status) qs.set('status', params.status);
    if (params?.source) qs.set('source', params.source);
    const qStr = qs.toString();
    const res = await fetch(`/api/reports/export.xlsx${qStr ? `?${qStr}` : ''}`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: 'خطا در تولید اکسل گزارش روزانه' }));
      throw new Error(err.detail || 'خطا در دانلود اکسل گزارش روزانه');
    }
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const todayStr = new Date().toISOString().slice(0, 10).replace(/-/g, '');
    a.download = `GOLD_DAILY_POSITION_REPORTS_${todayStr}.xlsx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  },
};

