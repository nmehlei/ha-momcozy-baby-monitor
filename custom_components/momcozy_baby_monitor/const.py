"""Constants for momcozy_baby_monitor."""

from __future__ import annotations

from logging import Logger, getLogger

LOGGER: Logger = getLogger(__package__)

DOMAIN = "momcozy_baby_monitor"
ATTRIBUTION = "Data provided by Momcozy and Tuya cloud services"
MANUFACTURER = "Tuya"
MODEL = "IPC camera (native P2P)"

CONF_KEEP_CONNECTED = "keep_connected"
CONF_MOTION_SENSITIVITY = "motion_sensitivity"
CONF_WAKE_ON_SNAPSHOT = "wake_on_snapshot"
CONF_INCLUDE_AUDIO = "include_audio"

DEFAULT_SCAN_INTERVAL_SECONDS = 300
MIN_SCAN_INTERVAL_SECONDS = 60

# Holding the session open means video and snapshots are ready the instant they
# are asked for. The cost is that these cameras serve one client at a time, so
# while it is on the vendor app cannot connect to them.
DEFAULT_KEEP_CONNECTED = False

# Home Assistant dashboards request camera images for thumbnails without the
# user opening the camera. Waking a cold session for those requests would take
# the device away from the vendor app, so snapshots are cache-only by default.
DEFAULT_WAKE_ON_SNAPSHOT = False

# A camera with a microphone sends audio beside its video, and a live view is
# expected to have sound. Turning it off leaves the stream video-only, for an
# installation that does not want a room's sound reachable from every dashboard.
DEFAULT_INCLUDE_AUDIO = True

# How long an on-demand session stays up after the last viewer leaves, so a
# snapshot or a quick reconnect does not pay for a whole new session.
IDLE_SHUTDOWN_SECONDS = 60

# How long a snapshot waits for a cold session before answering with whatever
# the camera last produced. Callers give up long before a full cold start, so
# it is better to answer with a stale frame and let the session finish coming
# up behind it.
SNAPSHOT_WARMUP_SECONDS = 5

# How long the MJPEG endpoint waits for a cold session to show what kind of
# stream the camera sends before it settles for the JPEG path.
MJPEG_WARMUP_SECONDS = 30

MJPEG_BOUNDARY = "tuyaipcp2pframe"
