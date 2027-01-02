#!/usr/bin/env node
// SPDX-License-Identifier: Apache-2.0
// Aether Lite: LineageOS in your browser, on your own computer.
//
//   node aether-lite.mjs            the Aether-themed phone (cold boot)
//   node aether-lite.mjs --stock    the unthemed phone from a snapshot of a booted one (starts fast)
//
// It always serves 127.0.0.1:8497: the page was built for that address.
//
// The emulator, the Linux kernel and the page are wasmdroid (MIT, Aditya Salunkhe) on unkernel
// (GPL-2.0-or-later, Pooya Parsa); the system is LineageOS. None of them are stored here: the first run
// downloads pinned copies from wasmdroid's GitHub into aether-lite-data/ and checks every SHA-256.
import { createHash } from "node:crypto";
import { cpSync, createReadStream, createWriteStream, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { inflateRawSync } from "node:zlib";
import { makeOs } from "./make-os.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DATA = path.join(HERE, "aether-lite-data");
const PORT = 8497;
const COMMIT = "0be2318d78993991b0d7a10def6ccb19c8b8c352";
const RAW = `https://raw.githubusercontent.com/Aditya1404Sal/wasmdroid/${COMMIT}/`;
const RELEASE = "https://github.com/Aditya1404Sal/wasmdroid/releases/download/v0.0.1/";
const SERVER_FILES = ["LICENSE", "local/serve-local.mjs", "local/wisp.mjs", "local/public-address.mjs", "worker/worker.mjs", "worker/share-room.mjs", "worker/link-room.mjs", "worker/file-bucket.mjs"];

const PAGE = { name: "wasmdroid-page.zip", size: 15053275, sha256: "6daa8e78ab22555c44db313e0c12d55e1583e4ff0b9abcc0e6a0c3dc9d743460" };
const IMAGE = { name: "android-25b3694716302df8.erofs", size: 983195648, sha256: "25b3694716302df89192b2b07dece3faf82a100e4ef8aae6566af6a4d2309847" };
const SNAPSHOT = [
	{ name: "set-1080-4cpus-home.kwsnap.gz", key: "lineage/v6/1080/light/home.kwsnap.gz", size: 289305143, sha256: "eb1409b302f4ab9e2d26272f77e966f9b54f9d68add52155355760f7b57efd75" },
	{ name: "set-1080-4cpus-data.kwsparse.gz", key: "lineage/v6/1080/light/data.kwsparse.gz", size: 6567882, sha256: "e69b43ec7cd46cc08014bd95b0d4f56591ec884717bd6e17eaaccc54fcea2578" },
];

async function sha256(file) {
	const h = createHash("sha256");
	for await (const c of createReadStream(file)) h.update(c);
	return h.digest("hex");
}

/** A release file in DATA, downloaded once and checked before it gets its name. */
async function get(f) {
	const file = path.join(DATA, f.name);
	if (existsSync(file) && statSync(file).size === f.size) return file;
	console.log(`Downloading ${f.name} (${Math.round(f.size / 1e6)} MB)...`);
	const res = await fetch(RELEASE + f.name);
	if (!res.ok) throw new Error(`${f.name}: HTTP ${res.status}`);
	await pipeline(Readable.fromWeb(res.body), createWriteStream(`${file}.part`));
	if ((await sha256(`${file}.part`)) !== f.sha256) throw new Error(`${f.name}: wrong SHA-256, not used`);
	renameSync(`${file}.part`, file);
	return file;
}

async function serverFiles() {
	const root = path.join(DATA, "upstream");
	for (const name of SERVER_FILES) {
		const to = path.join(root, ...name.split("/"));
		if (existsSync(to)) continue;
		const res = await fetch(RAW + name);
		if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
		mkdirSync(path.dirname(to), { recursive: true });
		writeFileSync(to, Buffer.from(await res.arrayBuffer()));
	}
	return root;
}

function unzip(file, to) {
	const zip = readFileSync(file);
	let e = zip.length - 22;
	while (e >= 0 && zip.readUInt32LE(e) !== 0x06054b50) e--;
	if (e < 0) throw new Error(`${file} is not a zip`);
	let p = zip.readUInt32LE(e + 16);
	for (let i = zip.readUInt16LE(e + 10); i > 0; i--) {
		const method = zip.readUInt16LE(p + 10), packed = zip.readUInt32LE(p + 20), at = zip.readUInt32LE(p + 42);
		const nameLen = zip.readUInt16LE(p + 28);
		const name = zip.toString("utf8", p + 46, p + 46 + nameLen);
		p += 46 + nameLen + zip.readUInt16LE(p + 30) + zip.readUInt16LE(p + 32);
		if (name.endsWith("/")) continue;
		if (name.split("/").some((s) => s === "" || s === "." || s === "..") || /[\\:]/.test(name)) throw new Error(`bad name in ${file}: ${name}`);
		const start = at + 30 + zip.readUInt16LE(at + 26) + zip.readUInt16LE(at + 28);
		const raw = zip.subarray(start, start + packed);
		const out = path.join(to, ...name.split("/"));
		mkdirSync(path.dirname(out), { recursive: true });
		writeFileSync(out, method === 8 ? inflateRawSync(raw) : raw);
	}
}

/** Swaps `from` for `to`, which must be there: a changed upstream page stops here instead of half-working. */
function swap(text, from, to) {
	if (!text.includes(from)) throw new Error(`the page has changed: no "${from.slice(0, 50)}"`);
	return text.replace(from, () => to);
}

/** The page with Aether's name and colours and, for a themed image, that image in place of the release's. */
export function skin(page, site, image) {
	rmSync(site, { recursive: true, force: true });
	cpSync(page, site, { recursive: true });
	const html = path.join(site, "index.html");
	let text = readFileSync(html, "utf8");
	text = swap(text, "<title>wasmdroid</title>", "<title>Aether Lite</title>");
	text = swap(text, "</head>", `<style>${readFileSync(path.join(HERE, "skin.css"), "utf8")}</style>\n</head>`);
	text = swap(text, "</body>", `<div id="aether-credit">Aether Lite, built on <a href="https://github.com/Aditya1404Sal/wasmdroid">wasmdroid</a> and <a href="https://github.com/pithings/unkernel">unkernel</a>. LineageOS inside; not affiliated with or endorsed by any of them, or by Google.</div>\n</body>`);
	writeFileSync(html, text);
	const assets = path.join(site, "assets");
	for (const name of readdirSync(assets)) {
		if (/^wasmdroid-mascot-.*\.svg$/.test(name)) cpSync(path.join(HERE, "files", "aether.svg"), path.join(assets, name));
		if (!image || !/^android-.*\.js$/.test(name)) continue;
		const file = path.join(assets, name);
		let js = readFileSync(file, "utf8");
		const from = js.indexOf("distro:{url:`/files");
		if (from < 0) continue;
		let depth = 0, to = from + "distro:".length;
		do depth += js[to] === "{" ? 1 : js[to] === "}" ? -1 : 0;
		while (++to < js.length && depth > 0);
		const id = image.sha256.slice(0, 16);
		const distro = `distro:{url:\`/files/distros/android-${id}.erofs\`,size:${image.size},sha256:\`${image.sha256}\`,imageSha256:\`${image.sha256}\`,imageId:\`android-24.0-20261129-${id}\`,front:null,pieces:[]}`;
		js = js.slice(0, from) + distro + js.slice(to);
		// the release's snapshot is of the unthemed image: always boot
		js = swap(js, "e.get(`fresh`)===`1`?null:wt[t]", "null");
		writeFileSync(file, js);
	}
}

export async function start({ stock = false } = {}) {
	mkdirSync(DATA, { recursive: true });
	const upstream = await serverFiles();
	const pageZip = await get(PAGE);
	const page = path.join(DATA, "page");
	if (!existsSync(path.join(page, ".done"))) {
		rmSync(page, { recursive: true, force: true });
		unzip(pageZip, page);
		writeFileSync(path.join(page, ".done"), "");
	}
	const release = await get(IMAGE);
	const files = new Map();
	let image = release, themed = null;
	if (stock) {
		for (const f of SNAPSHOT) files.set(f.key, await get(f));
	} else {
		image = path.join(DATA, "aether.erofs");
		// rebuilt when the script, the wallpapers or the replaced files change
		const recipe = createHash("sha256");
		for (const f of ["make-os.mjs", "wallpaper.mjs", path.join("files", "product.build.prop")]) recipe.update(readFileSync(path.join(HERE, f)));
		const want = recipe.digest("hex");
		try {
			themed = JSON.parse(readFileSync(`${image}.json`, "utf8"));
			if (themed.recipe !== want || statSync(image).size !== themed.size) themed = null;
		} catch {}
		if (!themed) {
			rmSync(`${image}.json`, { force: true });
			themed = { ...makeOs(release, page, image), recipe: want };
			writeFileSync(`${image}.json`, JSON.stringify(themed) + "\n");
		}
	}
	const site = path.join(DATA, stock ? "site-stock" : "site");
	skin(page, site, themed);

	const load = (f) => import(pathToFileURL(path.join(upstream, ...f.split("/"))).href);
	const [{ serveLocal }, { fileBucket }] = [await load("local/serve-local.mjs"), await load("worker/file-bucket.mjs")];
	const bucket = fileBucket((key) => (/^distros\/android(-[0-9a-f]{16})?\.erofs$/.test(key) ? image : (files.get(key) ?? null)));
	await serveLocal({ site, port: PORT, bucket });
	return `http://127.0.0.1:${PORT}/`;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	if (Number(process.versions.node.split(".")[0]) < 22) {
		console.error(`Aether Lite needs Node 22 or later; this is ${process.versions.node}.`);
		process.exit(1);
	}
	try {
		const url = await start({ stock: process.argv.includes("--stock") });
		console.log(`\nAether Lite is on ${url}\nOpen it in Chrome or Edge on this computer. Ctrl+C stops it.`);
		process.on("SIGINT", () => process.exit(0));
	} catch (e) {
		console.error(e.code === "EADDRINUSE" ? `127.0.0.1:${PORT} is in use: is Aether Lite (or wasmdroid) already running?` : e.message);
		process.exit(1);
	}
}
