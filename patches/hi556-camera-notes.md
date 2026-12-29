# SK Hynix Hi-556 (`hi556`, `INT3537:00`) Camera Verification & Upstream Patch Notes

Target platform: HP ENVY x360 13-bf0xxx (Board `8A28`), Intel IPU6 (`8086:465d`), sensor `hi556` (`INT3537:00`, `\_SB_.PC00.LNK0`, bus `i2c-3`, address `0x28`).  
Verified stack: kernel `7.3.6-arch1-1-surface`, `libcamera 0.7.2-4.1`, `gstreamer 1.28.10-2`, `v4l2-relayd 0.2.0-1`, `v4l2loopback-dkms 0.15.4-2`.

---

## 1. `v4l2loopback` Boot-Race Fix (`video_nr=0` -> `video_nr=42`)

- **Live observation**: Currently `v4l2loopback` (loaded via `/usr/lib/modules-load.d/v4l2-relayd.conf` with default `video_nr=-1`, `card_label` unset, `exclusive_caps=N`) happened to load first and took `/dev/video0` (`Dummy video device (0x0000)`), pushing `intel_ipu6_isys` to `/dev/video1..32` (32 capture nodes: `Intel IPU6 ISYS Capture 0..31`).
- **Race bug with `video_nr=0`**: If `intel_ipu6_isys` (or a USB webcam) probes before `v4l2loopback` on reboot, `/dev/video0..31` are already occupied. Requesting `video_nr=0` collides with `intel_ipu6_isys` rather than guaranteeing `/dev/video0`.
- **Why `video_nr=42` is strictly safer**:
  1. Clears all 32 IPU6 ISYS capture nodes (`video0..31`) plus headroom for USB webcams (`video32..41`).
  2. Matches `scripts/expose_hi556_v4l2.sh` (`VIDEO_NR=42`).
  3. `/usr/lib/systemd/system/v4l2-relayd@.service` resolves `$DEVICE` dynamically via:
     `grep -l -m1 -E "^${CARD_LABEL}$" /sys/devices/virtual/video4linux/*/name | cut -d/ -f6`
     so a fixed high minor index works without changing the service unit.
- **Change applied**: Updated `configs/camera/v4l2loopback.modprobe.conf` to `video_nr=42` (and updated the comment referencing `/dev/video0` in `configs/camera/v4l2-relayd.conf`).

---

## 2. `hi556.ko.zst` Inspection & `libcamera` Warnings

Inspected live `/dev/v4l-subdev4` (`v4l2-ctl --list-ctrls-menus`) and disassembled `/lib/modules/7.3.6-arch1-1-surface/kernel/drivers/media/i2c/hi556.ko.zst` (extracted to a temp directory and deleted after inspection).

### 2.1 Controls Actually Exposed by `hi556.ko.zst`

`hi556_probe` initializes `v4l2_ctrl_handler_init_class(..., ncontrols = 8)` and registers exactly 8 controls (`hi556_set_ctrl` handles the 5 writable ones):

| Control ID | Name | Type / Range (live) | Flags |
| --- | --- | --- | --- |
| `0x00980911` | `exposure` | int `6..2066`, default `2066` | writable |
| `0x009e0901` | `vertical_blanking` | int `1346..32045`, default `1346` (active mode dependent) | writable |
| `0x009e0902` | `horizontal_blanking` | int `1520` (active mode dependent) | read-only |
| `0x009e0903` | `analogue_gain` | int `0..240`, default `0` (reg `0x0077`) | writable |
| `0x009f0901` | `link_frequency` | intmenu `0: 437000000` | read-only |
| `0x009f0902` | `pixel_rate` | int64 `0..174800000`, default `174800000` | read-only |
| `0x009f0903` | `test_pattern` | menu `0..8` (`Disabled` .. `Slant Pattern`) | writable |
| `0x009f0905` | `digital_gain` | int `0..2048`, default `256` (4-channel regs `0x0078`..`0x007e`) | writable |

Note: `V4L2_CID_HFLIP` (`0x00980914`), `V4L2_CID_VFLIP` (`0x00980915`), `V4L2_CID_CAMERA_ORIENTATION` (`0x009a0922`), and `V4L2_CID_CAMERA_SENSOR_ROTATION` (`0x009a0923`) are **all absent**.

