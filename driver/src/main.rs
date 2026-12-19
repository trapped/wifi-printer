//! CUPS Raster -> Samsung SPL3 (monochrome QPDL v3).
mod codec;
mod options;
use std::{
    env,
    ffi::c_void,
    fs::File,
    io::{self, Write},
    os::fd::AsRawFd,
};

extern "C" {
    fn cupsRasterOpen(fd: i32, mode: i32) -> *mut c_void;
    fn cupsRasterReadPixels(stream: *mut c_void, buf: *mut u8, len: u32) -> u32;
    fn cupsRasterClose(stream: *mut c_void);
    fn next_page(stream: *mut c_void, fields: *mut u32) -> i32;
}
struct Raster(*mut c_void);
impl Drop for Raster {
    fn drop(&mut self) {
        unsafe { cupsRasterClose(self.0) }
    }
}

const MEDIA: [&str; 14] = [
    "OFF", "NORMAL", "THICK", "THIN", "BOND", "COLOR", "CARD", "LABEL", "OFF", "ENV", "USED",
    "COTTON", "RECYCLED", "ARCHIVE",
];
const UEL: &[u8] = b"\x1b%-12345X";
const SCREEN: [[u8; 8]; 8] = [
    [0, 48, 12, 60, 3, 51, 15, 63],
    [32, 16, 44, 28, 35, 19, 47, 31],
    [8, 56, 4, 52, 11, 59, 7, 55],
    [40, 24, 36, 20, 43, 27, 39, 23],
    [2, 50, 14, 62, 1, 49, 13, 61],
    [34, 18, 46, 30, 33, 17, 45, 29],
    [10, 58, 6, 54, 9, 57, 5, 53],
    [42, 26, 38, 22, 41, 25, 37, 21],
];

fn invalid(msg: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, msg)
}
struct Page {
    header: [u8; 17],
    stride: usize,
    width: usize,
    height: usize,
    black: bool,
    media: &'static str,
}

impl Page {
    fn parse(f: [u32; 9]) -> io::Result<Self> {
        let [w, h, dpi, width, height, k, copies, tray, kind] = f;
        if !matches!(dpi, 600 | 1200) || copies > 999 || tray > 2 {
            return Err(invalid("unsupported resolution, copies or feed source"));
        }
        if !(216..=612).contains(&w) || !(360..=1008).contains(&h) {
            return Err(invalid("paper outside the M2026 feed limits"));
        }
        let stock = include_str!("../paper.csv")
            .lines()
            .skip(1)
            .find_map(|line| {
                let v: Vec<u32> = line
                    .split(',')
                    .skip(1)
                    .map(|s| s.parse().unwrap())
                    .collect();
                (v[0] == w && v[1] == h).then_some((v[2], v[if dpi == 600 { 3 } else { 4 }]))
            });
        let (paper_id, stride) = stock.unwrap_or_else(|| {
            // Custom QPDL size. Round in half-resolution units, remove the
            // engine's two 1/6-inch margins, then pad to a 256-pixel band.
            let printable = (w * dpi + 72) / 144 - dpi / 6;
            (0x15, printable.div_ceil(128) * 32)
        });
        if width == 0 || width > stride * 8 || height == 0 || height > h * dpi / 72 + 1 {
            return Err(invalid("invalid raster dimensions for paper"));
        }
        let mut header = [0u8; 17];
        header[1] = (dpi / 100) as u8;
        header[2..4].copy_from_slice(&(copies.max(1) as u16).to_be_bytes());
        header[4] = paper_id as u8;
        // The printer's page dimensions use 300 units/in at 600 dpi and 150 at 1200.
        // Round in 300-unit space before scaling. This matters for envelopes.
        let dimension = |points: u32| {
            let base = (points * 300 + 36) / 72;
            let units = if dpi == 600 { base } else { base.div_ceil(2) };
            (units as u16).to_be_bytes()
        };
        header[5..7].copy_from_slice(&dimension(w));
        header[7..9].copy_from_slice(&dimension(h));
        header[9] = tray.max(1) as u8;
        header[14..].copy_from_slice(&[3, 1, (dpi / 100) as u8]);
        Ok(Self {
            header,
            stride: stride as usize,
            width: width as usize,
            height: height as usize,
            black: k != 0,
            media: MEDIA
                .get(kind as usize)
                .ok_or_else(|| invalid("unknown stock"))?,
        })
    }
}

