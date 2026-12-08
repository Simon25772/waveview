//! Hierarchy and display names shared by the desktop and remote signal browsers.
use crate::io::Signal;
use std::{borrow::Cow, collections::HashMap, path::Path};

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

impl Hierarchy {
    pub fn new(signals: &[Signal]) -> Self {
        let mut nodes = vec![Scope::default()];
        let mut lookup = HashMap::new();
        let mut owners = Vec::with_capacity(signals.len());
        for signal in signals {
            let path = signal_path(&signal.name);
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
        Self { scopes, count }
    }

    pub fn dragged_signals(&self, scope: usize) -> impl Iterator<Item = usize> + '_ {
        let all = if scope == 0 { self.count } else { 0 };
        (0..all).chain(self.scopes[scope].signals.iter().copied())
    }
}

pub fn file_labels<'a>(files: impl Iterator<Item = (Option<&'a Path>, &'a str)>) -> Vec<String> {
    let files: Vec<_> = files.collect();
    let mut first = HashMap::new();
    let mut counts = HashMap::new();
    for &(path, _) in &files {
        if let Some(path) = path {
            *counts.entry(path).or_insert(0usize) += 1;
            first
                .entry(path.file_name())
                .and_modify(|p: &mut Option<&Path>| {
                    if *p != Some(path) {
                        *p = None;
                    }
                })
                .or_insert(Some(path));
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
            let name = if first[&path.file_name()].is_none() {
                path.to_string_lossy()
            } else {
                base.clone()
            };
            if plot == base || counts[path] == 1 {
                name.into_owned()
            } else {
                format!("{name} · {plot}")
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::io::Values;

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
                y: Values::Analog(vec![1.]),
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
            file_labels(paths.into_iter()),
            ["a/output.raw", "b/output.raw"]
        );
    }
}
