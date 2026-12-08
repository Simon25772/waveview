use super::{
    net::{scalar, tokens, Env, Graph},
    output::save,
};
use crate::ace::{formula::general, Answer, File, State};
use crate::analysis;
use std::{
    collections::{BTreeMap, BTreeSet},
    path::Path,
};

type Options<'a> = BTreeMap<String, &'a str>;
fn opts<'a>(words: &'a [String], allowed: &[&str]) -> Result<Options<'a>, String> {
    let mut out = Options::new();
    for w in words {
        let (k, v) = w.split_once('=').ok_or("expected name=value")?;
        let k = k.to_ascii_lowercase();
        if !allowed.contains(&k.as_str()) || out.insert(k, v).is_some() {
            return Err(format!("invalid measurement option {w}"));
        }
    }
    Ok(out)
}
struct Trace<'a> {
    x: std::borrow::Cow<'a, [f64]>,
    y: std::borrow::Cow<'a, [f64]>,
    factor: f64,
}
impl Trace<'_> {
    fn x(&self) -> &[f64] {
        &self.x
    }
    fn factor(&self) -> f64 {
        self.factor
    }
}
fn wave<'a>(s: &'a State, file: &File, n: &str) -> Result<Trace<'a>, String> {
    let lookup = |key: &str| {
        let mut found = file
            .waves
            .iter()
            .map(|id| &s.waves[id])
            .filter(|w| w.name.eq_ignore_ascii_case(key) && w.analog().is_some());
        let w = found.next()?;
        if found.next().is_some() {
            return None;
        }
        Some(Trace {
            x: w.x().into(),
            y: w.analog()?.into(),
            factor: w.factor(),
        })
    };
    if let Some(w) = lookup(n) {
        return Ok(w);
    }
    let (prefix, node) = n
        .split_once('(')
        .and_then(|(p, r)| Some((p.to_ascii_lowercase(), r.strip_suffix(')')?)))
        .ok_or_else(|| format!("unknown waveform {n}"))?;
    let kind = prefix
        .chars()
        .next()
        .filter(|c| matches!(c, 'v' | 'i'))
        .ok_or("invalid waveform reference")?;
    let component = &prefix[1..];
    if kind == 'v' && component.is_empty() && node.contains(',') {
        let (left, right) = node.split_once(',').unwrap();
        let a = wave(s, file, &format!("v({})", left.trim()))?;
        let b = wave(s, file, &format!("v({})", right.trim()))?;
        let mut axis = a.x.to_vec();
        axis.extend_from_slice(&b.x);
        axis.sort_by(f64::total_cmp);
        axis.dedup();
        let lo = a.x[0].max(b.x[0]);
        let hi = a.x[a.x.len() - 1].min(b.x[b.x.len() - 1]);
        axis.retain(|x| *x >= lo && *x <= hi);
        if axis.is_empty() {
            return Err("differential voltage has no common samples".into());
        }
        let y: Vec<_> = axis
            .iter()
            .map(|&x| {
                analysis::interpolate(&a.x, &a.y, x).unwrap()
                    - analysis::interpolate(&b.x, &b.y, x).unwrap()
            })
            .collect();
        return Ok(Trace {
            x: axis.into(),
            y: y.into(),
            factor: a.factor,
        });
    }
    let domains = matches!(file.unit.as_str(), "Hz" | "kHz" | "MHz" | "GHz" | "THz");
    let base = format!("{kind}({node})");
    let suffix = match component {
        "m" => "幅值",
        "r" => "Re",
        "i" => "Im",
        "p" => "相位 °",
        "db" => "dB",
        "" if domains => "幅值",
        "" => return lookup(node).ok_or_else(|| format!("unknown waveform {n}")),
        _ => return Err("unknown AC component".into()),
    };
    for label in [&base, node] {
        if let Some(t) = lookup(&format!("{label} · {suffix}")) {
            return Ok(t);
        }
    }
    if component == "db" {
        let mut t = wave(s, file, &format!("{kind}m({node})"))?;
        t.y.to_mut().iter_mut().for_each(|v| *v = 20.0 * v.log10());
        return Ok(t);
    }
    Err(format!("unknown waveform {n}"))
}
fn bounds(w: &Trace, opts: &Options<'_>, env: &Env) -> Result<(f64, f64), String> {
    let xs = w.x();
    let factor = w.factor();
    let lo = *xs.first().ok_or("empty waveform")?;
    let hi = *xs.last().unwrap();
    let get = |k: &str, default: f64| {
        opts.get(k)
            .map_or(Ok(default), |v| scalar(v, env).map(|v| v / factor))
    };
    let left = get("from", lo)?.max(get("td", lo)?);
    let right = get("to", hi)?;
    if left > right || left < lo - lo.abs() * 2e-7 || right > hi + hi.abs() * 2e-7 {
        return Err("measurement outside waveform".into());
    }
    Ok((left.max(lo), right.min(hi)))
}
fn event(
    s: &State,
    file: &File,
    name: &str,
    level: &str,
    opts: &Options<'_>,
    env: &Env,
) -> Result<f64, String> {
    let w = wave(s, file, name)?;
    let ys = &w.y;
    let xs = w.x();
    let (lo, hi) = bounds(&w, opts, env)?;
    let other = wave(s, file, level).ok();
    let fixed = if other.is_none() {
        scalar(level, env)?
    } else {
        0.0
    };
    let mut xs = xs.to_vec();
    if let Some(v) = &other {
        if !std::ptr::eq(v.x(), w.x()) {
            xs.extend_from_slice(v.x());
            xs.sort_by(f64::total_cmp);
            xs.dedup();
        }
    }
    let crossings: Vec<_> = ["rise", "fall", "cross"]
        .into_iter()
        .filter(|k| opts.contains_key(*k))
        .collect();
    if crossings.len() > 1 {
        return Err("only one edge selector is allowed".into());
    }
    let dir = crossings.first().copied().unwrap_or("cross");
    let selection = opts.get(dir).copied().unwrap_or("1");
    let want = if selection.eq_ignore_ascii_case("last") {
        None
    } else {
        let n = scalar(selection, env)?;
        if n < 1. || n.fract() != 0. {
            return Err("invalid edge index".into());
        }
        Some(n as usize)
    };
    let diff = |t| {
        analysis::interpolate(w.x(), ys, t).unwrap_or(f64::NAN)
            - other.as_ref().map_or(fixed, |v| {
                analysis::interpolate(v.x(), &v.y, t).unwrap_or(f64::NAN)
            })
    };
    let mut count = 0;
    let mut last = None;
    let mut previous = diff(lo);
    let mut at = lo;
    let start = xs.partition_point(|x| *x <= lo);
    let stop = xs.partition_point(|x| *x < hi);
    for x in xs[start..stop.max(start)]
        .iter()
        .copied()
        .chain(std::iter::once(hi))
    {
        let y = diff(x);
        if (dir != "fall" && previous < 0. && y >= 0. || dir != "rise" && previous > 0. && y <= 0.)
            && previous.is_finite()
            && y.is_finite()
        {
            let t = at + (x - at) * (-previous) / (y - previous);
            last = Some(t);
            count += 1;
            if want == Some(count) {
                return Ok(t * w.factor());
            }
        }
        at = x;
        previous = y;
    }
    if want.is_none() {
        if let Some(t) = last {
            return Ok(t * w.factor());
        }
    }
    Err("requested edge not found".into())
}
fn trigger(
    s: &State,
    file: &File,
    w: &[String],
    env: &Env,
    inherited: Option<f64>,
) -> Result<f64, String> {
    let first = w.first().ok_or("missing edge description")?;
    if let Some((k, v)) = first.split_once('=') {
        if k.eq_ignore_ascii_case("at") && w.len() == 1 {
            return scalar(v, env);
        }
    }
    let mut options = opts(
        &w[1..],
        &["val", "rise", "fall", "cross", "td", "from", "to"],
    )?;
    let value = options.remove("val").ok_or("missing VAL")?;
    let td = inherited.map(|v| v.to_string());
    if let Some(default) = td.as_deref() {
        options.entry("td".into()).or_insert(default);
    }
    event(s, file, first, value, &options, env)
}
fn calc(s: &State, file: &File, words: &[String], env: &Env) -> Result<f64, String> {
    let head = words.first().ok_or("empty measure card")?.to_lowercase();
    if let Some(v) = head.strip_prefix("param=") {
        return scalar(v, env);
    }
    if head == "trig" {
        let t = words
            .iter()
            .position(|v| v.eq_ignore_ascii_case("targ"))
            .ok_or("missing TARG")?;
        let first = trigger(s, file, &words[1..t], env, None)?;
        let td = words[1..t]
            .iter()
            .find_map(|x| {
                x.split_once('=')
                    .filter(|(k, _)| k.eq_ignore_ascii_case("td"))
            })
            .map(|(_, v)| scalar(v, env))
            .transpose()?;
        let mut e = env.clone();
        e.insert("trig".into(), first);
        return Ok(trigger(s, file, &words[t + 1..], &e, td)? - first);
    }
    if head == "find" || head == "when" {
        let output = if head == "find" {
            Some(wave(s, file, words.get(1).ok_or("missing FIND wave")?)?)
        } else {
            None
        };
        let clause = if output.is_some() { &words[2..] } else { words };
        let t = if clause.len() == 1 && clause[0].to_lowercase().starts_with("at=") {
            scalar(clause[0].split_once('=').unwrap().1, env)?
        } else if clause
            .first()
            .is_some_and(|s| s.eq_ignore_ascii_case("when"))
            && clause.len() >= 2
        {
            let (n, l) = clause[1]
                .split_once('=')
                .ok_or("expected signal=threshold")?;
            event(
                s,
                file,
                n,
                l,
                &opts(&clause[2..], &["from", "to", "td", "cross", "rise", "fall"])?,
                env,
            )?
        } else {
            return Err("unsupported FIND/WHEN condition".into());
        };
        if let Some(w) = output {
            let x = t / w.factor();
            if x < *w.x().first().ok_or("empty input")? || x > *w.x().last().unwrap() {
                return Err("AT outside input".into());
            }
            return analysis::interpolate(w.x(), &w.y, x)
                .filter(|v| v.is_finite())
                .ok_or_else(|| "undefined measurement sample".into());
        }
        return Ok(t);
    }
    let w = wave(s, file, words.get(1).ok_or("missing measurement wave")?)?;
    let (left, right) = bounds(&w, &opts(&words[2..], &["from", "to"])?, env)?;
    let m = analysis::statistics(w.x(), &w.y, left, right)?;
    match head.as_str() {
        "min" => Ok(m.min),
        "max" => Ok(m.max),
        "avg" => Ok(m.average),
        "rms" => Ok(m.rms),
        "integ" | "integral" => Ok(m.integral * w.factor()),
        "pp" => Ok(m.max - m.min),
        _ => Err(format!("unsupported .MEASURE {head}")),
    }
}
pub(super) fn run(s: &State, args: &[&str]) -> Answer {
    let [f, input, out, rest @ ..] = args else {
        return Err("expected waveform file, SPICE deck and output".into());
    };
    let digits = rest
        .first()
        .copied()
        .unwrap_or("5")
        .parse::<usize>()
        .map_err(|_| "invalid precision")?;
    let mode = rest.get(1).copied().unwrap_or("lis");
    if rest.len() > 2
        || !(1..=17).contains(&digits)
        || !matches!(mode, "lis" | "csv" | "tab" | "mt0")
    {
        return Err("invalid measurement output format or precision".into());
    }
    let file = s.file(f)?;
    let graph = Graph::read(Path::new(input))?;
    let scope = &graph.scopes[""];
    crate::session::check_destination(Path::new(out), std::iter::once(file.path.as_path()))?;
    let domain = match file.unit.as_str() {
        "Hz" | "GHz" | "MHz" | "kHz" | "THz" => "ac",
        "s" | "ms" | "us" | "μs" | "µs" | "ns" | "ps" | "fs" | "as" => "tran",
        _ => "dc",
    };
    let mut env = scope.env.clone();
    let mut labels = vec![];
    let mut vals = vec![];
    let mut used = BTreeSet::new();
    for line in &scope.measures {
        let w = tokens(line);
        if w.len() < 3 {
            return Err("invalid .MEASURE statement".into());
        }
        let is_domain = matches!(w[1].to_ascii_lowercase().as_str(), "ac" | "dc" | "tran");
        let idx = if is_domain { 2 } else { 1 };
        let label = w[idx].to_lowercase();
        let result =
            if !used.insert(label.clone()) || is_domain && !w[1].eq_ignore_ascii_case(domain) {
                None
            } else {
                calc(s, file, &w[idx + 1..], &env)
                    .ok()
                    .filter(|v| v.is_finite())
            };
        let val = if let Some(v) = result {
            env.insert(label.clone(), v);
            general(v, digits)
        } else {
            "failed".into()
        };
        labels.push(label);
        vals.push(val);
    }
    if labels.is_empty() {
        return Err("no .MEASURE statements in top-level design".into());
    }
    let txt = match mode {
        "lis" => labels
            .iter()
            .zip(&vals)
            .map(|(k, v)| format!("{k} = {v}\n"))
            .collect(),
        "mt0" => format!(
            "$DATA1\n.TITLE Waveform Studio\n{} alter#\n{} 1\n",
            labels.join(" "),
            vals.join(" ")
        ),
        _ => {
            let sep = if mode == "csv" { "," } else { "\t" };
            format!("{}\n{}\n", labels.join(sep), vals.join(sep))
        }
    };
    save(&graph, Path::new(out), &txt)
}
