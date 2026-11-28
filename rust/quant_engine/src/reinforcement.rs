//! Small native DQN policy for drawdown-triggered, research-only learning.
//! The policy can gate future research entries; it never controls position exits.
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use serde::{Deserialize, Serialize};

pub const INPUT_SIZE: usize = 8;
pub const HIDDEN_SIZE: usize = 12;
pub const ACTION_COUNT: usize = 3;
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
    pub output_size: usize,
    pub w1: Vec<Vec<f64>>,
    pub b1: Vec<f64>,
    pub w2: Vec<Vec<f64>>,
    pub b2: Vec<f64>,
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
    final_td_loss: f64,
    mean_training_reward: f64,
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
    fn new(seed: u64) -> Self { Self { state: seed } }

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

    fn shuffle(&mut self, values: &mut [usize]) {
        for index in (1..values.len()).rev() {
            let other = (self.unit() * (index + 1) as f64) as usize;
            values.swap(index, other.min(index));
        }
    }
}

fn validate_model(model: &QNetwork) -> Result<(), String> {
    if model.schema_version != 1
        || model.input_size != INPUT_SIZE
        || model.hidden_size != HIDDEN_SIZE
        || model.output_size != ACTION_COUNT
        || model.w1.len() != HIDDEN_SIZE
        || model.w1.iter().any(|row| row.len() != INPUT_SIZE)
        || model.b1.len() != HIDDEN_SIZE
        || model.w2.len() != ACTION_COUNT
        || model.w2.iter().any(|row| row.len() != HIDDEN_SIZE)
        || model.b2.len() != ACTION_COUNT
    {
        return Err("Mô hình DQN không đúng schema hoặc kích thước mạng.".to_string());
    }
    let all_values = model.w1.iter().flatten()
        .chain(model.b1.iter())
        .chain(model.w2.iter().flatten())
        .chain(model.b2.iter());
    if all_values.clone().any(|value| !value.is_finite() || value.abs() > 1_000.0) {
        return Err("Trọng số DQN chứa giá trị không hữu hạn hoặc vượt giới hạn.".to_string());
    }
    Ok(())
}

fn new_model(seed: u64, generation: u64) -> QNetwork {
    let mut rng = DeterministicRng::new(seed);
    let limit1 = (6.0 / (INPUT_SIZE + HIDDEN_SIZE) as f64).sqrt();
    let limit2 = (6.0 / (HIDDEN_SIZE + ACTION_COUNT) as f64).sqrt();
    let w1 = (0..HIDDEN_SIZE).map(|_| {
        (0..INPUT_SIZE).map(|_| (rng.unit() * 2.0 - 1.0) * limit1).collect()
    }).collect();
    let w2 = (0..ACTION_COUNT).map(|_| {
        (0..HIDDEN_SIZE).map(|_| (rng.unit() * 2.0 - 1.0) * limit2).collect()
    }).collect();
    QNetwork {
        schema_version: 1,
        generation,
        input_size: INPUT_SIZE,
        hidden_size: HIDDEN_SIZE,
        output_size: ACTION_COUNT,
        w1,
        b1: vec![0.0; HIDDEN_SIZE],
        w2,
        b2: vec![0.0; ACTION_COUNT],
        action_names: ACTION_NAMES.iter().map(|value| value.to_string()).collect(),
        trained_steps: 0,
    }
}

fn forward(model: &QNetwork, state: &[f64]) -> Result<(Vec<f64>, Vec<f64>), String> {
    if state.len() != INPUT_SIZE || state.iter().any(|value| !value.is_finite()) {
        return Err("State DQN phải có đúng 8 đặc trưng hữu hạn.".to_string());
    }
    let hidden_pre: Vec<f64> = (0..HIDDEN_SIZE).map(|hidden| {
        model.b1[hidden] + model.w1[hidden].iter().zip(state.iter())
            .map(|(weight, feature)| weight * feature).sum::<f64>()
    }).collect();
    let hidden: Vec<f64> = hidden_pre.iter().map(|value| value.max(0.0)).collect();
    let q_values: Vec<f64> = (0..ACTION_COUNT).map(|action| {
        model.b2[action] + model.w2[action].iter().zip(hidden.iter())
            .map(|(weight, value)| weight * value).sum::<f64>()
    }).collect();
    Ok((hidden_pre, q_values))
}

