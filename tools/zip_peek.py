#!/usr/bin/env python3
"""List what a factory image zip contains without downloading it all.

  python zip_peek.py <download link or local zip>

Reads only the zip's index (HTTP Range requests for links), including the
image-*.zip nested inside, and prints each entry's download size.
"""
import io, sys, zipfile, urllib.request

class Remote(io.RawIOBase):
    def __init__(self, url):
        self.url, self.pos, self.got = url, 0, 0
        r = self.open("bytes=0-0")
        if r.status != 206:
            sys.exit("Server ignored the Range request: partial download won't work.")
        self.size = int(r.headers["Content-Range"].split("/")[-1])
        self.cors = r.headers.get("Access-Control-Allow-Origin")
    def open(self, rng):
        return urllib.request.urlopen(urllib.request.Request(
            self.url, headers={"Range": rng, "Origin": "https://turbowarp.org"}))
    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos
    def seek(self, off, whence=0):
        self.pos = off + (0, self.pos, self.size)[whence]
        return self.pos
    def readinto(self, b):
        n = min(len(b), self.size - self.pos)
        if n <= 0: return 0
        data = self.open("bytes=%d-%d" % (self.pos, self.pos + n - 1)).read()
        b[:len(data)] = data
        self.pos += len(data); self.got += len(data)
        return len(data)

def show(z, indent=""):
    for i in z.infolist():
        how = "stored" if i.compress_type == 0 else "compressed"
        print("%s%9.1f MB  %-10s %s" % (indent, i.compress_size / 1e6, how, i.filename))
        if i.filename.endswith(".zip"):
            if i.compress_type == 0:
                with z.open(i) as inner:
                    show(zipfile.ZipFile(inner), indent + "    ")
            else:
                print(indent + "    (compressed: must be downloaded whole to look inside)")

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    src = sys.argv[1]
    remote = Remote(src) if src.startswith("http") else None
    f = io.BufferedReader(remote, 1 << 16) if remote else open(src, "rb")
    show(zipfile.ZipFile(f))
    if remote:
        print("\ntotal zip: %.0f MB, fetched to list it: %.2f MB" % (remote.size / 1e6, remote.got / 1e6))
        print("Access-Control-Allow-Origin:", remote.cors or "none (a web page could NOT read this)")

main()
