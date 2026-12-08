//! File groups expand a requested signal into the matching curves from several sources.
use crate::{analysis, io::Dataset};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    path::{Path, PathBuf},
    sync::Arc,
};

#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(transparent)]
pub struct FileGroups(BTreeMap<usize, Vec<PathBuf>>);

impl FileGroups {
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    pub fn number(&self, path: &Path) -> Option<usize> {
        self.0
            .iter()
            .find(|(_, members)| members.iter().any(|p| p == path))
            .map(|(&id, _)| id)
    }

    pub fn members(&self, path: &Path) -> Option<&[PathBuf]> {
        self.0
            .values()
            .find(|members| members.iter().any(|p| p == path))
            .map(Vec::as_slice)
    }

    pub fn group(&mut self, files: &[PathBuf]) -> Result<usize, String> {
        let mut seen = HashSet::new();
        let selected: Vec<_> = files.iter().filter(|p| seen.insert(*p)).cloned().collect();
        if selected.is_empty() {
            return Err("请选择要分组的波形文件".into());
        }
        let occupied: HashSet<_> = selected.iter().filter_map(|p| self.number(p)).collect();
        if occupied.len() > 1 {
            return Err("Ungroup grouped files first".into());
        }
        if let Some(id) = occupied.into_iter().next() {
            let group = self.0.get_mut(&id).unwrap();
            let missing: Vec<_> = selected
                .into_iter()
                .filter(|p| !group.contains(p))
                .collect();
            group.extend(missing);
            return Ok(id);
        }
        let id = (1..).find(|i| !self.0.contains_key(i)).unwrap();
        self.0.insert(id, selected);
        Ok(id)
    }

    pub(crate) fn import_member(&mut self, id: usize, path: &Path) {
        if id > 0 {
            self.0.entry(id).or_default().push(path.to_owned());
        }
    }

    pub(crate) fn paths(&self) -> impl Iterator<Item = &Path> {
        self.0.values().flatten().map(PathBuf::as_path)
    }

    pub fn ungroup(&mut self, files: &[PathBuf]) {
        let selected: HashSet<_> = files.iter().collect();
        self.0.retain(|_, group| {
            group.retain(|p| !selected.contains(p));
            !group.is_empty()
        });
    }

