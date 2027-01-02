# Aether Lite

LineageOS 24 (Android 17) in your browser, Aether-themed, on your own computer.

Aether Lite is **not** the Aether emulator in the rest of this repo. It runs
[wasmdroid](https://github.com/Aditya1404Sal/wasmdroid) (MIT, Aditya Salunkhe) on
[unkernel](https://github.com/pithings/unkernel) (GPL-2.0-or-later, Pooya Parsa): the Linux kernel
compiled to WebAssembly, running only the app code through an arm64 emulator. That is why it is much
faster, and also why it cannot boot a Pixel image.

## Run

Needs Node 22 or later, Chrome or Edge, and about 2.5 GB of disk.

    node aether-lite.mjs            # Aether-themed phone
    node aether-lite.mjs --stock    # unthemed phone, restored from a snapshot

Open <http://127.0.0.1:8497/> and press Start. The first themed start is a cold boot. Press
**Save my phone** once the home screen is up; after that **Continue my phone** restores it.

## What is changed

| What | Where |
| --- | --- |
| Wallpapers (Android takes its system colours from them) | `wallpaper.mjs` |
| Model name and build number | `files/product.build.prop` |
| Device name | `make-os.mjs` |
| Page name, icon, colours | `skin.css`, `files/aether.svg` |

`make-os.mjs` patches the release's prebuilt image; it does not build LineageOS from source. After
editing the theme, run again and start a new phone (a saved one belongs to the old image).

## Legal (not legal advice)

- Nothing of wasmdroid, unkernel or LineageOS is stored in this repo. The script downloads them from
  wasmdroid's GitHub and checks their SHA-256.
- The system stays LineageOS. It is not affiliated with or endorsed by LineageOS or Google.
- Running and changing it for yourself is what these open-source licenses allow. **Sharing** the built
  image or a saved phone also shares GPL software, which means passing on the licenses and offering
  the source. wasmdroid lists its sources at <https://wasmdroid.dev/legal>.
