//! Eye objects returned by the calculator and reused in later equations.
use super::{
    timing::{num, text},
    Calc, Trace, Value,
};
use crate::analysis::eye::{EyeInput, EyeSetup, FoldedEye};
use std::{
    io::{BufRead, BufReader},
    rc::Rc,
};

pub(in crate::ace) struct CatalogEye {
    pub folded: FoldedEye,
    input: Samples,
}
struct Samples {
    x: Vec<f64>,
    y: Vec<f64>,
    step: bool,
}
impl Samples {
    fn input(&self) -> EyeInput<'_> {
        EyeInput {
            x: &self.x,
            y: &self.y,
            step: self.step,
            time_scale: 1.,
        }
    }
    fn convert(w: Value) -> Result<Self, String> {
        match w {
            Value::Wave(t) if t.unit == "s" => Ok(Self {
                x: t.x.into_owned(),
                y: t.y.into_owned(),
                step: false,
            }),
            Value::Logic(d) if d.unit == "s" && d.width == 1 => Ok(Self {
                x: d.x.into_owned(),
                y: d.words
                    .into_words()
                    .iter()
                    .map(|s| match s.as_str() {
                        "1" => 1.,
                        "0" => 0.,
                        _ => f64::NAN,
                    })
                    .collect(),
                step: true,
            }),
            _ => Err("eye input requires an analog or one-bit time waveform".into()),
        }
    }
    fn crossings(&self) -> Result<Vec<f64>, String> {
        let (lo, hi) = self
            .y
            .iter()
            .copied()
            .filter(|v| v.is_finite())
            .fold((f64::INFINITY, f64::NEG_INFINITY), |(a, b), v| {
                (a.min(v), b.max(v))
            });
        if !(lo < hi) {
            return Err("cannot estimate crossings on a flat waveform".into());
        }
        Ok(self
            .input()
            .crossings(lo / 2. + hi / 2., true, true)
            .collect())
    }
}
fn period(src: &Samples) -> Result<f64, String> {
    let t = src.crossings()?;
    let mut delta: Vec<f64> = t
        .windows(2)
        .map(|p| p[1] - p[0])
        .filter(|v| *v > 0.)
        .collect();
    delta.sort_by(f64::total_cmp);
    let first = *delta
        .first()
        .ok_or("insufficient transitions to estimate a symbol interval")?;
    let base = delta
        .windows(2)
        .find(|p| p[1] <= 1.12 * p[0])
        .map_or(first, |p| p[0]);
    let matches: Vec<_> = delta
        .into_iter()
        .filter(|v| *v >= 0.88 * base && *v <= 1.12 * base)
        .collect();
    let n = matches.len();
    Ok(if n % 2 == 1 {
        2. * matches[n / 2]
    } else {
        matches[n / 2 - 1] + matches[n / 2]
    })
}
fn integer(args: &[Value], i: usize, default: usize) -> Result<usize, String> {
    let n = num(args, i, Some(default as f64))?;
    if n < 0. || n > usize::MAX as f64 || n.fract() != 0. {
        return Err("expected nonnegative integer".into());
    }
    Ok(n as usize)
}
fn text_choice<'a>(
    v: &'a [Value],
    i: usize,
    choices: &[&str],
    default: &'a str,
) -> Result<String, String> {
    let value = text(v, i, default)?.to_ascii_lowercase();
    if choices.contains(&value.as_str()) {
        Ok(value)
    } else {
        Err("unknown eye option".into())
    }
}
fn create<'a>(w: Value<'a>, mut args: Vec<Value<'a>>) -> Calc<'a> {
    if args.len() > 10 {
        return Err("too many create_eye arguments".into());
    }
    let data = Samples::convert(w)?;
    let mode = match args.get(1) {
        Some(Value::Real(0.)) | None | Some(Value::Missing) => "auto".into(),
        Some(Value::Real(1.)) => "user".into(),
        Some(Value::Real(2.)) => "data_rate".into(),
        _ => text(&args, 1, "auto")?
            .to_ascii_lowercase()
            .replace(' ', "_"),
    };
    let ui = match mode.as_str() {
        "auto" => period(&data)?,
        "user" => num(&args, 2, None)?,
        "data_rate" | "datarate" => 2. / num(&args, 9, None).or_else(|_| num(&args, 2, None))?,
        _ => return Err("unknown eye width mode".into()),
    };
    let first = integer(&args, 4, 0)?;
    let last = if matches!(args.get(5), Some(Value::Real(_))) {
        Some(
            integer(&args, 5, 0)?
                .checked_sub(first)
                .and_then(|n| n.checked_add(1))
                .ok_or("invalid last trigger")?,
        )
    } else {
        None
    };
    let phase = num(&args, 8, Some(0.))?;
    let start = num(&args, 6, Some(f64::NEG_INFINITY))?;
    let stop = num(&args, 7, Some(f64::INFINITY))?;
    let trigger = match args.get(3) {
        Some(Value::Real(v)) => {
            if *v == 0. {
                ui
            } else if *v == 1. {
                ui / 2.
            } else {
                *v
            }
        }
        _ => match text(&args, 3, "HALFUI")?.to_ascii_uppercase().as_str() {
            "UI" => ui,
            "HALFUI" | "HALF_UI" | "UI/2" => ui / 2.,
            s => super::number(s)?,
        },
    };
    let mut external = vec![];
    let mut interval = Some(trigger);
    if matches!(args.first(), Some(Value::Wave(_) | Value::Logic(_))) {
        let clock = Samples::convert(args.remove(0))?;
        let lo = clock.y.iter().copied().fold(f64::INFINITY, f64::min);
        let hi = clock.y.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        external = clock
            .input()
            .crossings((lo + hi) / 2., true, false)
            .collect();
        interval = None;
    }
    let folded = FoldedEye::build(
        &[data.input()],
        EyeSetup {
            ui,
            interval,
            phase,
            start,
            stop,
            first,
            count: last,
            skip: 0,
        },
        &external,
    )?;
    Ok(Value::Eye(Rc::new(CatalogEye {
        input: data,
        folded,
    })))
}
fn bounds(e: &FoldedEye) -> Result<(f64, f64), String> {
    let (lo, hi) = e
        .paths
        .iter()
        .flatten()
        .map(|p| p[1])
        .filter(|v| v.is_finite())
        .fold((f64::INFINITY, f64::NEG_INFINITY), |(a, b), y| {
            (a.min(y), b.max(y))
        });
    if lo >= hi {
        return Err("mask requires a nonzero amplitude range".into());
    }
    Ok((lo, hi))
}
type P = [f64; 2];
fn cross(a: P, b: P, c: P) -> f64 {
    (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
}
fn collides(e: &FoldedEye, center: P, w: f64, h: f64, shoulder: f64) -> bool {
    // Normalize to the mask so comparisons do not mix seconds with volts.
    let s = shoulder / w;
    let q = [
        [-0.5, 0.],
        [-0.5 + s, -0.5],
        [0.5 - s, -0.5],
        [0.5, 0.],
        [0.5 - s, 0.5],
        [-0.5 + s, 0.5],
        [-0.5, 0.],
    ];
    for path in &e.paths {
        for pair in path.windows(2) {
            let mut enter: f64 = 0.;
            let mut leave: f64 = 1.;
            let norm = |v: P| [(v[0] - center[0]) / w, (v[1] - center[1]) / h];
            let (a, b) = (norm(pair[0]), norm(pair[1]));
            if [a, b].into_iter().flatten().any(|v| !v.is_finite()) {
                continue;
            }
            for edge in q.windows(2) {
                let (u, v) = (cross(edge[0], edge[1], a), cross(edge[0], edge[1], b));
                if u < 0. && v < 0. {
                    enter = 2.;
                    break;
                }
                if u < 0. {
                    enter = enter.max(u / (u - v));
                } else if v < 0. {
                    leave = leave.min(u / (u - v));
                }
            }
            if enter <= leave {
                return true;
            }
        }
    }
    false
}
pub(super) fn supports(op: &str) -> bool {
    matches!(
        op,
        "create_eye"
            | "measure_eyesize"
            | "measure_aperture"
            | "measure_eyeopen"
            | "eye_mask"
            | "text2wave"
    )
}
pub(super) fn apply<'a>(op: &str, first: Value<'a>, args: Vec<Value<'a>>) -> Calc<'a> {
    if op == "text2wave" {
        return text_wave(first, &args);
    }
    if op == "create_eye" {
        return create(first, args);
    }
    let Value::Eye(e) = first else {
        return Err("create an eye object first".into());
    };
    let eye = &e.folded;
    let opening = |level, dc, ac| eye.measure("opening", level, dc, ac, None, &[e.input.input()]);
    let (lo, hi) = bounds(eye)?;
    if op == "eye_mask" {
        if !(3..=7).contains(&args.len()) {
            return Err("expected mask dimensions and optional bounds".into());
        }
        let lo = num(&args, 4, Some(lo))?;
        let hi = num(&args, 5, Some(hi))?;
        let y = (hi + lo) / 2.;
        let ui = eye.config.ui;
        let absolute = num(&args, 3, Some(0.))? != 0.;
        let width = num(&args, 0, None)? * if absolute { 1. } else { ui };
        let height = num(&args, 1, None)? * if absolute { 1. } else { hi - lo };
        let shoulder = num(&args, 2, None)? * if absolute { 1. } else { ui };
        if hi <= lo || width <= 0. || height <= 0. || shoulder < 0. || shoulder > width / 2. {
            return Err("invalid mask dimensions".into());
        }
        let x = if num(&args, 6, Some(0.))? != 0. {
            opening(y, 0., 0.)?["xval_center"][0]
        } else {
            ui / 2.
        };
        return Ok(Value::Real(f64::from(!collides(
            eye,
            [x, y],
            width,
            height,
            shoulder,
        ))));
    }
    if op == "measure_eyeopen" {
        if args.len() > 4 {
            return Err("invalid eye opening arguments".into());
        }
        let kind = text_choice(&args, 0, &["diamond", "rectangle", "hexagon"], "diamond")?;
        let accuracy = num(&args, 1, Some(1.))?;
        if accuracy <= 0. || accuracy > 100. {
            return Err("accuracy must be a percentage from 0 to 100".into());
        }
        let level = num(&args, 2, Some((hi + lo) / 2.))?;
        let kind_result = text_choice(&args, 3, &["width", "height"], "width")?;
        let report = opening(level, 0., 0.)?;
        let height = report["height_center"][0];
        let w = report["wh"][0];
        let midpoint = level + (report["mh"][0] - report["ml"][0]) / 2.;
        let center = [opening(midpoint, 0., 0.)?["xval_center"][0], midpoint];
        let shoulder = match kind.as_str() {
            "rectangle" => 0.,
            "hexagon" => 0.25,
            _ => 0.5,
        };
        let (mut a, mut b) = (0., 1.);
        while b - a > (accuracy / 100.).max(1e-7) {
            let ratio = (a + b) / 2.;
            if collides(eye, center, ratio * w, ratio * height, ratio * w * shoulder) {
                b = ratio;
            } else {
                a = ratio;
            }
        }
        return Ok(Value::Real(
            a * if kind_result == "width" { w } else { height },
        ));
    }
    if args.len() > 4 {
        return Err("too many eye measurement parameters".into());
    }
    let (level, dc, ac) = (
        num(&args, 0, Some(0.5))?,
        num(&args, 1, Some(0.))?,
        num(&args, 2, Some(0.))?,
    );
    let ap = op == "measure_aperture";
    let key = text(&args, 3, if ap { "aper" } else { "wh" })?.to_ascii_lowercase();
    let key = match key.as_str() {
        "centerx" => "xval_center",
        "iheight_atcenterx" => "height_center",
        "oheight_atcenterx" => "oheight_center",
        "aperture_time" => "aper",
        "min_delay" => "xmin",
        "max_delay" => "xmax",
        key => key,
    };
    let report = eye.measure(
        if ap { "aperture" } else { "opening" },
        level,
        dc,
        ac,
        None,
        &[e.input.input()],
    )?;
    Ok(Value::Real(
        *report
            .get(key)
            .and_then(|v| v.first())
            .ok_or("requested eye metric is unavailable")?,
    ))
}
fn text_wave<'a>(first: Value, args: &[Value]) -> Calc<'a> {
    let Value::Symbol(filename) = first else {
        return Err("text2wave needs a path".into());
    };
    if args.len() > 8 {
        return Err("too many text column options".into());
    }
    let idx = [
        integer(args, 0, 1)?
            .checked_sub(1)
            .ok_or("column index starts at 1")?,
        integer(args, 1, 2)?
            .checked_sub(1)
            .ok_or("column index starts at 1")?,
    ];
    let skip = [integer(args, 2, 0)?, integer(args, 3, 0)?];
    let mut cols = [vec![], vec![]];
    let reader =
        BufReader::new(std::fs::File::open(&filename).map_err(|e| format!("{filename}: {e}"))?);
    for (i, line) in reader.lines().enumerate() {
        let line = line.map_err(|e| e.to_string())?;
        let line = line.trim_start_matches('\u{feff}').trim();
        if line.is_empty() || line.starts_with(['#', '*', ';']) {
            continue;
        }
        let fields: Vec<_> = if line.contains(',') {
            line.split(',')
                .map(|s| s.trim().trim_matches('"'))
                .collect()
        } else {
            line.split_whitespace().collect()
        };
        for k in 0..2 {
            if i >= skip[k] {
                cols[k].push(super::number(fields.get(idx[k]).ok_or_else(|| {
                    format!("missing column {} on line {}", idx[k] + 1, i + 1)
                })?)?);
            }
        }
    }
    let [mut x, mut y] = cols;
    let size = x.len().min(y.len());
    x.truncate(size);
    y.truncate(size);
    if size == 0 || x.windows(2).any(|p| p[0] > p[1]) {
        return Err("text data needs ordered, nonempty samples".into());
    }
    let axis = text(args, 6, text(args, 4, "index")?)?;
    let unit = match axis {
        "s" | "ms" | "us" | "ns" | "ps" | "fs" => "s",
        "Hz" | "kHz" | "MHz" | "GHz" => "Hz",
        "V" => "V",
        "A" => "A",
        _ => "index",
    };
    let factor = crate::analysis::scale(axis);
    x.iter_mut().for_each(|v| *v *= factor);
    Ok(Value::Wave(Trace {
        x: x.into(),
        y: y.into(),
        unit,
    }))
}
