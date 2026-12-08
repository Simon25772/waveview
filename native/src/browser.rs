//! Hierarchy and display names shared by the desktop and remote signal browsers.
use crate::{
    io::{Dataset, Signal},
    session::{Session, Tab},
};
use std::{
    borrow::Cow,
    collections::{HashMap, HashSet},
    fs,
    io::Read,
    path::{Path, PathBuf},
    sync::Arc,
    time::SystemTime,
};

#[derive(Default)]
pub struct Scope {
    pub label: String,
    pub parent: usize,
    pub children: Vec<usize>,
    pub signals: Vec<usize>,
    pub end: usize,
}

pub struct Hierarchy {
    /// Depth-first order. Every subtree occupies the half-open range id..end.
    pub scopes: Vec<Scope>,
    count: usize,
    grouped: bool,
}

fn signal_path(name: &str) -> &str {
    if let Some((prefix, rest)) = name.split_once('(') {
        if prefix.eq_ignore_ascii_case("v") || prefix.eq_ignore_ascii_case("i") {
            if let Some(path) = rest.strip_suffix(')') {
                return path;
            }
        }
    }
    name
}

pub fn leaf_name(name: &str) -> Cow<'_, str> {
    let path = signal_path(name);
    let Some((_, leaf)) = path.rsplit_once(['.', '/']) else {
        return Cow::Borrowed(name);
    };
    if path.len() != name.len() {
        Cow::Owned(format!("{}({leaf})", &name[..1]))
    } else {
        Cow::Borrowed(leaf)
    }
}

// Only synthesized comparison traces carry a trailing " (source)" label.
fn comparison_signal(name: &str) -> &str {
    let Some(body) = name.strip_suffix(')') else {
        return name;
    };
    let mut depth = 1;
    for (i, ch) in body.char_indices().rev() {
        match ch {
            ')' => depth += 1,
            '(' => {
                depth -= 1;
                if depth == 0 {
                    if let Some(base) = body[..i].strip_suffix(' ') {
                        return base;
                    }
                    break;
                }
            }
            _ => {}
        }
    }
    // A file name can legally contain unmatched parentheses.
    name.split_once(" (").map_or(name, |(base, _)| base)
}

impl Hierarchy {
    pub fn new(signals: &[Signal]) -> Self {
        Self::build(signals, false)
    }

    pub fn grouped(signals: &[Signal]) -> Self {
        Self::build(signals, true)
    }

    pub fn leaf_name<'a>(&self, name: &'a str) -> Cow<'a, str> {
        if !self.grouped {
            return leaf_name(name);
        }
        let base = comparison_signal(name);
        let short = leaf_name(base);
        if short == base {
            Cow::Borrowed(name)
        } else {
            Cow::Owned(format!("{short}{}", &name[base.len()..]))
        }
    }

    fn build(signals: &[Signal], grouped: bool) -> Self {
        let mut nodes = vec![Scope::default()];
        let mut lookup = HashMap::new();
        let mut owners = Vec::with_capacity(signals.len());
        for signal in signals {
            let path = signal_path(if grouped {
                comparison_signal(&signal.name)
            } else {
                &signal.name
            });
            let mut parts = path.split(['.', '/']).filter(|s| !s.is_empty()).peekable();
            let mut parent = 0;
            while let Some(part) = parts.next() {
                if parts.peek().is_none() {
                    break;
                }
                parent = *lookup.entry((parent, part)).or_insert_with(|| {
                    let id = nodes.len();
                    nodes.push(Scope {
                        label: part.to_owned(),
                        parent,
                        ..Default::default()
                    });
                    nodes[parent].children.push(id);
                    id
                });
            }
            owners.push(parent);
        }
        // WaveView represents unqualified signals in an explicit toplevel node.
        // A file root selects the file itself and has no signals of its own.
        if owners.contains(&0) {
            let top = *lookup.entry((0, "toplevel")).or_insert_with(|| {
                let id = nodes.len();
                nodes.push(Scope {
                    label: "toplevel".into(),
                    parent: 0,
                    ..Default::default()
                });
                nodes[0].children.push(id);
                id
            });
            for id in &mut owners {
                if *id == 0 {
                    *id = top;
                }
            }
        }
        let mut scopes = Vec::with_capacity(nodes.len());
        let mut ids = vec![0; nodes.len()];
        let mut stack = vec![(0, false)];
        while let Some((old, done)) = stack.pop() {
            if done {
                let end = scopes.len();
                let scope: &mut Scope = &mut scopes[ids[old]];
                scope.end = end;
                continue;
            }
            let mut children = std::mem::take(&mut nodes[old].children);
            children.sort_unstable_by(|a, b| nodes[*a].label.cmp(&nodes[*b].label));
            let id = scopes.len();
            ids[old] = id;
            let parent = ids[nodes[old].parent];
            scopes.push(Scope {
                label: std::mem::take(&mut nodes[old].label),
                parent,
                ..Default::default()
            });
            if id != 0 {
                scopes[parent].children.push(id);
            }
            stack.push((old, true));
            stack.extend(children.into_iter().rev().map(|child| (child, false)));
        }
        let count = owners.len();
        for (i, owner) in owners.into_iter().enumerate() {
            scopes[ids[owner]].signals.push(i);
        }
        Self {
            scopes,
            count,
            grouped,
        }
    }

    pub fn dragged_signals(&self, scope: usize) -> impl Iterator<Item = usize> + '_ {
        let all = if scope == 0 { self.count } else { 0 };
        (0..all).chain(self.scopes[scope].signals.iter().copied())
    }
}

