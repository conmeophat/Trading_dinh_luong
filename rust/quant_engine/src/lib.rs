use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::str::FromStr;

mod probability;
mod reinforcement;

const ZERO: Decimal = Decimal::ZERO;
const ONE: Decimal = Decimal::ONE;
const HUNDRED: Decimal = Decimal::from_parts(100, 0, 0, false, 0);
const ROUNDING_BUFFER_PCT: &str = "0.00000001";

#[derive(Debug, Clone, Deserialize)]
struct Candle {
    timestamp: String,
    open: String,
    high: String,
    low: String,
    close: String,
    #[serde(default)]
    volume: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(default)]
struct EngineConfig {
    initial_cash: String,
    fee_rate: String,
    risk_per_trade: String,
    max_allocation: String,
    atr_sizing_multiple: String,
    min_net_profit_pct: String,
    daily_return_target_pct: String,
    daily_return_target_step_pct: String,
    weekly_return_target_pct: String,
    assumed_additional_latency_ms: u64,
}

impl Default for EngineConfig {
    fn default() -> Self {
        Self {
            initial_cash: "1000".to_string(),
            fee_rate: "0.001".to_string(),
            risk_per_trade: "0.005".to_string(),
            max_allocation: "0.25".to_string(),
            atr_sizing_multiple: "2.0".to_string(),
            min_net_profit_pct: "1.5".to_string(),
            daily_return_target_pct: "1.5".to_string(),
            daily_return_target_step_pct: "0.5".to_string(),
            weekly_return_target_pct: "20".to_string(),
            assumed_additional_latency_ms: 0,
        }
    }
}

#[derive(Debug, Clone, Serialize)]
struct SignalOutput {
    action: String,
    reason: String,
    close: f64,
    rsi: Option<f64>,
    atr: Option<f64>,
    quant_model: QuantModelOutput,
}

#[derive(Debug, Clone, Serialize)]
struct TradeOutput {
    entry_price: f64,
    exit_price: f64,
    quantity: f64,
    entry_fee: f64,
    exit_fee: f64,
    pnl_after_fees: f64,
    net_return_pct: f64,
    exit_reason: String,
    entry_time: String,
    exit_time: String,
}

#[derive(Debug, Clone, Serialize)]
struct OpenPositionOutput {
    status: String,
    entry_price: f64,
    last_close: f64,
    quantity: f64,
    entry_cost_including_fee: f64,
    unrealized_pnl_after_estimated_exit_fee: f64,
    unrealized_net_return_pct: f64,
    minimum_net_profit_to_sell_pct: f64,
    minimum_exit_price_after_fees: f64,
    /// Initial ATR-based protective stop used by the historical simulator.
    stop_price: f64,
    held_days: Option<f64>,
}

#[derive(Debug, Clone, Serialize)]
struct BacktestOutput {
    initial_cash: f64,
    final_equity: f64,
    return_pct: f64,
    closed_trades: usize,
    win_rate_pct: f64,
    total_fees: f64,
    trades: Vec<TradeOutput>,
    open_position: Option<OpenPositionOutput>,
    unrealized_pnl: f64,
    blocked_loss_sell_count: usize,
    blocked_below_target_sell_count: usize,
    /// Number of protective ATR stops executed, including loss-making exits.
    risk_exit_count: usize,
    min_net_profit_pct: f64,
    daily_return_target_pct: f64,
    daily_observation_days: usize,
    daily_target_days_met: usize,
    daily_target_hit_rate_pct: f64,
    mean_daily_return_pct: Option<f64>,
    best_daily_return_pct: Option<f64>,
    worst_daily_return_pct: Option<f64>,
    daily_volatility_pct: Option<f64>,
    annualized_sharpe_ratio: Option<f64>,
    annualized_sortino_ratio: Option<f64>,
    max_drawdown_pct: f64,
    daily_return_target_step_pct: f64,
    weekly_return_target_pct: f64,
    weekly_observation_weeks: usize,
    weekly_target_weeks_met: usize,
    weekly_target_hit_rate_pct: f64,
    best_weekly_return_pct: Option<f64>,
    worst_weekly_return_pct: Option<f64>,
    daily_performance: Vec<DailyPerformanceOutput>,
    weekly_performance: Vec<WeeklyPerformanceOutput>,
    assumed_additional_latency_ms: u64,
    report_timezone: String,
}

#[derive(Debug, Clone, Serialize)]
struct DailyPerformanceOutput {
    local_date: String,
    weekday_index_monday_zero: usize,
    daily_target_pct: f64,
    realized_return_pct: f64,
    target_met: bool,
    weekly_return_to_date_pct: f64,
}

#[derive(Debug, Clone, Serialize)]
struct WeeklyPerformanceOutput {
    week_start_local_date: String,
    first_observed_date: String,
    observed_days: usize,
    complete_week: bool,
    weekly_return_pct: f64,
    weekly_target_pct: f64,
    target_met: bool,
}

#[derive(Debug, Clone, Serialize)]
struct EngineOutput {
    engine: String,
    engine_version: String,
    signal: SignalOutput,
    backtest: BacktestOutput,
}

#[derive(Debug, Clone)]
struct Position {
    quantity: Decimal,
    entry_price: Decimal,
    entry_fee: Decimal,
    entry_cost: Decimal,
    stop_price: Decimal,
    entry_timestamp: String,
}

#[derive(Debug, Clone)]
struct Indicators {
    ema_fast: Vec<Option<f64>>,
    ema_slow: Vec<Option<f64>>,
    rsi: Vec<Option<f64>>,
    atr: Vec<Option<f64>>,
}

fn dec(value: &str, field: &str) -> Result<Decimal, String> {
    Decimal::from_str(value.trim())
        .map_err(|_| format!("Invalid decimal in {field}: {value}"))
}

fn dec_from_f64(value: f64, field: &str) -> Result<Decimal, String> {
    if !value.is_finite() {
        return Err(format!("Non-finite number in {field}"));
    }
    dec(&value.to_string(), field)
}

fn f64_from_dec(value: Decimal) -> f64 {
    value.to_string().parse::<f64>().unwrap_or(0.0)
}

fn validate_config(config: &EngineConfig) -> Result<(), String> {
    let initial_cash = dec(&config.initial_cash, "initial_cash")?;
    let fee_rate = dec(&config.fee_rate, "fee_rate")?;
    let risk = dec(&config.risk_per_trade, "risk_per_trade")?;
    let allocation = dec(&config.max_allocation, "max_allocation")?;
    let atr_mult = dec(&config.atr_sizing_multiple, "atr_sizing_multiple")?;
    let profit = dec(&config.min_net_profit_pct, "min_net_profit_pct")?;
    let daily = dec(&config.daily_return_target_pct, "daily_return_target_pct")?;
    let daily_step = dec(&config.daily_return_target_step_pct, "daily_return_target_step_pct")?;
    let weekly_target = dec(&config.weekly_return_target_pct, "weekly_return_target_pct")?;

    if initial_cash <= ZERO {
        return Err("initial_cash must be positive".to_string());
    }
    if fee_rate < ZERO || fee_rate >= ONE {
        return Err("fee_rate must be in [0, 1)".to_string());
    }
    if risk <= ZERO || risk > dec("0.02", "risk ceiling")? {
        return Err("risk_per_trade must be in (0, 0.02]".to_string());
    }
    if allocation <= ZERO || allocation > ONE {
        return Err("max_allocation must be in (0, 1]".to_string());
    }
    if atr_mult <= ZERO {
        return Err("atr_sizing_multiple must be positive".to_string());
    }
    if profit < dec("1.5", "minimum profit")? {
        return Err("min_net_profit_pct cannot be below 1.5".to_string());
    }
    if daily < dec("1.5", "daily target")? {
        return Err("daily_return_target_pct cannot be below 1.5".to_string());
    }
    if daily_step < ZERO || daily_step > dec("10", "daily target step ceiling")? {
        return Err("daily_return_target_step_pct must be in [0, 10]".to_string());
    }
    if weekly_target <= ZERO || weekly_target > dec("100", "weekly target ceiling")? {
        return Err("weekly_return_target_pct must be in (0, 100]".to_string());
    }
    if config.assumed_additional_latency_ms > 60_000 {
        return Err("assumed_additional_latency_ms cannot exceed 60000".to_string());
    }
    Ok(())
}

fn parse_candles(candles: &[Candle]) -> Result<(Vec<f64>, Vec<f64>, Vec<f64>, Vec<f64>), String> {
    if candles.is_empty() {
        return Err("No candles supplied".to_string());
    }
    let mut opens = Vec::with_capacity(candles.len());
    let mut highs = Vec::with_capacity(candles.len());
    let mut lows = Vec::with_capacity(candles.len());
    let mut closes = Vec::with_capacity(candles.len());

    for (i, candle) in candles.iter().enumerate() {
        let open = dec(&candle.open, "open")?;
        let high = dec(&candle.high, "high")?;
        let low = dec(&candle.low, "low")?;
        let close = dec(&candle.close, "close")?;
        if open <= ZERO || close <= ZERO || high < low || high < open || high < close || low > open || low > close {
            return Err(format!("Invalid OHLC candle at index {i}"));
        }
        opens.push(f64_from_dec(open));
        highs.push(f64_from_dec(high));
        lows.push(f64_from_dec(low));
        closes.push(f64_from_dec(close));
        if let Some(volume) = &candle.volume {
            if !volume.is_empty() {
                let parsed = dec(volume, "volume")?;
                if parsed < ZERO {
                    return Err(format!("Negative volume at index {i}"));
                }
            }
        }
    }
    Ok((opens, highs, lows, closes))
}

fn ema(values: &[f64], period: usize) -> Vec<Option<f64>> {
    let alpha = 2.0 / (period as f64 + 1.0);
    let mut output = vec![None; values.len()];
    let mut previous: Option<f64> = None;
    let mut valid_count = 0usize;

    for (index, value) in values.iter().enumerate() {
        if !value.is_finite() {
            continue;
        }
        valid_count += 1;
        let current = match previous {
            Some(prev) => alpha * *value + (1.0 - alpha) * prev,
            None => *value,
        };
        previous = Some(current);
        if valid_count >= period {
            output[index] = Some(current);
        }
    }
    output
}

fn wilder_ewm(values: &[Option<f64>], period: usize) -> Vec<Option<f64>> {
    let alpha = 1.0 / period as f64;
    let mut output = vec![None; values.len()];
    let mut previous: Option<f64> = None;
    let mut valid_count = 0usize;

    for (index, value) in values.iter().enumerate() {
        let Some(value) = value else { continue };
        if !value.is_finite() {
            continue;
        }
        valid_count += 1;
        let current = match previous {
            Some(prev) => alpha * *value + (1.0 - alpha) * prev,
            None => *value,
        };
        previous = Some(current);
        if valid_count >= period {
            output[index] = Some(current);
        }
    }
    output
}

fn calculate_indicators(highs: &[f64], lows: &[f64], closes: &[f64]) -> Indicators {
    let ema_fast = ema(closes, 20);
    let ema_slow = ema(closes, 50);

    let mut gains = vec![None; closes.len()];
    let mut losses = vec![None; closes.len()];
    for i in 1..closes.len() {
        let delta = closes[i] - closes[i - 1];
        gains[i] = Some(delta.max(0.0));
        losses[i] = Some((-delta).max(0.0));
    }
    let avg_gain = wilder_ewm(&gains, 14);
    let avg_loss = wilder_ewm(&losses, 14);
    let mut rsi = vec![None; closes.len()];
    for i in 0..closes.len() {
        if let (Some(gain), Some(loss)) = (avg_gain[i], avg_loss[i]) {
            let value = if loss == 0.0 && gain > 0.0 {
                100.0
            } else if gain == 0.0 && loss > 0.0 {
                0.0
            } else if loss == 0.0 && gain == 0.0 {
                50.0
            } else {
                let rs = gain / loss;
                100.0 - 100.0 / (1.0 + rs)
            };
            rsi[i] = Some(value);
        }
    }

    let mut true_ranges = Vec::with_capacity(closes.len());
    for i in 0..closes.len() {
        let range = if i == 0 {
            highs[i] - lows[i]
        } else {
            (highs[i] - lows[i])
                .max((highs[i] - closes[i - 1]).abs())
                .max((lows[i] - closes[i - 1]).abs())
        };
        true_ranges.push(Some(range));
    }
    let atr = wilder_ewm(&true_ranges, 14);

    Indicators { ema_fast, ema_slow, rsi, atr }
}


#[derive(Debug, Clone)]
struct AdvancedIndicators {
    ema_200: Vec<Option<f64>>,
    macd_hist: Vec<Option<f64>>,
    adx14: Vec<Option<f64>>,
    plus_di14: Vec<Option<f64>>,
    minus_di14: Vec<Option<f64>>,
    volume_ratio20: Vec<Option<f64>>,
    obv_flow20: Vec<Option<f64>>,
    bb_position20: Vec<Option<f64>>,
    structure_score20: Vec<Option<f64>>,
}

#[derive(Debug, Clone, Serialize)]
struct FactorScores {
    trend: f64,
    momentum: f64,
    trend_strength: f64,
    volume_flow: f64,
    volatility_regime: f64,
    market_structure: f64,
}

#[derive(Debug, Clone, Serialize)]
struct QuantModelOutput {
    version: String,
    composite_score: f64,
    confidence_pct: f64,
    regime: String,
    risk_gate: String,
    regime_policy: String,
    factors: FactorScores,
    ema200: Option<f64>,
    macd_hist: Option<f64>,
    adx14: Option<f64>,
    plus_di14: Option<f64>,
    minus_di14: Option<f64>,
    volume_ratio20: Option<f64>,
    bb_position20: Option<f64>,
    action: String,
    reason: String,
}

fn clamp_score(value: f64) -> f64 {
    value.max(-100.0).min(100.0)
}

fn rolling_mean(values: &[f64], period: usize) -> Vec<Option<f64>> {
    let mut output = vec![None; values.len()];
    if period == 0 { return output; }
    for i in (period - 1)..values.len() {
        let window = &values[(i + 1 - period)..=i];
        if window.iter().all(|v| v.is_finite()) {
            output[i] = Some(window.iter().sum::<f64>() / period as f64);
        }
    }
    output
}

fn rolling_std(values: &[f64], period: usize, means: &[Option<f64>]) -> Vec<Option<f64>> {
    let mut output = vec![None; values.len()];
    if period == 0 { return output; }
    for i in (period - 1)..values.len() {
        if let Some(mean) = means[i] {
            let variance = values[(i + 1 - period)..=i]
                .iter()
                .map(|value| (value - mean).powi(2))
                .sum::<f64>() / period as f64;
            output[i] = Some(variance.max(0.0).sqrt());
        }
    }
    output
}

