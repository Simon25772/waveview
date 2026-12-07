use super::{text, Plot};
use crate::analysis::eye::stateye;
use std::fmt::Write;
pub(super) fn render(
    plots: &[Plot],
    active: usize,
    args: &[String],
    out: &mut String,
) -> Result<(), String> {
    let p = &plots[active];
    let ports = stateye::ports(&p.data);
    let first = ports
        .first()
        .ok_or("请打开含 stateye-N 的概率密度扫描文件")?;
    let name = args
        .get(1)
        .map(String::as_str)
        .filter(|s| !s.is_empty())
        .unwrap_or(first);
    let ber = args.get(2).is_some_and(|m| m == "BER");
    let threshold = args
        .get(3)
        .map_or(Ok(0.), |s| s.parse::<f64>().map_err(|_| "概率门限应为数值"))?;
    let r = stateye::raster(
        plots
            .iter()
            .filter(|q| q.path == p.path)
            .map(|x| x.data.as_ref()),
        name,
        ber,
        threshold,
        640,
        320,
    )?;
    use image::ImageEncoder;
    let mut png = Vec::new();
    image::codecs::png::PngEncoder::new(&mut png)
        .write_image(&r.rgb, r.width, r.height, image::ExtendedColorType::Rgb8)
        .map_err(|e| e.to_string())?;
    let mut hex = String::with_capacity(png.len() * 2);
    for b in png {
        let _ = write!(hex, "{b:02x}");
    }
    let info = format!(
        "VIHL_AC = {:.6} V，t = {:.6e} {}，低电平 {:.6} V，高电平 {:.6} V",
        r.opening.high - r.opening.low,
        r.opening.time,
        p.data.unit,
        r.opening.low,
        r.opening.high
    );
    let _ = writeln!(
        out,
        "stateyeimage {} {} {} {} {:.12e} {:.12e} {:.12e} {:.12e} {} {} {}",
        text(name),
        text(&ports.join(" ")),
        if ber { "BER" } else { "Density" },
        threshold,
        r.time[0],
        r.time[1],
        r.volts[0],
        r.volts[1],
        text(&p.data.unit),
        text(&info),
        hex
    );
    Ok(())
}
