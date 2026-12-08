use super::*;
use crate::ace::{formula::general, graph::engineering, File};

fn condition(file: &File, named: bool) -> String {
    list(State::sweep_params(file).into_iter().map(|(key, value)| {
        if named {
            format!("{key}={}", engineering(value, 6))
        } else {
            general(value, 6)
        }
    }))
}

impl State {
    fn trace_ids(&self, key: &str) -> Result<Vec<String>, String> {
        let w = self.wave(key)?;
        if let Some(rows) = self.families.get(key) {
            return Ok(rows.iter().map(|(_, w)| w.clone()).collect());
        }
        Ok(self
            .sweep_members(&w.file)
            .into_iter()
            .map(|f| self.find(&self.files[f], &w.name))
            .filter(|id| id != NULL)
            .collect())
    }
    fn trace_by_condition(&self, id: &str, name: &str, text: &str) -> Answer {
        let mut query = BTreeMap::new();
        for part in text
            .split(|c: char| c == ',' || c.is_whitespace())
            .filter(|s| !s.is_empty())
        {
            let Some((k, v)) = part.split_once('=') else {
                return Ok(NULL.into());
            };
            let Ok(value) = number(v) else {
                return Ok(NULL.into());
            };
            if query.insert(k, value).is_some() {
                return Ok(NULL.into());
            }
        }
        if query.is_empty() {
            return Ok(NULL.into());
        }
        for k in self.sweep_members(self.source_id(id)?) {
            let fields = Self::sweep_params(&self.files[k]);
            if query.iter().all(|(name, v)| {
                fields
                    .iter()
                    .any(|(k, p)| k == *name && (p - v).abs() <= 1e-12 * p.abs().max(v.abs()))
            }) {
                return Ok(self.find(&self.files[k], name));
            }
        }
        Ok(NULL.into())
    }
    // A sweep signal and its first individual trace have distinct ACE identities.
    // Only the trace metadata is new; all samples remain shared with the source.
    fn sweep_member(&mut self, key: String) -> Answer {
        if key == NULL {
            return Ok(key);
        }
        if let Some(id) = self.results.members.get(&key) {
            return Ok(id.clone());
        }
        let w = self.wave(&key)?;
        let Samples::Loaded(data) = &w.samples else {
            return Ok(key);
        };
        if Self::sweep_params(self.file(&w.file)?).is_empty() {
            return Ok(key);
        }
        let view = Wave {
            file: w.file.clone(),
            name: w.name.clone(),
            unit: w.unit.clone(),
            samples: Samples::Loaded(data.clone()),
            width: w.width,
            alias: w.alias.clone(),
            imag: None,
            direct_complex: false,
            yunit: w.yunit.clone(),
            attributes: w.attributes.clone(),
            cache: Default::default(),
        };
        let id = self.handle("member");
        self.waves.insert(id.clone(), view);
        self.results.members.insert(key, id.clone());
        Ok(id)
    }

    pub(super) fn sweep_query(&mut self, args: &[&str]) -> Answer {
        let is_member = |id: &str| id.starts_with("wvs_member_") && self.waves.contains_key(id);
        match args {
            ["sx_get_parm_cond", id] => {
                if is_member(id) {
                    return Ok(condition(self.file(self.source_id(id)?)?, true));
                }
                if self.waves.contains_key(*id)
                    || self.files.contains_key(*id)
                    || self.graph.as_ref().is_some_and(|g| g.has_line(id))
                {
                    Ok(String::new())
                } else {
                    Err("expected a signal or line object".into())
                }
            }
            ["sx_get_num_sweeps", id] => {
                if is_member(id) {
                    return Ok("1".into());
                }
                Ok(self.sweep_members(self.source_id(id)?).len().to_string())
            }
            ["sx_get_sweep_parameters", id] => {
                if is_member(id) {
                    return Ok(String::new());
                }
                Ok(list(
                    Self::sweep_params(self.file(self.source_id(id)?)?)
                        .into_iter()
                        .map(|p| p.0),
                ))
            }
            ["sx_get_sweep_conditions", id, flag @ ..] if flag.len() <= 1 => {
                let source = self.source_id(id)?;
                if is_member(id) || Self::sweep_params(self.file(source)?).is_empty() {
                    return Ok(String::new());
                }
                let named = flag.first().is_some_and(|s| matches!(*s, "withname" | "1"));
                Ok(list(
                    self.sweep_members(source)
                        .into_iter()
                        .map(|id| condition(&self.files[id], named)),
                ))
            }
            ["sx_get_sweep_condition", f, i, flag @ ..] if flag.len() <= 1 => {
                if is_member(f) {
                    return Ok(String::new());
                }
                let members = self.sweep_members(self.source_id(f)?);
                let Some(id) = i.parse::<usize>().ok().and_then(|i| members.get(i)) else {
                    return Ok(String::new());
                };
                let names = flag
                    .first()
                    .is_some_and(|s| matches!(s.to_ascii_lowercase().as_str(), "withname" | "1"));
                Ok(condition(&self.files[*id], names))
            }
            ["sx_find_trace_in_file", f, name, cond] => {
                let key = self.trace_by_condition(f, name, cond)?;
                self.sweep_member(key)
            }
            ["sx_extract_trace", src, "-trace", i] => {
                let key = self.resolve_waves(src)?.remove(0);
                let candidate = i
                    .parse::<usize>()
                    .ok()
                    .and_then(|i| self.trace_ids(&key).ok()?.get(i).cloned())
                    .unwrap_or(NULL.into());
                self.sweep_member(candidate)
            }
            ["sx_extract_trace", src, cond] => {
                let key = self.resolve_waves(src)?.remove(0);
                let w = self.wave(&key)?;
                let candidate = self.trace_by_condition(&w.file, &w.name, cond)?;
                self.sweep_member(candidate)
            }
            ["sx_next_trace", key] => {
                if is_member(key) || !self.waves.contains_key(*key) {
                    return Ok(String::new());
                }
                let ids = self.trace_ids(key)?;
                let next = ids
                    .iter()
                    .position(|k| k == key)
                    .and_then(|i| ids.get(i + 1))
                    .cloned();
                match next {
                    Some(id) => self.sweep_member(id),
                    None => Ok(String::new()),
                }
            }
            _ => Err("invalid source command or options".into()),
        }
    }
}
