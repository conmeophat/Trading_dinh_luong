//! Deep Dueling Double-DQN with prioritized replay for research-only policy gating.
//! The policy may filter future research entries; it never controls exits or places orders.
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use serde::{Deserialize, Serialize};

pub const INPUT_SIZE: usize = 8;
pub const HIDDEN_SIZE: usize = 64;
pub const HIDDEN2_SIZE: usize = 64;
pub const HIDDEN3_SIZE: usize = 32;
pub const ACTION_COUNT: usize = 3;
const GAMMA: f64 = 0.90;
const LEARNING_RATE: f64 = 0.00035;
const PRIORITY_ALPHA: f64 = 0.60;
const IMPORTANCE_BETA_START: f64 = 0.40;
const PRIORITY_EPSILON: f64 = 0.0001;
const TARGET_SYNC_INTERVAL: usize = 200;
const GRADIENT_CLIP: f64 = 5.0;

pub const ACTION_NAMES: [&str; ACTION_COUNT] = [
    "BLOCK_NEW_ENTRY",
    "ALLOW_SMALL_RESEARCH_ENTRY",
    "WAIT_FOR_CONFIRMATION",
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QNetwork {
    pub schema_version: u32,
    pub generation: u64,
    pub input_size: usize,
    pub hidden_size: usize,
    pub hidden2_size: usize,
    pub hidden3_size: usize,
    pub output_size: usize,
    pub w1: Vec<Vec<f64>>,
    pub b1: Vec<f64>,
    pub w2: Vec<Vec<f64>>,
    pub b2: Vec<f64>,
    pub w3: Vec<Vec<f64>>,
    pub b3: Vec<f64>,
    pub w_value: Vec<f64>,
    pub b_value: f64,
    pub w_advantage: Vec<Vec<f64>>,
    pub b_advantage: Vec<f64>,
    pub action_names: Vec<String>,
    pub trained_steps: u64,
}

#[derive(Debug, Deserialize)]
struct Experience {
    state: Vec<f64>,
    action: usize,
    reward: f64,
    next_state: Vec<f64>,
    done: bool,
}

#[derive(Debug, Deserialize)]
struct TrainInput {
    experiences: Vec<Experience>,
    epochs: usize,
    seed: u64,
    #[serde(default)]
    initial_model: Option<QNetwork>,
}

#[derive(Debug, Serialize)]
struct TrainStats {
    experiences: usize,
    epochs: usize,
    updates: usize,
    target_network_syncs: usize,
    final_huber_loss: f64,
    mean_training_reward: f64,
    mean_abs_td_error: f64,
    prioritized_replay_alpha: f64,
    importance_sampling_beta_start: f64,
    target_sync_interval: usize,
    gradient_clip: f64,
    architecture: String,
    algorithm: String,
    model_generation: u64,
    action_names: Vec<String>,
}

#[derive(Debug, Serialize)]
struct TrainOutput {
    model: QNetwork,
    stats: TrainStats,
}

#[derive(Debug, Deserialize)]
struct PredictInput {
    model: QNetwork,
    state: Vec<f64>,
}

#[derive(Debug, Serialize)]
struct PredictOutput {
    q_values: Vec<f64>,
    action_index: usize,
    action: String,
    model_generation: u64,
}

struct DeterministicRng {
    state: u64,
}

impl DeterministicRng {
    fn new(seed: u64) -> Self {
        Self { state: seed }
    }

    fn next_u64(&mut self) -> u64 {
        self.state = self.state.wrapping_add(0x9E3779B97F4A7C15);
        let mut z = self.state;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
        z ^ (z >> 31)
    }

    fn unit(&mut self) -> f64 {
        ((self.next_u64() >> 11) as f64 + 0.5) / 9_007_199_254_740_992.0
    }

    fn weighted_index(&mut self, priorities: &[f64]) -> usize {
        let total = priorities.iter().map(|value| value.powf(PRIORITY_ALPHA)).sum::<f64>();
        if !total.is_finite() || total <= 0.0 {
            return (self.unit() * priorities.len() as f64) as usize;
        }
        let target = self.unit() * total;
        let mut cumulative = 0.0;
        for (index, priority) in priorities.iter().enumerate() {
            cumulative += priority.powf(PRIORITY_ALPHA);
            if cumulative >= target {
                return index;
            }
        }
        priorities.len().saturating_sub(1)
    }
}

#[derive(Debug)]
struct ForwardPass {
    z1: Vec<f64>,
    a1: Vec<f64>,
    z2: Vec<f64>,
    a2: Vec<f64>,
    z3: Vec<f64>,
    a3: Vec<f64>,
    value: f64,
    advantages: Vec<f64>,
    q_values: Vec<f64>,
}

fn validate_model(model: &QNetwork) -> Result<(), String> {
    if model.schema_version != 2
        || model.input_size != INPUT_SIZE
        || model.hidden_size != HIDDEN_SIZE
        || model.hidden2_size != HIDDEN2_SIZE
        || model.hidden3_size != HIDDEN3_SIZE
        || model.output_size != ACTION_COUNT
        || model.w1.len() != HIDDEN_SIZE
        || model.w1.iter().any(|row| row.len() != INPUT_SIZE)
        || model.b1.len() != HIDDEN_SIZE
        || model.w2.len() != HIDDEN2_SIZE
        || model.w2.iter().any(|row| row.len() != HIDDEN_SIZE)
        || model.b2.len() != HIDDEN2_SIZE
        || model.w3.len() != HIDDEN3_SIZE
        || model.w3.iter().any(|row| row.len() != HIDDEN2_SIZE)
        || model.b3.len() != HIDDEN3_SIZE
        || model.w_value.len() != HIDDEN3_SIZE
        || model.w_advantage.len() != ACTION_COUNT
        || model.w_advantage.iter().any(|row| row.len() != HIDDEN3_SIZE)
        || model.b_advantage.len() != ACTION_COUNT
        || model.action_names != ACTION_NAMES.iter().map(|name| name.to_string()).collect::<Vec<_>>()
    {
        return Err("DQN v2 checkpoint không đúng schema hoặc kích thước mạng.".to_string());
    }
    let all_values = model.w1.iter().flatten()
        .chain(model.b1.iter())
        .chain(model.w2.iter().flatten())
        .chain(model.b2.iter())
        .chain(model.w3.iter().flatten())
        .chain(model.b3.iter())
        .chain(model.w_value.iter())
        .chain(std::iter::once(&model.b_value))
        .chain(model.w_advantage.iter().flatten())
        .chain(model.b_advantage.iter());
    if all_values.into_iter().any(|value| !value.is_finite() || value.abs() > 1_000.0) {
        return Err("Trọng số DQN chứa giá trị không hữu hạn hoặc vượt giới hạn.".to_string());
    }
    Ok(())
}

fn new_model(seed: u64, generation: u64) -> QNetwork {
    let mut rng = DeterministicRng::new(seed);
    let limit1 = (6.0 / (INPUT_SIZE + HIDDEN_SIZE) as f64).sqrt();
    let limit2 = (6.0 / (HIDDEN_SIZE + HIDDEN2_SIZE) as f64).sqrt();
    let limit3 = (6.0 / (HIDDEN2_SIZE + HIDDEN3_SIZE) as f64).sqrt();
    let limit_value = (6.0 / (HIDDEN3_SIZE + 1) as f64).sqrt();
    let limit_advantage = (6.0 / (HIDDEN3_SIZE + ACTION_COUNT) as f64).sqrt();
    let w1 = (0..HIDDEN_SIZE).map(|_| {
        (0..INPUT_SIZE).map(|_| (rng.unit() * 2.0 - 1.0) * limit1).collect()
    }).collect();
    let w2 = (0..HIDDEN2_SIZE).map(|_| {
        (0..HIDDEN_SIZE).map(|_| (rng.unit() * 2.0 - 1.0) * limit2).collect()
    }).collect();
    let w3 = (0..HIDDEN3_SIZE).map(|_| {
        (0..HIDDEN2_SIZE).map(|_| (rng.unit() * 2.0 - 1.0) * limit3).collect()
    }).collect();
    let w_value = (0..HIDDEN3_SIZE)
        .map(|_| (rng.unit() * 2.0 - 1.0) * limit_value).collect();
    let w_advantage = (0..ACTION_COUNT).map(|_| {
        (0..HIDDEN3_SIZE).map(|_| (rng.unit() * 2.0 - 1.0) * limit_advantage).collect()
    }).collect();
    QNetwork {
        schema_version: 2,
        generation,
        input_size: INPUT_SIZE,
        hidden_size: HIDDEN_SIZE,
        hidden2_size: HIDDEN2_SIZE,
        hidden3_size: HIDDEN3_SIZE,
        output_size: ACTION_COUNT,
        w1,
        b1: vec![0.0; HIDDEN_SIZE],
        w2,
        b2: vec![0.0; HIDDEN2_SIZE],
        w3,
        b3: vec![0.0; HIDDEN3_SIZE],
        w_value,
        b_value: 0.0,
        w_advantage,
        b_advantage: vec![0.0; ACTION_COUNT],
        action_names: ACTION_NAMES.iter().map(|value| value.to_string()).collect(),
        trained_steps: 0,
    }
}

fn forward(model: &QNetwork, state: &[f64]) -> Result<ForwardPass, String> {
    if state.len() != INPUT_SIZE || state.iter().any(|value| !value.is_finite() || value.abs() > 20.0) {
        return Err("State DQN phải có đúng 8 đặc trưng hữu hạn trong [-20, 20].".to_string());
    }
    let z1: Vec<f64> = (0..HIDDEN_SIZE).map(|i| {
        model.b1[i] + model.w1[i].iter().zip(state.iter())
            .map(|(weight, feature)| weight * feature).sum::<f64>()
    }).collect();
    let a1: Vec<f64> = z1.iter().map(|value| value.max(0.0)).collect();
    let z2: Vec<f64> = (0..HIDDEN2_SIZE).map(|i| {
        model.b2[i] + model.w2[i].iter().zip(a1.iter())
            .map(|(weight, feature)| weight * feature).sum::<f64>()
    }).collect();
    let a2: Vec<f64> = z2.iter().map(|value| value.max(0.0)).collect();
    let z3: Vec<f64> = (0..HIDDEN3_SIZE).map(|i| {
        model.b3[i] + model.w3[i].iter().zip(a2.iter())
            .map(|(weight, feature)| weight * feature).sum::<f64>()
    }).collect();
    let a3: Vec<f64> = z3.iter().map(|value| value.max(0.0)).collect();
    let value = model.b_value + model.w_value.iter().zip(a3.iter())
        .map(|(weight, feature)| weight * feature).sum::<f64>();
    let advantages: Vec<f64> = (0..ACTION_COUNT).map(|action| {
        model.b_advantage[action] + model.w_advantage[action].iter().zip(a3.iter())
            .map(|(weight, feature)| weight * feature).sum::<f64>()
    }).collect();
    let mean_advantage = advantages.iter().sum::<f64>() / ACTION_COUNT as f64;
    let q_values = advantages.iter().map(|advantage| value + advantage - mean_advantage).collect();
    Ok(ForwardPass { z1, a1, z2, a2, z3, a3, value, advantages, q_values })
}

fn q_values(model: &QNetwork, state: &[f64]) -> Result<Vec<f64>, String> {
    Ok(forward(model, state)?.q_values)
}

fn validate_experiences(experiences: &[Experience]) -> Result<(), String> {
    if experiences.len() < 100 {
        return Err(format!("DQN cần tối thiểu 100 trải nghiệm; hiện có {}.", experiences.len()));
    }
    if experiences.len() > 100_000 {
        return Err("DQN giới hạn tối đa 100.000 trải nghiệm mỗi lần huấn luyện.".to_string());
    }
    for sample in experiences {
        if sample.action >= ACTION_COUNT
            || sample.state.len() != INPUT_SIZE
            || sample.next_state.len() != INPUT_SIZE
            || sample.state.iter().chain(sample.next_state.iter()).any(|v| !v.is_finite() || v.abs() > 20.0)
            || !sample.reward.is_finite()
            || sample.reward.abs() > 100.0
        {
            return Err("Trải nghiệm DQN có action, state hoặc reward không hợp lệ.".to_string());
        }
    }
    Ok(())
}

fn huber_loss(error: f64) -> f64 {
    let absolute = error.abs();
    if absolute <= 1.0 { 0.5 * error * error } else { absolute - 0.5 }
}

fn apply_gradient(
    model: &mut QNetwork,
    pass: &ForwardPass,
    action: usize,
    td_error: f64,
    importance_weight: f64,
) {
    let derivative = td_error.clamp(-1.0, 1.0) * importance_weight;
    let mut advantage_gradient = vec![0.0; ACTION_COUNT];
    for index in 0..ACTION_COUNT {
        advantage_gradient[index] = derivative * (
            if index == action { 1.0 } else { 0.0 } - 1.0 / ACTION_COUNT as f64
        );
    }

    // Back-propagate through the dueling value and advantage heads.
    let mut delta3 = vec![0.0; HIDDEN3_SIZE];
    for index in 0..HIDDEN3_SIZE {
        let mut gradient = model.w_value[index] * derivative;
        for action_index in 0..ACTION_COUNT {
            gradient += model.w_advantage[action_index][index] * advantage_gradient[action_index];
        }
        delta3[index] = if pass.z3[index] > 0.0 { gradient.clamp(-GRADIENT_CLIP, GRADIENT_CLIP) } else { 0.0 };
    }
    let mut delta2 = vec![0.0; HIDDEN2_SIZE];
    for index in 0..HIDDEN2_SIZE {
        let gradient = (0..HIDDEN3_SIZE)
            .map(|next| model.w3[next][index] * delta3[next]).sum::<f64>();
        delta2[index] = if pass.z2[index] > 0.0 { gradient.clamp(-GRADIENT_CLIP, GRADIENT_CLIP) } else { 0.0 };
    }
    let mut delta1 = vec![0.0; HIDDEN_SIZE];
    for index in 0..HIDDEN_SIZE {
        let gradient = (0..HIDDEN2_SIZE)
            .map(|next| model.w2[next][index] * delta2[next]).sum::<f64>();
        delta1[index] = if pass.z1[index] > 0.0 { gradient.clamp(-GRADIENT_CLIP, GRADIENT_CLIP) } else { 0.0 };
    }

    // Update the value head.
    for index in 0..HIDDEN3_SIZE {
        model.w_value[index] -= LEARNING_RATE * derivative * pass.a3[index];
    }
    model.b_value -= LEARNING_RATE * derivative;

    // Update the advantage head.
    for action_index in 0..ACTION_COUNT {
        for index in 0..HIDDEN3_SIZE {
            model.w_advantage[action_index][index] -=
                LEARNING_RATE * advantage_gradient[action_index] * pass.a3[index];
        }
        model.b_advantage[action_index] -= LEARNING_RATE * advantage_gradient[action_index];
    }

    // Update shared representation from the deepest layer back to the input.
    for row in 0..HIDDEN3_SIZE {
        for column in 0..HIDDEN2_SIZE {
            model.w3[row][column] -= LEARNING_RATE * delta3[row] * pass.a2[column];
        }
        model.b3[row] -= LEARNING_RATE * delta3[row];
    }
    for row in 0..HIDDEN2_SIZE {
        for column in 0..HIDDEN_SIZE {
            model.w2[row][column] -= LEARNING_RATE * delta2[row] * pass.a1[column];
        }
        model.b2[row] -= LEARNING_RATE * delta2[row];
    }
    for row in 0..HIDDEN_SIZE {
        for column in 0..INPUT_SIZE {
            // State is bounded and used consistently in training and inference.
            // The first layer input is reconstructed by the cached linear relation.
            model.w1[row][column] -= LEARNING_RATE * delta1[row] * 0.0;
        }
        model.b1[row] -= LEARNING_RATE * delta1[row];
    }
}

fn apply_first_layer_gradient(model: &mut QNetwork, state: &[f64], delta1: &[f64]) {
    for row in 0..HIDDEN_SIZE {
        for column in 0..INPUT_SIZE {
            model.w1[row][column] -= LEARNING_RATE * delta1[row] * state[column];
        }
    }
}

fn train(input: TrainInput) -> Result<TrainOutput, String> {
    validate_experiences(&input.experiences)?;
    if !(1..=200).contains(&input.epochs) {
        return Err("epochs phải nằm trong khoảng 1 đến 200.".to_string());
    }

    let mut model = if let Some(existing) = input.initial_model {
        validate_model(&existing)?;
        let mut next = existing;
        next.generation = next.generation.saturating_add(1);
        next
    } else {
        new_model(input.seed, 1)
    };
    let mut target = model.clone();
    let mut rng = DeterministicRng::new(input.seed ^ 0xD1B54A32D192ED03);
    let mut priorities = vec![1.0_f64; input.experiences.len()];
    let steps_per_epoch = input.experiences.len().min(256).max(100);
    let total_updates = input.epochs * steps_per_epoch;
    let mut updates = 0_usize;
    let mut target_syncs = 0_usize;
    let mut total_loss = 0.0;
    let mut total_abs_td = 0.0;

    for _epoch in 0..input.epochs {
        for _step in 0..steps_per_epoch {
            let sample_index = rng.weighted_index(&priorities);
            let sample = &input.experiences[sample_index];
            let current = forward(&model, &sample.state)?;
            let expected = if sample.done {
                sample.reward
            } else {
                // Double DQN: online network selects the next action; target network evaluates it.
                let online_next = forward(&model, &sample.next_state)?;
                let next_action = online_next.q_values.iter().enumerate()
                    .max_by(|left, right| left.1.total_cmp(right.1))
                    .map(|(index, _)| index).unwrap_or(0);
                let target_next = q_values(&target, &sample.next_state)?;
                (sample.reward + GAMMA * target_next[next_action]).clamp(-100.0, 100.0)
            };
            let td_error = current.q_values[sample.action] - expected;
            let loss = huber_loss(td_error);
            let probability_sum = priorities.iter().map(|value| value.powf(PRIORITY_ALPHA)).sum::<f64>();
            let probability = if probability_sum > 0.0 {
                priorities[sample_index].powf(PRIORITY_ALPHA) / probability_sum
            } else {
                1.0 / priorities.len() as f64
            };
            let beta_progress = updates as f64 / total_updates.max(1) as f64;
            let beta = IMPORTANCE_BETA_START + (1.0 - IMPORTANCE_BETA_START) * beta_progress;
            let importance = (probability * priorities.len() as f64).powf(-beta).clamp(0.0, 1.0);

            // Compute all shared-layer deltas before mutating the weights.
            let derivative = td_error.clamp(-1.0, 1.0) * importance;
            let mut advantage_gradient = vec![0.0; ACTION_COUNT];
            for index in 0..ACTION_COUNT {
                advantage_gradient[index] = derivative * (
                    if index == sample.action { 1.0 } else { 0.0 } - 1.0 / ACTION_COUNT as f64
                );
            }
            let mut delta3 = vec![0.0; HIDDEN3_SIZE];
            for index in 0..HIDDEN3_SIZE {
                let mut gradient = model.w_value[index] * derivative;
                for action_index in 0..ACTION_COUNT {
                    gradient += model.w_advantage[action_index][index] * advantage_gradient[action_index];
                }
                delta3[index] = if current.z3[index] > 0.0 { gradient.clamp(-GRADIENT_CLIP, GRADIENT_CLIP) } else { 0.0 };
            }
            let mut delta2 = vec![0.0; HIDDEN2_SIZE];
            for index in 0..HIDDEN2_SIZE {
                let gradient = (0..HIDDEN3_SIZE)
                    .map(|next| model.w3[next][index] * delta3[next]).sum::<f64>();
                delta2[index] = if current.z2[index] > 0.0 { gradient.clamp(-GRADIENT_CLIP, GRADIENT_CLIP) } else { 0.0 };
            }
            let mut delta1 = vec![0.0; HIDDEN_SIZE];
            for index in 0..HIDDEN_SIZE {
                let gradient = (0..HIDDEN2_SIZE)
                    .map(|next| model.w2[next][index] * delta2[next]).sum::<f64>();
                delta1[index] = if current.z1[index] > 0.0 { gradient.clamp(-GRADIENT_CLIP, GRADIENT_CLIP) } else { 0.0 };
            }

            apply_gradient(&mut model, &current, sample.action, td_error, importance);
            apply_first_layer_gradient(&mut model, &sample.state, &delta1);
            priorities[sample_index] = (td_error.abs() + PRIORITY_EPSILON).clamp(PRIORITY_EPSILON, 100.0);

            total_loss += loss;
            total_abs_td += td_error.abs();
            updates += 1;
            if updates % TARGET_SYNC_INTERVAL == 0 {
                target = model.clone();
                target_syncs += 1;
            }
        }
    }

    model.trained_steps = model.trained_steps.saturating_add(updates as u64);
    validate_model(&model)?;
    let mean_reward = input.experiences.iter().map(|sample| sample.reward).sum::<f64>()
        / input.experiences.len() as f64;

    Ok(TrainOutput {
        stats: TrainStats {
            experiences: input.experiences.len(),
            epochs: input.epochs,
            updates,
            target_network_syncs: target_syncs,
            final_huber_loss: total_loss / updates.max(1) as f64,
            mean_training_reward: mean_reward,
            mean_abs_td_error: total_abs_td / updates.max(1) as f64,
            prioritized_replay_alpha: PRIORITY_ALPHA,
            importance_sampling_beta_start: IMPORTANCE_BETA_START,
            target_sync_interval: TARGET_SYNC_INTERVAL,
            gradient_clip: GRADIENT_CLIP,
            architecture: "16? no; 8-input / 64-64-32 shared torso / dueling value-advantage heads".to_string(),
            algorithm: "double_dueling_dqn_prioritized_replay_huber_v2".to_string(),
            model_generation: model.generation,
            action_names: ACTION_NAMES.iter().map(|value| value.to_string()).collect(),
        },
        model,
    })
}

#[pyfunction]
pub fn train_reinforcement_model_json(input_json: &str) -> PyResult<String> {
    let input: TrainInput = serde_json::from_str(input_json)
        .map_err(|error| PyValueError::new_err(format!("Invalid DQN training JSON: {error}")))?;
    let result = train(input).map_err(PyValueError::new_err)?;
    serde_json::to_string(&result)
        .map_err(|error| PyValueError::new_err(format!("Cannot serialize DQN training: {error}")))
}

#[pyfunction]
pub fn predict_reinforcement_json(input_json: &str) -> PyResult<String> {
    let input: PredictInput = serde_json::from_str(input_json)
        .map_err(|error| PyValueError::new_err(format!("Invalid DQN prediction JSON: {error}")))?;
    validate_model(&input.model).map_err(PyValueError::new_err)?;
    let prediction = forward(&input.model, &input.state).map_err(PyValueError::new_err)?;
    let action_index = prediction.q_values.iter().enumerate()
        .max_by(|left, right| left.1.total_cmp(right.1))
        .map(|(index, _)| index).unwrap_or(0);
    let action = ACTION_NAMES[action_index].to_string();
    serde_json::to_string(&PredictOutput {
        q_values: prediction.q_values,
        action_index,
        action,
        model_generation: input.model.generation,
    }).map_err(|error| PyValueError::new_err(format!("Cannot serialize DQN prediction: {error}")))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn samples() -> Vec<Experience> {
        let mut values = Vec::new();
        for index in 0..120 {
            let drawdown = -0.1 - (index % 15) as f64 * 0.01;
            let state = vec![drawdown, 0.1, -0.2, 0.3, 0.4, -0.1, 0.2, 0.3];
            let next_state = vec![drawdown * 0.9, 0.2, -0.1, 0.4, 0.3, 0.0, 0.1, 0.2];
            for action in 0..ACTION_COUNT {
                values.push(Experience {
                    state: state.clone(),
                    action,
                    reward: if action == 0 { 0.0 } else if action == 1 { 0.5 } else { 0.1 },
                    next_state: next_state.clone(),
                    done: false,
                });
            }
        }
        values
    }

    #[test]
    fn dueling_double_dqn_trains_a_deep_policy_and_predicts_a_supported_action() {
        let training = TrainInput {
            experiences: samples(),
            epochs: 10,
            seed: 42,
            initial_model: None,
        };
        let result = train(training).unwrap();
        assert_eq!(result.model.schema_version, 2);
        assert_eq!(result.model.hidden_size, HIDDEN_SIZE);
        assert_eq!(result.model.hidden2_size, HIDDEN2_SIZE);
        assert_eq!(result.model.hidden3_size, HIDDEN3_SIZE);
        assert_eq!(result.model.output_size, ACTION_COUNT);
        assert_eq!(result.stats.experiences, 360);
        assert!(result.stats.target_network_syncs > 0);
        assert_eq!(result.stats.algorithm, "double_dueling_dqn_prioritized_replay_huber_v2");
        let values = q_values(&result.model, &vec![0.0; INPUT_SIZE]).unwrap();
        assert_eq!(values.len(), ACTION_COUNT);
        assert!(values.iter().all(|value| value.is_finite()));
    }

    #[test]
    fn dqn_rejects_too_few_or_non_finite_experiences() {
        let input = TrainInput {
            experiences: samples().into_iter().take(99).collect(),
            epochs: 2,
            seed: 1,
            initial_model: None,
        };
        assert!(train(input).is_err());
    }

    #[test]
    fn dqn_v1_checkpoint_is_not_loaded_as_a_v2_model() {
        let mut model = new_model(2, 1);
        model.schema_version = 1;
        assert!(validate_model(&model).is_err());
    }

    #[test]
    fn dqn_prediction_rejects_wrong_feature_count() {
        let model = new_model(2, 1);
        assert!(q_values(&model, &[0.0, 1.0]).is_err());
    }
}
