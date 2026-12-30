#!/usr/bin/env bash
# Once, on a new machine:  sudo bash prepare_disk.sh /dev/nvme0n2
# Formats the EMPTY data disk, mounts it at /data, and moves Docker's storage (images, volumes, models) onto it.
set -euo pipefail
D=${1:?which disk? see lsblk}
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
[ -b "$D" ] || { echo "$D is not a disk"; exit 1; }
if mountpoint -q /data; then echo "/data is already mounted - nothing to do"; exit 0; fi
[ "$(lsblk -nro NAME "$D" | wc -l)" = 1 ] || { echo "STOP: $D has partitions"; exit 1; }
[ -z "$(lsblk -nro MOUNTPOINTS "$D" | tr -d '[:space:]')" ] || { echo "STOP: $D is mounted"; exit 1; }
SIG=$(wipefs -n "$D"); [ -z "$SIG" ] || { echo "STOP: $D is not empty:"; echo "$SIG"; exit 1; }

mkfs.ext4 -q -m 1 -L data "$D" </dev/null
U=$(blkid -s UUID -o value "$D")
systemctl stop docker.socket docker containerd
mkdir -p /data; mount "UUID=$U" /data
for d in docker containerd; do
  mkdir -p "/data/$d" "/var/lib/$d"
  cp -a "/var/lib/$d/." "/data/$d/"
  mount --bind "/data/$d" "/var/lib/$d"
done
cat >> /etc/fstab <<F
UUID=$U /data ext4 defaults,nofail,discard 0 2
/data/docker /var/lib/docker none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/containerd /var/lib/containerd none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
F
# the disk is missing after a reboot → Docker does not start, instead of filling the small system disk
for s in docker containerd; do
  mkdir -p "/etc/systemd/system/$s.service.d"
  printf '[Unit]\nRequiresMountsFor=/data /var/lib/docker /var/lib/containerd\nAssertPathIsMountPoint=/data\n' > "/etc/systemd/system/$s.service.d/data-disk.conf"
done
systemctl daemon-reload
systemctl start containerd docker
df -h / /data /var/lib/docker /var/lib/containerd
docker info -f 'docker {{.ServerVersion}}, driver {{.Driver}}'
