use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

const MODEL_BOOTSTRAP: &str = "block_bootstrap";
const MODEL_STUDENT_T: &str = "student_t";
const MODEL_GAUSSIAN: &str = "gaussian";
const WEIGHT_BOOTSTRAP: f64 = 0.50;
const WEIGHT_STUDENT_T: f64 = 0.30;
const WEIGHT_GAUSSIAN: f64 = 0.20;

#[derive(Debug, Deserialize)]
struct ProbabilityInput {
    log_returns: Vec<f64>,
    /// Per closed candle: [log_gap, log_body, log_upper_wick, log_lower_wick, log_volume_vs_ema].
    /// The fields reconstruct OHLC in the same log-ratio convention used by KiT.
    #[serde(default)]
    candle_features: Vec<[f64; 5]>,
    current_price: f64,
    simulations: usize,
    seed: u64,
    fee_rate: f64,
    block_length: usize,
    bars_per_day: usize,
    horizons_days: Vec<usize>,
}

#[derive(Debug, Serialize)]
struct ProbabilityOutput {
    engine: &'static str,
    engine_version: &'static str,
    algorithm: &'static str,
    seed: u64,
    history_returns: usize,
    block_length_bars: usize,
    simulations_per_horizon: usize,
    model_weights: BTreeMap<String, f64>,
    horizons: BTreeMap<String, HorizonOutput>,
}

#[derive(Debug, Serialize)]
struct HorizonOutput {
    horizon_days: usize,
    horizon_bars: usize,
    ensemble: DistributionSummary,
    models: BTreeMap<String, DistributionSummary>,
    ensemble_weights: BTreeMap<String, f64>,
}

#[derive(Debug, Serialize)]
struct PathRiskSummary {
    mean_realized_volatility_per_bar_pct: f64,
    realized_volatility_p50_per_bar_pct: f64,
    realized_volatility_p95_per_bar_pct: f64,
    max_drawdown_p50_pct: f64,
    max_drawdown_p90_pct: f64,
    max_drawdown_p95_pct: f64,
    max_drawdown_worst_pct: f64,
    expected_shortfall_5pct_max_drawdown_pct: f64,
    max_adverse_excursion_p50_pct: f64,
    max_adverse_excursion_p95_pct: f64,
    max_favorable_excursion_p50_pct: f64,
    max_favorable_excursion_p95_pct: f64,
    mean_forecast_volume_to_ema_ratio: f64,
    probability_net_target_1_5pct_before_gross_adverse_5pct: f64,
    probability_gross_adverse_5pct_before_net_target_1_5pct: f64,
    probability_both_barriers_touched_same_bar: f64,
    probability_no_barrier_touch: f64,
    barrier_method: &'static str,
}

#[derive(Debug, Serialize)]
struct DistributionSummary {
    probability_up: f64,
    probability_down: f64,
    raw_simulation_frequency_up: f64,
    raw_simulation_frequency_down: f64,
    probability_gain_at_least_5pct: f64,
    probability_gain_at_least_10pct: f64,
    probability_loss_at_least_5pct: f64,
    probability_loss_at_least_10pct: f64,
    expected_return_pct: f64,
    /// Mean absolute terminal log-return across simulated scenarios; magnitude, not direction.
    expected_absolute_log_return_pct: f64,
    /// Cross-scenario standard deviation of terminal log-returns; not intrapath realized volatility.
    terminal_log_return_dispersion_pct: f64,
    median_return_pct: f64,
    round_trip_fee_rate_assumption: f64,
    expected_net_return_after_entry_and_exit_fees_pct: f64,
    median_net_return_after_entry_and_exit_fees_pct: f64,
    probability_net_return_positive_after_fees: f64,
    probability_net_gain_at_least_1_5pct_after_fees: f64,
    probability_net_gain_at_least_2pct_after_fees: f64,
    probability_net_loss_after_fees: f64,
    price_quantiles_usdt: BTreeMap<String, f64>,
    return_quantiles_pct: BTreeMap<String, f64>,
    expected_shortfall_5pct_net_return_pct: f64,
    worst_simulated_net_return_pct: f64,
    simulations: usize,
    monte_carlo_standard_error_up_pct: f64,
    path_risk: PathRiskSummary,
}

#[derive(Clone, Copy, Debug)]
enum BarrierOutcome {
    NetTargetFirst,
    GrossAdverseFirst,
    BothTouchedSameBar,
    NoTouch,
}