/// Re-read each source once, including its derived views, before applying any changes.
pub fn reload(tabs: &[Tab]) -> Result<Vec<Arc<Dataset>>, String> {
    let mut tabs = tabs.to_vec();
    for tab in &mut tabs {
        // A regenerated file can lose plotted names or RF ports. Only the refreshed
        // data model is resolved here. Each viewer restores its surviving curves.
        if !tab.plot.is_empty() {
            tab.shown.clear();
        }
        tab.rf = None;
    }
    Session {
        groups: Default::default(),
        version: 1,
        comparison: None,
        active: 0,
        tabs,
    }
    .materialize()
}

/// Identify a regenerated result without scanning its waveform data. An append on the same
/// file does not require the replacement confirmation used for rewritten simulations.
#[derive(Clone, PartialEq, Eq)]
pub struct FileStamp {
    len: u64,
    header_date: Option<String>,
    modified: Option<SystemTime>,
    #[cfg(unix)]
    identity: (u64, u64),
    #[cfg(not(unix))]
    created: Option<SystemTime>,
}

impl FileStamp {
    pub fn read(path: &Path) -> Option<Self> {
        let metadata = fs::metadata(path).ok()?;
        #[cfg(unix)]
        use std::os::unix::fs::MetadataExt;
        Some(Self {
            len: metadata.len(),
            header_date: if metadata.is_file() {
                header_date(path)
            } else {
                None
            },
            modified: metadata.modified().ok(),
            #[cfg(unix)]
            identity: (metadata.dev(), metadata.ino()),
            #[cfg(not(unix))]
            created: metadata.created().ok(),
        })
    }

    pub fn regenerated(&self, new: &Self) -> bool {
        #[cfg(unix)]
        let replaced = self.identity != new.identity;
        #[cfg(not(unix))]
        let replaced = self.created != new.created;
        replaced || new.len < self.len || (new.len == self.len && new.modified != self.modified)
    }
}

/// Index a destination once when rebinding multiple views to the same signal list.
pub struct SignalLookup<'a>(HashMap<&'a str, usize>);

impl<'a> SignalLookup<'a> {
    pub fn new(target: &'a Dataset) -> Self {
        let mut names = HashMap::with_capacity(target.signals.len());
        for (i, signal) in target.signals.iter().enumerate() {
            names.entry(signal.name.as_str()).or_insert(i);
        }
        Self(names)
    }

    pub fn find(&self, old: &Dataset, id: usize) -> Option<usize> {
        self.0.get(old.signals.get(id)?.name.as_str()).copied()
    }

    /// Keep unmatched positions until the caller applies the change to its plotted view.
    pub fn map(&self, old: &Dataset, shown: &[usize]) -> Vec<Option<usize>> {
        shown.iter().map(|&i| self.find(old, i)).collect()
    }
}

fn source_extension(path: &Path) -> String {
    let raw = if path
        .extension()
        .is_some_and(|s| s.eq_ignore_ascii_case("gz"))
    {
        path.file_stem().map(Path::new).unwrap_or(path)
    } else {
        path
    };
    raw.extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_ascii_lowercase()
}

pub fn source_title<'a>(path: &Path, data: &'a Dataset) -> &'a str {
    if source_extension(path) == "vcd" {
        "N/A"
    } else {
        &data.name
    }
}

