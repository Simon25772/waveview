use super::{number, Answer, State, Wave};
use crate::analysis::eye::{EyeInput, EyeReport, EyeSetup, FoldedEye};
use std::{borrow::Cow, collections::BTreeMap};

#[derive(Clone)]
pub(super) struct Eye {
    pub(super) mask: Option<crate::analysis::eye::display::Mask>,
    pub(super) waves: Vec<String>,
    pub(super) folded: std::sync::Arc<FoldedEye>,
    pub(super) report: EyeReport,
}
struct Source<'a> {
    wave: &'a Wave,
    y: Cow<'a, [f64]>,
}
impl<'a> Source<'a> {
    fn convert(wave: &'a Wave) -> Result<Self, String> {
        if !matches!(
            wave.unit.as_str(),
            "s" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs" | "as"
        ) {
            return Err("eye input requires time coordinates".into());
        }
        let y = if let Some(a) = wave.analog() {
            Cow::Borrowed(a)
        } else if wave.width == 1 {
            Cow::Owned(
                (0..wave.x().len())
                    .map(|i| match wave.val(i).as_str() {
                        "0" => 0.0,
                        "1" => 1.0,
                        _ => f64::NAN,
                    })
                    .collect(),
            )
        } else {
            return Err("eye input must be analog or one logic bit".into());
        };
        Ok(Self { wave, y })
    }
    fn input(&self) -> EyeInput<'_> {
        EyeInput {
            x: self.wave.x(),
            y: &self.y,
            time_scale: self.wave.factor(),
            step: self.wave.width > 0,
        }
    }
}
fn opts<'a>(words: &[&'a str], keys: &[&str]) -> Result<BTreeMap<&'a str, &'a str>, String> {
    words
        .iter()
        .map(|w| {
            w.split_once('=')
                .filter(|(k, _)| keys.contains(k))
                .ok_or_else(|| format!("unrecognized eye option {w}"))
        })
        .collect()
}
impl State {
    pub(super) fn eye_command(&mut self, args: &[&str]) -> Answer {
        match args {
            ["sx_create_eye", names, words @ ..] => {
                let settings = opts(
                    words,
                    &[
                        "ui",
                        "trigger",
                        "phase",
                        "start_t",
                        "stop_t",
                        "start_i",
                        "stop_i",
                        "trigsig",
                        "trig_edge",
                        "trig_level",
                        "datarate",
                        "skipfreq",
                    ],
                )?;
                let get = |k, d| settings.get(k).copied().unwrap_or(d);
                let mut ui = number(settings.get("ui").ok_or("eye width ui= is required")?)?;
                if matches!(get("datarate", "0"), "1" | "true") {
                    ui = 1.0 / ui;
                }
                let phase = number(get("phase", "0"))?;
                let mut clock = vec![];
                let interval = match get("trigger", "UI").to_uppercase().as_str() {
                    "UI" => Some(ui),
                    "HALFUI" => Some(ui * 0.5),
                    "EXT" => {
                        let waves = self.resolve_waves(
                            settings
                                .get("trigsig")
                                .ok_or("external clock requires trigsig")?,
                        )?;
                        let source = Source::convert(self.wave(&waves[0])?)?;
                        let input = source.input();
                        let level = match get("trig_level", "AUTO") {
                            "AUTO" => {
                                let min = input.y.iter().copied().fold(f64::INFINITY, f64::min);
                                let max = input.y.iter().copied().fold(f64::NEG_INFINITY, f64::max);
                                (max + min) * 0.5
                            }
                            v => number(v)?,
                        };
                        let (rise, fall) = match get("trig_edge", "RISE").to_uppercase().as_str() {
                            "RISE" => (true, false),
                            "FALL" => (false, true),
                            "BOTH" => (true, true),
                            _ => return Err("invalid external trigger edge".into()),
                        };
                        clock.extend(input.crossings(level, rise, fall));
                        None
                    }
                    _ => Some(number(get("trigger", ""))?),
                };
                let setup = EyeSetup {
                    ui,
                    interval,
                    phase,
                    start: settings
                        .get("start_t")
                        .map(|v| number(v))
                        .transpose()?
                        .unwrap_or(f64::NEG_INFINITY),
                    stop: settings
                        .get("stop_t")
                        .map(|v| number(v))
                        .transpose()?
                        .unwrap_or(f64::INFINITY),
                    first: get("start_i", "0")
                        .parse()
                        .map_err(|_| "invalid starting trigger")?,
                    count: settings
                        .get("stop_i")
                        .map(|s| s.parse::<usize>())
                        .transpose()
                        .map_err(|_| "invalid trigger count")?,
                    skip: get("skipfreq", "0")
                        .parse()
                        .map_err(|_| "invalid trigger skip")?,
                };
                let waves = self.resolve_waves(names)?;
                let sources = waves
                    .iter()
                    .map(|w| Source::convert(self.wave(w)?))
                    .collect::<Result<Vec<_>, String>>()?;
                let inputs = sources.iter().map(Source::input).collect::<Vec<_>>();
                let folded = FoldedEye::build(&inputs, setup, &clock)?;
                let key = self.handle("eye");
                self.eyes.insert(
                    key.clone(),
                    Eye {
                        mask: None,
                        waves,
                        folded: folded.into(),
                        report: EyeReport::new(),
                    },
                );
                Ok(key)
            }
            ["sx_measure_eye", eye, words @ ..] => {
                let settings = opts(words, &["type", "vref", "vdc", "vac", "xval"])?;
                let get = |k, d| settings.get(k).copied().unwrap_or(d);
                let e = self.eyes.get(*eye).ok_or("unknown eye")?;
                let sources = e
                    .waves
                    .iter()
                    .map(|w| Source::convert(self.wave(w)?))
                    .collect::<Result<Vec<_>, String>>()?;
                let inputs = sources.iter().map(Source::input).collect::<Vec<_>>();
                let report = e.folded.measure(
                    get("type", "opening"),
                    number(get("vref", ".5"))?,
                    number(get("vdc", "0"))?,
                    number(get("vac", "0"))?,
                    settings.get("xval").map(|n| number(n)).transpose()?,
                    &inputs,
                )?;
                self.eyes.get_mut(*eye).unwrap().report = report;
                Ok("1".into())
            }
            ["sx_query_eye", eye, name] => {
                let eye = self.eyes.get(*eye).ok_or("unknown eye")?;
                if *name == "mask_pass" {
                    if let Some(m) = &eye.mask {
                        return Ok(u8::from(m.passed).to_string());
                    }
                }
                if *name == "phase" {
                    return Ok(eye.folded.config.phase.to_string());
                }
                let value = eye
                    .report
                    .get(*name)
                    .ok_or_else(|| format!("no eye result for {name}"))?;
                Ok(value
                    .iter()
                    .map(f64::to_string)
                    .collect::<Vec<_>>()
                    .join(" "))
            }
            _ => Err("invalid eye measurement command".into()),
        }
    }
}
