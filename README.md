<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/momcozy_baby_monitor/brand/dark_logo@2x.png">
    <img src="custom_components/momcozy_baby_monitor/brand/logo@2x.png" width="560" alt="Momcozy Baby Monitor for Home Assistant">
  </picture>

  <p><strong>Bring your Momcozy BM04 into Home Assistant with the account you already use.</strong></p>
  <p>No ADB, APK, device reset, local-key extraction, or Smart Life account required.</p>
</div>

<p align="center">
  <a href="https://github.com/nmehlei/ha-momcozy-baby-monitor/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/nmehlei/ha-momcozy-baby-monitor?style=flat-square&amp;color=ff8066"></a>
  <a href="https://github.com/nmehlei/ha-momcozy-baby-monitor/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/nmehlei/ha-momcozy-baby-monitor/ci.yml?branch=main&amp;style=flat-square&amp;label=tests"></a>
  <a href="https://www.home-assistant.io/"><img alt="Home Assistant 2026.8.2 or newer" src="https://img.shields.io/badge/Home%20Assistant-2026.8.2%2B-41BDF5?style=flat-square&amp;logo=home-assistant&amp;logoColor=white"></a>
  <a href="https://hacs.xyz/"><img alt="HACS custom repository" src="https://img.shields.io/badge/HACS-Custom-41BDF5?style=flat-square"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/github/license/nmehlei/ha-momcozy-baby-monitor?style=flat-square"></a>
</p>