// Bound the header work independently of trace length, including for gzip input.
fn header_date(path: &Path) -> Option<String> {
    let format = source_extension(path);
    if !matches!(format.as_str(), "raw" | "vcd") {
        return None;
    }
    let file = fs::File::open(path).ok()?;
    let stream: Box<dyn Read> = if path
        .extension()
        .is_some_and(|s| s.eq_ignore_ascii_case("gz"))
    {
        Box::new(flate2::read::GzDecoder::new(file))
    } else {
        Box::new(file)
    };
    let mut prefix = Vec::new();
    stream.take(8192).read_to_end(&mut prefix).ok()?;
    let text = if prefix.starts_with(&[0xff, 0xfe]) || prefix.get(1) == Some(&0) {
        let code_units = prefix
            .chunks_exact(2)
            .map(|p| u16::from_le_bytes([p[0], p[1]]));
        std::char::decode_utf16(code_units)
            .map(|c| c.unwrap_or(char::REPLACEMENT_CHARACTER))
            .collect::<String>()
            .into()
    } else {
        String::from_utf8_lossy(&prefix)
    };
    let value = match format.as_str() {
        "raw" => text
            .lines()
            .take_while(|s| !s.trim_end().eq_ignore_ascii_case("Variables:"))
            .find_map(|line| {
                let (key, value) = line.split_once(':')?;
                key.trim()
                    .eq_ignore_ascii_case("Date")
                    .then(|| value.trim().to_owned())
            })?,
        _ => {
            let mut tokens = text.split_ascii_whitespace();
            // VCD header directives precede $enddefinitions. Skip complete comments and version strings.
            loop {
                let directive = tokens.next()?;
                if directive == "$enddefinitions" {
                    return None;
                }
                let mut fields = Vec::new();
                loop {
                    let field = tokens.next()?;
                    if field == "$end" {
                        break;
                    }
                    if directive == "$date" {
                        fields.push(field);
                    }
                }
                if directive == "$date" {
                    break fields.join(" ");
                }
            }
        }
    };
    (!value.is_empty()).then_some(value)
}

/// The properties report uses data already decoded. File dialogs never scan waveform samples.
pub fn properties(
    path: &Path,
    data: &Dataset,
    title: Option<&str>,
    stamp: Option<&FileStamp>,
) -> String {
    let stored_title = source_title(path, data);
    let extension = source_extension(path);
    let format = match extension.as_str() {
        "raw" => "Spice RAW file".to_owned(),
        "vcd" => "ASCII VCD file".to_owned(),
        "wdf" => "WDF file".to_owned(),
        "" => "Waveform data".to_owned(),
        ext => format!("{} file", ext.to_ascii_uppercase()),
    };
    let path = std::path::absolute(path).unwrap_or_else(|_| path.to_owned());
    let date = stamp
        .and_then(|s| s.header_date.as_deref())
        .unwrap_or("[N/A]");
    let time = if extension == "vcd" { date } else { "[N/A]" };
    format!("Path: {}\nTitle: {}\nSource title: {stored_title}\nDate: {date}\nTime: {time}\nType: {format}\nVersion: [N/A]\nData: Full Range\n# of Signals: {}",
        path.display(), title.unwrap_or(stored_title), data.signals.len())
}

/// Directory identifiers belong to the browser window. Closing a file only retires its F index.
#[derive(Default)]
pub struct DirectoryIndex {
    directories: Vec<PathBuf>,
    ids: HashMap<PathBuf, usize>,
    files: Vec<PathBuf>,
}

impl DirectoryIndex {
    fn id_for(&mut self, file: &Path) -> usize {
        let parent = file.parent().unwrap_or(Path::new(""));
        if let Some(&id) = self.ids.get(parent) {
            return id;
        }
        let id = self.directories.len();
        self.directories.push(parent.to_owned());
        self.ids.insert(parent.to_owned(), id);
        id
    }

