// SPDX-License-Identifier: Apache-2.0
// Aether's wallpapers, drawn here: aurora ribbons and one orbit. Android takes its colour palette
// from the wallpaper, so changing these colours re-themes the whole system.
//
//   node wallpaper.mjs <folder>      writes aether-light.png and aether-dark.png to look at
import { writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { deflateSync } from "node:zlib";

const W = 1440, H = 2560;
const LOOKS = {
	dark: { top: [7, 9, 28], bottom: [24, 17, 58], ribbons: [[38, 214, 190], [112, 92, 255], [198, 88, 214]], ring: [170, 190, 255], star: 150 },
	light: { top: [236, 238, 255], bottom: [214, 205, 250], ribbons: [[120, 222, 210], [140, 128, 255], [224, 150, 232]], ring: [74, 70, 150], star: 0 },
};

const CRC = new Uint32Array(256).map((_, i) => {
	let c = i;
	for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
	return c >>> 0;
});
function chunk(type, data) {
	const out = Buffer.alloc(12 + data.length);
	out.writeUInt32BE(data.length, 0);
	out.write(type, 4, "latin1");
	data.copy(out, 8);
	let c = 0xffffffff;
	for (let i = 4; i < 8 + data.length; i++) c = CRC[(c ^ out[i]) & 255] ^ (c >>> 8);
	out.writeUInt32BE((c ^ 0xffffffff) >>> 0, 8 + data.length);
	return out;
}

export function wallpaper(name) {
	const look = LOOKS[name], raw = Buffer.alloc((W * 3 + 1) * H);
	// three ribbons: a centre line per column, a width and a strength
	const bands = look.ribbons.map((colour, i) => ({
		colour,
		width: 150 + i * 45,
		strength: name === "dark" ? 0.5 : 0.62,
		line: Float64Array.from({ length: W }, (_, x) => H * (0.5 + i * 0.13) + Math.sin((x / W) * Math.PI * (1.4 + i * 0.35) + i * 2.1) * H * 0.085 - (x / W) * H * 0.2),
	}));
	let seed = 7;
	const random = () => (seed = (seed * 48271) % 2147483647) / 2147483647;
	const cx = W * 0.64, cy = H * 0.3, radius = W * 0.27, cos = Math.cos(-0.45), sin = Math.sin(-0.45);
	let p = 0;
	for (let y = 0; y < H; y++) {
		raw[p++] = 0; // PNG filter: none
		const t = y / (H - 1);
		for (let x = 0; x < W; x++) {
			let r = look.top[0] + (look.bottom[0] - look.top[0]) * t;
			let g = look.top[1] + (look.bottom[1] - look.top[1]) * t;
			let b = look.top[2] + (look.bottom[2] - look.top[2]) * t;
			for (const band of bands) {
				const d = (y - band.line[x]) / band.width;
				if (d < -3 || d > 3) continue;
				const a = Math.exp(-d * d * (d < 0 ? 0.55 : 2.4)) * band.strength;
				r += (band.colour[0] - r) * a;
				g += (band.colour[1] - g) * a;
				b += (band.colour[2] - b) * a;
			}
			// the orbit: a thin tilted ellipse, and a dot on it
			const dx = x - cx, dy = y - cy, u = dx * cos - dy * sin, v = dx * sin + dy * cos;
			const e = Math.abs(Math.hypot(u / radius, v / (radius * 0.36)) - 1) * radius * 0.36;
			const dot = Math.hypot(u - radius * Math.cos(0.6), v - radius * 0.36 * Math.sin(0.6));
			const planet = Math.hypot(dx, dy);
			const line = Math.max(0, 1 - Math.max(0, e - 2) / 2) * 0.75;
			const solid = Math.max(Math.min(1, Math.max(0, radius * 0.24 - planet)), Math.min(1, Math.max(0, 17 - dot)));
			const a = Math.max(line, solid * 0.9);
			if (a > 0) {
				r += (look.ring[0] - r) * a;
				g += (look.ring[1] - g) * a;
				b += (look.ring[2] - b) * a;
			}
			const noise = random() - 0.5; // dithering, so the gradient has no stripes
			raw[p++] = Math.max(0, Math.min(255, r + noise + 0.5));
			raw[p++] = Math.max(0, Math.min(255, g + noise + 0.5));
			raw[p++] = Math.max(0, Math.min(255, b + noise + 0.5));
		}
	}
	if (look.star) {
		for (let i = 0; i < 420; i++) {
			const x = Math.floor(random() * W), y = Math.floor(random() * H * 0.62), s = 1 + Math.floor(random() * 3), k = random();
			for (let j = 0; j < s; j++)
				for (let i2 = 0; i2 < s; i2++) {
					const o = (y + j) * (W * 3 + 1) + 1 + Math.min(W - 1, x + i2) * 3;
					for (let c = 0; c < 3; c++) raw[o + c] += (255 - raw[o + c]) * k * (look.star / 255);
				}
		}
	}
	const head = Buffer.alloc(13);
	head.writeUInt32BE(W, 0);
	head.writeUInt32BE(H, 4);
	head[8] = 8; // bits per channel
	head[9] = 2; // RGB
	return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", head), chunk("IDAT", deflateSync(raw, { level: 6 })), chunk("IEND", Buffer.alloc(0))]);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	const dir = process.argv[2] ?? ".";
	for (const name of Object.keys(LOOKS)) writeFileSync(path.join(dir, `aether-${name}.png`), wallpaper(name));
}
