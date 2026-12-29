// Optional Firefox user.js for Intel Iris Xe (Alder Lake) OLED battery parity.
// Copy to ~/.mozilla/firefox/<profile>.default-release/user.js and restart Firefox.
// Iris Xe supports hardware H.264, HEVC, VP9, and AV1 decode via intel-media-driver (iHD).

user_pref("media.ffmpeg.vaapi.enabled", true);
user_pref("media.hardware-video-decoding.force-enabled", true);
user_pref("media.webrtc.camera.allow-pipewire", true);
user_pref("gfx.webrender.all", true);
user_pref("widget.dmabuf.force-enabled", true);
user_pref("dom.battery.enabled", false);
