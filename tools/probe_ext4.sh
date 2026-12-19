#!/bin/bash
# Read-only probe of the factory ext4 images (needs e2fsprogs: dumpe2fs, debugfs).
# Usage:  bash probe_ext4.sh "/path/to/tangorpro-image" > probe.txt
d="${1:-.}"
dbg() { debugfs -R "$1" "$d/$2.img" 2>&1; }
for i in system system_ext vendor product; do
  echo "=== $i: superblock"
  dumpe2fs -h "$d/$i.img" 2>&1 | grep -iE "volume name|features|block count|block size|free blocks"
done
echo "=== vendor: /etc/fstab.gs201";            dbg "cat /etc/fstab.gs201" vendor
echo "=== vendor: /etc/init";                   dbg "ls /etc/init" vendor
echo "=== vendor: mount_all / fstab refs in rc files"
for f in $(dbg "ls /etc/init" vendor | tr -s ' ' '\n' | grep '\.rc$'); do
  dbg "cat /etc/init/$f" vendor | grep -nE "mount_all|fstab|mount_fstab|swapon|f2fs|/data" | sed "s|^|$f: |"
done | head -60
echo "=== vendor: /etc/selinux";                dbg "ls -l /etc/selinux" vendor
echo "=== system: / ";                          dbg "ls /" system
echo "=== system: selinux (system-as-root layout)"; dbg "ls /system/etc/selinux" system
echo "=== system: selinux (flat layout)";        dbg "ls /etc/selinux" system
echo "=== system_ext: selinux";                  dbg "ls /etc/selinux" system_ext
echo "=== product: selinux";                     dbg "ls /etc/selinux" product
