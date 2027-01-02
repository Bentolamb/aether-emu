// SPDX-License-Identifier: Apache-2.0
// Makes the Aether Lite system image from the LineageOS image of wasmdroid's release.
//
// No Linux, root or compiler: the release image is put back in its real order, then a few files are
// replaced by appending their new bytes and pointing the file's inode at them (an uncompressed EROFS
// file), so owners, modes and SELinux labels stay as they are. The inode numbers below belong to that
// one image, which is why its SHA-256 is checked first.
//
//   node make-os.mjs <release image> <page folder> <out.erofs>
import { createHash } from "node:crypto";
import { closeSync, fstatSync, openSync, readdirSync, readFileSync, readSync, writeFileSync, writeSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { wallpaper } from "./wallpaper.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const IMAGE_SHA256 = "01e0208bc155720ff9e49173c8d628f0bef78cb06b5598c18a61a7cec1a8aa33";
const BLOCK = 4096, SB = 1024;

/** The release file holds the image's chunks in another order; the map is in the built page. */
export function chunkMap(page) {
	const dir = path.join(page, "assets");
	for (const name of readdirSync(dir).filter((n) => /^android-.*\.js$/.test(n))) {
		const m = /remap:\{chunkSize:(\d+),served:\[([0-9,e]+)\]/.exec(readFileSync(path.join(dir, name), "utf8"));
		if (m) return { chunkSize: Number(m[1]), served: m[2].split(",").map(Number) };
	}
	throw new Error("no chunk map in the page");
}

function restoreOrder(from, to, { chunkSize, served }) {
	const src = openSync(from, "r"), out = openSync(to, "w+"), hash = createHash("sha256");
	const size = fstatSync(src).size, buf = Buffer.alloc(chunkSize);
	let at = 0;
	for (const s of served) {
		const n = readSync(src, buf, 0, Math.min(chunkSize, size - s * chunkSize), s * chunkSize);
		writeSync(out, buf, 0, n, at);
		hash.update(buf.subarray(0, n));
		at += n;
	}
	closeSync(src);
	if (at !== size || hash.digest("hex") !== IMAGE_SHA256) throw new Error("this is not the release image make-os.mjs was written for");
	return { fd: out, size };
}

const CRC = new Uint32Array(256).map((_, i) => {
	let c = i;
	for (let k = 0; k < 8; k++) c = c & 1 ? (c >>> 1) ^ 0x82f63b78 : c >>> 1;
	return c >>> 0;
});
/** EROFS's superblock checksum: CRC32C of the first block from 1024 on, the field zeroed, no final XOR. */
function superChecksum(sb) {
	const b = Buffer.from(sb);
	b.writeUInt32LE(0, 4);
	let c = 0xffffffff;
	for (const x of b) c = CRC[(c ^ x) & 255] ^ (c >>> 8);
	return c >>> 0;
}

/** The uncompressed inline data of a small file (data layout 2: whole blocks, then the tail after the inode). */
function readInline(fd, at, ino) {
	const size = ino.readUInt32LE(8), xattrs = ino.readUInt16LE(2);
	const full = Math.floor(size / BLOCK), data = Buffer.alloc(size);
	if (full) readSync(fd, data, 0, full * BLOCK, ino.readUInt32LE(16) * BLOCK);
	readSync(fd, data, full * BLOCK, size - full * BLOCK, at + 32 + (xattrs ? 12 + (xattrs - 1) * 4 : 0));
	return data;
}

export function makeOs(release, page, out, log = console.log) {
	log("Restoring the image's chunk order...");
	let { fd, size } = restoreOrder(release, out, chunkMap(page));
	const sb = Buffer.alloc(BLOCK - SB);
	readSync(fd, sb, 0, sb.length, SB);
	if (sb.readUInt32LE(0) !== 0xe0f5e1e2 || superChecksum(sb) !== sb.readUInt32LE(4)) throw new Error("unexpected EROFS superblock");
	const meta = sb.readUInt32LE(40) * BLOCK;

	const replace = (name, nid, oldSize, make) => {
		const at = meta + nid * 32, ino = Buffer.alloc(32);
		readSync(fd, ino, 0, 32, at);
		const format = ino.readUInt16LE(0), layout = (format >> 1) & 7;
		// a compact (32 byte) inode of a regular file with the expected size
		if (format & 1 || (ino.readUInt16LE(4) & 0xf000) !== 0x8000 || ino.readUInt32LE(8) !== oldSize) throw new Error(`${name}: unexpected inode`);
		const data = make(layout === 2 ? () => readInline(fd, at, ino) : null);
		const pad = Buffer.alloc(Math.ceil(data.length / BLOCK) * BLOCK);
		data.copy(pad);
		writeSync(fd, pad, 0, pad.length, size);
		ino.writeUInt16LE(format & ~0x000e, 0); // data layout 0: plain
		ino.writeUInt32LE(data.length, 8);
		ino.writeUInt32LE(size / BLOCK, 16);
		writeSync(fd, ino, 0, 32, at);
		size += pad.length;
		log(`  ${name}`);
	};

	log("Applying the Aether theme...");
	replace("/product/media/wallpaper/kw-light.png", 9728, 11062668, () => wallpaper("light"));
	replace("/product/media/wallpaper/kw-dark.png", 49617, 11062668, () => wallpaper("dark"));
	replace("/product/etc/build.prop", 45180, 4195, () => readFileSync(path.join(HERE, "files", "product.build.prop")));
	replace("/usr/lib/kw-android/provision.sh", 46336, 1280, (old) => {
		const text = old().toString("utf8"), after = "settings put global device_provisioned 1\n";
		if (!text.includes(after)) throw new Error("provision.sh has changed");
		return Buffer.from(text.replace(after, `${after}settings put global device_name "Aether Lite"\n`));
	});

	sb.writeUInt32LE(size / BLOCK, 36);
	sb.writeUInt32LE(superChecksum(sb), 4);
	writeSync(fd, sb, 0, sb.length, SB);

	const hash = createHash("sha256"), buf = Buffer.alloc(1 << 22);
	for (let at = 0, n; (n = readSync(fd, buf, 0, buf.length, at)); at += n) hash.update(buf.subarray(0, n));
	closeSync(fd);
	const info = { size, sha256: hash.digest("hex") };
	writeFileSync(`${out}.json`, JSON.stringify(info) + "\n");
	return info;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	const [release, page, out] = process.argv.slice(2);
	if (!out) {
		console.error("usage: node make-os.mjs <release image> <page folder> <out.erofs>");
		process.exit(2);
	}
	console.log(makeOs(release, page, out));
}
