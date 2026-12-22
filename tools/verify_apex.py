#!/usr/bin/env python3
"""Read-only: check the dm-verity hash tree of every APEX inside disk.bin.

  python verify_apex.py out/disk.bin        (keep patch_vendor.py in the same folder)

Tells whether a guest "verity ... metadata block N is corrupted" comes from bad bytes on the disk
or from the emulator. Also flags files that sit above the 4 GiB physical address line.
"""
import hashlib, io, os, struct, sys, zipfile

DISK_PA = 0x60000000

def check(img):
    """(problems:list, info:str) for an apex_payload.img with an AVB footer."""
    foot = img[-64:]
    if foot[:4] != b"AVBf": return ["no AVB footer"], ""
    vb_off, vb_size = struct.unpack_from(">QQ", foot, 20)
    vb = img[vb_off:vb_off + vb_size]
    if vb[:4] != b"AVB0": return ["bad vbmeta"], ""
    auth, = struct.unpack_from(">Q", vb, 12)
    doff, dsize = struct.unpack_from(">QQ", vb, 96)
    p = 256 + auth + doff; end = p + dsize
    while p < end:
        tag, n = struct.unpack_from(">QQ", vb, p)
        if tag == 1: break
        p += 16 + n
    else: return ["no hashtree descriptor"], ""
    _, image_size, tree_off, tree_size, dbs, hbs, _, _, _ = struct.unpack_from(">IQQQIIIQQ", vb, p + 16)
    alg = vb[p + 72:p + 104].split(b"\0")[0].decode()
    nlen, slen, rlen = struct.unpack_from(">III", vb, p + 104)
    q = p + 180; salt = vb[q + nlen:q + nlen + slen]; root = vb[q + nlen + slen:q + nlen + slen + rlen]
    pad = 1
    while pad < hashlib.new(alg).digest_size: pad *= 2
    def hashes(data, bs):
        base = hashlib.new(alg, salt); out = bytearray()
        for i in range(0, len(data), bs):
            h = base.copy(); h.update(data[i:i + bs].ljust(bs, b"\0")); out += h.digest().ljust(pad, b"\0")
        return bytes(out)
    levels = []; cur = img[:image_size]; bs = dbs
    while len(cur) > bs:
        cur = hashes(cur, bs); cur += b"\0" * (-len(cur) % hbs); levels.append(cur); bs = hbs
    bad = []
    if hashlib.new(alg, salt + cur).digest() != root: bad.append("root digest mismatch (data or tree wrong)")
    tree = b"".join(reversed(levels))
    disk = img[tree_off:tree_off + tree_size]
    if tree != disk:
        blocks = [(tree_off + i) // hbs for i in range(0, len(tree), hbs) if tree[i:i + hbs] != disk[i:i + hbs]]
        bad.append("hash tree differs at blocks %s%s" % (blocks[:6], "..." if len(blocks) > 6 else ""))
    return bad, "%d data blocks" % (image_size // dbs)

def main():
    if len(sys.argv) < 2: sys.exit(__doc__)
    here = os.path.dirname(os.path.abspath(__file__))
    ns = {}
    exec(open(os.path.join(here, "patch_vendor.py"), encoding="utf-8").read().split("def main")[0], ns)
    Ext4, find_partition = ns["Ext4"], ns["find_partition"]
    total = bad_n = 0
    with open(sys.argv[1], "rb") as f:
        for part, d in (("system_a", "/system/apex"), ("system_ext_a", "/apex"), ("vendor_a", "/apex"),
                        ("userdata", "/apex/decompressed")):
            try:
                base = find_partition(f, part)[0]; fs = Ext4(f, base)
                ents = list(fs.dir_entries(fs.inode(fs.lookup(d))))
            except (ValueError, FileNotFoundError, struct.error) as e:
                print("%s:%s skipped (%s)" % (part, d, e)); continue
            for nm, inum, _ in sorted(ents):
                if not nm.endswith((b".apex", b".capex")): continue
                node = fs.inode(inum)
                try:
                    data = fs.read(node)
                    with zipfile.ZipFile(io.BytesIO(data)) as z:
                        if "apex_payload.img" not in z.namelist(): continue  # compressed: checked in userdata
                        img = z.read("apex_payload.img")
                    problems, info = check(img)
                except Exception as e: problems, info, img = ["unreadable: %r" % e], "", b""
                top = max(DISK_PA + base + (pb + ln) * fs.bs for _, ln, pb in fs.ext_of(node))
                total += 1; bad_n += bool(problems)
                print("%-4s %-62s loop sectors %-7d %s%s %s" % ("BAD" if problems else "ok", nm.decode()[:62],
                      len(img) // 512, info, "  ABOVE-4GiB" if top > 1 << 32 else "", "; ".join(problems)))
    print("checked %d APEXes, %d bad" % (total, bad_n))

if __name__ == "__main__": main()
