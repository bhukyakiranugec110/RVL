"""libmpv playback controller with native wid embedding, mpv input routing, dual subs, and live DSP/shaders."""

from __future__ import annotations

import ctypes
import os
import re
from pathlib import Path
import sys
import threading
from collections import deque
import time
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from rvl import __version__
from rvl.config.settings import AppConfig, apply_output_profile_to_audio
from rvl.engine.dll_loader import get_portable_data_dir, get_resource_path, is_portable_mode, prepare_mpv_environment
from rvl.engine.audiophile import (
    DSD_CODEC_PREFIXES,
    VOLUME_LABEL,
    SoundPath,
    build_sound_path,
    dsd_direct_wanted,
    effective_peq_preamp,
    gain_to_linear,
    is_audiophile_active,
    is_unity,
    normalize_peq_bands,
    peq_is_active,
    volume_gain_db,
)
from rvl.engine.dac_probe import DacCaps, probe_dac, read_windows_volume_db
from rvl.engine.display_profiler import DisplayCapabilities, PANEL_CLASS_SHORT, query_display_capabilities
from rvl.engine.crop_detect import CropDetectWorker, make_crop_file_cache_key
from rvl.engine.disc_utils import find_matching_subtitles
from rvl.engine.option_mapper import (
    apply_quality_profile_to_config,
    build_mpv_options,
    compute_video_crop_rect,
    is_4k_uhd_source,
    is_crop_ratio_matching_shape,
    plan_driver_upscale,
    playback_load_level,
    scale_crop_rect,
    should_bypass_upscaling_shaders,
)
from rvl.engine.subtitle_utils import prepare_subtitle_for_mpv
from rvl.engine.track_formatter import (
    StreamProbeWorker,
    _extract_bps,
    _extract_sample_rate,
    extract_audio_bit_depth,
    format_audio_track_label,
    format_collapsed_status_badge,
    format_compact_audio_track_badge,
    format_resolution_bucket,
    format_sample_rate_khz,
    is_lossless_audio_codec,
    resolve_hdr_display_state,
)
from rvl.engine.bluetooth_codec import CodecReading, describe_output, read_alternative_driver
from rvl.engine.win32_display import (
    AudioEndpointInfo,
    HardwareBrightnessManager,
    RefreshRateManager,
    WindowsHdrInfo,
    active_gpu_adapter,
    driver_upscaler_of,
    enumerate_gpu_adapters,
    get_display_resolution,
    is_integrated_adapter,
    query_active_audio_endpoint_info,
    query_windows_hdr_info,
)
from rvl.playlist.item import PlaylistItem, normalize_local_target

prepare_mpv_environment()
import mpv  # noqa: E402


def _map_audio_format_bit_depth(fmt: str, fallback: int = 0) -> int:
    """Map mpv audio-out-params['format'] string to output bit depth."""
    f = (fmt or "").strip().lower()
    if not f or f == "-":
        return fallback
    if f in ("u8", "u8p"):
        return 8
    if f in ("s16", "s16p"):
        return 16
    if f in ("s24", "s24p"):
        return 24
    if f in ("s32", "s32p", "float", "flt", "fltp", "dbl", "dblp", "floatp"):
        return 32
    if f.startswith("spdif"):
        return 16
    return fallback


class _AudioEndpointPollSignals(QObject):
    ready = Signal(object)  # AudioEndpointInfo


class _AudioEndpointPollWorker(QRunnable):
    """Background CoreAudio endpoint query worker so COM polling never stalls the UI thread."""

    def __init__(self, preferred_device: str) -> None:
        super().__init__()
        self.preferred_device = preferred_device
        self.signals = _AudioEndpointPollSignals()

    def run(self) -> None:
        try:
            ep = query_active_audio_endpoint_info(self.preferred_device)
        except Exception:
            ep = AudioEndpointInfo()
        self.signals.ready.emit(ep)