// Transfer function is computed once per job. A distributed
// threshold converts grayscale to the one-bit wire raster.
struct Settings {
    lut: [u8; 256],
    skip: bool,
    solid: bool,
    photo: bool,
    sharpen: i16,
    engine: Vec<(&'static str, &'static str)>,
}
impl Settings {
    fn new(options: &str) -> Self {
        let options = options::Options::parse(options);
        let get = |name: &str| options.get(name);
        let enabled = |key| matches!(get(key).to_ascii_lowercase().as_str(), "true" | "on" | "1");
        let number = |key| get(key).parse::<i32>().unwrap_or(0).clamp(-50, 50);
        let density = number("Density");
        let contrast = number("Contrast");
        let brightness = number("Brightness") * 255 / 100;
        // Only fixed wire tokens can enter the PJL stream. Never emit DEFAULT
        // or interpolate the job name, user name or arbitrary CUPS options.
        let mut engine = Vec::new();
        for (option, command) in [("JamRecovery", "JAMRECOVERY"), ("EconoMode", "ECONOMODE")] {
            match get(option).to_ascii_lowercase().as_str() {
                "true" | "on" | "1" => engine.push((command, "ON")),
                "false" | "off" | "0" => engine.push((command, "OFF")),
                _ => (),
            }
        }
        if let Some(level) = ["1", "2", "3", "4", "5"]
            .into_iter()
            .find(|&v| v == get("TonerDensity"))
        {
            engine.push(("DENSITY", level));
        }
        let eco = enabled("TonerSave")
            || get("print-quality") == "3"
            || get("cupsPrintQuality") == "Draft";
        let lut = std::array::from_fn(|i| {
            if i == 0 {
                return 0;
            }
            let ink = (((i as i32 - 128) * (100 + contrast) / 100 + 128 - brightness)
                * (100 + density)
                / 100)
                .clamp(0, 255);
            (if eco { ink * 3 / 4 } else { ink }) as u8
        });
        Self {
            lut,
            engine,
            skip: enabled("SkipBlankPages"),
            solid: get("Halftone") == "Threshold",
            photo: get("Halftone") == "Photo",
            sharpen: match get("EdgeEnhance") {
                "Normal" => 1,
                "Maximum" => 2,
                _ => 0,
            },
        }
    }
}

// Keep the previous and next rows for the four-neighbour sharpening kernel.
// The two error buffers belong to the page and span band boundaries.
struct Lines {
    prev: Vec<u8>,
    curr: Vec<u8>,
    next: Vec<u8>,
    error: Vec<i16>,
    below: Vec<i16>,
}

impl Lines {
    fn new(width: usize) -> Self {
        Self {
            prev: vec![0; width],
            curr: vec![0; width],
            next: vec![0; width],
            error: vec![0; width + 2],
            below: vec![0; width + 2],
        }
    }
    fn advance(&mut self, r: &Raster, read: bool, black: bool) -> io::Result<()> {
        std::mem::swap(&mut self.prev, &mut self.curr);
        std::mem::swap(&mut self.curr, &mut self.next);
        if read {
            let n = self.next.len() as u32;
            // Width has already been checked against the selected paper.
            if unsafe { cupsRasterReadPixels(r.0, self.next.as_mut_ptr(), n) } != n {
                return Err(invalid("truncated scanline"));
            }
            if !black {
                for p in &mut self.next {
                    *p = !*p;
                }
            }
        } else {
            self.next.fill(0);
        }
        Ok(())
    }

    fn ink(&self, x: usize, strength: i16) -> u8 {
        let v = self.curr[x];
        if strength == 0 || v == 0 || v == 255 {
            return v;
        }
        let left = self.curr[x.saturating_sub(1)];
        let right = self.curr.get(x + 1).copied().unwrap_or(v);
        let high =
            4 * v as i16 - left as i16 - right as i16 - self.prev[x] as i16 - self.next[x] as i16;
        (v as i16 + strength * high / 8).clamp(0, 255) as u8
    }

    fn render(&mut self, settings: &Settings, band: &mut [u8], y: usize) {
        for x in 0..self.curr.len() {
            let ink = settings.lut[self.ink(x, settings.sharpen) as usize];
            let dot = if settings.photo {
                // Floyd-Steinberg error diffusion in sixteenths of a gray level.
                let value = ink as i16 + self.error[x + 1] / 16;
                let dark = value >= 128;
                let error = value - if dark { 255 } else { 0 };
                self.error[x + 2] += 7 * error;
                self.below[x] += 3 * error;
                self.below[x + 1] += 5 * error;
                self.below[x + 2] += error;
                dark
            } else if settings.solid {
                ink > 127
            } else {
                ink > SCREEN[y % 8][x % 8] * 4 + 2
            };
            // Each column holds 128 bytes. Zero bits are black, MSB first.
            if dot {
                band[x / 8 * 128 + y] &= !(128 >> (x % 8));
            }
        }
        if settings.photo {
            std::mem::swap(&mut self.error, &mut self.below);
            self.below.fill(0);
        }
    }
}