#[derive(Clone, Copy, Debug)]
struct PathMetrics {
    terminal_log_return: f64,
    max_drawdown_log: f64,
    max_adverse_excursion_log: f64,
    max_favorable_excursion_log: f64,
    realized_volatility: f64,
    mean_volume_to_ema_ratio: f64,
    barrier_outcome: BarrierOutcome,
}

struct SplitMix64 {
    state: u64,
    spare_normal: Option<f64>,
}

impl SplitMix64 {
    fn new(seed: u64) -> Self {
        Self { state: seed, spare_normal: None }
    }

    fn next_u64(&mut self) -> u64 {
        self.state = self.state.wrapping_add(0x9E3779B97F4A7C15);
        let mut z = self.state;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
        z ^ (z >> 31)
    }

    fn uniform_open(&mut self) -> f64 {
        // Midpoints of 2^-53 buckets avoid both log(0) and exactly 1.
        ((self.next_u64() >> 11) as f64 + 0.5) / 9_007_199_254_740_992.0
    }

    fn standard_normal(&mut self) -> f64 {
        if let Some(value) = self.spare_normal.take() {
            return value;
        }
        let radius = (-2.0 * self.uniform_open().ln()).sqrt();
        let angle = std::f64::consts::TAU * self.uniform_open();
        let (sin, cos) = angle.sin_cos();
        self.spare_normal = Some(radius * sin);
        radius * cos
    }

    fn index(&mut self, length: usize) -> usize {
        ((self.uniform_open() * length as f64) as usize).min(length - 1)
    }
}

fn rounded(value: f64, digits: f64) -> f64 {
    (value * digits).round() / digits
}

fn smooth_probability(hits: usize, total: usize) -> f64 {
    (hits as f64 + 0.5) / (total as f64 + 1.0)
}

fn quantile(sorted: &[f64], probability: f64) -> f64 {
    if sorted.len() == 1 {
        return sorted[0];
    }
    let position = probability.clamp(0.0, 1.0) * (sorted.len() - 1) as f64;
    let lower = position.floor() as usize;
    let upper = position.ceil() as usize;
    let fraction = position - lower as f64;
    sorted[lower] + (sorted[upper] - sorted[lower]) * fraction
}

