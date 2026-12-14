//! Records the Paintrs version Cargo.lock resolved, for each run's benchmark.json.

fn main() {
    println!("cargo:rerun-if-changed=Cargo.lock");
    let lock = std::fs::read_to_string("Cargo.lock").unwrap_or_default();
    let mut lines = lock.lines();
    while let Some(line) = lines.next() {
        if line == "name = \"paintrs\"" {
            let version = lines
                .next()
                .and_then(|line| line.strip_prefix("version = \""))
                .and_then(|line| line.strip_suffix('"'));
            if let Some(version) = version {
                println!("cargo:rustc-env=PAINTRS_VERSION={version}");
            }
            return;
        }
    }
}