### 2.2 Exact Kernel Driver Gap (`drivers/media/i2c/hi556.c`)

- On this machine, `ipu_bridge` binds `INT3537`, parses ACPI `_PLD` (`ipu_bridge_parse_orientation`, `ipu_bridge_parse_rotation`), and attaches secondary `software_node` `INT3537-3` to `i2c-INT3537:00`.
- Live `/sys/bus/i2c/devices/i2c-INT3537:00/physical_location/` reports: `panel=front`, `dock=no`, `lid=no`, `horizontal_position=right`, `vertical_position=center`.
- However, `hi556_check_hwcfg()` only imports/calls `__dev_fwnode`, `fwnode_graph_get_next_endpoint`, `v4l2_fwnode_endpoint_alloc_parse`, and `v4l2_fwnode_endpoint_free`.
- `hi556.ko.zst` never calls `v4l2_fwnode_device_parse()` or `v4l2_ctrl_new_fwnode_properties()`, which directly causes all three `libcamera` warnings:
  - `'hi556 3-0028': Recommended V4L2 control 0x009a0922 not supported` (`V4L2_CID_CAMERA_ORIENTATION`)
  - `'hi556 3-0028': Failed to retrieve the camera location`
  - `'hi556 3-0028': Rotation control not available, default to 0 degrees` (`V4L2_CID_CAMERA_SENSOR_ROTATION`)

### 2.3 Reference Kernel Patch (`drivers/media/i2c/hi556.c`)

Conceptual minimal fix to wire `ipu_bridge`'s fwnode orientation/rotation properties into `hi556_init_controls()` (unapplied reference; verify exact context lines against target kernel tree before building):

```c
/* In hi556_init_controls() in drivers/media/i2c/hi556.c */
struct v4l2_fwnode_device_properties props;
int ret;

/* Bump hint from 8 to 10 (adds orientation + rotation controls) */
v4l2_ctrl_handler_init(ctrl_hdlr, 10);

/* ... existing 8 controls ... */

ret = v4l2_fwnode_device_parse(&client->dev, &props);
if (ret)
	return ret;

v4l2_ctrl_new_fwnode_properties(ctrl_hdlr, &hi556_ctrl_ops, &props);
if (ctrl_hdlr->error)
	return ctrl_hdlr->error;
```

Notes:
- `v4l2_fwnode_device_parse()` follows the secondary `software_node` attached by `ipu_bridge`, so it picks up both `orientation` (`front`) and `rotation` automatically.
- `V4L2_CID_HFLIP` / `V4L2_CID_VFLIP` are optional separate additions requiring sensor image-orientation register handling and Bayer-order update (only needed if `rotation` turns out to be 180° or mirroring is desired).

---

## 3. `hi556.yaml` & `libcamera 0.7.2` Verification

- Verified `/usr/lib/libcamera/ipa/ipa_soft_simple.so` exposes `BlackLevel`, `Awb`, `Ccm`, `Adjust`, and `Agc`, and supports `blackLevel`.
- Verified `configs/camera/hi556.yaml` has no tabs and passes live `libcamera` parsing when placed under `<dir>/simple/hi556.yaml` with `LIBCAMERA_IPA_CONFIG_PATH=<dir>`:
  - `INFO IPAProxy ipa_proxy.cpp:184 Using tuning file .../simple/hi556.yaml`
  - `DEBUG IPASoft soft_simple.cpp:127 IPASoft: Tuning file version 1`
  - No `uncalibrated.yaml` fallback warning and no YAML errors.
- Confirmed `libcamera 0.7.2` does **not** ship `CameraSensorHelperHi556` (checked `strings /usr/lib/libcamera/ipa/ipa_soft_simple.so`), so this warning remains expected until upgrading `libcamera`:
  - `WARN IPASoft soft_simple.cpp:104 IPASoft: Failed to create camera sensor helper for hi556`

### 3.1 Reference `libcamera` Patch (`CameraSensorHelperHi556`)

Conceptual reference for `src/ipa/libipa/camera_sensor_helper.cpp` (verify against upstream `libcamera` series before applying):

