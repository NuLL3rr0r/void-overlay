# NuLL3rr0r/void-overlay

A third-party Void Linux overlay for building and distributing XBPS packages.

It follows [void-packages](https://github.com/void-linux/void-packages) conventions
and uses the official `xbps-src` build system. This repository is independently
maintained.

## Install from the binary repository

As root, create `/etc/xbps.d/20-void-overlay.conf` with this line.

```ini
repository=https://github.com/NuLL3rr0r/void-overlay/releases/download/rolling/
```
