<div align="center">

<img width="3008" height="459" alt="splash11" src="https://github.com/user-attachments/assets/a0a560c4-abcc-42d3-8716-786b3c723ba3" />

**An Android Emulator on TurboWarp.**

[![Version](https://img.shields.io/badge/version-0.2.2-blue?style=for-the-badge)](https://github.com/Bentolamb/aether-emu)   [![Platform](https://img.shields.io/badge/platform-TurboWarp-red?style=for-the-badge)](https://turbowarp.org/)   [![Android Version](https://img.shields.io/badge/android%20version-Android%2017-green?style=for-the-badge)](https://www.android.com/intl/en_us/new-features-on-android/?category=android-17#gms-filter)

</div>

---

# What is Aether?

<img width="1727" height="1079" alt="image" src="https://github.com/user-attachments/assets/cf3a0afa-2fe0-4cbf-87d0-bf1f75674c8d" />

*Aether* is an **Android emulator** built entirely around **TurboWarp**, bringing the Android operating system into a **block-based programming environment**.

From its *Linux* kernel and shell to the *Android* userspace and graphical interface, Aether *aims* to recreate an entire Android device **within TurboWarp**.

It brings a completely different system into a *block-based coding language*, allowing you to interact with an emulated Android device right in your browser.

You can use it for anything, it's basically a virtual smartphone.

>[!NOTE]
>This project is in **beta**. Features here are *proposed* features, and they might not be built yet.

# Milestones

| Milestone | Description | Status |
|---|---|---|
| ARM64 CPU emulation | Guest ARM64 instruction execution | ✅ Working |
| Linux kernel boot | Kernel initialization and boot | ✅ Working |
| Android init (first stage) | First-stage init execution | ✅ Working |
| Android init (second stage) | Second-stage init execution | ✅ Working |
| ueventd | Android device-event management | ✅ Working |
| Loop devices | Loop-device allocation | ✅ Working |
| APEX bootstrap | Bootstrap APEX package activation | ✅ Working |
| Android early initialization | Early init actions and platform setup | ✅ Working |
| Android userspace | Starting and managing Android processes | ✅ Working |
| Binder IPC | Binder communication infrastructure | ✅ Working |
| ServiceManager | Android service registration and discovery | 🟢 Working, some missing hardware services still retry |
| Product partition | Trimmed Pixel Tablet `product` partition | ✅ Mounted |
| Graphics and display | virtio GPU, SurfaceFlinger, boot animation | 🟢 Boot animation on screen |
| Android system services | Stable startup of essential system services | 🟡 In progress |
| Android framework | Android framework startup | 🟡 `system_server` starts, not yet fully up |
| Input handling | Touchscreen and input integration | ⬜ Not reached |
| Android applications | Launching Android applications | ⬜ Not reached |
| Full Android boot | Reaching `sys.boot_completed=1` | ⬜ Not reached |

*Last updated: December 29, 2026.*

# Fixes so far

The newest work lives on the [`android-boot`](https://github.com/Bentolamb/aether-emu/tree/android-boot) branch.

### CPU and core
- Added the virtual timer, so the guest gets timer ticks.
- Stopped an interrupt storm when serial input arrived before the Linux driver was ready.
- Fixed the shell hanging at the `#` prompt.
- Fixed exclusive-monitor state not clearing on exceptions.
- Implemented missing SIMD/FP instructions and fixed wrong ones.
- Added up to 2 GB of guest RAM (64-bit WebAssembly memory).
- Slowed the guest clock so Android's timeouts fit the emulator's speed.

### Speed
- Much cheaper timer checks (about 4x faster boot).
- Native WebAssembly exceptions (1.6-1.8x faster in a benchmark).
- Instruction fetch caching and a shortcut for plain loads and stores.
- ART settings copied over, so precompiled code is used.
- Experimental JIT, off by default (about 1.3x on early boot).

### Disk and boot
- Disk builder with a GPT layout, patched fstab and device tree.
- Vendor fstab, SELinux labels and permissive mode patches.
- Skipped waits for security hardware that doesn't exist here.
- Software KeyMint in place of the Trusty one.
- Tools to check and pre-decompress APEX packages.
- Added a trimmed `product` partition with WebView, keyboard, Setup Wizard and Play services.

### Services
- Stopped crash loops from storage, security, network and GPU services.
- Disabled hardware services that aren't emulated.
- Removed the lights HAL that made `system_server` hang until it was killed.
- Removed the sensors HAL for the same reason *(waiting for a boot to confirm)*.

### Screen
- Added a virtio 2D GPU and a TurboWarp screen with a Screen/Terminal switch.
- Added software graphics and the Pixel boot animation.
- Fixed swapped red and blue colors.
- Made the screen fill the stage.

# How can I use it?

There is currently no available release for Aether. It is still in the works, with a release expected between January and February 2027.

# Releases

Aether follows a simple version number format:

# `X.Y.Z`

X is the Major version (Big updates/additions), Y is a Minor update (Small additions), and Z are Patches (Bug fixes, or other fixes).

New releases bring improvements, fixes and new features.

# Roadmap

Aether is actively being developed, with many more features ahead.

The project will continue evolving as development progresses.

# Contributing

Suggestions, bug reports and ideas are always welcome!

If you find a bug or have an idea for a feature, feel free to open an issue on GitHub.

# Credits

- **Creator & Developer:** Bento (BentoDev)

- **Google:** Android

- **Environment:** TurboWarp by GarboMuffin