fn summarize(paths: &[PathMetrics], current_price: f64, fee_rate: f64) -> DistributionSummary {
    let round_trip_fee_log = (-fee_rate).ln_1p() - fee_rate.ln_1p();
    let total = paths.len();
    let terminal_log_returns: Vec<f64> = paths.iter().map(|path| path.terminal_log_return).collect();
    let mut simple_returns = Vec::with_capacity(total);
    let mut net_returns = Vec::with_capacity(total);
    let mut prices = Vec::with_capacity(total);

    for &raw_log_return in &terminal_log_returns {
        let clipped = raw_log_return.clamp(-20.0, 20.0);
        simple_returns.push(clipped.exp_m1() * 100.0);
        net_returns.push((clipped + round_trip_fee_log).clamp(-20.0, 20.0).exp_m1() * 100.0);
        prices.push(current_price * clipped.exp());
    }

    let up = simple_returns.iter().filter(|value| **value > 0.0).count();
    let down = simple_returns.iter().filter(|value| **value < 0.0).count();
    let gain_5 = simple_returns.iter().filter(|value| **value >= 5.0).count();
    let gain_10 = simple_returns.iter().filter(|value| **value >= 10.0).count();
    let loss_5 = simple_returns.iter().filter(|value| **value <= -5.0).count();
    let loss_10 = simple_returns.iter().filter(|value| **value <= -10.0).count();
    let net_positive = net_returns.iter().filter(|value| **value > 0.0).count();
    let net_gain_15 = net_returns.iter().filter(|value| **value >= 1.5).count();
    let net_gain_20 = net_returns.iter().filter(|value| **value >= 2.0).count();
    let net_loss = net_returns.iter().filter(|value| **value < 0.0).count();

    let mean_simple = simple_returns.iter().sum::<f64>() / total as f64;
    let mean_net = net_returns.iter().sum::<f64>() / total as f64;
    // Direction and magnitude are separate: opposite paths can cancel in the mean.
    let mean_log = terminal_log_returns.iter().sum::<f64>() / total as f64;
    let expected_absolute_log_return =
        terminal_log_returns.iter().map(|value| value.abs()).sum::<f64>() / total as f64 * 100.0;
    let terminal_log_variance = if total > 1 {
        terminal_log_returns.iter().map(|value| (value - mean_log).powi(2)).sum::<f64>()
            / (total - 1) as f64
    } else {
        0.0
    };
    let terminal_log_dispersion = terminal_log_variance.max(0.0).sqrt() * 100.0;

    let mut sorted_simple = simple_returns.clone();
    let mut sorted_net = net_returns.clone();
    let mut sorted_prices = prices;
    sorted_simple.sort_by(f64::total_cmp);
    sorted_net.sort_by(f64::total_cmp);
    sorted_prices.sort_by(f64::total_cmp);

    let mut price_quantiles = BTreeMap::new();
    let mut return_quantiles = BTreeMap::new();
    for (label, probability) in [
        ("p05", 0.05), ("p10", 0.10), ("p25", 0.25),
        ("p50", 0.50), ("p75", 0.75), ("p90", 0.90), ("p95", 0.95),
    ] {
        price_quantiles.insert(label.to_string(), rounded(quantile(&sorted_prices, probability), 1_000_000.0));
        return_quantiles.insert(label.to_string(), rounded(quantile(&sorted_simple, probability), 10_000.0));
    }

    let tail_count = (((total as f64) * 0.05).ceil() as usize).max(1).min(total);
    let expected_shortfall = sorted_net[..tail_count].iter().sum::<f64>() / tail_count as f64;
    let raw_up = up as f64 / total as f64;
    let standard_error = (raw_up * (1.0 - raw_up) / total as f64).max(0.0).sqrt() * 100.0;

    // Path-wise risk is summarized from each generated OHLC path, not inferred
    // from its terminal return. Values here are simple percentages.
    let mut path_volatility: Vec<f64> = paths.iter()
        .map(|path| path.realized_volatility * 100.0).collect();
    let mut path_drawdown: Vec<f64> = paths.iter()
        .map(|path| (1.0 - (-path.max_drawdown_log).exp()) * 100.0).collect();
    let mut path_adverse: Vec<f64> = paths.iter()
        .map(|path| (-path.max_adverse_excursion_log).exp_m1().abs() * 100.0).collect();
    let mut path_favorable: Vec<f64> = paths.iter()
        .map(|path| path.max_favorable_excursion_log.exp_m1() * 100.0).collect();
    let mean_volume_ratio = paths.iter()
        .map(|path| path.mean_volume_to_ema_ratio).sum::<f64>() / total as f64;

    path_volatility.sort_by(f64::total_cmp);
    path_drawdown.sort_by(f64::total_cmp);
    path_adverse.sort_by(f64::total_cmp);
    path_favorable.sort_by(f64::total_cmp);

    // Expected shortfall of drawdown is the average of the worst 5% path drawdowns.
    let dd_tail_start = total.saturating_sub(tail_count);
    let dd_expected_shortfall = path_drawdown[dd_tail_start..].iter().sum::<f64>() / tail_count as f64;

    let mut target_first = 0usize;
    let mut adverse_first = 0usize;
    let mut both_same_bar = 0usize;
    let mut no_touch = 0usize;
    for path in paths {
        match path.barrier_outcome {
            BarrierOutcome::NetTargetFirst => target_first += 1,
            BarrierOutcome::GrossAdverseFirst => adverse_first += 1,
            BarrierOutcome::BothTouchedSameBar => both_same_bar += 1,
            BarrierOutcome::NoTouch => no_touch += 1,
        }
    }

    let path_risk = PathRiskSummary {
        mean_realized_volatility_per_bar_pct: rounded(
            path_volatility.iter().sum::<f64>() / total as f64, 10_000.0),
        realized_volatility_p50_per_bar_pct: rounded(quantile(&path_volatility, 0.50), 10_000.0),
        realized_volatility_p95_per_bar_pct: rounded(quantile(&path_volatility, 0.95), 10_000.0),
        max_drawdown_p50_pct: rounded(quantile(&path_drawdown, 0.50), 10_000.0),
        max_drawdown_p90_pct: rounded(quantile(&path_drawdown, 0.90), 10_000.0),
        max_drawdown_p95_pct: rounded(quantile(&path_drawdown, 0.95), 10_000.0),
        max_drawdown_worst_pct: rounded(*path_drawdown.last().unwrap_or(&0.0), 10_000.0),
        expected_shortfall_5pct_max_drawdown_pct: rounded(dd_expected_shortfall, 10_000.0),
        max_adverse_excursion_p50_pct: rounded(quantile(&path_adverse, 0.50), 10_000.0),
        max_adverse_excursion_p95_pct: rounded(quantile(&path_adverse, 0.95), 10_000.0),
        max_favorable_excursion_p50_pct: rounded(quantile(&path_favorable, 0.50), 10_000.0),
        max_favorable_excursion_p95_pct: rounded(quantile(&path_favorable, 0.95), 10_000.0),
        mean_forecast_volume_to_ema_ratio: rounded(mean_volume_ratio, 10_000.0),
        probability_net_target_1_5pct_before_gross_adverse_5pct: target_first as f64 / total as f64,
        probability_gross_adverse_5pct_before_net_target_1_5pct: adverse_first as f64 / total as f64,
        probability_both_barriers_touched_same_bar: both_same_bar as f64 / total as f64,
        probability_no_barrier_touch: no_touch as f64 / total as f64,
        barrier_method: "research_only_not_a_stop_loss_instruction; sampled_OHLC_high_low; net_target_+1.5pct_vs_gross_adverse_-5pct; same_bar_double_touch_is_ambiguous",
    };

    DistributionSummary {
        probability_up: rounded(smooth_probability(up, total), 1_000_000.0),
        probability_down: rounded(1.0 - smooth_probability(up, total), 1_000_000.0),
        raw_simulation_frequency_up: rounded(raw_up, 1_000_000.0),
        raw_simulation_frequency_down: rounded(down as f64 / total as f64, 1_000_000.0),
        probability_gain_at_least_5pct: rounded(smooth_probability(gain_5, total), 1_000_000.0),
        probability_gain_at_least_10pct: rounded(smooth_probability(gain_10, total), 1_000_000.0),
        probability_loss_at_least_5pct: rounded(smooth_probability(loss_5, total), 1_000_000.0),
        probability_loss_at_least_10pct: rounded(smooth_probability(loss_10, total), 1_000_000.0),
        expected_return_pct: rounded(mean_simple, 10_000.0),
        expected_absolute_log_return_pct: rounded(expected_absolute_log_return, 10_000.0),
        terminal_log_return_dispersion_pct: rounded(terminal_log_dispersion, 10_000.0),
        median_return_pct: rounded(quantile(&sorted_simple, 0.50), 10_000.0),
        round_trip_fee_rate_assumption: rounded(fee_rate, 1_000_000.0),
        expected_net_return_after_entry_and_exit_fees_pct: rounded(mean_net, 10_000.0),
        median_net_return_after_entry_and_exit_fees_pct: rounded(quantile(&sorted_net, 0.50), 10_000.0),
        probability_net_return_positive_after_fees: rounded(smooth_probability(net_positive, total), 1_000_000.0),
        probability_net_gain_at_least_1_5pct_after_fees: rounded(smooth_probability(net_gain_15, total), 1_000_000.0),
        probability_net_gain_at_least_2pct_after_fees: rounded(smooth_probability(net_gain_20, total), 1_000_000.0),
        probability_net_loss_after_fees: rounded(smooth_probability(net_loss, total), 1_000_000.0),
        price_quantiles_usdt: price_quantiles,
        return_quantiles_pct: return_quantiles,
        expected_shortfall_5pct_net_return_pct: rounded(expected_shortfall, 10_000.0),
        worst_simulated_net_return_pct: rounded(sorted_net[0], 10_000.0),
        simulations: total,
        monte_carlo_standard_error_up_pct: rounded(standard_error, 1_000.0),
        path_risk,
    }
}

