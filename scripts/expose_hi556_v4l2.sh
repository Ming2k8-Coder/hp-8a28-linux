#!/usr/bin/env bash
set -euo pipefail

VIDEO_NR=42
DEV="/dev/video${VIDEO_NR}"

if ! lsmod | grep -q "^v4l2loopback"; then
    echo "Loading v4l2loopback on $DEV..."
    sudo modprobe v4l2loopback video_nr="$VIDEO_NR" card_label="HP Envy Camera" exclusive_caps=1
fi

if [[ ! -e "$DEV" ]]; then
    echo "Error: $DEV not found. Make sure v4l2loopback-dkms is installed."
    exit 1
fi

echo "Streaming hi556 (libcamerasrc) -> $DEV (Ctrl+C to stop)..."
exec gst-launch-1.0 \
    libcamerasrc ! \
    video/x-raw,width=1280,height=720,framerate=30/1 ! \
    videoconvert ! \
    video/x-raw,format=YUY2 ! \
    v4l2sink device="$DEV"
