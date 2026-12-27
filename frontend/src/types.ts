export type ActiveTab = 'manual' | 'auto' | 'weekly' | 'optimizer' | 'daily_report';
export type TimeframeMode = 'daily' | 'weekly';

export interface ColumnSchemaItem {
  index: number;
  excel_letter: string;
  col_key: string;
  name: string;
  persian_label: string;
  group_id: number;
  group_title: string;
  kind: 'categorical' | 'numeric' | 'discrete_numeric' | 'date' | 'blank';
  has_numeric: boolean;
  is_outcome: boolean;
  scanner_eligible: boolean;
}

export interface DatasetProfile {
  id: string;
  name: string;
  symbol: string;
  spreadsheet_url: string;
  spreadsheet_id: string;
  sheet_tab: string;
  gid?: string | null;
  kalshi_daily_series?: string;
  kalshi_weekly_series?: string;
  is_default: boolean;
  has_parquet?: boolean;
  last_synced_at?: string | null;
  last_sync_source?: string | null;
}

export interface DateEntry {
  date: string;
  actual_dir: string;
  weekday: string;
}

export interface WeeklyDateEntry {
  date: string;
  week_start_date: string;
  week_end_date: string;
  trading_days_count: number;
  actual_dir: string;
  weekday: string;
}

export interface DatasetAudit {
  profile_id: string;
  columns_count: number;
  total_rows: number;
  daily_rows: number;
  weekly_monthly_rows: number;
  settled_rows: number;
  up_rows: number;
  down_rows: number;
  pending_rows: number;
  min_date: string;
  max_date: string;
  last_settled_date: string;
  first_pending_date: string;
  dates: DateEntry[];
  weekly_rows?: number;
  weekly_settled_rows?: number;
  weekly_up_rows?: number;
  weekly_down_rows?: number;
  weekly_pending_rows?: number;
  weekly_min_date?: string;
  weekly_max_date?: string;
  weekly_last_settled_date?: string;
  weekly_first_pending_date?: string;
  weekly_dates?: WeeklyDateEntry[];
  parquet_size_kb: number;
  query_ms: number;
}

export interface ManualFilterInput {
  col_key: string;
  mode: 'categorical' | 'range';
  values: string[];
  tolerance?: number | null;
  min?: number | string | null;
  max?: number | string | null;
  lock_target?: boolean;
  negate?: boolean;
  enabled: boolean;
}

export interface DropdownOption {
  value: string;
  count: number;
  up_count: number;
  down_count: number;
  win_rate_pct: number;
  dominant_dir: 'UP' | 'DOWN' | 'TIE';
  is_target: boolean;
}

export interface DropdownMeta {
  col_key: string;
  index?: number;
  excel_letter: string;
  name: string;
  short_label: string;
  persian_label: string;
  group_id?: number;
  group_title?: string;
  kind: string;
  has_numeric: boolean;
  is_outcome?: boolean;
  excel_min: number | null;
  excel_max: number | null;
  target_value: string;
  target_num: number | null;
  target_count: number;
  target_up_count?: number;
  target_down_count?: number;
  total_distinct?: number;
  matching_distinct?: number;
  options: DropdownOption[];
}

export interface AutoFilterFacetResponse {
  ok: boolean;
  profile_id: string;
  query_ms: number;
  target_date: string;
  context_pool_rows: number;
  facet: DropdownMeta;
}

export interface NextRecommendation {
  col_key: string;
  excel_letter: string;
  name: string;
  short_label: string;
  persian_label: string;
  value: string;
  count: number;
  up_count: number;
  down_count: number;
  win_rate_pct: number;
}

export interface AppliedManualFilter {
  col_key: string;
  name: string;
  persian_label?: string;
  excel_letter: string;
  clamped_range?: [number, number] | null;
  values: string[];
  tolerance?: number | string | null;
  min?: number | string | null;
  max?: number | string | null;
  lock_target?: boolean;
  negate?: boolean;
  after_count?: number;
  after_up?: number;
  after_down?: number;
}

export type KalshiScalingMode = 'pct' | 'dollar';
export type KalshiBasePriceSource =
  | 'actual_open'
  | 'week_open'
  | 'latest_settled_close'
  | 'kalshi_implied_spot'
  | 'user_override';
export type KalshiEdgeSide = 'YES' | 'NO';

export interface KalshiTargetLevel {
  price: number;
  delta: number;
  pct: number;
  ref_date: string;
  ref_return_pct: number;
  ref_price_change: number;
  ref_open_price: number;
  ref_close_price: number;
  hit: boolean | null;
}

export interface KalshiAdverseBound extends KalshiTargetLevel {
  adverse_count: number;
  is_pure_fallback: boolean;
  label: string;
}

export interface KalshiStrikeRow {
  strike: number;
  bracket_upper: number;
  offset_from_p0: number;
  offset_pct: number;
  total_count: number;
  above_count: number;
  below_count: number;
  bracket_count: number;
  prob_above: number;
  prob_below: number;
  prob_bracket: number;
  fair_yes_cents: number;
  fair_no_cents: number;
  fair_bracket_cents: number;
  is_center: boolean;
  tags: string[];
  actual_settled_above: boolean | null;
  actual_in_bracket: boolean | null;
}