fn sample_student_t(rng: &mut SplitMix64) -> f64 {
    let degrees_freedom = 5.0;
    let numerator = rng.standard_normal();
    let mut chi_square = 0.0;
    for _ in 0..5 {
        let draw = rng.standard_normal();
        chi_square += draw * draw;
    }
    let t_draw = numerator / (chi_square / degrees_freedom).sqrt();
    t_draw / (degrees_freedom / (degrees_freedom - 2.0)).sqrt()
}

/// Generate a complete synthetic OHLC path from KiT-style log-ratio candle features.
///
/// Historical block bootstrap samples all five channels together, preserving local
/// dependence and OHLC candle shape. The Student-t/Gaussian variants generate the
/// close-to-close return and attach a jointly sampled historical gap/wick/volume shape.
fn sample_path_summaries(
    candle_features: &[[f64; 5]],
    residuals: &[f64],
    mean: f64,
    sigma: f64,
    horizon_bars: usize,
    simulations: usize,
    model: &str,
    block_length: usize,
    fee_rate: f64,
    rng: &mut SplitMix64,
) -> Vec<PathMetrics> {
    let drift = mean * residuals.len() as f64 / (residuals.len() as f64 + 120.0);
    let net_target_log = 1.015_f64.ln() - ((-fee_rate).ln_1p() - fee_rate.ln_1p());
    let gross_adverse_log = 0.95_f64.ln();
    let mut output = Vec::with_capacity(simulations);

    for _ in 0..simulations {
        let mut previous_close_log = 0.0;
        let mut peak_close_log = 0.0_f64;
        let mut max_drawdown_log = 0.0_f64;
        let mut max_adverse_excursion_log = 0.0_f64;
        let mut max_favorable_excursion_log = 0.0_f64;
        let mut return_mean = 0.0_f64;
        let mut return_m2 = 0.0_f64;
        let mut return_count = 0usize;
        let mut volume_ratio_sum = 0.0_f64;
        let mut barrier_outcome = BarrierOutcome::NoTouch;
        let mut block_start = 0usize;
        let mut block_offset = block_length;

        for _bar in 0..horizon_bars {
            let sampled_index = if model == MODEL_BOOTSTRAP {
                if block_offset >= block_length {
                    block_start = rng.index(candle_features.len());
                    block_offset = 0;
                }
                let index = (block_start + block_offset) % candle_features.len();
                block_offset += 1;
                index
            } else {
                rng.index(candle_features.len())
            };
            let sampled = candle_features[sampled_index];

            let (gap, body) = match model {
                MODEL_BOOTSTRAP => {
                    let generated_return = (sampled[0] + sampled[1] + drift - mean)
                        .clamp(-0.70, 0.70);
                    let gap = sampled[0].clamp(-0.70, 0.70);
                    (gap, generated_return - gap)
                },
                MODEL_STUDENT_T => {
                    let generated_return = (drift + sigma * sample_student_t(rng)).clamp(-0.70, 0.70);
                    let gap = sampled[0].clamp(-0.70, 0.70);
                    (gap, generated_return - gap)
                }
                MODEL_GAUSSIAN => {
                    let generated_return = (drift + sigma * rng.standard_normal()).clamp(-0.70, 0.70);
                    let gap = sampled[0].clamp(-0.70, 0.70);
                    (gap, (generated_return - gap).clamp(-0.70, 0.70))
                }
                _ => unreachable!("validated model name"),
            };

            // Bound cumulative log-price state so pathological histories cannot
            // overflow exp()/JSON when computing path excursion percentages.
            let open_log = (previous_close_log + gap).clamp(-20.0, 20.0);
            let close_log = (open_log + body).clamp(-20.0, 20.0);
            let high_log = (open_log.max(close_log) + sampled[2].clamp(0.0, 0.70))
                .clamp(-20.0, 20.0);
            let low_log = (open_log.min(close_log) - sampled[3].clamp(0.0, 0.70))
                .clamp(-20.0, 20.0);
            let close_to_close_return = close_log - previous_close_log;

            return_count += 1;
            let delta = close_to_close_return - return_mean;
            return_mean += delta / return_count as f64;
            return_m2 += delta * (close_to_close_return - return_mean);
            volume_ratio_sum += sampled[4].clamp(-10.0, 10.0).exp();

            peak_close_log = peak_close_log.max(close_log);
            max_drawdown_log = max_drawdown_log.max((peak_close_log - close_log).max(0.0));
            max_adverse_excursion_log = max_adverse_excursion_log.max((-low_log).max(0.0));
            max_favorable_excursion_log = max_favorable_excursion_log.max(high_log.max(0.0));

            if matches!(barrier_outcome, BarrierOutcome::NoTouch) {
                let touched_target = high_log >= net_target_log;
                let touched_adverse = low_log <= gross_adverse_log;
                barrier_outcome = match (touched_target, touched_adverse) {
                    (true, true) => BarrierOutcome::BothTouchedSameBar,
                    (true, false) => BarrierOutcome::NetTargetFirst,
                    (false, true) => BarrierOutcome::GrossAdverseFirst,
                    (false, false) => BarrierOutcome::NoTouch,
                };
            }

            previous_close_log = close_log;
        }

        let realized_volatility = if return_count > 1 {
            (return_m2 / (return_count - 1) as f64).max(0.0).sqrt()
        } else {
            0.0
        };
        output.push(PathMetrics {
            terminal_log_return: previous_close_log,
            max_drawdown_log,
            max_adverse_excursion_log,
            max_favorable_excursion_log,
            realized_volatility,
            mean_volume_to_ema_ratio: volume_ratio_sum / horizon_bars as f64,
            barrier_outcome,
        });
    }
    output
}

