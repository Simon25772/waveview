use super::{text, Plot};
use std::fmt::Write;

impl Plot {
    pub(super) fn browser_members(&self, out: &mut String) {
        write!(out, "browsermembers {} {{", self.scope).unwrap();
        for id in &self.hierarchy.scopes[self.scope].signals {
            write!(out, " {id}").unwrap();
        }
        out.push_str("}\n");
    }

    pub(super) fn browser_tree(&self, out: &mut String) {
        out.push_str("browsertree [list");
        for scope in &self.hierarchy.scopes {
            write!(
                out,
                " [list {} {} {}]",
                scope.parent,
                scope.end,
                text(&scope.label)
            )
            .unwrap();
        }
        out.push_str("]\n");
        self.browser_members(out);
    }
}
