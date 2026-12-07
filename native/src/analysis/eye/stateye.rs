//! Statistical-eye probability densities. Rows are voltage bins; each column is a time/phase sample.
pub struct Row<'a> {
    pub voltage: f64,
    pub time: &'a [f64],
    pub density: &'a [f64],
}
pub struct Matrix<'a> {
    pub rows: Vec<Row<'a>>,
}
pub struct Opening {
    pub time: f64,
    pub low: f64,
    pub high: f64,
}
impl<'a> Matrix<'a> {
    pub fn new(mut rows: Vec<Row<'a>>) -> Result<Self, String> {
        rows.sort_by(|a, b| a.voltage.total_cmp(&b.voltage));
        if rows.len() < 2 || rows.windows(2).any(|r| r[0].voltage >= r[1].voltage) {
            return Err("需要不同的电压扫描行".into());
        }
        let time = rows[0].time;
        if time.len() < 2
            || time.iter().any(|x| !x.is_finite())
            || time.windows(2).any(|x| x[0] >= x[1])
        {
            return Err("统计眼的时间轴无效".into());
        }
        for row in &rows {
            if !row.voltage.is_finite()
                || row.time != time
                || row.density.len() != time.len()
                || row
                    .density
                    .iter()
                    .any(|p| !p.is_finite() || !(0.0..=1.0).contains(p))
            {
                return Err("统计眼的概率网格无效".into());
            }
        }
        Ok(Self { rows })
    }
    pub fn opening(&self, threshold: f64) -> Result<Opening, String> {
        if !(0.0..1.0).contains(&threshold) {
            return Err("概率门限应介于 0 和 1 之间".into());
        }
        let present: Vec<_> = self
            .rows
            .iter()
            .filter(|r| r.density.iter().any(|p| *p > threshold))
            .collect();
        if present.len() < 2 {
            return Err("概率门限下缺少两个电平".into());
        }
        let center = (present[0].voltage + present[present.len() - 1].voltage) * 0.5;
        let mut best: Option<Opening> = None;
        for (i, &time) in self.rows[0].time.iter().enumerate() {
            let mut low = None;
            let mut high = None;
            for row in &present {
                if row.density[i] <= threshold {
                    continue;
                }
                if row.voltage <= center {
                    low = Some(row.voltage);
                } else {
                    high = Some(row.voltage);
                    break;
                }
            }
            if let (Some(low), Some(high)) = (low, high) {
                if best.as_ref().is_none_or(|p| high - low > p.high - p.low) {
                    best = Some(Opening { time, low, high });
                }
            }
        }
        best.ok_or_else(|| "没有同时覆盖上下电平的时间列".into())
    }
}

pub struct Raster {
    pub rgb: Vec<u8>,
    pub width: u32,
    pub height: u32,
    pub time: [f64; 2],
    pub volts: [f64; 2],
    pub opening: Opening,
}
pub fn ports(data: &crate::io::Dataset) -> Vec<&str> {
    data.signals
        .iter()
        .map(|s| s.name.as_str())
        .filter(|name| {
            name.to_ascii_lowercase()
                .strip_prefix("stateye-")
                .is_some_and(|n| !n.is_empty() && n.bytes().all(|c| c.is_ascii_digit()))
        })
        .collect()
}

pub fn raster<'a>(
    datasets: impl Iterator<Item = &'a crate::io::Dataset>,
    name: &str,
    ber: bool,
    threshold: f64,
    width: u32,
    height: u32,
) -> Result<Raster, String> {
    let (_, port) = name.rsplit_once('-').ok_or("请选择统计眼端口")?;
    let ber_name = format!("ber-{port}");
    let mut probability = Vec::new();
    let mut errors = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for dataset in datasets {
        if !seen.insert(dataset as *const _) {
            continue;
        }
        let voltage = dataset.name.rsplit_once('·').and_then(|(_, sweep)| {
            sweep.split(',').find_map(|s| {
                let (k, v) = s.trim().split_once('=')?;
                (k.eq_ignore_ascii_case("Y"))
                    .then(|| v.parse::<f64>().ok())
                    .flatten()
            })
        });
        let Some(voltage) = voltage else { continue };
        let row = |n: &str| {
            let trace = dataset
                .signals
                .iter()
                .find(|s| s.name.eq_ignore_ascii_case(n))?;
            let crate::io::Values::Analog(values) = &trace.y else {
                return None;
            };
            Some(Row {
                voltage,
                time: trace.x.as_ref(),
                density: values,
            })
        };
        if let Some(r) = row(name) {
            probability.push(r);
            if ber {
                errors.push(row(&ber_name).ok_or("该统计眼缺少 BER 概率曲线")?);
            }
        }
    }
    let matrix = Matrix::new(probability)?;
    let opening = matrix.opening(threshold)?;
    let matrix = if ber { Matrix::new(errors)? } else { matrix };
    if !(2..=4096).contains(&width) || !(2..=4096).contains(&height) {
        return Err("热图尺寸无效".into());
    }
    let axis = matrix.rows[0].time;
    let volts: Vec<_> = matrix.rows.iter().map(|r| r.voltage).collect();
    let time = [axis[0], axis[axis.len() - 1]];
    let vrange = [volts[0], volts[volts.len() - 1]];
    let nearest = |a: &[f64], v: f64| {
        let j = a.partition_point(|x| *x < v).min(a.len() - 1);
        if j > 0 && v - a[j - 1] < a[j] - v {
            j - 1
        } else {
            j
        }
    };
    let columns: Vec<_> = (0..width)
        .map(|i| {
            nearest(
                axis,
                time[0] + (time[1] - time[0]) * i as f64 / (width - 1) as f64,
            )
        })
        .collect();
    let mut rgb = Vec::with_capacity(width as usize * height as usize * 3);
    let colors = [
        [28., 47., 91.],
        [39., 113., 185.],
        [58., 199., 191.],
        [252., 218., 101.],
    ];
    for y in 0..height {
        let row = &matrix.rows[nearest(
            &volts,
            vrange[1] - (vrange[1] - vrange[0]) * y as f64 / (height - 1) as f64,
        )];
        for &j in &columns {
            let p = row.density[j];
            if p <= threshold {
                rgb.extend([13, 24, 35]);
                continue;
            }
            let pos = ((p.log10() + 12.) / 12.).clamp(0., 1.) * 3.;
            let k = (pos.floor() as usize).min(2);
            let t = pos - k as f64;
            for c in 0..3 {
                rgb.push((colors[k][c] * (1. - t) + colors[k + 1][c] * t).round() as u8);
            }
        }
    }
    Ok(Raster {
        rgb,
        width,
        height,
        time,
        volts: vrange,
        opening,
    })
}
