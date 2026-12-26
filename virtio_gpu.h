// virtio-mmio (v2) GPU, 2D only, one scanout. Included by virt_boot_wasm.cpp.
// Guest side: virtio_mmio.ko + virtio_dma_buf.ko + virtio-gpu.ko, plus the DTB node from tools/add_virtio_gpu.py.
// Commands run synchronously when the guest rings the queue.
#pragma once
#include <map>

namespace vgpu {
static constexpr uint64_t BASE = 0x0A000000ULL, END = 0x0A000200ULL;
static constexpr uint32_t INTID = 48U;                 // SPI 16
static constexpr uint32_t WIDTH = 640U, HEIGHT = 400U; // small on purpose: the guest draws every pixel

struct Queue { uint32_t num = 0, ready = 0; uint64_t desc = 0, avail = 0, used = 0; uint16_t seen = 0; };
struct Res { uint32_t w = 0, h = 0, format = 0; std::vector<uint8_t> pix; std::vector<std::pair<uint64_t, uint32_t>> back; };

static Queue q[2];
static std::map<uint32_t, Res> res;
static uint32_t status, dev_sel, drv_sel, qsel, isr, scanout;
static bool gic_enabled, irq_active;
static std::vector<uint8_t> fb;     // RGBA, scan_w * scan_h * 4
static uint32_t fb_w, fb_h, fb_serial;

static void reset_device() { q[0] = q[1] = Queue(); res.clear(); status = dev_sel = drv_sel = qsel = isr = scanout = 0; irq_active = false; }
static void reset() { reset_device(); gic_enabled = false; fb.clear(); fb_w = fb_h = fb_serial = 0; }
static inline bool irq_pending() { return isr && gic_enabled && !irq_active; }

// Guest-physical RAM range, or nullptr.
static inline uint8_t* mem(uint64_t pa, uint64_t len) {
    if (pa < RAM_BASE || pa >= ram_end || ram_end - pa < len) return nullptr;
    return ram.data() + (pa - RAM_BASE);
}
template <class T> static T get(const uint8_t* p) { T v; std::memcpy(&v, p, sizeof v); return v; }
template <class T> static void put(uint8_t* p, T v) { std::memcpy(p, &v, sizeof v); }

// Android draws RGBA into dumb buffers, which the guest kernel always declares as BGRX (2): those must not be swapped.
static bool swaps_red_blue(uint32_t f) { return f == 1; }                    // BGRA
static bool known_format(uint32_t f) { return f == 1 || f == 2 || f == 67 || f == 134; } // plus RGBA / RGBX

static void present(const Res& r, uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
    if (fb_w != r.w || fb_h != r.h) { fb_w = r.w; fb_h = r.h; fb.assign(size_t(r.w) * r.h * 4, 0); x = y = 0; w = r.w; h = r.h; }
    if (x >= r.w || y >= r.h) return;
    w = std::min(w, r.w - x); h = std::min(h, r.h - y);
    const bool swap = swaps_red_blue(r.format);
    for (uint32_t row = y; row < y + h; ++row) {
        const uint8_t* s = r.pix.data() + (size_t(row) * r.w + x) * 4;
        uint8_t* d = fb.data() + (size_t(row) * r.w + x) * 4;
        for (uint32_t i = 0; i < w; ++i, s += 4, d += 4) {
            d[0] = s[swap ? 2 : 0]; d[1] = s[1]; d[2] = s[swap ? 0 : 2]; d[3] = 255;
        }
    }
    ++fb_serial;
}

// One control request -> response bytes.
static std::vector<uint8_t> command(const std::vector<uint8_t>& in) {
    std::vector<uint8_t> out(24, 0);
    if (in.size() < 24) { put<uint32_t>(out.data(), 0x1200); return out; }
    const uint32_t type = get<uint32_t>(in.data()), flags = get<uint32_t>(in.data() + 4);
    if (flags & 1) { put<uint32_t>(out.data() + 4, 1); std::memcpy(out.data() + 8, in.data() + 8, 8); } // fence
    auto arg = [&](size_t off) -> uint32_t { return off + 4 <= in.size() ? get<uint32_t>(in.data() + off) : 0; };
    auto done = [&](uint32_t code) { put<uint32_t>(out.data(), code); return out; };
    auto find = [&](uint32_t id) -> Res* { auto it = res.find(id); return it == res.end() ? nullptr : &it->second; };

    switch (type) {
    case 0x100: { // GET_DISPLAY_INFO
        out.resize(24 + 16 * 24, 0);
        put<uint32_t>(out.data() + 32, WIDTH); put<uint32_t>(out.data() + 36, HEIGHT); put<uint32_t>(out.data() + 40, 1);
        return done(0x1101);
    }
    case 0x101: { // RESOURCE_CREATE_2D
        const uint32_t id = arg(24), fmt = arg(28), w = arg(32), h = arg(36);
        if (!id || !w || !h || w > 4096 || h > 4096 || !known_format(fmt)) return done(0x1205);
        size_t total = size_t(w) * h * 4;
        for (auto& kv : res) total += kv.second.pix.size();
        if (total > (256u << 20)) return done(0x1201); // out of memory
        Res& r = res[id]; r.w = w; r.h = h; r.format = fmt; r.pix.assign(size_t(w) * h * 4, 0); r.back.clear();
        return done(0x1100);
    }
    case 0x102: // RESOURCE_UNREF
        if (scanout == arg(24)) scanout = 0;
        res.erase(arg(24)); return done(0x1100);
    case 0x103: { // SET_SCANOUT
        const uint32_t id = arg(44);
        if (arg(40) != 0) return done(0x1202);
        if (id && !find(id)) return done(0x1203);
        scanout = id; return done(0x1100);
    }
    case 0x104: { // RESOURCE_FLUSH
        Res* r = find(arg(40));
        if (!r) return done(0x1203);
        if (arg(40) == scanout) present(*r, arg(24), arg(28), arg(32), arg(36));
        return done(0x1100);
    }
    case 0x105: { // TRANSFER_TO_HOST_2D
        Res* r = find(arg(48));
        if (!r) return done(0x1203);
        const uint32_t x = arg(24), y = arg(28), w = arg(32), h = arg(36);
        const uint64_t off = arg(40) | (uint64_t(arg(44)) << 32), stride = uint64_t(r->w) * 4;
        if (x >= r->w || y >= r->h || w > r->w - x || h > r->h - y) return done(0x1205);
        for (uint32_t row = 0; row < h; ++row) { // the backing pages form one linear image
            uint64_t from = off + row * stride, left = uint64_t(w) * 4, at = 0;
            uint8_t* to = r->pix.data() + (size_t(y + row) * r->w + x) * 4;
            for (auto& seg : r->back) {
                if (!left) break;
                if (from >= at + seg.second) { at += seg.second; continue; }
                const uint64_t skip = from - at, n = std::min<uint64_t>(left, seg.second - skip);
                if (const uint8_t* s = mem(seg.first + skip, n)) std::memcpy(to, s, n);
                to += n; from += n; left -= n; at += seg.second;
            }
        }
        return done(0x1100);
    }
    case 0x106: { // RESOURCE_ATTACH_BACKING
        Res* r = find(arg(24));
        const uint32_t n = arg(28);
        if (!r) return done(0x1203);
        if (32 + uint64_t(n) * 16 > in.size()) return done(0x1205);
        r->back.clear();
        for (uint32_t i = 0; i < n; ++i)
            r->back.emplace_back(get<uint64_t>(in.data() + 32 + i * 16), get<uint32_t>(in.data() + 40 + i * 16));
        return done(0x1100);
    }
    case 0x107: // RESOURCE_DETACH_BACKING
        if (Res* r = find(arg(24))) r->back.clear();
        return done(0x1100);
    case 0x300: case 0x301: return done(0x1100); // cursor: accepted, not drawn
    default: return done(0x1200);
    }
}

static void run_queue(uint32_t n) {
    Queue& v = q[n];
    if (!v.ready || !v.num) return;
    uint8_t* av = mem(v.avail, 4 + 2ull * v.num);
    uint8_t* us = mem(v.used, 4 + 8ull * v.num);
    uint8_t* dt = mem(v.desc, 16ull * v.num);
    if (!av || !us || !dt) return;
    const uint16_t end = get<uint16_t>(av + 2);
    while (v.seen != end) {
        const uint16_t head = get<uint16_t>(av + 4 + 2 * (v.seen % v.num));
        std::vector<uint8_t> in;
        std::vector<std::pair<uint8_t*, uint32_t>> wr;
        uint16_t d = head;
        for (uint32_t hop = 0; hop < v.num && d < v.num; ++hop) {
            const uint8_t* e = dt + 16 * d;
            const uint32_t len = get<uint32_t>(e + 8);
            const uint16_t fl = get<uint16_t>(e + 12);
            uint8_t* p = mem(get<uint64_t>(e), len);
            if (p && (fl & 2)) wr.emplace_back(p, len);
            else if (p && in.size() + len <= (1u << 20)) in.insert(in.end(), p, p + len);
            if (!(fl & 1)) break;
            d = get<uint16_t>(e + 14);
        }
        const std::vector<uint8_t> out = command(in);
        uint32_t written = 0;
        for (auto& w : wr) {
            const uint32_t k = std::min<uint32_t>(w.second, uint32_t(out.size()) - written);
            std::memcpy(w.first, out.data() + written, k);
            written += k;
        }
        const uint16_t at = get<uint16_t>(us + 2);
        put<uint32_t>(us + 4 + 8 * (at % v.num), head);
        put<uint32_t>(us + 8 + 8 * (at % v.num), written);
        put<uint16_t>(us + 2, uint16_t(at + 1));
        ++v.seen;
        isr |= 1;
    }
}

static uint32_t read(uint64_t off) {
    switch (off) {
    case 0x000: return 0x74726976; // "virt"
    case 0x004: return 2;
    case 0x008: return 16;         // GPU
    case 0x00C: return 0x554D4551;
    case 0x010: return dev_sel == 1 ? 1 : 0; // only VIRTIO_F_VERSION_1
    case 0x034: return qsel < 2 ? 256 : 0;
    case 0x044: return qsel < 2 ? q[qsel].ready : 0;
    case 0x060: return isr;
    case 0x070: return status;
    case 0x0B0: case 0x0B4: return 0xFFFFFFFFu; // no shared memory region
    case 0x108: return 1;          // config: num_scanouts
    default: return 0;
    }
}

static void write(uint64_t off, uint32_t val) {
    auto lo = [&](uint64_t& a) { a = (a & ~0xFFFFFFFFull) | val; };
    auto hi = [&](uint64_t& a) { a = (a & 0xFFFFFFFFull) | (uint64_t(val) << 32); };
    Queue* v = qsel < 2 ? &q[qsel] : nullptr;
    switch (off) {
    case 0x014: dev_sel = val; break;
    case 0x024: drv_sel = val; break;
    case 0x030: qsel = val; break;
    case 0x038: if (v && val <= 256) v->num = val; break;
    case 0x044: if (v) v->ready = val; break;
    case 0x050: if (val < 2) run_queue(val); break;
    case 0x064: isr &= ~val; break;
    case 0x070: if (!val) reset_device(); else status = val; break;
    case 0x080: if (v) lo(v->desc); break;
    case 0x084: if (v) hi(v->desc); break;
    case 0x090: if (v) lo(v->avail); break;
    case 0x094: if (v) hi(v->avail); break;
    case 0x0A0: if (v) lo(v->used); break;
    case 0x0A4: if (v) hi(v->used); break;
    default: break;
    }
}
} // namespace vgpu
