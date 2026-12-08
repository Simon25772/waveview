//! Raster and print formats use the exact same paths and labels as SVG export.
use crate::session;
use image::{DynamicImage, ImageFormat, RgbImage};
use resvg::{tiny_skia, usvg};
use std::{
    io::{self, Write},
    path::Path,
    sync::{Arc, OnceLock},
};

fn write_postscript(mut out: impl Write, image: &RgbImage) -> io::Result<()> {
    let (w, h) = image.dimensions();
    writeln!(
        out,
        "%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 {w} {h}\n%%EndComments"
    )?;
    writeln!(out, "gsave {w} {h} scale\n/picstr {} string def", w * 3)?;
    writeln!(out,"{w} {h} 8 [{w} 0 0 -{h} 0 {h}] {{currentfile picstr readhexstring pop}} false 3 colorimage")?;
    const HEX: &[u8] = b"0123456789abcdef";
    let mut line = [b'\n'; 73];
    for chunk in image.as_raw().chunks(36) {
        for (i, &v) in chunk.iter().enumerate() {
            line[i * 2] = HEX[(v >> 4) as usize];
            line[i * 2 + 1] = HEX[(v & 15) as usize];
        }
        let n = chunk.len() * 2;
        line[n] = b'\n';
        out.write_all(&line[..=n])?;
    }
    writeln!(out, "grestore showpage\n%%EOF")
}

pub(super) fn write(path: &Path, svg: &str) -> Result<(), String> {
    let ext = path
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("svg")
        .to_ascii_lowercase();
    write_svg_image(path, svg, &ext)
}

fn select_sans_serif(db: &mut usvg::fontdb::Database) {
    use usvg::fontdb::{Family, Query};
    // Fontconfig can nominate a family which is not installed. usvg drops the
    // entire text node when it cannot resolve its initial font.
    let families = [
        Family::SansSerif,
        Family::Name("DejaVu Sans"),
        Family::Name("Liberation Sans"),
        Family::Name("Noto Sans"),
        Family::Name("FreeSans"),
        Family::Name("Arial"),
    ];
    let face = db
        .query(&Query {
            families: &families,
            ..Default::default()
        })
        .and_then(|id| db.face(id))
        .or_else(|| db.faces().find(|face| !face.monospaced))
        .or_else(|| db.faces().next());
    if let Some((name, _)) = face.and_then(|face| face.families.first()) {
        db.set_sans_serif_family(name.clone());
    }
}

pub(crate) fn write_svg_image(path: &Path, svg: &str, ext: &str) -> Result<(), String> {
    if ext == "svg" {
        return session::atomic_write(path, |out| out.write_all(svg.as_bytes()));
    }
    if !matches!(ext, "pdf" | "png" | "jpg" | "jpeg" | "bmp" | "ps" | "eps") {
        return Err(format!("不支持的绘图输出格式 {ext}"));
    }
    static FONTS: OnceLock<Arc<usvg::fontdb::Database>> = OnceLock::new();
    let db = FONTS.get_or_init(|| {
        let mut db = usvg::fontdb::Database::new();
        db.load_system_fonts();
        select_sans_serif(&mut db);
        Arc::new(db)
    });
    if db.is_empty() && svg.contains("<text") {
        return Err(
            "No system fonts available to render plot labels. Install a font such as DejaVu Sans."
                .into(),
        );
    }
    let options = usvg::Options {
        fontdb: db.clone(),
        font_family: db.family_name(&usvg::fontdb::Family::SansSerif).to_owned(),
        ..Default::default()
    };
    let tree = usvg::Tree::from_data(svg.as_bytes(), &options).map_err(|e| e.to_string())?;
    if ext == "pdf" {
        let pdf = svg2pdf::to_pdf(&tree, Default::default(), Default::default())
            .map_err(|e| e.to_string())?;
        return session::atomic_write(path, |out| out.write_all(&pdf));
    }
    let size = tree.size().to_int_size();
    let w = size.width();
    let h = size.height();
    if u64::from(w) * u64::from(h) > 48_000_000 {
        return Err("位图过大，请减少显示的信号或使用矢量格式".into());
    }
    let mut pixmap = tiny_skia::Pixmap::new(w, h).ok_or("无法分配图像")?;
    pixmap.fill(tiny_skia::Color::WHITE);
    resvg::render(
        &tree,
        tiny_skia::Transform::identity(),
        &mut pixmap.as_mut(),
    );
    let rgb: Vec<u8> = pixmap
        .pixels()
        .iter()
        .flat_map(|p| [p.red(), p.green(), p.blue()])
        .collect();
    let image = RgbImage::from_raw(w, h, rgb).ok_or("无效的像素缓冲区")?;
    if ext == "ps" || ext == "eps" {
        return session::atomic_write(path, |out| write_postscript(out, &image));
    }
    let format = match ext {
        "png" => ImageFormat::Png,
        "jpg" | "jpeg" => ImageFormat::Jpeg,
        _ => ImageFormat::Bmp,
    };
    session::atomic_write(path, |out| {
        DynamicImage::ImageRgb8(image)
            .write_to(out, format)
            .map_err(io::Error::other)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unavailable_generic_font_resolves_to_an_installed_face() {
        use usvg::fontdb::{Database, Family, Query};
        let mut db = Database::new();
        db.load_system_fonts();
        db.set_sans_serif_family("Unavailable report typeface");
        let query = Query {
            families: &[Family::SansSerif],
            ..Default::default()
        };
        assert!(db.query(&query).is_none());
        select_sans_serif(&mut db);
        assert!(
            db.query(&query).is_some(),
            "no installed font for report text"
        );
    }

    #[test]
    fn exported_plot_formats_are_readable() {
        let temp = tempfile::tempdir().unwrap();
        let src = r##"<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40"><rect width="80" height="40" fill="#278000"/><path d="M0,10L80,20" stroke="white"/></svg>"##;
        for ext in ["png", "jpg", "bmp", "pdf", "ps"] {
            let path = temp.path().join(format!("plot.{ext}"));
            write(&path, src).unwrap();
            let bytes = std::fs::read(&path).unwrap();
            match ext {
                "pdf" => assert!(bytes.starts_with(b"%PDF-")),
                "ps" => assert!(bytes.starts_with(b"%!PS-")),
                _ => {
                    let bitmap = image::load_from_memory(&bytes).unwrap();
                    assert_eq!((bitmap.width(), bitmap.height()), (80, 40));
                    assert!(bitmap.to_rgb8().get_pixel(2, 2)[1] > 100);
                }
            }
        }
    }
}
