use super::{analog, complex, number, Dataset};
use std::sync::Arc;

#[derive(Default)]
struct Package {
    title: String,
    vars: Vec<(String, usize)>,
    traces: Vec<(String, String)>,
    axes: Vec<Vec<f64>>,
    arrays: Vec<Vec<(f64, f64)>>,
}
impl Package {
    fn finish(self) -> Result<Vec<Dataset>, String> {
        if self.vars.is_empty()
            || self.traces.is_empty()
            || self.vars.len() != self.axes.len()
            || self.traces.len() != self.arrays.len()
        {
            return Err("Incomplete CITI declarations".into());
        }
        let mut strides = vec![0; self.vars.len()];
        let mut total = 1usize;
        for (i, (_, n)) in self.vars.iter().enumerate().rev() {
            if *n == 0 || self.axes[i].len() != *n || self.axes[i].iter().any(|v| !v.is_finite()) {
                return Err("Invalid CITI sweep axis".into());
            }
            strides[i] = total;
            total = total.checked_mul(*n).ok_or("CITI dimensions overflow")?;
        }
        if self.arrays.iter().any(|v| v.len() != total) {
            return Err("Invalid CITI array size".into());
        }
        let axis = self
            .vars
            .iter()
            .position(|(s, _)| {
                matches!(
                    s.to_ascii_uppercase().as_str(),
                    "FREQ" | "FREQUENCY" | "TIME"
                )
            })
            .unwrap_or(self.vars.len() - 1);
        let mut order: Vec<_> = (0..self.axes[axis].len()).collect();
        order.sort_by(|&a, &b| self.axes[axis][a].total_cmp(&self.axes[axis][b]));
        let x: Arc<[f64]> = order
            .iter()
            .map(|&i| self.axes[axis][i])
            .collect::<Vec<_>>()
            .into();
        let unit = match self.vars[axis].0.to_ascii_uppercase().as_str() {
            "FREQ" | "FREQUENCY" => "Hz",
            "TIME" => "s",
            _ => &self.vars[axis].0,
        };
        let mut out = Vec::new();
        for base in (0..total).filter(|k| (k / strides[axis]) % self.vars[axis].1 == 0) {
            let mut signals = Vec::new();
            for ((name, fmt), arr) in self.traces.iter().zip(&self.arrays) {
                let mut re = Vec::new();
                let mut im = Vec::new();
                for &j in &order {
                    let (a, b) = arr[base + j * strides[axis]];
                    re.push(a);
                    if fmt != "MAG" {
                        im.push(b)
                    }
                }
                if im.is_empty() {
                    signals.push(analog(name.clone(), &x, re))
                } else {
                    signals.extend(complex(name, &x, re, im))
                }
            }
            let mut title = self.title.clone();
            let params: Vec<_> = self
                .vars
                .iter()
                .enumerate()
                .filter(|(i, _)| *i != axis)
                .map(|(i, (n, count))| format!("{n}={}", self.axes[i][(base / strides[i]) % count]))
                .collect();
            if !params.is_empty() {
                title.push_str(" · ");
                title.push_str(&params.join(", "));
            }
            out.push(Dataset {
                name: title,
                unit: unit.into(),
                signals,
            });
        }
        Ok(out)
    }
}
pub(super) fn read(s: &str) -> Result<Vec<Dataset>, String> {
    let mut out = Vec::new();
    let mut pack = Package::default();
    let mut mode = "";
    for line in s
        .lines()
        .map(str::trim)
        .filter(|s| !s.is_empty() && !s.starts_with(['!', '#']))
    {
        let mut w = line.split_ascii_whitespace();
        let head = w.next().unwrap().to_ascii_uppercase();
        let args: Vec<_> = w.collect();
        if !mode.is_empty() {
            if head == mode {
                mode = "";
                continue;
            }
            if mode == "END" {
                let v = line
                    .split(|c: char| c.is_ascii_whitespace() || c == ',')
                    .filter(|s| !s.is_empty())
                    .map(number)
                    .collect::<Result<Vec<_>, _>>()?;
                let i = pack.arrays.len() - 1;
                let form = &pack.traces.get(i).ok_or("Undeclared CITI array")?.1;
                let sample = match (form.as_str(), v.as_slice()) {
                    ("MAG", [a]) => (*a, 0.),
                    ("RI", [a, b]) => (*a, *b),
                    ("DBANGLE" | "MAGANGLE" | "MA", [a, b]) => {
                        let rad = if form == "DBANGLE" {
                            10f64.powf(a / 20.)
                        } else {
                            *a
                        };
                        let angle = b.to_radians();
                        (rad * angle.cos(), rad * angle.sin())
                    }
                    _ => return Err("Invalid CITI sample".into()),
                };
                pack.arrays[i].push(sample);
            } else {
                let i = pack.axes.len() - 1;
                let axis = &mut pack.axes[i];
                let declared = pack.vars.get(i).ok_or("Undeclared CITI axis")?.1;
                if mode == "VAR_LIST_END" {
                    for v in line.split_whitespace() {
                        axis.push(number(v)?)
                    }
                } else if head == "SEG" && args.len() == 3 {
                    let left = number(args[0])?;
                    let right = number(args[1])?;
                    let n = args[2]
                        .parse::<usize>()
                        .map_err(|_| "Invalid CITI segment")?;
                    if n == 0 || n > declared.saturating_sub(axis.len()) || n > s.len() {
                        return Err("Invalid CITI segment length".into());
                    }
                    for j in 0..n {
                        axis.push(
                            left + (right - left) * (j as f64) / n.saturating_sub(1).max(1) as f64,
                        );
                    }
                } else {
                    return Err("Invalid CITI segment".into());
                }
            }
            continue;
        }
        match head.as_str() {
            "CITIFILE" => {
                if !matches!(args.first(), Some(&"A.01.00") | Some(&"A.01.01")) {
                    return Err("Unsupported CITI version".into());
                }
                if !pack.title.is_empty() {
                    out.extend(std::mem::take(&mut pack).finish()?)
                }
                pack.title = "CITIfile".into();
            }
            _ if pack.title.is_empty() => return Err("Missing CITI file header".into()),
            "NAME" => pack.title = args.join(" "),
            "VAR" if args.len() == 3 => pack.vars.push((
                args[0].into(),
                args[2].parse().map_err(|_| "Invalid CITI axis size")?,
            )),
            "DATA" if args.len() == 2 => {
                let fmt = args[1].to_ascii_uppercase();
                if !matches!(fmt.as_str(), "RI" | "DBANGLE" | "MAGANGLE" | "MA" | "MAG") {
                    return Err("Unsupported CITI data encoding".into());
                }
                pack.traces.push((args[0].into(), fmt));
            }
            "BEGIN" => {
                pack.arrays.push(vec![]);
                mode = "END";
            }
            "VAR_LIST_BEGIN" => {
                pack.axes.push(vec![]);
                mode = "VAR_LIST_END";
            }
            "SEG_LIST_BEGIN" => {
                pack.axes.push(vec![]);
                mode = "SEG_LIST_END";
            }
            _ => {}
        }
    }
    if !mode.is_empty() {
        return Err("Unterminated CITI block".into());
    }
    out.extend(pack.finish()?);
    Ok(out)
}