    pub(crate) fn paths_mut(&mut self) -> impl Iterator<Item = &mut PathBuf> {
        self.0.values_mut().flatten()
    }
    pub(crate) fn validate(&self) -> Result<(), String> {
        let mut seen = HashSet::new();
        if self.0.contains_key(&0)
            || self.0.values().any(Vec::is_empty)
            || self
                .0
                .values()
                .flatten()
                .any(|p| p.as_os_str().is_empty() || !seen.insert(p))
        {
            return Err("文件分组包含空路径或重复的源文件".into());
        }
        Ok(())
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct GroupMember {
    pub path: PathBuf,
    pub plot: String,
    pub label: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct GroupView {
    pub members: Vec<GroupMember>,
    pub signals: Vec<String>,
}

impl GroupView {
    pub fn trace_name(&self, member: usize, signal: &str) -> String {
        format!("{signal} ({})", self.members[member].label)
    }

    /// The displayed names identify both the signal panel and its source, including sparse groups.
    pub fn lanes(&self, data: &Dataset) -> Vec<(usize, usize)> {
        let names: HashMap<_, _> = self
            .signals
            .iter()
            .enumerate()
            .map(|(i, s)| (s.as_str(), i))
            .collect();
        let labels: HashMap<_, _> = self
            .members
            .iter()
            .enumerate()
            .map(|(i, m)| (m.label.as_str(), i))
            .collect();
        data.signals
            .iter()
            .enumerate()
            .map(|(i, s)| {
                if let Some(text) = s.name.strip_suffix(')') {
                    for (at, _) in text.rmatch_indices(" (") {
                        if let (Some(&row), Some(&member)) =
                            (names.get(&text[..at]), labels.get(&text[at + 2..]))
                        {
                            return (row, member);
                        }
                    }
                }
                (i, 0)
            })
            .collect()
    }

    pub fn build(&self, datasets: &[Arc<Dataset>]) -> Result<Dataset, String> {
        if datasets.is_empty() || self.members.len() != datasets.len() {
            return Err("分组文件与已载入的数据集不一致".into());
        }
        let mut member_paths = HashSet::new();
        if self.members.iter().any(|m| !member_paths.insert(&m.path)) {
            return Err("分组中不能重复使用同一个源文件".into());
        }
        let distinct: HashSet<_> = self.members.iter().map(|m| m.label.as_str()).collect();
        if distinct.len() != self.members.len() {
            return Err("分组曲线需要可区分的源文件标签".into());
        }
        let unit = &datasets[0].unit;
        let wanted: HashSet<_> = self.signals.iter().map(String::as_str).collect();
        let mut by_member = Vec::with_capacity(datasets.len());
        for (member, data) in self.members.iter().zip(datasets) {
            let mut index = HashMap::with_capacity(wanted.len().min(data.signals.len()));
            for signal in &data.signals {
                if wanted.contains(signal.name.as_str()) {
                    index.entry(signal.name.as_str()).or_insert(signal);
                }
            }
            let scale = if index.is_empty() {
                1.
            } else {
                analysis::compatible_units(&data.unit, unit).ok_or_else(|| {
                    format!(
                        "{} 的横轴单位 {} 与 {} 不兼容",
                        member.label, data.unit, unit
                    )
                })?
            };
            by_member.push((scale, index));
        }
        let mut signals = Vec::new();
        let mut added = HashSet::new();
        let mut axes: HashMap<(*const f64, usize, u64), Arc<[f64]>> = HashMap::new();
        for name in &self.signals {
            if !added.insert(name) {
                continue;
            }
            for (i, (scale, index)) in by_member.iter().enumerate() {
                let Some(&source) = index.get(name.as_str()) else {
                    continue;
                };
                let mut trace = source.clone();
                trace.name = self.trace_name(i, &source.name);
                if *scale != 1. {
                    let key = (source.x.as_ptr(), source.x.len(), scale.to_bits());
                    trace.x = axes
                        .entry(key)
                        .or_insert_with(|| source.x.iter().map(|x| x * scale).collect())
                        .clone();
                }
                signals.push(trace);
            }
        }
        if signals.is_empty() {
            return Err("分组成员中没有已选信号".into());
        }
        Ok(Dataset {
            name: format!(
                "File Group · {}{}",
                self.members[0].label,
                if self.members.len() > 1 {
                    format!(" +{}", self.members.len() - 1)
                } else {
                    String::new()
                }
            ),
            unit: unit.clone(),
            signals,
        })
    }
}

/// A portable snapshot can have a gap in its saved row numbers if a source disappeared.
pub(crate) fn normalize_saved_lanes(
    lanes: &mut [(usize, usize)],
    signal_count: usize,
) -> Result<(), String> {
    if lanes.is_empty() {
        return Ok(());
    }
    if lanes.len() != signal_count {
        return Err("分组面板记录与信号数不一致".into());
    }
    let mut rows: Vec<_> = lanes.iter().map(|&(row, _)| row).collect();
    rows.sort_unstable();
    rows.dedup();
    for (row, _) in lanes {
        *row = rows.binary_search(row).unwrap();
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::io::{Signal, Values};
    use crate::session::{Session, Tab};

    #[test]
    fn file_groups_preserve_an_unselected_member_and_reject_cross_group_changes() {
        let [a, b, c, d] = ["a", "b", "c", "d"].map(PathBuf::from);
        let mut groups = FileGroups::default();
        assert_eq!(groups.group(std::slice::from_ref(&a)).unwrap(), 1);
        groups.group(&[a.clone(), b.clone()]).unwrap();
        groups.group(&[a.clone(), c.clone()]).unwrap();
        assert_eq!(
            groups.members(&b).unwrap(),
            [a.clone(), b.clone(), c.clone()]
        );
        assert_eq!(groups.group(std::slice::from_ref(&d)).unwrap(), 2);
        let before = groups.clone();
        assert!(groups.group(&[c.clone(), d]).is_err());
        assert_eq!(groups, before);
        groups.ungroup(&[a, c]);
        assert_eq!(groups.members(&b).unwrap(), std::slice::from_ref(&b));
        assert_eq!(groups.number(&b), Some(1));
    }

    fn signal(name: &str, x: &[f64], y: &[f64]) -> Signal {
        Signal {
            name: name.into(),
            x: x.into(),
            y: Values::analog(y.to_vec()),
        }
    }
    #[test]
    fn groups_keep_full_names_independent_axes_and_shared_samples() {
        let a = Arc::new(Dataset {
            name: "tran".into(),
            unit: "ns".into(),
            signals: vec![
                signal("dut.v(out)", &[0., 2.], &[1., 2.]),
                signal("top.v(out)", &[0., 2.], &[8., 8.]),
                signal("only_a", &[0., 2.], &[2., 3.]),
            ],
        });
        let b = Arc::new(Dataset {
            name: "tran".into(),
            unit: "ps".into(),
            signals: vec![signal("dut.v(out)", &[0., 500., 1250.], &[3., 5., 7.])],
        });
        let view = GroupView {
            members: ["a", "b"]
                .map(|label| GroupMember {
                    path: label.into(),
                    plot: "tran".into(),
                    label: label.into(),
                })
                .to_vec(),
            signals: vec!["dut.v(out)".into(), "only_a".into(), "dut.v(out)".into()],
        };
        let chart = view.build(&[a.clone(), b.clone()]).unwrap();
        assert_eq!(
            chart
                .signals
                .iter()
                .map(|s| s.name.as_str())
                .collect::<Vec<_>>(),
            ["dut.v(out) (a)", "dut.v(out) (b)", "only_a (a)"]
        );
        let xb = &chart.signals[1].x;
        assert!((xb[1] - 0.5).abs() < 1e-14 && (xb[2] - 1.25).abs() < 1e-14);
        assert!(Arc::ptr_eq(&chart.signals[0].x, &a.signals[0].x));
        let (Values::Analog(v), Values::Analog(original)) = (&chart.signals[1].y, &b.signals[0].y)
        else {
            panic!()
        };
        assert!(Arc::ptr_eq(v, original));
        assert_eq!(v.as_slice(), [3., 5., 7.]);
        let freq = Arc::new(Dataset {
            unit: "MHz".into(),
            ..(*b).clone()
        });
        assert!(view.build(&[a, freq]).is_err());
    }

    #[test]
    fn sx_recovers_a_grouped_mixed_source_panel_and_its_unplotted_members() {
        let dir = tempfile::tempdir().unwrap();
        for (name, last) in [("a", 3), ("b", 6), ("c", 9)] {
            std::fs::write(
                dir.path().join(format!("{name}.csv")),
                format!("time,x,y\n0,0,0\n1,{last},2\n"),
            )
            .unwrap();
        }
        let path = dir.path().join("group.sx");
        let sx = "wdf 0 a.csv gidx=7 load=used\nwdf 1 b.csv gidx=7 load=used\nwdf 2 c.csv gidx=7 load=used\npanel_begin linear\nline src=wdf fidx=0 name=x\nline src=wdf fidx=1 name=x\npanel_end\n";
        std::fs::write(&path, sx).unwrap();
        let (state, data) = crate::session::open(&path).unwrap();
        assert_eq!(state.tabs.len(), 4);
        assert_eq!(
            state
                .groups
                .number(&dir.path().join("c.csv").canonicalize().unwrap()),
            Some(7)
        );
        assert_eq!(state.tabs[0].shown, ["x (F0:a.csv)", "x (F1:b.csv)"]);
        assert!(state.tabs[0].overlay);
        let view = state.tabs[0].group_view.as_ref().unwrap();
        assert_eq!(view.lanes(&data[0]), [(0, 0), (0, 1)]);
        let Values::Analog(y) = &data[0].signals[1].y else {
            panic!()
        };
        assert_eq!(y[1], 6.);
        assert!(state.tabs[1..].iter().all(|t| t.shown.is_empty()));
        state.write(&dir.path().join("reopen.wvr")).unwrap();
        let (_, rebuilt) = crate::session::open(&dir.path().join("reopen.wvr")).unwrap();
        assert_eq!(rebuilt.len(), 4);

        let archive = dir.path().join("portable.wvs");
        let layout = crate::io::LegacyView {
            left: 0.,
            right: 1.,
            selected: vec![0, 1],
            cursors: [None, None],
            log: false,
            radix: None,
            rf: None,
            overlay: true,
            group_lanes: view.lanes(&data[0]),
        };
        crate::io::write_portable_session(&archive, &[(&data[0], layout)], 0).unwrap();
        for name in ["a", "b", "c"] {
            std::fs::remove_file(dir.path().join(format!("{name}.csv"))).unwrap();
        }
        let (snapshot, portable) = crate::session::open(&archive).unwrap();
        assert!(snapshot.tabs[0].overlay);
        assert_eq!(snapshot.tabs[0].group_lanes, [(0, 0), (0, 1)]);
        let Values::Analog(y) = &portable[0].signals[1].y else {
            panic!()
        };
        assert_eq!(y[1], 6.);
    }

    #[test]
    fn save_and_move_the_entire_group_then_reopen_the_plotted_values() {
        let temp = tempfile::tempdir().unwrap();
        let before = temp.path().join("before");
        std::fs::create_dir_all(&before).unwrap();
        let mut members = vec![];
        for (name, last) in [("slow", 3.), ("fast", 12.)] {
            let path = before.join(format!("{name}.csv"));
            std::fs::write(&path, format!("time,out\n0,0\n1,{last}\n")).unwrap();
            let d = crate::io::load(&path).unwrap().remove(0);
            members.push(GroupMember {
                path,
                plot: d.name,
                label: name.into(),
            });
        }
        let mut groups = FileGroups::default();
        groups
            .group(&members.iter().map(|m| m.path.clone()).collect::<Vec<_>>())
            .unwrap();
        let view = GroupView {
            members,
            signals: vec!["out".into()],
        };
        let data: Vec<_> = view
            .members
            .iter()
            .map(|m| Arc::new(crate::io::load(&m.path).unwrap().remove(0)))
            .collect();
        let built = view.build(&data).unwrap();
        let state = Session {
            version: 1,
            active: 0,
            comparison: None,
            groups,
            tabs: vec![Tab {
                source: None,
                plot: built.name,
                shown: built.signals.into_iter().map(|s| s.name).collect(),
                range: [0., 1.],
                cursors: [None, None],
                overlay: true,
                rf: None,
                log_x: false,
                radix: Default::default(),
                derivation: None,
                group_view: Some(view),
                group_lanes: vec![],
            }],
        };
        state.write(&before.join("group.wvr")).unwrap();
        let json = std::fs::read_to_string(before.join("group.wvr")).unwrap();
        assert!(!json.contains(&*before.to_string_lossy()));
        let after = temp.path().join("after");
        std::fs::rename(before, &after).unwrap();
        let (loaded, datasets) = crate::session::open(&after.join("group.wvr")).unwrap();
        assert_eq!(
            loaded
                .groups
                .number(&after.join("fast.csv").canonicalize().unwrap()),
            Some(1)
        );
        let Values::Analog(y) = &datasets[0].signals[1].y else {
            panic!()
        };
        assert_eq!(y.as_slice(), [0., 12.]);
    }
}
