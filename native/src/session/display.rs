use serde::{Deserialize, Serialize};
use std::borrow::Cow;

/// Coordinate transform shared by hit testing, rendering, panning, and the tick labels.
#[derive(Clone, Copy)]
pub struct Axis {
    range: [f64; 2],
    mapped: [f64; 2],
    logarithmic: bool,
}
impl Axis {
    pub fn new(range: [f64; 2], logarithmic: bool) -> Self {
        let logarithmic = logarithmic && range[0] > 0.;
        let mapped = if logarithmic {
            range.map(f64::ln)
        } else {
            range
        };
        Self {
            range,
            mapped,
            logarithmic,
        }
    }
    pub fn fraction(self, t: f64) -> f64 {
        let x = if self.logarithmic {
            if t <= 0. {
                return f64::NEG_INFINITY;
            }
            t.ln()
        } else {
            t
        };
        (x - self.mapped[0]) / (self.mapped[1] - self.mapped[0])
    }
    pub fn ticks(self, count: usize) -> Vec<f64> {
        let [lo, hi] = self.range;
        let target = count.max(2);
        if self.logarithmic && hi.log10() - lo.log10() >= 0.9 {
            let first = lo.log10().floor() as i32;
            let last = hi.log10().ceil() as i32;
            let decades = (last - first).max(1) as usize;
            let stride = decades.div_ceil(target);
            let factors: &[f64] = if decades * 3 <= target {
                &[1., 2., 5.]
            } else {
                &[1.]
            };
            let mut ticks = vec![];
            for exponent in (first..=last).step_by(stride) {
                for &k in factors {
                    let t = k * 10f64.powi(exponent);
                    if t >= lo && t <= hi {
                        ticks.push(t);
                    }
                }
            }
            if !ticks.is_empty() {
                return ticks;
            }
        }
        let approx = (hi - lo) / target as f64;
        let decade = 10f64.powf(approx.log10().floor());
        if !decade.is_finite() || decade <= 0. {
            return vec![lo, hi];
        }
        let ratio = approx / decade;
        let step = decade
            * (if ratio < 1.5 {
                1.
            } else if ratio < 3. {
                2.
            } else if ratio < 7. {
                5.
            } else {
                10.
            });
        let first = (lo / step).ceil();
        let mut ticks = Vec::new();
        for i in 0..=target * 3 {
            let x = (first + i as f64) * step;
            if x > hi {
                break;
            }
            if x >= lo && ticks.last() != Some(&x) {
                ticks.push(x);
            }
        }
        if ticks.is_empty() {
            vec![lo, hi]
        } else {
            ticks
        }
    }
    pub fn at(self, fraction: f64) -> f64 {
        if fraction == 0. {
            return self.range[0];
        }
        if fraction == 1. {
            return self.range[1];
        }
        let x = self.mapped[0] + fraction * (self.mapped[1] - self.mapped[0]);
        if self.logarithmic {
            x.exp()
        } else {
            x
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub enum Radix {
    #[default]
    Binary,
    Octal,
    Hex,
    Unsigned,
    Signed,
}
impl Radix {
    pub fn label(self) -> &'static str {
        match self {
            Self::Binary => "二进制",
            Self::Octal => "八进制",
            Self::Hex => "十六进制",
            Self::Unsigned => "无符号十进制",
            Self::Signed => "有符号十进制",
        }
    }
    pub fn from_label(s: &str) -> Self {
        [Self::Octal, Self::Hex, Self::Unsigned, Self::Signed]
            .into_iter()
            .find(|r| r.label() == s)
            .unwrap_or(Self::Binary)
    }
    pub fn format<'a>(self, bits: &'a str) -> Cow<'a, str> {
        if self == Self::Binary
            || bits.is_empty()
            || !bits.bytes().all(|b| matches!(b, b'0' | b'1'))
        {
            return Cow::Borrowed(bits);
        }
        if let mode @ (Self::Octal | Self::Hex) = self {
            let (size, prefix) = if mode == Self::Octal {
                (3, "0o")
            } else {
                (4, "0x")
            };
            let digits: Vec<_> = bits
                .as_bytes()
                .rchunks(size)
                .map(|chunk| {
                    let value = chunk.iter().fold(0, |n, b| n * 2 + u32::from(*b == b'1'));
                    char::from_digit(value, 16).unwrap()
                })
                .collect();
            let mut text = String::from(prefix);
            text.extend(digits.into_iter().rev().skip_while(|d| *d == '0'));
            if text.len() == 2 {
                text.push('0');
            }
            return Cow::Owned(text);
        }
        // Base-10 limbs also support buses larger than the machine's integer width.
        let negative = self == Self::Signed && bits.starts_with('1');
        let mut limbs = vec![0u32];
        let mut accumulate = |multiplier: u32, mut carry: u32| {
            for n in &mut limbs {
                let value = *n * multiplier + carry;
                *n = value % 1_000_000_000;
                carry = value / 1_000_000_000;
            }
            if carry != 0 {
                limbs.push(carry);
            }
        };
        for b in bits.bytes() {
            accumulate(2, u32::from((b == b'1') != negative));
        }
        if negative {
            accumulate(1, 1);
        }
        let mut text = if negative {
            String::from("-")
        } else {
            String::new()
        };
        text.push_str(&limbs.pop().unwrap().to_string());
        for n in limbs.iter().rev() {
            use std::fmt::Write;
            write!(text, "{n:09}").unwrap();
        }
        Cow::Owned(text)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn axes_and_logic_codes() {
        let a = Axis::new([1., 1000.], true);
        assert!((a.at(1. / 3.) - 10.).abs() < 1e-12);
        assert!((a.fraction(100.) - 2. / 3.).abs() < 1e-12);
        assert_eq!(Radix::Signed.format("10000000"), "-128");
        assert_eq!(Radix::Hex.format("0000111100"), "0x3c");
        assert_eq!(Radix::Octal.format("0000"), "0o0");
        assert_eq!(
            Radix::Unsigned.format(&format!("1{}", "0".repeat(128))),
            "340282366920938463463374607431768211456"
        );
        assert_eq!(Radix::Hex.format("10xz"), "10xz");
    }
}