def _sample_win32_proc_sys() -> dict[str, Any]:
    """Read lightweight process RAM/CPU times and system RAM via kernel32 (zero external deps)."""
    out: dict[str, Any] = {
        "pid": os.getpid(),
        "proc_ws_mb": 0.0,
        "proc_private_mb": 0.0,
        "proc_peak_ws_mb": 0.0,
        "cpu_100ns": None,
        "sys_ram_used_gb": 0.0,
        "sys_ram_total_gb": 0.0,
        "sys_ram_pct": 0.0,
    }
    if sys.platform != "win32":
        return out
    try:
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h_proc = ctypes.c_void_p(-1)

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = _PMC()
        pmc.cb = ctypes.sizeof(pmc)
        if k32.K32GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):
            out["proc_ws_mb"] = pmc.WorkingSetSize / 1048576.0
            out["proc_private_mb"] = pmc.PagefileUsage / 1048576.0
            out["proc_peak_ws_mb"] = pmc.PeakWorkingSetSize / 1048576.0

        class _FILETIME(ctypes.Structure):
            _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

        ft_c, ft_e, ft_k, ft_u = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        if k32.GetProcessTimes(h_proc, ctypes.byref(ft_c), ctypes.byref(ft_e), ctypes.byref(ft_k), ctypes.byref(ft_u)):
            k_100 = (int(ft_k.hi) << 32) | int(ft_k.lo)
            u_100 = (int(ft_u.hi) << 32) | int(ft_u.lo)
            out["cpu_100ns"] = k_100 + u_100

        class _MEMSTAT(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        ms = _MEMSTAT()
        ms.dwLength = ctypes.sizeof(ms)
        if k32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            total = float(ms.ullTotalPhys)
            avail = float(ms.ullAvailPhys)
            out["sys_ram_total_gb"] = total / (1024.0 ** 3)
            out["sys_ram_used_gb"] = max(0.0, total - avail) / (1024.0 ** 3)
            out["sys_ram_pct"] = float(ms.dwMemoryLoad)
    except Exception:
        pass
    return out


class MpvController(QObject):
    """Wraps python-mpv with strict local-only security, Qt main-thread signals, and mpv input routing."""

    position_changed = Signal(float)
    duration_changed = Signal(float)
    paused_changed = Signal(bool)
    idle_changed = Signal(bool)
    eof_reached = Signal(str)
    tracks_changed = Signal(list)
    chapters_changed = Signal(list)
    chapter_changed = Signal(int)
    metadata_changed = Signal(dict)
    media_title_changed = Signal(str)
    video_params_changed = Signal(dict)
    audio_params_changed = Signal(dict)
    hwdec_changed = Signal(str)
    file_loaded = Signal()
    error_occurred = Signal(str)
    renderer_fallback_notice = Signal(str)
    driver_upscale_changed = Signal()
    input_action_triggered = Signal(str)
    mouse_moved_over_video = Signal(int, int, bool)  # x, y, button_down
    stream_info_ready = Signal(object)
    audio_endpoint_changed = Signal(object)  # AudioEndpointInfo
    crop_detected = Signal(object)  # (x, y, w, h) | None
    sub_visibility_changed = Signal(bool)
    stats_updated = Signal(dict)
    stats_toggled = Signal(bool)

    _raw_prop_signal = Signal(str, object)
    _raw_event_signal = Signal(dict)
    _raw_input_signal = Signal(str)

    def __init__(self, wid: int, config: AppConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.wid = int(wid)
        self.config = config
        self.shaders_dir = get_resource_path("shaders")
        self.stats_visible = False
        self._refresh_mgr = RefreshRateManager()
        self._brightness_mgr = HardwareBrightnessManager()
        self._is_shutdown = False
        self._current_item: PlaylistItem | None = None
        self._suppress_eof_until_load = False
        self._is_audio_only = False
        self._is_hdr_content = False
        self._video_width = 0
        self._video_height = 0
        self._video_par = 1.0
        self._awaiting_video_params = False
        self._input_audio_channels = 0
        self._static_lufs_trim_db = 0.0
        self._audio_endpoint_info: AudioEndpointInfo = query_active_audio_endpoint_info(config.audio.device)
        self._last_endpoint_id = self._audio_endpoint_info.device_id
        self._last_endpoint_query_device = config.audio.device
        self._cached_hdr_info: WindowsHdrInfo = WindowsHdrInfo(False, False, False, False, 80.0)
        self._cached_display_resolution: tuple[int, int] = (0, 0)
        self._cached_display_caps: DisplayCapabilities = DisplayCapabilities()
        self._source_fps: float = 0.0
        self.refresh_display_telemetry()
        self._is_integrated_gpu = False
        self._gpu_name = ""
        self._gpu_frame_ms = 0.0
        self._gpu_time_thread: threading.Thread | None = None
        self._load_levels: dict[tuple, int] = {}  # learned this session, see _watch_load
        self._load_last_drops: int | None = None
        self._load_recent: deque[int] = deque(maxlen=6)  # frames missed in each of the last seconds
        self._load_quiet_until = 0.0
        self.drawn_size = (0, 0)  # what mpv draws now; it reports this itself, as asking would wait for a busy GPU
        self.video_kind = ""  # "movie", "series", "anime", "short" or "": what the main window recognised
        self._driver_vendor = ""  # driver AI upscaler of the GPU that draws: "nvidia" (RTX), "intel" or ""
        self._driver_scale = 0.0
        self._driver_vf: list[str] = []
        self._driver_still = False  # AI upscaler swapped for the driver's plain one, see _enter_driver_still
        self._is_paused = False
        self._step_until = 0.0
        self._pending_step: Any = None
        self._crop_checks = 0
        self._crop_timer = QTimer(self)
        self._crop_timer.setInterval(50)
        self._crop_timer.timeout.connect(self._check_crop)
        self._driver_resume_timer = QTimer(self)
        self._driver_resume_timer.setSingleShot(True)
        self._driver_resume_timer.setInterval(150)
        self._driver_resume_timer.timeout.connect(self._leave_driver_still)
        self._driver_refused: set[str] = set()  # "upscale" / "hdr" once the driver said no
        self._hdr_source: tuple[bool, float] = (False, 1000.0)
        self._frost_on = False
        self._frost_opts: dict[str, str] = {"fg_count": "0"}
        self._note_active_gpu(config)
        self._dac_caps = DacCaps()
        self._exclusive_blocked_id: str | None = None  # device that refused exclusive mode this session
        self._dsd_blocked_id: str | None = None
        self._output_step_down_at = -10.0
        self._windows_gain_db = 0.0
        self._windows_volume_timer = QTimer(self)
        self._windows_volume_timer.setInterval(400)
        self._windows_volume_timer.timeout.connect(self._follow_windows_volume)
        self._endpoint_poll_in_flight = False
        self._active_endpoint_worker: _AudioEndpointPollWorker | None = None
        self._last_applied_opts: dict[str, Any] = {}
        self._fs_transitioning = False
        self._pending_apply_config = False
        self._applying_config = False
        self._bound_mpv_keys: list[str] = []
        self._mouse_down = False
        self._stream_probe_cache: dict[str, dict[int, dict[str, Any]]] = {}
        self._active_probe_workers: list[StreamProbeWorker] = []
        self._crop_detect_cache: dict[str, tuple[int, int, int, int] | None] = {}
        self._crop_detect_gen: int = 0
        self._crop_detect_cancel: threading.Event | None = None
        self._active_crop_file_key: str = ""
        self._active_picture_rect: tuple[int, int, int, int] | None = None
        self._crop_detect_in_flight: bool = False
        self._active_crop_worker: CropDetectWorker | None = None
        self._pending_auto_bars_osd: bool = False

        self._last_time_pos_emit_ts: float = 0.0
        self._last_time_pos_val: float = -1.0
        self._last_mouse_pos_emit_ts: float = 0.0
        self._last_mouse_hover: bool | None = None
        self._cached_speed: float = 1.0
        self._status_popup_open: bool = False
        self._proc_start_monotonic: float = time.monotonic()
        self._last_cpu_100ns: int | None = None
        self._last_cpu_wall: float = 0.0
        self._last_cpu_pct: float = 0.0
        self._cached_engine_versions: dict[str, str] | None = None
        self._raw_prop_signal.connect(self._on_prop_main_thread)
        self._raw_event_signal.connect(self._on_event_main_thread)
        self._raw_input_signal.connect(self._on_input_main_thread)

        self.player = self._create_mpv_with_fallback()
        self._bind_observers()
        self.apply_config(self.config, initial=True)
        self.sync_input_bindings(self.config)

        self._load_timer = QTimer(self)
        self._load_timer.setInterval(1000)
        self._load_timer.timeout.connect(self._watch_load)
        self._load_timer.start()

        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(500)
        self._stats_timer.timeout.connect(self._render_stats_overlay)

        self._endpoint_timer = QTimer(self)
        self._endpoint_timer.setInterval(2000)
        self._endpoint_timer.timeout.connect(self._poll_audio_endpoint)
        self._endpoint_timer.start()

    def _create_mpv_with_fallback(self) -> mpv.MPV:
        """Initialize libmpv embedded in native child wid; fallback if gpu-next or d3d11 fails."""
        attempts = [
            ("gpu-next", self.config.video.gpu_api or "d3d11"),
            ("gpu-next", "vulkan"),
            ("gpu", "d3d11"),
        ]
        last_err: Exception | None = None
        for idx, (vo_name, gpu_api) in enumerate(attempts):
            try:
                kwargs: dict[str, Any] = {
                    "wid": str(self.wid),
                    "vo": vo_name,
                    "gpu_api": gpu_api,
                    "ytdl": False,
                    "config": False,
                    "load_scripts": False,
                    "load_unsafe_playlists": False,
                    "load_osd_console": False,
                    "idle": True,
                    "keep_open": "yes",
                    "input_default_bindings": False,
                    "input_vo_keyboard": False,
                    "input_cursor": True,
                    "input_cursor_passthrough": False,
                    "input_builtin_drag_and_drop": False,
                    "cursor_autohide": "no",
                    "osc": False,
                    "osd_level": 1,
                    "osd_font": "Segoe UI",
                    "osd_font_size": 28,
                    "volume_max": 200.0,
                    "d3d11_flip": True,
                    "swapchain_depth": 3,
                    "gpu_shader_cache": True,
                    "log_handler": self._on_mpv_log,
                }
                try:
                    cache_base = get_portable_data_dir() if is_portable_mode() else (
                        Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "RVL"
                    )
                    shader_cache_dir = cache_base / "shader_cache"
                    shader_cache_dir.mkdir(parents=True, exist_ok=True)
                    kwargs["gpu_shader_cache_dir"] = str(shader_cache_dir)
                except Exception:
                    pass
                if self.config.video.gpu_adapter:
                    if gpu_api == "d3d11":
                        kwargs["d3d11_adapter"] = self.config.video.gpu_adapter
                    elif gpu_api == "vulkan":
                        kwargs["vulkan_device"] = self.config.video.gpu_adapter
                instance = mpv.MPV(**kwargs)
                self._active_gpu_api = gpu_api if vo_name == "gpu-next" else ""
                instance["demuxer-lavf-o"] = {"protocol_whitelist": "file,crypto,data,pipe,fd,bluray,dvd,dshow"}
                instance["stream-lavf-o"] = {"protocol_whitelist": "file,crypto,data,pipe,fd,bluray,dvd,dshow"}
                if idx > 0:
                    self.renderer_fallback_notice.emit(
                        f"Renderer fell back to vo={vo_name}, gpu-api={gpu_api}."
                    )
                return instance
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"Failed to initialize libmpv playback engine: {last_err}")

    def _on_mpv_log(self, loglevel: str, component: str, message: str) -> None:
        if loglevel in ("fatal", "error"):
            msg = message.strip()
            if msg:
                self._raw_event_signal.emit({"event": "rvl-log-error", "component": component, "text": msg})
        elif loglevel == "warn" and "d3d11vpp" in component:
            self._raw_event_signal.emit({"event": "rvl-driver-refused", "text": message.strip()})

    def _bind_observers(self) -> None:
        observed = (
            "time-pos",
            "duration",
            "pause",
            "idle-active",
            "track-list",
            "chapter-list",
            "chapter",
            "metadata",
            "media-title",
            "video-params",
            "audio-params",
            "aid",
            "hwdec-current",
            "speed",
            "mouse-pos",
        )
        def _throttled_prop_cb(name: str, value: Any) -> None:
            if name == "time-pos":
                now = time.monotonic()
                v = float(value) if value is not None else 0.0
                if (
                    (now - self._last_time_pos_emit_ts) < 0.033
                    and abs(v - self._last_time_pos_val) < 0.25
                    and v > 0.05
                ):
                    return
                self._last_time_pos_emit_ts = now
                self._last_time_pos_val = v
            elif name == "mouse-pos":
                now = time.monotonic()
                hov = bool(value.get("hover")) if isinstance(value, dict) else None
                if hov == self._last_mouse_hover and (now - self._last_mouse_pos_emit_ts) < 0.025:
                    return
                self._last_mouse_hover = hov
                self._last_mouse_pos_emit_ts = now
            self._raw_prop_signal.emit(name, value)

        for prop_name in observed:
            self.player.observe_property(prop_name, _throttled_prop_cb)

        def _drawn_size_cb(_name: str, od: Any) -> None:
            if isinstance(od, dict):
                self.drawn_size = int(od.get("w") or 0), int(od.get("h") or 0)

        self.player.observe_property("osd-dimensions", _drawn_size_cb)

        @self.player.event_callback("file-loaded", "end-file", "audio-reconfig", "video-reconfig", "seek", "playback-restart")
        def _on_event(event: Any) -> None:
            try:
                ev = event.as_dict() if hasattr(event, "as_dict") else dict(event)
            except Exception:
                return
            self._raw_event_signal.emit(ev)

        @self.player.message_handler("rvl-input")
        def _handle_rvl_input(*args: Any) -> None:
            self._on_rvl_input(*args)

    @staticmethod
    def _decode_mpv_text(raw: Any, default: str = "") -> str:
        if raw is None:
            return default
        if isinstance(raw, (bytes, bytearray)):
            return raw.decode("utf-8", errors="replace")
        return str(raw)

    def _on_rvl_input(self, *args: Any) -> None:
        if not args:
            return
        token = self._decode_mpv_text(args[0])
        self._raw_input_signal.emit(token)

    def sync_input_bindings(self, cfg: AppConfig) -> None:
        """Clear any previously bound mpv keys; Qt owns all key, mouse, and wheel bindings."""
        for key in self._bound_mpv_keys:
            try:
                self.player.command("keybind", key, "ignore")
            except Exception:
                pass
        self._bound_mpv_keys.clear()

    def _on_input_main_thread(self, token: str) -> None:
        if token == "mouse_left_click":
            action_id = self.config.mouse_bindings.get("MBTN_LEFT", "none")
            if action_id and action_id != "none":
                self.input_action_triggered.emit(action_id)
            return
        if token.startswith("action:"):
            self.input_action_triggered.emit(token[7:])

    def _on_prop_main_thread(self, name: str, value: Any) -> None:
        if self._is_shutdown:
            return
        if name == "time-pos":
            self.position_changed.emit(float(value) if value is not None else 0.0)
        elif name == "duration":
            self.duration_changed.emit(float(value) if value is not None else 0.0)
        elif name == "pause":
            self._is_paused = bool(value)
            if self._driver_still and not self._is_paused:
                self._driver_resume_timer.start()  # not at once: stepping a frame also unpauses for a moment
            self.paused_changed.emit(bool(value))
        elif name == "idle-active":
            self.idle_changed.emit(bool(value))
        elif name == "track-list":
            self.tracks_changed.emit(list(value) if isinstance(value, list) else [])
        elif name == "chapter-list":
            self.chapters_changed.emit(list(value) if isinstance(value, list) else [])
        elif name == "chapter":
            self.chapter_changed.emit(int(value) if value is not None else -1)
        elif name == "metadata":
            self.metadata_changed.emit(dict(value) if isinstance(value, dict) else {})
        elif name == "media-title":
            self.media_title_changed.emit(str(value or ""))
        elif name == "video-params":
            vp = dict(value) if isinstance(value, dict) else {}
            self._note_hdr_source(vp)
            hdr_now = self._is_hdr_video_params(vp)
            vw = int(vp.get("w") or 0)
            vh = int(vp.get("h") or 0)
            if vw <= 0 or vh <= 0:
                # mpv empties this for a moment when the picture restarts. Treating that as "SDR video" made HDR flash dark.
                self.video_params_changed.emit(vp)
                return
            try:
                vpar = float(vp.get("par") or 1.0)
            except (TypeError, ValueError):
                vpar = 1.0
            if not (0.2 <= vpar <= 5.0):
                vpar = 1.0
            was_awaiting = bool(self._awaiting_video_params)
            if vw > 0 and vh > 0:
                self._awaiting_video_params = False
            if (
                was_awaiting
                or hdr_now != self._is_hdr_content
                or (vw > 0 and vh > 0 and (vw != self._video_width or vh != self._video_height))
                or abs(vpar - self._video_par) > 0.01
            ):
                self._is_hdr_content = hdr_now
                if vw > 0 and vh > 0:
                    self._video_width = vw
                    self._video_height = vh
                    self._video_par = vpar
                self.apply_config(self.config)
            self.video_params_changed.emit(vp)
        elif name == "audio-params":
            ap = dict(value) if isinstance(value, dict) else {}
            ch = int(ap.get("channel-count") or 0)
            if ch > 0 and ch != self._input_audio_channels:
                self._input_audio_channels = ch
                self.apply_config(self.config)
            self.audio_params_changed.emit(ap)
        elif name == "aid":
            self._sync_input_audio_channels()
        elif name == "hwdec-current":
            self.hwdec_changed.emit(str(value or "none"))
        elif name == "speed":
            try:
                self._cached_speed = float(value or 1.0)
            except (TypeError, ValueError):
                pass
        elif name == "mouse-pos" and isinstance(value, dict):
            if value.get("hover"):
                down = (
                    bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
                    if sys.platform == "win32"
                    else self._mouse_down
                )
                self._mouse_down = down
                self.mouse_moved_over_video.emit(
                    int(value.get("x", 0)),
                    int(value.get("y", 0)),
                    down,
                )

    def _on_event_main_thread(self, ev: dict[str, Any]) -> None:
        if self._is_shutdown:
            return
        ev_name = self._decode_mpv_text(ev.get("event"), "")
        if ev_name == "file-loaded":
            self._suppress_eof_until_load = False
            vp = self.get_prop("video-params", {})
            need_reapply = bool(self._awaiting_video_params)
            if isinstance(vp, dict) and vp:
                self._note_hdr_source(vp)
                hdr_now = self._is_hdr_video_params(vp)
                vw = int(vp.get("w") or 0)
                vh = int(vp.get("h") or 0)
                try:
                    vpar = float(vp.get("par") or 1.0)
                except (TypeError, ValueError):
                    vpar = 1.0
                if not (0.2 <= vpar <= 5.0):
                    vpar = 1.0
                if vw > 0 and vh > 0:
                    self._awaiting_video_params = False
                if hdr_now != self._is_hdr_content:
                    self._is_hdr_content = hdr_now
                    need_reapply = True
                if vw > 0 and vh > 0 and (vw != self._video_width or vh != self._video_height):
                    self._video_width = vw
                    self._video_height = vh
                    need_reapply = True
                if abs(vpar - self._video_par) > 0.01:
                    self._video_par = vpar
                    need_reapply = True
            else:
                self._awaiting_video_params = False
            ap = self.get_prop("audio-params", {})
            if isinstance(ap, dict) and ap:
                ch_now = int(ap.get("channel-count") or 0)
                if ch_now != self._input_audio_channels:
                    self._input_audio_channels = ch_now
                    need_reapply = True
            try:
                fps_now = float(self.get_prop("container-fps") or 0.0)
            except (TypeError, ValueError):
                fps_now = 0.0
            if fps_now > 1.0 and abs(fps_now - self._source_fps) > 0.05:
                self._source_fps = fps_now
                need_reapply = True
            if need_reapply:
                self.apply_config(self.config)
            self._maybe_start_crop_detect()
            self.refresh_display_telemetry()
            self._maybe_match_refresh_rate()
            self._apply_hardware_brightness()
            self.file_loaded.emit()
            if self.stats_visible:
                self._render_stats_overlay()
        elif ev_name == "audio-reconfig":
            self._sync_input_audio_channels()
        elif ev_name == "end-file":
            reason = self._decode_mpv_text(ev.get("reason"), "eof")
            if reason == "error":
                err_txt = self._decode_mpv_text(ev.get("file_error"), "") or "Failed to play media file."
                self.error_occurred.emit(err_txt)
            if not self._suppress_eof_until_load:
                self.eof_reached.emit(reason)
        elif ev_name == "seek":
            self._load_quiet_until = time.monotonic() + 2.0  # frames are skipped on purpose here
            self._enter_driver_still()
        elif ev_name == "playback-restart":
            self._run_pending_step()
        elif ev_name == "video-reconfig":
            self._watch_crop()
        elif ev_name == "rvl-driver-refused":
            self._on_driver_refused(self._decode_mpv_text(ev.get("text"), ""))
        elif ev_name == "rvl-log-error":
            text = self._decode_mpv_text(ev.get("text"), "")
            comp = self._decode_mpv_text(ev.get("component"), "")
            low_t = text.lower()
            low_c = comp.lower()
            if "glsl" in low_c or "shader" in low_t or low_c == "vo" or low_c.startswith("vo/"):
                if self.get_prop("glsl-shaders", []):
                    self.set_prop("glsl-shaders", [])
                    self.renderer_fallback_notice.emit(
                        f"Shader/renderer error ({text}); cleared GLSL shaders automatically."
                    )
            elif "passthrough format unsupported" in low_t and self.is_audiophile_active():
                self._handle_audiophile_output_error(text)  # mpv stalls here unless DSD direct is switched off
            elif (
                (
                    "ao/wasapi" in low_c
                    or "wasapi" in low_t
                    or "audclnt" in low_t
                    or "initialize audio device" in low_t
                    or ("audio device" in low_t and ("failed" in low_t or "error" in low_t or "unsupported" in low_t))
                )
                and any(
                    kw in low_t
                    for kw in (
                        "exclusive",
                        "audclnt",
                        "failed",
                        "initialize",
                        "unsupported",
                        "in use",
                        "cannot open",
                        "not found",
                        "denied",
                        "error",
                        "format",
                    )
                )
            ):
                if self.is_audiophile_active() and self._handle_audiophile_output_error(text):
                    return
                changed = False
                if self.config.audio.wasapi_exclusive or self.get_prop("audio-exclusive", False):
                    self.config.audio.wasapi_exclusive = False
                    changed = True
                if self.config.audio.hdmi_passthrough or self.get_prop("audio-spdif", ""):
                    self.config.audio.hdmi_passthrough = False
                    changed = True
                if self.config.audio.bit_perfect:
                    self.config.audio.bit_perfect = False
                    changed = True
                if self.config.video.profile == "bit_perfect":
                    apply_quality_profile_to_config(self.config, "high_quality")
                    changed = True
                if changed:
                    self.apply_config(self.config)
                    try:
                        self.player.command("ao-reload")
                    except Exception:
                        pass
                    self.renderer_fallback_notice.emit(
                        f"WASAPI Exclusive/Passthrough unsupported by current audio device ({text}); switched to Shared DSP mode."
                    )
                elif self.config.audio.device not in ("", "auto"):
                    self.config.audio.device = "auto"
                    self.set_prop("audio-device", "auto")
                    try:
                        self.player.command("ao-reload")
                    except Exception:
                        pass
                    self.renderer_fallback_notice.emit(
                        f"Selected audio device failed ({text}); reverted to Auto output device."
                    )

    @staticmethod
    def _is_hdr_video_params(vp: dict[str, Any]) -> bool:
        if not isinstance(vp, dict) or not vp:
            return False
        gamma = str(vp.get("gamma", "")).lower()
        prim = str(vp.get("primaries", "")).lower()
        cm = str(vp.get("colormatrix", "")).lower()
        return gamma in ("pq", "hlg", "st2084", "arib-std-b67") or "2020" in prim or "dolbyvision" in cm

    def _maybe_match_refresh_rate(self) -> None:
        if not self.config.video.auto_refresh_rate:
            return
        fps = self.get_prop("container-fps") or self.get_prop("estimated-vf-fps") or 0.0
        try:
            fps_val = float(fps)
        except (TypeError, ValueError):
            fps_val = 0.0
        if fps_val > 1.0:
            hz = self._refresh_mgr.match_fps(self.wid, fps_val)
            if hz:
                self.show_osd(f"Display refresh rate: {hz} Hz")

    def get_prop(self, name: str, default: Any = None) -> Any:
        try:
            val = self.player._get_property(name)
            return default if val is None else val
        except Exception:
            return default

    @staticmethod
    def _copy_opt_val(val: Any) -> Any:
        if isinstance(val, list):
            return list(val)
        if isinstance(val, dict):
            return dict(val)
        return val

    @staticmethod
    def _normalize_prop_val(name: str, val: Any) -> Any:
        if name in ("af", "vf") and isinstance(val, list):
            return ",".join(str(x) for x in val if x)
        return val

    @staticmethod
    def _opts_equal(a: Any, b: Any) -> bool:
        if isinstance(a, bool) != isinstance(b, bool):
            return False
        return a == b

    def set_transitioning(self, active: bool) -> None:
        self._fs_transitioning = bool(active)
        if not self._fs_transitioning and self._pending_apply_config:
            self._pending_apply_config = False
            self.apply_config(self.config)

    def set_prop(self, name: str, value: Any) -> bool:
        if self._is_shutdown:
            return False
        try:
            if name in ("af", "vf") and isinstance(value, list):
                value = ",".join(str(x) for x in value if x)
            self.player[name] = value
            self._last_applied_opts[name] = self._copy_opt_val(value)
            if name == "aid":
                self._sync_input_audio_channels()
            elif name == "speed":
                try:
                    self._cached_speed = float(value or 1.0)
                except (TypeError, ValueError):
                    pass
            elif name == "audio-device" and not self._applying_config:
                self.config.audio.device = str(value or "auto")
                self.get_audio_endpoint_info()
            return True
        except Exception as exc:
            if self._is_shutdown:
                return False
            if name == "glsl-shaders" and value:
                try:
                    self.player["glsl-shaders"] = []
                    self._last_applied_opts["glsl-shaders"] = []
                except Exception:
                    pass
                self.renderer_fallback_notice.emit(
                    f"Failed to load GLSL shaders ({exc}); reverted to built-in scaler."
                )
            elif name == "image-lut" and value:
                try:
                    self.player["image-lut"] = ""
                    self._last_applied_opts["image-lut"] = ""
                except Exception:
                    pass
                self.renderer_fallback_notice.emit(f"Failed to load 3D LUT ({exc}); cleared LUT.")
            return False

    def set_audio_only_state(self, is_audio: bool) -> None:
        if self._is_audio_only != is_audio:
            self._is_audio_only = is_audio
            self.apply_config(self.config)

    # ---------------- Audiophile Mode ----------------

    def is_audiophile_active(self) -> bool:
        """True while the neutral chain is in charge of the current file."""
        return is_audiophile_active(self.config, self._is_audio_only)

    def dac_caps(self, refresh: bool = False) -> DacCaps:
        """Exclusive formats of the active output device (silent query, cached per device)."""
        ep = self._audio_endpoint_info
        if refresh or not self._dac_caps.checked or self._dac_caps.device_id != ep.device_id:
            self._dac_caps = probe_dac(ep.device_id, ep.friendly_name)
        return self._dac_caps

    def retry_audiophile_output(self) -> None:
        """Forget earlier refusals, so the next apply tries exclusive mode and DSD direct again."""
        self._exclusive_blocked_id = None
        self._dsd_blocked_id = None

    def _audiophile_exclusive_wanted(self) -> bool:
        ep = self._audio_endpoint_info
        return bool(
            self.is_audiophile_active()
            and self.config.audio.audiophile_exclusive
            and not ep.is_bluetooth
            and self._exclusive_blocked_id != ep.device_id
        )

    def _sync_windows_gain(self) -> float:
        """Exclusive mode bypasses the Windows slider on devices without their own volume: RVL applies it instead."""
        gain = 0.0
        follow = self._audiophile_exclusive_wanted() and not self.dac_caps().hardware_volume
        if follow:
            level = read_windows_volume_db(self._audio_endpoint_info.device_id)
            if level is not None:
                gain = -150.0 if level[1] else min(0.0, level[0])
        if follow != self._windows_volume_timer.isActive():
            self._windows_volume_timer.start() if follow else self._windows_volume_timer.stop()
        self._windows_gain_db = gain
        return gain

    def _follow_windows_volume(self) -> None:
        if self._is_shutdown:
            self._windows_volume_timer.stop()
            return
        before = self._windows_gain_db
        if abs(self._sync_windows_gain() - before) > 0.05:
            self._apply_audiophile_volume()

    def _apply_audiophile_volume(self) -> None:
        """Move the 64-bit volume without rebuilding the chain; rebuild only when crossing exactly 100%."""
        gain = volume_gain_db(self.config.audio.volume, self._windows_gain_db)
        has_filter = f"@{VOLUME_LABEL}:" in str(self._last_applied_opts.get("af", ""))
        if has_filter and not is_unity(gain):
            try:
                self.player.command("af-command", VOLUME_LABEL, "volume", f"{gain_to_linear(gain):.8f}", "volume")
                # The running filter has moved on: make sure the next full apply compares against the truth
                self._last_applied_opts["af"] = self._normalize_prop_val("af", self._audiophile_af())
                return
            except Exception:
                pass
        self.apply_config(self.config)

    def _audiophile_af(self) -> list[str]:
        from rvl.engine.audiophile import build_audiophile_filters

        return build_audiophile_filters(self.config, self._windows_gain_db)

    def _handle_audiophile_output_error(self, text: str) -> bool:
        """Keep Audiophile Mode on and step down one level: DSD direct -> PCM, exclusive -> shared."""
        dev = self._audio_endpoint_info.device_id
        if self.get_prop("audio-spdif", ""):
            self._dsd_blocked_id = dev
            msg = "DSD direct was refused by the DAC; playing DSD as PCM instead."
        elif self._audiophile_exclusive_wanted():
            self._exclusive_blocked_id = dev
            msg = "The DAC can't be used exclusively right now (another app may have it); playing through Windows instead."
        else:
            # Late messages from an attempt that was already replaced
            return time.monotonic() - self._output_step_down_at < 3.0
        self._output_step_down_at = time.monotonic()
        self.apply_config(self.config)
        try:
            self.player.command("ao-reload")
        except Exception:
            pass
        self.renderer_fallback_notice.emit(msg)
        return True

    def get_sound_path(self) -> SoundPath:
        """Live, honest description of the path from file to device."""
        if self._current_item is None or self._is_shutdown or bool(self.get_prop("idle-active", True)):
            return build_sound_path({"playing": False})
        a = self.config.audio
        in_ap = self.get_prop("audio-params", {}) or {}
        out_ap = self.get_prop("audio-out-params", {}) or {}
        track = next(
            (t for t in (self.get_prop("track-list", []) or []) if t.get("type") == "audio" and t.get("selected")), {}
        )
        if not track:
            return build_sound_path({"playing": False})
        ff = self.get_ff_stream_for_track(track)
        codec = str((ff or {}).get("codec_name") or track.get("codec") or "").lower()
        is_dsd = codec.startswith(DSD_CODEC_PREFIXES)
        if a.bit_perfect or self.config.video.profile == "bit_perfect":
            mode = "bit_perfect"
        else:
            mode = "audiophile" if self.is_audiophile_active() else "standard"
        peq_on = mode == "audiophile" and peq_is_active(a)
        has_rg = any(str(k).startswith("replaygain") for k in track) and str(self.get_prop("replaygain", "no")) != "no"
        softvol = float(self.get_prop("volume", 100.0) or 0.0)
        gain = volume_gain_db(a.volume, self._windows_gain_db) if mode == "audiophile" else volume_gain_db(softvol)
        src_rate = int(track.get("demux-samplerate") or _extract_sample_rate(track, ff) or 0)
        dec_rate = int(in_ap.get("samplerate") or 0)
        if is_dsd:
            # Demuxers report DSD as 1-byte samples; turn that into the real 1-bit rate
            byte_rate = src_rate if src_rate and src_rate < 1_000_000 else 0
            src_rate = byte_rate * 8 if byte_rate else (src_rate or dec_rate * 8)
        short = {"dsd_lsbf": "DSF", "dsd_lsbf_planar": "DSF", "dsd_msbf": "DFF", "dsd_msbf_planar": "DFF", "dst": "DST"}
        return build_sound_path(
            {
                "playing": True,
                "mode": mode,
                "codec": short.get(codec, codec.replace("pcm_", "PCM ")),
                "lossless": is_dsd or is_lossless_audio_codec(codec),
                "is_dsd": is_dsd,
                "src_bits": extract_audio_bit_depth(track, ff, in_ap),
                "src_rate": src_rate or dec_rate,
                "dec_format": in_ap.get("format"),
                "dec_rate": dec_rate,
                "in_channels": int(in_ap.get("channel-count") or 0),
                "out_format": out_ap.get("format"),
                "out_rate": int(out_ap.get("samplerate") or 0),
                "out_channels": int(out_ap.get("channel-count") or 0),
                "ao": str(self.get_prop("current-ao", "") or ""),
                "exclusive": bool(self.get_prop("audio-exclusive", False)),
                "effects": self.get_active_af_count() if mode == "standard" else 0,
                "peq_on": peq_on,
                "peq_bands": sum(1 for b in normalize_peq_bands(a.peq_bands) if b["on"]) if peq_on else 0,
                "peq_preamp": effective_peq_preamp(a) if peq_on else 0.0,
                "replaygain": str(self.get_prop("replaygain", "no")) if has_rg else "",
                "speed": self._cached_speed,
                "gain_db": gain,
                "windows_gain_db": self._windows_gain_db if mode == "audiophile" else 0.0,
                "muted": bool(self.get_prop("mute", False)),
                "device": self._audio_endpoint_info.friendly_name,
                "is_bluetooth": self._audio_endpoint_info.is_bluetooth,
                "codec": self.bluetooth_codec().codec if self._audio_endpoint_info.is_bluetooth else "",
            }
        )

    def bluetooth_codec_is_live(self) -> bool:
        return read_alternative_driver() is not None

    def bluetooth_codec(self) -> CodecReading:
        """Codec of the Bluetooth device in use: live from the alternative driver, else the last one read."""
        return read_alternative_driver() or CodecReading.from_dict(self.config.interface.bluetooth_codecs.get(self._audio_endpoint_info.device_id))

    def set_static_lufs_trim(self, trim_db: float) -> None:
        clamped = max(-18.0, min(6.0, float(trim_db)))
        if abs(self._static_lufs_trim_db - clamped) >= 0.05:
            self._static_lufs_trim_db = clamped
            self.apply_config(self.config)

    def is_uhd_igpu_fast_active(self) -> bool:
        """Return True when the 4K iGPU guard is currently bypassing heavy preset shaders/deband/compute-peak."""
        return bool(
            self.config.video.profile != "bit_perfect"
            and self._is_integrated_gpu
            and is_4k_uhd_source((self._video_width, self._video_height))
        )

    def get_display_capabilities(self) -> DisplayCapabilities:
        """Return latest cached physical DisplayCapabilities for the active monitor."""
        return self._cached_display_caps

    def refresh_display_telemetry(self) -> tuple[WindowsHdrInfo, tuple[int, int]]:
        """Refresh cached Windows HDR, physical display resolution, and DisplayCapabilities safely."""
        try:
            self._cached_hdr_info = query_windows_hdr_info(self.wid)
        except Exception:
            pass
        try:
            self._cached_display_resolution = get_display_resolution(self.wid)
        except Exception:
            pass
        try:
            v = self.config.video
            base_caps = query_display_capabilities(
                self.wid,
                panel_override=str(getattr(v, "display_panel_override", "auto") or "auto"),
                peak_nits_override=int(getattr(v, "display_peak_nits_override", 0) or 0),
                contrast_override=int(getattr(v, "display_contrast_override", 0) or 0),
                room_lighting=str(getattr(v, "viewing_room", "normal") or "normal"),
            )
            pm = getattr(v, "per_monitor_display_overrides", None)
            if isinstance(pm, dict) and base_caps.pnp_id and base_caps.pnp_id in pm:
                ov = pm[base_caps.pnp_id]
                if isinstance(ov, dict):
                    base_caps = query_display_capabilities(
                        self.wid,
                        panel_override=str(ov.get("panel_override") or getattr(v, "display_panel_override", "auto")),
                        peak_nits_override=int(ov.get("peak_nits_override") or getattr(v, "display_peak_nits_override", 0) or 0),
                        contrast_override=int(ov.get("contrast_override") if ov.get("contrast_override") is not None else getattr(v, "display_contrast_override", 0)),
                        room_lighting=str(ov.get("viewing_room") or getattr(v, "viewing_room", "normal")),
                    )
            self._cached_display_caps = base_caps
        except Exception:
            pass
        return self._cached_hdr_info, self._cached_display_resolution

    def apply_config(self, cfg: AppConfig, initial: bool = False, force: bool = False) -> None:
        """Apply AppConfig live to libmpv without restarting playback."""
        if self._is_shutdown:
            return
        self.config = cfg
        if self._fs_transitioning and not initial and not force:
            self._pending_apply_config = True
            return
        if cfg.audio.device != self._last_endpoint_query_device:
            self.get_audio_endpoint_info()
        hdr_info, disp_size = self.refresh_display_telemetry()
        self._note_active_gpu(cfg)
        if not cfg.video.driver_upscale:
            self._driver_refused.discard("upscale")  # switching it off and on again retries
        if not cfg.video.rtx_video_hdr:
            self._driver_refused.discard("hdr")
        eff_source_size = (
            (3840, 2160)
            if (self._is_integrated_gpu and self._awaiting_video_params and self._video_width == 0 and not self._is_audio_only)
            else (self._video_width, self._video_height)
        )
        windows_gain = self._sync_windows_gain()
        dsd_ok = (
            dsd_direct_wanted(cfg, self._is_audio_only, windows_gain)
            and self._dsd_blocked_id != self._audio_endpoint_info.device_id
            and 176400 in self.dac_caps().dop_rates
        )
        opts = build_mpv_options(
            cfg,
            shaders_dir=self.shaders_dir if self.shaders_dir.is_dir() else None,
            windows_hdr_enabled=hdr_info.enabled,
            is_audio_only=self._is_audio_only,
            is_hdr_content=self._is_hdr_content,
            target_samplerate=int(self._audio_endpoint_info.sample_rate or 0),
            input_audio_channels=int(self._input_audio_channels),
            include_peak_meter=bool(self.stats_visible or self._status_popup_open),
            source_size=eff_source_size,
            display_size=disp_size,
            is_bluetooth_endpoint=bool(self._audio_endpoint_info.is_bluetooth),
            is_integrated_gpu=bool(self._is_integrated_gpu),
            static_lufs_trim_db=float(self._static_lufs_trim_db),
            source_par=float(self._video_par),
            active_rect=self._active_picture_rect,
            display_caps=self._cached_display_caps,
            source_fps=float(self._source_fps),
            windows_gain_db=windows_gain,
            exclusive_blocked=self._exclusive_blocked_id == self._audio_endpoint_info.device_id,
            dsd_direct_ok=dsd_ok,
            driver_vendor=self._usable_driver_vendor("upscale"),
            rtx_hdr_ok=self._usable_driver_vendor("hdr") == "nvidia",
            hdr_source=self._hdr_source,
            measured_load_level=self._load_levels.get(self._load_key(), 0),
        )
        self._driver_scale = self._plan_driver_scale(eff_source_size, disp_size)
        self._driver_vf = list(opts["vf"])
        if self._is_paused and self._driver_scale > 0.0 and not initial:
            crop_same = opts["video-crop"] == self._last_applied_opts.get("video-crop", "")
            if not crop_same or self._normalize_prop_val("vf", opts["vf"]) != self._last_applied_opts.get("vf", ""):
                self._driver_still = True
        if self._driver_still:
            opts["vf"] = self._still_filters()
        self._add_frost(opts)
        skip_on_live = {"vo", "gpu-api", "d3d11-adapter", "vulkan-device"} if not initial else set()
        need_ao_reload = False
        self._applying_config = True
        try:
            for k, v in opts.items():
                if k in skip_on_live:
                    continue
                if not initial and not force and k in self._last_applied_opts:
                    prev_norm = self._normalize_prop_val(k, self._last_applied_opts[k])
                    cur_norm = self._normalize_prop_val(k, v)
                    if self._opts_equal(prev_norm, cur_norm):
                        continue
                applied = self.set_prop(k, v)
                if k == "vf" and not applied and not self._is_shutdown and "d3d11vpp" in str(v):
                    self._raw_event_signal.emit({"event": "rvl-driver-refused", "text": ""})
                if applied and not initial and k in ("audio-exclusive", "audio-spdif", "audio-device"):
                    need_ao_reload = True
        finally:
            self._applying_config = False
        if not initial:
            self._watch_crop()
        if need_ao_reload and self._current_item is not None and not self._is_shutdown:
            try:
                self.player.command("ao-reload")
            except Exception:
                pass
        if not initial:
            self._apply_hardware_brightness()

    def _note_active_gpu(self, cfg: AppConfig) -> None:
        ad = active_gpu_adapter(cfg.video.gpu_adapter)
        self._gpu_name = ad.description if ad else ""
        self._is_integrated_gpu = ad is not None and is_integrated_adapter(ad)
        self._driver_vendor = driver_upscaler_of(ad)

    def _note_hdr_source(self, vp: dict[str, Any]) -> None:
        try:
            peak = float(vp.get("max-luma") or 0.0)
        except (TypeError, ValueError):
            peak = 0.0
        self._hdr_source = (str(vp.get("gamma", "")).lower() == "hlg", peak if peak >= 100.0 else 1000.0)

    def _usable_driver_vendor(self, feature: str) -> str:
        """Driver upscaler RVL may ask for. It only works on Direct3D 11 and until the driver has refused it."""
        if self._active_gpu_api != "d3d11" or feature in self._driver_refused:
            return ""
        return self._driver_vendor

    def _plan_driver_scale(self, source: tuple[int, int], display: tuple[int, int]) -> float:
        if self._is_audio_only:
            return 0.0
        return plan_driver_upscale(self.config, self._usable_driver_vendor("upscale"), source, display)

    def _on_driver_refused(self, text: str) -> None:
        """The driver would not switch its AI on: go back to RVL's own scaling instead of a plain stretch."""
        before = len(self._driver_refused)
        self._driver_refused.add("hdr" if "hdr" in text.lower() else "upscale")
        if not text:
            self._driver_refused.add("hdr")
        if len(self._driver_refused) != before:
            self.apply_config(self.config)
            self.driver_upscale_changed.emit()

    def _watch_crop(self) -> None:
        if self._last_applied_opts.get("video-crop") and not self._is_shutdown:
            self._crop_checks = 40
            self._crop_timer.start()

    def _check_crop(self) -> None:
        """mpv drops a crop that does not fit the frame on screen, which happens when the driver upscaler changes the
        frame size a moment after the crop was set. Set it again once the new size is showing."""
        want = str(self._last_applied_opts.get("video-crop") or "")
        self._crop_checks -= 1
        if not want or self._crop_checks <= 0 or self._is_shutdown:
            self._crop_timer.stop()
            return
        out = self.get_prop("video-out-params", {}) or {}
        width = int(out.get("w") or 0) if isinstance(out, dict) else 0
        if abs(width - self._video_width * (self._driver_scale or 1.0)) > 2:
            return
        if str(self.get_prop("video-crop", "") or "") != want:
            self.set_prop("video-crop", want)
        else:
            self._crop_timer.stop()

    def _still_filters(self) -> list[str]:
        return [re.sub(r"scaling-mode=\w+", "scaling-mode=standard", f) for f in self._driver_vf]

    def _enter_driver_still(self) -> None:
        """The AI upscaler needs moving frames before it shows anything, so a paused seek or step would keep the
        old picture. Use the driver's plain scaler until playback resumes."""
        if self._is_paused and self._driver_scale > 0.0 and not self._driver_still:
            self._driver_still = True
            self.set_prop("vf", self._still_filters())

    def _leave_driver_still(self) -> None:
        if self._driver_still and not self._is_paused:
            if time.monotonic() < self._step_until:
                self._driver_resume_timer.start()
                return
            self._driver_still = False
            self.set_prop("vf", self._driver_vf)

    def driver_upscaler_name(self) -> str:
        return {"nvidia": "NVIDIA RTX Super Resolution", "intel": "Intel Video Super Resolution"}.get(self._driver_vendor, "")

    def is_hdr_video(self) -> bool:
        return bool(self._is_hdr_content and self._video_width > 0)

    def has_rtx(self) -> bool:
        return self._driver_vendor == "nvidia"

    def driver_upscale_status(self) -> str:
        """One plain sentence on what the graphics driver's upscaler is doing right now."""
        v = self.config.video
        name = self.driver_upscaler_name()
        if not name:
            rtx = next((a.description for a in enumerate_gpu_adapters() if driver_upscaler_of(a) == "nvidia"), "")
            if rtx:
                return f"{rtx} is here, but {self._gpu_name} draws RVL. Pick the RTX card in Preferences > Video, then restart RVL."
            return f"Needs an NVIDIA RTX or Intel graphics card. This PC uses {self._gpu_name or 'an unknown card'}."
        if self._active_gpu_api != "d3d11" or v.gpu_api == "vulkan":
            return f"{name} needs Direct3D 11. Choose it in Preferences > Video."
        if not v.driver_upscale:
            return f"{name} can sharpen videos smaller than your screen."
        if v.profile == "bit_perfect":
            return "Waiting: the Bit-Perfect profile leaves the picture untouched."
        if "upscale" in self._driver_refused:
            return f"{name} did not start on this PC, so RVL is using its own upscaler."
        if v.unscaled:
            return "Waiting: 1:1 Original Pixel Mode is on."
        if self._video_width <= 0 or self._is_audio_only:
            return f"{name} is ready. It starts with the next video."
        if self._driver_scale <= 0.0:
            return f"{name} is ready. This video already fills your screen, so it is not needed."
        if self._driver_still:
            return f"{name} needs moving video, so this paused frame uses normal scaling until you press play."
        w, h = self._video_width, self._video_height
        status = f"{name} is on: {w}x{h} to {round(w * self._driver_scale)}x{round(h * self._driver_scale)}."
        return f"{status} Experimental: not yet tested on an RTX card." if self._driver_vendor == "nvidia" else status

    def _add_frost(self, opts: dict[str, Any]) -> None:
        """Frosted Glass is the last shader, so it blurs the finished picture."""
        frost = self.shaders_dir / "rvl_frost.glsl"
        if self._frost_on and self.config.video.profile != "bit_perfect" and frost.is_file():
            opts["glsl-shaders"] = [*opts["glsl-shaders"], str(frost)]
            opts["glsl-shader-opts"] = {**opts["glsl-shader-opts"], **self._frost_opts}

    @property
    def frost_on(self) -> bool:
        return bool(self._frost_on)

    def set_frost(self, on: bool, panels: list[tuple[float, float, float, float, float]]) -> None:
        """Blur the video behind these panels: (x, y, w, h, radius) in physical px from the picture's corner."""
        opts = {"fg_count": str(len(panels)), "fg_blur": f"{max(16, self._video_surface_height() // 32)}"}
        for i, rect in enumerate(panels):
            opts.update({f"fg{i}_{k}": f"{val:.0f}" for k, val in zip("xywhr", rect)})
        if on == self._frost_on and opts == self._frost_opts:
            return
        toggled = on != self._frost_on
        self._frost_on, self._frost_opts = on, opts
        if toggled:
            self.apply_config(self.config)
        elif on and any("rvl_frost" in str(s) for s in self._last_applied_opts.get("glsl-shaders", [])):
            live = {k: v for k, v in self._last_applied_opts.get("glsl-shader-opts", {}).items() if not k.startswith("fg")}
            self.set_prop_async("glsl-shader-opts", {**live, **opts})

    def _video_surface_height(self) -> int:
        return int(self._cached_display_resolution[1] or 1080)

    def _apply_hardware_brightness(self) -> None:
        target = int(getattr(self.config.video, "hw_screen_brightness", -1))
        if target >= 0 and self._current_item is not None:
            self._brightness_mgr.apply(target, hwnd=self.wid)
        else:
            self._brightness_mgr.restore()

    def poll_audio_endpoint_async(self) -> None:
        """Non-blocking CoreAudio endpoint refresh for live status popups."""
        self._poll_audio_endpoint()

    def _poll_audio_endpoint(self) -> None:
        if self._is_shutdown or self._endpoint_poll_in_flight:
            return
        self._endpoint_poll_in_flight = True
        worker = _AudioEndpointPollWorker(self.config.audio.device)
        self._active_endpoint_worker = worker
        worker.signals.ready.connect(self._on_audio_endpoint_polled)
        QThreadPool.globalInstance().start(worker)

    def _on_audio_endpoint_polled(self, ep: AudioEndpointInfo) -> None:
        self._endpoint_poll_in_flight = False
        self._active_endpoint_worker = None
        if self._is_shutdown:
            return
        prev = self._audio_endpoint_info
        changed_id = ep.device_id != self._last_endpoint_id
        changed_rate = ep.sample_rate != prev.sample_rate
        changed_bt = ep.is_bluetooth != prev.is_bluetooth
        changed_fmt = (
            ep.bits_per_sample != prev.bits_per_sample
            or ep.valid_bits_per_sample != prev.valid_bits_per_sample
            or ep.avg_bytes_per_sec != prev.avg_bytes_per_sec
            or ep.channels != prev.channels
            or ep.friendly_name != prev.friendly_name
            or ep.hw_format != prev.hw_format
        )
        if not (changed_id or changed_rate or changed_bt or changed_fmt):
            return
        self._audio_endpoint_info = ep
        self._last_endpoint_id = ep.device_id
        self._last_endpoint_query_device = self.config.audio.device
        if changed_id and self.config.audio.auto_switch_output_profile and not self.config.audio.force_headphones_override:
            if ep.recommended_profile != self.config.audio.active_output_profile:
                apply_output_profile_to_audio(self.config.audio, ep.recommended_profile)
                mode_lbl = "HRTF 5.1 Headphones" if ep.recommended_profile == "headphones" else "Speaker Pure Stereo"
                self.show_osd(f"Output: {ep.friendly_name or ep.recommended_profile} ({mode_lbl})")
        if changed_id or changed_rate or changed_bt:
            self.apply_config(self.config)
        self.audio_endpoint_changed.emit(ep)

    def get_audio_endpoint_info(self) -> AudioEndpointInfo:
        ep = query_active_audio_endpoint_info(self.config.audio.device)
        prev = self._audio_endpoint_info
        prev_id = self._last_endpoint_id
        self._audio_endpoint_info = ep
        self._last_endpoint_id = ep.device_id
        self._last_endpoint_query_device = self.config.audio.device
        if (
            not self._applying_config
            and (
                ep.device_id != prev_id
                or ep.sample_rate != prev.sample_rate
                or ep.bits_per_sample != prev.bits_per_sample
                or ep.valid_bits_per_sample != prev.valid_bits_per_sample
                or ep.avg_bytes_per_sec != prev.avg_bytes_per_sec
                or ep.channels != prev.channels
                or ep.friendly_name != prev.friendly_name
                or ep.hw_format != prev.hw_format
            )
        ):
            self.audio_endpoint_changed.emit(ep)
        return ep

    def sync_bluetooth_av_delay(self, enable: bool | None = None) -> tuple[float, AudioEndpointInfo]:
        ep = self.get_audio_endpoint_info()
        if enable is None:
            enable = abs(float(self.config.audio.audio_delay)) < 0.05
        delay = -0.220 if enable else 0.0
        self.config.audio.audio_delay = delay
        self.set_prop("audio-delay", delay)
        self.show_osd(
            f"Bluetooth A/V Sync Offset: {delay * 1000:+.0f} ms" if enable else "Audio Sync Offset: 0 ms (Default)"
        )
        return delay, ep

    def query_hardware_brightness(self) -> tuple[int, str]:
        return self._brightness_mgr.query_current(hwnd=self.wid)

    def _sync_input_audio_channels(self) -> None:
        if self._is_shutdown:
            return
        ch = 0
        ap = self.get_prop("audio-params", {}) or {}
        if isinstance(ap, dict):
            ch = int(ap.get("channel-count") or 0)
        if ch <= 0:
            tracks = self.get_prop("track-list", []) or []
            for t in tracks:
                if t.get("type") == "audio" and t.get("selected"):
                    ch = int(t.get("demux-channel-count") or 0)
                    break
        if ch > 0 and ch != self._input_audio_channels:
            self._input_audio_channels = ch
            self.apply_config(self.config)

    def load_item(self, item: PlaylistItem, start_pos: float = 0.0) -> None:
        """Strictly validate and play a local PlaylistItem (or local av://dshow device)."""
        if item.path.lower().startswith("av://dshow:"):
            target = item.path
        else:
            target = normalize_local_target(item.path)
            if target is None:
                self.error_occurred.emit(f"Blocked non-local target: {item.path}")
                return

        self._current_item = item
        self._suppress_eof_until_load = False
        self._is_audio_only = bool(item.is_audio_only and not item.disc_type)
        self._is_hdr_content = False
        self._video_width = 0
        self._video_height = 0
        self._video_par = 1.0
        self._source_fps = 0.0
        self._awaiting_video_params = not self._is_audio_only
        self._input_audio_channels = 0
        self._static_lufs_trim_db = 0.0
        self.config.video.crop = ""
        self.config.video.panscan = 0.0
        self._reset_crop_detect_for_target("" if (self._is_audio_only or item.disc_type or target.startswith("av://")) else target)

        if item.disc_type == "bluray" and item.disc_device:
            self.set_prop("bluray-device", item.disc_device)
            self.set_prop("dvd-device", "")
        elif item.disc_type == "dvd" and item.disc_device:
            self.set_prop("dvd-device", item.disc_device)
            self.set_prop("bluray-device", "")
        else:
            self.set_prop("dvd-device", "")
            self.set_prop("bluray-device", "")

        eff_start = item.start_time if item.start_time is not None else max(0.0, start_pos)
        self.set_prop("start", f"+{eff_start:.3f}" if eff_start > 0.5 else "none")
        if item.end_time is not None:
            self.set_prop("end", f"{item.end_time:.3f}")
        else:
            self.set_prop("end", "none")

        self.apply_config(self.config)
        self.player.command("loadfile", target, "replace")
        self.set_prop("pause", False)
        if not item.disc_type and not target.startswith("av://"):
            self._probe_streams_async(target)

        # Auto-discover external subtitles (and handle .sub/.smi/.ttml/non-UTF8)
        if not item.disc_type and not target.startswith("av://") and self.config.subtitles.auto_load != "no":
            media_parent = Path(target).parent.resolve()
            fps = float(self.get_prop("container-fps") or 23.976)
            subs = find_matching_subtitles(target, mode=self.config.subtitles.auto_load)
            for sub_file in subs[:8]:
                p_sub = Path(sub_file)
                needs_prep = p_sub.suffix.lower() in (".sub", ".smi", ".ttml", ".dfxp") or self.config.subtitles.auto_detect_encoding
                if p_sub.parent.resolve() == media_parent and p_sub.suffix.lower() not in (".sub", ".smi", ".ttml", ".dfxp"):
                    continue
                try:
                    ready_path = prepare_subtitle_for_mpv(
                        sub_file, auto_detect_encoding=self.config.subtitles.auto_detect_encoding, fps=fps
                    ) if needs_prep else sub_file
                    self.player.command("sub-add", ready_path, "auto")
                except Exception:
                    pass

    def play_pause(self) -> None:
        paused = bool(self.get_prop("pause", False))
        self.set_prop("pause", not paused)
        self.show_osd("Paused" if not paused else "Playing")

    def set_paused(self, paused: bool) -> None:
        self.set_prop("pause", bool(paused))

    def stop(self) -> None:
        self._suppress_eof_until_load = True
        self._is_hdr_content = False
        self._video_width = 0
        self._video_height = 0
        self._video_par = 1.0
        self._source_fps = 0.0
        self._awaiting_video_params = False
        self._input_audio_channels = 0
        self._reset_crop_detect_for_target("")
        self._refresh_mgr.restore()
        self._brightness_mgr.restore()
        try:
            self.player.command("stop")
        except Exception:
            pass

    def seek_absolute(self, seconds: float) -> None:
        try:
            self.player.command("seek", max(0.0, float(seconds)), "absolute")
        except Exception:
            pass

    def seek_relative(self, delta: float) -> None:
        try:
            self.player.command("seek", float(delta), "relative")
            sign = "+" if delta >= 0 else ""
            self.show_osd(f"Seek {sign}{int(delta)}s")
        except Exception:
            pass

    def _step(self, command: str, label: str) -> None:
        def go() -> None:
            self._step_until = time.monotonic() + 0.6
            try:
                self.player.command(command)
                self.show_osd(label)
            except Exception:
                pass

        was_still = self._driver_still
        self._enter_driver_still()
        if self._driver_still and not was_still:
            # A step is lost while mpv redraws through the plain scaler, so it waits for "playback-restart"
            self._pending_step = go
            QTimer.singleShot(800, self, self._run_pending_step)
        elif self._pending_step is None:
            go()

    def _run_pending_step(self) -> None:
        go, self._pending_step = self._pending_step, None
        if go is not None and self._is_paused:
            go()

    def frame_step(self) -> None:
        self._step("frame-step", "Frame +1")

    def frame_back_step(self) -> None:
        self._step("frame-back-step", "Frame -1")

    def get_cached_speed(self) -> float:
        """Return observed playback speed without blocking on libmpv's core/VO lock."""
        return float(self._cached_speed)

    def set_prop_async(self, name: str, value: Any) -> None:
        """Write a libmpv property asynchronously so UI actions never stall behind VO swapchain work."""
        if self._is_shutdown:
            return
        try:
            if name in ("af", "vf") and isinstance(value, list):
                value = ",".join(str(x) for x in value if x)
            self._last_applied_opts[name] = self._copy_opt_val(value)
            if isinstance(value, bool):
                val_str = "yes" if value else "no"
            elif isinstance(value, dict):
                val_str = ",".join(f"{k}={v}" for k, v in value.items())
            else:
                val_str = str(value)
            self.player.command_async("set", name, val_str)
            if name == "speed":
                try:
                    self._cached_speed = float(value or 1.0)
                except (TypeError, ValueError):
                    pass
        except Exception:
            self.set_prop(name, value)

    def _reset_crop_detect_for_target(self, target_path: str) -> None:
        self._crop_detect_gen += 1
        if self._crop_detect_cancel is not None:
            self._crop_detect_cancel.set()
            self._crop_detect_cancel = None
        self._crop_detect_in_flight = False
        self._active_crop_worker = None
        self._pending_auto_bars_osd = False
        if target_path:
            key = make_crop_file_cache_key(target_path)
            self._active_crop_file_key = key
            self._active_picture_rect = self._crop_detect_cache.get(key)
        else:
            self._active_crop_file_key = ""
            self._active_picture_rect = None

    def _maybe_start_crop_detect(self) -> None:
        if self._is_shutdown or self._is_audio_only or self._current_item is None:
            return
        item = self._current_item
        if item.disc_type or item.path.lower().startswith("av://"):
            return
        if not self._active_crop_file_key:
            self._active_crop_file_key = make_crop_file_cache_key(item.path)
        key = self._active_crop_file_key
        if key in self._crop_detect_cache:
            self._active_picture_rect = self._crop_detect_cache[key]
            if self.config.video.crop:
                self._apply_detected_crop_now()
            return
        if self._crop_detect_in_flight:
            return
        if not Path(item.path).is_file():
            return
        dur = float(self.get_prop("duration", 0.0) or 0.0)
        vw, vh = int(self._video_width or 0), int(self._video_height or 0)
        cancel = threading.Event()
        self._crop_detect_cancel = cancel
        self._crop_detect_in_flight = True
        gen = self._crop_detect_gen
        worker = CropDetectWorker(gen, key, item.path, dur, vw, vh, cancel)
        self._active_crop_worker = worker
        worker.signals.finished.connect(self._on_crop_detected)
        QThreadPool.globalInstance().start(worker)

    def _on_crop_detected(self, generation: int, cache_key: str, rect: object) -> None:
        if self._is_shutdown or generation != self._crop_detect_gen or cache_key != self._active_crop_file_key:
            return
        self._crop_detect_in_flight = False
        self._active_crop_worker = None
        parsed: tuple[int, int, int, int] | None = None
        if isinstance(rect, tuple) and len(rect) == 4:
            parsed = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
        if len(self._crop_detect_cache) > 256:
            self._crop_detect_cache.clear()
        self._crop_detect_cache[cache_key] = parsed
        self._active_picture_rect = parsed
        self.crop_detected.emit(parsed)
        if self.config.video.crop:
            self._apply_detected_crop_now()
        elif self._pending_auto_bars_osd:
            self._pending_auto_bars_osd = False

    def _apply_detected_crop_now(self) -> None:
        crop = str(self.config.video.crop or "").strip()
        if not crop:
            return
        rect, info = self.set_crop_fast(crop)
        if crop == "auto_bars":
            self.set_panscan_fast(1.0 if rect else 0.0)
            if self._pending_auto_bars_osd:
                self._pending_auto_bars_osd = False
                if rect:
                    self.show_osd(f"Auto Remove Black Bars → {rect}")
                else:
                    self.show_osd("Auto Remove Black Bars: No black bars detected")
        elif info == "Already this shape":
            self.show_osd(f"Crop: {crop} — Already this shape")

    def trigger_crop_detect_if_needed(self) -> None:
        """Ensure background black-bar detection has started for the active file."""
        self._pending_auto_bars_osd = True
        self._maybe_start_crop_detect()

    def set_crop_fast(self, crop_spec: str) -> tuple[str, str]:
        """Apply video-crop instantly via async property write and return (crop_rect, status_msg)."""
        if self.config.video.profile == "bit_perfect":
            self.set_prop_async("video-crop", "")
            return "", "disabled in Bit-Perfect video profile"
        self._enter_driver_still()
        raw = str(crop_spec or "").strip()
        if not raw:
            self.set_prop_async("video-crop", "")
            return "", ""
        w, h, par = int(self._video_width or 0), int(self._video_height or 0), float(self._video_par or 1.0)
        if w < 2 or h < 2:
            vp = self.get_prop("video-params", {}) or {}
            if isinstance(vp, dict):
                w = int(vp.get("w") or 0)
                h = int(vp.get("h") or 0)
                try:
                    par = float(vp.get("par") or 1.0)
                except (TypeError, ValueError):
                    par = 1.0
                if w > 0 and h > 0:
                    self._video_width, self._video_height = w, h
                    if 0.2 <= par <= 5.0:
                        self._video_par = par
        if w < 2 or h < 2:
            return "", "applies when video loads"
        if raw.lower() == "auto_bars":
            if self._active_crop_file_key not in self._crop_detect_cache:
                self._pending_auto_bars_osd = True
                self._maybe_start_crop_detect()
                return "", "detecting black bars..."
            rect = compute_video_crop_rect("auto_bars", (w, h), par, active_rect=self._active_picture_rect)
            self.set_prop_async("video-crop", scale_crop_rect(rect, self._driver_scale, (w, h)))
            if not rect:
                return "", "No black bars detected"
            return rect, rect
        rect = compute_video_crop_rect(raw, (w, h), par, active_rect=self._active_picture_rect)
        self.set_prop_async("video-crop", scale_crop_rect(rect, self._driver_scale, (w, h)))
        if is_crop_ratio_matching_shape(raw, (w, h), par, active_rect=self._active_picture_rect, tol=0.02):
            return rect, "Already this shape"
        if not rect:
            return "", "Already this shape"
        return rect, rect

    def set_panscan_fast(self, val: float) -> None:
        eff = 0.0 if self.config.video.profile == "bit_perfect" else max(0.0, min(1.0, float(val)))
        self.set_prop_async("panscan", f"{eff:.2f}")

    def set_aspect_fast(self, aspect: str) -> None:
        eff = "no" if aspect in ("", "auto") else str(aspect)
        self.set_prop_async("video-aspect-override", eff)

    def set_rotate_fast(self, deg: int) -> None:
        eff = int(deg) if int(deg) in (0, 90, 180, 270) else 0
        self.set_prop_async("video-rotate", eff)

    def set_unscaled_fast(self, unscaled: bool) -> None:
        eff = "yes" if (self.config.video.profile == "bit_perfect" or unscaled) else "no"
        self.set_prop_async("video-unscaled", eff)

    def set_speed(self, speed: float) -> None:
        if self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect":
            self.show_osd("Bit-Perfect active: speed locked at 1.00x")
            return
        cap = max(4.0, float(self.config.video.max_speed))
        clamped = max(0.25, min(cap, round(float(speed), 2)))
        self._cached_speed = clamped
        self.set_prop_async("speed", clamped)
        self.show_osd(f"Speed: {clamped:.2f}x")

    def set_volume(self, vol: float) -> None:
        if self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect":
            self.show_osd("Bit-Perfect active: volume locked at 100%")
            return
        clamped = max(0.0, min(200.0, float(vol)))
        prev = float(self.config.audio.volume)
        self.config.audio.volume = clamped
        if self.is_audiophile_active():
            self._apply_audiophile_volume()
        elif clamped > 100.5 or prev > 100.5:
            # Apply >100% boost inside float32 af chain BEFORE -0.8 dBTP brickwall limiter
            self.apply_config(self.config)
        else:
            self.set_prop("volume", clamped)
        self.show_osd(f"Volume: {int(round(clamped))}%")

    def toggle_mute(self) -> bool:
        if self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect":
            self.show_osd("Bit-Perfect active: mute disabled")
            return False
        muted = not bool(self.get_prop("mute", False))
        self.config.audio.muted = muted
        self.set_prop("mute", muted)
        if self.is_audiophile_active() and self.config.audio.audiophile_dsd == "dop":
            self.apply_config(self.config)  # DSD direct ignores mute, so it must switch to PCM and back
        self.show_osd("Muted" if muted else f"Volume: {int(round(self.config.audio.volume))}%")
        return muted

    def toggle_ab_loop(self) -> str:
        a = self.get_prop("ab-loop-a", "no")
        b = self.get_prop("ab-loop-b", "no")
        pos = self.get_prop("time-pos", 0.0) or 0.0
        if a == "no" or a is None:
            self.set_prop("ab-loop-a", float(pos))
            msg = f"A-B Loop: A = {pos:.1f}s"
        elif b == "no" or b is None:
            self.set_prop("ab-loop-b", float(pos))
            msg = f"A-B Loop: B = {pos:.1f}s (Active)"
        else:
            self.set_prop("ab-loop-a", "no")
            self.set_prop("ab-loop-b", "no")
            msg = "A-B Loop cleared"
        self.show_osd(msg)
        return msg

    def cycle_track(self, track_type: str, secondary: bool = False) -> None:
        tracks = self.get_prop("track-list", []) or []
        matching = [t for t in tracks if t.get("type") == track_type]
        if not matching:
            self.show_osd(f"No {track_type} tracks")
            return
        prop = "secondary-sid" if (track_type == "sub" and secondary) else {"audio": "aid", "sub": "sid", "video": "vid"}[track_type]
        cur = self.get_prop(prop, "no")
        ids = [t.get("id") for t in matching]
        if track_type == "sub":
            ids.append("no")
        if cur in ids:
            nxt = ids[(ids.index(cur) + 1) % len(ids)]
        elif not secondary:
            selected_id = next(
                (t.get("id") for t in matching if t.get("selected") and t.get("id") in ids),
                None,
            )
            if selected_id is not None:
                nxt = ids[(ids.index(selected_id) + 1) % len(ids)]
            else:
                nxt = ids[0]
        else:
            nxt = ids[0]
        self.set_prop(prop, nxt)
        if track_type == "sub" and secondary:
            self.config.subtitles.dual_enabled = nxt != "no"
            self.set_prop("secondary-sub-visibility", nxt != "no")
        elif track_type == "sub" and not secondary and nxt != "no":
            self.config.subtitles.visibility = True
            self.set_prop("sub-visibility", True)
            self.sub_visibility_changed.emit(True)
        nxt_track = next((t for t in matching if t.get("id") == nxt), None)
        if nxt == "no":
            label = "Disabled"
        elif nxt_track and track_type == "audio":
            ff_st = self.get_ff_stream_for_track(nxt_track)
            if not ff_st or not ff_st.get("bit_rate"):
                live_bps = self.get_prop("audio-bitrate", 0)
                if live_bps:
                    nxt_track = dict(nxt_track)
                    nxt_track.setdefault("demux-bitrate", live_bps)
            label = format_audio_track_label(nxt_track, ff_st)
        elif nxt_track:
            label = nxt_track.get("title") or nxt_track.get("lang") or f"Track {nxt_track.get('id')}"
        else:
            label = str(nxt)
        prefix = "Secondary Subtitle" if secondary else track_type.capitalize()
        self.show_osd(f"{prefix}: {label}")

    def _probe_streams_async(self, path: str) -> None:
        if path in self._stream_probe_cache:
            self.stream_info_ready.emit(self._stream_probe_cache[path])
            return
        worker = StreamProbeWorker(path)
        self._active_probe_workers.append(worker)
        worker.signals.ready.connect(
            lambda p, st, w=worker: self._on_streams_probed(p, st, w)
        )
        QThreadPool.globalInstance().start(worker)

    def _on_streams_probed(
        self,
        media_path: str,
        streams: dict[int, dict[str, Any]],
        worker: StreamProbeWorker | None = None,
    ) -> None:
        if worker is not None and worker in self._active_probe_workers:
            self._active_probe_workers.remove(worker)
        self._stream_probe_cache[media_path] = streams
        if self._current_item and self._current_item.path == media_path:
            self.stream_info_ready.emit(streams)
            if self.stats_visible:
                self._render_stats_overlay()

    def get_ff_stream_for_track(self, track: dict[str, Any]) -> dict[str, Any] | None:
        if not self._current_item:
            return None
        streams = self._stream_probe_cache.get(self._current_item.path)
        if not streams:
            return None
        ff_idx = track.get("ff-index")
        if isinstance(ff_idx, int) and ff_idx in streams:
            return streams[ff_idx]
        # Fallback match by n-th audio stream if ff-index missing
        ttype = track.get("type")
        matching_streams = [s for _, s in sorted(streams.items()) if s.get("codec_type") == ttype]
        tid = track.get("id")
        if isinstance(tid, int) and 1 <= tid <= len(matching_streams):
            return matching_streams[tid - 1]
        return None

    def add_subtitle_file(self, sub_path: str, as_secondary: bool = False, silent: bool = False) -> bool:
        norm = normalize_local_target(sub_path)
        if norm is None:
            return False
        try:
            fps = float(self.get_prop("container-fps") or 23.976)
            prepared = prepare_subtitle_for_mpv(
                norm, auto_detect_encoding=self.config.subtitles.auto_detect_encoding, fps=fps
            )
            prep_cmp = str(Path(prepared).resolve()).lower()
            tracks = self.get_prop("track-list", []) or []
            existing_tid = None
            for t in tracks:
                if t.get("type") != "sub" or not t.get("external"):
                    continue
                ext_fn = t.get("external-filename") or ""
                try:
                    if ext_fn and str(Path(ext_fn).resolve()).lower() == prep_cmp:
                        existing_tid = t.get("id")
                        break
                except Exception:
                    continue

            if existing_tid is not None:
                # Reload in place to prevent duplicate tracks and on-screen banner spam during live AI subtitling
                self.player.command("sub-reload", existing_tid)
                if not as_secondary:
                    self.set_prop("sid", existing_tid)
                if not silent:
                    self.show_osd(f"Reloaded subtitle: {Path(norm).name}")
                return True

            mode = "auto" if as_secondary else "select"
            self.player.command("sub-add", prepared, mode)
            if as_secondary:
                tracks = self.get_prop("track-list", []) or []
                sub_ids = [t.get("id") for t in tracks if t.get("type") == "sub"]
                if sub_ids:
                    self.set_prop("secondary-sid", sub_ids[-1])
                    self.config.subtitles.dual_enabled = True
                    self.set_prop("secondary-sub-visibility", True)
            if not silent:
                self.show_osd(f"Loaded {'secondary ' if as_secondary else ''}subtitle: {Path(norm).name}")
            return True
        except Exception as exc:
            self.error_occurred.emit(f"Failed to load subtitle: {exc}")
            return False

    def is_video_loaded(self) -> bool:
        return not self._is_audio_only and self._video_width > 0

    def picture_mode_text(self) -> str:
        """Say in plain words what the HDR mode is doing to the video on screen."""
        mode = self.config.video.hdr_mode
        if self._is_audio_only or self._video_width <= 0:
            return "Play a video to see what each mode does on this screen."
        if self.config.video.profile == "bit_perfect":
            return "Bit-Perfect is on, so the picture is left untouched."
        caps = self._cached_display_caps
        signal = bool(self._cached_hdr_info.enabled) and mode != "tonemap"
        why = "turn on HDR in Windows for real HDR" if getattr(caps, "hdr_capable", False) else "this screen cannot show real HDR"
        if self._is_hdr_content:
            if signal:
                return f"HDR video, shown in real HDR (up to {int(getattr(caps, 'effective_target_peak', 0) or 1000)} nits)."
            if mode in ("passthrough", "sdr_to_hdr"):
                size = "a strong HDR look" if mode == "sdr_to_hdr" else "an HDR look"
                return f"HDR video with {size} made for this panel ({why})."
            return "HDR video, converted to SDR for this panel. HDR and SDR to HDR give a stronger look."
        if mode == "sdr_to_hdr":
            if signal:
                return "SDR video, expanded to real HDR."
            return f"SDR video with a full HDR look made for this panel ({why})."
        if mode == "passthrough" and not signal:
            return "SDR video with a light HDR look. SDR to HDR gives the full look."
        if mode == "passthrough":
            return "This video is SDR, so it is shown as it was made. Choose SDR to HDR to expand it."
        return "SDR video, shown as it was made."

    def _clean_screenshot(self, *command: str) -> None:
        """Save the picture without the frosting behind RVL's menus, and always in SDR so any viewer shows it right."""
        opts = self._last_applied_opts.get("glsl-shader-opts") or {}
        frosted = self._frost_on and isinstance(opts, dict) and opts.get("fg_count", "0") != "0"
        frosted = frosted or (isinstance(opts, dict) and opts.get("out_pq") == "1")
        if frosted:
            self.set_prop("glsl-shader-opts", {**opts, "fg_count": "0", "out_pq": "0"})
        try:
            self.player.command(*command)
        finally:
            if frosted:
                self.set_prop("glsl-shader-opts", {**opts, **self._frost_opts})

    def take_snapshot(self) -> str | None:
        snap_dir = self.config.video.snapshot_dir
        if not snap_dir:
            pics = Path.home() / "Pictures" / "RVL"
            pics.mkdir(parents=True, exist_ok=True)
            self.set_prop("screenshot-directory", str(pics))
            snap_dir = str(pics)
        else:
            Path(snap_dir).mkdir(parents=True, exist_ok=True)
            self.set_prop("screenshot-directory", snap_dir)
        try:
            self._clean_screenshot("screenshot", "video")
            self.show_osd(f"Snapshot saved to {snap_dir}")
            return snap_dir
        except Exception as exc:
            self.error_occurred.emit(f"Snapshot failed: {exc}")
            return None

    def capture_frame_to_file(self, out_path: str | Path) -> bool:
        """Save exact current video frame for pinning/frame comparison."""
        try:
            self._clean_screenshot("screenshot-to-file", str(out_path), "video")
            return Path(out_path).is_file()
        except Exception:
            return False

    def show_osd(self, text: str) -> None:
        if not self.config.interface.osd_enabled:
            return
        try:
            self.player.command_async("show-text", text, str(int(self.config.interface.osd_duration_ms)))
        except Exception:
            try:
                self.player.command("show-text", text, int(self.config.interface.osd_duration_ms))
            except Exception:
                pass

    def set_status_popup_open(self, is_open: bool) -> None:
        """Enable live @peak astats telemetry while the status popup is visible."""
        want = bool(is_open)
        if want == self._status_popup_open:
            return
        self._status_popup_open = want
        is_bp = bool(
            self.config.audio.bit_perfect
            or self.config.video.profile == "bit_perfect"
            or self.config.audio.hdmi_passthrough
        )
        if not is_bp and self._current_item is not None and not self._is_shutdown:
            try:
                self.apply_config(self.config)
            except Exception:
                pass

    def get_active_af_count(self) -> int:
        raw = self.get_prop("af", [])
        return len(raw) if isinstance(raw, (list, tuple)) else 0

    def toggle_stats(self) -> bool:
        self.stats_visible = not self.stats_visible
        is_bp = bool(
            self.config.audio.bit_perfect
            or self.config.video.profile == "bit_perfect"
            or self.config.audio.hdmi_passthrough
        )
        try:
            is_active = self._current_item is not None and not bool(self.get_prop("idle-active", True))
        except Exception:
            is_active = self._current_item is not None
        if not is_bp and is_active:
            try:
                self.apply_config(self.config)
            except Exception:
                pass
        if self.stats_visible:
            self._render_stats_overlay()
            self._stats_timer.start()
        else:
            self._stats_timer.stop()
            try:
                self.player.command("osd-overlay", 1, "none", "")
            except Exception:
                pass
        self.stats_toggled.emit(self.stats_visible)
        return self.stats_visible

    def get_stats_snapshot(self) -> dict[str, Any]:
        """Collect comprehensive, never-raising playback/HDR/audio/device telemetry for Stats & Status Badge."""
        def _safe_prop(name: str, default: Any = None) -> Any:
            try:
                return self.get_prop(name, default)
            except Exception:
                return default

        try:
            idle_prop = _safe_prop("idle-active", None)
            idle = bool(idle_prop) if idle_prop is not None else (self._current_item is None)
            paused = bool(_safe_prop("pause", False)) if not idle else False

            tracks_raw = _safe_prop("track-list", []) or []
            tracks = [t for t in tracks_raw if isinstance(t, dict)] if isinstance(tracks_raw, (list, tuple)) else []

            vparams_raw = _safe_prop("video-params", {}) or {}
            vparams = vparams_raw if isinstance(vparams_raw, dict) else {}
            vout_raw = _safe_prop("video-out-params", {}) or {}
            vout = vout_raw if isinstance(vout_raw, dict) else {}
            in_ap_raw = _safe_prop("audio-params", {}) or {}
            in_ap = in_ap_raw if isinstance(in_ap_raw, dict) else {}
            out_ap_raw = _safe_prop("audio-out-params", {}) or {}
            has_live_out = bool(isinstance(out_ap_raw, dict) and int(out_ap_raw.get("samplerate") or 0) > 0)
            out_ap = out_ap_raw if has_live_out else {}

            v_track = next(
                (t for t in tracks if t.get("type") == "video" and t.get("selected") and not t.get("albumart")),
                None,
            )
            a_track = next(
                (t for t in tracks if t.get("type") == "audio" and t.get("selected")),
                None,
            )
            non_art_video = [t for t in tracks if t.get("type") == "video" and not t.get("albumart")]
            is_audio_only = bool(self._is_audio_only) or (not idle and len(non_art_video) == 0 and len(tracks) > 0)

            try:
                w = int(vparams.get("w") or vout.get("w") or (v_track.get("demux-w") if v_track else 0) or self._video_width or 0)
            except (TypeError, ValueError):
                w = int(self._video_width or 0)
            try:
                h = int(vparams.get("h") or vout.get("h") or (v_track.get("demux-h") if v_track else 0) or self._video_height or 0)
            except (TypeError, ValueError):
                h = int(self._video_height or 0)

            res_bucket = format_resolution_bucket(w, h, is_audio_only=is_audio_only, is_idle=idle)
            resolution_str = f"{w}x{h} ({res_bucket})" if (w > 0 and h > 0 and not is_audio_only and not idle) else res_bucket

            dw, dh = self._cached_display_resolution
            hdr_info = self._cached_hdr_info
            is_hdr_content = bool(self._is_hdr_content or self._is_hdr_video_params(vparams))
            hdr_short, hdr_detail = resolve_hdr_display_state(self.config, is_hdr_content, hdr_info.enabled)

            hwdec = str(_safe_prop("hwdec-current") or "sw")
            vcodec = str(_safe_prop("video-codec") or (v_track.get("codec") if v_track else "") or "N/A")
            try:
                fps = float(_safe_prop("estimated-vf-fps") or _safe_prop("container-fps") or 0.0)
            except (TypeError, ValueError):
                fps = 0.0
            try:
                drops = int(_safe_prop("decoder-frame-drop-count") or 0)
            except (TypeError, ValueError):
                drops = 0
            try:
                vo_drops = int(_safe_prop("frame-drop-count") or 0)
            except (TypeError, ValueError):
                vo_drops = 0
            try:
                vbit_live = int(_safe_prop("video-bitrate") or 0)
            except (TypeError, ValueError):
                vbit_live = 0
            vbit = vbit_live
            vbit_src = "live" if vbit_live > 0 else ""
            if vbit <= 0 and v_track and not is_audio_only and not idle:
                v_ff = self.get_ff_stream_for_track(v_track)
                vbit = _extract_bps(v_track, v_ff)
                if vbit > 0:
                    vbit_src = "hdr"

            vo_cur = str(_safe_prop("current-vo") or "gpu-next")
            gpu_ctx = str(_safe_prop("current-gpu-context") or self.config.video.gpu_api)
            shaders_raw = _safe_prop("glsl-shaders") or []
            shaders = [Path(str(s)).name for s in shaders_raw] if isinstance(shaders_raw, (list, tuple)) else []
            shader_names = ", ".join(shaders) if shaders else "None"

            pix = str(vparams.get("hw-pixelformat") or vparams.get("pixelformat") or "-")
            prim = str(vparams.get("primaries") or "-")
            gamma = str(vparams.get("gamma") or "-")
            cm = str(vparams.get("colormatrix") or "-")
            src_lvl = str(vparams.get("colorlevels") or "-")
            out_lvl = str(vout.get("colorlevels") or self.config.video.color_range_mode)
            out_prim = str(vout.get("primaries") or "-")
            out_gamma = str(vout.get("gamma") or "-")
            try:
                max_cll = int(vparams.get("max-cll") or 0)
            except (TypeError, ValueError):
                max_cll = 0
            try:
                max_fall = int(vparams.get("max-fall") or 0)
            except (TypeError, ValueError):
                max_fall = 0

            # Selected audio track telemetry
            ff_st = self.get_ff_stream_for_track(a_track) if a_track else None
            acodec_raw = str(
                (ff_st or {}).get("codec_name")
                or (a_track or {}).get("codec")
                or _safe_prop("audio-codec")
                or ""
            ).strip().lower()
            acodec_disp = str(_safe_prop("audio-codec") or acodec_raw or "N/A")
            try:
                in_sr = int(in_ap.get("samplerate") or _extract_sample_rate(a_track or {}, ff_st) or 0)
            except (TypeError, ValueError):
                in_sr = 0
            try:
                in_ch_cnt = int(in_ap.get("channel-count") or (ff_st or {}).get("channels") or (a_track or {}).get("demux-channel-count") or 0)
            except (TypeError, ValueError):
                in_ch_cnt = 0
            in_ch = str(in_ap.get("channels") or (ff_st or {}).get("channel_layout") or (a_track or {}).get("demux-channels") or (f"{in_ch_cnt}ch" if in_ch_cnt else "-"))
            in_fmt = str(in_ap.get("format") or (ff_st or {}).get("sample_fmt") or "-")

            track_bit_depth = extract_audio_bit_depth(a_track, ff_st, in_ap)
            live_track_bps = 0
            if not idle:
                try:
                    live_track_bps = int(_safe_prop("audio-bitrate") or 0)
                except (TypeError, ValueError):
                    live_track_bps = 0
            track_bitrate_is_live = live_track_bps > 0
            track_bitrate_bps = live_track_bps if live_track_bps > 0 else (_extract_bps(a_track, ff_st) if a_track else 0)
            if track_bitrate_bps <= 0 and acodec_raw.startswith("pcm_") and in_sr > 0 and in_ch_cnt > 0 and track_bit_depth > 0:
                track_bitrate_bps = in_sr * in_ch_cnt * track_bit_depth

            is_lossless = is_lossless_audio_codec(acodec_raw)
            if track_bitrate_bps > 0:
                track_bitrate_str = f"{max(1, int(round(track_bitrate_bps / 1000.0)))} kbps"
            elif is_lossless and a_track:
                track_bitrate_str = "Lossless"
            else:
                track_bitrate_str = "Unavailable"
            track_sample_rate_str = (
                f"{in_sr} Hz ({format_sample_rate_khz(in_sr)})" if in_sr > 0 else "Unavailable"
            )

            track_compact_label = format_compact_audio_track_badge(a_track, ff_st, in_ap, is_idle=idle)
            if a_track:
                t_for_lbl = dict(a_track)
                if track_bitrate_bps > 0 and not t_for_lbl.get("demux-bitrate"):
                    t_for_lbl["demux-bitrate"] = track_bitrate_bps
                if in_sr > 0 and not t_for_lbl.get("demux-samplerate"):
                    t_for_lbl["demux-samplerate"] = in_sr
                track_full_label = format_audio_track_label(t_for_lbl, ff_st)
            else:
                track_full_label = "No media loaded" if idle else "No audio track"

            # Output selected audio device telemetry (live libmpv audio-out-params vs OS mix format)
            a_cfg = self.config.audio
            ep = self._audio_endpoint_info
            cfg_exclusive = bool(a_cfg.wasapi_exclusive or a_cfg.bit_perfect or self.config.video.profile == "bit_perfect")
            is_exclusive = bool(_safe_prop("audio-exclusive", cfg_exclusive))
            ep_type = "Bluetooth" if ep.is_bluetooth else ("Headphones/AUX" if ep.is_headphones else "Speakers")
            bt_tag = " • BT" if ep.is_bluetooth else ""
            device_mode = (
                f"WASAPI Exclusive{bt_tag}"
                if is_exclusive
                else f"WASAPI Shared ({ep.period_ms:.1f} ms){bt_tag}"
            )

            mix_sr = int(ep.sample_rate or 0)
            mix_ch = int(ep.channels or 0)
            mix_bits = int(ep.bits_per_sample or 0)
            mix_valid_bits = int(ep.valid_bits_per_sample or 0) or mix_bits
            if int(getattr(ep, "avg_bytes_per_sec", 0) or 0) > 0:
                mix_bps = int(ep.avg_bytes_per_sec) * 8
            elif mix_sr > 0 and mix_ch > 0 and mix_bits > 0:
                mix_bps = mix_sr * mix_ch * mix_bits
            else:
                mix_bps = 0
            mix_str = (
                f"{format_sample_rate_khz(mix_sr)} · {mix_ch}ch {mix_bits}-bit ({max(1, int(round(mix_bps / 1000.0)))} kbps)"
                if (mix_sr > 0 and mix_ch > 0 and mix_bits > 0)
                else ""
            )

            try:
                out_ap_sr = int(out_ap.get("samplerate") or 0)
            except (TypeError, ValueError):
                out_ap_sr = 0
            try:
                out_ap_ch = int(out_ap.get("channel-count") or 0)
            except (TypeError, ValueError):
                out_ap_ch = 0
            out_fmt = str(out_ap.get("format") or "-")
            out_bits = _map_audio_format_bit_depth(out_fmt, fallback=0)
            is_bitstream = out_fmt.lower().startswith("spdif")

            output_active = bool(not idle and not paused and has_live_out and a_track is not None)
            if has_live_out and not idle:
                device_sample_rate_hz = out_ap_sr
                device_channels = out_ap_ch if out_ap_ch > 0 else mix_ch
                device_bits_per_sample = out_bits if out_bits > 0 else mix_bits
                device_valid_bits = device_bits_per_sample
                if not output_active:
                    device_bitrate_bps = 0
                    device_bitrate_str = "0 kbps (Paused)"
                elif is_bitstream:
                    device_bitrate_bps = track_bitrate_bps
                    device_bitrate_str = (
                        f"{max(1, int(round(track_bitrate_bps / 1000.0)))} kbps (Bitstream)"
                        if track_bitrate_bps > 0
                        else "Bitstream"
                    )
                elif device_sample_rate_hz > 0 and device_channels > 0 and device_bits_per_sample > 0:
                    device_bitrate_bps = int(device_sample_rate_hz) * int(device_channels) * int(device_bits_per_sample)
                    device_bitrate_str = f"{max(1, int(round(device_bitrate_bps / 1000.0)))} kbps"
                else:
                    device_bitrate_bps = 0
                    device_bitrate_str = "Unavailable"
                device_sample_rate_str = (
                    f"{device_sample_rate_hz} Hz ({format_sample_rate_khz(device_sample_rate_hz)})"
                    if device_sample_rate_hz > 0
                    else "Unavailable"
                )
            else:
                device_sample_rate_hz = mix_sr
                device_channels = mix_ch
                device_bits_per_sample = mix_bits
                device_valid_bits = mix_valid_bits
                device_bitrate_bps = 0
                device_bitrate_str = "0 kbps (Idle)"
                device_sample_rate_str = (
                    f"{mix_sr} Hz ({format_sample_rate_khz(mix_sr)}) [Mix]"
                    if mix_sr > 0
                    else "Unavailable"
                )

            # DSP flags
            dsp_flags: list[str] = []
            if a_cfg.bit_perfect or self.config.video.profile == "bit_perfect":
                dsp_flags.append("BIT-PERFECT BYPASS")
            elif a_cfg.hdmi_passthrough:
                dsp_flags.append("HDMI BITSTREAM PASSTHROUGH")
            else:
                custom_sofa = str(getattr(a_cfg, "hrtf_sofa_path", "") or "").strip()
                sofa_lbl = Path(custom_sofa).stem[:14] if (custom_sofa and Path(custom_sofa).is_file()) else "KEMAR"
                mode_lbl = {"hrtf_51": f"HRTF 5.1 ({sofa_lbl})", "normalized_stereo": "Norm Stereo", "passthrough": "Direct"}.get(
                    a_cfg.audio_output_mode, a_cfg.audio_output_mode
                )
                dsp_flags.append(mode_lbl)
                vb_m = str(getattr(a_cfg, "virtual_bass_mode", "off") or "off")
                eff_hpf = max(float(a_cfg.subsonic_hpf_hz), 85.0) if (vb_m == "laptop_speakers" and not is_audio_only) else float(a_cfg.subsonic_hpf_hz)
                if eff_hpf >= 15.0:
                    dsp_flags.append(f"{int(eff_hpf)}Hz HPF")
                if in_ch_cnt >= 6:
                    dsp_flags.append(f"LFE 110Hz x{a_cfg.lfe_mix:.2f}")
                dlg_db = float(getattr(a_cfg, "dialogue_boost_db", 0.0) or 0.0)
                if dlg_db >= 0.1 and not is_audio_only:
                    dsp_flags.append(f"{'FC' if in_ch_cnt >= 6 else 'Dlg'} +{dlg_db:.1f}dB")
                if float(getattr(a_cfg, "cinema_room_ext", 0.0) or 0.0) >= 0.02 and not custom_sofa:
                    dsp_flags.append(f"Room {int(round(a_cfg.cinema_room_ext * 100))}%")
                if vb_m in ("headphones", "laptop_speakers") and not is_audio_only:
                    dsp_flags.append("VBass(Spk)" if vb_m == "laptop_speakers" else "VBass(HP)")
                if a_cfg.eq_enabled:
                    ep_tag = " 2-Pass" if a_cfg.eq_2pass else ""
                    dsp_flags.append(f"EQ:{a_cfg.eq_bands_count}B{ep_tag}")
                if a_cfg.compressor_enabled:
                    dsp_flags.append("Comp")
                elif a_cfg.drc_dialogue_clarity:
                    dsp_flags.append("DRC+Voice")
                elif not is_audio_only and str(getattr(a_cfg, "cinema_dynamic_mode", "theatrical")) != "theatrical":
                    dsp_flags.append(str(a_cfg.cinema_dynamic_mode))
                if a_cfg.stereo_widener_enabled:
                    dsp_flags.append("BS2B" if str(getattr(a_cfg, "widener_mode", "ms")) == "bs2b" else "M/S Wide")
                if a_cfg.volume > 100.5:
                    dsp_flags.append(f"PreLimVol:{int(a_cfg.volume)}%")
                if a_cfg.resample_quality == "soxr":
                    dsp_flags.append(f"SOXR->{ep.sample_rate or device_sample_rate_hz}Hz")
                dsp_flags.append(f"Limit:{a_cfg.limiter_ceiling_db:.1f}dBTP")

            dc = self._cached_display_caps
            eff_tc = str(_safe_prop("target-contrast") or dc.target_contrast_option)
            eff_tp = str(_safe_prop("target-peak") or self.config.video.target_peak)
            eff_tm_live = str(_safe_prop("tone-mapping") or self.config.video.tone_mapping)
            sub_pk_fallback = int(getattr(self.config.subtitles, "hdr_peak_nits", 203) or 203)
            sub_pk_raw = _safe_prop("sub-hdr-peak")
            if isinstance(sub_pk_raw, str) and sub_pk_raw.strip().lower() == "sdr":
                sub_pk_live = 203
            elif sub_pk_raw is None or sub_pk_raw == "":
                sub_pk_live = sub_pk_fallback
            else:
                try:
                    sub_pk_live = int(round(float(sub_pk_raw)))
                except (TypeError, ValueError):
                    sub_pk_live = sub_pk_fallback
            vcodec_short = vcodec.split("(")[0].strip() if vcodec else "N/A"
            if idle or is_audio_only:
                video_sig_path = "Audio-Only" if is_audio_only else "Idle"
            else:
                v_steps = [vcodec_short.upper(), hwdec if hwdec != "no" else "SW"]
                v_steps.append(f"{eff_tm_live}/{eff_tc}:1/{eff_tp}nit")
                if shaders:
                    v_steps.append(f"{len(shaders)} GLSL")
                v_steps.append(f"{vo_cur}({gpu_ctx})")
                video_sig_path = " -> ".join(v_steps)
            if idle or a_track is None:
                audio_sig_path = "Idle" if idle else "No audio"
            elif a_cfg.bit_perfect or self.config.video.profile == "bit_perfect":
                audio_sig_path = f"{acodec_disp} -> Bit-Perfect -> WASAPI Excl"
            elif a_cfg.hdmi_passthrough:
                audio_sig_path = f"{acodec_disp} -> Bitstream -> HDMI/SPDIF"
            else:
                a_steps = [f"{acodec_raw.upper() or 'PCM'} {in_ch} fltp"] + dsp_flags + [device_mode]
                audio_sig_path = " -> ".join(a_steps)

            # Peak meter (optional; never breaks stats if absent)
            peak_meta_raw = _safe_prop("af-metadata/peak")
            peak_meta = peak_meta_raw if isinstance(peak_meta_raw, dict) else {}
            pk_db = peak_meta.get("lavfi.astats.Overall.Peak_level", "-")
            rms_db = peak_meta.get("lavfi.astats.Overall.RMS_level", "-")
            pk_val_db: float | None = None
            rms_val_db: float | None = None
            try:
                if pk_db != "-":
                    pk_val_db = float(pk_db)
                    pk_str = f"{pk_val_db:.1f} dBFS"
                else:
                    pk_str = "-"
            except (TypeError, ValueError):
                pk_str = str(pk_db)
            try:
                if rms_db != "-":
                    rms_val_db = float(rms_db)
                    rms_str = f"{rms_val_db:.1f} dBFS"
                else:
                    rms_str = "-"
            except (TypeError, ValueError):
                rms_str = str(rms_db)

            collapsed_badge = format_collapsed_status_badge(
                resolution_bucket=res_bucket,
                hdr_short=hdr_short,
                audio_badge=track_compact_label,
                sample_rate_hz=in_sr,
                has_audio=bool(a_track is not None),
                is_idle=idle,
            )

            # Extended real telemetry for full Stats for Nerds HUD
            def _to_int(val: Any, default: int = 0) -> int:
                try:
                    return int(round(float(val)))
                except (TypeError, ValueError):
                    return default

            def _to_flt(val: Any, default: float = 0.0) -> float:
                try:
                    return float(val)
                except (TypeError, ValueError):
                    return default

            def _parse_int_opt(val: Any, fallback: int) -> int:
                if isinstance(val, str) and val.strip().lower() == "sdr":
                    return 203
                if val is None or val == "":
                    return fallback
                try:
                    return int(round(float(val)))
                except (TypeError, ValueError):
                    return fallback

            # Media / container / playback state
            media_path_val = self._current_item.path if self._current_item else str(_safe_prop("path", "") or "")
            media_filename = str(_safe_prop("filename", "") or (Path(media_path_val).name if media_path_val else ""))
            file_format = str(_safe_prop("file-format", "") or "-")
            file_size_bytes = _to_int(_safe_prop("file-size", 0))
            duration_s = _to_flt(_safe_prop("duration", 0.0)) if not idle else 0.0
            time_pos_s = _to_flt(_safe_prop("time-pos", 0.0)) if not idle else 0.0
            time_rem_s = _to_flt(_safe_prop("time-remaining", max(0.0, duration_s - time_pos_s))) if not idle else 0.0
            percent_pos = _to_flt(_safe_prop("percent-pos", 0.0)) if not idle else 0.0
            chapter_idx = _to_int(_safe_prop("chapter", -1), -1)
            chapter_cnt = _to_int(_safe_prop("chapters", 0))
            ch_meta = _safe_prop("chapter-metadata", {}) or {}
            chapter_title = str(ch_meta.get("title") or "") if isinstance(ch_meta, dict) else ""
            if not chapter_title and 0 <= chapter_idx < chapter_cnt:
                ch_list = _safe_prop("chapter-list", []) or []
                if isinstance(ch_list, (list, tuple)) and chapter_idx < len(ch_list) and isinstance(ch_list[chapter_idx], dict):
                    chapter_title = str(ch_list[chapter_idx].get("title") or "")
            edition_idx = _to_int(_safe_prop("current-edition", -1), -1)
            edition_cnt = _to_int(_safe_prop("edition-list/count", 0))
            v_track_cnt = sum(1 for t in tracks if t.get("type") == "video" and not t.get("albumart"))
            a_track_cnt = sum(1 for t in tracks if t.get("type") == "audio")
            s_track_cnt = sum(1 for t in tracks if t.get("type") == "sub")
            speed_val = _to_flt(_safe_prop("speed", self._cached_speed), self._cached_speed)
            vol_val = (
                float(a_cfg.volume)
                if self.is_audiophile_active()
                else _to_flt(_safe_prop("volume", a_cfg.volume), a_cfg.volume)
            )
            muted_val = bool(_safe_prop("mute", a_cfg.muted))
            loop_f_raw = _safe_prop("loop-file", "no")
            loop_file = "Off" if loop_f_raw in (False, "no", "", None) else ("File" if loop_f_raw in (True, "inf") else str(loop_f_raw))
            loop_p_raw = _safe_prop("loop-playlist", "no")
            loop_pl = "Off" if loop_p_raw in (False, "no", "", None) else ("All" if loop_p_raw in (True, "inf") else str(loop_p_raw))
            ab_a = _safe_prop("ab-loop-a", "no")
            ab_b = _safe_prop("ab-loop-b", "no")
            core_idle = bool(_safe_prop("core-idle", idle))
            seeking_val = bool(_safe_prop("seeking", False))
            eof_val = bool(_safe_prop("eof-reached", False))
            paused_cache = bool(_safe_prop("paused-for-cache", False))

            # Video geometry / decoder / sync
            dwidth = _to_int(vparams.get("dw") or vout.get("dw") or _safe_prop("dwidth", 0))
            dheight = _to_int(vparams.get("dh") or vout.get("dh") or _safe_prop("dheight", 0))
            par_val = _to_flt(vparams.get("par") or self._video_par or 1.0, 1.0)
            dar_val = _to_flt(vparams.get("aspect") or ((dwidth / dheight) if (dwidth > 0 and dheight > 0) else 0.0))
            video_crop_live = str(_safe_prop("video-crop", "") or self.config.video.crop or "None")
            panscan_live = _to_flt(_safe_prop("panscan", self.config.video.panscan), self.config.video.panscan)
            zoom_live = _to_flt(_safe_prop("video-zoom", 0.0))
            rotate_live = _to_int(vparams.get("rotate") or _safe_prop("video-rotate", 0))
            deint_active = bool(_safe_prop("deinterlace-active", False))
            hwdec_interop = str(_safe_prop("hwdec-interop") or "-")
            sw_pix = str(vparams.get("pixelformat") or "-")
            hw_pix = str(vparams.get("hw-pixelformat") or "-")
            container_fps = _to_flt(_safe_prop("container-fps", 0.0))
            display_fps = _to_flt(_safe_prop("display-fps", dc.refresh_hz))
            frame_count_est = _to_int(_safe_prop("estimated-frame-count", 0))
            mistimed = _to_int(_safe_prop("mistimed-frame-count", 0))
            avsync_ms = _to_flt(_safe_prop("avsync", 0.0)) * 1000.0
            total_avsync_ms = _to_flt(_safe_prop("total-avsync-change", 0.0)) * 1000.0
            video_sync_mode = str(_safe_prop("video-sync") or "audio")
            vsync_ratio = _to_flt(_safe_prop("vsync-ratio", 1.0), 1.0)
            video_pts = _to_flt(_safe_prop("video-pts", 0.0))
            audio_pts = _to_flt(_safe_prop("audio-pts", 0.0))

            # Colorimetry / HDR / Picture / Shaders
            v_cfg = self.config.video
            src_chroma_loc = str(vparams.get("chroma-location") or "-")
            sig_peak = _to_flt(vparams.get("sig-peak") or 0.0)
            out_cm = str(vout.get("colormatrix") or "-")
            min_luma = _to_flt(vparams.get("min-luma") or 0.0)
            max_luma = _to_flt(vparams.get("max-luma") or 0.0)
            hdr_cmp_raw = _safe_prop("hdr-compute-peak")
            if hdr_cmp_raw is None:
                hdr_compute_live = v_cfg.hdr_compute_peak
            elif isinstance(hdr_cmp_raw, bool):
                hdr_compute_live = "yes" if hdr_cmp_raw else "no"
            else:
                hdr_compute_live = str(hdr_cmp_raw)
            hdr_pct_live = _to_flt(_safe_prop("hdr-peak-percentile") or 0.0)
            hdr_cr_live = _to_flt(_safe_prop("hdr-contrast-recovery") or v_cfg.hdr_contrast_recovery)
            hdr_cs_live = _to_flt(_safe_prop("hdr-contrast-smoothness") or 0.0)
            target_trc_live = str(_safe_prop("target-trc") or v_cfg.hdr_tone_trc)
            gamut_map_live = str(_safe_prop("gamut-mapping-mode") or v_cfg.gamut_mapping_mode)
            icc_auto_live = bool(_safe_prop("icc-profile-auto", v_cfg.icc_profile_auto))
            target_lut_name = Path(v_cfg.target_lut_path).name if v_cfg.target_lut_path else "None"
            lut_name = Path(v_cfg.lut_path).name if v_cfg.lut_path else "None"
            dither_live = str(_safe_prop("dither") or v_cfg.dither_algo)
            dither_depth_live = str(_safe_prop("dither-depth") or "auto")
            deband_live = bool(_safe_prop("deband", v_cfg.deband))
            if deband_live:
                db_it = _to_int(_safe_prop("deband-iterations", v_cfg.deband_iterations))
                db_th = _to_flt(_safe_prop("deband-threshold", v_cfg.deband_threshold))
                db_rg = _to_flt(_safe_prop("deband-range", v_cfg.deband_range))
                db_gr = _to_flt(_safe_prop("deband-grain", v_cfg.deband_grain))
                deband_sum = f"ON ({db_it}i / {db_th:.0f}t / {db_rg:.0f}r / {db_gr:.0f}g)"
            else:
                deband_sum = "OFF"
            fbo_fmt = str(_safe_prop("fbo-format") or "-")
            interp_live = bool(_safe_prop("interpolation", v_cfg.interpolation))
            tscale_live = str(_safe_prop("tscale") or "-")
            vf_raw = _safe_prop("vf", []) or []
            vf_names: list[str] = []
            if isinstance(vf_raw, (list, tuple)):
                for f_item in vf_raw:
                    if isinstance(f_item, dict):
                        vf_names.append(str(f_item.get("name") or f_item.get("label") or "?"))
                    else:
                        vf_names.append(str(f_item))
            bri_live = _to_flt(_safe_prop("brightness", v_cfg.brightness))
            con_live = _to_flt(_safe_prop("contrast", v_cfg.contrast))
            sat_live = _to_flt(_safe_prop("saturation", v_cfg.saturation))
            gam_live = _to_flt(_safe_prop("gamma", v_cfg.gamma))
            hue_live = _to_flt(_safe_prop("hue", v_cfg.hue))

            # Subtitles
            s_cfg = self.config.subtitles
            s_track = next((t for t in tracks if t.get("type") == "sub" and t.get("selected")), None)
            sub_id = str(s_track.get("id")) if s_track else "off"
            sub_lang = str(s_track.get("lang") or "") if s_track else ""
            sub_title = str(s_track.get("title") or "") if s_track else ""
            sub_codec = str(s_track.get("codec") or "") if s_track else ""
            sub_ext = bool(s_track.get("external")) if s_track else False
            sub_vis = bool(_safe_prop("sub-visibility", s_cfg.visibility))
            sub_delay_ms = _to_flt(_safe_prop("sub-delay", s_cfg.delay)) * 1000.0
            sub_speed = _to_flt(_safe_prop("sub-speed", 1.0), 1.0)
            sub_pos_y = _to_flt(_safe_prop("sub-pos", s_cfg.pos_y), s_cfg.pos_y)
            sub_font_size = _to_flt(_safe_prop("sub-font-size", s_cfg.font_size), s_cfg.font_size)
            sub_margins = bool(_safe_prop("sub-use-margins", s_cfg.place_in_black_bars))
            img_sub_pk_live = _parse_int_opt(_safe_prop("image-subs-hdr-peak"), sub_pk_fallback)

            # Audio details & live meter headroom/crest/clip status
            ao_vol = _to_flt(_safe_prop("ao-volume", -1.0), -1.0)
            ao_mute = bool(_safe_prop("ao-mute", False))
            pitch_corr = bool(_safe_prop("audio-pitch-correction", True))
            audio_spdif_live = str(_safe_prop("audio-spdif") or (a_cfg.spdif_codecs if a_cfg.hdmi_passthrough else "off"))
            audio_wait_open = _to_flt(_safe_prop("audio-wait-open", 0.0))
            lim_ceil = float(a_cfg.limiter_ceiling_db)
            crest_db: float | None = (pk_val_db - rms_val_db) if (pk_val_db is not None and rms_val_db is not None) else None
            headroom_lim_db: float | None = (lim_ceil - pk_val_db) if pk_val_db is not None else None
            if pk_val_db is None or not output_active:
                clip_status = "IDLE" if not output_active else "SAFE"
            elif pk_val_db > 0.0:
                clip_status = "CLIP"
            elif pk_val_db >= lim_ceil - 0.15:
                clip_status = "LIMITING"
            elif pk_val_db >= lim_ceil - 2.0:
                clip_status = "HOT"
            else:
                clip_status = "SAFE"

            custom_sofa = str(getattr(a_cfg, "hrtf_sofa_path", "") or "").strip()
            sofa_name = Path(custom_sofa).name if (custom_sofa and Path(custom_sofa).is_file()) else "MIT KEMAR"

            # Cache / Demuxer / Network
            cache_dur_s = _to_flt(_safe_prop("demuxer-cache-duration", 0.0))
            cache_pct = _to_int(_safe_prop("cache-buffering-state", 0))
            cache_speed_bps = _to_flt(_safe_prop("cache-speed", 0.0))
            via_net = bool(_safe_prop("demuxer-via-network", False))
            dcs_raw = _safe_prop("demuxer-cache-state", {}) or {}
            dcs = dcs_raw if isinstance(dcs_raw, dict) else {}
            dm_fw_bytes = _to_int(dcs.get("fw-bytes", 0))
            dm_total_bytes = _to_int(dcs.get("total-bytes", 0))
            dm_raw_rate = _to_flt(dcs.get("raw-input-rate", 0.0))
            dm_eof = bool(dcs.get("eof", False))
            dm_underrun = bool(dcs.get("underrun", False))

            # Fallback video bitrate estimate from file size & duration if live/header bitrate unavailable
            if vbit <= 0 and not is_audio_only and not idle and file_size_bytes > 0 and duration_s > 1.0:
                est_total_bps = (float(file_size_bytes) * 8.0) / float(duration_s)
                vbit_est = int(round(max(0.0, est_total_bps - float(track_bitrate_bps or 0))))
                if vbit_est > 0:
                    vbit = vbit_est
                    vbit_src = "avg"

            # Cached engine versions (queried once)
            if self._cached_engine_versions is None:
                la_raw = _safe_prop("libass-version")
                try:
                    la_h = f"{int(la_raw):08x}"
                    la_str = f"{int(la_h[0])}.{int(la_h[1:3])}.{int(la_h[3:5])}"
                except (TypeError, ValueError):
                    la_str = str(la_raw or "-")
                self._cached_engine_versions = {
                    "mpv_version": str(_safe_prop("mpv-version") or "-").replace("mpv ", ""),
                    "ffmpeg_version": str(_safe_prop("ffmpeg-version") or "-"),
                    "libass_version": la_str,
                }
            eng_vers = self._cached_engine_versions

            # Win32 process & system metrics
            ps = _sample_win32_proc_sys()
            now_wall = time.monotonic()
            cpu_100 = ps.get("cpu_100ns")
            if isinstance(cpu_100, int):
                if self._last_cpu_100ns is not None and (now_wall - self._last_cpu_wall) >= 0.35:
                    d_cpu_s = max(0, cpu_100 - self._last_cpu_100ns) / 1e7
                    d_wall = now_wall - self._last_cpu_wall
                    ncpu = max(1, os.cpu_count() or 1)
                    self._last_cpu_pct = max(0.0, min(100.0, (d_cpu_s / d_wall / ncpu) * 100.0))
                    self._last_cpu_100ns = cpu_100
                    self._last_cpu_wall = now_wall
                elif self._last_cpu_100ns is None:
                    self._last_cpu_100ns = cpu_100
                    self._last_cpu_wall = now_wall
            uptime_s = max(0.0, now_wall - self._proc_start_monotonic)
            link = describe_output(
                is_bluetooth=bool(ep.is_bluetooth),
                enumerator=ep.enumerator_name,
                device_name=ep.friendly_name,
                mix_rate=mix_sr,
                out_format=out_fmt,
                pcm_bitrate=device_bitrate_str,
                hw_format=(0, 0, 0) if is_exclusive else ep.hw_format,
                playing=output_active,
                reading=self.bluetooth_codec() if ep.is_bluetooth else None,
            )

            return {
                "idle": idle,
                "paused": paused,
                "core_idle": core_idle,
                "seeking": seeking_val,
                "eof_reached": eof_val,
                "paused_for_cache": paused_cache,
                "output_active": output_active,
                "is_bluetooth": bool(ep.is_bluetooth),
                "is_headphones": bool(ep.is_headphones),
                "is_audio_only": is_audio_only,
                "media_path": media_path_val,
                "media_filename": media_filename,
                "media_title": str(_safe_prop("media-title", "") or (self._current_item.title if self._current_item else "") or ""),
                "file_format": file_format,
                "file_size_bytes": file_size_bytes,
                "duration_s": duration_s,
                "time_pos_s": time_pos_s,
                "time_remaining_s": time_rem_s,
                "percent_pos": percent_pos,
                "chapter_index": chapter_idx,
                "chapter_count": chapter_cnt,
                "chapter_title": chapter_title,
                "edition_index": edition_idx,
                "edition_count": edition_cnt,
                "video_track_count": v_track_cnt,
                "audio_track_count": a_track_cnt,
                "sub_track_count": s_track_cnt,
                "speed": speed_val,
                "volume": vol_val,
                "muted": muted_val,
                "loop_file": loop_file,
                "loop_playlist": loop_pl,
                "ab_loop_a": str(ab_a),
                "ab_loop_b": str(ab_b),
                "profile": v_cfg.profile,
                "vo": vo_cur,
                "gpu_context": gpu_ctx,
                "gpu_api": v_cfg.gpu_api,
                "fbo_format": fbo_fmt,
                "is_integrated_gpu": bool(self._is_integrated_gpu),
                "gpu_name": self._gpu_name,
                "load_level": self.load_level(),
                "gpu_frame_ms": 0.0 if idle or is_audio_only else self._gpu_frame_ms,
                "driver_upscale_active": self.driver_upscaler_name() if self._driver_scale > 0.0 else "",
                "dither": dither_live,
                "dither_depth": dither_depth_live,
                "deband_summary": deband_sum,
                "width": w,
                "height": h,
                "dwidth": dwidth,
                "dheight": dheight,
                "par": par_val,
                "video_aspect": dar_val,
                "video_crop": video_crop_live,
                "detected_picture_rect": (
                    f"{self._active_picture_rect[2]}x{self._active_picture_rect[3]}+{self._active_picture_rect[0]}+{self._active_picture_rect[1]}"
                    if self._active_picture_rect
                    else "-"
                ),
                "panscan": panscan_live,
                "zoom": zoom_live,
                "rotate": rotate_live,
                "hflip": bool(v_cfg.hflip),
                "vflip": bool(v_cfg.vflip),
                "deinterlace_active": deint_active,
                "display_width": dw,
                "display_height": dh,
                "resolution_bucket": res_bucket,
                "resolution_str": resolution_str,
                "fps": fps,
                "container_fps": container_fps,
                "display_fps": display_fps,
                "frame_count_est": frame_count_est,
                "drops": drops,
                "vo_drops": vo_drops,
                "mistimed_frames": mistimed,
                "avsync_ms": avsync_ms,
                "total_avsync_change_ms": total_avsync_ms,
                "video_sync_mode": video_sync_mode,
                "vsync_ratio": vsync_ratio,
                "video_pts": video_pts,
                "audio_pts": audio_pts,
                "video_codec": vcodec,
                "video_bitrate_bps": vbit,
                "video_bitrate_is_live": bool(vbit_live > 0),
                "video_bitrate_source": vbit_src,
                "hwdec": hwdec,
                "hwdec_interop": hwdec_interop,
                "pixel_format": pix,
                "sw_pixel_format": sw_pix,
                "hw_pixel_format": hw_pix,
                "src_primaries": prim,
                "src_gamma": gamma,
                "src_colormatrix": cm,
                "src_levels": src_lvl,
                "src_chroma_loc": src_chroma_loc,
                "sig_peak": sig_peak,
                "out_primaries": out_prim,
                "out_gamma": out_gamma,
                "out_colormatrix": out_cm,
                "out_levels": out_lvl,
                "max_cll": max_cll,
                "max_fall": max_fall,
                "min_luma": min_luma,
                "max_luma": max_luma,
                "is_hdr_content": is_hdr_content,
                "windows_hdr_enabled": bool(hdr_info.enabled),
                "windows_hdr_supported": bool(hdr_info.supported),
                "hdr_mode": v_cfg.hdr_mode,
                "color_profile_name": v_cfg.color_profile_name,
                "look_summary": v_cfg.color_profile_name + (" (automatic)" if v_cfg.auto_look and self.video_kind else ""),
                "hdr_short": hdr_short,
                "hdr_detail": hdr_detail,
                "hdr_compute_peak": hdr_compute_live,
                "hdr_peak_percentile": hdr_pct_live,
                "hdr_contrast_recovery": hdr_cr_live,
                "hdr_contrast_smoothness": hdr_cs_live,
                "hdr_shadow_lift": float(v_cfg.hdr_shadow_lift),
                "hdr_bright_boost": float(v_cfg.hdr_bright_boost),
                "tone_mapping": eff_tm_live,
                "target_peak": eff_tp,
                "target_contrast": eff_tc,
                "target_trc": target_trc_live,
                "gamut_mapping_mode": gamut_map_live,
                "icc_profile_auto": icc_auto_live,
                "target_lut_name": target_lut_name,
                "lut_name": lut_name,
                "brightness": bri_live,
                "contrast": con_live,
                "saturation": sat_live,
                "gamma": gam_live,
                "hue": hue_live,
                "exposure_boost": float(v_cfg.exposure_boost),
                "filmic_contrast": float(v_cfg.filmic_contrast),
                "vibrance": float(v_cfg.vibrance),
                "adaptive_dr": float(v_cfg.adaptive_dr),
                "shadows": float(v_cfg.shadows),
                "highlights": float(v_cfg.highlights),
                "sharpen": float(v_cfg.sharpen),
                "noise_reduction": v_cfg.noise_reduction,
                "noise_reduction_mode": v_cfg.noise_reduction_mode,
                "interpolation": interp_live,
                "tscale": tscale_live,
                "vf_names": vf_names,
                "sub_hdr_peak": sub_pk_live,
                "image_subs_hdr_peak": img_sub_pk_live,
                "sub_id": sub_id,
                "sub_lang": sub_lang,
                "sub_title": sub_title,
                "sub_codec": sub_codec,
                "sub_external": sub_ext,
                "sub_visibility": sub_vis,
                "sub_delay_ms": sub_delay_ms,
                "sub_speed": sub_speed,
                "sub_pos_y": sub_pos_y,
                "sub_font": s_cfg.font,
                "sub_font_size": sub_font_size,
                "sub_color": s_cfg.color,
                "sub_use_margins": sub_margins,
                "dual_sub_enabled": bool(s_cfg.dual_enabled),
                "secondary_sid": str(s_cfg.secondary_sid),
                "display_summary": dc.summary_line(),
                "display_gdi_name": dc.gdi_name,
                "display_pnp_id": dc.pnp_id,
                "display_model_name": dc.model_name,
                "display_is_internal": bool(dc.is_internal),
                "display_panel_class": dc.panel_class,
                "display_panel_label": PANEL_CLASS_SHORT.get(dc.panel_class, dc.panel_class),
                "display_diagonal_in": float(dc.diagonal_in),
                "display_refresh_hz": float(dc.refresh_hz),
                "display_bits_per_color": int(dc.bits_per_color),
                "display_peak_nits": int(dc.peak_nits),
                "display_contrast_ratio": int(dc.contrast_ratio),
                "display_gamut_srgb_pct": float(dc.gamut_srgb_pct),
                "display_gamut_p3_pct": float(dc.gamut_p3_pct),
                "display_gamut_adobe_pct": float(dc.gamut_adobe_pct),
                "display_gamut_ntsc_pct": float(dc.gamut_ntsc_pct),
                "display_hdr_capable": bool(dc.hdr_capable),
                "display_hdr_enabled": bool(dc.hdr_enabled),
                "display_active_color_mode": int(dc.active_color_mode),
                "display_wide_color_enforced": bool(dc.wide_color_enforced),
                "display_sdr_white_nits": float(dc.sdr_white_nits),
                "display_room_lighting": dc.room_lighting,
                "display_effective_target_peak": int(dc.effective_target_peak),
                "display_confidence": dc.confidence,
                "display_tuning_mode": v_cfg.display_tuning_mode,
                "viewing_room": v_cfg.viewing_room,
                "cinema_motion_mode": v_cfg.cinema_motion_mode,
                "film_grain_safe_deband": bool(v_cfg.film_grain_safe_deband),
                "hw_screen_brightness": int(v_cfg.hw_screen_brightness),
                "video_signal_path": video_sig_path,
                "audio_signal_path": audio_sig_path,
                "scalers": f"{v_cfg.scale}/{v_cfg.cscale}/{v_cfg.dscale}",
                "shaders": shaders,
                "shader_names": shader_names,
                "upscale_bypassed": should_bypass_upscaling_shaders((w, h), (dw, dh)),
                "has_audio_track": bool(a_track is not None),
                "audio_id": str(a_track.get("id")) if a_track else "off",
                "audio_lang": str(a_track.get("lang") or "") if a_track else "",
                "audio_title": str(a_track.get("title") or "") if a_track else "",
                "audio_codec": acodec_disp,
                "audio_codec_raw": acodec_raw,
                "is_lossless_audio": is_lossless,
                "track_bitrate_bps": track_bitrate_bps,
                "track_bitrate_is_live": track_bitrate_is_live,
                "track_bitrate_str": track_bitrate_str,
                "track_sample_rate_hz": in_sr,
                "track_sample_rate_str": track_sample_rate_str,
                "track_channels": in_ch_cnt,
                "track_channel_layout": in_ch,
                "track_format": in_fmt,
                "track_bit_depth": track_bit_depth,
                "track_compact_label": track_compact_label,
                "track_full_label": track_full_label,
                "replaygain_mode": a_cfg.replaygain,
                "replaygain_preamp": float(a_cfg.replaygain_preamp),
                "audio_pitch_correction": pitch_corr,
                "gapless": a_cfg.gapless,
                "device_id": ep.device_id,
                "device_name": ep.friendly_name or "Default",
                "enumerator_name": ep.enumerator_name or "",
                "device_type": ep_type,
                "device_mode": device_mode,
                "is_exclusive": is_exclusive,
                "period_ms": float(ep.period_ms),
                "min_period_ms": float(ep.min_period_ms),
                "ao_volume": ao_vol,
                "ao_mute": ao_mute,
                "audio_spdif": audio_spdif_live,
                "audio_wait_open": audio_wait_open,
                "device_sample_rate_hz": device_sample_rate_hz,
                "device_sample_rate_str": device_sample_rate_str,
                "device_channels": device_channels,
                "device_bits_per_sample": device_bits_per_sample,
                "device_valid_bits_per_sample": device_valid_bits,
                "device_out_format": out_fmt,
                "device_bitrate_bps": device_bitrate_bps,
                "device_bitrate_str": device_bitrate_str,
                **link,
                "device_mix_rate_hz": mix_sr,
                "device_mix_channels": mix_ch,
                "device_mix_bits": mix_bits,
                "device_mix_valid_bits": mix_valid_bits,
                "device_mix_bitrate_bps": mix_bps,
                "device_mix_str": mix_str,
                "audio_buffer_s": 0.35 if ep.is_bluetooth else 0.20,
                "audio_delay_s": float(a_cfg.audio_delay),
                "active_output_profile": a_cfg.active_output_profile,
                "force_headphones_override": bool(a_cfg.force_headphones_override),
                "audio_output_mode": a_cfg.audio_output_mode,
                "sofa_name": sofa_name,
                "hrtf_gain_db": float(a_cfg.hrtf_gain_db),
                "lfe_mix": float(a_cfg.lfe_mix),
                "subsonic_hpf_hz": float(a_cfg.subsonic_hpf_hz),
                "cinema_dynamic_mode": str(a_cfg.cinema_dynamic_mode),
                "dialogue_boost_db": float(a_cfg.dialogue_boost_db),
                "cinema_room_ext": float(a_cfg.cinema_room_ext),
                "virtual_bass_mode": str(a_cfg.virtual_bass_mode),
                "eq_enabled": bool(a_cfg.eq_enabled),
                "eq_bands_count": int(a_cfg.eq_bands_count),
                "eq_2pass": bool(a_cfg.eq_2pass),
                "eq_engine": a_cfg.eq_engine,
                "eq_freq_mode": a_cfg.eq_freq_mode,
                "eq_preset_name": a_cfg.eq_preset_name,
                "preamp_db": float(a_cfg.preamp_db),
                "compressor_enabled": bool(a_cfg.compressor_enabled),
                "drc_dialogue_clarity": bool(a_cfg.drc_dialogue_clarity),
                "stereo_widener_enabled": bool(a_cfg.stereo_widener_enabled),
                "widener_mode": a_cfg.widener_mode,
                "stereo_mode": a_cfg.stereo_mode,
                "balance": float(a_cfg.balance),
                "bass_db": float(a_cfg.bass_db),
                "treble_db": float(a_cfg.treble_db),
                "fletcher_munson_contour": bool(a_cfg.fletcher_munson_contour),
                "normalizer_enabled": bool(a_cfg.normalizer_enabled),
                "resample_quality": a_cfg.resample_quality,
                "content_auto_mode": bool(a_cfg.content_auto_mode),
                "user_tuned": bool(a_cfg.user_tuned),
                "limiter_ceiling_db": lim_ceil,
                "dsp_flags": dsp_flags,
                "dsp_summary": " | ".join(dsp_flags),
                "peak_db_str": pk_str,
                "rms_db_str": rms_str,
                "peak_db": pk_val_db,
                "rms_db": rms_val_db,
                "crest_db": crest_db,
                "headroom_to_limiter_db": headroom_lim_db,
                "clip_status": clip_status,
                "af_count": self.get_active_af_count(),
                "demuxer_cache_duration_s": cache_dur_s,
                "cache_buffering_pct": cache_pct,
                "cache_speed_bps": cache_speed_bps,
                "demuxer_fw_bytes": dm_fw_bytes,
                "demuxer_total_bytes": dm_total_bytes,
                "demuxer_raw_input_rate_bps": dm_raw_rate,
                "demuxer_eof": dm_eof,
                "demuxer_underrun": dm_underrun,
                "demuxer_via_network": via_net,
                "rvl_version": __version__,
                "mpv_version": eng_vers["mpv_version"],
                "ffmpeg_version": eng_vers["ffmpeg_version"],
                "libass_version": eng_vers["libass_version"],
                "pid": ps["pid"],
                "proc_ws_mb": ps["proc_ws_mb"],
                "proc_private_mb": ps["proc_private_mb"],
                "proc_peak_ws_mb": ps["proc_peak_ws_mb"],
                "proc_cpu_pct": self._last_cpu_pct,
                "proc_uptime_s": uptime_s,
                "sys_ram_used_gb": ps["sys_ram_used_gb"],
                "sys_ram_total_gb": ps["sys_ram_total_gb"],
                "sys_ram_pct": ps["sys_ram_pct"],
                "app_style": self.config.interface.app_style,
                "win11_backdrop": self.config.interface.win11_backdrop,
                "reduce_transparency": bool(self.config.interface.reduce_transparency),
                "refresh_rate_ms": 500,
                "collapsed_badge_text": collapsed_badge,
            }
        except Exception:
            return {
                "idle": True,
                "is_audio_only": False,
                "resolution_bucket": "No Media",
                "resolution_str": "No Media",
                "hdr_short": "SDR",
                "hdr_detail": "SDR",
                "track_bitrate_str": "Unavailable",
                "track_sample_rate_str": "Unavailable",
                "device_name": "Default",
                "device_bitrate_str": "Unavailable",
                "device_sample_rate_str": "Unavailable",
                "collapsed_badge_text": "No Media | SDR | - | -",
            }

    def _render_stats_overlay(self) -> None:
        if not self.stats_visible:
            return
        try:
            self._sample_gpu_time()
            snap = self.get_stats_snapshot()
            self.stats_updated.emit(snap)
        except Exception:
            pass

    # --- Keep playback smooth ---

    def _load_key(self) -> tuple:
        v = self.config.video
        return (self._video_width, self._video_height, round(self._source_fps), v.upscale_preset, v.noise_reduction, v.interpolation)

    def load_level(self) -> int:
        """0 = the picture is drawn as chosen, 1 = lighter upscaler, 2 = no upscaler, to avoid dropped frames."""
        if self._is_audio_only or self._video_width <= 0:
            return 0
        return playback_load_level(
            self.config,
            (self._video_width, self._video_height),
            self._cached_display_resolution,
            self._source_fps,
            bool(self._is_integrated_gpu),
            self._driver_scale > 0.0,
            self._load_levels.get(self._load_key(), 0),
        )

    def _watch_load(self) -> None:
        """Once a second: when the graphics card keeps missing frames, draw this kind of video more simply."""
        v = self.config.video
        if (
            self._is_shutdown
            or self._is_paused
            or self._is_audio_only
            or self._current_item is None
            or self._video_width <= 0
            or self._fs_transitioning
            or not v.keep_smooth
            or v.profile == "bit_perfect"
            or v.upscale_preset == "custom"
        ):
            self._load_last_drops = None
            self._load_recent.clear()
            return
        drops = int(self.get_prop("frame-drop-count", 0) or 0)
        last, self._load_last_drops = self._load_last_drops, drops
        if last is None or time.monotonic() < self._load_quiet_until:
            self._load_recent.clear()
            return
        self._load_recent.append(max(0, drops - last))
        if not self._load_recent[-1]:
            return
        self._sample_gpu_time()
        fps = float(self.get_prop("display-fps", 0.0) or 0.0) if v.interpolation else self._source_fps
        level = self.load_level()
        bad_seconds = sum(n > 0 for n in self._load_recent)
        if bad_seconds < 3 or sum(self._load_recent) < 8 or fps < 1.0 or level >= 2 or self._gpu_frame_ms < 600.0 / fps:
            return  # short hiccup, or something other than the graphics card is slow
        self._load_levels[self._load_key()] = level + 1
        self._load_recent.clear()
        self._load_quiet_until = time.monotonic() + 3.0
        self.apply_config(self.config)
        self.show_osd("Using a lighter upscaler to keep this video smooth")
        self.driver_upscale_changed.emit()

    def _sample_gpu_time(self) -> None:
        """Measure the graphics time per frame off the UI thread: mpv answers only between two frames."""
        t = self._gpu_time_thread
        if (t is not None and t.is_alive()) or self._is_shutdown or self._is_audio_only or self._current_item is None:
            return
        self._gpu_time_thread = threading.Thread(target=self._read_gpu_time, name="rvl-gpu-time", daemon=True)
        self._gpu_time_thread.start()

    def _read_gpu_time(self) -> None:
        try:
            passes = (self.get_prop("vo-passes", None) or {}).get("fresh") or []
            recent = [list(p.get("samples") or [])[-12:] for p in passes]
            self._gpu_frame_ms = sum(sum(s) / len(s) for s in recent if s) / 1e6
        except Exception:
            self._gpu_frame_ms = 0.0

    def get_audio_devices(self) -> list[dict[str, str]]:
        devs = self.get_prop("audio-device-list", []) or []
        return [
            {"name": str(d.get("name", "")), "description": str(d.get("description", ""))}
            for d in devs
            if isinstance(d, dict)
        ]

    def get_media_snapshot(self) -> dict[str, Any]:
        """Collect rich stream/codec/HDR metadata for Media Information & Audio View."""
        return {
            "path": self.get_prop("path", ""),
            "filename": self.get_prop("filename", ""),
            "media_title": self.get_prop("media-title", ""),
            "file_format": self.get_prop("file-format", ""),
            "file_size": self.get_prop("file-size", 0),
            "duration": self.get_prop("duration", 0.0),
            "video_codec": self.get_prop("video-codec", ""),
            "video_bitrate": self.get_prop("video-bitrate", 0),
            "video_params": self.get_prop("video-params", {}) or {},
            "hwdec_current": self.get_prop("hwdec-current", "none"),
            "fps": self.get_prop("estimated-vf-fps") or self.get_prop("container-fps") or 0.0,
            "drops": int(self.get_prop("frame-drop-count", 0) or 0) + int(self.get_prop("decoder-frame-drop-count", 0) or 0),
            "audio_codec": self.get_prop("audio-codec", ""),
            "audio_bitrate": self.get_prop("audio-bitrate", 0),
            "audio_params": self.get_prop("audio-params", {}) or {},
            "audio_out_params": self.get_prop("audio-out-params", {}) or {},
            "metadata": self.get_prop("metadata", {}) or {},
            "tracks": self.get_prop("track-list", []) or [],
            "chapters": self.get_prop("chapter-list", []) or [],
            "editions": self.get_prop("edition-list", []) or [],
            "current_edition": self.get_prop("current-edition", -1),
        }

    def shutdown(self) -> None:
        self._is_shutdown = True
        self._crop_detect_gen += 1
        if self._crop_detect_cancel is not None:
            self._crop_detect_cancel.set()
            self._crop_detect_cancel = None
        self._endpoint_poll_in_flight = False
        self._stats_timer.stop()
        self._load_timer.stop()
        self._endpoint_timer.stop()
        if self._gpu_time_thread is not None:
            self._gpu_time_thread.join(1.0)
        self._refresh_mgr.restore()
        self._brightness_mgr.restore()
        try:
            self.player.terminate()
        except Exception:
            pass