fn calculate_advanced_indicators(
    highs: &[f64],
    lows: &[f64],
    closes: &[f64],
    volumes: &[f64],
) -> AdvancedIndicators {
    let count = closes.len();
    let ema_12 = ema(closes, 12);
    let ema_26 = ema(closes, 26);
    let ema_200 = ema(closes, 200);

    let macd_line: Vec<f64> = (0..count).map(|i| {
        match (ema_12[i], ema_26[i]) {
            (Some(fast), Some(slow)) => fast - slow,
            _ => f64::NAN,
        }
    }).collect();
    let macd_signal = ema(&macd_line, 9);
    let macd_hist: Vec<Option<f64>> = (0..count).map(|i| {
        match (macd_line[i].is_finite(), macd_signal[i]) {
            (true, Some(signal)) => Some(macd_line[i] - signal),
            _ => None,
        }
    }).collect();

    let mut true_ranges = vec![None; count];
    let mut plus_dm = vec![None; count];
    let mut minus_dm = vec![None; count];
    for i in 0..count {
        true_ranges[i] = Some(if i == 0 {
            highs[i] - lows[i]
        } else {
            (highs[i] - lows[i])
                .max((highs[i] - closes[i - 1]).abs())
                .max((lows[i] - closes[i - 1]).abs())
        });
        if i > 0 {
            let up_move = highs[i] - highs[i - 1];
            let down_move = lows[i - 1] - lows[i];
            plus_dm[i] = Some(if up_move > down_move && up_move > 0.0 { up_move } else { 0.0 });
            minus_dm[i] = Some(if down_move > up_move && down_move > 0.0 { down_move } else { 0.0 });
        }
    }
    let atr14 = wilder_ewm(&true_ranges, 14);
    let plus_smoothed = wilder_ewm(&plus_dm, 14);
    let minus_smoothed = wilder_ewm(&minus_dm, 14);
    let mut plus_di14 = vec![None; count];
    let mut minus_di14 = vec![None; count];
    let mut dx = vec![None; count];
    for i in 0..count {
        if let (Some(atr), Some(plus), Some(minus)) = (atr14[i], plus_smoothed[i], minus_smoothed[i]) {
            if atr > 0.0 {
                let pdi = 100.0 * plus / atr;
                let mdi = 100.0 * minus / atr;
                plus_di14[i] = Some(pdi);
                minus_di14[i] = Some(mdi);
                let denominator = pdi + mdi;
                dx[i] = Some(if denominator > 0.0 {
                    100.0 * (pdi - mdi).abs() / denominator
                } else {
                    0.0
                });
            }
        }
    }
    let adx14 = wilder_ewm(&dx, 14);

    let volume_means = rolling_mean(volumes, 20);
    let volume_ratio20: Vec<Option<f64>> = (0..count).map(|i| {
        volume_means[i].and_then(|mean| {
            if mean > 0.0 && volumes[i].is_finite() {
                Some(volumes[i] / mean)
            } else {
                None
            }
        })
    }).collect();

    // OBV flow is the signed volume balance over the last 20 completed candles,
    // normalized by total volume so it remains comparable across instruments.
    let mut obv_flow20 = vec![None; count];
    for i in 19..count {
        let start = i + 1 - 20;
        let total_volume = volumes[start..=i].iter().sum::<f64>();
        if total_volume > 0.0 {
            let signed = (start + 1..=i).map(|j| {
                let direction = if closes[j] > closes[j - 1] {
                    1.0
                } else if closes[j] < closes[j - 1] {
                    -1.0
                } else {
                    0.0
                };
                direction * volumes[j]
            }).sum::<f64>();
            obv_flow20[i] = Some((signed / total_volume).max(-1.0).min(1.0));
        }
    }

    let means20 = rolling_mean(closes, 20);
    let std20 = rolling_std(closes, 20, &means20);
    let bb_position20: Vec<Option<f64>> = (0..count).map(|i| {
        match (means20[i], std20[i]) {
            (Some(mean), Some(std)) if std > 0.0 => {
                Some(((closes[i] - mean) / (2.0 * std)).max(-2.0).min(2.0) * 50.0)
            }
            _ => None,
        }
    }).collect();

    // Compare close with the previous 20-bar range (excluding the current candle)
    // to avoid using the current high/low as its own breakout threshold.
    let mut structure_score20 = vec![None; count];
    for i in 20..count {
        let previous_high = highs[i - 20..i].iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let previous_low = lows[i - 20..i].iter().copied().fold(f64::INFINITY, f64::min);
        let range = previous_high - previous_low;
        if range > 0.0 {
            structure_score20[i] = Some(
                clamp_score(((closes[i] - previous_low) / range - 0.5) * 200.0)
            );
        }
    }

    AdvancedIndicators {
        ema_200, macd_hist, adx14, plus_di14, minus_di14,
        volume_ratio20, obv_flow20, bb_position20, structure_score20,
    }
}

fn evaluate_quant_model_at(
    index: usize,
    candles: &[Candle],
    closes: &[f64],
    base: &Indicators,
    advanced: &AdvancedIndicators,
    in_position: bool,
) -> QuantModelOutput {
    let close = closes[index];
    let rsi = base.rsi[index];
    let atr = base.atr[index];
    let ema20 = base.ema_fast[index];
    let ema50 = base.ema_slow[index];
    let ema200 = advanced.ema_200[index];
    let macd_hist = advanced.macd_hist[index];
    let adx = advanced.adx14[index];
    let plus_di = advanced.plus_di14[index];
    let minus_di = advanced.minus_di14[index];
    let volume_ratio = advanced.volume_ratio20[index];
    let obv_flow = advanced.obv_flow20[index];
    let bb_position = advanced.bb_position20[index];
    let structure = advanced.structure_score20[index];

    let trend = match (ema20, ema50, atr) {
        (Some(fast), Some(slow), Some(atr_value)) if atr_value > 0.0 => {
            let spread_score = (((fast - slow) / atr_value) * 55.0).tanh() * 100.0;
            let long_term_score = ema200.map(|long| {
                (((close - long) / atr_value) * 28.0).tanh() * 100.0
            });
            clamp_score(match long_term_score {
                Some(long_score) => spread_score * 0.65 + long_score * 0.35,
                None => spread_score,
            })
        }
        _ => 0.0,
    };

    let momentum = {
        let rsi_score = rsi.map(|value| clamp_score((value - 50.0) * 2.0)).unwrap_or(0.0);
        let macd_score = match (macd_hist, atr) {
            (Some(hist), Some(atr_value)) if atr_value > 0.0 => {
                ((hist / atr_value) * 45.0).tanh() * 100.0
            }
            _ => 0.0,
        };
        clamp_score(rsi_score * 0.45 + macd_score * 0.55)
    };

    let trend_strength = match (adx, plus_di, minus_di) {
        (Some(adx_value), Some(plus), Some(minus)) => {
            let direction = if plus + minus > 0.0 {
                (plus - minus) / (plus + minus)
            } else { 0.0 };
            clamp_score(direction * (adx_value / 35.0).min(1.0) * 100.0)
        }
        _ => 0.0,
    };

    let volume_flow = match (obv_flow, volume_ratio) {
        (Some(flow), Some(ratio)) => {
            clamp_score(flow * 100.0 * ratio.min(1.5) / 1.5)
        }
        (Some(flow), None) => clamp_score(flow * 65.0),
        _ => 0.0,
    };

    let atr_pct = match (atr, close > 0.0) {
        (Some(value), true) => value / close * 100.0,
        _ => 0.0,
    };
    let volatility_regime = if atr_pct < 0.20 {
        -20.0
    } else if atr_pct < 4.0 {
        25.0
    } else if atr_pct < 6.0 {
        -35.0
    } else {
        -100.0
    };

    let market_structure = {
        let bb_score = bb_position.unwrap_or(0.0);
        let range_score = structure.unwrap_or(0.0);
        clamp_score(bb_score * 0.45 + range_score * 0.55)
    };

    let factors = FactorScores {
        trend,
        momentum,
        trend_strength,
        volume_flow,
        volatility_regime,
        market_structure,
    };
    let composite = clamp_score(
        trend * 0.30
            + momentum * 0.25
            + trend_strength * 0.15
            + volume_flow * 0.15
            + volatility_regime * 0.05
            + market_structure * 0.10
    );

    let factor_values = [
        trend, momentum, trend_strength, volume_flow, volatility_regime, market_structure,
    ];
    let directional = factor_values.iter().filter(|value| value.abs() >= 8.0).count();
    let agreement = if directional == 0 {
        0.5
    } else {
        factor_values.iter()
            .filter(|value| value.abs() >= 8.0 && value.signum() == composite.signum())
            .count() as f64 / directional as f64
    };
    let coverage = [
        ema20.is_some() && ema50.is_some(),
        rsi.is_some() && macd_hist.is_some(),
        adx.is_some() && plus_di.is_some() && minus_di.is_some(),
        volume_ratio.is_some() && obv_flow.is_some(),
        atr.is_some(),
        bb_position.is_some() && structure.is_some(),
    ].iter().filter(|valid| **valid).count() as f64 / 6.0;
    let confidence = (coverage * 65.0 + agreement * 35.0).max(0.0).min(100.0);

    let strong_bear = match (ema20, ema50) {
        (Some(fast), Some(slow)) => close < slow && fast < slow
            && ema200.map(|long| close < long).unwrap_or(true),
        _ => false,
    };
    let high_volatility = atr_pct >= 6.0;
    let regime = if high_volatility {
        "high_volatility"
    } else if let (Some(adx_value), Some(plus), Some(minus)) = (adx, plus_di, minus_di) {
        if adx_value >= 25.0 && plus > minus {
            "bull_trend"
        } else if adx_value >= 25.0 && minus > plus {
            "bear_trend"
        } else {
            "range_or_transition"
        }
    } else if strong_bear {
        "bear_trend"
    } else {
        "warming_up_or_range"
    };
    let risk_gate = if high_volatility {
        "BLOCK_NEW_ENTRY_HIGH_VOLATILITY"
    } else if strong_bear {
        "BLOCK_NEW_ENTRY_DOWNTREND"
    } else if confidence < 45.0 {
        "INSUFFICIENT_MODEL_COVERAGE"
    } else {
        "RESEARCH_SIGNAL_ONLY"
    };

    let regime_policy = if high_volatility {
        "HIGH_VOLATILITY_OBSERVE_ONLY"
    } else if regime == "range_or_transition" {
        "SIDEWAYS_RANGE_GRID_ONLY"
    } else if regime == "bull_trend" {
        "BULL_TREND_RESEARCH_ONLY"
    } else if regime == "bear_trend" {
        "BEAR_TREND_DEFENSIVE_NO_NEW_BUYS"
    } else {
        "WAIT_FOR_REGIME_CONFIRMATION"
    };

    let can_enter = !high_volatility
        && !strong_bear
        && confidence >= 50.0
        && composite >= 35.0
        && ema20.map(|value| close > value).unwrap_or(false)
        && rsi.map(|value| (42.0..=74.0).contains(&value)).unwrap_or(false)
        && adx.map(|value| value >= 12.0).unwrap_or(false);

    let can_exit_by_model = composite <= -30.0
        || (close < ema20.unwrap_or(close) && composite <= -15.0)
        || (rsi.unwrap_or(50.0) >= 80.0 && composite < 10.0);

    let (action, reason) = if in_position && can_exit_by_model {
        (
            "SELL",
            format!(
                "Mô hình đa yếu tố suy yếu (score {composite:.1}); tín hiệu SELL vẫn phải vượt qua cổng lợi nhuận ròng Rust."
            ),
        )
    } else if !in_position && can_enter {
        (
            "BUY",
            format!(
                "Mô hình đa yếu tố xác nhận xu hướng/động lượng (score {composite:.1}, confidence {confidence:.0}%). Chỉ là tín hiệu nghiên cứu."
            ),
        )
    } else {
        (
            "HOLD",
            format!(
                "Chưa đủ đồng thuận đa yếu tố hoặc đang bị cổng rủi ro chặn (score {composite:.1}, confidence {confidence:.0}%)."
            ),
        )
    };

    // Retain this access so malformed candle arrays cannot silently mismatch
    // indicator lengths after deserialization.
    let _current_timestamp = candles.get(index).map(|candle| candle.timestamp.as_str());
    QuantModelOutput {
        version: "multi_factor_v1".to_string(),
        composite_score: composite,
        confidence_pct: confidence,
        regime: regime.to_string(),
        risk_gate: risk_gate.to_string(),
        regime_policy: regime_policy.to_string(),
        factors,
        ema200,
        macd_hist,
        adx14: adx,
        plus_di14: plus_di,
        minus_di14: minus_di,
        volume_ratio20: volume_ratio,
        bb_position20: bb_position,
        action: action.to_string(),
        reason,
    }
}

fn signal_at(
    index: usize,
    candles: &[Candle],
    closes: &[f64],
    indicators: &Indicators,
    advanced: &AdvancedIndicators,
    in_position: bool,
) -> SignalOutput {
    let close = closes[index];
    let rsi = indicators.rsi[index];
    let atr = indicators.atr[index];
    let quant_model = evaluate_quant_model_at(
        index, candles, closes, indicators, advanced, in_position
    );
    SignalOutput {
        action: quant_model.action.clone(),
        reason: quant_model.reason.clone(),
        close,
        rsi,
        atr,
        quant_model,
    }
}

fn calculate_net_exit_metrics(
    quantity: Decimal,
    entry_price: Decimal,
    entry_fee: Decimal,
    exit_price: Decimal,
    fee_rate: Decimal,
) -> Result<(Decimal, Decimal), String> {
    if quantity <= ZERO || entry_price <= ZERO || exit_price <= ZERO || entry_fee < ZERO {
        return Err("Quantity and prices must be positive; entry fee cannot be negative".to_string());
    }
    if fee_rate < ZERO || fee_rate >= ONE {
        return Err("fee_rate must be in [0, 1)".to_string());
    }
    let entry_cost = quantity * entry_price + entry_fee;
    let net_proceeds = quantity * exit_price * (ONE - fee_rate);
    let net_pnl = net_proceeds - entry_cost;
    let net_return_pct = net_pnl / entry_cost * HUNDRED;
    Ok((net_pnl, net_return_pct))
}

fn minimum_exit_price(
    quantity: Decimal,
    entry_price: Decimal,
    entry_fee: Decimal,
    fee_rate: Decimal,
    min_profit_pct: Decimal,
) -> Result<Decimal, String> {
    if quantity <= ZERO || entry_price <= ZERO || entry_fee < ZERO {
        return Err("Invalid quantity, price, or entry fee".to_string());
    }
    if fee_rate < ZERO || fee_rate >= ONE || min_profit_pct < dec("1.5", "profit floor")? {
        return Err("Invalid fee or profit floor below 1.5%".to_string());
    }
    let entry_cost = quantity * entry_price + entry_fee;
    let buffer = dec(ROUNDING_BUFFER_PCT, "rounding buffer")?;
    let required_net_proceeds = entry_cost * (ONE + (min_profit_pct + buffer) / HUNDRED);
    Ok(required_net_proceeds / (quantity * (ONE - fee_rate)))
}

fn exit_is_allowed(
    quantity: Decimal,
    entry_price: Decimal,
    entry_fee: Decimal,
    exit_price: Decimal,
    fee_rate: Decimal,
    min_profit_pct: Decimal,
) -> Result<(bool, Decimal, Decimal), String> {
    let (net_pnl, net_return_pct) =
        calculate_net_exit_metrics(quantity, entry_price, entry_fee, exit_price, fee_rate)?;
    let allowed = net_pnl > ZERO && net_return_pct >= min_profit_pct;
    Ok((allowed, net_pnl, net_return_pct))
}

fn mark_equity(cash: Decimal, position: Option<&Position>, price: Decimal, fee: Decimal) -> Decimal {
    match position {
        Some(pos) => cash + pos.quantity * price * (ONE - fee),
        None => cash,
    }
}

fn close_position(
    position: &mut Option<Position>,
    cash: &mut Decimal,
    total_fees: &mut Decimal,
    trades: &mut Vec<TradeOutput>,
    exit_price: Decimal,
    timestamp: &str,
    reason: &str,
    fee: Decimal,
    min_profit: Decimal,
    allow_loss_for_protective_exit: bool,
) -> Result<(), String> {
    let Some(pos) = position.clone() else { return Ok(()) };
    let exit_fee = pos.quantity * exit_price * fee;
    let net_proceeds = pos.quantity * exit_price - exit_fee;
    let net_pnl = net_proceeds - pos.entry_cost;
    let net_return = net_pnl / pos.entry_cost * HUNDRED;

    // Ordinary strategy exits still obey the profit floor. Protective exits
    // deliberately may realize a loss; refusing every loss can turn a bounded
    // risk budget into an unbounded hold.
    if !allow_loss_for_protective_exit && (net_pnl <= ZERO || net_return < min_profit) {
        return Err("Profit guard invariant violated: refusing ordinary close".to_string());
    }

    *cash += net_proceeds;
    *total_fees += exit_fee;
    trades.push(TradeOutput {
        entry_price: f64_from_dec(pos.entry_price),
        exit_price: f64_from_dec(exit_price),
        quantity: f64_from_dec(pos.quantity),
        entry_fee: f64_from_dec(pos.entry_fee),
        exit_fee: f64_from_dec(exit_fee),
        pnl_after_fees: f64_from_dec(net_pnl),
        net_return_pct: f64_from_dec(net_return),
        exit_reason: reason.to_string(),
        entry_time: pos.entry_timestamp,
        exit_time: timestamp.to_string(),
    });
    *position = None;
    Ok(())
}

/// Conservative stop-market fill model for OHLC bars:
/// - a gap below the stop fills at the worse open;
/// - otherwise a touch fills at the stop;
/// - the backtest checks this before take-profit, so a same-bar double touch
///   is resolved pessimistically as stop-first.
fn protective_stop_fill(open: Decimal, low: Decimal, stop: Decimal) -> Option<Decimal> {
    if open <= stop {
        Some(open)
    } else if low <= stop {
        Some(stop)
    } else {
        None
    }
}

fn date_days_between(start: &str, end: &str) -> Option<f64> {
    let start_date = start.get(0..10)?;
    let end_date = end.get(0..10)?;
    let start_days = date_to_ordinal(start_date)?;
    let end_days = date_to_ordinal(end_date)?;
    Some((end_days - start_days).max(0) as f64)
}