fn validate_input(input: &ProbabilityInput) -> Result<(), String> {
    if input.log_returns.len() < 40 {
        return Err("Cần tối thiểu 40 suất sinh lợi lịch sử hợp lệ.".to_string());
    }
    if input.log_returns.iter().any(|value| !value.is_finite()) {
        return Err("log_returns chứa NaN hoặc vô cực.".to_string());
    }
    if !input.candle_features.is_empty() && input.candle_features.len() != input.log_returns.len() {
        return Err("candle_features phải có cùng số phần tử với log_returns.".to_string());
    }
    for (index, feature) in input.candle_features.iter().enumerate() {
        if feature.iter().any(|value| !value.is_finite()) {
            return Err("candle_features chứa NaN hoặc vô cực.".to_string());
        }
        if feature[2] < 0.0 || feature[3] < 0.0 {
            return Err("upper/lower wick features không được âm.".to_string());
        }
        if (feature[0] + feature[1] - input.log_returns[index]).abs() > 1e-6 {
            return Err("gap + body phải khớp log return OHLC của cùng nến.".to_string());
        }
    }
    if !input.current_price.is_finite() || input.current_price <= 0.0 {
        return Err("current_price phải là số hữu hạn lớn hơn 0.".to_string());
    }
    if !(1_000..=50_000).contains(&input.simulations) {
        return Err("simulations phải nằm trong khoảng 1.000 đến 50.000.".to_string());
    }
    if !input.fee_rate.is_finite() || !(0.0..0.1).contains(&input.fee_rate) {
        return Err("fee_rate phải nằm trong [0, 0.1).".to_string());
    }
    if input.block_length == 0 || input.block_length > 100 {
        return Err("block_length phải nằm trong khoảng 1 đến 100.".to_string());
    }
    if input.bars_per_day == 0 || input.bars_per_day > 24 {
        return Err("bars_per_day phải nằm trong khoảng 1 đến 24.".to_string());
    }
    if input.horizons_days.is_empty() || input.horizons_days.len() > 8
        || input.horizons_days.iter().any(|days| *days == 0 || days.saturating_mul(input.bars_per_day) > 10_000)
    {
        return Err("Danh sách horizon không hợp lệ; mỗi hạn phải có từ 1 đến 10.000 nến.".to_string());
    }
    Ok(())
}