> [!IMPORTANT]
> The BM04 allows **one live-video client at a time**. Keep **Keep connected**
> disabled (the default) if you want to move naturally between Home Assistant
> and the Momcozy app. See [Sharing the camera](#sharing-the-camera) below.

## What you get

| | Home Assistant entity | What it does |
|---|---|---|
| 📹 | **Camera** | Live video plus a cached snapshot for dashboards |
| 🏃 | **Motion** | Estimates motion from frames the integration already receives |
| 🌡️ | **Temperature** | The room temperature the camera measures |
| 🔔 | **Last event** and **Last event type** | When the camera last detected motion, sound or crying, and which |
| 💾 | **SD card**, free and used space | Whether the card is healthy and how full it is |
| 🧩 | **Firmware version** | The firmware the camera runs |
| 🎚️ | **Settings** (switches, selects and numbers) | Detection switches and sensitivities, privacy mode, night vision, recording, temperature alert and its limits, picture, speaker and lullaby settings |
| 🔄 | **Retry connection** | Starts a fresh attempt after power or network recovery |
| ↩️ | **Release session** | Immediately gives the single video session back to the Momcozy app |

The temperature, event, SD card and firmware sensors are read from the account's
device list, which is polled anyway: they update once per scan interval, need
no camera session and do not take the camera away from the Momcozy app. A
camera only gets the sensors it reports data for.

The settings are the ones the Momcozy app offers, changed the way the app
changes them: by a request to the account service, which passes it on to the
camera. That needs no camera session and also works for an account the camera
is only shared with. Each setting shows what the last poll reported, and a
change made in the app appears after the next one. Moving the camera (pan,
tilt, patrol), formatting the SD card and restarting the camera are
deliberately not offered.

The integration discovers compatible cameras automatically and groups each
BM04 into one clean Home Assistant device.

## Install with HACS

<div align="center">

[![Open your Home Assistant instance and add this repository to HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=nmehlei&repository=ha-momcozy-baby-monitor&category=integration)

</div>

1. Select the button above. If it does not open HACS, add
   `https://github.com/nmehlei/ha-momcozy-baby-monitor` under **HACS →
   Integrations → Custom repositories** and choose **Integration**.
2. Install **Momcozy Baby Monitor** in HACS.
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration**.
5. Search for **Momcozy Baby Monitor** and sign in.

### What setup asks for

| Field | Enter |
|---|---|
| Email and password | The same Momcozy account used by the mobile app |
| Country code | The account's two-letter country code, such as `DE`, `BR`, or `US` |
| Region | The Tuya service region behind the account; Europe is the default |

Camera identifiers and local keys are discovered automatically. You never need
to copy them from the app.

## Sharing the camera

The BM04 serves one video client at a time. When Home Assistant owns the
session, the Momcozy app cannot display live video, and vice versa.

The defaults are designed for sharing:

- Home Assistant connects only when a live view is requested.
- It releases the session one minute after the last viewer leaves.
- Dashboard thumbnails use the most recent cached frame and do not wake an
  idle camera.
- **Release session** hands control back to the app immediately.

Enable **Keep connected** only when instant Home Assistant video matters more
than switching to the mobile app. Enable **Wake for snapshots** only when a
fresh thumbnail is worth claiming the camera session.

## Reliability and recovery

The integration supervises the stream and reconnects after transport failures,
stalls, camera restarts, network outages, and local-key rotation. Repeated
“busy” replies are slowed down rather than hammering the camera.

| Symptom | Try this |
|---|---|
| Home Assistant keeps loading the stream | Close live view in the Momcozy app, select **Release session**, then **Retry connection** |
| The Momcozy app cannot open video | Select **Release session** in Home Assistant and leave **Keep connected** off |
| Camera was unplugged or Wi-Fi returned | Wait for automatic recovery, or select **Retry connection** for an immediate attempt |
| Home Assistant reports that a power cycle is needed | Unplug the camera for a few seconds and reconnect it; the repair disappears after video recovers |
| No camera is discovered | Confirm the camera is online and that the country code and Tuya region match the Momcozy account |

When reporting a stream problem, download the integration diagnostics from the
device page. Credentials, account details, device identifiers, and local keys
are redacted automatically.

## Privacy and architecture

Momcozy authentication returns delegated Tuya credentials. The companion
[`tuya-ipc-p2p-sdk`](https://github.com/roquerodrigo/tuya-ipc-p2p-sdk)
handles Tuya gateway login, MQTT signalling, and encrypted relay transport,
then gives JPEG frames to this integration. Home Assistant previews use those
frames directly; consumers that require H.264 receive a loopback MPEG-TS
stream encoded by Home Assistant's ffmpeg installation.

A camera that sends H.264 or H.265 instead (for example a BM04 at 1920x1080,
which sends H.265) has its own stream wrapped in MPEG-TS and passed through
untouched, at no CPU cost. Nothing is converted, so an H.265 picture shows only
where the viewer can decode H.265. Safari, the Home Assistant apps for iPhone,
iPad and Android, and Chrome or Edge on a Mac play it. Chrome, Edge and Firefox
on Windows, Linux and ChromeOS play it only where the device has a hardware
H.265 decoder (Edge and Firefox on Windows also need Microsoft's HEVC Video
Extensions), and show no picture without one. Firefox and Edge take no H.265
over WebRTC. For these cameras, snapshots are decoded from the most recent key
frame, the MJPEG preview advances once per key frame, and the motion sensor is
not available.

H.264 and H.265 cameras also send what their microphone hears, as G.711. It is
encoded as AAC while somebody is watching and carried as a second track of the
same stream, kept in step with the picture by the capture times the camera
stamps on both. Sound therefore plays wherever Home Assistant plays the
camera's stream with audio. Turn **Include audio** off in the options for a
video-only stream — with it on, anyone who can open the camera in Home
Assistant can also listen to the room. Audio is one-way: talking back through
the camera's speaker is not supported.

Video is therefore **cloud coordinated and not fully local**. Home Assistant
stores the Momcozy password in config-entry storage so it can reconnect after
a restart. The integration never logs the password and redacts credentials and
keys from diagnostics.

The release pins the SDK to an immutable commit in the maintainer's public fork
while the [upstream pull request](https://github.com/roquerodrigo/tuya-ipc-p2p-sdk/pull/14)
is reviewed. Every installation therefore receives the exact revision tested
by this project rather than a moving branch.

<details>
<summary><strong>Developer setup</strong></summary>

```bash
scripts/setup
scripts/lint
```

The lint command runs Ruff, strict mypy, and the full pytest suite with a 90%
coverage requirement. See [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow,
[SECURITY.md](SECURITY.md) for private vulnerability reports, and
[NOTICE](NOTICE) for upstream attribution.

</details>

## Project status and safety

This is an early, community-built integration focused on the **Momcozy BM04**.
Other Momcozy models are not assumed compatible. Bug reports and successful
model confirmations are welcome in [GitHub Issues](https://github.com/nmehlei/ha-momcozy-baby-monitor/issues).

> [!WARNING]
> This project is not a medical or safety device and is not a substitute for
> direct supervision. Do not make it the only way a child is monitored.

This project is unofficial and is not affiliated with, endorsed by, or
supported by Momcozy or Tuya. Momcozy and BM04 are trademarks of their
respective owners and are used only to identify compatible hardware.

Licensed under the [MIT License](LICENSE).
