use crate::config::Audio;
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::SampleFormat;
use std::sync::mpsc::{self, Receiver, Sender};

pub fn start(config: Audio, tx: Sender<Vec<i16>>) -> Result<u32, String> {
    let (rate, channels) = choose_input(&config)?;
    std::thread::spawn(move || {
        if let Err(error) = run(config, tx, rate, channels) {
            eprintln!("audio disabled: {error}");
        }
    });
    Ok(rate)
}

fn choose_input(config: &Audio) -> Result<(u32, u16), String> {
    let host = cpal::default_host();
    let device = host
        .default_input_device()
        .ok_or_else(|| "no input device".to_string())?;
    let supported = device
        .default_input_config()
        .map_err(|error| error.to_string())?;
    let wanted = config.sample_rate.max(1);

    if let Ok(ranges) = device.supported_input_configs() {
        for range in ranges {
            if range.channels() == 1
                && range.min_sample_rate().0 <= wanted
                && range.max_sample_rate().0 >= wanted
            {
                return Ok((wanted, 1));
            }
        }
    }

    Ok((supported.sample_rate().0, supported.channels()))
}

fn run(config: Audio, tx: Sender<Vec<i16>>, rate: u32, channels: u16) -> Result<(), String> {
    let host = cpal::default_host();
    let device = host
        .default_input_device()
        .ok_or_else(|| "no input device".to_string())?;

    let supported = device
        .default_input_config()
        .map_err(|error| error.to_string())?;
    let sample_format = supported.sample_format();

    let stream_config = cpal::StreamConfig {
        channels,
        sample_rate: cpal::SampleRate(rate),
        buffer_size: cpal::BufferSize::Default,
    };

    let (sample_tx, sample_rx) = mpsc::sync_channel::<Vec<f32>>(16);

    let error_callback = |error| eprintln!("audio stream error: {error}");

    let stream = match sample_format {
        SampleFormat::F32 => device.build_input_stream(
            &stream_config,
            move |data: &[f32], _| {
                let _ = sample_tx.try_send(data.to_vec());
            },
            error_callback,
            None,
        ),
        SampleFormat::I16 => {
            let converted = sample_tx.clone();
            device.build_input_stream(
                &stream_config,
                move |data: &[i16], _| {
                    let floats = data
                        .iter()
                        .map(|item| *item as f32 / 32768.0)
                        .collect();
                    let _ = converted.try_send(floats);
                },
                error_callback,
                None,
            )
        }
        other => return Err(format!("unsupported sample format: {other:?}")),
    }
    .map_err(|error| error.to_string())?;

    stream.play().map_err(|error| error.to_string())?;
    vad_loop(sample_rx, config, tx, rate);
    Ok(())
}

fn vad_loop(
    samples: Receiver<Vec<f32>>,
    config: Audio,
    tx: Sender<Vec<i16>>,
    rate: u32,
) {
    let threshold = config.energy_threshold;
    let silence_limit = (rate as f32 * config.silence_ms as f32 / 1000.0) as usize;
    let max_samples = (rate as f32 * config.max_utterance_s as f32) as usize;

    let mut recording = false;
    let mut buffer: Vec<f32> = Vec::new();
    let mut silence = 0usize;

    for chunk in samples {
        let rms = if chunk.is_empty() {
            0.0
        } else {
            let sum: f32 = chunk.iter().map(|item| item * item).sum();
            (sum / chunk.len() as f32).sqrt()
        };

        if !recording && rms >= threshold {
            recording = true;
            buffer.clear();
            silence = 0;
        }

        if recording {
            buffer.extend_from_slice(&chunk);

            if rms < threshold {
                silence += chunk.len();
            } else {
                silence = 0;
            }

            if silence >= silence_limit || buffer.len() >= max_samples {
                let pcm: Vec<i16> = buffer
                    .iter()
                    .map(|item| (item.clamp(-1.0, 1.0) * 32767.0) as i16)
                    .collect();
                let _ = tx.send(pcm);
                recording = false;
                buffer.clear();
                silence = 0;
            }
        }
    }
}