fn date_to_ordinal(value: &str) -> Option<i64> {
    let mut parts = value.split('-');
    let year: i64 = parts.next()?.parse().ok()?;
    let month: i64 = parts.next()?.parse().ok()?;
    let day: i64 = parts.next()?.parse().ok()?;
    if !(1..=12).contains(&month) || !(1..=31).contains(&day) {
        return None;
    }
    let y = year - if month <= 2 { 1 } else { 0 };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let mp = month + if month > 2 { -3 } else { 9 };
    let doy = (153 * mp + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    Some(era * 146097 + doe)
}

fn ordinal_to_date(ordinal: i64) -> String {
    let adjusted = if ordinal >= 0 { ordinal } else { ordinal - 146096 };
    let era = adjusted / 146097;
    let doe = ordinal - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let mut year = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = mp + if mp < 10 { 3 } else { -9 };
    year += if month <= 2 { 1 } else { 0 };
    format!("{year:04}-{month:02}-{day:02}")
}

fn suppress_sell_signal(
    signal: &mut SignalOutput,
    net_pnl: Decimal,
    net_return_pct: Decimal,
    min_profit_pct: Decimal,
) {
    let reason = format!(
        "SELL bị chặn: PNL ròng sau phí hiện tại là {net_pnl} USDT ({net_return_pct:.4}%), chưa đạt ngưỡng +{min_profit_pct}%. Giữ HOLD; không phát tín hiệu bán."
    );
    signal.action = "HOLD".to_string();
    signal.reason = reason.clone();
    signal.quant_model.action = "HOLD".to_string();
    signal.quant_model.reason = reason;
}

fn backtest(
    candles: &[Candle],
    opens: &[f64],
    highs: &[f64],
    _lows: &[f64],
    closes: &[f64],
    indicators: &Indicators,
    advanced: &AdvancedIndicators,
    config: &EngineConfig,
) -> Result<BacktestOutput, String> {
    let initial_cash = dec(&config.initial_cash, "initial_cash")?;
    let fee = dec(&config.fee_rate, "fee_rate")?;
    let risk = dec(&config.risk_per_trade, "risk_per_trade")?;
    let allocation = dec(&config.max_allocation, "max_allocation")?;
    let atr_multiple = dec(&config.atr_sizing_multiple, "atr_sizing_multiple")?;
    let min_profit = dec(&config.min_net_profit_pct, "min_net_profit_pct")?;
    let daily_target = dec(&config.daily_return_target_pct, "daily_return_target_pct")?;
    let daily_target_step = dec(&config.daily_return_target_step_pct, "daily_return_target_step_pct")?;
    let weekly_target = dec(&config.weekly_return_target_pct, "weekly_return_target_pct")?;

    if candles.len() < 60 {
        return Ok(BacktestOutput {
            initial_cash: f64_from_dec(initial_cash),
            final_equity: f64_from_dec(initial_cash),
            return_pct: 0.0,
            closed_trades: 0,
            win_rate_pct: 0.0,
            total_fees: 0.0,
            trades: vec![],
            open_position: None,
            unrealized_pnl: 0.0,
            blocked_loss_sell_count: 0,
            blocked_below_target_sell_count: 0,
            risk_exit_count: 0,
            min_net_profit_pct: f64_from_dec(min_profit),
            daily_return_target_pct: f64_from_dec(daily_target),
            daily_observation_days: 0,
            daily_target_days_met: 0,
            daily_target_hit_rate_pct: 0.0,
            mean_daily_return_pct: None,
            best_daily_return_pct: None,
            worst_daily_return_pct: None,
            daily_volatility_pct: None,
            annualized_sharpe_ratio: None,
            annualized_sortino_ratio: None,
            max_drawdown_pct: 0.0,
            daily_return_target_step_pct: f64_from_dec(daily_target_step),
            weekly_return_target_pct: f64_from_dec(weekly_target),
            weekly_observation_weeks: 0,
            weekly_target_weeks_met: 0,
            weekly_target_hit_rate_pct: 0.0,
            best_weekly_return_pct: None,
            worst_weekly_return_pct: None,
            daily_performance: vec![],
            weekly_performance: vec![],
            assumed_additional_latency_ms: config.assumed_additional_latency_ms,
            report_timezone: "Asia/Ho_Chi_Minh".to_string(),
        });
    }

    let mut cash = initial_cash;
    let mut position: Option<Position> = None;
    let mut total_fees = ZERO;
    let mut trades: Vec<TradeOutput> = Vec::new();
    let mut blocked_loss_sells = 0usize;
    let mut blocked_below_target_sells = 0usize;
    let mut risk_exit_count = 0usize;
    let mut daily_equity: BTreeMap<String, Decimal> = BTreeMap::new();
    let mut equity_marks: Vec<Decimal> = Vec::new();

    for index in 50..candles.len() {
        let current_open = dec_from_f64(opens[index], "open")?;
        let current_high = dec_from_f64(highs[index], "high")?;
        let current_low = dec_from_f64(lows[index], "low")?;
        let current_close = dec_from_f64(closes[index], "close")?;
        let timestamp = candles[index].timestamp.clone();

        // Protective stop is checked before take-profit. If both barriers are
        // inside one OHLC candle, intrabar order is unknowable, so stop-first is
        // the conservative assumption. A gap through the stop fills at the open.
        if let Some(pos) = position.clone() {
            if let Some(fill_price) = protective_stop_fill(current_open, current_low, pos.stop_price) {
                close_position(
                    &mut position, &mut cash, &mut total_fees, &mut trades,
                    fill_price, &timestamp,
                    "ATR protective stop triggered (conservative stop-first OHLC fill)",
                    fee, min_profit, true,
                )?;
                risk_exit_count += 1;
            } else {
                let target_price = minimum_exit_price(
                    pos.quantity, pos.entry_price, pos.entry_fee, fee, min_profit
                )?;
                if current_high >= target_price {
                    let fill_price = if current_open > target_price { current_open } else { target_price };
                    close_position(
                        &mut position, &mut cash, &mut total_fees, &mut trades,
                        fill_price, &timestamp, "Net profit target reached", fee, min_profit, false,
                    )?;
                }
            }
        }

        let marked_equity = mark_equity(cash, position.as_ref(), current_close, fee);
        equity_marks.push(marked_equity);

        let day = timestamp.get(0..10).unwrap_or("unknown").to_string();
        if day != "unknown" {
            daily_equity.insert(day, marked_equity);
        }

        if index >= candles.len() - 1 {
            continue;
        }
        let next_open = dec_from_f64(opens[index + 1], "next_open")?;
        let mut signal = signal_at(index, candles, closes, indicators, advanced, position.is_some());
        if signal.action == "SELL" {
            if let Some(pos) = position.clone() {
                let (allowed, net_pnl, net_return) = exit_is_allowed(
                    pos.quantity, pos.entry_price, pos.entry_fee, next_open, fee, min_profit
                )?;
                if !allowed {
                    if net_pnl <= ZERO {
                        blocked_loss_sells += 1;
                    } else {
                        blocked_below_target_sells += 1;
                    }
                    suppress_sell_signal(&mut signal, net_pnl, net_return, min_profit);
                }
            } else {
                signal.action = "HOLD".to_string();
                signal.reason = "SELL bị chặn: không có vị thế và dữ liệu PNL để kiểm tra.".to_string();
                signal.quant_model.action = "HOLD".to_string();
                signal.quant_model.reason = signal.reason.clone();
            }
        }

        if signal.action == "BUY" && position.is_none() {
            let Some(atr) = indicators.atr[index] else { continue };
            if !atr.is_finite() || atr <= 0.0 {
                continue;
            }
            let sizing_distance = dec_from_f64(atr, "atr")? * atr_multiple;
            if sizing_distance <= ZERO || next_open <= sizing_distance {
                continue;
            }
            // Adaptive risk sizing: the raw configured risk is scaled down
            // when conviction is weak, volatility is elevated, or the regime
            // is not a confirmed bullish trend. It never increases base risk.
            let model = &signal.quant_model;
            let confidence_scale = 0.35
                + 0.65 * (model.confidence_pct / 100.0).max(0.0).min(1.0);
            let score_scale = (model.composite_score / 100.0).max(0.35).min(1.0);
            let atr_pct = indicators.atr[index].unwrap_or(0.0) / closes[index] * 100.0;
            let volatility_scale = if atr_pct < 1.0 {
                1.0
            } else if atr_pct < 2.0 {
                0.85
            } else if atr_pct < 4.0 {
                0.65
            } else {
                0.40
            };
            let regime_scale = if model.regime == "bull_trend" {
                1.0
            } else if model.regime == "range_or_transition" {
                0.70
            } else {
                0.45
            };
            let adaptive_scale = confidence_scale * score_scale * volatility_scale * regime_scale;
            let risk_budget = cash * risk * dec_from_f64(adaptive_scale, "adaptive_risk_scale")?;
            let quantity_by_risk = risk_budget / sizing_distance;
            let quantity_by_allocation = cash * allocation / next_open;
            let quantity_by_cash = cash / (next_open * (ONE + fee));
            let candidate_quantity = quantity_by_risk.min(quantity_by_allocation).min(quantity_by_cash);
            if candidate_quantity <= ZERO {
                continue;
            }

            let entry_fee = candidate_quantity * next_open * fee;
            let entry_cost = candidate_quantity * next_open + entry_fee;
            cash -= entry_cost;
            total_fees += entry_fee;
            position = Some(Position {
                quantity: candidate_quantity,
                entry_price: next_open,
                entry_fee,
                entry_cost,
                stop_price: next_open - sizing_distance,
                entry_timestamp: candles[index + 1].timestamp.clone(),
            });
        } else if signal.action == "SELL" {
            if position.is_some() {
                close_position(
                    &mut position, &mut cash, &mut total_fees, &mut trades,
                    next_open, &candles[index + 1].timestamp,
                    "Strategy SELL signal (profit guard passed)", fee, min_profit, false,
                )?;
            }
        }
    }

    let last_close = dec_from_f64(*closes.last().unwrap_or(&0.0), "last_close")?;
    let final_equity = mark_equity(cash, position.as_ref(), last_close, fee);
    let mut unrealized_pnl = ZERO;
    let mut open_position = None;

    if let Some(pos) = position.as_ref() {
        let net_proceeds = pos.quantity * last_close * (ONE - fee);
        unrealized_pnl = net_proceeds - pos.entry_cost;
        let target_price = minimum_exit_price(
            pos.quantity, pos.entry_price, pos.entry_fee, fee, min_profit
        )?;
        let (_, current_net_return) = calculate_net_exit_metrics(
            pos.quantity, pos.entry_price, pos.entry_fee, last_close, fee
        )?;
        let held_days = date_days_between(&pos.entry_timestamp, &candles.last().unwrap().timestamp);
        open_position = Some(OpenPositionOutput {
            status: "OPEN_NOT_SOLD_BELOW_PROFIT_FLOOR".to_string(),
            entry_price: f64_from_dec(pos.entry_price),
            last_close: f64_from_dec(last_close),
            quantity: f64_from_dec(pos.quantity),
            entry_cost_including_fee: f64_from_dec(pos.entry_cost),
            unrealized_pnl_after_estimated_exit_fee: f64_from_dec(unrealized_pnl),
            unrealized_net_return_pct: f64_from_dec(current_net_return),
            minimum_net_profit_to_sell_pct: f64_from_dec(min_profit),
            minimum_exit_price_after_fees: f64_from_dec(target_price),
            stop_price: f64_from_dec(pos.stop_price),
            held_days,
        });
    }

    let mut daily_returns: Vec<f64> = Vec::new();
    let mut daily_performance: Vec<DailyPerformanceOutput> = Vec::new();
    let mut weekly_groups: BTreeMap<i64, (String, Decimal, Decimal, usize)> = BTreeMap::new();
    let mut previous_equity = initial_cash;
    let epoch_ordinal = date_to_ordinal("1970-01-01").unwrap_or(0);
    let mut next_daily_target = daily_target;

    for (local_date, equity) in daily_equity.iter() {
        if previous_equity <= ZERO {
            previous_equity = *equity;
            continue;
        }
        let Some(day_ordinal) = date_to_ordinal(local_date) else {
            previous_equity = *equity;
            continue;
        };
        // Unix 1970-01-01 was Thursday (Monday-based weekday index = 3).
        let weekday_index = (day_ordinal - epoch_ordinal + 3).rem_euclid(7) as usize;
        let week_start_ordinal = day_ordinal - weekday_index as i64;
        let daily_return = (*equity / previous_equity - ONE) * HUNDRED;
        let daily_target_for_date = next_daily_target;
        let week = weekly_groups.entry(week_start_ordinal).or_insert((
            local_date.clone(), previous_equity, *equity, 0
        ));
        week.2 = *equity;
        week.3 += 1;
        let weekly_return_to_date = if week.1 > ZERO {
            (*equity / week.1 - ONE) * HUNDRED
        } else {
            ZERO
        };
        daily_returns.push(f64_from_dec(daily_return));
        let target_met = daily_return >= daily_target_for_date;
        daily_performance.push(DailyPerformanceOutput {
            local_date: local_date.clone(),
            weekday_index_monday_zero: weekday_index,
            daily_target_pct: f64_from_dec(daily_target_for_date),
            realized_return_pct: f64_from_dec(daily_return),
            target_met,
            weekly_return_to_date_pct: f64_from_dec(weekly_return_to_date),
        });
        // Escalate only after a miss; once achieved, reset the next day to 1.5%.
        next_daily_target = if target_met {
            daily_target
        } else {
            (daily_target_for_date + daily_target_step).min(dec("100", "daily target maximum")?)
        };
        previous_equity = *equity;
    }

    let daily_observations = daily_returns.len();
    let daily_target_hits = daily_performance.iter().filter(|item| item.target_met).count();
    let daily_hit_rate = if daily_observations == 0 { 0.0 } else {
        daily_target_hits as f64 / daily_observations as f64 * 100.0
    };

    let mut weekly_performance: Vec<WeeklyPerformanceOutput> = Vec::new();
    let mut weekly_returns: Vec<f64> = Vec::new();
    let mut weekly_target_weeks_met = 0usize;
    let mut weekly_observation_weeks = 0usize;
    for (week_start_ordinal, (first_date, start_equity, end_equity, observed_days)) in weekly_groups {
        if start_equity <= ZERO {
            continue;
        }
        let weekly_return = (end_equity / start_equity - ONE) * HUNDRED;
        let complete_week = observed_days == 7;
        let target_met = weekly_return > weekly_target;
        if complete_week {
            weekly_observation_weeks += 1;
            if target_met {
                weekly_target_weeks_met += 1;
            }
            weekly_returns.push(f64_from_dec(weekly_return));
        }
        weekly_performance.push(WeeklyPerformanceOutput {
            week_start_local_date: ordinal_to_date(week_start_ordinal),
            first_observed_date: first_date,
            observed_days,
            complete_week,
            weekly_return_pct: f64_from_dec(weekly_return),
            weekly_target_pct: f64_from_dec(weekly_target),
            target_met: complete_week && target_met,
        });
    }
    let weekly_target_hit_rate = if weekly_observation_weeks == 0 {
        0.0
    } else {
        weekly_target_weeks_met as f64 / weekly_observation_weeks as f64 * 100.0
    };
    let best_weekly = weekly_returns.iter().copied().reduce(f64::max);
    let worst_weekly = weekly_returns.iter().copied().reduce(f64::min);
    let mean_daily = if daily_observations == 0 { None } else {
        Some(daily_returns.iter().sum::<f64>() / daily_observations as f64)
    };
    let best_daily = daily_returns.iter().copied().reduce(f64::max);
    let worst_daily = daily_returns.iter().copied().reduce(f64::min);
    let daily_volatility = if daily_observations >= 2 {
        let variance = daily_returns.iter()
            .map(|value| (value - mean_daily.unwrap_or(0.0)).powi(2))
            .sum::<f64>() / (daily_observations - 1) as f64;
        Some(variance.max(0.0).sqrt())
    } else {
        None
    };
    let annualized_sharpe = daily_volatility
        .filter(|volatility| *volatility > 0.0)
        .map(|volatility| mean_daily.unwrap_or(0.0) / volatility * 365.0_f64.sqrt());
    let downside_deviation = if daily_observations > 0 {
        Some((
            daily_returns.iter()
                .map(|value| value.min(0.0).powi(2))
                .sum::<f64>() / daily_observations as f64
        ).sqrt())
    } else {
        None
    };
    let annualized_sortino = downside_deviation
        .filter(|deviation| *deviation > 0.0)
        .map(|deviation| mean_daily.unwrap_or(0.0) / deviation * 365.0_f64.sqrt());

    let mut running_peak = initial_cash;
    let mut max_drawdown = ZERO;
    for mark in equity_marks {
        if mark > running_peak { running_peak = mark; }
        if running_peak > ZERO {
            let drawdown = (mark / running_peak - ONE) * HUNDRED;
            if drawdown < max_drawdown { max_drawdown = drawdown; }
        }
    }

    let wins = trades.iter().filter(|trade| trade.pnl_after_fees > 0.0).count();
    let win_rate = if trades.is_empty() { 0.0 } else {
        wins as f64 / trades.len() as f64 * 100.0
    };

    Ok(BacktestOutput {
        initial_cash: f64_from_dec(initial_cash),
        final_equity: f64_from_dec(final_equity),
        return_pct: f64_from_dec((final_equity / initial_cash - ONE) * HUNDRED),
        closed_trades: trades.len(),
        win_rate_pct: win_rate,
        total_fees: f64_from_dec(total_fees),
        trades,
        open_position,
        unrealized_pnl: f64_from_dec(unrealized_pnl),
        blocked_loss_sell_count: blocked_loss_sells,
        blocked_below_target_sell_count: blocked_below_target_sells,
        risk_exit_count,
        min_net_profit_pct: f64_from_dec(min_profit),
        daily_return_target_pct: f64_from_dec(daily_target),
        daily_observation_days: daily_observations,
        daily_target_days_met: daily_target_hits,
        daily_target_hit_rate_pct: daily_hit_rate,
        mean_daily_return_pct: mean_daily,
        best_daily_return_pct: best_daily,
        worst_daily_return_pct: worst_daily,
        daily_volatility_pct: daily_volatility,
        annualized_sharpe_ratio: annualized_sharpe,
        annualized_sortino_ratio: annualized_sortino,
        max_drawdown_pct: f64_from_dec(max_drawdown),
        daily_return_target_step_pct: f64_from_dec(daily_target_step),
        weekly_return_target_pct: f64_from_dec(weekly_target),
        weekly_observation_weeks,
        weekly_target_weeks_met,
        weekly_target_hit_rate_pct: weekly_target_hit_rate,
        best_weekly_return_pct: best_weekly,
        worst_weekly_return_pct: worst_weekly,
        daily_performance,
        weekly_performance,
        assumed_additional_latency_ms: config.assumed_additional_latency_ms,
        report_timezone: "Asia/Ho_Chi_Minh".to_string(),
    })
}

fn analyze(candles: Vec<Candle>, config: EngineConfig) -> Result<EngineOutput, String> {
    validate_config(&config)?;
    let (opens, highs, lows, closes) = parse_candles(&candles)?;
    let volumes: Vec<f64> = candles.iter().map(|candle| {
        candle.volume.as_deref()
            .and_then(|raw| raw.parse::<f64>().ok())
            .filter(|value| value.is_finite() && *value >= 0.0)
            .unwrap_or(0.0)
    }).collect();
    let indicators = calculate_indicators(&highs, &lows, &closes);
    let advanced = calculate_advanced_indicators(&highs, &lows, &closes, &volumes);
    let signal = if closes.len() >= 2 {
        signal_at(closes.len() - 1, &candles, &closes, &indicators, &advanced, false)
    } else {
        let fallback_model = evaluate_quant_model_at(
            0, &candles, &closes, &indicators, &advanced, false
        );
        SignalOutput {
            action: "HOLD".to_string(),
            reason: "Cần ít nhất hai nến để đánh giá chiến lược.".to_string(),
            close: *closes.last().unwrap_or(&0.0),
            rsi: None,
            atr: None,
            quant_model: fallback_model,
        }
    };
    let backtest = backtest(&candles, &opens, &highs, &lows, &closes, &indicators, &advanced, &config)?;
    Ok(EngineOutput {
        engine: "rust".to_string(),
        engine_version: env!("CARGO_PKG_VERSION").to_string(),
        signal,
        backtest,
    })
}

#[pyfunction]
fn analyze_candles(candles_json: &str, config_json: &str) -> PyResult<String> {
    let candles: Vec<Candle> = serde_json::from_str(candles_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid candles JSON: {err}")))?;
    let config: EngineConfig = serde_json::from_str(config_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid engine config JSON: {err}")))?;
    let result = analyze(candles, config).map_err(PyValueError::new_err)?;
    serde_json::to_string(&result)
        .map_err(|err| PyValueError::new_err(format!("Cannot serialize Rust result: {err}")))
}

#[derive(Debug, Clone, Serialize)]
struct IndicatorOutput {
    ema_fast: Option<f64>,
    ema_slow: Option<f64>,
    ema200: Option<f64>,
    rsi: Option<f64>,
    atr: Option<f64>,
    macd_hist: Option<f64>,
    adx14: Option<f64>,
    plus_di14: Option<f64>,
    minus_di14: Option<f64>,
    volume_ratio20: Option<f64>,
    obv_flow20: Option<f64>,
    bb_position20: Option<f64>,
    structure_score20: Option<f64>,
}

#[pyfunction]
fn indicators_json(candles_json: &str) -> PyResult<String> {
    let candles: Vec<Candle> = serde_json::from_str(candles_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid candles JSON: {err}")))?;
    let (_, highs, lows, closes) = parse_candles(&candles).map_err(PyValueError::new_err)?;
    let volumes: Vec<f64> = candles.iter().map(|candle| {
        candle.volume.as_deref()
            .and_then(|raw| raw.parse::<f64>().ok())
            .filter(|value| value.is_finite() && *value >= 0.0)
            .unwrap_or(0.0)
    }).collect();
    let indicators = calculate_indicators(&highs, &lows, &closes);
    let advanced = calculate_advanced_indicators(&highs, &lows, &closes, &volumes);
    let rows: Vec<IndicatorOutput> = (0..candles.len())
        .map(|i| IndicatorOutput {
            ema_fast: indicators.ema_fast[i],
            ema_slow: indicators.ema_slow[i],
            ema200: advanced.ema_200[i],
            rsi: indicators.rsi[i],
            atr: indicators.atr[i],
            macd_hist: advanced.macd_hist[i],
            adx14: advanced.adx14[i],
            plus_di14: advanced.plus_di14[i],
            minus_di14: advanced.minus_di14[i],
            volume_ratio20: advanced.volume_ratio20[i],
            obv_flow20: advanced.obv_flow20[i],
            bb_position20: advanced.bb_position20[i],
            structure_score20: advanced.structure_score20[i],
        })
        .collect();
    serde_json::to_string(&rows)
        .map_err(|err| PyValueError::new_err(format!("Cannot serialize indicators: {err}")))
}

#[pyfunction]
fn evaluate_signal_json(candles_json: &str, in_position: bool) -> PyResult<String> {
    let candles: Vec<Candle> = serde_json::from_str(candles_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid candles JSON: {err}")))?;
    let (_, highs, lows, closes) = parse_candles(&candles).map_err(PyValueError::new_err)?;
    if closes.len() < 2 {
        return Err(PyValueError::new_err("Need at least two candles to evaluate a signal."));
    }
    let volumes: Vec<f64> = candles.iter().map(|candle| {
        candle.volume.as_deref()
            .and_then(|raw| raw.parse::<f64>().ok())
            .filter(|value| value.is_finite() && *value >= 0.0)
            .unwrap_or(0.0)
    }).collect();
    let indicators = calculate_indicators(&highs, &lows, &closes);
    let advanced = calculate_advanced_indicators(&highs, &lows, &closes, &volumes);
    let mut signal = signal_at(
        closes.len() - 1, &candles, &closes, &indicators, &advanced, in_position
    );
    if in_position && signal.action == "SELL" {
        // This legacy API does not receive entry price/quantity, so it must fail closed.
        signal.action = "HOLD".to_string();
        signal.reason = "SELL bị chặn: chưa cung cấp giá vốn và số lượng để xác minh PNL ròng tối thiểu +1,5%.".to_string();
        signal.quant_model.action = "HOLD".to_string();
        signal.quant_model.reason = signal.reason.clone();
    }
    serde_json::to_string(&signal)
        .map_err(|err| PyValueError::new_err(format!("Cannot serialize signal: {err}")))
}

#[pyfunction]
fn evaluate_position_signal_json(
    candles_json: &str,
    quantity: &str,
    entry_price: &str,
    fee_rate: &str,
    min_profit_pct: &str,
) -> PyResult<String> {
    let candles: Vec<Candle> = serde_json::from_str(candles_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid candles JSON: {err}")))?;
    let (opens, highs, lows, closes) = parse_candles(&candles).map_err(PyValueError::new_err)?;
    if closes.len() < 2 {
        return Err(PyValueError::new_err("Need at least two candles to evaluate a position signal."));
    }
    let q = dec(quantity, "quantity").map_err(PyValueError::new_err)?;
    let entry = dec(entry_price, "entry_price").map_err(PyValueError::new_err)?;
    let fee = dec(fee_rate, "fee_rate").map_err(PyValueError::new_err)?;
    let hurdle = dec(min_profit_pct, "min_profit_pct").map_err(PyValueError::new_err)?;
    if q <= ZERO || entry <= ZERO {
        return Err(PyValueError::new_err("Position quantity and entry price must be positive."));
    }
    if hurdle < dec("1.5", "minimum profit floor").map_err(PyValueError::new_err)? {
        return Err(PyValueError::new_err("Minimum net profit floor cannot be below +1.5%."));
    }
    let entry_fee = q * entry * fee;
    let volumes: Vec<f64> = candles.iter().map(|candle| {
        candle.volume.as_deref()
            .and_then(|raw| raw.parse::<f64>().ok())
            .filter(|value| value.is_finite() && *value >= 0.0)
            .unwrap_or(0.0)
    }).collect();
    let indicators = calculate_indicators(&highs, &lows, &closes);
    let advanced = calculate_advanced_indicators(&highs, &lows, &closes, &volumes);
    let mut signal = signal_at(
        closes.len() - 1, &candles, &closes, &indicators, &advanced, true
    );
    if signal.action == "SELL" {
        let current_price = dec_from_f64(*closes.last().unwrap_or(&0.0), "current_close")
            .map_err(PyValueError::new_err)?;
        let (allowed, net_pnl, net_return) =
            exit_is_allowed(q, entry, entry_fee, current_price, fee, hurdle)
                .map_err(PyValueError::new_err)?;
        if !allowed {
            suppress_sell_signal(&mut signal, net_pnl, net_return, hurdle);
        }
    }
    serde_json::to_string(&signal)
        .map_err(|err| PyValueError::new_err(format!("Cannot serialize position signal: {err}")))
}

#[pyfunction]
fn exit_metrics(
    quantity: &str, entry_price: &str, entry_fee: &str, exit_price: &str, fee_rate: &str
) -> PyResult<(String, String)> {
    let q = dec(quantity, "quantity").map_err(PyValueError::new_err)?;
    let entry = dec(entry_price, "entry_price").map_err(PyValueError::new_err)?;
    let paid_fee = dec(entry_fee, "entry_fee").map_err(PyValueError::new_err)?;
    let exit = dec(exit_price, "exit_price").map_err(PyValueError::new_err)?;
    let fee = dec(fee_rate, "fee_rate").map_err(PyValueError::new_err)?;
    let (pnl, ret) = calculate_net_exit_metrics(q, entry, paid_fee, exit, fee)
        .map_err(PyValueError::new_err)?;
    Ok((pnl.to_string(), ret.to_string()))
}

#[pyfunction]
fn minimum_exit_price_py(
    quantity: &str, entry_price: &str, entry_fee: &str, fee_rate: &str, min_profit_pct: &str
) -> PyResult<String> {
    let q = dec(quantity, "quantity").map_err(PyValueError::new_err)?;
    let entry = dec(entry_price, "entry_price").map_err(PyValueError::new_err)?;
    let paid_fee = dec(entry_fee, "entry_fee").map_err(PyValueError::new_err)?;
    let fee = dec(fee_rate, "fee_rate").map_err(PyValueError::new_err)?;
    let hurdle = dec(min_profit_pct, "min_profit_pct").map_err(PyValueError::new_err)?;
    minimum_exit_price(q, entry, paid_fee, fee, hurdle)
        .map(|price| price.to_string())
        .map_err(PyValueError::new_err)
}

#[pyfunction]
fn exit_is_allowed_py(
    quantity: &str, entry_price: &str, entry_fee: &str, exit_price: &str,
    fee_rate: &str, min_profit_pct: &str
) -> PyResult<(bool, String, String)> {
    let q = dec(quantity, "quantity").map_err(PyValueError::new_err)?;
    let entry = dec(entry_price, "entry_price").map_err(PyValueError::new_err)?;
    let paid_fee = dec(entry_fee, "entry_fee").map_err(PyValueError::new_err)?;
    let exit = dec(exit_price, "exit_price").map_err(PyValueError::new_err)?;
    let fee = dec(fee_rate, "fee_rate").map_err(PyValueError::new_err)?;
    let hurdle = dec(min_profit_pct, "min_profit_pct").map_err(PyValueError::new_err)?;
    let (allowed, pnl, ret) = exit_is_allowed(q, entry, paid_fee, exit, fee, hurdle)
        .map_err(PyValueError::new_err)?;
    Ok((allowed, pnl.to_string(), ret.to_string()))
}


#[derive(Debug, Clone, Deserialize)]
struct DcaConfig {
    average_entry_price: String,
    current_quantity: String,
    budget_usdt: String,
    fee_rate: String,
    min_order_usdt: String,
    max_levels: usize,
}

#[derive(Debug, Clone, Serialize)]
struct DcaLevelOutput {
    level: usize,
    price: f64,
    allocation_usdt: f64,
    estimated_quantity: f64,
    estimated_buy_fee: f64,
    cumulative_quantity: f64,
    projected_average_price_including_new_fees: f64,
    discount_from_average_entry_pct: f64,
    discount_from_current_market_pct: f64,
    price_source: String,
}

#[derive(Debug, Clone, Serialize)]
struct DcaPlanOutput {
    engine: String,
    engine_version: String,
    current_market_price: f64,
    average_entry_price: f64,
    current_quantity: f64,
    current_position_cost_estimate: f64,
    budget_usdt: f64,
    planned_budget_usdt: f64,
    remaining_budget_usdt: f64,
    atr14: f64,
    atr_pct: f64,
    ema20: Option<f64>,
    ema50: Option<f64>,
    rsi14: Option<f64>,
    trend_state: String,
    execution_gate: String,
    execution_gate_reason: String,
    dynamic_spacing_pct: f64,
    max_planned_depth_pct: f64,
    number_of_levels: usize,
    levels: Vec<DcaLevelOutput>,
    projected_average_price_after_all_levels: f64,
    warning: String,
}

fn plan_dca(candles: Vec<Candle>, config: DcaConfig) -> Result<DcaPlanOutput, String> {
    if candles.len() < 60 {
        return Err("DCA cần tối thiểu 60 nến đã đóng để đánh giá EMA50, ATR14 và xu hướng.".to_string());
    }

    let average_entry = dec(&config.average_entry_price, "average_entry_price")?;
    let current_quantity = dec(&config.current_quantity, "current_quantity")?;
    let budget = dec(&config.budget_usdt, "budget_usdt")?;
    let fee = dec(&config.fee_rate, "fee_rate")?;
    let min_order = dec(&config.min_order_usdt, "min_order_usdt")?;

    if average_entry <= ZERO || current_quantity <= ZERO || budget <= ZERO || min_order <= ZERO {
        return Err("Giá vốn, số lượng nắm giữ, ngân sách và lệnh tối thiểu phải lớn hơn 0.".to_string());
    }
    if fee < ZERO || fee >= dec("0.1", "fee ceiling")? {
        return Err("fee_rate phải nằm trong [0, 0.1).".to_string());
    }
    if config.max_levels == 0 || config.max_levels > 20 {
        return Err("max_levels phải nằm trong khoảng 1 đến 20.".to_string());
    }
    if budget < min_order {
        return Err(format!("Ngân sách DCA phải ít nhất bằng lệnh tối thiểu {min_order} USDT."));
    }

    let (_opens, highs, lows, closes) = parse_candles(&candles)?;
    let indicators = calculate_indicators(&highs, &lows, &closes);
    let last_index = closes.len() - 1;
    let current = dec_from_f64(closes[last_index], "current_close")?;
    let atr_f64 = indicators.atr[last_index]
        .ok_or_else(|| "Không đủ dữ liệu để tính ATR14.".to_string())?;
    let atr = dec_from_f64(atr_f64, "atr14")?;
    let ema20 = indicators.ema_fast[last_index];
    let ema50 = indicators.ema_slow[last_index];
    let rsi = indicators.rsi[last_index];

    if current <= ZERO || atr <= ZERO {
        return Err("Giá hiện tại hoặc ATR14 không hợp lệ.".to_string());
    }

    let hundred = dec("100", "hundred")?;
    let atr_pct = atr / current;
    let min_spacing = dec("0.0075", "minimum DCA spacing")?;
    let max_spacing = dec("0.04", "maximum DCA spacing")?;
    let mut spacing_pct = atr_pct * dec("0.85", "ATR spacing multiple")?;
    if spacing_pct < min_spacing { spacing_pct = min_spacing; }
    if spacing_pct > max_spacing { spacing_pct = max_spacing; }

    let min_depth = dec("0.04", "minimum DCA depth")?;
    let max_depth_cap = dec("0.18", "maximum DCA depth")?;
    let mut max_depth = atr_pct * dec("6", "ATR depth multiple")?;
    if max_depth < min_depth { max_depth = min_depth; }
    if max_depth > max_depth_cap { max_depth = max_depth_cap; }

    let ratio = (max_depth / spacing_pct).ceil();
    let mut desired_levels: usize = ratio.to_string().parse().unwrap_or(1);
    desired_levels = desired_levels.max(1).min(config.max_levels).min(20);
    while desired_levels > 1 && min_order * Decimal::from(desired_levels as u64) > budget {
        desired_levels -= 1;
    }
    if min_order * Decimal::from(desired_levels as u64) > budget {
        return Err("Ngân sách không đủ tạo một tầng mua tối thiểu.".to_string());
    }

    // Every planned level must be below both the live reference price and
    // the user's current average entry. The 0.5% entry discount is a floor,
    // not a prediction that price will reach the level.
    let entry_ceiling = average_entry * (ONE - dec("0.005", "entry discount")?);
    let anchor = current.min(entry_ceiling);
    let floor_price = anchor * (ONE - max_depth);
    let minimum_gap = anchor * spacing_pct * dec("0.55", "minimum level gap")?;
    let mut support_candidates: Vec<Decimal> = Vec::new();

    // Recent local swing lows provide candidate demand zones. A small ATR
    // offset places a limit zone slightly above the low rather than assuming
    // the exact wick low will necessarily trade.
    for i in 2..(lows.len().saturating_sub(2)) {
        let low_i = dec_from_f64(lows[i], "swing_low")?;
        if lows[i] <= lows[i - 1]
            && lows[i] <= lows[i - 2]
            && lows[i] <= lows[i + 1]
            && lows[i] <= lows[i + 2]
            && low_i < anchor
        {
            let candidate = low_i + atr * dec("0.10", "support buffer")?;
            if candidate < anchor && candidate >= floor_price {
                support_candidates.push(candidate);
            }
        }
    }
    support_candidates.sort_by(|a, b| b.cmp(a));
    support_candidates.dedup_by(|a, b| (*a - *b).abs() < minimum_gap);

    let mut raw_levels: Vec<(Decimal, String)> = Vec::new();
    let mut previous_price = anchor;
    let minimum_distance = (anchor * spacing_pct).max(minimum_gap);

    for step in 1..=desired_levels {
        let step_decimal = Decimal::from(step as u64);
        let fallback = anchor * (ONE - spacing_pct * step_decimal);
        if fallback < floor_price { break; }

        let support = support_candidates.iter().find(|candidate| {
            let distance = (**candidate - fallback).abs();
            **candidate < previous_price - minimum_gap
                && distance <= atr * dec("0.70", "support matching tolerance").unwrap()
                && !raw_levels.iter().any(|(used, _)| (*used - **candidate).abs() < minimum_gap)
        });

        let (candidate, source) = if let Some(level) = support {
            (*level, "recent_swing_low".to_string())
        } else {
            (fallback, "ATR_volatility_ladder".to_string())
        };

        let mut price = candidate;
        if price >= previous_price - minimum_gap {
            price = previous_price - minimum_distance;
        }
        if price <= floor_price || price <= ZERO {
            break;
        }
        raw_levels.push((price, source));
        previous_price = price;
    }

    if raw_levels.is_empty() {
        return Err("Không tạo được vùng mua thấp hơn giá vốn trong độ sâu rủi ro cho phép.".to_string());
    }

    // Ensure available cash funds every planned order at or above the
    // configured minimum; allocate the remaining budget progressively more
    // heavily to deeper levels without exponential martingale sizing.
    let actual_levels = raw_levels.len();
    let base_total = min_order * Decimal::from(actual_levels as u64);
    let remainder = budget - base_total;
    let weight_sum = Decimal::from((actual_levels * (actual_levels + 1) / 2) as u64);
    let mut allocated_total = ZERO;
    let mut added_quantity = ZERO;
    let mut added_cost = ZERO;
    let mut levels: Vec<DcaLevelOutput> = Vec::with_capacity(actual_levels);

    for (index, (price, source)) in raw_levels.iter().enumerate() {
        let weight = Decimal::from((index + 1) as u64);
        let allocation = if index + 1 == actual_levels {
            budget - allocated_total
        } else {
            min_order + remainder * weight / weight_sum
        };
        let quantity = allocation / (*price * (ONE + fee));
        let notional = quantity * *price;
        let buy_fee = notional * fee;
        let actual_cost = notional + buy_fee;
        allocated_total += actual_cost;
        added_quantity += quantity;
        added_cost += actual_cost;

        let cumulative_quantity = current_quantity + added_quantity;
        let projected_average = (average_entry * current_quantity + added_cost) / cumulative_quantity;
        levels.push(DcaLevelOutput {
            level: index + 1,
            price: f64_from_dec(*price),
            allocation_usdt: f64_from_dec(actual_cost),
            estimated_quantity: f64_from_dec(quantity),
            estimated_buy_fee: f64_from_dec(buy_fee),
            cumulative_quantity: f64_from_dec(cumulative_quantity),
            projected_average_price_including_new_fees: f64_from_dec(projected_average),
            discount_from_average_entry_pct: f64_from_dec((ONE - *price / average_entry) * hundred),
            discount_from_current_market_pct: f64_from_dec((ONE - *price / current) * hundred),
            price_source: source.clone(),
        });
    }

    let planned_budget = allocated_total;
    let projected_average = (average_entry * current_quantity + added_cost) / (current_quantity + added_quantity);
    let current_cost = average_entry * current_quantity;
    let atr_pct_float = f64_from_dec(atr_pct * hundred);
    let current_price_float = f64_from_dec(current);
    let ema20_value = ema20;
    let ema50_value = ema50;
    let rsi_value = rsi;

    let strong_downtrend = match (ema20_value, ema50_value) {
        (Some(fast), Some(slow)) => current_price_float < slow && fast < slow,
        _ => false,
    };
    let extreme_volatility = atr_pct_float >= 6.0;
    let deeply_oversold = rsi_value.map(|value| value <= 25.0).unwrap_or(false);
    let trend_state = if strong_downtrend {
        "strong_downtrend"
    } else if ema20_value.zip(ema50_value).map(|(fast, slow)| fast > slow).unwrap_or(false) {
        "uptrend_or_recovery"
    } else {
        "mixed_or_sideways"
    };
    let (execution_gate, gate_reason) = if strong_downtrend {
        (
            "WAIT_FOR_TREND_STABILIZATION",
            "Giá dưới EMA50 và EMA20 dưới EMA50; chỉ xem các mức là vùng quan sát, chờ xu hướng ổn định."
        )
    } else if extreme_volatility {
        (
            "WAIT_FOR_VOLATILITY_COOLDOWN",
            "ATR14 đang vượt 6% giá; biến động quá lớn, cần chờ biên độ dịu lại."
        )
    } else if deeply_oversold {
        (
            "WAIT_FOR_RSI_RECOVERY",
            "RSI14 không quá 25; chờ dấu hiệu ổn định thay vì tự động mua khi thị trường rơi mạnh."
        )
    } else {
        (
            "MANUAL_REVIEW_ONLY",
            "Các tầng mua chỉ là kế hoạch có điều kiện; kiểm tra thanh khoản, sự kiện và ngân sách trước khi tự đặt lệnh."
        )
    };

    Ok(DcaPlanOutput {
        engine: "rust".to_string(),
        engine_version: env!("CARGO_PKG_VERSION").to_string(),
        current_market_price: current_price_float,
        average_entry_price: f64_from_dec(average_entry),
        current_quantity: f64_from_dec(current_quantity),
        current_position_cost_estimate: f64_from_dec(current_cost),
        budget_usdt: f64_from_dec(budget),
        planned_budget_usdt: f64_from_dec(planned_budget),
        remaining_budget_usdt: f64_from_dec(budget - planned_budget),
        atr14: f64_from_dec(atr),
        atr_pct: atr_pct_float,
        ema20: ema20_value,
        ema50: ema50_value,
        rsi14: rsi_value,
        trend_state: trend_state.to_string(),
        execution_gate: execution_gate.to_string(),
        execution_gate_reason: gate_reason.to_string(),
        dynamic_spacing_pct: f64_from_dec(spacing_pct * hundred),
        max_planned_depth_pct: f64_from_dec(max_depth * hundred),
        number_of_levels: levels.len(),
        levels,
        projected_average_price_after_all_levels: f64_from_dec(projected_average),
        warning: "Đây là kế hoạch tham khảo, không phải lệnh OKX. Chưa làm tròn theo tickSz/lotSz/minSz của từng công cụ; không được sao chép thành lệnh thật khi chưa kiểm tra metadata, phí thực tế và thanh khoản. DCA không bảo đảm có lãi và có thể làm tăng khoản lỗ.".to_string(),
    })
}

#[pyfunction]
fn plan_dca_json(candles_json: &str, config_json: &str) -> PyResult<String> {
    let candles: Vec<Candle> = serde_json::from_str(candles_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid DCA candles JSON: {err}")))?;
    let config: DcaConfig = serde_json::from_str(config_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid DCA config JSON: {err}")))?;
    let result = plan_dca(candles, config).map_err(PyValueError::new_err)?;
    serde_json::to_string(&result)
        .map_err(|err| PyValueError::new_err(format!("Cannot serialize DCA plan: {err}")))
}



#[derive(Debug, Clone, Deserialize)]
#[serde(default)]
struct PortfolioBrainConfig {
    available_cash: String,
    fee_rate: String,
    max_deploy_pct: String,
    grid_levels: usize,
    darvas_lookback: usize,
    average_entry_price: String,
    current_quantity: String,
    dca_budget_usdt: String,
    min_order_usdt: String,
    max_dca_levels: usize,
}

impl Default for PortfolioBrainConfig {
    fn default() -> Self {
        Self {
            available_cash: "1000".to_string(),
            fee_rate: "0.001".to_string(),
            max_deploy_pct: "0.50".to_string(),
            grid_levels: 5,
            darvas_lookback: 20,
            average_entry_price: "0".to_string(),
            current_quantity: "0".to_string(),
            dca_budget_usdt: "0".to_string(),
            min_order_usdt: "10".to_string(),
            max_dca_levels: 12,
        }
    }
}

#[derive(Debug, Clone, Serialize)]
struct DarvasOutput {
    status: String,
    lookback_bars: usize,
    box_high: Option<f64>,
    box_low: Option<f64>,
    breakout_up: bool,
    breakout_down: bool,
    volume_confirmed: bool,
    trigger_price: Option<f64>,
    invalidation_price: Option<f64>,
    measured_target_price: Option<f64>,
    allocated_budget_usdt: f64,
    reason: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct GridRungOutput {
    level: usize,
    buy_price: f64,
    take_profit_price: f64,
    allocation_usdt: f64,
    estimated_quantity_before_exchange_rounding: f64,
    estimated_net_edge_after_fees_pct: f64,
}

#[derive(Debug, Clone, Serialize)]
struct GridPlanOutput {
    status: String,
    reason: String,
    range_high: Option<f64>,
    range_low: Option<f64>,
    spacing_usdt: Option<f64>,
    grid_budget_usdt: f64,
    buy_rungs: Vec<GridRungOutput>,
    sell_levels_above_market: Vec<f64>,
    warning: String,
}

#[derive(Debug, Clone, Serialize)]
struct PortfolioCapitalOutput {
    available_cash_usdt: f64,
    max_deploy_pct: f64,
    deployment_cap_usdt: f64,
    primary_strategy_budget_usdt: f64,
    dca_budget_cap_usdt: f64,
    dca_budget_planned_usdt: f64,
    earmarked_budget_usdt: f64,
    unallocated_reserve_usdt: f64,
}

#[derive(Debug, Clone, Serialize)]
struct PortfolioBrainOutput {
    engine: String,
    engine_version: String,
    brain_version: String,
    current_price: f64,
    selected_strategy: String,
    overall_gate: String,
    decision_reason: String,
    quant: QuantModelOutput,
    darvas: DarvasOutput,
    grid: GridPlanOutput,
    dca: Option<DcaPlanOutput>,
    capital: PortfolioCapitalOutput,
    safety_notes: Vec<String>,
}

fn evaluate_portfolio_brain(
    candles: Vec<Candle>,
    config: PortfolioBrainConfig,
) -> Result<PortfolioBrainOutput, String> {
    if candles.len() < 60 {
        return Err("Portfolio brain cần tối thiểu 60 nến đã đóng.".to_string());
    }

    let available_cash = dec(&config.available_cash, "available_cash")?;
    let fee = dec(&config.fee_rate, "fee_rate")?;
    let max_deploy_pct = dec(&config.max_deploy_pct, "max_deploy_pct")?;
    let requested_dca_budget = dec(&config.dca_budget_usdt, "dca_budget_usdt")?;
    let min_order = dec(&config.min_order_usdt, "min_order_usdt")?;
    let average_entry = dec(&config.average_entry_price, "average_entry_price")?;
    let current_quantity = dec(&config.current_quantity, "current_quantity")?;

    if available_cash <= ZERO {
        return Err("available_cash phải lớn hơn 0.".to_string());
    }
    if fee < ZERO || fee >= dec("0.1", "fee ceiling")? {
        return Err("fee_rate phải nằm trong [0, 0.1).".to_string());
    }
    if max_deploy_pct <= ZERO || max_deploy_pct > dec("0.75", "deployment ceiling")? {
        return Err("max_deploy_pct phải nằm trong (0, 0.75]; tối thiểu 25% tiền mặt được giữ ngoài ngân sách chiến lược.".to_string());
    }
    if config.grid_levels < 2 || config.grid_levels > 10 {
        return Err("grid_levels phải nằm trong khoảng 2 đến 10.".to_string());
    }
    if config.darvas_lookback < 10 || config.darvas_lookback > 50 {
        return Err("darvas_lookback phải nằm trong khoảng 10 đến 50.".to_string());
    }
    if config.max_dca_levels == 0 || config.max_dca_levels > 20 {
        return Err("max_dca_levels phải nằm trong khoảng 1 đến 20.".to_string());
    }
    if min_order <= ZERO || requested_dca_budget < ZERO {
        return Err("min_order_usdt phải dương và dca_budget_usdt không được âm.".to_string());
    }
    let dca_position_configured = average_entry > ZERO && current_quantity > ZERO;
    if (average_entry > ZERO) != (current_quantity > ZERO) {
        return Err("DCA cần nhập đồng thời cả average_entry_price và current_quantity; nếu chưa có vị thế, để cả hai bằng 0.".to_string());
    }
    if requested_dca_budget > ZERO && !dca_position_configured {
        return Err("Chỉ nhập dca_budget_usdt khi đã khai báo giá vốn và số lượng vị thế hiện tại.".to_string());
    }

    let (_opens, highs, lows, closes) = parse_candles(&candles)?;
    let volumes: Vec<f64> = candles.iter().map(|candle| {
        candle.volume.as_deref()
            .and_then(|raw| raw.parse::<f64>().ok())
            .filter(|value| value.is_finite() && *value >= 0.0)
            .unwrap_or(0.0)
    }).collect();
    let base = calculate_indicators(&highs, &lows, &closes);
    let advanced = calculate_advanced_indicators(&highs, &lows, &closes, &volumes);
    let last = closes.len() - 1;
    let quant = evaluate_quant_model_at(last, &candles, &closes, &base, &advanced, dca_position_configured);
    let current = closes[last];
    let atr = base.atr[last].unwrap_or(current * 0.01);
    let atr_pct = if current > 0.0 { atr / current * 100.0 } else { 100.0 };
    let adx = advanced.adx14[last].unwrap_or(100.0);
    let volume_ratio = advanced.volume_ratio20[last].unwrap_or(0.0);

    // Darvas uses only the prior completed bars; the current bar can trigger a
    // breakout but cannot expand the box used to validate that breakout.
    let lookback = config.darvas_lookback;
    let mut darvas = if last >= lookback {
        let start = last - lookback;
        let box_high = highs[start..last].iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let box_low = lows[start..last].iter().copied().fold(f64::INFINITY, f64::min);
        let breakout_up = current > box_high;
        let breakout_down = current < box_low;
        let volume_confirmed = volume_ratio >= 1.20;
        let confirmed_up = breakout_up
            && volume_confirmed
            && quant.composite_score >= 35.0
            && quant.confidence_pct >= 55.0
            && quant.regime == "bull_trend"
            && atr_pct < 6.0;
        let status = if confirmed_up {
            "CONFIRMED_UP_BREAKOUT"
        } else if breakout_up {
            "UNCONFIRMED_UP_BREAKOUT"
        } else if breakout_down {
            "DOWNSIDE_BREAKDOWN"
        } else {
            "INSIDE_DARVAS_BOX"
        };
        let trigger = if breakout_up { Some(box_high) } else { None };
        let invalidation = if confirmed_up {
            Some((box_high - atr).max(box_low).min(current - atr * 0.1))
        } else {
            None
        };
        let target = invalidation.map(|stop| current + 2.0 * (current - stop).max(atr * 0.5));
        let reason = if confirmed_up {
            "Phá vỡ đỉnh hộp giá có xác nhận khối lượng và Quant; vẫn cần kiểm tra spread, slippage và rủi ro gap."
        } else if breakout_up {
            "Giá vượt hộp Darvas nhưng chưa đủ đồng thuận/khối lượng/xu hướng; không xem là tín hiệu mua đã xác nhận."
        } else if breakout_down {
            "Giá phá đáy hộp Darvas; Spot không mở vị thế short, ưu tiên bảo toàn vốn và đánh giá lại DCA."
        } else {
            "Giá vẫn nằm trong hộp Darvas; chờ phá vỡ có xác nhận thay vì đoán hướng."
        };
        DarvasOutput {
            status: status.to_string(),
            lookback_bars: lookback,
            box_high: Some(box_high),
            box_low: Some(box_low),
            breakout_up,
            breakout_down,
            volume_confirmed,
            trigger_price: trigger,
            invalidation_price: invalidation,
            measured_target_price: target,
            allocated_budget_usdt: 0.0,
            reason: reason.to_string(),
        }
    } else {
        DarvasOutput {
            status: "INSUFFICIENT_HISTORY".to_string(),
            lookback_bars: lookback,
            box_high: None,
            box_low: None,
            breakout_up: false,
            breakout_down: false,
            volume_confirmed: false,
            trigger_price: None,
            invalidation_price: None,
            measured_target_price: None,
            allocated_budget_usdt: 0.0,
            reason: "Chưa đủ nến trước đó để dựng hộp Darvas.".to_string(),
        }
    };

    let deployment_cap = available_cash * max_deploy_pct;
    let range_regime = quant.regime == "range_or_transition"
        || quant.regime == "warming_up_or_range";
    let grid_eligible = range_regime
        && !matches!(quant.regime.as_str(), "high_volatility" | "bear_trend")
        && adx < 25.0
        && atr_pct < 6.0
        && quant.confidence_pct >= 45.0;
    let grid_spacing = (atr * 1.20).max(current * (f64_from_dec(fee) * 2.0 + 0.003));
    let grid_budget_candidate = if grid_eligible {
        f64_from_dec(deployment_cap) * 0.60
    } else {
        0.0
    };
    let mut grid_rungs = Vec::new();
    let mut sell_levels = Vec::new();
    let mut range_high = None;
    let mut range_low = None;
    let mut grid_status = "BLOCKED_BY_MARKET_REGIME".to_string();
    let mut grid_reason = "Grid chỉ được bật khi Quant nhận diện thị trường đi ngang, ADX dưới 25 và ATR không quá 6%.".to_string();
    let mut grid_budget = 0.0;

    if last >= lookback && grid_eligible {
        let start = last - lookback;
        let high = highs[start..last].iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let low = lows[start..last].iter().copied().fold(f64::INFINITY, f64::min);
        range_high = Some(high);
        range_low = Some(low);
        let max_rungs_by_minimum = if min_order > ZERO {
            (deployment_cap * dec("0.60", "grid allocation")? / min_order)
                .floor().to_string().parse::<usize>().unwrap_or(0)
        } else { 0 };
        let rung_limit = config.grid_levels.min(max_rungs_by_minimum);
        if high - low < grid_spacing * 2.0 || rung_limit == 0 {
            grid_status = "NO_VALID_GRID_WIDTH_OR_BUDGET".to_string();
            grid_reason = "Biên độ hộp hoặc ngân sách không đủ để tạo lưới có khoảng cách vượt phí và giá trị lệnh tối thiểu.".to_string();
        } else {
            let candidate_budget = grid_budget_candidate;
            for level in 1..=config.grid_levels {
                let buy = current - grid_spacing * level as f64;
                let take_profit = buy + grid_spacing;
                if buy > low && take_profit <= high && buy > 0.0 && grid_rungs.len() < rung_limit {
                    let edge = (take_profit * (1.0 - f64_from_dec(fee))
                        / (buy * (1.0 + f64_from_dec(fee))) - 1.0) * 100.0;
                    if edge > 0.0 {
                        grid_rungs.push((level, buy, take_profit, edge));
                    }
                }
                let sell = current + grid_spacing * level as f64;
                if sell < high {
                    sell_levels.push(sell);
                }
            }
            if grid_rungs.is_empty() {
                grid_status = "NO_BUY_RUNG_INSIDE_RANGE".to_string();
                grid_reason = "Không còn mức mua hợp lệ bên dưới giá hiện tại trong hộp giá.".to_string();
            } else {
                grid_budget = candidate_budget;
                let allocation = grid_budget / grid_rungs.len() as f64;
                let mut outputs = Vec::with_capacity(grid_rungs.len());
                for (level, buy, take_profit, edge) in grid_rungs {
                    let quantity = allocation / (buy * (1.0 + f64_from_dec(fee)));
                    outputs.push(GridRungOutput {
                        level,
                        buy_price: buy,
                        take_profit_price: take_profit,
                        allocation_usdt: allocation,
                        estimated_quantity_before_exchange_rounding: quantity,
                        estimated_net_edge_after_fees_pct: edge,
                    });
                }
                grid_status = "ACTIVE_RESEARCH_GRID".to_string();
                grid_reason = "Grid chỉ mô phỏng các rung mua thấp hơn giá và chốt lời ở rung kế tiếp; cần có tài sản cơ sở/khớp lệnh thực tế trước khi bán.".to_string();
                let grid_output = GridPlanOutput {
                    status: grid_status,
                    reason: grid_reason,
                    range_high,
                    range_low,
                    spacing_usdt: Some(grid_spacing),
                    grid_budget_usdt: grid_budget,
                    buy_rungs: outputs,
                    sell_levels_above_market: sell_levels,
                    warning: "Grid có rủi ro tích lũy tồn kho khi giá phá xuống khỏi vùng. Các mức chỉ là mô phỏng; phí maker/taker, spread, slippage, tickSz và lotSz chưa được xác minh.".to_string(),
                };
                let confirmed_breakout = darvas.status == "CONFIRMED_UP_BREAKOUT";
                let mut primary_budget = grid_budget;
                let mut decision = "GRID_RANGE_MARKET";
                let mut gate = "RESEARCH_GRID_ONLY";
                let mut reason = "Quant xếp thị trường vào vùng đi ngang; Grid là lớp chính, DCA chỉ là lớp phụ nếu có vị thế và còn ngân sách.".to_string();
                if confirmed_breakout {
                    primary_budget = 0.0;
                    decision = "DARVAS_BREAKOUT_WITH_QUANT_CONFIRMATION";
                    gate = "BREAKOUT_REVIEW_REQUIRED";
                    reason = "Darvas breakout đã xác nhận; dừng đề xuất grid mới và ưu tiên kiểm tra breakout theo Quant.".to_string();
                }
                return finalize_portfolio_brain(
                    candles, config, quant, darvas, grid_output, deployment_cap,
                    primary_budget, decision, gate, &reason, fee,
                    average_entry, current_quantity, requested_dca_budget, min_order,
                );
            }
        }
    }

    // Directional regimes turn the grid off. Darvas has priority when a
    // confirmed breakout exists; otherwise a Quant BUY can be considered.
    let confirmed_breakout = darvas.status == "CONFIRMED_UP_BREAKOUT";
    let (selected_strategy, overall_gate, decision_reason, primary_budget) =
        if quant.regime == "high_volatility" {
            ("DEFENSIVE_NO_NEW_ORDERS", "BLOCK_NEW_ORDERS_HIGH_VOLATILITY",
             "ATR quá cao; tạm khóa Grid và các đề xuất mua mới.", 0.0)
        } else if quant.regime == "bear_trend" {
            ("DEFENSIVE_WAIT_FOR_TREND", "BLOCK_NEW_ORDERS_DOWNTREND",
             "Xu hướng giảm; không mở Grid bắt đáy. DCA nếu có chỉ là kế hoạch chờ xác nhận.", 0.0)
        } else if confirmed_breakout {
            ("DARVAS_BREAKOUT_WITH_QUANT_CONFIRMATION", "BREAKOUT_REVIEW_REQUIRED",
             "Darvas breakout được xác nhận bởi khối lượng và Quant; chờ kiểm tra rủi ro trước khi hành động.",
             f64_from_dec(deployment_cap) * 0.60)
        } else if quant.regime == "bull_trend" && quant.action == "BUY" {
            ("QUANT_TREND_FOLLOWING", "QUANT_ENTRY_REVIEW_REQUIRED",
             "Quant xác nhận xu hướng tăng; Darvas chưa xác nhận breakout mới.", f64_from_dec(deployment_cap) * 0.60)
        } else {
            ("WAIT_FOR_CONFIRMATION", "NO_STRATEGY_ENTRY",
             "Chưa có breakout hoặc tín hiệu xu hướng đủ điều kiện; giữ phần lớn vốn ở trạng thái dự trữ.", 0.0)
        };

    darvas.allocated_budget_usdt = if confirmed_breakout { primary_budget } else { 0.0 };
    let grid_output = GridPlanOutput {
        status: grid_status,
        reason: grid_reason,
        range_high,
        range_low,
        spacing_usdt: if grid_spacing.is_finite() { Some(grid_spacing) } else { None },
        grid_budget_usdt: grid_budget,
        buy_rungs: Vec::new(),
        sell_levels_above_market: Vec::new(),
        warning: "Grid đang bị tắt vì chế độ thị trường không phù hợp hoặc chưa đủ dữ liệu. Không sử dụng lưới trung bình giá trong downtrend/high volatility.".to_string(),
    };

    finalize_portfolio_brain(
        candles, config, quant, darvas, grid_output, deployment_cap,
        primary_budget, selected_strategy, overall_gate, decision_reason, fee,
        average_entry, current_quantity, requested_dca_budget, min_order,
    )
}

fn finalize_portfolio_brain(
    candles: Vec<Candle>,
    config: PortfolioBrainConfig,
    quant: QuantModelOutput,
    darvas: DarvasOutput,
    grid: GridPlanOutput,
    deployment_cap: Decimal,
    primary_budget: f64,
    selected_strategy: &str,
    overall_gate: &str,
    decision_reason: &str,
    fee: Decimal,
    average_entry: Decimal,
    current_quantity: Decimal,
    requested_dca_budget: Decimal,
    min_order: Decimal,
) -> Result<PortfolioBrainOutput, String> {
    let deploy = f64_from_dec(deployment_cap);
    let dca_capacity = (deploy - primary_budget).max(0.0);
    let effective_dca_budget = f64_from_dec(requested_dca_budget).min(dca_capacity);
    let dca = if average_entry > ZERO && current_quantity > ZERO && effective_dca_budget >= f64_from_dec(min_order) {
        let dca_config = DcaConfig {
            average_entry_price: average_entry.to_string(),
            current_quantity: current_quantity.to_string(),
            budget_usdt: effective_dca_budget.to_string(),
            fee_rate: fee.to_string(),
            min_order_usdt: min_order.to_string(),
            max_levels: config.max_dca_levels,
        };
        Some(plan_dca(candles.clone(), dca_config)?)
    } else {
        None
    };
    let dca_planned = dca.as_ref().map(|plan| plan.planned_budget_usdt).unwrap_or(0.0);
    let earmarked = (primary_budget + dca_planned).min(deploy);
    let cash = f64_from_dec(dec(&config.available_cash, "available_cash")?);
    let reserve = (cash - earmarked).max(0.0);
    let current_price = candles.last()
        .and_then(|candle| candle.close.parse::<f64>().ok())
        .ok_or_else(|| "Không đọc được giá đóng cửa cuối cùng.".to_string())?;
    let mut safety_notes = vec![
        "Đây là bộ điều phối nghiên cứu; không gửi lệnh và không đọc số dư/vị thế riêng tư OKX.".to_string(),
        "Grid, Darvas và DCA đều có thể chịu thua lỗ; không có chiến lược nào bảo đảm lợi nhuận.".to_string(),
        "Tổng ngân sách được giới hạn bởi max_deploy_pct; phần còn lại giữ làm dự trữ.".to_string(),
        "Cần kiểm tra tickSz, lotSz, minSz, phí thực tế, spread, slippage và thanh khoản trước mọi lệnh.".to_string(),
    ];
    if let Some(plan) = &dca {
        if plan.execution_gate != "MANUAL_REVIEW_ONLY" {
            safety_notes.push(format!("DCA đang bị cổng an toàn chặn: {}.", plan.execution_gate));
        }
    }
    Ok(PortfolioBrainOutput {
        engine: "rust".to_string(),
        engine_version: env!("CARGO_PKG_VERSION").to_string(),
        brain_version: "hybrid_grid_darvas_dca_quant_v1".to_string(),
        current_price,
        selected_strategy: selected_strategy.to_string(),
        overall_gate: overall_gate.to_string(),
        decision_reason: decision_reason.to_string(),
        quant,
        darvas,
        grid,
        dca,
        capital: PortfolioCapitalOutput {
            available_cash_usdt: cash,
            max_deploy_pct: f64_from_dec(dec(&config.max_deploy_pct, "max_deploy_pct")?),
            deployment_cap_usdt: deploy,
            primary_strategy_budget_usdt: primary_budget,
            dca_budget_cap_usdt: dca_capacity,
            dca_budget_planned_usdt: dca_planned,
            earmarked_budget_usdt: earmarked,
            unallocated_reserve_usdt: reserve,
        },
        safety_notes,
    })
}

#[pyfunction]
fn portfolio_brain_json(candles_json: &str, config_json: &str) -> PyResult<String> {
    let candles: Vec<Candle> = serde_json::from_str(candles_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid portfolio candles JSON: {err}")))?;
    let config: PortfolioBrainConfig = serde_json::from_str(config_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid portfolio config JSON: {err}")))?;
    let result = evaluate_portfolio_brain(candles, config).map_err(PyValueError::new_err)?;
    serde_json::to_string(&result)
        .map_err(|err| PyValueError::new_err(format!("Cannot serialize portfolio brain: {err}")))
}


#[derive(Debug, Clone, Deserialize)]
struct AccountAssetCandidate {
    instrument: String,
    current_price: f64,
    quant_score: f64,
    confidence_pct: f64,
    regime: String,
    action: String,
    selected_strategy: String,
    overall_gate: String,
    darvas_status: String,
    darvas_trigger_price: Option<f64>,
    grid_status: String,
    grid_buy_levels: Vec<GridRungOutput>,
    average_entry_price: f64,
    current_quantity: f64,
    dca_execution_gate: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
struct AccountAllocationConfig {
    usdt_balance: String,
    fee_rate: String,
    max_deploy_pct: String,
    max_asset_pct: String,
}

#[derive(Debug, Clone, Serialize)]
struct AccountGridLevelOutput {
    level: usize,
    buy_price: f64,
    take_profit_price: f64,
    allocation_usdt: f64,
    estimated_quantity: f64,
    estimated_net_edge_after_fees_pct: f64,
}

#[derive(Debug, Clone, Serialize)]
struct AccountAssetRecommendation {
    instrument: String,
    strategy: String,
    status: String,
    risk_gate: String,
    quant_score: f64,
    confidence_pct: f64,
    regime: String,
    current_price: f64,
    allocation_usdt: f64,
    allocation_pct_of_usdt: f64,
    entry_reference_price: Option<f64>,
    estimated_quantity_before_exchange_rounding: f64,
    grid_levels: Vec<AccountGridLevelOutput>,
    dca_budget_usdt: f64,
    dca_gate: Option<String>,
    reason: String,
}

#[derive(Debug, Clone, Serialize)]
struct AccountAllocationOutput {
    engine: String,
    engine_version: String,
    allocation_model_version: String,
    available_usdt: f64,
    deployment_cap_usdt: f64,
    primary_strategy_budget_cap_usdt: f64,
    dca_reserve_budget_cap_usdt: f64,
    primary_strategy_allocated_usdt: f64,
    dca_budget_allocated_usdt: f64,
    total_allocated_usdt: f64,
    unallocated_usdt_reserve: f64,
    recommendations: Vec<AccountAssetRecommendation>,
    notes: Vec<String>,
}

fn allocate_account(
    candidates: Vec<AccountAssetCandidate>,
    config: AccountAllocationConfig,
) -> Result<AccountAllocationOutput, String> {
    let cash = dec(&config.usdt_balance, "usdt_balance")?;
    let fee = dec(&config.fee_rate, "fee_rate")?;
    let deploy_pct = dec(&config.max_deploy_pct, "max_deploy_pct")?;
    let asset_pct = dec(&config.max_asset_pct, "max_asset_pct")?;

    if cash < ZERO {
        return Err("usdt_balance không được âm.".to_string());
    }
    if fee < ZERO || fee >= dec("0.1", "fee ceiling")? {
        return Err("fee_rate phải nằm trong [0, 0.1).".to_string());
    }
    if deploy_pct <= ZERO || deploy_pct > dec("0.75", "deployment cap")? {
        return Err("max_deploy_pct phải nằm trong (0, 0.75].".to_string());
    }
    if asset_pct <= ZERO || asset_pct > dec("0.50", "asset cap")? {
        return Err("max_asset_pct phải nằm trong (0, 0.50].".to_string());
    }
    if candidates.is_empty() {
        return Err("Không có tài sản để phân bổ.".to_string());
    }
    for candidate in &candidates {
        if candidate.instrument.trim().is_empty()
            || !candidate.current_price.is_finite()
            || candidate.current_price <= 0.0
            || !candidate.quant_score.is_finite()
            || !candidate.confidence_pct.is_finite()
            || !candidate.average_entry_price.is_finite()
            || !candidate.current_quantity.is_finite()
            || candidate.average_entry_price < 0.0
            || candidate.current_quantity < 0.0
        {
            return Err("Dữ liệu candidate có giá trị rỗng, âm hoặc không hữu hạn.".to_string());
        }
    }

    let cash_f = f64_from_dec(cash);
    let deployment_cap = cash_f * f64_from_dec(deploy_pct);
    let dca_reserve_cap = deployment_cap * 0.20;
    let primary_cap = deployment_cap - dca_reserve_cap;
    let per_asset_cap = cash_f * f64_from_dec(asset_pct);
    let fee_f = f64_from_dec(fee);

    let mut weights: Vec<f64> = Vec::with_capacity(candidates.len());
    let mut eligible = Vec::with_capacity(candidates.len());
    for candidate in &candidates {
        let confidence_factor = (0.50 + candidate.confidence_pct.clamp(0.0, 100.0) / 200.0)
            .clamp(0.50, 1.0);
        let score_factor = (candidate.quant_score.max(0.0) / 100.0).clamp(0.0, 1.0);
        let is_blocked = candidate.regime == "bear_trend"
            || candidate.regime == "high_volatility"
            || candidate.overall_gate == "BLOCK_NEW_ORDERS_DOWNTREND"
            || candidate.overall_gate == "BLOCK_NEW_ORDERS_HIGH_VOLATILITY";
        let weight = if is_blocked {
            0.0
        } else if candidate.selected_strategy == "DARVAS_BREAKOUT_WITH_QUANT_CONFIRMATION"
            && candidate.darvas_status == "CONFIRMED_UP_BREAKOUT"
        {
            (0.55 + score_factor * 0.45) * confidence_factor
        } else if candidate.selected_strategy == "QUANT_TREND_FOLLOWING"
            && candidate.action == "BUY"
            && candidate.regime == "bull_trend"
            && candidate.quant_score >= 35.0
        {
            score_factor * confidence_factor
        } else if candidate.selected_strategy == "GRID_RANGE_MARKET"
            && candidate.grid_status == "ACTIVE_RESEARCH_GRID"
        {
            (0.30 + score_factor * 0.20) * confidence_factor
        } else {
            0.0
        };
        eligible.push(weight > 0.0);
        weights.push(weight);
    }

    // Allocate primary capital proportionally, iteratively redistributing
    // unused budget when an asset reaches its per-asset cash ceiling.
    let mut primary_allocations = vec![0.0_f64; candidates.len()];
    let mut remaining_primary = primary_cap;
    for _ in 0..candidates.len().saturating_add(1) {
        if remaining_primary <= 1e-8 { break; }
        let total_weight: f64 = weights.iter().enumerate()
            .filter(|(index, weight)| eligible[*index] && **weight > 0.0)
            .map(|(_, weight)| *weight)
            .sum();
        if total_weight <= 0.0 { break; }
        let mut distributed = 0.0;
        let mut capped_any = false;
        for index in 0..candidates.len() {
            if !eligible[index] || weights[index] <= 0.0 { continue; }
            let headroom = (per_asset_cap - primary_allocations[index]).max(0.0);
            let proposal = remaining_primary * weights[index] / total_weight;
            let addition = proposal.min(headroom);
            primary_allocations[index] += addition;
            distributed += addition;
            if addition + 1e-8 < proposal {
                eligible[index] = false;
                capped_any = true;
            }
        }
        if distributed <= 1e-8 { break; }
        remaining_primary = (remaining_primary - distributed).max(0.0);
        if !capped_any { break; }
    }

    // Reserve up to 20% of deployment capacity for existing holdings which
    // passed the DCA safety gate. Downtrends and high-volatility markets are
    // deliberately excluded from new DCA allocation.
    let mut dca_eligible: Vec<usize> = candidates.iter().enumerate()
        .filter(|(_, c)| {
            c.current_quantity > 0.0
                && c.average_entry_price > 0.0
                && c.dca_execution_gate.as_deref() == Some("MANUAL_REVIEW_ONLY")
                && c.regime != "bear_trend"
                && c.regime != "high_volatility"
        })
        .map(|(index, _)| index)
        .collect();
    let mut dca_allocations = vec![0.0_f64; candidates.len()];
    if !dca_eligible.is_empty() && dca_reserve_cap >= 10.0 {
        let per_holding = dca_reserve_cap / dca_eligible.len() as f64;
        if per_holding >= 10.0 {
            for index in dca_eligible.drain(..) {
                let remaining_asset_capacity =
                    (per_asset_cap - primary_allocations[index]).max(0.0);
                let allocation = per_holding.min(remaining_asset_capacity);
                if allocation >= 10.0 {
                    dca_allocations[index] = allocation;
                }
            }
        }
    }

    let mut recommendations = Vec::with_capacity(candidates.len());
    let mut primary_total = 0.0;
    let mut dca_total = 0.0;
    for (index, candidate) in candidates.iter().enumerate() {
        let allocation = primary_allocations[index];
        let dca_budget = dca_allocations[index];
        let (strategy, entry_price, reason) = if allocation <= 1e-8 {
            if candidate.regime == "high_volatility" {
                ("HOLD".to_string(), None, "ATR biến động cao: không cấp ngân sách mua mới.".to_string())
            } else if candidate.regime == "bear_trend" {
                ("HOLD".to_string(), None, "Xu hướng giảm: không cấp vốn Grid/Darvas/Quant mới.".to_string())
            } else {
                ("WAIT".to_string(), None, "Chưa đủ điều kiện hoặc tài sản khác có mức ưu tiên cao hơn.".to_string())
            }
        } else if candidate.selected_strategy == "GRID_RANGE_MARKET"
            && candidate.grid_status == "ACTIVE_RESEARCH_GRID"
        {
            let entry = candidate.grid_buy_levels.first()
                .map(|level| level.buy_price)
                .filter(|price| price.is_finite() && *price > 0.0);
            ("GRID".to_string(), entry, "Chia vốn theo các rung Grid; không dùng lệnh bán vượt tồn kho coin đang có.".to_string())
        } else if candidate.selected_strategy == "DARVAS_BREAKOUT_WITH_QUANT_CONFIRMATION"
            && candidate.darvas_status == "CONFIRMED_UP_BREAKOUT"
        {
            let entry = candidate.darvas_trigger_price
                .filter(|price| price.is_finite() && *price > 0.0)
                .or(Some(candidate.current_price));
            ("DARVAS".to_string(), entry, "Breakout được Quant xác nhận; mức kích hoạt là tham chiếu, cần kiểm tra giá hiện tại và slippage.".to_string())
        } else {
            ("QUANT_TREND".to_string(), Some(candidate.current_price), "Quant trend-following đủ điều kiện; giá hiện tại chỉ là tham chiếu lập kế hoạch.".to_string())
        };

        let mut grid_levels = Vec::new();
        let mut estimated_quantity = 0.0;
        if allocation > 1e-8 {
            if strategy == "GRID" && !candidate.grid_buy_levels.is_empty() {
                let original_weight_sum: f64 = candidate.grid_buy_levels.iter()
                    .map(|level| level.allocation_usdt.max(0.0))
                    .sum();
                for level in &candidate.grid_buy_levels {
                    let portion = if original_weight_sum > 0.0 {
                        allocation * level.allocation_usdt.max(0.0) / original_weight_sum
                    } else {
                        allocation / candidate.grid_buy_levels.len() as f64
                    };
                    let quantity = portion / (level.buy_price * (1.0 + fee_f));
                    estimated_quantity += quantity;
                    grid_levels.push(AccountGridLevelOutput {
                        level: level.level,
                        buy_price: level.buy_price,
                        take_profit_price: level.take_profit_price,
                        allocation_usdt: portion,
                        estimated_quantity: quantity,
                        estimated_net_edge_after_fees_pct: level.estimated_net_edge_after_fees_pct,
                    });
                }
            } else if let Some(entry) = entry_price {
                estimated_quantity = allocation / (entry * (1.0 + fee_f));
            }
        }
        primary_total += allocation;
        dca_total += dca_budget;
        recommendations.push(AccountAssetRecommendation {
            instrument: candidate.instrument.clone(),
            strategy,
            status: if allocation > 1e-8 { "RESEARCH_ALLOCATION" } else { "NO_NEW_ALLOCATION" }.to_string(),
            risk_gate: candidate.overall_gate.clone(),
            quant_score: candidate.quant_score,
            confidence_pct: candidate.confidence_pct,
            regime: candidate.regime.clone(),
            current_price: candidate.current_price,
            allocation_usdt: allocation,
            allocation_pct_of_usdt: if cash_f > 0.0 { allocation / cash_f * 100.0 } else { 0.0 },
            entry_reference_price: entry_price,
            estimated_quantity_before_exchange_rounding: estimated_quantity,
            grid_levels,
            dca_budget_usdt: dca_budget,
            dca_gate: candidate.dca_execution_gate.clone(),
            reason,
        });
    }

    let total_allocated = primary_total + dca_total;
    let reserve = (cash_f - total_allocated).max(0.0);
    Ok(AccountAllocationOutput {
        engine: "rust".to_string(),
        engine_version: env!("CARGO_PKG_VERSION").to_string(),
        allocation_model_version: "account_allocator_v1".to_string(),
        available_usdt: cash_f,
        deployment_cap_usdt: deployment_cap,
        primary_strategy_budget_cap_usdt: primary_cap,
        dca_reserve_budget_cap_usdt: dca_reserve_cap,
        primary_strategy_allocated_usdt: primary_total,
        dca_budget_allocated_usdt: dca_total,
        total_allocated_usdt: total_allocated,
        unallocated_usdt_reserve: reserve,
        recommendations,
        notes: vec![
            "Đây là đề xuất nghiên cứu dựa trên số dư do người dùng nhập, không phải số dư OKX đã xác thực.".to_string(),
            "Tối đa 75% USDT được đưa vào hạn mức triển khai; mô hình mặc định 50%, trong đó tối đa 20% hạn mức dành riêng cho DCA.".to_string(),
            "Mỗi tài sản có trần phân bổ độc lập; phần vốn không được cấp phát vẫn nằm trong USDT dự trữ.".to_string(),
            "Không tự bán coin đang nắm giữ; số lượng mua là ước tính trước khi làm tròn theo quy tắc sàn.".to_string(),
        ],
    })
}

#[pyfunction]
fn allocate_account_json(candidates_json: &str, config_json: &str) -> PyResult<String> {
    let candidates: Vec<AccountAssetCandidate> = serde_json::from_str(candidates_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid account candidates JSON: {err}")))?;
    let config: AccountAllocationConfig = serde_json::from_str(config_json)
        .map_err(|err| PyValueError::new_err(format!("Invalid account allocation config JSON: {err}")))?;
    let result = allocate_account(candidates, config).map_err(PyValueError::new_err)?;
    serde_json::to_string(&result)
        .map_err(|err| PyValueError::new_err(format!("Cannot serialize account allocation: {err}")))
}


#[pyfunction]
fn engine_version() -> String {
    env!("CARGO_PKG_VERSION").to_string()
}

#[pymodule]
fn _rust_engine(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(analyze_candles, m)?)?;
    m.add_function(wrap_pyfunction!(indicators_json, m)?)?;
    m.add_function(wrap_pyfunction!(evaluate_signal_json, m)?)?;
    m.add_function(wrap_pyfunction!(evaluate_position_signal_json, m)?)?;
    m.add_function(wrap_pyfunction!(exit_metrics, m)?)?;
    m.add_function(wrap_pyfunction!(minimum_exit_price_py, m)?)?;
    m.add_function(wrap_pyfunction!(exit_is_allowed_py, m)?)?;
    m.add_function(wrap_pyfunction!(plan_dca_json, m)?)?;
    m.add_function(wrap_pyfunction!(portfolio_brain_json, m)?)?;
    m.add_function(wrap_pyfunction!(allocate_account_json, m)?)?;
    m.add_function(wrap_pyfunction!(probability::probability_forecast_json, m)?)?;
    m.add_function(wrap_pyfunction!(reinforcement::train_reinforcement_model_json, m)?)?;
    m.add_function(wrap_pyfunction!(reinforcement::predict_reinforcement_json, m)?)?;
    m.add_function(wrap_pyfunction!(engine_version, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blocks_any_negative_pnl_even_if_tiny() {
        let (allowed, pnl, pct) = exit_is_allowed(
            dec("1", "q").unwrap(), dec("100", "entry").unwrap(),
            dec("0.1", "entry fee").unwrap(), dec("100.200000", "exit").unwrap(),
            dec("0.001", "fee").unwrap(), dec("1.5", "target").unwrap(),
        ).unwrap();
        assert!(!allowed);
        assert!(pnl < ZERO);
        assert!(pct < ZERO);
    }

    #[test]
    fn blocks_positive_return_below_profit_floor() {
        let (allowed, pnl, pct) = exit_is_allowed(
            dec("1", "q").unwrap(), dec("100", "entry").unwrap(),
            dec("0.1", "entry fee").unwrap(), dec("100.25", "exit").unwrap(),
            dec("0.001", "fee").unwrap(), dec("1.5", "target").unwrap(),
        ).unwrap();
        assert!(!allowed);
        assert!(pnl > ZERO);
        assert!(pct > ZERO && pct < dec("1.5", "target").unwrap());
    }

    #[test]
    fn computed_take_profit_clears_minimum_net_return() {
        let target = minimum_exit_price(
            dec("1", "q").unwrap(), dec("100", "entry").unwrap(),
            dec("0.1", "entry fee").unwrap(), dec("0.001", "fee").unwrap(),
            dec("1.5", "target").unwrap(),
        ).unwrap();
        let (_, pnl, pct) = exit_is_allowed(
            dec("1", "q").unwrap(), dec("100", "entry").unwrap(),
            dec("0.1", "entry fee").unwrap(), target,
            dec("0.001", "fee").unwrap(), dec("1.5", "target").unwrap(),
        ).unwrap();
        assert!(pnl > ZERO);
        assert!(pct >= dec("1.5", "target").unwrap());
    }

    #[test]
    fn close_position_refuses_minus_0000001_percent_loss() {
        let quantity = dec("1", "quantity").unwrap();
        let entry_price = dec("100", "entry").unwrap();
        let entry_fee = dec("0.1", "entry_fee").unwrap();
        let entry_cost = quantity * entry_price + entry_fee;
        let tiny_loss_pct = dec("-0.000001", "tiny loss pct").unwrap();
        let exit_price = (entry_cost + entry_cost * tiny_loss_pct / HUNDRED)
            / dec("0.999", "net sell multiplier").unwrap();

        let mut position = Some(Position {
            quantity,
            entry_price,
            entry_fee,
            entry_cost,
            stop_price: dec("95", "test stop").unwrap(),
            entry_timestamp: "2026-01-01T00:00:00Z".to_string(),
        });
        let mut cash = dec("500", "cash").unwrap();
        let initial_cash = cash;
        let mut total_fees = ZERO;
        let mut trades = Vec::new();

        let result = close_position(
            &mut position,
            &mut cash,
            &mut total_fees,
            &mut trades,
            exit_price,
            "2026-01-02T00:00:00Z",
            "test tiny loss",
            dec("0.001", "fee").unwrap(),
            dec("1.5", "profit floor").unwrap(),
            false,
        );

        assert!(result.is_err());
        assert!(position.is_some(), "losing position must remain open");
        assert_eq!(cash, initial_cash, "cash must not move on blocked sell");
        assert_eq!(total_fees, ZERO, "no exit fee is charged for a blocked sell");
        assert!(trades.is_empty(), "blocked sell must not enter the trade ledger");
    }

    #[test]
    fn protective_stop_fills_at_open_when_price_gaps_below_stop() {
        let fill = protective_stop_fill(
            dec("92", "open").unwrap(),
            dec("90", "low").unwrap(),
            dec("95", "stop").unwrap(),
        );
        assert_eq!(fill, Some(dec("92", "gap fill").unwrap()));
    }

    #[test]
    fn protective_stop_fills_at_stop_when_low_touches_without_gap() {
        let fill = protective_stop_fill(
            dec("100", "open").unwrap(),
            dec("94", "low").unwrap(),
            dec("95", "stop").unwrap(),
        );
        assert_eq!(fill, Some(dec("95", "stop fill").unwrap()));
    }

    #[test]
    fn protective_stop_does_not_fill_when_low_stays_above_stop() {
        let fill = protective_stop_fill(
            dec("100", "open").unwrap(),
            dec("96", "low").unwrap(),
            dec("95", "stop").unwrap(),
        );
        assert_eq!(fill, None);
    }

    #[test]
    fn protective_exit_can_realize_a_loss_but_ordinary_exit_cannot() {
        let quantity = dec("1", "quantity").unwrap();
        let entry_price = dec("100", "entry").unwrap();
        let entry_fee = dec("0.1", "entry fee").unwrap();
        let entry_cost = quantity * entry_price + entry_fee;
        let mut position = Some(Position {
            quantity,
            entry_price,
            entry_fee,
            entry_cost,
            stop_price: dec("95", "stop").unwrap(),
            entry_timestamp: "2026-01-01T00:00:00Z".to_string(),
        });
        let mut cash = dec("500", "cash").unwrap();
        let mut fees = ZERO;
        let mut trades = Vec::new();
        let result = close_position(
            &mut position, &mut cash, &mut fees, &mut trades,
            dec("94", "stop fill").unwrap(),
            "2026-01-02T00:00:00Z",
            "protective stop",
            dec("0.001", "fee").unwrap(),
            dec("1.5", "profit floor").unwrap(),
            true,
        );
        assert!(result.is_ok());
        assert!(position.is_none());
        assert_eq!(trades.len(), 1);
        assert!(trades[0].pnl_after_fees < 0.0);
        assert_eq!(trades[0].exit_reason, "protective stop");
    }

    #[test]
    fn ema_requires_full_warmup_period() {
        let values = vec![1.0, 2.0, 3.0, 4.0, 5.0];
        let result = ema(&values, 3);
        assert!(result[0].is_none());
        assert!(result[1].is_none());
        assert!(result[2].is_some());
    }

    fn synthetic_dca_candles(volatility: f64) -> Vec<Candle> {
        (0..160)
            .map(|i| {
                let close = 200.0 - (i as f64) * 0.12 + ((i as f64) * 0.37).sin() * 0.7;
                Candle {
                    timestamp: format!("2026-01-{:02}T00:00:00Z", (i % 28) + 1),
                    open: close.to_string(),
                    high: (close * (1.0 + volatility)).to_string(),
                    low: (close * (1.0 - volatility)).to_string(),
                    close: close.to_string(),
                    volume: Some("1000".to_string()),
                }
            })
            .collect()
    }

    fn test_dca_config() -> DcaConfig {
        DcaConfig {
            average_entry_price: "200".to_string(),
            current_quantity: "1".to_string(),
            budget_usdt: "200".to_string(),
            fee_rate: "0.001".to_string(),
            min_order_usdt: "10".to_string(),
            max_levels: 12,
        }
    }

    #[test]
    fn dca_levels_are_below_market_and_reduce_projected_average_cost() {
        let plan = plan_dca(synthetic_dca_candles(0.006), test_dca_config()).unwrap();
        assert!(plan.number_of_levels >= 1);
        assert!(plan.number_of_levels <= 12);
        assert!(plan.projected_average_price_after_all_levels < plan.average_entry_price);
        assert!(plan.planned_budget_usdt <= plan.budget_usdt + 0.0001);
        assert_eq!(plan.levels.len(), plan.number_of_levels);

        let mut previous = plan.current_market_price.min(plan.average_entry_price * 0.995);
        for level in &plan.levels {
            assert!(level.price < previous);
            assert!(level.price < plan.average_entry_price);
            assert!(level.allocation_usdt >= 10.0 - 0.0001);
            assert!(level.estimated_quantity > 0.0);
            previous = level.price;
        }
    }

    #[test]
    fn dca_level_count_and_spacing_adapt_to_market_volatility() {
        let calm = plan_dca(synthetic_dca_candles(0.004), test_dca_config()).unwrap();
        let volatile = plan_dca(synthetic_dca_candles(0.025), test_dca_config()).unwrap();

        assert!(volatile.dynamic_spacing_pct > calm.dynamic_spacing_pct);
        assert!(volatile.number_of_levels <= calm.number_of_levels);
        assert!(volatile.max_planned_depth_pct >= 4.0);
    }

    #[test]
    fn dca_rejects_budget_below_minimum_order() {
        let mut config = test_dca_config();
        config.budget_usdt = "5".to_string();
        assert!(plan_dca(synthetic_dca_candles(0.006), config).is_err());
    }


    fn model_test_candles(count: usize, slope: f64, range_fraction: f64) -> Vec<Candle> {
        (0..count).map(|i| {
            let close = 150.0 + slope * i as f64 + ((i as f64) * 0.31).sin() * 0.35;
            Candle {
                timestamp: format!("2026-01-{:02}T00:00:00Z", (i % 28) + 1),
                open: close.to_string(),
                high: (close * (1.0 + range_fraction)).to_string(),
                low: (close * (1.0 - range_fraction)).to_string(),
                close: close.to_string(),
                volume: Some((1000.0 + (i % 9) as f64 * 35.0).to_string()),
            }
        }).collect()
    }

    fn evaluate_test_model(candles: &[Candle], in_position: bool) -> QuantModelOutput {
        let (_, highs, lows, closes) = parse_candles(candles).unwrap();
        let volumes: Vec<f64> = candles.iter().map(|candle| {
            candle.volume.as_deref().unwrap().parse::<f64>().unwrap()
        }).collect();
        let base = calculate_indicators(&highs, &lows, &closes);
        let advanced = calculate_advanced_indicators(&highs, &lows, &closes, &volumes);
        evaluate_quant_model_at(
            closes.len() - 1, candles, &closes, &base, &advanced, in_position
        )
    }

    #[test]
    fn position_signal_blocks_sell_at_a_loss_and_allows_it_above_profit_floor() {
        let candles = model_test_candles(260, -0.22, 0.004);
        assert_eq!(evaluate_test_model(&candles, true).action, "SELL");
        let current_price = candles.last().unwrap().close.parse::<f64>().unwrap();
        let candles_json = format!(
            "[{}]",
            candles.iter().map(|item| format!(
                "{{\"timestamp\":\"{}\",\"open\":\"{}\",\"high\":\"{}\",\"low\":\"{}\",\"close\":\"{}\",\"volume\":\"{}\"}}",
                item.timestamp,
                item.open,
                item.high,
                item.low,
                item.close,
                item.volume.as_deref().unwrap_or("0"),
            )).collect::<Vec<String>>().join(",")
        );

        let loss_entry = current_price * 1.10;
        let loss_json = evaluate_position_signal_json(
            &candles_json, "1", &loss_entry.to_string(), "0.001", "1.5"
        ).unwrap();
        let loss_value: serde_json::Value = serde_json::from_str(&loss_json).unwrap();
        assert_eq!(loss_value["action"], "HOLD");

        let profitable_entry = current_price * 0.90;
        let profit_json = evaluate_position_signal_json(
            &candles_json, "1", &profitable_entry.to_string(), "0.001", "1.5"
        ).unwrap();
        let profit_value: serde_json::Value = serde_json::from_str(&profit_json).unwrap();
        assert_eq!(profit_value["action"], "SELL");
    }

    #[test]
    fn multi_factor_model_outputs_bounded_scores_and_diagnostics() {
        let candles = model_test_candles(260, 0.08, 0.006);
        let model = evaluate_test_model(&candles, false);

        assert!(model.composite_score >= -100.0 && model.composite_score <= 100.0);
        assert!(model.confidence_pct >= 0.0 && model.confidence_pct <= 100.0);
        assert!(model.ema200.is_some());
        assert!(model.macd_hist.is_some());
        assert!(model.adx14.is_some());
        assert!(model.version == "multi_factor_v1");
        assert!(model.action == "BUY" || model.action == "HOLD");
    }

    #[test]
    fn multi_factor_model_identifies_bearish_market_regime() {
        let candles = model_test_candles(260, -0.22, 0.004);
        let model = evaluate_test_model(&candles, false);

        assert_eq!(model.regime, "bear_trend");
        assert_eq!(model.risk_gate, "BLOCK_NEW_ENTRY_DOWNTREND");
        assert_eq!(model.action, "HOLD");
        assert!(model.factors.trend < 0.0);
        assert!(model.composite_score < 0.0);
    }

    #[test]
    fn multi_factor_model_blocks_entries_during_extreme_volatility() {
        let candles = model_test_candles(260, 0.08, 0.08);
        let model = evaluate_test_model(&candles, false);

        assert_eq!(model.regime, "high_volatility");
        assert_eq!(model.risk_gate, "BLOCK_NEW_ENTRY_HIGH_VOLATILITY");
        assert_eq!(model.action, "HOLD");
    }

    #[test]
    fn flat_market_does_not_create_a_directional_entry() {
        let candles: Vec<Candle> = (0..260).map(|i| Candle {
            timestamp: format!("2026-01-{:02}T00:00:00Z", (i % 28) + 1),
            open: "100".to_string(),
            high: "100.3".to_string(),
            low: "99.7".to_string(),
            close: "100".to_string(),
            volume: Some("1000".to_string()),
        }).collect();
        let model = evaluate_test_model(&candles, false);

        assert_eq!(model.action, "HOLD");
        assert!(model.composite_score.abs() < 10.0);
        assert_eq!(model.regime, "range_or_transition");
    }


    fn portfolio_test_config() -> PortfolioBrainConfig {
        PortfolioBrainConfig {
            available_cash: "200".to_string(),
            fee_rate: "0.001".to_string(),
            max_deploy_pct: "0.50".to_string(),
            grid_levels: 5,
            darvas_lookback: 20,
            average_entry_price: "0".to_string(),
            current_quantity: "0".to_string(),
            dca_budget_usdt: "0".to_string(),
            min_order_usdt: "10".to_string(),
            max_dca_levels: 12,
        }
    }

    #[test]
    fn hybrid_brain_confirms_darvas_only_with_quant_and_volume_confirmation() {
        let mut candles = model_test_candles(260, 0.25, 0.002);
        let last = candles.len() - 1;
        let previous_close = candles[last - 1].close.parse::<f64>().unwrap();
        let breakout = previous_close + 10.0;
        candles[last].open = breakout.to_string();
        candles[last].close = breakout.to_string();
        candles[last].high = (breakout + 0.4).to_string();
        candles[last].low = (breakout - 0.4).to_string();
        candles[last].volume = Some("5000".to_string());

        let result = evaluate_portfolio_brain(candles, portfolio_test_config()).unwrap();
        assert_eq!(result.darvas.status, "CONFIRMED_UP_BREAKOUT");
        assert_eq!(result.selected_strategy, "DARVAS_BREAKOUT_WITH_QUANT_CONFIRMATION");
        assert!(result.darvas.trigger_price.is_some());
        assert!(result.darvas.invalidation_price.unwrap() < result.current_price);
        assert!(result.capital.earmarked_budget_usdt <= result.capital.deployment_cap_usdt + 1e-8);
    }

    #[test]
    fn hybrid_brain_keeps_dca_inside_the_shared_cash_deployment_cap() {
        let candles = model_test_candles(160, -0.22, 0.006);
        let mut config = portfolio_test_config();
        config.average_entry_price = "200".to_string();
        config.current_quantity = "1".to_string();
        config.dca_budget_usdt = "150".to_string();

        let result = evaluate_portfolio_brain(candles, config).unwrap();
        assert_eq!(result.quant.regime, "bear_trend");
        assert_eq!(result.selected_strategy, "DEFENSIVE_WAIT_FOR_TREND");
        let dca = result.dca.unwrap();
        assert_eq!(dca.execution_gate, "WAIT_FOR_TREND_STABILIZATION");
        assert!(dca.budget_usdt <= 100.0 + 1e-8);
        assert!(result.capital.earmarked_budget_usdt <= result.capital.deployment_cap_usdt + 1e-8);
        assert!(result.capital.unallocated_reserve_usdt >= 100.0 - 1e-8);
    }

    #[test]
    fn hybrid_brain_rejects_deploy_budget_above_seventy_five_percent() {
        let mut config = portfolio_test_config();
        config.max_deploy_pct = "0.80".to_string();
        let candles = model_test_candles(100, 0.0, 0.004);
        assert!(evaluate_portfolio_brain(candles, config).is_err());
    }


    fn account_candidate(
        instrument: &str,
        regime: &str,
        strategy: &str,
        holding: bool,
    ) -> AccountAssetCandidate {
        AccountAssetCandidate {
            instrument: instrument.to_string(),
            current_price: 100.0,
            quant_score: 55.0,
            confidence_pct: 80.0,
            regime: regime.to_string(),
            action: if strategy == "QUANT_TREND_FOLLOWING" { "BUY" } else { "HOLD" }.to_string(),
            selected_strategy: strategy.to_string(),
            overall_gate: "RESEARCH_SIGNAL_ONLY".to_string(),
            darvas_status: "INSIDE_DARVAS_BOX".to_string(),
            darvas_trigger_price: None,
            grid_status: if strategy == "GRID_RANGE_MARKET" { "ACTIVE_RESEARCH_GRID" } else { "BLOCKED_BY_MARKET_REGIME" }.to_string(),
            grid_buy_levels: if strategy == "GRID_RANGE_MARKET" {
                vec![GridRungOutput {
                    level: 1,
                    buy_price: 98.0,
                    take_profit_price: 100.0,
                    allocation_usdt: 20.0,
                    estimated_quantity_before_exchange_rounding: 0.2,
                    estimated_net_edge_after_fees_pct: 1.0,
                }]
            } else { Vec::new() },
            average_entry_price: if holding { 110.0 } else { 0.0 },
            current_quantity: if holding { 0.5 } else { 0.0 },
            dca_execution_gate: if holding { Some("MANUAL_REVIEW_ONLY".to_string()) } else { None },
        }
    }

    fn account_allocator_config() -> AccountAllocationConfig {
        AccountAllocationConfig {
            usdt_balance: "1000".to_string(),
            fee_rate: "0.001".to_string(),
            max_deploy_pct: "0.50".to_string(),
            max_asset_pct: "0.25".to_string(),
        }
    }

    #[test]
    fn account_allocator_obeys_total_and_per_asset_cash_caps() {
        let candidates = vec![
            account_candidate("BTC-USDT", "range_or_transition", "GRID_RANGE_MARKET", false),
            account_candidate("ETH-USDT", "range_or_transition", "GRID_RANGE_MARKET", false),
            account_candidate("SOL-USDT", "range_or_transition", "WAIT_FOR_CONFIRMATION", true),
        ];
        let result = allocate_account(candidates, account_allocator_config()).unwrap();

        assert_eq!(result.engine, "rust");
        assert!(result.total_allocated_usdt <= result.deployment_cap_usdt + 1e-8);
        assert!(result.recommendations.iter().all(|item| item.allocation_usdt <= 250.0 + 1e-8));
        let sol = result.recommendations.iter().find(|item| item.instrument == "SOL-USDT").unwrap();
        assert_eq!(sol.strategy, "WAIT");
        assert_eq!(sol.allocation_usdt, 0.0);
        assert!(sol.dca_budget_usdt > 0.0);
        for item in &result.recommendations {
            assert!(item.allocation_usdt + item.dca_budget_usdt <= 250.0 + 1e-8);
        }
    }

    #[test]
    fn account_allocator_keeps_cash_unallocated_when_all_markets_are_blocked() {
        let candidates = vec![
            account_candidate("BTC-USDT", "bear_trend", "DEFENSIVE_WAIT_FOR_TREND", false),
            account_candidate("ETH-USDT", "high_volatility", "DEFENSIVE_NO_NEW_ORDERS", false),
        ];
        let result = allocate_account(candidates, account_allocator_config()).unwrap();
        assert_eq!(result.total_allocated_usdt, 0.0);
        assert_eq!(result.unallocated_usdt_reserve, 1000.0);
    }

    #[test]
    fn account_allocator_rejects_invalid_allocation_limits() {
        let candidates = vec![
            account_candidate("BTC-USDT", "range_or_transition", "GRID_RANGE_MARKET", false),
        ];
        let mut config = account_allocator_config();
        config.max_deploy_pct = "0.9".to_string();
        assert!(allocate_account(candidates, config).is_err());
    }

}
