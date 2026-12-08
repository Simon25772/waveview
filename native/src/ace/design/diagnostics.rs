use std::collections::HashMap;
use std::io::{BufRead, BufReader};
use std::path::Path;

pub(super) type Row = [String; 8];

// Read key=value, including spaces around '='. Keep the original text in the final
// column so unknown fields and simulator-specific descriptions survive round trips.
fn assignments(mut text: &str) -> HashMap<String, &str> {
    let mut fields = HashMap::new();
    while let Some((before, after)) = text.split_once('=') {
        let key = before
            .trim_end()
            .rsplit(|c: char| !(c.is_alphanumeric() || c == '_' || c == '-'))
            .next()
            .unwrap_or("");
        let after = after.trim_start();
        let end = after
            .find(|c: char| c.is_whitespace() || c == ',')
            .unwrap_or(after.len());
        if !key.is_empty() && end > 0 {
            fields.insert(key.to_ascii_lowercase(), &after[..end]);
        }
        text = &after[end..];
    }
    fields
}

fn time(raw: &str) -> Option<f64> {
    crate::io::engineering(raw).ok().filter(|n| n.is_finite())
}

struct Timing {
    id: String,
    category: String,
    detail: String,
}

impl Timing {
    fn start(line: &str) -> Option<Self> {
        let (head, tail) = line.split_once('#')?;
        if !head.trim_end().eq_ignore_ascii_case("Violation") {
            return None;
        }
        let mut fields = tail.splitn(3, ':').map(str::trim);
        let id = fields.next()?.parse::<u64>().ok()?.to_string();
        let category = fields.next()?.to_owned();
        if category.is_empty() {
            return None;
        }
        Some(Self {
            id,
            category,
            detail: fields.next()?.to_owned(),
        })
    }

    fn row(self) -> Row {
        let fields = assignments(&self.detail);
        let get = |key| fields.get(key).copied().unwrap_or("");
        let event = ["tsig", "tstart", "time", "tref"]
            .iter()
            .find_map(|k| fields.get(*k))
            .and_then(|s| time(s));
        let signal = if get("sig").is_empty() {
            get("node")
        } else {
            get("sig")
        };
        [
            self.id,
            self.category,
            signal.into(),
            get("ref").into(),
            "s".into(),
            event.map(|x| x.to_string()).unwrap_or_default(),
            time(get("tref")).map(|x| x.to_string()).unwrap_or_default(),
            self.detail,
        ]
    }
}

fn ordinary(line: &str, id: usize) -> Option<Row> {
    const CODES: [&str; 12] = [
        "诊断",
        "比较偏差",
        "时序",
        "总线争用",
        "高阻状态",
        "不确定状态",
        "时序容差",
        "延迟表征",
        "功耗诊断",
        "多次翻转",
        "多脉冲",
        "电压越界",
    ];
    let mut words = line.split_whitespace();
    let word = words.next()?;
    if let (Some(at), Some(code), Some(sub), Some(signal)) =
        (time(word), words.next(), words.next(), words.next())
    {
        if let Ok(code) = code.parse::<usize>() {
            if sub.bytes().all(|c| c.is_ascii_digit()) {
                let label = CODES.get(code).unwrap_or(&"诊断");
                return Some([
                    id.to_string(),
                    format!("{label} ({code}/{sub})"),
                    signal.to_owned(),
                    String::new(),
                    "原始单位".into(),
                    at.to_string(),
                    String::new(),
                    line.into(),
                ]);
            }
        }
    }
    let keyword = word
        .split(|c: char| !c.is_alphanumeric() && c != '_')
        .next()?
        .to_ascii_lowercase();
    matches!(
        keyword.as_str(),
        "error" | "warning" | "fatal" | "violation"
    )
    .then(|| {
        [
            id.to_string(),
            word.trim_end_matches(':').into(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            line.into(),
        ]
    })
}

pub(super) fn read(path: &Path) -> Result<Vec<Row>, String> {
    let file = std::fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut records = Vec::new();
    let mut active: Option<Timing> = None;
    let mut input = BufReader::new(file);
    let mut buf = Vec::new();
    while input
        .read_until(b'\n', &mut buf)
        .map_err(|e| e.to_string())?
        != 0
    {
        let raw = String::from_utf8_lossy(&buf);
        let line = raw.trim_start_matches('\u{feff}').trim();
        let separator = line.is_empty()
            || line.starts_with(['*', '#', ';'])
            || line
                .strip_prefix('-')
                .is_some_and(|r| !r.as_bytes().first().is_some_and(u8::is_ascii_digit));
        let next = Timing::start(line);
        if !separator && next.is_none() && active.is_some() && !assignments(line).is_empty() {
            let detail = &mut active.as_mut().unwrap().detail;
            detail.push(' ');
            detail.push_str(line);
        } else {
            if let Some(done) = active.take() {
                records.push(done.row());
            }
            if let Some(next) = next {
                active = Some(next);
            } else if !separator {
                if let Some(row) = ordinary(line, records.len() + 1) {
                    records.push(row);
                }
            }
        }
        buf.clear();
    }
    if let Some(done) = active {
        records.push(done.row());
    }
    if records.is_empty() {
        Err("报告中没有可识别的 CustomSim 或 NanoSim 诊断记录。".into())
    } else {
        Ok(records)
    }
}
