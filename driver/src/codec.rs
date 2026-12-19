// QPDL compression 0x11. Each band is independently decodable.
// Prefer vertical runs, then repeated byte columns (128 scanlines apart).
// A fixed dictionary avoids an expensive statistics pass on the Zero.
const DISTANCES: [u16; 64] = [
    1, 128, 2, 256, 4, 512, 8, 3, 127, 129, 16, 32, 64, 384, 768, 1024, 5, 6, 7, 9, 10, 12, 14, 15,
    17, 20, 24, 28, 40, 48, 56, 96, 124, 125, 126, 130, 131, 132, 254, 255, 257, 258, 383, 385,
    511, 513, 640, 896, 1152, 1280, 1408, 1536, 1664, 1792, 1920, 2048, 2304, 2560, 3072, 3584,
    4096, 6144, 8192, 12288,
];

pub fn encode(raw: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(raw.len() + 1024);
    out.extend_from_slice(&0x09abcdefu32.to_le_bytes());
    out.extend_from_slice(&128u32.to_le_bytes());
    for d in DISTANCES {
        out.extend_from_slice(&d.to_le_bytes());
    }
    out.extend_from_slice(&raw[..128]);
    let mut pos = 128;
    let mut start = pos;
    while pos < raw.len() {
        let limit = (raw.len() - pos).min(514);
        let mut best = 2;
        let mut slot = 0;
        if limit >= 3 {
            for (i, &dist) in DISTANCES.iter().take(16).enumerate() {
                let Some(prev) = pos.checked_sub(dist as usize) else {
                    continue;
                };
                if raw[prev + best] != raw[pos + best] {
                    continue;
                }
                let mut n = 0;
                while n < limit && raw[prev + n] == raw[pos + n] {
                    n += 1;
                }
                if n > best {
                    best = n;
                    slot = i as u8;
                    if best == limit || best >= 128 {
                        break;
                    }
                }
            }
        }
        if best >= 3 {
            literals(&mut out, &raw[start..pos]);
            let len = best - 3;
            out.push(0x80 | (len & 127) as u8);
            out.push(((len >> 7) as u8) << 6 | slot);
            pos += best;
            start = pos;
        } else {
            pos += 1;
        }
    }
    literals(&mut out, &raw[start..]);
    out
}

fn literals(out: &mut Vec<u8>, bytes: &[u8]) {
    for chunk in bytes.chunks(128) {
        out.push((chunk.len() - 1) as u8);
        out.extend_from_slice(chunk);
    }
}