fn q_values(model: &QNetwork, state: &[f64]) -> Result<Vec<f64>, String> {
    let (_, values) = forward(model, state)?;
    Ok(values)
}

fn validate_experiences(experiences: &[Experience]) -> Result<(), String> {
    if experiences.len() < 100 {
        return Err(format!(
            "DQN cần tối thiểu 100 trải nghiệm; hiện có {}.",
            experiences.len()
        ));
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

fn train(input: TrainInput) -> Result<TrainOutput, String> {
    validate_experiences(&input.experiences)?;
    if !(1..=500).contains(&input.epochs) {
        return Err("epochs phải nằm trong khoảng 1 đến 500.".to_string());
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
    let mut indices: Vec<usize> = (0..input.experiences.len()).collect();
    let gamma = 0.90;
    let learning_rate = 0.0015;
    let mut updates = 0_usize;
    let mut target_syncs = 0_usize;
    let mut last_loss = 0.0;

    for epoch in 0..input.epochs {
        rng.shuffle(&mut indices);
        let mut epoch_loss = 0.0;
        for index in &indices {
            let sample = &input.experiences[*index];
            let (hidden_pre, prediction) = forward(&model, &sample.state)?;
            let next_max = if sample.done {
                0.0
            } else {
                q_values(&target, &sample.next_state)?.into_iter()
                    .fold(f64::NEG_INFINITY, f64::max)
            };
            let expected = (sample.reward + gamma * next_max).clamp(-100.0, 100.0);
            let error = (prediction[sample.action] - expected).clamp(-5.0, 5.0);
            epoch_loss += error * error;

            let hidden: Vec<f64> = hidden_pre.iter().map(|value| value.max(0.0)).collect();
            let mut hidden_gradient = vec![0.0; HIDDEN_SIZE];
            for hidden_index in 0..HIDDEN_SIZE {
                hidden_gradient[hidden_index] =
                    model.w2[sample.action][hidden_index] * error;
                if hidden_pre[hidden_index] <= 0.0 {
                    hidden_gradient[hidden_index] = 0.0;
                }
            }

            // Semi-gradient Q-learning update: only the selected action head is trained.
            for hidden_index in 0..HIDDEN_SIZE {
                model.w2[sample.action][hidden_index] -=
                    learning_rate * error * hidden[hidden_index];
            }
            model.b2[sample.action] -= learning_rate * error;
            for hidden_index in 0..HIDDEN_SIZE {
                let gradient = hidden_gradient[hidden_index].clamp(-10.0, 10.0);
                for feature in 0..INPUT_SIZE {
                    model.w1[hidden_index][feature] -=
                        learning_rate * gradient * sample.state[feature];
                }
                model.b1[hidden_index] -= learning_rate * gradient;
            }
            updates += 1;
        }
        last_loss = epoch_loss / input.experiences.len() as f64;
        if (epoch + 1) % 5 == 0 {
            target = model.clone();
            target_syncs += 1;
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
            final_td_loss: last_loss,
            mean_training_reward: mean_reward,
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
    let values = q_values(&input.model, &input.state).map_err(PyValueError::new_err)?;
    let action_index = values.iter().enumerate()
        .max_by(|left, right| left.1.total_cmp(right.1))
        .map(|(index, _)| index)
        .unwrap_or(0);
    let action = ACTION_NAMES[action_index].to_string();
    serde_json::to_string(&PredictOutput {
        q_values: values,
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
                    done: action == 0,
                });
            }
        }
        values
    }

    #[test]
    fn dqn_trains_a_two_layer_policy_and_predicts_a_supported_action() {
        let training = TrainInput {
            experiences: samples(),
            epochs: 10,
            seed: 42,
            initial_model: None,
        };
        let result = train(training).unwrap();
        assert_eq!(result.model.hidden_size, HIDDEN_SIZE);
        assert_eq!(result.model.output_size, ACTION_COUNT);
        assert_eq!(result.stats.experiences, 360);
        assert_eq!(result.stats.target_network_syncs, 2);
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
    fn dqn_prediction_rejects_wrong_feature_count() {
        let model = new_model(2, 1);
        assert!(q_values(&model, &[0.0, 1.0]).is_err());
    }
}
