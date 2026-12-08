//! Protect the public command names exercised by the previous desktop's acceptance suite.
use std::{collections::BTreeSet, fs, path::Path, process::Command};

#[test]
#[ignore = "requires a graphical Tk display"]
fn registered_commands_cover_the_previously_exercised_api() {
    let catalog = fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/ace_validation.tsv"),
    )
    .unwrap();
    let rows: Vec<_> = catalog
        .lines()
        .skip(1)
        .map(|line| {
            let mut fields = line.split('\t');
            (fields.next().unwrap(), fields.next().unwrap() == "1")
        })
        .collect();
    let tmp = tempfile::tempdir().unwrap();
    let script = tmp.path().join("commands.tcl");
    fs::write(&script,"update\nif {![winfo ismapped .]} {error {missing ACE window}}\nforeach name [lsort [info commands sx_*]] {puts $name}\nsx_exit\n").unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .arg("-ace_gui")
        .arg(script)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let stdout = String::from_utf8(out.stdout).unwrap();
    let current: BTreeSet<_> = stdout.lines().collect();
    let missing: Vec<_> = rows
        .iter()
        .filter_map(|(n, tested)| (*tested && !current.contains(n)).then_some(*n))
        .collect();
    assert!(
        missing.is_empty(),
        "formerly exercised ACE entries missing: {missing:?}"
    );
    println!(
        "{} of {} catalogued command names registered, including all {} previously exercised names",
        rows.iter().filter(|(n, _)| current.contains(n)).count(),
        rows.len(),
        rows.iter().filter(|(_, used)| *used).count()
    );
}
