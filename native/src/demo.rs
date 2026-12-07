use crate::io::{Dataset, Signal, Values};
use std::sync::Arc;

pub fn dataset() -> Dataset {
    let x: Arc<[f64]> = (0..=2048)
        .map(|i| i as f64 * 25e-12)
        .collect::<Vec<_>>()
        .into();
    let mut y = 0.;
    let mut output = Vec::with_capacity(x.len());
    let mut input = Vec::with_capacity(x.len());
    for &t in x.iter() {
        let src = if (t / 4e-9).floor() as u64 % 2 == 0 {
            0.
        } else {
            1.8
        };
        y += (src - y) * 0.03;
        input.push(src);
        output.push(y);
    }
    let times: Arc<[f64]> = (0..=12).map(|i| i as f64 * 4e-9).collect::<Vec<_>>().into();
    let clk: Vec<String> = (0..=12).map(|i| (i % 2).to_string()).collect();
    Dataset {
        name: "RC 瞬态示例".into(),
        unit: "s".into(),
        signals: vec![
            Signal {
                name: "v(in)".into(),
                x: x.clone(),
                y: Values::Analog(input),
            },
            Signal {
                name: "v(out)".into(),
                x,
                y: Values::Analog(output),
            },
            Signal {
                name: "top.clock".into(),
                x: times,
                y: Values::Logic(clk.into()),
            },
        ],
    }
}