```cpp
class CameraSensorHelperHi556 : public CameraSensorHelper
{
public:
	CameraSensorHelperHi556()
	{
		blackLevel_ = 4096; /* 64 at 10-bit (64 << 6) */
		/* Linear gain: (code + 16) / 16 => 1x..16x for code 0..240 (code = 16 * (gain - 1)).
		 * Check AnalogueGainLinear field order in the target libcamera tree
		 * (m0 = 1, c0 = 16, m1 = 0, c1 = 16). */
		gain_ = AnalogueGainLinear{ 1, 16, 0, 16 };
	}
};
REGISTER_CAMERA_SENSOR_HELPER("hi556", CameraSensorHelperHi556)
```

Also consider adding a `hi556` entry to `src/libcamera/sensor/camera_sensor_properties.cpp` (clears `No static properties available for 'hi556'` and `No sensor delays found in static properties`) once sensor delays are validated.

---

## 4. `v4l2-relayd` & Systemd Override Verification

- **`systemd-analyze verify`** on a temp copy of `v4l2-relayd@.service` + `configs/camera/v4l2-relayd-override.conf` + `configs/camera/v4l2-relayd.conf`: exited with status `0` and zero warnings/errors.
- **Sandbox device checks** (`configs/camera/v4l2-relayd-override.conf`):
  - `/proc/devices` reports `250 dma_heap` (`/dev/dma_heap/system`, `0600 root:root`), matching `DeviceAllow=char-dma_heap rw`.
  - `/dev/udmabuf` (`10:258`, `crw-rw----+ root:kvm`), matching `DeviceAllow=/dev/udmabuf rw`.
  - `LimitNPROC=infinity` overrides upstream `LimitNPROC=1` so `libcamera` SoftISP worker threads can spawn.
- **`EnvironmentFile` & `ExecStart` quoting with `!` and spaces**:
  - Verified empirically with `systemd-run --user --wait --pipe --property=EnvironmentFile=.../configs/camera/v4l2-relayd.conf` and the exact `/bin/sh -c` argument syntax from `/usr/lib/systemd/system/v4l2-relayd@.service` (both with `SPLASHSRC` unset and with `SPLASHSRC` containing spaces and `!`):
    - Argument 1: `-i`
    - Argument 2: `libcamerasrc ! video/x-raw,width=1280,height=720,framerate=30/1 ! videoconvert` (intact, no `!` expansion or word splitting)
    - Optional `-s` + full `SPLASHSRC` intact as separate arguments when set.
    - `-o` + `appsrc name=appsrc caps=video/x-raw,format=YUY2,width=1280,height=720,framerate=30/1 ! videoconvert ! v4l2sink name=v4l2sink device=/dev/<DEVICE>` intact.
  - Confirmed `v4l2-relayd 0.2.0-1` passes `-i` to `gst_parse_launch_full()` and attaches an internal `appsink` to the pipeline src pad, and both `libcamerasrc` and `videoconvert` are present (`gstreamer 1.28.10-2`).
- **Config hygiene**: Checked all files in `configs/camera/` — no usernames, home paths, or PII found.

---

## 5. `INT3537_00::privacy_led` Guidance (Indicator vs Shutter)

- Exposed at `/sys/class/leds/INT3537_00::privacy_led` via `intel_skl_int3472_discrete` (`INT3472:01`, `%s::%s_led` naming).
- Current permissions are `root:video 0664` because `/usr/lib/udev/rules.d/90-wluma-backlight.rules` sets `chgrp video` and `chmod g+w` on all `SUBSYSTEM=="leds"` nodes.
- Available kernel triggers: `[none]` only — kernel `7.3.6-arch1-1-surface` does not automatically toggle this LED when `hi556` streams.
- **Indicator only, NOT a privacy shutter**: Writing `1`/`0` to `brightness` only turns the indicator LED on/off; it does **not** cut sensor power or block the lens. Treat the physical camera privacy shutter switch as the real privacy barrier.
- **If `wluma` is ever removed** and unprivileged LED control is still desired, an explicit scoped udev rule avoids broad permissions across all LEDs:
  ```udev
  ACTION=="add", SUBSYSTEM=="leds", KERNEL=="INT3537_00::privacy_led", RUN+="/bin/chgrp video /sys/class/leds/%k/brightness", RUN+="/bin/chmod g+w /sys/class/leds/%k/brightness"
  ```
- Do **not** bind `INT3537_00::privacy_led` to `v4l2-relayd@default.service` `ExecStartPre`/`ExecStartPost`, because the relay service stays running while idle (zero clients); doing so would leave the LED misleadingly lit whenever the daemon is active.