fn run_forecast(input: ProbabilityInput) -> Result<ProbabilityOutput, String> {
    validate_input(&input)?;
    let returns = &input.log_returns;
    let mean = returns.iter().sum::<f64>() / returns.len() as f64;
    let variance = returns.iter().map(|value| (value - mean).powi(2)).sum::<f64>()
        / (returns.len() - 1) as f64;
    let sigma = if variance.is_finite() && variance.sqrt() > 1e-10 {
        variance.sqrt()
    } else {
        1e-10
    };
    let residuals: Vec<f64> = returns.iter().map(|value| value - mean).collect();
    let candle_features: Vec<[f64; 5]> = if input.candle_features.is_empty() {
        // Backward-compatible fallback for callers that only provide close returns.
        returns.iter().map(|value| [0.0, *value, 0.0, 0.0, 0.0]).collect()
    } else {
        input.candle_features.clone()
    };
    let weights = BTreeMap::from([
        (MODEL_BOOTSTRAP.to_string(), WEIGHT_BOOTSTRAP),
        (MODEL_STUDENT_T.to_string(), WEIGHT_STUDENT_T),
        (MODEL_GAUSSIAN.to_string(), WEIGHT_GAUSSIAN),
    ]);
    let mut rng = SplitMix64::new(input.seed);
    let mut horizons = BTreeMap::new();

    for days in &input.horizons_days {
        let horizon_bars = days * input.bars_per_day;
        let bootstrap_count = (input.simulations as f64 * WEIGHT_BOOTSTRAP).floor() as usize;
        let student_count = (input.simulations as f64 * WEIGHT_STUDENT_T).floor() as usize;
        let gaussian_count = input.simulations - bootstrap_count - student_count;

        let bootstrap = sample_path_summaries(
            &candle_features, &residuals, mean, sigma, horizon_bars, bootstrap_count,
            MODEL_BOOTSTRAP, input.block_length, input.fee_rate, &mut rng,
        );
        let student = sample_path_summaries(
            &candle_features, &residuals, mean, sigma, horizon_bars, student_count,
            MODEL_STUDENT_T, input.block_length, input.fee_rate, &mut rng,
        );
        let gaussian = sample_path_summaries(
            &candle_features, &residuals, mean, sigma, horizon_bars, gaussian_count,
            MODEL_GAUSSIAN, input.block_length, input.fee_rate, &mut rng,
        );
        let mut ensemble = Vec::with_capacity(input.simulations);
        ensemble.extend_from_slice(&bootstrap);
        ensemble.extend_from_slice(&student);
        ensemble.extend_from_slice(&gaussian);

        let mut models = BTreeMap::new();
        models.insert(MODEL_BOOTSTRAP.to_string(), summarize(&bootstrap, input.current_price, input.fee_rate));
        models.insert(MODEL_STUDENT_T.to_string(), summarize(&student, input.current_price, input.fee_rate));
        models.insert(MODEL_GAUSSIAN.to_string(), summarize(&gaussian, input.current_price, input.fee_rate));

        horizons.insert(format!("{days}d"), HorizonOutput {
            horizon_days: *days,
            horizon_bars,
            ensemble: summarize(&ensemble, input.current_price, input.fee_rate),
            models,
            ensemble_weights: weights.clone(),
        });
    }

    Ok(ProbabilityOutput {
        engine: "rust",
        engine_version: env!("CARGO_PKG_VERSION"),
        algorithm: "rust_monte_carlo_ohlc_path_ensemble_v3",
        seed: input.seed,
        history_returns: input.log_returns.len(),
        block_length_bars: input.block_length,
        simulations_per_horizon: input.simulations,
        model_weights: weights,
        horizons,
    })
}

