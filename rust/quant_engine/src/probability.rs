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

fn summarize(log_returns: &[f64], current_price: f64, fee_rate: f64) -> DistributionSummary {
    let round_trip_fee_log = (-fee_rate).ln_1p() - fee_rate.ln_1p();
    let total = log_returns.len();
    let mut simple_returns = Vec::with_capacity(total);
    let mut net_returns = Vec::with_capacity(total);
    let mut prices = Vec::with_capacity(total);
    let mut clipped_log_returns = Vec::with_capacity(total);

    for &raw_log_return in log_returns {
        let clipped = raw_log_return.clamp(-20.0, 20.0);
        clipped_log_returns.push(clipped);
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
    // Keep direction and magnitude separate: opposite paths may cancel in the mean.
    let mean_log = clipped_log_returns.iter().sum::<f64>() / total as f64;
    let expected_absolute_log_return =
        clipped_log_returns.iter().map(|value| value.abs()).sum::<f64>() / total as f64 * 100.0;
    let terminal_log_variance = if total > 1 {
        clipped_log_returns.iter().map(|value| (value - mean_log).powi(2)).sum::<f64>()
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
    }
}

fn sample_terminal_returns(
    residuals: &[f64],
    mean: f64,
    sigma: f64,
    horizon_bars: usize,
    simulations: usize,
    model: &str,
    block_length: usize,
    rng: &mut SplitMix64,
) -> Vec<f64> {
    let degrees_freedom = 5.0;
    let drift = mean * residuals.len() as f64 / (residuals.len() as f64 + 120.0);
    let mut output = Vec::with_capacity(simulations);

    for _ in 0..simulations {
        let mut cumulative = 0.0;
        match model {
            MODEL_BOOTSTRAP => {
                let mut generated = 0;
                while generated < horizon_bars {
                    let start = rng.index(residuals.len());
                    for offset in 0..block_length {
                        if generated >= horizon_bars {
                            break;
                        }
                        cumulative += (residuals[(start + offset) % residuals.len()] + drift).clamp(-0.70, 0.70);
                        generated += 1;
                    }
                }
            }
            MODEL_STUDENT_T => {
                for _ in 0..horizon_bars {
                    let numerator = rng.standard_normal();
                    let mut chi_square = 0.0;
                    for _ in 0..5 {
                        let draw = rng.standard_normal();
                        chi_square += draw * draw;
                    }
                    let t_draw = numerator / (chi_square / degrees_freedom).sqrt();
                    let standardized = t_draw / (degrees_freedom / (degrees_freedom - 2.0)).sqrt();
                    cumulative += (drift + sigma * standardized).clamp(-0.70, 0.70);
                }
            }
            MODEL_GAUSSIAN => {
                for _ in 0..horizon_bars {
                    cumulative += (drift + sigma * rng.standard_normal()).clamp(-0.70, 0.70);
                }
            }
            _ => unreachable!("validated model name"),
        }
        output.push(cumulative);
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

        let bootstrap = sample_terminal_returns(
            &residuals, mean, sigma, horizon_bars, bootstrap_count,
            MODEL_BOOTSTRAP, input.block_length, &mut rng,
        );
        let student = sample_terminal_returns(
            &residuals, mean, sigma, horizon_bars, student_count,
            MODEL_STUDENT_T, input.block_length, &mut rng,
        );
        let gaussian = sample_terminal_returns(
            &residuals, mean, sigma, horizon_bars, gaussian_count,
            MODEL_GAUSSIAN, input.block_length, &mut rng,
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
        algorithm: "rust_monte_carlo_ensemble_v2",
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
        ProbabilityInput {
            log_returns: (0..400).map(|index| {
                0.0002 + ((index as f64) * 0.37).sin() * 0.004
            }).collect(),
            current_price: 100.0,
            simulations: 1_000,
            seed,
            fee_rate: 0.001,
            block_length: 4,
            bars_per_day: 6,
            horizons_days: vec![1, 7],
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
        assert_eq!(first.algorithm, "rust_monte_carlo_ensemble_v2");
    }

    #[test]
    fn probability_forecast_applies_entry_and_exit_fees() {
        let mut input = test_input(7);
        input.log_returns = vec![0.0; 400];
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
        let paths = [-0.02, 0.02, -0.02, 0.02];
        let summary = summarize(&paths, 100.0, 0.0);

        assert!(summary.expected_absolute_log_return_pct > 1.9);
        assert!(summary.terminal_log_return_dispersion_pct > 0.0);
        assert!(
            summary.expected_absolute_log_return_pct > summary.expected_return_pct.abs(),
            "opposite paths should cancel in the mean direction, but not in move magnitude"
        );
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
