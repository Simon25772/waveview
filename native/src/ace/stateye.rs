use super::{formula, number, Answer, State};
use crate::analysis::eye::stateye::{Matrix, Row};

impl State {
    pub(super) fn statistical_eye(&self, wave: &str) -> Result<Matrix<'_>, String> {
        let w = self.wave(wave)?;
        if !w
            .name
            .to_ascii_lowercase()
            .strip_prefix("stateye-")
            .is_some_and(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()))
        {
            return Err("expected a stateye-N probability wave".into());
        }
        let mut rows = Vec::new();
        for f in self.sweep_members(&w.file) {
            let file = &self.files[f];
            let Some((_, voltage)) = Self::sweep_params(file)
                .into_iter()
                .find(|(k, _)| k.eq_ignore_ascii_case("Y"))
            else {
                continue;
            };
            let Some(row) = file
                .waves
                .iter()
                .map(|id| &self.waves[id])
                .find(|s| s.name.eq_ignore_ascii_case(&w.name))
            else {
                continue;
            };
            rows.push(Row {
                voltage,
                time: row.x(),
                density: row
                    .analog()
                    .ok_or("statistical eye requires an analog density")?,
            });
        }
        Matrix::new(rows)
    }
    pub(super) fn measure_statistical_eye(&self, wave: &str, opts: &[&str]) -> Answer {
        let mut kind = None;
        let mut sub = None;
        for word in opts {
            let (key, value) = word.split_once('=').ok_or("expected key=value")?;
            match key {
                "type" => kind = Some(value),
                "subtype" => sub = Some(value),
                "vref" | "vac" => {
                    number(value)?;
                }
                "zero" if number(value)? == 0.0 => (),
                _ => return Err(format!("unsupported statistical-eye option {word}")),
            }
        }
        if !kind.is_some_and(|s| s.eq_ignore_ascii_case("ddr4"))
            || !sub.is_some_and(|s| s.eq_ignore_ascii_case("VIHL_AC"))
        {
            return Err("expected type=ddr4 subtype=VIHL_AC".into());
        }
        let g = self.statistical_eye(wave)?.opening(0.)?;
        Ok(format!(
            "Aperture=0@Vcent=0 VIHL_AC={}",
            formula::general(g.high - g.low, 6)
        ))
    }
}
