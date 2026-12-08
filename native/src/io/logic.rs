use std::{collections::HashMap, ops::Index, sync::Arc};

/// Four-state signals use one byte per event; wide buses intern repeated words.
#[derive(Debug, Clone)]
pub struct LogicSamples(Arc<Storage>);

#[derive(Debug, Clone)]
enum Storage {
    Bits(Vec<u8>),
    Words {
        ids: Vec<usize>,
        words: Vec<Arc<str>>,
        lookup: HashMap<Arc<str>, usize>,
    },
}

const BITS: [&str; 4] = ["0", "1", "x", "z"];

impl Default for LogicSamples {
    fn default() -> Self {
        Self(Arc::new(Storage::Bits(Vec::new())))
    }
}
impl LogicSamples {
    pub fn len(&self) -> usize {
        match self.0.as_ref() {
            Storage::Bits(b) => b.len(),
            Storage::Words { ids, .. } => ids.len(),
        }
    }
    pub fn max_width(&self) -> usize {
        match self.0.as_ref() {
            Storage::Bits(_) => 1,
            Storage::Words { words, .. } => words.iter().map(|word| word.len()).max().unwrap_or(1),
        }
    }
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
    pub fn get(&self, i: usize) -> Option<&str> {
        match self.0.as_ref() {
            Storage::Bits(b) => b.get(i).map(|&v| BITS[v as usize]),
            Storage::Words { ids, words, .. } => ids.get(i).map(|&j| words[j].as_ref()),
        }
    }
    pub fn iter(&self) -> impl DoubleEndedIterator<Item = &str> + ExactSizeIterator {
        (0..self.len()).map(|i| &self[i])
    }
    pub fn push(&mut self, s: String) {
        self.push_str(&s)
    }
    pub fn push_str(&mut self, s: &str) {
        let storage = Arc::make_mut(&mut self.0);
        if let Storage::Bits(b) = storage {
            if let Some(k) = BITS.iter().position(|v| *v == s) {
                b.push(k as u8);
                return;
            }
            let words: Vec<Arc<str>> = BITS.iter().map(|v| Arc::from(*v)).collect();
            *storage = Storage::Words {
                ids: b.iter().map(|x| *x as usize).collect(),
                lookup: words
                    .iter()
                    .cloned()
                    .enumerate()
                    .map(|(i, v)| (v, i))
                    .collect(),
                words,
            };
        }
        if let Storage::Words { ids, words, lookup } = storage {
            let key = if let Some(&k) = lookup.get(s) {
                k
            } else {
                let v: Arc<str> = Arc::from(s);
                let k = words.len();
                lookup.insert(v.clone(), k);
                words.push(v);
                k
            };
            ids.push(key);
        }
    }
}
impl Index<usize> for LogicSamples {
    type Output = str;
    fn index(&self, i: usize) -> &str {
        self.get(i).expect("logic event index out of bounds")
    }
}
impl From<Vec<String>> for LogicSamples {
    fn from(v: Vec<String>) -> Self {
        let mut samples = Self::default();
        for s in v {
            samples.push(s)
        }
        samples
    }
}