export interface KalshiModePayload {
  scaling_mode: KalshiScalingMode;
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

export interface KalshiTwinPoint {
  date: string;
  actual_dir: 'UP' | 'DOWN';
  open_price: number;
  close_price: number;
  price_change: number;
  return_pct: number;
  projected_close_pct: number;
  projected_close_dollar: number;
  overlap_count?: number;
  matched_members?: string[];
}

export type ConsensusSizingTier = 'FULL' | 'STRONG' | 'CAUTIOUS' | 'CONTRARIAN';

export interface ConsensusSizingMeta {
  enabled: boolean;
  consensus_sizing_enabled?: boolean;
  source: 'ensemble' | 'reference_consensus' | string;
  tier: ConsensusSizingTier;
  predicted_dir: 'UP' | 'DOWN';
  consensus_dir: 'UP' | 'DOWN';
  is_aligned_with_consensus: boolean;
  agree_count: number;
  aligned_votes: number;
  reference_agree_count: number;
  total_members: number;
  vote_ratio_label: string;
  strategy_id?: string;
  strategy_badge_fa?: string;
  raw_multiplier: number;
  effective_multiplier: number;
  multiplier: number;
  raw_anchor_weight_pct: number;
  raw_accelerator_weight_pct?: number;
  raw_runner_weight_pct?: number;
  raw_sniper_weight_pct: number;
  anchor_weight_pct: number;
  accelerator_weight_pct?: number;
  runner_weight_pct?: number;
  sniper_weight_pct: number;
  raw_barbell_split_label: string;
  barbell_split_label: string;
  badge_text: string;
  effective_badge_text?: string;
}

export const DUAL_PULLBACK_BADGE_FA =
  '🎯 دو پوزیشنی دقیق: پله ۱ ATM (~50¢) + پله ۲ لیمیت پولبک (انقضا 11:30 ET · بدون TP)';
export const STRATEGY4_BADGE_FA = DUAL_PULLBACK_BADGE_FA;

export interface KalshiTargetsPayload {
  timeframe?: TimeframeMode;
  target_date: string;
  strict_walk_forward: boolean;
  max_twin_date: string | null;
  predicted_dir: 'UP' | 'DOWN';
  actual_dir: string;
  actual_open_price: number | null;
  actual_close_price: number | null;
  latest_settled_date: string | null;
  latest_settled_close: number | null;
  stale_trading_days?: number;
  default_base_price: number;
  default_base_price_source: KalshiBasePriceSource;
  base_price: number;
  base_price_source: KalshiBasePriceSource;
  scaling_mode: KalshiScalingMode;
  strike_step: number;
  total_twins: number;
  up_twins: number;
  down_twins: number;
  aligned_count: number;
  adverse_count: number;
  k_center: number;
  tp1: KalshiTargetLevel | null;
  tp2: KalshiTargetLevel | null;
  tp3: KalshiTargetLevel | null;
  min_twin: KalshiTargetLevel | null;
  best_twin: KalshiTargetLevel | null;
  adverse_bound: KalshiAdverseBound | null;
  strike_ladder: KalshiStrikeRow[];
  custom_strike_eval: KalshiStrikeRow | null;
  modes: {
    pct?: KalshiModePayload;
    dollar?: KalshiModePayload;
  };
  twins: KalshiTwinPoint[];
  consensus_sizing?: ConsensusSizingMeta;
  barbell_split?: {
    anchor_weight_pct: number;
    sniper_weight_pct: number;
    split_label: string;
    sizing_multiplier: number;
  };
}

export interface TargetHitRatesSummary {
  settled_days: number;
  win_days: number;
  tp1_hits: number;
  tp2_hits: number;
  tp3_hits: number;
  overall_tp1_hit_pct: number;
  overall_tp2_hit_pct: number;
  overall_tp3_hit_pct: number;
  win_day_tp1_hits: number;
  win_day_tp2_hits: number;
  win_day_tp3_hits: number;
  win_day_tp1_hit_pct: number;
  win_day_tp2_hit_pct: number;
  win_day_tp3_hit_pct: number;
}

export interface RowSummary {
  row_order: number;
  display_rank?: number;
  date: string;
  date_raw: string;
  week_start_date?: string;
  week_end_date?: string;
  trading_days_count?: number;
  days_badge?: string;
  day: string;
  weekday: string;
  price: number | null;
  open_price: number | null;
  close_price: number | null;
  price_change: number | null;
  return_pct: number | null;
  actual_dir: string;
  prim: string[];
  final: string[];
  ele_p: string[];
  geo_fig: string;
  cells: Record<string, string>;
  projected_close_pct?: number | null;
  projected_close_dollar?: number | null;
  projected_close?: number | null;
  overlap_count?: number;
  total_member_overlap_count?: number;
  matched_members?: string[];
}

export interface ManualDayResponse {
  ok: boolean;
  profile_id: string;
  timeframe?: TimeframeMode;
  query_ms: number;
  target_date: string;
  target_day: string;
  target_day_persian: string;
  day_filter: string;
  resolved_day_name: string;
  include_today: boolean;
  base_pool_rows: number;
  target_row: RowSummary;
  next_recommendation?: NextRecommendation | null;
  stats: {
    total_rows: number;
    up_count: number;
    down_count: number;
    avg_up: number;
    avg_down: number;
    sum_price_change: number;
    avg_price_change: number;
    win_rate_pct: number;
    dominant_dir: string;
  };
  dropdowns: DropdownMeta[];
  applied_filters: AppliedManualFilter[];
  pagination: {
    page: number;
    page_size: number;
    total_rows: number;
    total_pages: number;
    from_row: number;
    to_row: number;
  };
  rows: RowSummary[];
  kalshi_targets?: KalshiTargetsPayload;
}

export interface ChainStep {
  col_key: string;
  mode: 'exact' | 'range';
  tolerance: number;
  enabled: boolean;
  label?: string;
}

export interface ColumnDefaultTolerance {
  col_key: string;
  eligible: boolean;
  mode: 'exact' | 'range';
  tolerance: number;
  has_numeric_bounds: boolean;
  excel_min: number | null;
  excel_max: number | null;
  family_key: string;
  family_label: string;
}

export type EnsemblePoolMode = 'union' | 'aligned';

export interface PriorityChain {
  id: string;
  timeframe?: TimeframeMode;
  locked_builtin?: boolean;
  is_ensemble?: boolean;
  ensemble_group?: 'base3' | 'ref3' | 'base5' | string;
  pool_mode?: EnsemblePoolMode;
  is_discovery_slot?: boolean;
  discovery_slot?: number;
  is_empty?: boolean;
  slot_type?: 'builtin' | 'discovery_1' | 'discovery_2' | 'custom' | 'ensemble' | string;
  name: string;
  method_badge: string;
  order_mode?: 'priority' | 'largest_freq';
  min_samples: number;
  min_rows?: number;
  max_cap?: number | null;
  steps: ChainStep[];
  updated_at?: string;
}

export interface EnsembleMemberAnatomyItem {
  member_index: number;
  chain_id: string;
  slot_type: string;
  short_label: string;
  name: string;
  method_badge: string;
  order_mode: string;
  min_samples: number;
  min_rows?: number;
  max_cap?: number | null;
  predicted_dir: 'UP' | 'DOWN';
  confidence_pct: number;
  up_count: number;
  down_count: number;
  final_count: number;
  applied_steps: number;
  skipped_steps: number;
  applied_preview: string;
  is_aligned: boolean;
  pool_status: 'INCLUDED' | 'EXCLUDED_MINORITY' | string;
  max_twin_date?: string | null;
}

export interface EnsembleExecutionMeta {
  ensemble_id: string;
  name: string;
  method_badge: string;
  ensemble_group: 'base3' | 'ref3' | 'base5' | string;
  pool_mode: EnsemblePoolMode;
  predicted_dir: 'UP' | 'DOWN';
  up_votes: number;
  down_votes: number;
  agree_count: number;
  total_members: number;
  included_members_count: number;
  excluded_members_count: number;
  is_unanimous: boolean;
  vote_badge: string;
  raw_twins_sum: number;
  unique_twins_count: number;
  deduplicated_overlap_removed: number;
  empty_discovery_slots: string[];
  overlap_distribution: Record<string, number>;
  members: EnsembleMemberAnatomyItem[];
}

export interface EnsembleLeaderboardWindowStats {
  key: string;
  label: string;
  wins: number;
  losses: number;
  days: number;
  dropped: number;
  win_rate_pct: number;
  pnl_usd: number;
  tp1_hits: number;
  tp1_hit_pct: number;
  tp2_hits: number;
  tp2_hit_pct: number;
  avg_confidence_pct: number;
  avg_unique_twins: number;
}

export interface EnsembleLeaderboardTargetPreview {
  target_date: string;
  actual_dir: string;
  outcome: 'WIN' | 'LOSS' | 'PENDING' | 'UNKNOWN';
  predicted_dir: 'UP' | 'DOWN';
  up_votes: number;
  down_votes: number;
  agree_count: number;
  total_members: number;
  is_unanimous: boolean;
  vote_badge: string;
  unique_twins: number;
  raw_twins_sum: number;
  deduplicated_overlap_removed: number;
  up_twins: number;
  down_twins: number;
  confidence_pct: number;
  base_price: number;
  tp1_price: number | null;
  tp1_pct: number | null;
  tp2_price: number | null;
  tp2_pct: number | null;
}

export interface EnsembleLeaderboardItem {
  rank: number;
  chain_id: string;
  name: string;
  method_badge: string;
  timeframe: TimeframeMode;
  is_ensemble: boolean;
  locked_builtin: boolean;
  ensemble_group: 'base3' | 'ref3' | 'base5' | string;
  pool_mode: EnsemblePoolMode;
  members_count: number;
  member_labels: string[];
  empty_discovery_slots: string[];
  dropped: number;
  coverage_pct: number;
  windows: Record<string, EnsembleLeaderboardWindowStats>;
  w1_key: string;
  w2_key: string;
  w3_key: string;
  w4_key: string;
  w1_label: string;
  w2_label: string;
  w3_label: string;
  w4_label: string;
  w1_win_rate: number;
  w1_wins: number;
  w1_days: number;
  w1_dropped: number;
  w1_pnl_usd: number;
  w2_win_rate: number;
  w2_wins: number;
  w2_days: number;
  w2_dropped: number;
  w2_pnl_usd: number;
  w3_win_rate: number;
  w3_wins: number;
  w3_days: number;
  w3_dropped: number;
  w3_pnl_usd: number;
  w4_win_rate: number;
  w4_wins: number;
  w4_days: number;
  w4_dropped: number;
  w4_pnl_usd: number;
  tp1_hit_pct: number;
  tp2_hit_pct: number;
  avg_confidence_pct: number;
  avg_unique_twins: number;
  pnl_1y_usd: number;
  composite_score: number;
  target_preview: EnsembleLeaderboardTargetPreview;
}

export interface EnsembleLeaderboardResponse {
  ok: boolean;
  profile_id: string;
  query_ms: number;
  timeframe: TimeframeMode;
  target_date: string;
  include_self: boolean;
  strict_walk_forward: boolean;
  dropped: number;
  window_keys: string[];
  window_labels: string[];
  evaluated_members_count: number;
  has_discovery_1: boolean;
  has_discovery_2: boolean;
  ensembles: EnsembleLeaderboardItem[];
}

export interface FormulaConsensusItem {
  chain_id: string;
  slot_type: 'builtin_1' | 'discovery_1' | 'discovery_2' | string;
  short_label: string;
  name: string;
  predicted_dir: 'UP' | 'DOWN';
  confidence_pct: number;
  up_count: number;
  down_count: number;
  final_count: number;
  max_twin_date?: string | null;
}

export interface FormulaConsensusPayload {
  ok?: boolean;
  profile_id?: string;
  query_ms: number;
  timeframe: TimeframeMode;
  target_date: string;
  strict_walk_forward: boolean;
  consensus_dir: 'UP' | 'DOWN';
  agree_count: number;
  total_evaluated: number;
  up_votes: number;
  down_votes: number;
  is_unanimous: boolean;
  has_discovery: boolean;
  badge_text: string;
  formulas: FormulaConsensusItem[];
}

export interface AutoStepTrace {
  step: number;
  col_key: string;
  excel_letter: string;
  name: string;
  persian_label: string;
  mode: string;
  tolerance: number;
  applied_value: string;
  clamped_bounds?: [number, number] | null;
  before_count: number;
  after_count: number;
  raw_candidate_count: number;
  status: 'APPLIED' | 'SKIPPED';
  status_label: string;
}

export interface AutoRunResponse {
  ok: boolean;
  profile_id: string;
  timeframe?: TimeframeMode;
  query_ms: number;
  target_date: string;
  include_today: boolean;
  is_ensemble?: boolean;
  chain_id?: string | null;
  pool_mode?: EnsemblePoolMode | null;
  ensemble?: EnsembleExecutionMeta | null;
  min_samples: number;
  max_cap?: number | null;
  order_mode?: string;
  method_badge: string;
  target_row: RowSummary;
  predicted_dir: 'UP' | 'DOWN';
  tie_broken_by?: string | null;
  actual_dir: string;
  outcome: 'WIN' | 'LOSS' | 'PENDING' | 'UNKNOWN';
  up_count: number;
  down_count: number;
  final_count: number;
  win_rate_pct: number;
  avg_up: number;
  avg_down: number;
  avg_price_change: number;
  steps: AutoStepTrace[];
  final_rows: RowSummary[];
  kalshi_targets?: KalshiTargetsPayload;
  formula_consensus?: FormulaConsensusPayload | null;
}

export interface WeeklyDayItem {
  date: string;
  date_raw: string;
  week_start_date?: string;
  week_end_date?: string;
  trading_days_count?: number;
  days_badge?: string;
  day: string;
  day_persian?: string;
  weekday: string;
  price: number | null;
  open_price?: number | null;
  close_price?: number | null;
  base_price?: number | null;
  base_price_source?: KalshiBasePriceSource;
  price_change: number | null;
  actual_dir: string;
  predicted_dir: 'UP' | 'DOWN';
  tie_broken_by?: string | null;
  outcome: 'WIN' | 'LOSS' | 'PENDING';
  pnl_usd: number | null;
  final_count: number;
  up_count: number;
  down_count: number;
  confidence_pct: number;
  applied_steps: number;
  skipped_steps: number;
  applied_preview: string;
  geo_fig: string;
  bcd_phase: string;
  tp1_price?: number | null;
  tp1_pct?: number | null;
  tp1_delta?: number | null;
  tp1_hit?: boolean | null;
  tp2_price?: number | null;
  tp2_pct?: number | null;
  tp2_delta?: number | null;
  tp2_hit?: boolean | null;
  tp3_price?: number | null;
  tp3_pct?: number | null;
  tp3_delta?: number | null;
  tp3_hit?: boolean | null;
  adverse_price?: number | null;
  adverse_pct?: number | null;
}

export interface WeekBlock {
  week_number: number;
  week_monday: string;
  week_friday: string;
  total_days: number;
  settled_days: number;
  pending_days: number;
  dropped_days?: number;
  wins: number;
  losses: number;
  tp1_hits?: number;
  tp2_hits?: number;
  win_rate_pct: number | null;
  pnl_usd: number;
  days: WeeklyDayItem[];
}

export interface MonthlyBreakdownItem {
  month: string;
  days: number;
  wins: number;
  losses: number;
  net_wins: number;
  win_rate_pct: number;
  pnl_usd: number;
  tp1_hits?: number;
  tp2_hits?: number;
  tp1_hit_pct?: number;
  tp2_hit_pct?: number;
}

export interface WeeklyScheduleResponse {
  ok: boolean;
  profile_id: string;
  timeframe?: TimeframeMode;
  chain_name: string;
  query_ms: number;
  window: string;
  order_mode?: string;
  scaling_mode?: KalshiScalingMode;
  min_samples: number;
  coverage_pct: number;
  dropped_days?: number;
  start_date?: string;
  last_settled_date?: string;
  summary: {
    settled_days: number;
    settled_wins: number;
    settled_losses: number;
    net_wins?: number;
    dropped_days?: number;
    coverage_pct?: number;
    overall_win_rate_pct: number;
    up_signals?: {
      wins: number;
      losses: number;
      total: number;
      win_rate_pct: number;
    };
    down_signals?: {
      wins: number;
      losses: number;
      total: number;
      win_rate_pct: number;
    };
    total_pnl_usd: number;
    settled_weeks_count: number;
    weeks_80_plus: number;
    weeks_90_plus?: number;
    pending_days: number;
    pending_up: number;
    pending_down: number;
    tp1_hits?: number;
    tp2_hits?: number;
    tp3_hits?: number;
    overall_tp1_hit_pct?: number;
    overall_tp2_hit_pct?: number;
    overall_tp3_hit_pct?: number;
    win_day_tp1_hits?: number;
    win_day_tp2_hits?: number;
    win_day_tp3_hits?: number;
    win_day_tp1_hit_pct?: number;
    win_day_tp2_hit_pct?: number;
    win_day_tp3_hit_pct?: number;
    target_hit_rates?: TargetHitRatesSummary;
  };
  monthly_breakdown?: MonthlyBreakdownItem[];
  weeks: WeekBlock[];
}

export interface PriorityChainSavePayload {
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
}

export interface PriorityChainSaveResponse {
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
}

export interface OptimizedChainCandidate {
  rank: number;
  timeframe?: TimeframeMode;
  order_mode?: 'priority' | 'largest_freq';
  min_samples?: number;
  min_rows?: number;
  steps_count: number;
  lead_col_key?: string;
  lead_col_name?: string;
  lead_excel_letter?: string;
  lead_family_key?: string;
  lead_family_label?: string;
  w1_key?: string;
  w2_key?: string;
  w3_key?: string;
  w4_key?: string;
  w1_label?: string;
  w2_label?: string;
  w3_label?: string;
  w4_label?: string;
  w1_win_rate?: number;
  w1_wins?: number;
  w1_days?: number;
  w1_pnl_usd?: number;
  w2_win_rate?: number;
  w2_wins?: number;
  w2_days?: number;
  w2_pnl_usd?: number;
  w3_win_rate?: number;
  w3_wins?: number;
  w3_days?: number;
  w3_pnl_usd?: number;
  w4_win_rate?: number;
  w4_wins?: number;
  w4_days?: number;
  w4_pnl_usd?: number;
  win_rate_3m_13w?: number;
  wins_3m_13w?: number;
  days_3m_13w?: number;
  win_rate_6m?: number;
  wins_6m?: number;
  days_6m?: number;
  pnl_6m_usd?: number;
  win_rate_1y?: number;
  wins_1y?: number;
  days_1y?: number;
  pnl_1y_usd?: number;
  win_rate_2y?: number | null;
  wins_2y?: number | null;
  days_2y?: number | null;
  pnl_2y_usd?: number | null;
  tp1_hit_pct?: number;
  tp1_hits?: number;
  tp1_hit_pct_6m?: number;
  win_day_tp1_hit_pct?: number;
  avg_confidence_pct?: number;
  avg_confidence_6m_pct?: number;
  short_window_label?: string;
  long_window_label?: string;
  win_rate_1m: number;
  wins_1m: number;
  days_1m: number;
  weeks_80_plus_1m?: number;
  weeks_90_plus_1m?: number;
  total_weeks_1m?: number;
  pnl_1m_usd?: number;
  win_rate_3m: number;
  wins_3m: number;
  days_3m: number;
  pnl_3m_usd?: number;
  coverage_pct: number;
  chain_title: string;
  steps: ChainStep[];
}

export interface OptimizerResponse {
  ok: boolean;
  profile_id: string;
  timeframe?: TimeframeMode;
  target_window?: string;
  window_keys?: string[];
  window_labels?: string[];
  query_ms: number;
  evaluated_candidates: number;
  min_samples: number;
  min_rows?: number;
  max_steps: number;
  require_day_first: boolean;
  short_window_label?: string;
  long_window_label?: string;
  chains: OptimizedChainCandidate[];
}

// ---- Level 2: Official Kalshi Trade API v2 Live Board, Account, Portfolio & Execution Types ----
export type KalshiExecutionMode = 'dry_run' | 'live';
export type KalshiBoardTab = 'live_board' | 'simulator';

export interface KalshiStatusResponse {
  ok?: boolean;
  connected: boolean;
  public_board_enabled: boolean;
  env: 'prod' | 'demo';
  base_url: string;
  fallback_base_url: string | null;
  key_type: 'Ed25519' | 'RSA-PSS' | 'none' | 'invalid' | string;
  masked_key_id: string | null;
  credential_source: 'volume_file' | 'env' | 'none' | string;
  key_error: string | null;
  dry_run: boolean;
  paper_bankroll_usd: number;
  paper_available_usd: number;
  max_order_usd: number;
  max_daily_exposure_usd: number;
}

export interface KalshiBalanceSummary {
  balance_dollars: number;
  portfolio_value_dollars: number;
  total_equity_dollars: number;
  updated_ts?: number | string | null;
}

export interface KalshiConfigSaveResponse {
  ok: boolean;
  status: KalshiStatusResponse;
  connection_verified: boolean;
  balance: KalshiBalanceSummary | null;
  message: string;
}

export interface KalshiLivePosition {
  ticker: string;
  side: 'YES' | 'NO';
  contracts: number;
  position_fp: number;
  market_exposure_dollars: number;
  realized_pnl_dollars: number;
  fees_paid_dollars: number;
  is_gold: boolean;
  last_updated_ts?: string | null;
}

export interface KalshiRestingOrder {
  order_id: string;
  client_order_id: string;
  ticker: string;
  side: 'YES' | 'NO' | string;
  action: 'buy' | 'sell' | string;
  book_side: string;
  price_cents: number | null;
  yes_price_cents: number | null;
  no_price_cents: number | null;
  remaining_count: number;
  fill_count: number;
  initial_count: number;
  status: string;
  created_time?: string | null;
}

export interface KalshiPaperSummary {
  starting_bankroll_usd: number;
  available_cash_usd: number;
  open_exposure_usd: number;
  realized_pnl_usd: number;
  total_equity_usd: number;
  open_trades_count: number;
  settled_trades_count: number;
}

export interface KalshiPaperTrade {
  order_id: string;
  client_order_id: string;
  mode: 'dry_run';
  ticker: string;
  side: 'YES' | 'NO';
  action: 'buy' | 'sell';
  count: number;
  requested_price_cents: number;
  price_cents: number;
  fee_dollars: number;
  total_cost_usd: number;
  max_payout_usd: number;
  auto_tp_cents: number | null;
  time_in_force: string;
  status: 'open' | 'resting' | 'settled' | 'canceled' | string;
  outcome: 'WIN' | 'LOSS' | 'PENDING' | string;
  payout_usd: number | null;
  pnl_usd: number | null;
  settled_source?: string | null;
  target_date?: string | null;
  predicted_dir?: string | null;
  strike_type?: string | null;
  floor_strike?: number | null;
  cap_strike?: number | null;
  fair_cents?: number | null;
  net_edge_cents?: number | null;
  total_twins?: number | null;
  win_twins?: number | null;
  barbell_leg?: string | null;
  created_at: string;
}

export interface KalshiPortfolioResponse {
  ok: boolean;
  connected: boolean;
  env: 'prod' | 'demo';
  live_error: string | null;
  balance: KalshiBalanceSummary | null;
  positions: KalshiLivePosition[];
  gold_positions_count: number;
  resting_orders: KalshiRestingOrder[];
  paper_summary: KalshiPaperSummary;
  paper_trades: KalshiPaperTrade[];
}

export interface KalshiFeeEdgeMetrics {
  valid_price: boolean;
  price_cents: number | null;
  price_dollars: number | null;
  fee_dollars: number;
  maker_fee_dollars: number;
  active_fee_dollars?: number;
  fee_per_contract_cents: number;
  effective_cost: number | null;
  gross_edge_cents: number | null;
  net_edge_cents: number | null;
  ev_per_dollar?: number | null;
  ev_per_dollar_pct?: number | null;
  full_kelly: number;
  quarter_kelly: number;
  quarter_kelly_pct: number;
  raw_quarter_kelly?: number;
  raw_quarter_kelly_pct?: number;
  adjusted_quarter_kelly?: number;
  adjusted_quarter_kelly_pct?: number;
  sizing_multiplier?: number;
  is_positive_net_edge: boolean;
  raw_recommended_contracts?: number;
  raw_recommended_cost_usd?: number;
  recommended_contracts: number;
  recommended_cost_usd: number;
  unit_fee_dollars?: number;
  unit_net_edge_cents?: number | null;
}

export interface KalshiLiveMarketRow {
  ticker: string;
  event_ticker: string;
  series_ticker: string;
  title: string;
  subtitle: string;
  yes_sub_title: string;
  no_sub_title: string;
  status: string;
  is_tradable: boolean;
  is_directional_threshold?: boolean;
  result: string;
  expiration_value: string;
  strike_type: string;
  floor_strike: number | null;
  cap_strike: number | null;
  sort_strike: number;
  strike_display: string;
  settlement_date: string | null;
  settlement_time_et: string | null;
  close_time: string | null;
  yes_bid_cents: number | null;
  yes_ask_cents: number | null;
  yes_mid_cents: number | null;
  no_bid_cents: number | null;
  no_ask_cents: number | null;
  last_price_cents: number | null;
  volume: number;
  volume_24h: number;
  open_interest: number;
  kalshi_url: string;
  total_twins: number;
  yes_win_count: number;
  no_win_count: number;
  fair_yes_prob: number;
  fair_no_prob: number;
  fair_yes_cents: number;
  fair_no_cents: number;
  fair_value_cents?: number;
  net_edge_cents?: number | null;
  ev_per_dollar?: number | null;
  ev_per_dollar_pct?: number | null;
  raw_quarter_kelly_pct?: number;
  adjusted_quarter_kelly_pct?: number;
  raw_recommended_contracts?: number;
  recommended_contracts?: number;
  sizing_multiplier?: number;
  yes_metrics: KalshiFeeEdgeMetrics;
  no_metrics: KalshiFeeEdgeMetrics;
  signal_side: 'YES' | 'NO';
  signal_metrics: KalshiFeeEdgeMetrics;
  tags: string[];
}

export interface KalshiEventSummary {
  event_ticker: string;
  series_ticker: string;
  title: string;
  sub_title?: string;
  settlement_date: string | null;
  settlement_time_et: string | null;
  is_open?: boolean;
  status?: string;
  matched_target_date?: boolean;
  markets_count?: number;
  kalshi_url?: string;
  requires_weekly_mode?: boolean;
  hours_to_settlement?: number | null;
}

export interface KalshiBarbellLeg {
  role: 'atm_50' | 'pullback_limit' | 'safe_anchor' | 'accelerator' | 'convex_runner' | 'sniper' | string;
  role_label: string;
  bucket_label?: string;
  order_execution_type?: string | null;
  order_status?: string | null;
  order_status_label?: string | null;
  cancel_after_et?: string | null;
  hold_to_settlement?: boolean;
  selection_mode?: string | null;
  target_limit_cents?: number | null;
  base_weight_pct?: number;
  weight_pct: number;
  raw_weight_pct?: number;
  ticker: string;
  event_ticker: string;
  strike_type?: string;
  strike_display: string;
  floor_strike: number | null;
  cap_strike: number | null;
  side: 'YES' | 'NO';
  price_cents: number;
  bid_cents?: number | null;
  current_ask_cents?: number | null;
  spread_cents?: number | null;
  fair_cents: number;
  auto_tp_cents: number | null;
  tp_sell_contracts?: number;
  freeroll_sell_count?: number;
  runner_contracts?: number;
  exit_strategy?: string;
  raw_contracts?: number;
  requested_contracts?: number;
  canceled_contracts?: number;
  contracts: number;
  fee_dollars: number;
  total_cost_usd: number;
  committed_cost_usd?: number;
  max_payout_usd: number;
  max_profit_usd: number;
  net_edge_cents: number | null;
  ev_per_dollar?: number | null;
  ev_per_dollar_pct?: number | null;
  raw_quarter_kelly_pct?: number;
  adjusted_quarter_kelly_pct?: number;
  quarter_kelly_pct: number;
  win_twins: number;
  total_twins: number;
}

export interface KalshiBarbellRecommendation {
  available: boolean;
  strategy_id?: string;
  strategy_badge_fa?: string;
  side: 'YES' | 'NO';
  reason: string | null;
  w1?: number;
  w2?: number;
  signal_win_prob_q?: number;
  unit_cost_c2?: number;
  limit_2_cents?: number | null;
  cancel_after_et?: string | null;
  anchor_weight_pct?: number;
  accelerator_weight_pct?: number;
  runner_weight_pct?: number;
  sniper_weight_pct?: number;
  split_label?: string;
  sizing_multiplier?: number;
  raw_budget_usd?: number;
  recommended_budget_usd?: number;
  anchor_budget_usd?: number;
  sniper_budget_usd?: number;
  anchor_contracts?: number;
  sniper_contracts?: number;
  legs_count?: number;
  total_contracts?: number;
  consensus_sizing?: ConsensusSizingMeta | null;
  legs?: KalshiBarbellLeg[];
  anchor_leg?: KalshiBarbellLeg | null;
  accelerator_leg?: KalshiBarbellLeg | null;
  runner_leg?: KalshiBarbellLeg | null;
  safe_anchor: KalshiBarbellLeg | null;
  sniper_leg: KalshiBarbellLeg | null;
  immediate_cost_usd?: number;
  resting_committed_cost_usd?: number;
  total_cost_usd: number;
  total_fee_usd: number;
  total_max_payout_usd: number;
  total_max_profit_usd?: number;
}

export interface KalshiLiveMarketsResponse {
  ok: boolean;
  profile_id: string;
  timeframe?: TimeframeMode;
  target_date: string;
  daily_series: string;
  weekly_series: string;
  market_board_status:
    | 'open_matched'
    | 'open_selected'
    | 'settled_matched'
    | 'settled_selected'
    | 'unlisted_pending'
    | 'horizon_mismatch_use_weekly'
    | 'offline'
    | string;
  market_board_message: string;
  suggest_switch_timeframe?: TimeframeMode | null;
  blocked_weekly_event?: KalshiEventSummary | null;
  board_error: string | null;
  active_event: KalshiEventSummary | null;
  open_events: KalshiEventSummary[];
  implied_spot_price: number | null;
  implied_spot_event: string | null;
  reanchored_to_implied_spot?: boolean;
  predicted_dir: 'UP' | 'DOWN';
  recommended_side: 'YES' | 'NO';
  scaling_mode: KalshiScalingMode;
  base_price: number;
  base_price_source?: KalshiBasePriceSource;
  updated_kalshi_targets?: KalshiTargetsPayload | null;
  total_twins: number;
  up_twins: number;
  down_twins: number;
  consensus_sizing_enabled?: boolean;
  consensus_sizing?: ConsensusSizingMeta;
  sizing_context: {
    mode: KalshiExecutionMode;
    bankroll_usd: number;
    max_order_usd: number;
    effective_max_order_usd?: number;
    sizing_multiplier?: number;
    barbell_split_label?: string;
    max_daily_exposure_usd: number;
    today_exposure_usd: number;
    remaining_daily_exposure_usd: number;
  };
  markets: KalshiLiveMarketRow[];
  barbell_recommendation: KalshiBarbellRecommendation;
  fetched_at: string;
}

export interface KalshiOrderbookLevel {
  price_cents: number;
  count: number;
}

export interface KalshiOrderbookResponse {
  ok: boolean;
  ticker: string;
  best_yes_bid_cents: number | null;
  best_yes_ask_cents: number | null;
  best_no_bid_cents: number | null;
  best_no_ask_cents: number | null;
  yes_bids: KalshiOrderbookLevel[];
  yes_asks: KalshiOrderbookLevel[];
  no_bids: KalshiOrderbookLevel[];
  no_asks: KalshiOrderbookLevel[];
  total_yes_bid_depth: number;
  total_no_bid_depth: number;
}

// ---- Autonomous Background AutoPilot & Tab 5 Daily Position Reports Types ----
export type AutoPilotExecutionMode = 'DRY_RUN' | 'LIVE';
export type AutoPilotMinConsensus = 'ANY' | 'CAUTIOUS' | 'STRONG' | 'FULL';

export interface PriceSyncStatus {
  enabled: boolean;
  ticker: string;
  session_rule: string;
  schedule_slots_et: string[];
  settled_cutoff_date: string;
  up_to_date: boolean;
  needs_sync: boolean;
  settled_rows: number;
  pending_rows: number;
  last_settled_date: string | null;
  last_settled_close: number | null;
  first_pending_date: string | null;
  weekly_settled_rows: number;
  last_settled_week: string | null;
  first_pending_week: string | null;
  last_sync_utc: string | null;
  last_sync_et: string | null;
  last_success_utc: string | null;
  last_success_et: string | null;
  last_trigger: string | null;
  last_newly_settled_dates: string[];
  last_pruned_holiday_dates: string[];
  last_error: string | null;
}

export interface PriceSyncResponse {
  ok: boolean;
  updated: boolean;
  newly_settled_count: number;
  newly_settled_dates: string[];
  newly_settled_rows: Array<{
    date: string;
    open_price: number;
    close_price: number;
    price_change: number;
    return_pct: number;
    actual_dir: string;
  }>;
  pruned_holiday_dates: string[];
  settled_cutoff_date: string;
  message: string;
  price_sync: PriceSyncStatus;
  profile_id?: string;
  audit?: DatasetAudit | null;
  profile?: DatasetProfile;
}

export interface AutoPilotConfig {
  enabled: boolean;
  execution_mode: AutoPilotExecutionMode;
  daily_enabled: boolean;
  weekly_enabled: boolean;
  daily_chain_id: string;
  weekly_chain_id: string;
  entry_window_start_et: string;
  entry_window_cutoff_et: string;
  poll_interval_sec: number;
  min_consensus_level: AutoPilotMinConsensus;
  min_net_edge_cents: number;
  min_ev_per_dollar?: number;
  min_ask_cents?: number;
  max_ask_cents?: number;
  max_spread_cents?: number;
  max_budget_usd: number;
  weekly_max_budget_usd?: number;
  consensus_sizing_enabled: boolean;
  maker_first_enabled?: boolean;
  auto_tp_enabled: boolean;
  runner_tp_cents?: number | null;
  auto_sync_sheets: boolean;
  auto_price_sync_enabled?: boolean;
  anchor_two_tranche_enabled?: boolean;
  tranche1_weight?: number;
  anti_chase_max_atr?: number;
  gift_boost_atr?: number;
  phase2_anchor_migrated?: boolean;
  dual_pullback_v1_migrated?: boolean;
  weekly_100_autopilot_migrated?: boolean;
}

export interface AutoPilotPhase2Telemetry {
  enabled: boolean;
  strategy_id?: string;
  target_date: string;
  event_ticker?: string | null;
  anchor_price_p0: number | null;
  anchor_ticker?: string | null;
  anchor_strike_val?: number | null;
  anchor_source?: string | null;
  spot_price_now?: number | null;
  p0_implied_cents?: number | null;
  live_implied_move_usd?: number | null;
  volatility_source?: 'KALSHI_LIVE_LADDER' | 'PARQUET_ATR_FALLBACK' | string | null;
  liquid_strikes_count?: number;
  atr_14d: number;
  favorable_move_atr: number | null;
  predicted_dir?: 'UP' | 'DOWN' | string | null;
  tranche_stage: 'NO_POSITION' | 'TRANCHE_1_OPEN' | 'CYCLE_COMPLETE' | string;
  tranche1_weight: number;
  tranche2_weight: number;
  tranche1_label: string;
  tranche1_status: string;
  tranche1_cost_usd: number;
  tranche2_label: string;
  tranche2_status: string;
  tranche2_cost_usd: number;
  leg1_status_label?: string | null;
  leg2_order_status?: string | null;
  leg2_status_label?: string | null;
  leg2_committed_cost_usd?: number;
  cancel_after_et?: string;
  anti_chase_active: boolean;
  anti_chase_max_atr: number;
  anti_chase_pullback_atr: number;
  gift_boost_atr: number;
  p0_anti_chase_lock_cents?: number;
  p0_anti_chase_unlock_cents?: number;
  p0_gift_boost_min_cents?: number;
  p0_gift_boost_max_cents?: number;
  updated_at_et?: string | null;
}

export interface AutoPilotEventLog {
  timestamp_utc: string;
  timestamp_et: string;
  level: 'INFO' | 'WARN' | 'ERROR' | 'SUCCESS' | string;
  timeframe?: string | null;
  target_date?: string | null;
  event_ticker?: string | null;
  message: string;
}

export interface AutoPilotStatusResponse {
  ok: boolean;
  strategy_id?: string;
  strategy_badge_fa?: string;
  config: AutoPilotConfig;
  price_sync?: PriceSyncStatus | null;
  phase2_telemetry?: AutoPilotPhase2Telemetry | null;
  scheduler_running: boolean;
  kalshi_connected: boolean;
  now_utc: string;
  now_et: string;
  now_et_hm: string;
  today_et_date: string;
  in_entry_window: boolean;
  last_check_utc: string | null;
  last_check_et: string | null;
  today_cycle_state:
    | 'DISABLED'
    | 'POSITION_ENTERED'
    | 'TRANCHE_1_OPEN'
    | 'WAITING_FOR_EDGE'
    | 'WAITING_PULLBACK_ANTI_CHASE'
    | 'SKIPPED_BY_GATE'
    | 'SCANNING_WINDOW'
    | 'WAITING_FOR_WINDOW'
    | string;
  today_cycle_label_fa: string;
  open_positions_count: number;
  total_reports_count: number;
  last_cycle_summary: Record<string, unknown> | null;
  recent_events: AutoPilotEventLog[];
}

export type DailyReportStatus =
  | 'OPEN'
  | 'FREEROLL_RUNNER'
  | 'TP_HIT'
  | 'SETTLED_WIN'
  | 'SETTLED_LOSS'
  | 'WAITING_FOR_WINDOW'
  | 'WAITING_FOR_EDGE'
  | 'WAITING_PULLBACK_ANTI_CHASE'
  | 'MARKET_DATA_UNAVAILABLE'
  | 'SKIPPED_LOW_CONSENSUS'
  | 'SKIPPED_NO_EDGE'
  | 'SKIPPED_ANTI_CHASE'
  | 'T2_SKIPPED_ANTI_CHASE';

export interface DailyReportTargetLevel {
  price: number;
  delta: number;
  pct: number;
  ref_date?: string | null;
  adverse_count?: number;
  is_pure_fallback?: boolean;
}

export interface DailyReportMemberVote {
  chain_id: string;
  short_label: string;
  name: string;
  predicted_dir: 'UP' | 'DOWN' | string;
  confidence_pct: number;
  up_count: number;
  down_count: number;
  final_count: number;
  is_aligned: boolean;
  pool_status: string;
}

export interface DailyReportBestCandidate {
  ticker: string;
  strike_display: string;
  side: 'YES' | 'NO';
  ask_cents: number | null;
  fair_cents: number;
  net_edge_cents: number;
  ev_per_dollar?: number;
  ev_per_dollar_pct?: number;
  win_twins: number;
  total_twins: number;
}

export interface DailyReportLeg {
  role: string;
  role_label: string;
  bucket_label?: string | null;
  order_execution_type?: string | null;
  order_status?: string | null;
  order_status_label?: string | null;
  cancel_after_et?: string | null;
  hold_to_settlement?: boolean;
  base_weight_pct?: number;
  weight_pct: number;
  order_id: string;
  maker_order_id?: string | null;
  taker_order_id?: string | null;
  auto_tp_order_id?: string | null;
  ticker: string;
  strike_display: string;
  strike_type: string;
  floor_strike: number | null;
  cap_strike: number | null;
  side: 'YES' | 'NO';
  raw_contracts: number;
  requested_contracts?: number;
  canceled_contracts?: number;
  contracts: number;
  filled_contracts?: number;
  maker_filled_contracts?: number;
  taker_filled_contracts?: number;
  remaining_contracts?: number;
  bid_cents?: number | null;
  current_ask_cents?: number | null;
  target_limit_cents?: number | null;
  entry_price_cents: number;
  fair_cents: number;
  win_twins: number;
  total_twins: number;
  net_edge_cents: number;
  ev_per_dollar?: number | null;
  ev_per_dollar_pct?: number | null;
  raw_quarter_kelly_pct: number;
  adjusted_quarter_kelly_pct: number;
  fee_dollars: number;
  total_cost_usd: number;
  committed_cost_usd?: number;
  max_payout_usd: number;
  auto_tp_cents: number | null;
  tp_sell_contracts?: number | null;
  freeroll_sell_count?: number | null;
  runner_contracts?: number | null;
  exit_strategy?: string | null;
  freeroll_tp_filled?: boolean;
  freeroll_tp_payout_usd?: number | null;
  current_bid_cents: number | null;
  exit_price_cents: number | null;
  exit_fee_usd: number;
  payout_usd: number | null;
  unrealized_pnl_usd: number;
  realized_pnl_usd: number | null;
  leg_status: 'OPEN' | 'RESTING' | 'FREEROLL_RUNNER' | 'TP_HIT' | 'SETTLED_WIN' | 'SETTLED_LOSS' | 'CANCELED' | string;
  settlement_gold_price: number | null;
  exited_at: string | null;
}

export interface DailyPositionReport {
  report_id: string;
  idempotency_key: string;
  parent_report_id?: string | null;
  linked_t2_report_id?: string | null;
  tranche_number?: number;
  tranche_code?: 'DUAL_V1' | 'T1' | 'T2' | 'T1_FULL' | string;
  tranche_label?: string | null;
  tranche_stage?: 'NO_POSITION' | 'TRANCHE_1_OPEN' | 'CYCLE_COMPLETE' | string | null;
  t2_status?: string | null;
  anchor_price_p0?: number | null;
  anchor_ticker?: string | null;
  anchor_strike_val?: number | null;
  anchor_source?: string | null;
  p0_implied_cents?: number | null;
  live_implied_move_usd?: number | null;
  volatility_source?: 'KALSHI_LIVE_LADDER' | 'PARQUET_ATR_FALLBACK' | string | null;
  liquid_strikes_count?: number | null;
  atr_14d?: number | null;
  spot_price_at_eval?: number | null;
  favorable_move_atr?: number | null;
  anti_chase_triggered?: boolean;
  gift_boost_triggered?: boolean;
  shock_guard_active?: boolean;
  strategy_id?: string;
  strategy_badge_fa?: string;
  is_locked_final: boolean;
  created_at_utc: string;
  created_at_et: string;
  updated_at_utc: string;
  updated_at_et: string;
  closed_at_utc: string | null;
  closed_at_et: string | null;
  source: 'AUTOPILOT' | 'MANUAL' | string;
  trigger_source?: string;
  execution_mode: AutoPilotExecutionMode;
  profile_id: string;
  timeframe: TimeframeMode;
  target_date: string;
  event_ticker: string;
  series_ticker: string;
  configured_chain_id: string;
  auto_top1_meta?: {
    selected_chain_id: string;
    selected_name?: string;
    composite_score?: number;
    w3_win_rate?: number;
    tp1_hit_pct?: number;
  } | null;
  chain_id: string;
  chain_name: string;
  is_ensemble: boolean;
  predicted_dir: 'UP' | 'DOWN';
  recommended_side: 'YES' | 'NO';
  unique_twins_count: number;
  up_twins: number;
  down_twins: number;
  confidence_pct: number;
  base_price: number;
  base_price_source: string;
  implied_spot_price: number | null;
  tp1: DailyReportTargetLevel | null;
  tp2: DailyReportTargetLevel | null;
  tp3: DailyReportTargetLevel | null;
  adverse_bound: DailyReportTargetLevel | null;
  consensus_sizing: ConsensusSizingMeta;
  member_votes: DailyReportMemberVote[];
  best_candidate_snapshot: DailyReportBestCandidate | null;
  legs: DailyReportLeg[];
  total_contracts: number;
  resting_contracts?: number;
  committed_resting_cost_usd?: number;
  total_cost_usd: number;
  total_fee_usd: number;
  open_exposure_usd: number;
  unrealized_pnl_usd: number;
  realized_pnl_usd: number | null;
  net_pnl_usd: number;
  roi_pct: number | null;
  status: DailyReportStatus | string;
  status_label_fa: string;
  exit_reason_fa: string;
  settlement_gold_price: number | null;
  decision_log: string[];
}

export interface DailyReportsKpiSummary {
  total_reports: number;
  executed_positions_count: number;
  open_count: number;
  waiting_count: number;
  tp_hit_count: number;
  settled_count: number;
  settled_win_count: number;
  settled_loss_count: number;
  skipped_count: number;
  closed_count: number;
  win_count: number;
  loss_count: number;
  win_rate_pct: number;
  total_fees_usd: number;
  total_invested_usd: number;
  open_exposure_usd: number;
  unrealized_pnl_usd: number;
  realized_pnl_usd: number;
  net_total_pnl_usd: number;
}

export interface DailyReportsResponse {
  ok: boolean;
  strategy_id?: string;
  strategy_badge_fa?: string;
  total_matching: number;
  kpi_summary: DailyReportsKpiSummary;
  reports: DailyPositionReport[];
}


