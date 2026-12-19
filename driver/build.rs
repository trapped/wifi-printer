use std::{env, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=driver/raster.c");
    let obj = format!("{}/raster.o", env::var("OUT_DIR").unwrap());
    assert!(Command::new("cc")
        .args([
            "-std=c11",
            "-O2",
            "-Wall",
            "-Wextra",
            "-c",
            "driver/raster.c",
            "-o",
            &obj
        ])
        .status()
        .unwrap()
        .success());
    println!("cargo:rustc-link-arg={obj}");
    println!("cargo:rustc-link-lib=cups");
}