fn job(r: &Raster, settings: Settings, mut out: impl Write) -> io::Result<()> {
    let mut pages = 0;
    let mut emitted = 0;
    loop {
        let mut fields = [0; 9];
        // next_page writes exactly nine uint32_t values on success.
        match unsafe { next_page(r.0, fields.as_mut_ptr()) } {
            0 => break,
            1 => (),
            _ => return Err(invalid("expected simplex 8-bit grayscale CUPS raster")),
        }
        let page = Page::parse(fields)?;
        pages += 1;
        let mut lines = Lines::new(page.width);
        lines.advance(r, true, page.black)?;
        let mut band = vec![255; page.stride * 128];
        let mut started = false;
        for top in (0..page.height).step_by(128) {
            band.fill(255);
            for y in 0..128.min(page.height - top) {
                lines.advance(r, top + y + 1 < page.height, page.black)?;
                lines.render(&settings, &mut band, y);
            }
            let blank = band.iter().all(|&b| b == 255);
            if settings.skip && blank {
                continue;
            }
            if !started {
                if emitted == 0 {
                    out.write_all(UEL)?;
                    for (name, value) in &settings.engine {
                        write!(out, "@PJL SET {name}={value}\r\n")?;
                    }
                    write!(
                        out,
                        concat!(
                            "@PJL SET XIGNOREFF=OFF\r\n",
                            "@PJL SET RESOLUTION = 600\r\n",
                            "@PJL SET BITSPERPIXEL = 1\r\n",
                            "@PJL SET PAPERTYPE = {}\r\n",
                            "@PJL SET DUPLEX = OFF\r\n",
                            "@PJL ENTER LANGUAGE=QPDL\r\n"
                        ),
                        page.media
                    )?;
                }
                emitted += 1;
                eprintln!(
                    "PAGE: {} {}",
                    emitted,
                    u16::from_be_bytes([page.header[2], page.header[3]])
                );
                out.write_all(&page.header)?;
                started = true;
            }
            if blank {
                continue;
            }
            let payload = codec::encode(&band);
            let sum: u32 = payload.iter().map(|&b| u32::from(b)).sum();
            out.write_all(&[12, (top / 128) as u8])?;
            out.write_all(&((page.stride * 8) as u16).to_be_bytes())?;
            out.write_all(&[0, 128, 17])?;
            out.write_all(&((payload.len() + 4) as u32).to_be_bytes())?;
            out.write_all(&payload)?;
            out.write_all(&sum.to_be_bytes())?;
        }
        if started {
            out.write_all(&[1, page.header[2], page.header[3]])?;
        }
    }
    if pages == 0 {
        return Err(invalid("empty or malformed raster"));
    }
    if emitted > 0 {
        out.write_all(b"\t")?;
        out.write_all(UEL)?;
    }
    out.flush()
}
fn run() -> io::Result<()> {
    let args: Vec<_> = env::args_os().collect();
    if !(6..=7).contains(&args.len()) {
        return Err(invalid(
            "usage: rastertom2026 id user title copies options [file]",
        ));
    }
    let file = args.get(6).map(File::open).transpose()?;
    // The fd remains owned by file/stdin for the lifetime of the reader.
    let stream = unsafe { cupsRasterOpen(file.as_ref().map_or(0, AsRawFd::as_raw_fd), 0) };
    if stream.is_null() {
        return Err(invalid("cannot open CUPS raster"));
    }
    job(
        &Raster(stream),
        Settings::new(&args[5].to_string_lossy()),
        io::BufWriter::new(io::stdout().lock()),
    )
}
fn main() {
    if let Err(e) = run() {
        eprintln!("ERROR: {e}");
        std::process::exit(1)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn photo_preserves_midtones_and_resets_per_page() {
        let s = Settings::new("Halftone=Photo");
        let mut lines = Lines::new(256);
        lines.curr.fill(128);
        let mut band = vec![255u8; 32 * 128];
        for y in 0..128 {
            lines.render(&s, &mut band, y);
        }
        let count: u32 = band.iter().map(|b| b.count_zeros()).sum();
        assert!((16000..16800).contains(&count));
        assert_eq!(Lines::new(1).error, vec![0; 3]);
    }
    #[test]
    fn sharpens_edges_without_filling_white() {
        let mut lines = Lines::new(3);
        lines.curr = [0, 128, 255].to_vec();
        assert_eq!(lines.ink(1, 0), 128);
        assert!(lines.ink(1, 2) > lines.ink(1, 1));
        assert_eq!(lines.ink(0, 2), 0);
        assert_eq!(lines.ink(2, 2), 255);
    }
    #[test]
    fn dimensions_are_bounded_before_allocating() {
        for index in 0..5 {
            let mut fields = [595, 842, 600, 4750, 6808, 1, 1, 1, 0];
            fields[index] = u32::MAX;
            assert!(Page::parse(fields).is_err());
        }
    }
}
