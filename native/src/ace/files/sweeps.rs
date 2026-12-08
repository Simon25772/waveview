use super::*;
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
    pub(super) fn sweep_query(&self, args: &[&str]) -> Answer {
        match args {
            ["sx_get_sweep_condition", f, i, flag @ ..] if flag.len() <= 1 => {
                let members = self.sweep_members(self.source_id(f)?);
                let Some(id) = i.parse::<usize>().ok().and_then(|i| members.get(i)) else {
                    return Ok(String::new());
                };
                let names = flag.first().is_some_and(|s| {
                    matches!(s.to_ascii_lowercase().as_str(), "withname" | "true" | "1")
                });
                Ok(list(Self::sweep_params(&self.files[*id]).into_iter().map(
                    |(name, v)| {
                        if names {
                            format!("{name}={v}")
                        } else {
                            v.to_string()
                        }
                    },
                )))
            }
            ["sx_find_trace_in_file", f, name, cond] => self.trace_by_condition(f, name, cond),
            ["sx_extract_trace", src, "-trace", i] => {
                let key = self.resolve_waves(src)?.remove(0);
                Ok(i.parse::<usize>()
                    .ok()
                    .and_then(|i| self.trace_ids(&key).ok()?.get(i).cloned())
                    .unwrap_or(NULL.into()))
            }
            ["sx_extract_trace", src, cond] => {
                let key = self.resolve_waves(src)?.remove(0);
                let w = self.wave(&key)?;
                self.trace_by_condition(&w.file, &w.name, cond)
            }
            ["sx_next_trace", key] => {
                if !self.waves.contains_key(*key) {
                    return Ok(String::new());
                }
                let ids = self.trace_ids(key)?;
                Ok(ids
                    .iter()
                    .position(|k| k == key)
                    .and_then(|i| ids.get(i + 1))
                    .cloned()
                    .unwrap_or_default())
            }
            _ => Err("invalid source command or options".into()),
        }
    }
}