#[pyfunction]
pub fn probability_forecast_json(input_json: &str) -> PyResult<String> {
    let input: ProbabilityInput = serde_json::from_str(input_json)
        .map_err(|error| PyValueError::new_err(format!("Invalid probability input JSON: {error}")))?;
    let result = run_forecast(input).map_err(PyValueError::new_err)?;
    serde_json::to_string(&result)
        .map_err(|error| PyValueError::new_err(format!("Cannot serialize Rust probability forecast: {error}")))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_input(seed: u64) -> ProbabilityInput {
        let returns: Vec<f64> = (0..400).map(|index| {
            0.0002 + ((index as f64) * 0.37).sin() * 0.004
        }).collect();
        let candle_features = returns.iter()
            .map(|value| [0.0, *value, 0.006, 0.006, 0.0])
            .collect();
        ProbabilityInput {
            log_returns: returns,
            candle_features,
            current_price: 100.0,
            simulations: 1_000,
            seed,
            fee_rate: 0.001,
            block_length: 4,
            bars_per_day: 6,
            horizons_days: vec![1, 7],
        }
    }

    fn path_fixture(
        terminal: f64,
        drawdown: f64,
        adverse: f64,
        favorable: f64,
        volatility: f64,
        barrier_outcome: BarrierOutcome,
    ) -> PathMetrics {
        PathMetrics {
            terminal_log_return: terminal,
            max_drawdown_log: drawdown,
            max_adverse_excursion_log: adverse,
            max_favorable_excursion_log: favorable,
            realized_volatility: volatility,
            mean_volume_to_ema_ratio: 1.0,
            barrier_outcome,
        }
    }

    #[test]
    fn seeded_probability_forecast_is_reproducible() {
        let first = run_forecast(test_input(42)).unwrap();
        let second = run_forecast(test_input(42)).unwrap();
        let first_json = serde_json::to_string(&first).unwrap();
        let second_json = serde_json::to_string(&second).unwrap();
        assert_eq!(first_json, second_json);
        assert_eq!(first.engine, "rust");
        assert_eq!(first.algorithm, "rust_monte_carlo_ohlc_path_ensemble_v3");
    }

    #[test]
    fn probability_forecast_applies_entry_and_exit_fees() {
        let mut input = test_input(7);
        input.log_returns = vec![0.0; 400];
        for feature in &mut input.candle_features {
            feature[0] = 0.0;
            feature[1] = 0.0;
        }
        let output = run_forecast(input).unwrap();
        let one_day = &output.horizons["1d"].ensemble;
        assert!(one_day.expected_net_return_after_entry_and_exit_fees_pct < 0.0);
        assert!(one_day.probability_net_gain_at_least_1_5pct_after_fees < 0.01);
        assert!(one_day.expected_shortfall_5pct_net_return_pct < 0.0);
    }

    #[test]
    fn probability_forecast_rejects_non_finite_or_invalid_inputs() {
        let mut input = test_input(1);
        input.current_price = f64::NAN;
        assert!(run_forecast(input).is_err());

        let mut input = test_input(1);
        input.simulations = 999;
        assert!(run_forecast(input).is_err());
    }

    #[test]
    fn terminal_magnitude_and_dispersion_do_not_cancel_with_opposite_paths() {
        let paths = [
            path_fixture(-0.02, 0.02, 0.02, 0.00, 0.00, BarrierOutcome::NoTouch),
            path_fixture(0.02, 0.00, 0.00, 0.02, 0.00, BarrierOutcome::NoTouch),
            path_fixture(-0.02, 0.02, 0.02, 0.00, 0.00, BarrierOutcome::NoTouch),
            path_fixture(0.02, 0.00, 0.00, 0.02, 0.00, BarrierOutcome::NoTouch),
        ];
        let summary = summarize(&paths, 100.0, 0.0);

        assert!(summary.expected_absolute_log_return_pct > 1.9);
        assert!(summary.terminal_log_return_dispersion_pct > 0.0);
        assert!(
            summary.expected_absolute_log_return_pct > summary.expected_return_pct.abs(),
            "opposite paths should cancel in the mean direction, but not in move magnitude"
        );
    }

    #[test]
    fn path_risk_keeps_same_bar_barrier_touches_ambiguous() {
        let paths = vec![
            path_fixture(0.02, 0.0, 0.0, 0.02, 0.01, BarrierOutcome::NetTargetFirst),
            path_fixture(-0.06, 0.06, 0.06, 0.0, 0.02, BarrierOutcome::GrossAdverseFirst),
            path_fixture(0.00, 0.05, 0.05, 0.02, 0.03, BarrierOutcome::BothTouchedSameBar),
            path_fixture(0.00, 0.01, 0.01, 0.01, 0.01, BarrierOutcome::NoTouch),
        ];
        let summary = summarize(&paths, 100.0, 0.001);
        let risk = summary.path_risk;

        assert_eq!(risk.probability_net_target_1_5pct_before_gross_adverse_5pct, 0.25);
        assert_eq!(risk.probability_gross_adverse_5pct_before_net_target_1_5pct, 0.25);
        assert_eq!(risk.probability_both_barriers_touched_same_bar, 0.25);
        assert_eq!(risk.probability_no_barrier_touch, 0.25);
        assert!(risk.max_drawdown_p95_pct >= risk.max_drawdown_p50_pct);
        assert!(risk.expected_shortfall_5pct_max_drawdown_pct >= risk.max_drawdown_p95_pct);
    }

    #[test]
    fn candle_features_must_match_their_close_to_close_returns() {
        let mut input = test_input(11);
        input.candle_features[0][1] += 0.01;
        assert!(validate_input(&input).is_err());
    }

    #[test]
    fn sampled_ohlc_path_detects_target_adverse_and_ambiguous_bars() {
        let returns = [0.0_f64];
        let make_path = |feature: [f64; 5], seed: u64| {
            let mut rng = SplitMix64::new(seed);
            sample_path_summaries(
                &[feature], &returns, 0.0, 0.001, 1, 1,
                MODEL_BOOTSTRAP, 1, 0.0, &mut rng,
            )
        };

        let target = make_path([0.0, 0.0, 0.02, 0.0, 0.0], 1);
        assert!(matches!(target[0].barrier_outcome, BarrierOutcome::NetTargetFirst));

        let adverse = make_path([0.0, 0.0, 0.0, 0.06, 0.0], 2);
        assert!(matches!(adverse[0].barrier_outcome, BarrierOutcome::GrossAdverseFirst));

        let ambiguous = make_path([0.0, 0.0, 0.02, 0.06, 0.0], 3);
        assert!(matches!(ambiguous[0].barrier_outcome, BarrierOutcome::BothTouchedSameBar));
    }

    #[test]
    fn higher_simulation_count_is_preserved_in_native_output() {
        let mut input = test_input(3);
        input.simulations = 2_000;
        let output = run_forecast(input).unwrap();
        assert_eq!(output.horizons["1d"].ensemble.simulations, 2_000);
        assert_eq!(output.horizons["1d"].models[MODEL_BOOTSTRAP].simulations, 1_000);
        assert_eq!(output.horizons["1d"].models[MODEL_STUDENT_T].simulations, 600);
    }
}
