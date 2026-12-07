//! Waveform comparison rule blocks, aliases and per-check overrides.
use crate::session::words;
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
};
#[derive(Clone, Default)]
pub(super) struct Options {
    pub args: BTreeMap<String, Vec<String>>,
    pub mapping: BTreeMap<String, String>,
}
impl Options {
    pub fn has(&self, k: &str) -> bool {
        self.args.contains_key(k)
    }
    pub fn vals(&self, k: &str) -> &[String] {
        self.args.get(k).map_or(&[], Vec::as_slice)
    }
    pub fn get(&self, k: &str) -> Option<&str> {
        self.vals(k).first().map(String::as_str)
    }
    pub fn merge(&mut self, other: &Self) {
        self.args.extend(other.args.clone());
        if !other.mapping.is_empty() {
            self.mapping = other.mapping.clone();
        }
    }
}
pub(super) struct Job {
    pub name: String,
    pub options: Options,
}
pub(super) struct Rules {
    pub jobs: Vec<Job>,
    pub inputs: Vec<PathBuf>,
}
fn len(v: &[String], min: usize, max: usize) -> Result<(), String> {
    if (min..=max).contains(&v.len()) {
        Ok(())
    } else {
        Err("wrong number of arguments".into())
    }
}
pub(super) fn parse(path: &Path) -> Result<Rules, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut inputs = vec![path.to_owned()];
    let mut defaults = Options::default();
    let mut defs: BTreeMap<String, Options> = BTreeMap::new();
    let mut aliases: BTreeMap<String, String> = BTreeMap::new();
    let mut jobs = vec![];
    let mut block: Option<(String, String, Options)> = None;
    for (line_no, line) in text.trim_start_matches('\u{feff}').lines().enumerate() {
        let line = line.trim();
        if line.is_empty() || line.starts_with([';', '#']) {
            continue;
        }
        let task = (|| -> Result<(), String> {
            let mut tokens = words(line)?;
            if tokens.is_empty() {
                return Ok(());
            }
            if let Some((k, v)) = tokens[0]
                .split_once('=')
                .map(|(k, v)| (k.to_string(), v.to_string()))
            {
                tokens[0] = k;
                if !v.is_empty() {
                    tokens.insert(1, v)
                }
            } else if tokens.get(1).is_some_and(|s| s == "=") {
                tokens.remove(1);
            }
            let key = tokens.remove(0).to_lowercase();
            if block.is_none() && key == "alias" {
                len(&tokens, 2, usize::MAX)?;
                aliases.insert(tokens[0].clone(), tokens[1..].join(" "));
                return Ok(());
            }
            if block.is_none()
                && matches!(key.as_str(), "check" | "rule")
                && tokens
                    .last()
                    .is_some_and(|v| v.eq_ignore_ascii_case("begin"))
            {
                len(&tokens, 1, 2)?;
                let name = if tokens.len() == 2 {
                    tokens[0].clone()
                } else {
                    String::new()
                };
                block = Some((key, name, Options::default()));
                return Ok(());
            }
            if key == "end" {
                len(&tokens, 0, 0)?;
                let (kind, name, opts) = block.take().ok_or("unexpected end")?;
                if kind == "rule" {
                    defs.insert(name, opts);
                }
                return Ok(());
            }
            if key == "rule" && block.as_ref().is_some_and(|b| b.0 == "check") {
                len(&tokens, 1, 1)?;
                let base = defs.get(&tokens[0]).ok_or("unknown comparison rule")?;
                let mut opts = defaults.clone();
                opts.merge(base);
                opts.merge(&block.as_ref().unwrap().2);
                jobs.push(Job {
                    name: tokens[0].clone(),
                    options: opts,
                });
                return Ok(());
            }
            let check = block.as_ref().is_some_and(|b| b.0 == "check");
            let out = block.as_mut().map_or(&mut defaults, |b| &mut b.2);
            let vals = tokens
                .into_iter()
                .map(|v| aliases.get(&v).cloned().unwrap_or(v))
                .collect::<Vec<_>>();
            match key.as_str() {
                "map" => {
                    len(&vals, 2, 2)?;
                    out.mapping.insert(vals[0].clone(), vals[1].clone());
                }
                "mapfile" => {
                    len(&vals, 1, 1)?;
                    let f = path
                        .parent()
                        .unwrap_or_else(|| Path::new("."))
                        .join(&vals[0]);
                    let mapping =
                        fs::read_to_string(&f).map_err(|e| format!("{}: {e}", f.display()))?;
                    inputs.push(f);
                    for line in mapping
                        .trim_start_matches('\u{feff}')
                        .lines()
                        .map(str::trim)
                        .filter(|v| !v.is_empty() && !v.starts_with([';', '#']))
                    {
                        let pair = words(line)?;
                        len(&pair, 1, 2)?;
                        out.mapping
                            .insert(pair[0].clone(), pair.last().unwrap().clone());
                    }
                }
                "use_sim_steps"
                | "show_diff"
                | "show_maxmin"
                | "report_vio_sig_only"
                | "ignorex"
                | "ignorez"
                | "monotonicity_check"
                | "use_a2d_always" => {
                    len(&vals, 0, 0)?;
                    out.args.insert(key, vals);
                }
                "target" | "signal" | "x_values" | "time_range" => {
                    let mut fields = vals
                        .iter()
                        .flat_map(|s| s.split(','))
                        .map(str::trim)
                        .filter(|s| !s.is_empty())
                        .map(str::to_owned)
                        .collect::<Vec<_>>();
                    if key == "time_range" {
                        if fields.len() == 1 {
                            fields = fields[0].split_whitespace().map(str::to_owned).collect();
                        }
                        len(&fields, 2, 2)?
                    } else {
                        len(&fields, 1, usize::MAX)?
                    }
                    out.args.insert(key, fields);
                }
                "ref_clock" => {
                    len(&vals, 2, 2)?;
                    out.args.insert(key, vals);
                }
                "a2d_threshold" => {
                    len(&vals, 1, 2)?;
                    out.args.insert(
                        if check {
                            "target_a2d_threshold".into()
                        } else {
                            key
                        },
                        vals,
                    );
                }
                "when" => {
                    len(&vals, 1, usize::MAX)?;
                    out.args.insert(key, vec![vals.join(" ")]);
                    if check {
                        out.args.insert("when_target".into(), vec![]);
                    }
                }
                "master" | "upper_bound" | "lower_bound" | "bound_sig1" | "bound_sig2"
                | "pattern_check" | "start" | "stop" | "step" | "v_abstol" | "v_reltol"
                | "v_tolerance" | "i_abstol" | "i_reltol" | "i_tolerance" | "ref_threshold"
                | "t_tol" => {
                    len(&vals, 1, 1)?;
                    out.args.insert(key, vals);
                }
                _ => return Err(format!("unsupported comparison option {key}")),
            }
            Ok(())
        })();
        if let Err(e) = task {
            return Err(format!("{}:{}: {e}", path.display(), line_no + 1));
        }
    }
    if block.is_some() || jobs.is_empty() {
        return Err("comparison rules need completed rule and check blocks".into());
    }
    Ok(Rules { jobs, inputs })
}
