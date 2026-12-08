use super::*;
pub(super) struct Draft {
    pub(super) plot: usize,
    signal: usize,
    edit: crate::pwl::Editor,
}
impl Viewer {
    pub(super) fn pwl_event(&mut self, args: &[String], out: &mut String) -> Result<bool, String> {
        let arg = |n: usize| args.get(n).map(String::as_str).ok_or("缺少参数");
        let num = |n| arg(n)?.parse::<f64>().map_err(|_| "请输入数值");
        let index = |n| arg(n)?.parse::<usize>().map_err(|_| "无效的行号");
        let action = arg(1)?;
        if action == "open" {
            let p = &self.plots[self.active];
            let signal = index(2)?;
            self.pwl = Some(Draft {
                plot: self.active,
                signal,
                edit: crate::pwl::Editor::new(p.data.signals.get(signal).ok_or("未选择信号")?)?,
            });
            writeln!(
                out,
                "pwleditor {}",
                text(&self.pwl.as_ref().unwrap().edit.stimulus.name)
            )
            .unwrap();
        }
        let draft = self.pwl.as_mut().ok_or("请重新打开 PWL 编辑器")?;
        let e = &mut draft.edit;
        let mut start = 0;
        match action {
            "open" => {}
            "pick" => {
                let idx = index(2)?;
                if idx >= e.stimulus.points.len() {
                    return Err("无效的样点".into());
                }
                e.selected = Some(idx);
            }
            "nearest" => {
                let x = num(2)?;
                let y = num(3)?;
                let [[a, b], [lo, hi]] = e.limits();
                let dist = |p: [f64; 2]| {
                    (((p[0] - a) / (b - a) - x) * 3.).powi(2)
                        + ((p[1] - lo) / (hi - lo) - y).powi(2)
                };
                e.selected = e
                    .stimulus
                    .points
                    .iter()
                    .enumerate()
                    .min_by(|(_, p), (_, q)| dist(**p).total_cmp(&dist(**q)))
                    .map(|(i, _)| i);
            }
            "drag" => {
                let [[a, b], [lo, hi]] = e.limits();
                e.change(
                    true,
                    Some([a + num(2)? * (b - a), lo + num(3)? * (hi - lo)]),
                )?;
            }
            "page" => start = index(2)?,
            "insert" | "change" => e.change(action == "change", Some([num(2)?, num(3)?]))?,
            "delete" => e.change(true, None)?,
            "undo" => e.undo(),
            "apply" | "write" => {
                e.stimulus.name = arg(2)?.trim().into();
                let (plot, signal) = (draft.plot, draft.signal);
                let data = e.stimulus.dataset(&self.plots[plot].data.unit)?;
                if action == "write" {
                    let path = Path::new(arg(3)?);
                    session::check_destination(
                        path,
                        self.plots.iter().filter_map(|p| p.path.as_deref()),
                    )?;
                    io::write_traces(path, &data, &[0], "pwl")?;
                    writeln!(
                        out,
                        "set ::pwlmsg {}",
                        text(&format!("已保存 {}", path.display()))
                    )
                    .unwrap();
                    return Ok(false);
                }
                let op = Transform::Pwl(e.stimulus.clone());
                self.add_derived(plot, signal, op)?;
                self.pwl = None;
                self.lists(out);
                writeln!(out, "catch {{destroy .pwl}}").unwrap();
                return Ok(true);
            }
            _ => return Err("未知 PWL 操作".into()),
        }
        let points = &e.stimulus.points;
        if action != "page" {
            start = e.selected.unwrap_or(0) / 100 * 100;
        }
        start = start.min(points.len().saturating_sub(1));
        let stop = (start + 100).min(points.len());
        let rows = points[start..stop]
            .iter()
            .enumerate()
            .map(|(i, p)| format!("[list {} {} {}]", start + i, p[0], p[1]))
            .collect::<Vec<_>>()
            .join(" ");
        let [[a, b], [lo, hi]] = e.limits();
        let mut coords = String::new();
        for p in e.preview(500) {
            write!(
                coords,
                "{:.2} {:.2} ",
                10. + (p[0] - a) / (b - a) * 500.,
                170. - (p[1] - lo) / (hi - lo) * 160.
            )
            .unwrap();
        }
        let selected = e.selected.and_then(|i| points.get(i).map(|p| (i, p)));
        let chosen = selected
            .map(|(i, p)| format!("{i} {} {}", p[0], p[1]))
            .unwrap_or_default();
        writeln!(
            out,
            "pwlrefresh {start} {stop} {} [list {rows}] {{{coords}}} {{{chosen}}}",
            points.len()
        )
        .unwrap();
        Ok(false)
    }
}
