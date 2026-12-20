<div align="center">

<img width="634" height="98" alt="splash4" src="https://github.com/user-attachments/assets/102b3555-53e5-4428-8424-ae8ecebb1f21" />

**An Android Emulator on TurboWarp.**

[![Version](https://img.shields.io/badge/version-0.1.0-blue?style=for-the-badge)](https://github.com/Bentolamb/aether-emu)   [![Platform](https://img.shields.io/badge/platform-TurboWarp-red?style=for-the-badge)](https://turbowarp.org/)   [![Android Version](https://img.shields.io/badge/android%20version-Android%2017-green?style=for-the-badge)](https://www.android.com/intl/en_us/new-features-on-android/?category=android-17#gms-filter)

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
| ARM64 CPU emulation | Linux kernel boot and initialization | ✅ Core execution working |
| Linux kernel boot | Interactive Android userspace shell | ✅ Kernel successfully boots |
| Android init (first stage) | Android system services | ✅ Reached and executing |
| Android init (second stage) | Android display and rendering | ✅ Successfully reached |
| ueventd / device initialization | Touchscreen and input handling | ✅ Progressing through device setup |
| Loop device initialization | Running Android applications | ✅ 48 loop devices |
| APEX bootstrapd | Complete Android environment | ✅ Successfully activated 4 packages |
| Android userspace initialization | Complete Android environment | 🟢 Progressing through services |
| Binder / ServiceManager | Complete Android environment | 🟡 Active, but encountering service communication loops |
| Android system services | Complete Android environment | 🟡 Some services start; others fail or restart |
| Android framework | Complete Android environment | ❌ Not yet confirmed |
| Graphics / display | Complete Android environment | ❌ Not yet confirmed |
| Input handling | Complete Android environment | ❌ Not yet confirmed |
| Android applications | Complete Android environment | ❌ Not yet confirmed |
| Full Android boot | Complete Android environment | ❌ `sys.boot_completed=1` not yet reached |

# How can I use it?

There is currently no available release for Aether. It is still in the works.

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
