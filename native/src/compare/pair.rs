use super::*;
struct Gate<'a> {
    signal: &'a Signal,
    scale: f64,
    equals: bool,
    value: String,
    analog: Option<f64>,
}
impl Gate<'_> {
    fn allows(&self, t: f64) -> bool {
        let yes = if let Some(want) = self.analog {
            analog(self.signal, t / self.scale)
                .is_some_and(|v| (v - want).abs() <= 1e-15_f64.max(1e-12 * v.abs().max(want.abs())))
        } else {
            held(self.signal, t / self.scale).is_some_and(|v| v.eq_ignore_ascii_case(&self.value))
        };
        self.equals == yes
    }
}
fn gate<'a>(a: &'a Dataset, b: &'a Dataset, o: &Options) -> Res<Option<Gate<'a>>> {
    let Some(expr) = o.get("when") else {
        return Ok(None);
    };
    let (name, value, equals) = expr
        .split_once("==")
        .map(|(n, v)| (n, v, true))
        .or_else(|| expr.split_once("!=").map(|(n, v)| (n, v, false)))
        .ok_or("when expects SIGNAL == VALUE or SIGNAL != VALUE")?;
    let name = name.trim();
    let val = value.trim();
    let (d, s) = if o.has("when_target") {
        signal(b, name).map(|s| (b, s))
    } else {
        signal(a, name)
            .map(|s| (a, s))
            .or_else(|| signal(b, name).map(|s| (b, s)))
    }
    .ok_or_else(|| format!("unknown when signal {name}"))?;
    Ok(Some(Gate {
        signal: s,
        scale: factor(d),
        equals,
        value: val.to_lowercase(),
        analog: matches!(s.y, Values::Analog(_))
            .then(|| scalar(val))
            .transpose()?,
    }))
}
fn thresholds(opts: &Options, key: &str, default: [f64; 2]) -> Res<[f64; 2]> {
    let vals = opts.vals(key);
    if vals.is_empty() {
        return Ok(default);
    }
    let a = scalar(&vals[0])?;
    let b = scalar(vals.last().unwrap())?;
    if b < a {
        return Err("A/D threshold bounds reversed".into());
    }
    Ok([a, b])
}
fn logic(s: &Signal, t: f64, range: [f64; 2]) -> Option<&str> {
    if let Values::Analog(_) = s.y {
        let v = analog(s, t)?;
        Some(if v >= range[1] {
            "1"
        } else if v <= range[0] {
            "0"
        } else {
            "x"
        })
    } else {
        held(s, t)
    }
}
fn controls(a: &Dataset, b: &Dataset, o: &Options, limits: [f64; 2]) -> Res<Option<Vec<f64>>> {
    let mut xs = if let [name, edge] = o.vals("ref_clock") {
        let (d, w) = signal(a, name)
            .map(|s| (a, s))
            .or_else(|| signal(b, name).map(|s| (b, s)))
            .ok_or("unknown reference clock")?;
        if bus(w) {
            return Err("reference clock cannot be a bus".into());
        }
        let edge = edge.to_ascii_lowercase();
        if !matches!(edge.as_str(), "rise" | "fall" | "cross") {
            return Err("ref_clock edge must be rise, fall or cross".into());
        }
        let level = optional(o, "ref_threshold", (limits[0] + limits[1]) * 0.5)?;
        let scale = factor(d);
        let mut xs = vec![];
        match &w.y {
            Values::Analog(y) => {
                for (t, ys) in w.x.windows(2).zip(y.windows(2)) {
                    let (r, f) = (
                        ys[0] < level && level <= ys[1],
                        ys[1] < level && level <= ys[0],
                    );
                    if ((r && edge != "fall") || (f && edge != "rise"))
                        && ys.iter().all(|x| x.is_finite())
                    {
                        xs.push((t[0] + (t[1] - t[0]) * (level - ys[0]) / (ys[1] - ys[0])) * scale);
                    }
                }
            }
            Values::Logic(v) => {
                for i in 1..v.len() {
                    if (edge != "fall" && &v[i - 1] == "0" && &v[i] == "1")
                        || (edge != "rise" && &v[i - 1] == "1" && &v[i] == "0")
                    {
                        xs.push(w.x[i] * scale)
                    }
                }
            }
        }
        xs
    } else if o.has("x_values") {
        o.vals("x_values")
            .iter()
            .map(|v| scalar(v))
            .collect::<Res<_>>()?
    } else {
        return Ok(None);
    };
    xs.sort_by(f64::total_cmp);
    xs.dedup();
    Ok(Some(xs))
}
/// Emit knots lazily. A large logic trace needs no temporary merged sample grid.
fn visit(
    a: &Signal,
    b: &Signal,
    scales: [f64; 2],
    window: [f64; 2],
    step: Option<f64>,
    explicit: Option<&[f64]>,
    mut point: impl FnMut(f64),
) -> Res<()> {
    let [lo, hi] = window;
    if let Some(xs) = explicit {
        for &x in &xs[xs.partition_point(|x| *x < lo)..xs.partition_point(|x| *x <= hi)] {
            point(x)
        }
        return Ok(());
    }
    if let Some(step) = step {
        let last = ((hi - lo) / step + 1e-12).floor();
        if last >= 10_000_000. {
            return Err("sampling grid exceeds 10000000 points".into());
        }
        for i in 0..=last as usize {
            point(lo + i as f64 * step)
        }
        return Ok(());
    }
    let axes = [&a.x, &b.x];
    let mut i = [
        axes[0].partition_point(|x| *x * scales[0] <= lo),
        axes[1].partition_point(|x| *x * scales[1] <= lo),
    ];
    point(lo);
    let mut previous = lo;
    loop {
        let mut next = hi;
        for j in 0..2 {
            if let Some(v) = axes[j].get(i[j]) {
                next = next.min(*v * scales[j])
            }
        }
        if next > previous {
            point(next);
            previous = next
        }
        if next >= hi {
            break;
        }
        for j in 0..2 {
            while axes[j].get(i[j]).is_some_and(|v| *v * scales[j] <= next) {
                i[j] += 1
            }
        }
    }
    Ok(())
}
struct Controls<'a> {
    axes: [f64; 2],
    end: [f64; 2],
    unit: &'a str,
    grid: Option<Vec<f64>>,
    step: Option<f64>,
    gate: Option<Gate<'a>>,
    adc: [[f64; 2]; 2],
    glitch: f64,
}
fn compare(a: &Signal, b: &Signal, o: &Options, c: &Controls) -> Res<Row> {
    let mut r = Row::new(&a.name, c.unit);
    if a.x.is_empty() || b.x.is_empty() {
        return Ok(Row::error(&a.name, "缺少采样点"));
    }
    let digital = o.has("use_a2d_always")
        || matches!(a.y, Values::Logic(_))
        || matches!(b.y, Values::Logic(_));
    if digital
        && (bus(a) && matches!(b.y, Values::Analog(_))
            || bus(b) && matches!(a.y, Values::Analog(_)))
    {
        return Ok(Row::error(
            &a.name,
            "请先将多位总线按量化比例转换为模拟波形",
        ));
    }
    let current = a.name.to_ascii_lowercase().starts_with("i(")
        && b.name.to_ascii_lowercase().starts_with("i(");
    let prefix = if current { "i_" } else { "v_" };
    let abs = o
        .get(&format!("{prefix}abstol"))
        .or_else(|| o.get(&format!("{prefix}tolerance")))
        .map(scalar)
        .transpose()?
        .unwrap_or(if current { 1e-9 } else { 5e-5 });
    if abs < 0. {
        return Err("negative absolute tolerance".into());
    }
    let relative =
        o.get(&format!("{prefix}reltol"))
            .unwrap_or(if current { ".01" } else { ".001" });
    let rel = scalar(relative)?.abs();
    let sup = |s: &Signal, j: usize| {
        [
            s.x[0] * c.axes[j],
            if matches!(s.y, Values::Analog(_)) {
                s.x[s.x.len() - 1] * c.axes[j]
            } else {
                c.end[j]
            },
        ]
    };
    let (sa, sb) = (sup(a, 0), sup(b, 1));
    let range = bounds(o, [sa[0].min(sb[0]), sa[1].max(sb[1])], o.has("ref_clock"))?;
    let covered = [sa, sb].iter().all(|q| {
        (q[0] <= range[0] || close(q[0], range[0])) && (q[1] >= range[1] || close(q[1], range[1]))
    });
    let win = [
        range[0].max(sa[0]).max(sb[0]),
        range[1].min(sa[1]).min(sb[1]),
    ];
    if win[0] > win[1] {
        r.status = "ERROR";
        r.detail = "波形支持区间无交集".into();
        return Ok(r);
    }
    let (mut unknown, mut count, mut first, mut last) = (0, 0u64, 0., 0.);
    let finish = |r: &mut Row, n: &mut u64, first: f64, last: f64| {
        if *n > 0 && (c.glitch == 0. || last - first > c.glitch) {
            r.violations += *n;
            r.first.get_or_insert(first);
        }
        *n = 0
    };
    visit(a, b, c.axes, win, c.step, c.grid.as_deref(), |t| {
        if c.gate.as_ref().is_some_and(|g| !g.allows(t)) {
            finish(&mut r, &mut count, first, last);
            return;
        }
        let test = if digital {
            logic(a, t / c.axes[0], c.adc[0])
                .zip(logic(b, t / c.axes[1], c.adc[1]))
                .map(|(va, vb)| {
                    va.bytes().rev().zip(vb.bytes().rev()).any(|(u, v)| {
                        u != v
                            && !(o.has("ignorex") && (u == b'x' || v == b'x'))
                            && !(o.has("ignorez") && (u == b'z' || v == b'z'))
                    })
                })
        } else {
            analog(a, t / c.axes[0])
                .zip(analog(b, t / c.axes[1]))
                .map(|(va, vb)| {
                    let d = vb - va;
                    r.worst = Some(r.worst.unwrap_or(0.).max(d.abs()));
                    let dev = if relative.starts_with('+') {
                        d
                    } else if relative.starts_with('-') {
                        -d
                    } else {
                        d.abs()
                    };
                    dev > abs.max(va.abs() * rel)
                })
        };
        match test {
            Some(bad) => {
                r.points += 1;
                if bad {
                    if count == 0 {
                        first = t
                    }
                    count += 1;
                    last = t
                } else {
                    finish(&mut r, &mut count, first, last)
                }
            }
            None => unknown += 1,
        }
    })?;
    finish(&mut r, &mut count, first, last);
    if unknown > 0 || !covered {
        r.status = "INCOMPLETE";
        r.detail = format!(
            "未知采样 {unknown}；区间覆盖{}",
            if covered { "完整" } else { "不完整" }
        );
    }
    if r.violations > 0 {
        r.status = "FAIL"
    }
    Ok(r)
}
pub(super) fn check(a: &Dataset, b: &Dataset, o: &Options, selection: &Selection) -> Res<Vec<Row>> {
    let low = thresholds(o, "a2d_threshold", [1.5, 1.5])?;
    let step = if o.has("ref_clock") {
        None
    } else {
        o.get("step").map(scalar).transpose()?
    };
    if step.is_some_and(|v| v <= 0.) {
        return Err("sample step must be positive".into());
    }
    let c = Controls {
        axes: [factor(a), factor(b)],
        end: [interval(a)[1], interval(b)[1]],
        unit: unit(a),
        grid: controls(a, b, o, low)?,
        step,
        gate: gate(a, b, o)?,
        adc: [low, thresholds(o, "target_a2d_threshold", low)?],
        glitch: optional(o, "t_tol", 0.)?,
    };
    if c.glitch < 0. {
        return Err("negative glitch tolerance".into());
    }
    let mut catalog: HashMap<String, Vec<&Signal>> = HashMap::new();
    for w in &b.signals {
        let [id, alias] = names(w);
        catalog.entry(id.to_string()).or_default().push(w);
        if alias != id {
            catalog.entry(alias.into_owned()).or_default().push(w)
        }
    }
    let mut rows = vec![];
    for w in a.signals.iter().filter(|s| selection.has(s)) {
        let target = names(w)
            .iter()
            .find_map(|n| o.mapping.get(n.as_ref()))
            .unwrap_or(&w.name);
        let matches = catalog.get(target).map_or(&[][..], Vec::as_slice);
        let row = match matches {
            [v] if a.unit == b.unit || time_unit(&a.unit) && time_unit(&b.unit) => {
                compare(w, v, o, &c)?
            }
            [_] => Row::error(&w.name, "横轴单位不兼容"),
            v => Row::error(&w.name, format!("目标文件中有 {} 个匹配信号", v.len())),
        };
        rows.push(row);
    }
    if rows.is_empty() {
        rows.push(Row::error(&selection.label(), "参考文件未匹配到信号"))
    }
    Ok(rows)
}
