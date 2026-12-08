use super::{list, number, Answer, Graph, State, NULL};
use crate::{ace::Samples, session};
use std::path::Path;

impl Graph {
    pub(super) fn desktop_command(&mut self, s: &mut State, args: &[&str]) -> Answer {
        match args {
            ["sx_get_plot_lines", w] => {
                let sources = s.resolve_waves(w)?;
                Ok(list(
                    self.order
                        .iter()
                        .flat_map(|v| &self.views[v].panels)
                        .flat_map(|p| &self.panels[p].lines)
                        .filter(|l| sources.contains(&self.lines[*l].wave)),
                ))
            }
            ["wvs_chart_resolve_wave", w] => {
                let sources = s.resolve_waves(w)?;
                if sources.len() != 1 {
                    return Err("select one waveform".into());
                }
                Ok(sources[0].clone())
            }
            ["sx_append_spec_line", p, name, y] => {
                let level = number(y)?;
                let panel = self.panel(p)?;
                if panel.rf.is_some() || matches!(panel.kind.as_str(), "logic" | "eyediag") {
                    return Err("a reference level requires a Cartesian analog panel".into());
                }
                let [lo, mut hi] = self.limits(s, panel, 0, false);
                if !(hi > lo) {
                    hi = lo + 1.;
                }
                let unit = panel
                    .lines
                    .first()
                    .map(|line| s.waves[&self.lines[line].wave].unit.clone())
                    .unwrap_or_else(|| "s".into());
                let width = crate::analysis::scale(&unit);
                let id = s.create(name, "real", "1")?;
                let wave = s.waves.get_mut(&id).unwrap();
                wave.unit = unit;
                wave.samples = Samples::Analog(vec![lo / width, hi / width], vec![level, level]);
                wave.alias = (*name).into();
                let line = self.add_line(s, p, &id)?;
                self.lines.get_mut(&line).unwrap().color = [255; 3];
                Ok(line)
            }
            ["sx_add_cursor_pair", p, t1, t2] => {
                self.panel(p)?;
                let times = [number(t1)?, number(t2)?];
                for t in times {
                    let id = self.handle("cursor");
                    self.markers.insert(id, ((*p).into(), t));
                }
                Ok(NULL.into())
            }
            ["sx_cursor_value"] => {
                let p = &self.view(&self.active)?.focus;
                self.markers
                    .iter()
                    .filter(|(_, (k, _))| k == p)
                    .max_by_key(|(k, _)| {
                        k.rsplit('_')
                            .next()
                            .and_then(|n| n.parse::<u64>().ok())
                            .unwrap_or(0)
                    })
                    .map(|(_, (_, t))| t.to_string())
                    .ok_or("no cursor in the active panel".into())
            }
            [op @ ("sx_set_wv_testbench" | "sx_set_wv_userinfo"), v, rest @ ..]
                if rest.len() <= 1 =>
            {
                let view = self.views.get_mut(*v).ok_or("unknown waveview")?;
                let target = if *op == "sx_set_wv_testbench" {
                    &mut view.testbench
                } else {
                    &mut view.userinfo
                };
                if let Some(text) = rest.first() {
                    *target = (*text).into();
                }
                Ok(target.clone())
            }
            ["wvs_chart_write_image", path, format, svg] => {
                let path = Path::new(path);
                session::check_destination(path, s.files.values().map(|f| f.path.as_path()))?;
                crate::export::write_svg_image(path, svg, format)?;
                Ok(String::new())
            }
            _ => Err("invalid graphical command arguments".into()),
        }
    }
}
