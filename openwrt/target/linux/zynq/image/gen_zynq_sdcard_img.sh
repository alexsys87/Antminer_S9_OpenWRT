#!/bin/sh

set -ex
[ $# -eq 5 ] || {
    echo "SYNTAX: $0 <file> <bootfs image> <rootfs image> <bootfs size> <rootfs size>"
    exit 1
}

OUTPUT="$1"
BOOTFS="$2"
ROOTFS="$3"
BOOTFSSIZE="$4"
ROOTFSSIZE="$5"

head=4
sect=63

set $(ptgen -o $OUTPUT -h $head -s $sect -l 1024 -t c -p ${BOOTFSSIZE}M -t 83 -p ${ROOTFSSIZE}M)

BOOTOFFSET="$(($1 / 512))"
BOOTSIZE="$(($2 / 512))"
ROOTFSOFFSET="$(($3 / 512))"
ROOTFSSIZE="$(($4 / 512))"

dd bs=512 if="$BOOTFS" of="$OUTPUT" seek="$BOOTOFFSET" conv=notrunc
dd bs=512 if="$ROOTFS" of="$OUTPUT" seek="$ROOTFSOFFSET" conv=notrunc

# Overlay marker. fstools puts rootfs_data (the f2fs overlay) right after the
# squashfs, at its size rounded up to 64 KiB. The image ends with the
# squashfs, so dd of a new image onto a used card leaves the old overlay in
# place: mount_root then finds its f2fs superblock and mounts a stale, broken
# file system. 0xdeadc0de at that offset makes mount_root format a fresh
# overlay; the zeros after it wipe both f2fs superblocks.
if [ "$(dd if="$ROOTFS" bs=4 count=1 2>/dev/null)" = "hsqs" ]; then
    USED=$(od -A n -t u8 -j 40 -N 8 "$ROOTFS" | tr -d ' ')
    MARK=$(( (USED + 65535) / 65536 * 65536 ))
    [ $(( MARK + 1048576 )) -le $(( ROOTFSSIZE * 512 )) ] || {
        echo "$0: no room for the overlay marker in the rootfs partition"
        exit 1
    }
    dd if=/dev/zero of="$OUTPUT" bs=512 seek=$(( ROOTFSOFFSET + MARK / 512 )) count=2048 conv=notrunc
    printf '\336\255\300\336' | dd of="$OUTPUT" bs=512 seek=$(( ROOTFSOFFSET + MARK / 512 )) conv=notrunc
fi
