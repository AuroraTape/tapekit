#!/bin/sh
# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
#
# Attach an emulated tape drive to this machine, for the tests in
# tests/test_linux_emulated.py. tgt serves the drive as an iSCSI target on
# 127.0.0.1, and the iSCSI initiator of the kernel logs in to it, which gives
# the drive an sg node.
#
# Written for the Ubuntu runners of GitHub Actions. Run as root.
set -eux

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq tgt open-iscsi

modprobe sg
modprobe iscsi_tcp
systemctl start tgt
systemctl start iscsid

target=iqn.2026-12.io.github.auroratape:tapekit-ci
medium=$(mktemp --suffix=.tape)

tgtadm --lld iscsi --op new --mode target --tid 1 -T "$target"
tgtimg --op new --device-type tape --barcode T00001 --size 32 --type data --file "$medium"
tgtadm --lld iscsi --op new --mode logicalunit --tid 1 --lun 1 -b "$medium" --device-type tape
tgtadm --lld iscsi --op bind --mode target --tid 1 -I ALL

iscsiadm -m discovery -t st -p 127.0.0.1
iscsiadm -m node -T "$target" -p 127.0.0.1 --login
udevadm settle

ls -l /sys/class/scsi_generic/