    fn sync_files<'a>(&mut self, paths: impl IntoIterator<Item = &'a Path>) {
        let mut unique = HashSet::new();
        let opened: Vec<_> = paths.into_iter().filter(|p| unique.insert(*p)).collect();
        self.files.retain(|p| unique.remove(p.as_path()));
        for p in opened {
            if unique.remove(p) {
                self.id_for(p);
                self.files.push(p.to_owned());
            }
        }
    }

    pub fn directory_table<'a>(&mut self, paths: impl IntoIterator<Item = &'a Path>) -> String {
        use std::fmt::Write;
        self.sync_files(paths);
        let mut out = String::from("Directory Table\n");
        for (i, dir) in self.directories.iter().enumerate() {
            let absolute = std::path::absolute(if dir.as_os_str().is_empty() {
                Path::new(".")
            } else {
                dir
            })
            .unwrap_or_else(|_| dir.to_path_buf());
            let _ = writeln!(out, "D{i}: {}", absolute.display());
        }
        out.push_str("\nFile Table\n");
        for (i, file) in self.files.iter().enumerate() {
            let absolute = std::path::absolute(file).unwrap_or_else(|_| file.to_path_buf());
            let _ = writeln!(out, "F{i}: {}", absolute.display());
        }
        out
    }

    pub fn file_labels<'a>(
        &mut self,
        files: impl Iterator<Item = (Option<&'a Path>, &'a str)>,
    ) -> Vec<String> {
        let files: Vec<_> = files.collect();
        self.sync_files(files.iter().filter_map(|(p, _)| *p));
        let mut counts = HashMap::new();
        for (path, _) in &files {
            if let Some(path) = path {
                *counts.entry(*path).or_insert(0usize) += 1;
            }
        }
        files
            .into_iter()
            .map(|(path, plot)| {
                let Some(path) = path else {
                    return plot.to_owned();
                };
                let base = path
                    .file_name()
                    .unwrap_or(path.as_os_str())
                    .to_string_lossy();
                let label = format!("D{}:{base}", self.id_for(path));
                if plot == base || counts[path] == 1 {
                    label
                } else {
                    format!("{label} · {plot}")
                }
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::io::Values;

    #[test]
    fn properties_read_simulator_header_dates_and_ignore_host_clock() {
        use std::io::Write;
        let temp = tempfile::tempdir().unwrap();
        let date = "Mon May 12 13:14:15 2025";
        let path = temp.path().join("dated.vcd.gz");
        let mut writer = flate2::write::GzEncoder::new(
            fs::File::create(&path).unwrap(),
            flate2::Compression::fast(),
        );
        write!(writer, "$comment literal $date skipped $end\n$date\n {date}\n$end\n$version Verilator release $end\n$enddefinitions $end").unwrap();
        writer.finish().unwrap();
        let captured = FileStamp::read(&path).unwrap();
        let data = Dataset {
            name: "dated.vcd".into(),
            unit: "ns".into(),
            signals: vec![],
        };
        fs::remove_file(&path).unwrap();
        let report = properties(&path, &data, None, Some(&captured));
        assert!(
            report.contains(&format!("Date: {date}\nTime: {date}")),
            "{report}"
        );
        assert!(report.contains("Version: [N/A]"));

        let raw = temp.path().join("dated.raw");
        let header = format!("Title: Test\r\nDate: {date}\r\nVariables:\r\n");
        let bytes: Vec<u8> = header
            .encode_utf16()
            .flat_map(|c| c.to_le_bytes())
            .collect();
        fs::write(&raw, bytes).unwrap();
        let before = FileStamp::read(&raw).unwrap();
        assert!(properties(&raw, &data, None, Some(&before))
            .contains(&format!("Date: {date}\nTime: [N/A]")));
        fs::OpenOptions::new()
            .append(true)
            .open(&raw)
            .unwrap()
            .write_all(b"misc")
            .unwrap();
        let appended = FileStamp::read(&raw).unwrap();
        assert!(!before.regenerated(&appended));
        fs::write(&raw, b"Title: Regenerated").unwrap();
        assert!(appended.regenerated(&FileStamp::read(&raw).unwrap()));
    }

    #[test]
    fn file_menu_targets_keep_order_and_source_metadata() {
        let fixture = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/ramp.raw");
        let data = crate::io::load(&fixture).unwrap().remove(0);
        let mut other = data.clone();
        other.signals.reverse();
        other.signals[0].name = "v(aux)".into();
        assert_eq!(
            SignalLookup::new(&other).map(&data, &[1, 0, 3]),
            [None, Some(1), None]
        );
        let text = properties(&fixture, &data, Some("Run B"), None);
        for field in [
            "Title: Run B",
            "Source title: Transient Analysis",
            "Type: Spice RAW file",
            "# of Signals: 2",
        ] {
            assert!(text.contains(field), "{text}");
        }
        let vcd = Path::new("case/test.vcd.gz");
        assert_eq!(source_title(vcd, &data), "N/A");
        assert!(properties(vcd, &data, None, None).contains("ASCII VCD file"));

        let a = Path::new("case/a/ramp.raw");
        let b = Path::new("case/b/ramp.raw");
        let c = Path::new("case/a/sweep.raw");
        let mut directories = DirectoryIndex::default();
        let table = directories.directory_table([a, a, b, c]);
        assert_eq!(table, directories.directory_table([b, c, a]));
        assert_eq!(
            directories.file_labels([(Some(b), "tran")].into_iter()),
            ["D1:ramp.raw"]
        );
        let after_close = directories.directory_table([b]);
        assert_eq!(
            after_close
                .lines()
                .filter(|row| row.starts_with("D0: "))
                .count(),
            1
        );
        assert!(after_close.contains(&format!(
            "F0: {}",
            std::path::absolute(b).unwrap().display()
        )));
        let rows: Vec<_> = table.lines().filter(|row| row.contains(": ")).collect();
        assert_eq!(rows.len(), 5);
        for (row, id, target) in [
            (0, "D0", a.parent().unwrap()),
            (1, "D1", b.parent().unwrap()),
            (2, "F0", a),
            (3, "F1", b),
            (4, "F2", c),
        ] {
            assert_eq!(
                rows[row],
                format!("{id}: {}", std::path::absolute(target).unwrap().display())
            );
        }
    }

    #[test]
    fn comparison_tree_uses_only_the_original_signal_path() {
        let names = [
            "v(in) (corner.v2.raw)",
            "v(top.amp.out) (/runs/corner (slow).raw)",
            "top/bus.data (run(42).vcd)",
            "i(top.amp.bias) (file)with).raw)",
        ];
        let signals: Vec<_> = names
            .iter()
            .map(|&name| Signal {
                name: name.into(),
                x: vec![0.].into(),
                y: Values::Analog(vec![1.].into()),
            })
            .collect();
        let tree = Hierarchy::grouped(&signals);
        assert_eq!(
            tree.scopes
                .iter()
                .map(|s| s.label.as_str())
                .collect::<Vec<_>>(),
            ["", "top", "amp", "bus", "toplevel"]
        );
        assert_eq!(tree.scopes[2].signals, [1, 3]);
        assert_eq!(tree.scopes[3].signals, [2]);
        assert_eq!(tree.scopes[4].signals, [0]);
        assert_eq!(tree.leaf_name(names[0]), names[0]);
        assert_eq!(tree.leaf_name(names[1]), "v(out) (/runs/corner (slow).raw)");
        assert_eq!(tree.leaf_name(names[2]), "data (run(42).vcd)");
        assert_eq!(tree.leaf_name(names[3]), "i(bias) (file)with).raw)");
        let plain = Hierarchy::new(&signals);
        assert_eq!(plain.leaf_name(names[1]), leaf_name(names[1]));
        assert!(plain.scopes.iter().any(|s| s.label.contains("corner")));
    }

    #[test]
    fn parent_scopes_and_same_named_sources_stay_distinct() {
        let names = [
            "v(top.amp.gate)",
            "top/adc/valid",
            "i(top.amp.bias)",
            "top2.a",
            "clock",
        ];
        let signals: Vec<_> = names
            .iter()
            .map(|name| Signal {
                name: name.to_string(),
                x: vec![0.].into(),
                y: Values::analog(vec![1.]),
            })
            .collect();
        let tree = Hierarchy::new(&signals);
        let top = tree.scopes.iter().position(|p| p.label == "top").unwrap();
        let amp = tree.scopes.iter().position(|p| p.label == "amp").unwrap();
        assert_eq!(tree.scopes[amp].parent, top);
        assert!(tree.scopes[0].signals.is_empty());
        assert_eq!(tree.dragged_signals(amp).collect::<Vec<_>>(), [0, 2]);
        assert!(tree.dragged_signals(top).next().is_none());
        assert_eq!(tree.dragged_signals(0).count(), 5);
        assert_eq!(leaf_name("v(top.amp.bias)"), "v(bias)");
        assert_eq!(leaf_name("top.lane[2:0]"), "lane[2:0]");
        let paths = [
            (Some(Path::new("a/output.raw")), "tran"),
            (Some(Path::new("b/output.raw")), "tran"),
        ];
        assert_eq!(
            DirectoryIndex::default().file_labels(paths.into_iter()),
            ["D0:output.raw", "D1:output.raw"]
        );
    }
}
