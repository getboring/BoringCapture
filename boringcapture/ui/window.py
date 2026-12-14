# SPDX-License-Identifier: MIT
"""Main GTK4 / Libadwaita application window and live media controller."""

import collections
import datetime
import gc
import os
import shutil
import threading
import time

from .. import (
    APP_ID,
    MODES,
    NO_SIGNAL_SIZES,
    PROFILES,
    REPLAY_MAX_BYTES,
    REPLAY_MAX_SECONDS,
    config,
    gi_env,
)
from ..desktop import launch_uri_native
from ..hal.adb import detect_adb_device, send_adb_async
from ..hal.audio import find_audio_source, list_audio_sinks
from ..hal.hid_ms2109 import probe_ms2109_hidraw
from ..hal.usb_reset import enable_v4l2loopback_via_pkexec, is_v4l2loopback_installed, reset_usb_capture_card
from ..hal.v4l2 import (
    V4L2_TO_GST_FORMAT,
    discover_capture_cards,
    enumerate_v4l2_modes,
    find_device_holder,
    find_v4l2loopback_device,
    query_procamp_ranges,
    set_procamp,
)
from ..media.encoders import iter_video_encoder_candidates, select_audio_encoder
from ..media.pipelines import is_flat_bgra_frame, make_silence_pcm_buffer, safe_teardown_gst
from ..media.snapshot import encode_bgra_to_png_native, extract_sample_bgra, scan_qr_from_bgra
from ..recovery import RecoveryBackoff
from .dialogs import show_shortcuts_dialog
from .popovers import (
    build_audio_popover,
    build_color_popover,
    build_remote_popover,
    build_view_popover,
)

Adw, Gdk, Gio, GLib, Gst, Gtk = gi_env.ensure_gui_libs()


class BoringCaptureWindow(Adw.ApplicationWindow):
    def __init__(self, app, cli_args):
        super().__init__(application=app, title="BoringCapture")
        self.cli_args = cli_args
        if getattr(cli_args, "no_config", False):
            config.set_ephemeral_mode(True)
        self.cfg = config.load_settings()

        if cli_args.mode:
            self.cfg["mode"] = cli_args.mode
            self.cfg["custom_mode"] = None
        if cli_args.profile:
            self.cfg["profile"] = cli_args.profile
            self.cfg["procamp"] = dict(PROFILES[cli_args.profile])
        if cli_args.audio is True:
            self.cfg["audio_enabled"] = True
            self.cfg["muted"] = False
        elif cli_args.audio is False:
            self.cfg["audio_enabled"] = False
            self.cfg["muted"] = True
        if cli_args.vcam is True:
            self.cfg["vcam_enabled"] = True
        if cli_args.borderless is True:
            self.cfg["borderless"] = True
        if cli_args.hud is True:
            self.cfg["show_hud"] = True
        if getattr(cli_args, "background_hub", None) is True:
            self.cfg["background_hub"] = True
        if getattr(cli_args, "codec_policy", None):
            self.cfg["codec_policy"] = cli_args.codec_policy

        self.set_default_size(int(self.cfg.get("window_w", 1280)), int(self.cfg.get("window_h", 768)))
        self.set_size_request(780, 440)

        # Runtime state
        self.cards = []
        self.active_card = None
        self.active_usb_key = None
        self._active_card_fp = None
        self.discovered_modes = []
        self.hid_info = {}
        self.decoder_label = "VA-API"
        self.force_cpu = bool(cli_args.cpu)
        self.vpipe = None
        self.apipe = None
        self.psrc = None
        self.avol = None
        self.aqueue = None
        self.vsink = None
        self.rec_valve = None
        self.rec_appsink = None
        self.arec_valve = None
        self.arec_appsink = None
        self.vcam_valve = None
        self.vcam_appsink = None
        self.vcam_pipe = None
        self.vcam_appsrc = None
        self.vcam_lock = threading.Lock()
        self.vcam_start_mono = 0.0
        self.audio_source_name = None
        self.audio_sinks_cache = []
        self.audio_retry_id = None
        self._verify_timer_id = None
        self._inhibit_cookie = 0
        self._dbus_inhibit_cookie = 0
        self._is_fullscreen = False
        self._closed_once = False
        self.header_hide_id = None
        self.remote_mode = False
        self.adb_device = None
        self._adb_busy = False
        self._updating_sliders = False
        self._updating_dropdowns = False
        self._save_timer_id = None
        self._procamp_timer_id = None
        self._procamp_pending = {}
        self._delay_timer_id = None
        self.video_backoff = RecoveryBackoff()
        self.audio_backoff = RecoveryBackoff()

        # Frame stats, Eco-Mode, and 30s Replay Ring Buffer
        self.frame_lock = threading.Lock()
        self.frame_count = 0
        self.eco_dropped_frames = 0
        self.eco_active = False
        self._eco_pass_counter = 0
        self.last_fps_ts = time.monotonic()
        self.measured_fps = 0.0
        self.no_signal_streak = 0
        self.flat_frame_streak = 0
        self._last_flat_bgr = None
        self.is_no_signal = False
        self.last_audio_ts = 0.0
        self.audio_alive = False
        self.replay_buf = collections.deque()
        self.replay_bytes = 0
        self.replay_audio_buf = collections.deque()
        self.replay_audio_bytes = 0
        self.replay_saving = False

        # Live single-decode recording state
        self.recording = False
        self.rec_pipe = None
        self.rec_appsrc = None
        self.rec_audio_appsrc = None
        self.rec_audio_packets = 0
        self.rec_path = None
        self.rec_start_mono = 0.0
        self.rec_frame_idx = 0
        self.rec_lock = threading.Lock()

        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        self._install_css()
        self._build_ui()
        self._bind_shortcuts()

        if self.cfg.get("borderless"):
            self._apply_borderless(True)
        self.hud_box.set_visible(bool(self.cfg.get("show_hud")))

        self.connect("close-request", self._on_close_request)
        self.connect("notify::fullscreened", self._on_fullscreen_changed)

        GLib.idle_add(self._start_or_reconnect)
        self.watchdog_id = GLib.timeout_add(700, self._watchdog_tick)
        self.stats_id = GLib.timeout_add(1000, self._stats_tick)
        self.adb_poll_id = GLib.timeout_add(4000, self._poll_adb)
        GLib.timeout_add(300, self._poll_adb_once)

    def _active_mode_tuple(self):
        cm = self.cfg.get("custom_mode")
        if isinstance(cm, dict) and cm.get("w") and cm.get("h") and cm.get("fps"):
            w, h, fps = int(cm["w"]), int(cm["h"]), int(cm["fps"])
            fmt = str(cm.get("fmt") or "MJPG")
            lbl = f"{h}p{fps}" if fmt == "MJPG" else f"{h}p{fps} {fmt}"
            return (w, h, fps, fmt, lbl)
        mkey = self.cfg.get("mode", "1080p30")
        w, h, fps, fmt = MODES.get(mkey, MODES["1080p30"])
        return (w, h, fps, fmt, mkey)

    def _output_dimensions(self, w: int, h: int) -> tuple[int, int]:
        rot_deg = int(self.cfg.get("rotation", 0))
        return (h, w) if rot_deg in (90, 270) else (w, h)

    def _install_css(self):
        css = b"""
        .video-canvas { background-color: #05070b; }
        .status-pill {
            padding: 3px 10px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 600;
            background: alpha(#ffffff, 0.10);
        }
        .status-live { color: #4ade80; background: alpha(#22c55e, 0.16); }
        .status-eco  { color: #38bdf8; background: alpha(#0ea5e9, 0.18); }
        .status-warn { color: #fbbf24; background: alpha(#f59e0b, 0.18); }
        .status-err  { color: #f87171; background: alpha(#ef4444, 0.18); }
        .rec-active  { background: #dc2626; color: #ffffff; font-weight: 700; }
        .vcam-active { background: #16a34a; color: #ffffff; font-weight: 600; }
        .remote-active { background: #2563eb; color: #ffffff; font-weight: 600; }
        .remote-banner {
            padding: 6px 14px;
            border-radius: 999px;
            background: alpha(#1d4ed8, 0.88);
            color: #ffffff;
            font-size: 12px;
            font-weight: 600;
            margin: 12px;
        }
        .telemetry-hud {
            padding: 8px 12px;
            border-radius: 10px;
            background: alpha(#060a14, 0.78);
            color: #e2e8f0;
            font-family: monospace;
            font-size: 11px;
            margin: 12px;
        }
        .overlay-header {
            background: linear-gradient(to bottom, alpha(#060a14, 0.94) 0%, alpha(#060a14, 0.80) 76%, alpha(#060a14, 0.0) 100%);
            color: #f8fafc;
        }
        .overlay-header button, .overlay-header menubutton > button {
            color: #f8fafc;
        }
        """
        prov = Gtk.CssProvider()
        prov.load_from_data(css)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _build_ui(self):
        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        self.root_overlay = Gtk.Overlay()
        self.root_overlay.add_css_class("video-canvas")
        self.toast_overlay.set_child(self.root_overlay)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(180)
        self.root_overlay.set_child(self.stack)

        self.aspect_frame = Gtk.AspectFrame(xalign=0.5, yalign=0.5, ratio=16.0 / 9.0, obey_child=True)
        self.aspect_frame.set_hexpand(True)
        self.aspect_frame.set_vexpand(True)

        self.picture = Gtk.Picture()
        self.picture.set_can_shrink(True)
        self.picture.set_hexpand(True)
        self.picture.set_vexpand(True)
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.aspect_frame.set_child(self.picture)
        self.stack.add_named(self.aspect_frame, "video")
        self._apply_aspect_mode()

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_video_click)
        self.picture.add_controller(click)

        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("video-display-symbolic")
        self.status_page.set_title("Waiting for HDMI Capture Card")
        self.status_page.set_description("Plug in your MS2109 or USB HDMI capture card — video will appear automatically.")
        self.btn_retry = Gtk.Button(label="Retry Now")
        self.btn_retry.add_css_class("suggested-action")
        self.btn_retry.add_css_class("pill")
        self.btn_retry.set_halign(Gtk.Align.CENTER)
        self.btn_retry.connect("clicked", lambda *_: (self.video_backoff.reset(), self._start_or_reconnect()))
        self.status_page.set_child(self.btn_retry)
        self.stack.add_named(self.status_page, "status")
        self.stack.set_visible_child_name("status")

        self.header_revealer = Gtk.Revealer()
        self.header_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.header_revealer.set_transition_duration(180)
        self.header_revealer.set_reveal_child(True)
        self.header_revealer.set_valign(Gtk.Align.START)
        self.header_revealer.set_halign(Gtk.Align.FILL)
        self.root_overlay.add_overlay(self.header_revealer)

        self.header = Adw.HeaderBar()
        self.header.add_css_class("flat")
        self.header.add_css_class("overlay-header")
        self.header_revealer.set_child(self.header)

        left_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.status_pill = Gtk.Label(label="Connecting…")
        self.status_pill.add_css_class("status-pill")
        self.status_pill.add_css_class("status-warn")
        left_box.append(self.status_pill)

        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        mode_box.add_css_class("linked")
        self.btn_1080 = Gtk.ToggleButton(label="1080p30")
        self.btn_720 = Gtk.ToggleButton(label="720p60")
        self.btn_720.set_group(self.btn_1080)
        if self.cfg["mode"] == "720p60":
            self.btn_720.set_active(True)
        else:
            self.btn_1080.set_active(True)
        self.btn_1080.connect("toggled", self._on_mode_toggled, "1080p30")
        self.btn_720.connect("toggled", self._on_mode_toggled, "720p60")
        mode_box.append(self.btn_1080)
        mode_box.append(self.btn_720)
        left_box.append(mode_box)
        self.header.pack_start(left_box)

        self.title_widget = Adw.WindowTitle(title="BoringCapture", subtitle="Scanning devices…")
        self.header.set_title_widget(self.title_widget)

        right_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)

        self.btn_vcam = Gtk.ToggleButton()
        vcam_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        vcam_box.append(Gtk.Image.new_from_icon_name("camera-web-symbolic"))
        self.vcam_label = Gtk.Label(label="Share")
        vcam_box.append(self.vcam_label)
        self.btn_vcam.set_child(vcam_box)
        self.btn_vcam.set_tooltip_text("Live HDMI Hub: Share as PipeWire Virtual Camera + Mic (V)")
        self.btn_vcam.set_active(bool(self.cfg.get("vcam_enabled", False)))
        if self.btn_vcam.get_active():
            self.btn_vcam.add_css_class("vcam-active")
            self.vcam_label.set_label("Live Cam")
        self.btn_vcam.connect("toggled", self._on_vcam_toggled)
        right_box.append(self.btn_vcam)

        self.btn_clip = Gtk.Button()
        clip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        clip_box.append(Gtk.Image.new_from_icon_name("media-skip-backward-symbolic"))
        clip_box.append(Gtk.Label(label="30s"))
        self.btn_clip.set_child(clip_box)
        self.btn_clip.set_tooltip_text("Instant Replay: Save Last 30 Seconds (C)")
        self.btn_clip.connect("clicked", self._on_save_replay_clicked)
        right_box.append(self.btn_clip)

        self.btn_rec = Gtk.Button()
        self.rec_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.rec_icon = Gtk.Image.new_from_icon_name("media-record-symbolic")
        self.rec_label = Gtk.Label(label="Rec")
        self.rec_btn_box.append(self.rec_icon)
        self.rec_btn_box.append(self.rec_label)
        self.btn_rec.set_child(self.rec_btn_box)
        self.btn_rec.set_tooltip_text("Record Video + Opus Audio (R)")
        self.btn_rec.connect("clicked", self._on_record_clicked)
        right_box.append(self.btn_rec)

        self.btn_snap = Gtk.Button.new_from_icon_name("camera-photo-symbolic")
        self.btn_snap.set_tooltip_text("Screenshot PNG + Copy to Clipboard (S)")
        self.btn_snap.connect("clicked", self._on_screenshot_clicked)
        right_box.append(self.btn_snap)

        self.btn_audio = Gtk.MenuButton()
        self.btn_audio.set_icon_name(
            "audio-volume-muted-symbolic" if self.cfg["muted"] else "audio-volume-high-symbolic"
        )
        self.btn_audio.set_tooltip_text("Audio: Mute (M), Output Device, Boost, Anti-Hum & A/V Sync")
        self.btn_audio.set_popover(build_audio_popover(self))
        right_box.append(self.btn_audio)

        self.btn_view = Gtk.MenuButton()
        self.btn_view.set_icon_name("video-display-symbolic")
        self.btn_view.set_tooltip_text("Source, Modes, PiP (Alt+B), Aspect, Rotate, QR Scan (X) & HUD (I)")
        self.btn_view.set_popover(build_view_popover(self))
        right_box.append(self.btn_view)

        self.btn_color = Gtk.MenuButton()
        self.btn_color.set_icon_name("preferences-color-symbolic")
        self.btn_color.set_tooltip_text("Hardware Color (V4L2 ProcAmp)")
        self.btn_color.set_popover(build_color_popover(self))
        right_box.append(self.btn_color)

        self.btn_remote = Gtk.MenuButton()
        self.btn_remote.set_icon_name("input-gaming-symbolic")
        self.btn_remote.set_tooltip_text("ADB Device Remote (T toggles keyboard control)")
        self.btn_remote.set_popover(build_remote_popover(self))
        self.btn_remote.set_visible(False)
        right_box.append(self.btn_remote)

        self.btn_fs = Gtk.Button.new_from_icon_name("view-fullscreen-symbolic")
        self.btn_fs.set_tooltip_text("Fullscreen (F / F11)")
        self.btn_fs.connect("clicked", lambda *_: self.toggle_fullscreen())
        right_box.append(self.btn_fs)

        self.header.pack_end(right_box)

        self.hud_box = Gtk.Label(label="Telemetry HUD")
        self.hud_box.add_css_class("telemetry-hud")
        self.hud_box.set_valign(Gtk.Align.END)
        self.hud_box.set_halign(Gtk.Align.START)
        self.hud_box.set_xalign(0)
        self.hud_box.set_visible(False)
        self.root_overlay.add_overlay(self.hud_box)

        self.remote_banner = Gtk.Label(
            label="ADB Remote Active — Arrows · Enter · Esc/Backspace (Back) · H (Home) · Press T to exit"
        )
        self.remote_banner.add_css_class("remote-banner")
        self.remote_banner.set_valign(Gtk.Align.END)
        self.remote_banner.set_halign(Gtk.Align.CENTER)
        self.remote_banner.set_visible(False)
        self.root_overlay.add_overlay(self.remote_banner)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_pointer_motion)
        self.root_overlay.add_controller(motion)

    def _send_adb(self, args_list):
        serial = self.adb_device[0] if self.adb_device else None
        send_adb_async(args_list, serial=serial)

    def _bind_shortcuts(self):
        kc = Gtk.EventControllerKey()
        kc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        kc.connect("key-pressed", self._on_key_pressed)
        self.add_controller(kc)

    def _on_key_pressed(self, _ctrl, keyval, _keycode, state):
        ctrl_mod = bool(state & Gdk.ModifierType.CONTROL_MASK)
        alt_mod = bool(state & Gdk.ModifierType.ALT_MASK)
        name = Gdk.keyval_name(keyval) or ""

        if (ctrl_mod and name.lower() == "q") or (not self.remote_mode and name.lower() == "q"):
            self.close()
            return True
        if name in ("F11",) or (not self.remote_mode and not alt_mod and name.lower() == "f"):
            self.toggle_fullscreen()
            return True
        if alt_mod and name.lower() == "b":
            self.sw_borderless.set_active(not self.sw_borderless.get_active())
            return True
        if name.lower() == "t" and self.adb_device and not ctrl_mod and not alt_mod:
            self.sw_remote.set_active(not self.remote_mode)
            return True

        if self.remote_mode and self.adb_device:
            adb_map = {
                "Up": "KEYCODE_DPAD_UP",
                "Down": "KEYCODE_DPAD_DOWN",
                "Left": "KEYCODE_DPAD_LEFT",
                "Right": "KEYCODE_DPAD_RIGHT",
                "Return": "KEYCODE_DPAD_CENTER",
                "KP_Enter": "KEYCODE_DPAD_CENTER",
                "Escape": "KEYCODE_BACK",
                "BackSpace": "KEYCODE_BACK",
                "Home": "KEYCODE_HOME",
                "h": "KEYCODE_HOME",
                "H": "KEYCODE_HOME",
                "space": "KEYCODE_MEDIA_PLAY_PAUSE",
                "plus": "KEYCODE_VOLUME_UP",
                "equal": "KEYCODE_VOLUME_UP",
                "minus": "KEYCODE_VOLUME_DOWN",
            }
            if name in adb_map:
                self._send_adb(["shell", "input", "keyevent", adb_map[name]])
                return True
            return False

        if name == "Escape" and self._is_fullscreen:
            self.unfullscreen()
            return True
        if name == "1" and not ctrl_mod and not alt_mod:
            self.btn_1080.set_active(True)
            return True
        if name == "2" and not ctrl_mod and not alt_mod:
            self.btn_720.set_active(True)
            return True
        if name.lower() == "m" and not ctrl_mod:
            self.sw_audio.set_active(not self.sw_audio.get_active())
            return True
        if name.lower() == "s" and not ctrl_mod:
            self._on_screenshot_clicked()
            return True
        if name.lower() == "r" and not ctrl_mod:
            self._on_record_clicked()
            return True
        if name.lower() == "c" and not ctrl_mod:
            self._on_save_replay_clicked()
            return True
        if name.lower() == "v" and not ctrl_mod:
            self.btn_vcam.set_active(not self.btn_vcam.get_active())
            return True
        if name.lower() == "i" and not ctrl_mod:
            self.sw_hud.set_active(not self.sw_hud.get_active())
            return True
        if name.lower() == "x" and not ctrl_mod:
            self._on_scan_qr_clicked()
            return True
        if name in ("question", "F1") and not ctrl_mod and not alt_mod:
            self._show_shortcuts_dialog()
            return True
        return False

    def _show_shortcuts_dialog(self):
        show_shortcuts_dialog(self)

    def _update_inhibit(self, want_inhibit: bool):
        """Prevent display dimming/sleep while live HDMI video is actively playing; release when idle."""
        app = self.get_application()
        if want_inhibit:
            if self._inhibit_cookie == 0 and self._dbus_inhibit_cookie == 0:
                cookie = 0
                if app is not None:
                    try:
                        cookie = int(app.inhibit(self, Gtk.ApplicationInhibitFlags.IDLE, "Live HDMI video playing"))
                    except Exception:
                        cookie = 0
                if cookie:
                    self._inhibit_cookie = cookie
                else:
                    try:
                        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                        res = bus.call_sync(
                            "org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver",
                            "org.freedesktop.ScreenSaver", "Inhibit",
                            GLib.Variant("(ss)", ("BoringCapture", "Live HDMI video playing")),
                            GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 1000, None,
                        )
                        self._dbus_inhibit_cookie = int(res.unpack()[0])
                    except Exception:
                        pass
        else:
            if self._inhibit_cookie and app is not None:
                try:
                    app.uninhibit(self._inhibit_cookie)
                except Exception:
                    pass
                self._inhibit_cookie = 0
            if self._dbus_inhibit_cookie:
                try:
                    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                    bus.call_sync(
                        "org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver",
                        "org.freedesktop.ScreenSaver", "UnInhibit",
                        GLib.Variant("(u)", (self._dbus_inhibit_cookie,)),
                        None, Gio.DBusCallFlags.NONE, 1000, None,
                    )
                except Exception:
                    pass
                self._dbus_inhibit_cookie = 0

    def _on_video_click(self, _gesture, n_press, _x, _y):
        if n_press == 2:
            self.toggle_fullscreen()

    def _should_autohide_header(self) -> bool:
        return self._is_fullscreen or bool(self.cfg.get("borderless", False))

    def toggle_fullscreen(self):
        if self._is_fullscreen:
            self.unfullscreen()
        else:
            self.fullscreen()

    def _on_fullscreen_changed(self, *_args):
        self._is_fullscreen = bool(self.get_property("fullscreened"))
        self.btn_fs.set_icon_name(
            "view-restore-symbolic" if self._is_fullscreen else "view-fullscreen-symbolic"
        )
        if self._should_autohide_header():
            self._schedule_header_hide()
        else:
            self._cancel_header_hide()
            self.header_revealer.set_reveal_child(True)
            self.picture.set_cursor_from_name(None)

    def _apply_borderless(self, enabled: bool):
        self.set_decorated(not enabled)
        if enabled:
            self._schedule_header_hide(1200)
        elif not self._is_fullscreen:
            self._cancel_header_hide()
            self.header_revealer.set_reveal_child(True)
            self.picture.set_cursor_from_name(None)

    def _apply_aspect_mode(self):
        mode = self.cfg.get("aspect_mode", "contain")
        if mode == "fill":
            self.aspect_frame.set_obey_child(True)
            self.picture.set_content_fit(Gtk.ContentFit.COVER)
        elif mode == "4:3":
            self.aspect_frame.set_obey_child(False)
            self.aspect_frame.set_ratio(4.0 / 3.0)
            self.picture.set_content_fit(Gtk.ContentFit.FILL)
        elif mode == "16:9":
            self.aspect_frame.set_obey_child(False)
            self.aspect_frame.set_ratio(16.0 / 9.0)
            self.picture.set_content_fit(Gtk.ContentFit.FILL)
        else:
            self.aspect_frame.set_obey_child(True)
            self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)

    def _on_pointer_motion(self, _ctrl, _x, y):
        if not self._should_autohide_header():
            return
        self.picture.set_cursor_from_name(None)
        if y < 64:
            self.header_revealer.set_reveal_child(True)
        self._schedule_header_hide(2500)

    def _any_popover_open(self) -> bool:
        return any(btn.get_active() for btn in (self.btn_audio, self.btn_view, self.btn_color, self.btn_remote))

    def _schedule_header_hide(self, ms=1800):
        self._cancel_header_hide()

        def _hide():
            self.header_hide_id = None
            if self._should_autohide_header() and not self._any_popover_open():
                self.header_revealer.set_reveal_child(False)
                self.picture.set_cursor_from_name("none")
            return False

        self.header_hide_id = GLib.timeout_add(ms, _hide)

    def _cancel_header_hide(self):
        if self.header_hide_id is not None:
            GLib.source_remove(self.header_hide_id)
            self.header_hide_id = None

    def show_toast(self, msg: str, timeout: int = 3, button_label: str = None, on_click=None):
        toast = Adw.Toast.new(GLib.markup_escape_text(msg))
        toast.set_timeout(timeout)
        if button_label and on_click:
            toast.set_button_label(button_label)
            toast.connect("button-clicked", lambda *_: on_click())
        self.toast_overlay.add_toast(toast)

    def _set_pill(self, text: str, style: str):
        self.status_pill.set_label(text)
        for cls in ("status-live", "status-eco", "status-warn", "status-err"):
            self.status_pill.remove_css_class(cls)
        self.status_pill.add_css_class(style)

    # ---------------- Pipeline Management ----------------

    def _teardown_pipelines(self):
        if self.audio_retry_id is not None:
            GLib.source_remove(self.audio_retry_id)
            self.audio_retry_id = None
        if self._verify_timer_id is not None:
            GLib.source_remove(self._verify_timer_id)
            self._verify_timer_id = None
        if self.recording:
            self._stop_recording(silent=True, wait=True)
        self._stop_vcam_pipe()
        if getattr(self, "picture", None) is not None:
            try:
                self.picture.set_paintable(None)
            except Exception:
                pass
        if self.rec_appsink is not None:
            try:
                self.rec_appsink.disconnect_by_func(self._on_rec_raw_sample)
            except Exception:
                pass
        if self.vcam_appsink is not None:
            try:
                self.vcam_appsink.disconnect_by_func(self._on_vcam_raw_sample)
            except Exception:
                pass
        if self.vpipe is not None:
            try:
                bus = self.vpipe.get_bus()
                if bus is not None:
                    bus.disconnect_by_func(self._on_video_bus_error)
            except Exception:
                pass
        safe_teardown_gst(self.vpipe)
        self.vpipe = None
        self.vsink = None
        self.rec_valve = None
        self.rec_appsink = None
        self.arec_valve = None
        self.arec_appsink = None
        self.vcam_valve = None
        self.vcam_appsink = None
        self._teardown_audio()
        gc.collect()

    def _teardown_audio(self):
        if self.arec_appsink is not None:
            try:
                self.arec_appsink.disconnect_by_func(self._on_rec_audio_sample)
            except Exception:
                pass
        if self.apipe is not None:
            try:
                bus = self.apipe.get_bus()
                if bus is not None:
                    bus.disconnect_by_func(self._on_audio_bus_error)
                    bus.disconnect_by_func(self._on_audio_level_msg)
            except Exception:
                pass
        safe_teardown_gst(self.apipe)
        self.apipe = None
        self.psrc = None
        self.avol = None
        self.aqueue = None
        self.arec_valve = None
        self.arec_appsink = None
        if getattr(self, "level_bar_l", None) is not None:
            self.level_bar_l.set_value(0.0)
            self.level_bar_r.set_value(0.0)
            self.lbl_audio_db.set_label("-∞ dB")

    def _refresh_card_and_mode_dropdowns(self):
        self._updating_dropdowns = True
        try:
            card_labels = [f"{c['label']} ({c['dev']})" for c in self.cards] or ["No capture card"]
            self.card_model.splice(0, self.card_model.get_n_items(), card_labels)
            if self.active_card:
                for i, c in enumerate(self.cards):
                    if c["dev"] == self.active_card["dev"]:
                        self.dd_card.set_selected(i)
                        break

            mode_labels = [f"{m['w']}x{m['h']} @ {m['fps']} fps ({m['fmt']})" for m in self.discovered_modes]
            if not mode_labels:
                mode_labels = ["1920x1080 @ 30 fps (MJPG)", "1280x720 @ 60 fps (MJPG)"]
            self.mode_model.splice(0, self.mode_model.get_n_items(), mode_labels)
            aw, ah, afps, afmt, _ = self._active_mode_tuple()
            for i, m in enumerate(self.discovered_modes):
                if m["w"] == aw and m["h"] == ah and m["fps"] == afps and m["fmt"] == afmt:
                    self.dd_mode.set_selected(i)
                    break
        finally:
            self._updating_dropdowns = False

    def _refresh_audio_sinks(self):
        self._updating_dropdowns = True
        try:
            self.audio_sinks_cache = list_audio_sinks()
            labels = ["System Default"] + [d for _, d in self.audio_sinks_cache]
            self.sink_model.splice(0, self.sink_model.get_n_items(), labels)
            cur = self.cfg.get("audio_output_sink") or ""
            sel = 0
            for idx, (name, _) in enumerate(self.audio_sinks_cache, start=1):
                if name == cur:
                    sel = idx
                    break
            self.dd_sink.set_selected(sel)
        finally:
            self._updating_dropdowns = False

    def _start_or_reconnect(self):
        self._teardown_pipelines()
        if getattr(self.cli_args, "test_pattern", False):
            self.active_card = {
                "dev": "test-pattern", "label": "SMPTE Test Pattern",
                "name": "SMPTE Test Pattern", "vid": "", "pid": "",
                "busnum": "test", "devnum": "0", "usb_sys": "", "speed": "virtual",
                "power_control": "on", "runtime_status": "active", "is_macro": False,
            }
            self.active_usb_key = ("test", "0", "test-pattern")
            self.discovered_modes = [
                {"fmt": "RAW", "w": 1920, "h": 1080, "fps": 30},
                {"fmt": "RAW", "w": 1280, "h": 720, "fps": 60},
            ]
            self._refresh_card_and_mode_dropdowns()
            self.title_widget.set_subtitle("SMPTE Test Pattern (virtual source)")
            w, h, fps, _fmt, mode_lbl = self._active_mode_tuple()
            if self._launch_video_pipeline("test-pattern", w, h, fps, "TEST", use_va=False):
                self.stack.set_visible_child_name("video")
                hub_tag = " · HUB" if self.cfg.get("vcam_enabled") else ""
                self._set_pill(f"● {mode_lbl} TEST{hub_tag}", "status-live")
                self.lbl_audio_node.set_label("Test pattern mode (no hardware audio)")
                self._update_inhibit(True)
            return False

        self.cards = discover_capture_cards()
        pref = self.cli_args.device or self.cfg.get("preferred_device")
        if pref:
            matched = [c for c in self.cards if c["dev"] == pref]
            if matched:
                self.active_card = matched[0]
            elif self.cli_args.device:
                self.active_card = {
                    "dev": self.cli_args.device, "label": self.cli_args.device,
                    "name": self.cli_args.device, "vid": "", "pid": "",
                    "busnum": "", "devnum": "", "usb_sys": "", "speed": "",
                    "power_control": "", "runtime_status": "", "is_macro": False,
                }
            else:
                self.active_card = self.cards[0] if self.cards else None
        else:
            self.active_card = self.cards[0] if self.cards else None

        if not self.active_card:
            self.active_usb_key = None
            self.discovered_modes = []
            self._refresh_card_and_mode_dropdowns()
            self.title_widget.set_subtitle("No capture card found")
            self._set_pill("Disconnected", "status-warn")
            self.status_page.set_title("Waiting for HDMI Capture Card")
            self.status_page.set_description("Plug in your MS2109 or USB HDMI capture card — video will appear automatically.")
            self.stack.set_visible_child_name("status")
            return False

        card = self.active_card
        self.active_usb_key = (card["busnum"], card["devnum"], card["dev"])
        card_fp = config.get_card_fingerprint(card)
        if card_fp and card_fp != self._active_card_fp:
            self._active_card_fp = card_fp
            if not self.cli_args.mode and not self.cli_args.profile:
                config.apply_device_profile(self.cfg, card)
        self.discovered_modes = enumerate_v4l2_modes(card["dev"])
        self._refresh_card_and_mode_dropdowns()
        self.hid_info = probe_ms2109_hidraw() if card.get("is_macro") else {}

        speed_txt = f" · {card['speed']} Mbps" if card.get("speed") else ""
        bottleneck_txt = " · USB 2.0 port (use USB 3.0)" if card.get("usb_bottleneck") else ""
        self.title_widget.set_subtitle(f"{card['label']} ({card['dev']}{speed_txt}{bottleneck_txt})")

        try:
            ranges = query_procamp_ranges(card["dev"])
            self._sync_slider_ranges(ranges)
            set_procamp(card["dev"], self.cfg["procamp"])
        except OSError as e:
            holder = find_device_holder(card["dev"])
            detail = f"Held by: {holder}" if holder else str(e)
            self._set_pill("Device Busy", "status-err")
            self.status_page.set_title(f"{card['dev']} Is Busy or Unavailable")
            self.status_page.set_description(detail)
            self.stack.set_visible_child_name("status")
            self.show_toast(f"Cannot open {card['dev']}: {detail}", timeout=5)
            return False

        w, h, fps, fmt, mode_lbl = self._active_mode_tuple()
        use_va = (
            (fmt == "MJPG")
            and (w % 64 == 0)
            and (not self.force_cpu)
            and bool(Gst.ElementFactory.find("vajpegdec") and Gst.ElementFactory.find("vapostproc"))
        )
        ok = self._launch_video_pipeline(card["dev"], w, h, fps, fmt, use_va=use_va)
        if not ok and use_va:
            ok = self._launch_video_pipeline(card["dev"], w, h, fps, fmt, use_va=False)
        if not ok and self.discovered_modes:
            fb = self.discovered_modes[0]
            if (fb["w"], fb["h"], fb["fps"], fb["fmt"]) != (w, h, fps, fmt):
                w, h, fps, fmt = fb["w"], fb["h"], fb["fps"], fb["fmt"]
                mode_lbl = f"{h}p{fps}" if fmt == "MJPG" else f"{h}p{fps} {fmt}"
                fb_va = (fmt == "MJPG") and (w % 64 == 0) and (not self.force_cpu) and bool(Gst.ElementFactory.find("vajpegdec") and Gst.ElementFactory.find("vapostproc"))
                ok = self._launch_video_pipeline(card["dev"], w, h, fps, fmt, use_va=fb_va) or (fb_va and self._launch_video_pipeline(card["dev"], w, h, fps, fmt, use_va=False))
                if ok:
                    self.cfg["custom_mode"] = dict(fb)
                    self.show_toast(f"Auto-selected supported card mode: {w}×{h}@{fps} ({fmt})")

        if not ok:
            self.video_backoff.failed(time.monotonic())
            holder = find_device_holder(card["dev"])
            detail = f"Held by {holder}. Close the other app to resume." if holder else f"Could not start V4L2 {fmt} {w}x{h}@{fps} stream."
            self._set_pill("Error", "status-err")
            self.status_page.set_title("Video Stream Failed")
            self.status_page.set_description(detail)
            self.stack.set_visible_child_name("status")
            self.show_toast(detail, timeout=5)
            return False

        self.stack.set_visible_child_name("video")
        hub_tag = " · HUB" if self.cfg.get("vcam_enabled") else ""
        self._set_pill(f"● {mode_lbl} {self.decoder_label}{hub_tag}", "status-live")

        if (self.cfg["audio_enabled"] and not self.cfg["muted"]) or self.cfg.get("vcam_enabled"):
            self._start_audio_with_retry(attempts_left=10)
        else:
            self.lbl_audio_node.set_label("Audio: muted")
        return False

    def _launch_video_pipeline(self, dev: str, w: int, h: int, fps: int, fmt: str, use_va: bool) -> bool:
        self.decoder_label = "VA-API" if use_va else "CPU"
        is_mjpeg = (fmt == "MJPG")
        vcam_on = bool(self.cfg.get("vcam_enabled", False)) and bool(Gst.ElementFactory.find("pipewiresink"))
        deint_on = bool(self.cfg.get("deinterlace", False)) and bool(Gst.ElementFactory.find("deinterlace"))
        rot_deg = int(self.cfg.get("rotation", 0))
        rot_map = {90: "clockwise", 180: "rotate-180", 270: "counterclockwise"}
        rot_el = f"videoflip method={rot_map[rot_deg]} ! " if (rot_deg in rot_map and Gst.ElementFactory.find("videoflip")) else ""
        deint_el = "deinterlace ! " if deint_on else ""

        if fmt == "TEST":
            self.decoder_label = "TEST"
            src_chain = (
                f"videotestsrc is-live=true pattern=smpte ! "
                f"video/x-raw,format=BGRA,width={w},height={h},framerate={fps}/1 ! "
                f"identity name=rawprobe ! "
                f"queue leaky=downstream max-size-buffers=2"
            )
            conv_base = "identity"
        elif is_mjpeg:
            src_chain = (
                f"v4l2src name=vsrc device={dev} io-mode=mmap ! "
                f"image/jpeg,width={w},height={h},framerate={fps}/1 ! "
                f"jpegparse name=jparse ! "
                f"queue leaky=downstream max-size-buffers=2 ! "
                f"{'vajpegdec' if use_va else 'jpegdec'}"
            )
            conv_base = "vapostproc ! video/x-raw,format=BGRA" if use_va else "videoconvert ! video/x-raw,format=BGRA"
        else:
            gst_fmt = V4L2_TO_GST_FORMAT.get(fmt, "YUY2" if fmt == "YUYV" else fmt)
            src_chain = (
                f"v4l2src name=vsrc device={dev} io-mode=mmap ! "
                f"video/x-raw,format={gst_fmt},width={w},height={h},framerate={fps}/1 ! "
                f"identity name=rawprobe ! "
                f"queue leaky=downstream max-size-buffers=2"
            )
            conv_base = "vapostproc ! video/x-raw,format=BGRA" if use_va else "videoconvert ! video/x-raw,format=BGRA"

        # Place deinterlace + rotation UPSTREAM of tee so Preview, Screenshots, Virtual Cam,
        # and Recordings all receive identical transformed frames (0% extra cost when off).
        pre_tee_xform = ""
        if deint_el or rot_el:
            pre_tee_xform = f" ! videoconvert ! {deint_el}{rot_el}videoconvert ! video/x-raw,format=BGRA"

        # Single hardware decode + single vapostproc BEFORE tee so radeonsi VA-API
        # VAMemory surfaces are never shared concurrently across multiple vapostproc threads.
        rec_branch = (
            f"vt. ! valve name=rec_valve drop=true ! "
            f"queue leaky=downstream max-size-buffers=6 ! "
            f"appsink name=rec_appsink emit-signals=true sync=false async=false max-buffers=2 drop=true"
        )

        # Decoupled Virtual Camera tap behind valve (0% cost when OFF; isolates PipeWire consumer disconnects!)
        vcam_branch = (
            f" vt. ! valve name=vcam_valve drop=true ! "
            f"queue leaky=downstream max-size-buffers=2 ! "
            f"appsink name=vcam_appsink emit-signals=true sync=false async=false max-buffers=1 drop=true"
        )

        # On raw capture modes (YUYV/NV12/UYVY/etc.), provide a lightweight JPEG replay ring tap
        raw_rep_branch = ""
        if (not is_mjpeg) and fmt != "TEST" and bool(self.cfg.get("replay_enabled", True)) and Gst.ElementFactory.find("jpegenc"):
            raw_rep_branch = (
                " vt. ! queue leaky=downstream max-size-buffers=2 ! "
                "videoconvert ! jpegenc quality=80 ! identity name=raw_jrep ! fakesink sync=false async=false"
            )

        desc = (
            f"{src_chain} ! {conv_base}{pre_tee_xform} ! tee name=vt "
            f"vt. ! queue leaky=downstream max-size-buffers=2 ! "
            f"gtk4paintablesink name=vsink sync=false enable-last-sample=true "
            f"{rec_branch}"
            f"{vcam_branch}"
            f"{raw_rep_branch}"
        )

        try:
            pipe = Gst.parse_launch(desc)
        except Exception as e:
            config.log_event(f"parse_launch failed ({self.decoder_label}): {e}")
            return False

        vsink = pipe.get_by_name("vsink")
        rec_valve = pipe.get_by_name("rec_valve")
        rec_appsink = pipe.get_by_name("rec_appsink")
        vcam_valve = pipe.get_by_name("vcam_valve")
        vcam_appsink = pipe.get_by_name("vcam_appsink")
        if vsink is None:
            safe_teardown_gst(pipe, has_watch=False)
            return False

        paintable = vsink.get_property("paintable")
        self.picture.set_paintable(paintable)

        if rec_appsink is not None:
            rec_appsink.connect("new-sample", self._on_rec_raw_sample)
        if vcam_appsink is not None:
            vcam_appsink.connect("new-sample", self._on_vcam_raw_sample)

        if is_mjpeg:
            jparse = pipe.get_by_name("jparse")
            if jparse is not None:
                jparse.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._on_jpeg_buffer)
        else:
            rprobe = pipe.get_by_name("rawprobe")
            if rprobe is not None:
                rprobe.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._on_raw_buffer)
            rjrep = pipe.get_by_name("raw_jrep")
            if rjrep is not None:
                rjrep.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._on_raw_replay_jpeg)

        bus = pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_video_bus_error)

        ret = pipe.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            safe_teardown_gst(pipe)
            return False

        state_ret, _, _ = pipe.get_state(800 * Gst.MSECOND)
        if state_ret == Gst.StateChangeReturn.FAILURE:
            safe_teardown_gst(pipe)
            return False

        self.vpipe = pipe
        self.vsink = vsink
        self.rec_valve = rec_valve
        self.rec_appsink = rec_appsink
        self.vcam_valve = vcam_valve
        self.vcam_appsink = vcam_appsink
        if vcam_on:
            out_w, out_h = self._output_dimensions(w, h)
            self._start_vcam_pipe(out_w, out_h, fps)
        self.frame_count = 0
        self.eco_dropped_frames = 0
        self.eco_active = False
        self.last_fps_ts = time.monotonic()
        with self.frame_lock:
            self.replay_buf.clear()
            self.replay_bytes = 0

        if use_va:
            def _verify_paintable():
                self._verify_timer_id = None
                if self.vpipe is pipe and self.vsink is vsink and self.decoder_label == "VA-API":
                    p = vsink.get_property("paintable")
                    if p is None or p.get_intrinsic_width() <= 0:
                        config.log_event("VA-API paintable 0x0 after 2s — falling back to CPU decode")
                        self.force_cpu = True
                        self.show_toast("VA-API display unsupported — switched to CPU decode")
                        self._start_or_reconnect()
                return False

            self._verify_timer_id = GLib.timeout_add(2000, _verify_paintable)
        return True

    def _on_raw_buffer(self, _pad, info):
        buf = info.get_buffer()
        if buf is None:
            return Gst.PadProbeReturn.OK
        with self.frame_lock:
            self.frame_count += 1
            self.is_no_signal = False
            self.eco_active = False
        return Gst.PadProbeReturn.OK

    def _on_raw_replay_jpeg(self, _pad, info):
        buf = info.get_buffer()
        if buf is None or not bool(self.cfg.get("replay_enabled", True)):
            return Gst.PadProbeReturn.OK
        now = time.monotonic()
        ok, mapinfo = buf.map(Gst.MapFlags.READ)
        if ok:
            try:
                data = bytes(mapinfo.data)
            finally:
                buf.unmap(mapinfo)
            with self.frame_lock:
                self.replay_buf.append((now, data))
                self.replay_bytes += len(data)
                cutoff = now - REPLAY_MAX_SECONDS
                while self.replay_buf and (self.replay_buf[0][0] < cutoff or self.replay_bytes > REPLAY_MAX_BYTES):
                    _, old = self.replay_buf.popleft()
                    self.replay_bytes -= len(old)
        return Gst.PadProbeReturn.OK

    def _on_jpeg_buffer(self, _pad, info):
        buf = info.get_buffer()
        if buf is None:
            return Gst.PadProbeReturn.OK
        sz = buf.get_size()
        now = time.monotonic()
        replay_on = bool(self.cfg.get("replay_enabled", True))
        eco_allowed = bool(self.cfg.get("eco_mode", True)) and not self.recording and not self.cfg.get("vcam_enabled", False)

        drop_for_eco = False
        is_macro_card = bool(self.active_card and self.active_card.get("is_macro"))
        with self.frame_lock:
            self.frame_count += 1
            if is_macro_card and sz in NO_SIGNAL_SIZES:
                self.no_signal_streak += 1
                if self.no_signal_streak >= 15:
                    self.is_no_signal = True
            else:
                self.no_signal_streak = 0
                self.is_no_signal = False
                self.eco_active = False

            if self.is_no_signal and eco_allowed:
                self.eco_active = True
                self._eco_pass_counter += 1
                if (self._eco_pass_counter % 30) != 0:
                    self.eco_dropped_frames += 1
                    drop_for_eco = True
            else:
                self.eco_active = False
                self._eco_pass_counter = 0

            need_replay = replay_on and not self.is_no_signal

        if need_replay:
            ok, mapinfo = buf.map(Gst.MapFlags.READ)
            if ok:
                try:
                    data = bytes(mapinfo.data)
                finally:
                    buf.unmap(mapinfo)
                with self.frame_lock:
                    self.replay_buf.append((now, data))
                    self.replay_bytes += len(data)
                    cutoff = now - REPLAY_MAX_SECONDS
                    while self.replay_buf and (self.replay_buf[0][0] < cutoff or self.replay_bytes > REPLAY_MAX_BYTES):
                        _, old = self.replay_buf.popleft()
                        self.replay_bytes -= len(old)

        return Gst.PadProbeReturn.DROP if drop_for_eco else Gst.PadProbeReturn.OK

    def _on_video_bus_error(self, _bus, msg):
        err, dbg = msg.parse_error()
        src_name = msg.src.get_name() if msg.src else ""
        config.log_event(f"Video error ({src_name}): {err} ({dbg})")
        holder = find_device_holder(self.active_card["dev"]) if self.active_card else ""
        is_device_err = (src_name == "vsrc") or bool(holder) or ("busy" in str(err.message).lower())
        if (not is_device_err) and self.decoder_label == "VA-API" and not self.force_cpu:
            self.force_cpu = True
            self.show_toast("VA-API decode unavailable — switching to CPU decode")
            GLib.idle_add(self._start_or_reconnect)
            return
        self.video_backoff.failed(time.monotonic())
        detail = f"Device busy ({holder})" if holder else str(err.message)
        self._set_pill("Stream Error", "status-err")
        self.status_page.set_title("HDMI Stream Interrupted")
        self.status_page.set_description(detail)
        self.stack.set_visible_child_name("status")
        safe_teardown_gst(self.vpipe)
        self.vpipe = None

    # ---------------- Audio Pipeline ----------------

    def _start_audio_with_retry(self, attempts_left=10):
        if self.audio_retry_id is not None:
            GLib.source_remove(self.audio_retry_id)
            self.audio_retry_id = None
        if self._verify_timer_id is not None:
            GLib.source_remove(self._verify_timer_id)
            self._verify_timer_id = None
        want_local = bool(self.cfg["audio_enabled"] and not self.cfg["muted"])
        want_vmic = bool(self.cfg.get("vcam_enabled", False))
        if (not want_local and not want_vmic) or not self.active_card:
            return False

        src = find_audio_source(self.active_card)
        if not src:
            if attempts_left > 0:
                self.lbl_audio_node.set_label(f"Audio: waiting for PipeWire ({attempts_left})…")
                self.audio_retry_id = GLib.timeout_add(500, self._start_audio_with_retry, attempts_left - 1)
            else:
                self.lbl_audio_node.set_label("Audio: source not found")
            return False

        self.audio_source_name = src
        self._launch_audio_pipeline(src)
        return False

    def _launch_audio_pipeline(self, src: str):
        self._teardown_audio()
        delay_ns = int(self.cfg["audio_delay_ms"]) * 1_000_000
        vol = float(self.cfg["volume"])
        muted = bool(self.cfg["muted"] or not self.cfg["audio_enabled"])
        sink_dev = self.cfg.get("audio_output_sink") or ""
        sink_prop = f'device="{sink_dev}" ' if sink_dev else ""
        anti_hum = bool(self.cfg.get("anti_hum", False)) and bool(Gst.ElementFactory.find("audiochebband"))
        want_vmic = bool(self.cfg.get("vcam_enabled", False)) and bool(Gst.ElementFactory.find("pipewiresink"))

        dsp_chain = ""
        if anti_hum:
            dsp_chain = (
                "audioconvert ! "
                "audiochebband mode=band-reject lower-frequency=56 upper-frequency=64 poles=4 ! "
                "audiochebband mode=band-reject lower-frequency=116 upper-frequency=124 poles=4 ! "
                "audioconvert ! audio/x-raw,format=S16LE,rate=48000,channels=2 ! "
            )

        vmic_branch = ""
        if want_vmic:
            vmic_branch = (
                ' at. ! queue leaky=downstream max-size-time=200000000 ! '
                'pipewiresink name=pwvmic mode=provide sync=false async=false client-name="BoringCapture Audio" '
                'stream-properties="props,media.class=Audio/Source,node.group=boringcapture-vmic,node.name=boringcapture_mic,node.description=BoringCapture-Mic"'
            )

        level_el = "level name=alevel interval=100000000 post-messages=true ! " if Gst.ElementFactory.find("level") else ""

        desc = (
            f'pulsesrc name=psrc device="{src}" buffer-time=40000 latency-time=10000 '
            f'client-name="BoringCapture" ! '
            f'audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2 ! '
            f'{dsp_chain}'
            f'{level_el}'
            f'tee name=at '
            f'at. ! queue name=aqueue min-threshold-time={delay_ns} max-size-time=400000000 leaky=downstream ! '
            f'volume name=avol volume={vol:.2f} mute={"true" if muted else "false"} ! '
            f'pulsesink {sink_prop}sync=false buffer-time=40000 latency-time=10000 client-name="BoringCapture" '
            f'at. ! valve name=arec_valve drop=true ! '
            f'queue leaky=downstream max-size-time=300000000 ! '
            f'audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2 ! '
            f'appsink name=arec_appsink emit-signals=true sync=false async=false max-buffers=16 drop=true'
            f'{vmic_branch}'
        )
        try:
            pipe = Gst.parse_launch(desc)
        except Exception as e:
            config.log_event(f"Audio launch error: {e}")
            self.lbl_audio_node.set_label("Audio: failed to start")
            return

        bus = pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_audio_bus_error)
        bus.connect("message::element", self._on_audio_level_msg)
        ret = pipe.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            safe_teardown_gst(pipe)
            self.lbl_audio_node.set_label("Audio: device error")
            return

        self.apipe = pipe
        self.psrc = pipe.get_by_name("psrc")
        self.avol = pipe.get_by_name("avol")
        self.aqueue = pipe.get_by_name("aqueue")
        self.arec_valve = pipe.get_by_name("arec_valve")
        self.arec_appsink = pipe.get_by_name("arec_appsink")
        if self.arec_appsink is not None:
            self.arec_appsink.connect("new-sample", self._on_rec_audio_sample)
        if self.recording and self.arec_valve is not None:
            self.arec_valve.set_property("drop", False)
        self.last_audio_ts = 0.0
        self.audio_alive = False
        if self.psrc is not None:
            pad = self.psrc.get_static_pad("src")
            if pad is not None:
                pad.add_probe(Gst.PadProbeType.BUFFER, self._on_audio_buffer)
        short = src.replace("alsa_input.", "")
        vmic_tag = " + Virtual Mic" if want_vmic else ""
        self.lbl_audio_node.set_label(f"Source: {short}{vmic_tag}")

    def _on_audio_buffer(self, _pad, info):
        now = time.monotonic()
        self.last_audio_ts = now
        self.audio_alive = True
        if bool(self.cfg.get("replay_enabled", True)):
            buf = info.get_buffer()
            if buf is not None:
                ok, mi = buf.map(Gst.MapFlags.READ)
                if ok:
                    try:
                        data = bytes(mi.data)
                    finally:
                        buf.unmap(mi)
                    with self.frame_lock:
                        self.replay_audio_buf.append((now, data))
                        self.replay_audio_bytes += len(data)
                        cutoff = now - REPLAY_MAX_SECONDS
                        max_aud = 12 * 1024 * 1024  # 12 MiB ceiling
                        while self.replay_audio_buf and (self.replay_audio_buf[0][0] < cutoff or self.replay_audio_bytes > max_aud):
                            _, old = self.replay_audio_buf.popleft()
                            self.replay_audio_bytes -= len(old)
        return Gst.PadProbeReturn.OK

    def _start_vcam_pipe(self, w: int, h: int, fps: int):
        """Launch isolated PipeWire Virtual Camera pipeline so consumer disconnects never disturb preview."""
        self._stop_vcam_pipe()
        if not Gst.ElementFactory.find("pipewiresink") or self.vcam_valve is None:
            return
        vloop = find_v4l2loopback_device()
        vloop_branch = ""
        if vloop and Gst.ElementFactory.find("v4l2sink") and not find_device_holder(vloop):
            vloop_branch = (
                f" ct. ! queue leaky=downstream max-size-buffers=2 ! "
                f"v4l2sink device={vloop} sync=false async=false"
            )
        desc = (
            f'appsrc name=csrc is-live=true format=time do-timestamp=false '
            f'caps="video/x-raw,format=BGRA,width={w},height={h},framerate={fps}/1" ! '
            f'queue leaky=downstream max-size-buffers=2 ! '
            f'videoconvert ! video/x-raw,format=YUY2 ! tee name=ct '
            f'ct. ! queue leaky=downstream max-size-buffers=2 ! '
            f'pipewiresink name=pwvcam mode=provide sync=false async=false client-name="BoringCapture Video" '
            f'stream-properties="props,media.class=Video/Source,media.role=Camera,node.driver=true,node.group=boringcapture-vcam,node.name=boringcapture_cam,node.description=BoringCapture-Camera"'
            f'{vloop_branch}'
        )
        try:
            cpipe = Gst.parse_launch(desc)
        except Exception as e:
            config.log_event(f"Virtual Cam launch error: {e}")
            return
        bus = cpipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_vcam_bus_error)
        ret = cpipe.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            safe_teardown_gst(cpipe)
            return
        with self.vcam_lock:
            self.vcam_pipe = cpipe
            self.vcam_appsrc = cpipe.get_by_name("csrc")
            self.vcam_start_mono = time.monotonic()
        self.vcam_valve.set_property("drop", False)

    def _stop_vcam_pipe(self):
        if self.vcam_valve is not None:
            try:
                self.vcam_valve.set_property("drop", True)
            except Exception:
                pass
        with self.vcam_lock:
            cpipe = self.vcam_pipe
            self.vcam_pipe = None
            self.vcam_appsrc = None
        if cpipe is not None:
            try:
                bus = cpipe.get_bus()
                if bus is not None:
                    bus.disconnect_by_func(self._on_vcam_bus_error)
            except Exception:
                pass
            safe_teardown_gst(cpipe)

    def _on_vcam_bus_error(self, _bus, msg):
        """Auto-rearm isolated Virtual Camera cleanly when an external client (Meet/Zoom/Discord) disconnects."""
        err, _ = msg.parse_error()
        config.log_event(f"Virtual Cam client disconnected/reset ({err.message}) — rearming")
        self._stop_vcam_pipe()
        if self.cfg.get("vcam_enabled") and self.vpipe is not None:
            w, h, fps, _fmt, _lbl = self._active_mode_tuple()
            out_w, out_h = self._output_dimensions(w, h)
            GLib.timeout_add(150, lambda: (self._start_vcam_pipe(out_w, out_h, fps) if (self.cfg.get("vcam_enabled") and self.vpipe is not None) else None, False)[-1])

    def _on_vcam_raw_sample(self, appsink):
        sample = appsink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        with self.vcam_lock:
            csrc = self.vcam_appsrc
            if csrc is None:
                return Gst.FlowReturn.OK
            _w, _h, fps, _fmt, _lbl = self._active_mode_tuple()
            pts = int((time.monotonic() - self.vcam_start_mono) * Gst.SECOND)
            dur = int(Gst.SECOND // max(1, fps))
        buf = sample.get_buffer()
        if buf is not None:
            out_buf = buf.copy()
            out_buf.pts = pts
            out_buf.dts = pts
            out_buf.duration = dur
            csrc.emit("push-buffer", out_buf)
        return Gst.FlowReturn.OK

    def _on_audio_level_msg(self, _bus, msg):
        """Update live stereo dB LevelBars from GStreamer `level` element messages."""
        st = msg.get_structure()
        if st is None or st.get_name() != "level":
            return
        try:
            peaks = list(st.get_value("peak"))
            if not peaks:
                return
            p_l = float(peaks[0])
            p_r = float(peaks[1] if len(peaks) > 1 else peaks[0])
            norm_l = max(0.0, min(1.0, (p_l + 60.0) / 60.0))
            norm_r = max(0.0, min(1.0, (p_r + 60.0) / 60.0))
            self.level_bar_l.set_value(norm_l)
            self.level_bar_r.set_value(norm_r)
            hi = max(p_l, p_r)
            if hi <= -59.5:
                self.lbl_audio_db.set_label("-∞ dB")
            elif hi >= -3.0:
                self.lbl_audio_db.set_label(f"{hi:.1f} dB (CLIP)")
            else:
                self.lbl_audio_db.set_label(f"{hi:.1f} dB")
        except Exception:
            pass

    def _on_audio_bus_error(self, _bus, msg):
        err, _ = msg.parse_error()
        src_name = msg.src.get_name() if msg.src else ""
        config.log_event(f"Audio error ({src_name}): {err}")
        self._teardown_audio()
        if src_name == "pwvmic" and self.cfg.get("vcam_enabled") and self.audio_source_name:
            GLib.timeout_add(150, lambda: (self._launch_audio_pipeline(self.audio_source_name) if (self.vpipe is not None and self.audio_source_name) else None, False)[-1])
            return
        self.audio_backoff.failed(time.monotonic())
        self.lbl_audio_node.set_label("Audio interrupted — recovering…")

    # ---------------- UI Handlers ----------------

    def _format_vol_label(self, pct: int) -> str:
        return f"Volume: {pct}% (Boost — watch clipping)" if pct > 150 else f"Volume: {pct}%"

    def _persist_settings(self):
        config.save_device_profile(self.cfg, self.active_card)
        config.save_settings(self.cfg)

    def _schedule_save_settings(self):
        if self._save_timer_id is not None:
            GLib.source_remove(self._save_timer_id)

        def _flush():
            self._save_timer_id = None
            self._persist_settings()
            return False

        self._save_timer_id = GLib.timeout_add(400, _flush)

    def _on_mode_toggled(self, btn, mode: str):
        if not btn.get_active() or (self.cfg["mode"] == mode and not self.cfg.get("custom_mode")):
            return
        if self.recording:
            self._stop_recording(silent=False, wait=True)
            self.show_toast(f"Saved recording before switching to {mode}")
        self.cfg["mode"] = mode
        self.cfg["custom_mode"] = None
        self._persist_settings()
        self._start_or_reconnect()

    def _on_card_selected(self, dd, _pspec):
        if self._updating_dropdowns:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self.cards):
            chosen = self.cards[idx]["dev"]
            if self.active_card and chosen == self.active_card["dev"]:
                return
            self.cfg["preferred_device"] = chosen
            self._persist_settings()
            self._start_or_reconnect()

    def _on_v4l2_mode_selected(self, dd, _pspec):
        if self._updating_dropdowns:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self.discovered_modes):
            m = self.discovered_modes[idx]
            aw, ah, afps, afmt, _ = self._active_mode_tuple()
            if (m["w"], m["h"], m["fps"], m["fmt"]) == (aw, ah, afps, afmt):
                return
            if self.recording:
                self._stop_recording(silent=False, wait=True)
            self.cfg["custom_mode"] = dict(m)
            self._persist_settings()
            self._start_or_reconnect()

    def _on_vcam_toggled(self, btn):
        enabled = btn.get_active()
        if enabled and not Gst.ElementFactory.find("pipewiresink"):
            btn.set_active(False)
            self.show_toast("PipeWire Virtual Cam requires gstreamer1.0-pipewire", timeout=5)
            return
        self.cfg["vcam_enabled"] = enabled
        self._persist_settings()
        if enabled:
            btn.add_css_class("vcam-active")
            self.vcam_label.set_label("Live Cam")
            self.show_toast("Live HDMI Hub ON — 'BoringCapture Camera' + 'BoringCapture Mic' ready in PipeWire", timeout=4)
            if self.vpipe is not None:
                w, h, fps, _fmt, _lbl = self._active_mode_tuple()
                out_w, out_h = self._output_dimensions(w, h)
                self._start_vcam_pipe(out_w, out_h, fps)
                if self.audio_source_name:
                    self._launch_audio_pipeline(self.audio_source_name)
                elif not getattr(self.cli_args, "test_pattern", False):
                    self._start_audio_with_retry(attempts_left=6)
        else:
            btn.remove_css_class("vcam-active")
            self.vcam_label.set_label("Share")
            self.show_toast("Live HDMI Hub OFF")
            self._stop_vcam_pipe()
            if self.vpipe is not None and not getattr(self.cli_args, "test_pattern", False):
                if self.cfg["audio_enabled"] and not self.cfg["muted"] and self.audio_source_name:
                    self._launch_audio_pipeline(self.audio_source_name)
                else:
                    self._teardown_audio()

    def _on_audio_switch(self, sw, _pspec):
        active = sw.get_active()
        self.cfg["muted"] = not active
        self.cfg["audio_enabled"] = active
        self._schedule_save_settings()
        self.btn_audio.set_icon_name(
            "audio-volume-high-symbolic" if active else "audio-volume-muted-symbolic"
        )
        if active:
            if self.avol is not None:
                self.avol.set_property("mute", False)
            else:
                self._start_audio_with_retry(attempts_left=6)
        else:
            if self.cfg.get("vcam_enabled") and self.avol is not None:
                self.avol.set_property("mute", True)
                self.lbl_audio_node.set_label("Local muted · Virtual Mic still live")
            else:
                self._teardown_audio()
                self.lbl_audio_node.set_label("Audio: muted")

    def _on_sink_selected(self, dd, _pspec):
        if self._updating_dropdowns:
            return
        idx = dd.get_selected()
        new_sink = "" if idx == 0 else (self.audio_sinks_cache[idx - 1][0] if idx - 1 < len(self.audio_sinks_cache) else "")
        if new_sink == (self.cfg.get("audio_output_sink") or ""):
            return
        self.cfg["audio_output_sink"] = new_sink
        self._persist_settings()
        if self.apipe is not None and self.audio_source_name:
            self._launch_audio_pipeline(self.audio_source_name)
            label = "System Default" if idx == 0 else self.audio_sinks_cache[idx - 1][1]
            self.show_toast(f"Audio output → {label}")

    def _on_hum_toggled(self, sw, _pspec):
        self.cfg["anti_hum"] = sw.get_active()
        self._persist_settings()
        if self.apipe is not None and self.audio_source_name:
            self._launch_audio_pipeline(self.audio_source_name)
        self.show_toast(f"60/120 Hz Anti-Hum Filter {'ON' if self.cfg['anti_hum'] else 'OFF'}")

    def _on_volume_changed(self, scale):
        val = round(scale.get_value(), 2)
        self.cfg["volume"] = val
        self.lbl_vol.set_label(self._format_vol_label(int(val * 100)))
        if self.avol is not None:
            self.avol.set_property("volume", val)
        self._schedule_save_settings()

    def _on_delay_changed(self, scale):
        ms = int(scale.get_value())
        self.cfg["audio_delay_ms"] = ms
        self.lbl_delay.set_label(f"A/V Sync Delay: {ms} ms")
        self._schedule_save_settings()
        if self._delay_timer_id is not None:
            GLib.source_remove(self._delay_timer_id)

        def _apply_delay():
            self._delay_timer_id = None
            if self.apipe is not None and self.audio_source_name:
                self._launch_audio_pipeline(self.audio_source_name)
            return False

        self._delay_timer_id = GLib.timeout_add(250, _apply_delay)

    def _on_aspect_toggled(self, btn, mode: str):
        if not btn.get_active():
            return
        self.cfg["aspect_mode"] = mode
        self._persist_settings()
        self._apply_aspect_mode()

    def _on_rotation_toggled(self, btn, deg: int):
        if not btn.get_active() or int(self.cfg.get("rotation", 0)) == deg:
            return
        if self.recording:
            self._stop_recording(silent=False, wait=True)
            self.show_toast(f"Saved recording before rotating to {deg}°")
        self.cfg["rotation"] = deg
        self._persist_settings()
        if self.vpipe is not None:
            self._start_or_reconnect()

    def _on_deinterlace_toggled(self, sw, _pspec):
        if self.recording:
            self._stop_recording(silent=False, wait=True)
            self.show_toast("Saved recording before toggling Deinterlace")
        self.cfg["deinterlace"] = sw.get_active()
        self._persist_settings()
        if self.vpipe is not None:
            self._start_or_reconnect()

    def _on_borderless_toggled(self, sw, _pspec):
        enabled = sw.get_active()
        self.cfg["borderless"] = enabled
        self._persist_settings()
        self._apply_borderless(enabled)

    def _on_eco_toggled(self, sw, _pspec):
        self.cfg["eco_mode"] = sw.get_active()
        self._persist_settings()
        self.show_toast(f"Idle Eco-Mode {'ON' if self.cfg['eco_mode'] else 'OFF'}")

    def _on_replay_toggled(self, sw, _pspec):
        enabled = sw.get_active()
        self.cfg["replay_enabled"] = enabled
        self._persist_settings()
        if not enabled:
            with self.frame_lock:
                self.replay_buf.clear()
                self.replay_bytes = 0

    def _on_hud_toggled(self, sw, _pspec):
        show = sw.get_active()
        self.cfg["show_hud"] = show
        self._persist_settings()
        self.hud_box.set_visible(show)

    def _on_bg_hub_toggled(self, sw, _pspec):
        self.cfg["background_hub"] = sw.get_active()
        self._persist_settings()

    def _refresh_hub_compat(self):
        pw_ok = bool(Gst.ElementFactory.find("pipewiresink"))
        vloop = find_v4l2loopback_device()
        pw_txt = "PipeWire: Ready" if pw_ok else "PipeWire: Missing gstreamer1.0-pipewire"
        if vloop:
            vl_txt = f"Legacy V4L2: Active ({vloop})"
            self.btn_vloop.set_label("Legacy V4L2 Active")
            self.btn_vloop.set_sensitive(False)
        elif is_v4l2loopback_installed():
            vl_txt = "Legacy V4L2: Available (click to enable)"
            self.btn_vloop.set_label("Enable Legacy V4L2")
            self.btn_vloop.set_sensitive(True)
        else:
            vl_txt = "Legacy V4L2: v4l2loopback-dkms not installed"
            self.btn_vloop.set_label("Enable Legacy V4L2")
            self.btn_vloop.set_sensitive(False)
        self.lbl_hub_compat.set_label(f"{pw_txt}\n{vl_txt}")

    def _on_enable_vloop_clicked(self, *_args):
        self.btn_vloop.set_sensitive(False)
        self.show_toast("Enabling Legacy V4L2 Virtual Camera (v4l2loopback)…", timeout=3)

        def _work():
            ok, msg = enable_v4l2loopback_via_pkexec()

            def _done():
                self.show_toast(msg, timeout=5)
                self._refresh_hub_compat()
                if ok and self.cfg.get("vcam_enabled") and self.vpipe is not None:
                    w, h, fps, _fmt, _lbl = self._active_mode_tuple()
                    out_w, out_h = self._output_dimensions(w, h)
                    self._start_vcam_pipe(out_w, out_h, fps)
                return False

            GLib.idle_add(_done)

        threading.Thread(target=_work, daemon=True).start()

    def _on_copy_pw_flag_clicked(self, *_args):
        flag_url = "chrome://flags/#enable-webrtc-pipewire-capturer"
        copied = self._copy_text_to_clipboard_native(flag_url)
        self.show_toast(f"Copied {flag_url}" if copied else flag_url, timeout=4)

    def _on_reset_usb_clicked(self, *_args):
        if not self.active_card or self.active_card.get("dev") == "test-pattern":
            self.show_toast("No physical USB capture card connected")
            return
        card = dict(self.active_card)
        self.btn_audio.popdown()
        self.show_toast(f"Resetting USB capture card ({card['label']})…", timeout=3)
        self._teardown_pipelines()

        def _do_reset():
            ok, msg = reset_usb_capture_card(card, allow_pkexec=True)

            def _done():
                self.show_toast(msg, timeout=4)
                self.video_backoff.reset()
                self.audio_backoff.reset()
                GLib.timeout_add(1200, lambda: (self._start_or_reconnect(), False)[-1])
                return False

            GLib.idle_add(_done)

        threading.Thread(target=_do_reset, daemon=True).start()

    def _sync_slider_ranges(self, ranges: dict):
        self._updating_sliders = True
        try:
            for key, (mn, mx, _df) in ranges.items():
                sc = self.color_scales.get(key)
                if sc is not None:
                    sc.set_range(mn, mx)
                    val = max(mn, min(mx, int(self.cfg["procamp"].get(key, PROFILES["neutral"][key]))))
                    sc.set_value(val)
                    self.color_labels[key].set_label(f"{key.capitalize()}: {val}")
        finally:
            self._updating_sliders = False

    def _on_preset_clicked(self, _btn, pname: str):
        vals = dict(PROFILES[pname])
        self.cfg["profile"] = pname
        self.cfg["procamp"] = vals
        self._persist_settings()
        self._updating_sliders = True
        try:
            for key, val in vals.items():
                self.color_scales[key].set_value(val)
                self.color_labels[key].set_label(f"{key.capitalize()}: {val}")
        finally:
            self._updating_sliders = False
        if self.active_card:
            try:
                set_procamp(self.active_card["dev"], vals)
                self.show_toast(f"Applied {pname} color profile")
            except OSError as e:
                self.show_toast(f"Color update failed: {e}")

    def _on_color_slider_changed(self, scale, key: str, label: str):
        val = int(scale.get_value())
        self.color_labels[key].set_label(f"{label}: {val}")
        if self._updating_sliders:
            return
        self.cfg["profile"] = "custom"
        self.cfg["procamp"][key] = val
        self._schedule_save_settings()
        self._procamp_pending[key] = val
        if self._procamp_timer_id is None:
            def _flush_procamp():
                self._procamp_timer_id = None
                pending = dict(self._procamp_pending)
                self._procamp_pending.clear()
                if self.active_card and pending:
                    try:
                        set_procamp(self.active_card["dev"], pending)
                    except OSError:
                        pass
                return False

            self._procamp_timer_id = GLib.timeout_add(30, _flush_procamp)

    def _on_remote_switch(self, sw, _pspec):
        self.remote_mode = sw.get_active()
        self.remote_banner.set_visible(self.remote_mode)
        if self.remote_mode:
            self.btn_remote.add_css_class("remote-active")
        else:
            self.btn_remote.remove_css_class("remote-active")

    # ---------------- Native Screenshot & On-Screen QR Code Scanner ----------------

    def _grab_live_bgra(self):
        """Pull latest rendered BGRA frame directly from vsink (works for MJPG, YUYV, NV12, Rotated)."""
        if self.vsink is None:
            return None
        sample = self.vsink.get_property("last-sample")
        return extract_sample_bgra(sample)

    def _copy_png_to_clipboard_native(self, png_bytes: bytes) -> bool:
        try:
            disp = Gdk.Display.get_default()
            if disp is None:
                return False
            cb = disp.get_clipboard()
            provider = Gdk.ContentProvider.new_for_bytes("image/png", GLib.Bytes.new(png_bytes))
            cb.set_content(provider)
            return True
        except Exception:
            return False

    def _copy_text_to_clipboard_native(self, text: str) -> bool:
        try:
            disp = Gdk.Display.get_default()
            if disp is None:
                return False
            disp.get_clipboard().set(text)
            return True
        except Exception:
            return False

    def _on_screenshot_clicked(self, *_args):
        if not self.vpipe or self.vsink is None:
            self.show_toast("No active video stream")
            return
        frame = self._grab_live_bgra()
        if frame is None:
            self.show_toast("No video frame available yet")
            return
        raw, w, h = frame

        def _encode_and_save():
            shot_dir = config.get_screenshot_dir()
            os.makedirs(shot_dir, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = os.path.join(shot_dir, f"boringcapture_{ts}.png")
            png_bytes = encode_bgra_to_png_native(raw, w, h)
            with open(out_path, "wb") as f:
                f.write(png_bytes)

            def _finish():
                copied = self._copy_png_to_clipboard_native(png_bytes)
                msg = f"Saved {os.path.basename(out_path)} ({w}×{h})" + (" & copied to clipboard" if copied else "")
                self.show_toast(msg, 4, "Open Folder", lambda: launch_uri_native(shot_dir))
                return False

            GLib.idle_add(_finish)

        threading.Thread(target=_encode_and_save, daemon=True).start()

    def _on_scan_qr_clicked(self, *_args):
        if not self.vpipe or self.vsink is None:
            self.show_toast("No active video stream")
            return
        frame = self._grab_live_bgra()
        if frame is None:
            self.show_toast("No video frame available for QR scan")
            return
        raw, w, h = frame
        self.show_toast("Scanning screen for QR codes…", timeout=2)

        def _scan():
            codes = scan_qr_from_bgra(raw, w, h)
            if not codes:
                GLib.idle_add(self.show_toast, "No QR code detected on screen")
                return
            btype, text = codes[0]

            def _finish():
                copied = self._copy_text_to_clipboard_native(text)
                short = text if len(text) <= 55 else text[:52] + "…"
                msg = f"{btype}: {short}" + (" (copied)" if copied else "")
                if text.startswith(("http://", "https://")):
                    self.show_toast(msg, 6, "Open Link", lambda u=text: launch_uri_native(u))
                else:
                    self.show_toast(msg, 5)
                return False

            GLib.idle_add(_finish)

        threading.Thread(target=_scan, daemon=True).start()

    # ---------------- 30-Second Instant Replay Dump (100% GPL-Free Ladder) ----------------

    def _on_save_replay_clicked(self, *_args):
        if self.replay_saving:
            self.show_toast("Already saving replay clip…")
            return
        w, h, fps, fmt, _lbl = self._active_mode_tuple()
        out_w, out_h = self._output_dimensions(w, h) if fmt != "MJPG" else (w, h)
        with self.frame_lock:
            frames = list(self.replay_buf)
            aframes = list(self.replay_audio_buf)
        if len(frames) < 5:
            self.show_toast("Replay buffer empty (needs live video)")
            return
        self.replay_saving = True
        t0 = frames[0][0]
        t_end = frames[-1][0]
        dur_s = max(0.5, t_end - t0)
        clip_audio = [(ts, b) for ts, b in aframes if t0 - 0.1 <= ts <= t_end + 0.1]
        self.show_toast(f"Saving {dur_s:.0f}s instant replay ({len(frames)} frames)…", timeout=3)

        def _encode_replay():
            rec_dir = config.get_record_dir()
            os.makedirs(rec_dir, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            prefer_hw = (not self.force_cpu) and (out_w % 64 == 0)
            policy = self.cfg.get("codec_policy", "auto")
            candidates = iter_video_encoder_candidates(
                prefer_hw=prefer_hw, source_is_mjpeg=True, codec_policy=policy
            )
            aud_spec = select_audio_encoder() if clip_audio else None
            audio_part = ""
            if aud_spec is not None and clip_audio:
                audio_part = (
                    f' appsrc name=pasrc is-live=false format=time '
                    f'caps="audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2" ! '
                    f'queue ! {aud_spec.gst_chain} ! queue ! mux.'
                )
            rpipe = None
            out_path = None
            chosen_spec = None
            try:
                for spec in candidates:
                    cand_path = os.path.join(rec_dir, f"replay_{ts}.{spec.container_ext}")
                    desc = (
                        f'appsrc name=psrc is-live=false format=time '
                        f'caps="image/jpeg,width={out_w},height={out_h},framerate={fps}/1" ! '
                        f'jpegparse ! {spec.gst_chain} ! queue ! mux. '
                        f'{spec.mux_chain} ! filesink location="{cand_path}"'
                        f'{audio_part}'
                    )
                    try:
                        cand_pipe = Gst.parse_launch(desc)
                    except Exception:
                        continue
                    ret = cand_pipe.set_state(Gst.State.PLAYING)
                    if ret == Gst.StateChangeReturn.FAILURE:
                        safe_teardown_gst(cand_pipe, has_watch=False)
                        continue
                    rpipe = cand_pipe
                    out_path = cand_path
                    chosen_spec = spec
                    break

                if rpipe is None or chosen_spec is None or out_path is None:
                    GLib.idle_add(self.show_toast, "Replay save failed: no GPL-free video encoder available", 5)
                    return

                psrc = rpipe.get_by_name("psrc")
                pasrc = rpipe.get_by_name("pasrc") if audio_part else None
                bus = rpipe.get_bus()
                frame_dur = int(Gst.SECOND // max(1, fps))
                for fts, fbytes in frames:
                    pts = int(max(0.0, fts - t0) * Gst.SECOND)
                    gb = Gst.Buffer.new_allocate(None, len(fbytes), None)
                    gb.fill(0, fbytes)
                    gb.pts = pts
                    gb.dts = pts
                    gb.duration = frame_dur
                    psrc.emit("push-buffer", gb)
                psrc.emit("end-of-stream")
                if pasrc is not None:
                    pushed_a = 0
                    for ats, abytes in clip_audio:
                        apts = int(max(0.0, ats - t0) * Gst.SECOND)
                        ab = Gst.Buffer.new_allocate(None, len(abytes), None)
                        ab.fill(0, abytes)
                        ab.pts = apts
                        ab.dts = apts
                        pasrc.emit("push-buffer", ab)
                        pushed_a += 1
                    if pushed_a == 0:
                        pasrc.emit("push-buffer", make_silence_pcm_buffer(20, 0))
                    pasrc.emit("end-of-stream")
                bus.timed_pop_filtered(20 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
                safe_teardown_gst(rpipe, has_watch=False)
                rpipe = None
                sz_mb = (os.path.getsize(out_path) / (1024 * 1024)) if os.path.exists(out_path) else 0.0
                aud_tag = " + Opus" if pasrc is not None else ""
                msg = f"Saved {dur_s:.0f}s replay ({chosen_spec.label}{aud_tag}): {os.path.basename(out_path)} ({sz_mb:.1f} MB)"
                GLib.idle_add(self.show_toast, msg, 5, "Open Folder", lambda: launch_uri_native(rec_dir))
            except Exception as e:
                GLib.idle_add(self.show_toast, f"Replay save failed: {e}", 5)
            finally:
                if rpipe is not None:
                    safe_teardown_gst(rpipe, has_watch=False)
                self.replay_saving = False

        threading.Thread(target=_encode_replay, daemon=True).start()

    # ---------------- Single-Decode GPL-Free Recording (H.264/VP8/MJPEG + Opus) ----------------

    def _on_record_clicked(self, *_args):
        if self.recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self):
        if not self.vpipe or self.rec_valve is None or self.rec_appsink is None:
            self.show_toast("Cannot record — no active video stream")
            return
        rec_dir = config.get_record_dir()
        os.makedirs(rec_dir, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        w, h, fps, _fmt, _lbl = self._active_mode_tuple()
        out_w, out_h = self._output_dimensions(w, h)

        prefer_hw = self.decoder_label == "VA-API"
        policy = self.cfg.get("codec_policy", "auto")
        candidates = iter_video_encoder_candidates(
            prefer_hw=prefer_hw, source_is_mjpeg=False, codec_policy=policy
        )
        aud_spec = select_audio_encoder()
        # Tap live DSP-filtered audio tee on the same clock (zero second pulsesrc drift!)
        include_audio = bool(
            self.apipe is not None
            and self.arec_valve is not None
            and self.audio_alive
            and (time.monotonic() - self.last_audio_ts) < 2.5
            and aud_spec is not None
        )
        audio_part = ""
        if include_audio and aud_spec is not None:
            audio_part = (
                f' appsrc name=arsrc is-live=true format=time do-timestamp=false '
                f'caps="audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2" ! '
                f'queue max-size-time=500000000 ! {aud_spec.gst_chain} ! queue ! mux.'
            )

        rpipe = None
        out_path = None
        chosen_spec = None
        for spec in candidates:
            cand_path = os.path.join(rec_dir, f"boringcapture_{ts}.{spec.container_ext}")
            desc = (
                f'appsrc name=rsrc is-live=true format=time do-timestamp=false '
                f'caps="video/x-raw,format=BGRA,width={out_w},height={out_h},framerate={fps}/1" ! '
                f'queue max-size-buffers=8 leaky=downstream ! '
                f'{spec.gst_chain} ! queue ! mux. '
                f'{spec.mux_chain} ! filesink location="{cand_path}"'
                f'{audio_part}'
            )
            try:
                cand_pipe = Gst.parse_launch(desc)
            except Exception as e:
                config.log_event(f"Recording candidate {spec.name} parse_launch failed: {e}")
                continue
            ret = cand_pipe.set_state(Gst.State.PLAYING)
            if ret == Gst.StateChangeReturn.FAILURE:
                safe_teardown_gst(cand_pipe, has_watch=False)
                continue
            rpipe = cand_pipe
            out_path = cand_path
            chosen_spec = spec
            break

        if rpipe is None or chosen_spec is None or out_path is None:
            self.show_toast("Recording failed: no working GPL-free encoder available", timeout=4)
            return

        rsrc = rpipe.get_by_name("rsrc")
        arsrc = rpipe.get_by_name("arsrc") if include_audio else None
        with self.rec_lock:
            self.rec_pipe = rpipe
            self.rec_appsrc = rsrc
            self.rec_audio_appsrc = arsrc
            self.rec_audio_packets = 0
            self.rec_path = out_path
            self.rec_start_mono = time.monotonic()
            self.rec_frame_idx = 0
            self.recording = True

        self.rec_valve.set_property("drop", False)
        if include_audio and self.arec_valve is not None:
            self.arec_valve.set_property("drop", False)
        self.btn_rec.add_css_class("rec-active")
        self.rec_label.set_label("00:00")
        aud_tag = f"+ {aud_spec.label}" if (include_audio and aud_spec) else "(video-only)"
        self.show_toast(f"Recording {chosen_spec.label} {aud_tag} (single-decode) → {os.path.basename(out_path)}")

    def _on_rec_raw_sample(self, appsink):
        sample = appsink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        with self.rec_lock:
            if not self.recording or self.rec_appsrc is None:
                return Gst.FlowReturn.OK
            rsrc = self.rec_appsrc
            _w, _h, fps, _fmt, _lbl = self._active_mode_tuple()
            pts = int((time.monotonic() - self.rec_start_mono) * Gst.SECOND)
            dur = int(Gst.SECOND // max(1, fps))
            self.rec_frame_idx += 1
        buf = sample.get_buffer()
        if buf is not None:
            out_buf = buf.copy()
            out_buf.pts = pts
            out_buf.dts = pts
            out_buf.duration = dur
            rsrc.emit("push-buffer", out_buf)
        return Gst.FlowReturn.OK

    def _on_rec_audio_sample(self, appsink):
        sample = appsink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        with self.rec_lock:
            if not self.recording or self.rec_audio_appsrc is None:
                return Gst.FlowReturn.OK
            arsrc = self.rec_audio_appsrc
            pts = int((time.monotonic() - self.rec_start_mono) * Gst.SECOND)
            self.rec_audio_packets += 1
        buf = sample.get_buffer()
        if buf is not None:
            out_buf = buf.copy()
            out_buf.pts = pts
            out_buf.dts = pts
            arsrc.emit("push-buffer", out_buf)
        return Gst.FlowReturn.OK

    def _stop_recording(self, silent: bool = False, wait: bool = False):
        if self.rec_valve is not None:
            try:
                self.rec_valve.set_property("drop", True)
            except Exception:
                pass
        if self.arec_valve is not None:
            try:
                self.arec_valve.set_property("drop", True)
            except Exception:
                pass
        with self.rec_lock:
            if not self.recording:
                return
            self.recording = False
            rpipe = self.rec_pipe
            rsrc = self.rec_appsrc
            arsrc = self.rec_audio_appsrc
            audio_pkts = self.rec_audio_packets
            out_path = self.rec_path
            self.rec_pipe = None
            self.rec_appsrc = None
            self.rec_audio_appsrc = None

        self.btn_rec.remove_css_class("rec-active")
        self.rec_label.set_label("Rec")

        def _finalize():
            try:
                if arsrc is not None:
                    if audio_pkts == 0:
                        arsrc.emit("push-buffer", make_silence_pcm_buffer(20, 0))
                    arsrc.emit("end-of-stream")
                if rsrc is not None:
                    rsrc.emit("end-of-stream")
                if rpipe is not None:
                    rpipe.send_event(Gst.Event.new_eos())
                    bus = rpipe.get_bus()
                    bus.timed_pop_filtered(4 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
                    safe_teardown_gst(rpipe, has_watch=False)
            except Exception as e:
                config.log_event(f"Recording finalize warning: {e}")
            if not silent and out_path:
                sz_mb = (os.path.getsize(out_path) / (1024 * 1024)) if os.path.exists(out_path) else 0.0
                rec_dir = os.path.dirname(out_path) or config.get_record_dir()
                msg = f"Saved {os.path.basename(out_path)} ({sz_mb:.1f} MB)"
                GLib.idle_add(self.show_toast, msg, 5, "Open Folder", lambda: launch_uri_native(rec_dir))

        t = threading.Thread(target=_finalize, daemon=not wait)
        t.start()
        if wait:
            t.join(timeout=5.0)

    # ---------------- Periodic Watchdog, Backoff & Telemetry HUD ----------------

    def _watchdog_tick(self):
        if getattr(self.cli_args, "test_pattern", False):
            return True
        now = time.monotonic()
        cards = discover_capture_cards()
        pref = self.cli_args.device or self.cfg.get("preferred_device")
        if pref:
            matched = [c for c in cards if c["dev"] == pref]
            top = matched[0] if matched else (None if self.cli_args.device else (cards[0] if cards else None))
        else:
            top = cards[0] if cards else None

        cur_key = (top["busnum"], top["devnum"], top["dev"]) if top else None
        if cur_key != self.active_usb_key:
            config.log_event(f"USB change: {self.active_usb_key} -> {cur_key}")
            self.video_backoff.reset()
            self.audio_backoff.reset()
            if cur_key is None:
                self._teardown_pipelines()
                self.active_card = None
                self.active_usb_key = None
                self._set_pill("Reconnecting…", "status-warn")
                self.status_page.set_title("Capture Card Disconnected")
                self.status_page.set_description("Waiting for USB device to come back…")
                self.stack.set_visible_child_name("status")
            else:
                self._start_or_reconnect()
                self.show_toast("HDMI capture card connected")
        elif cur_key is not None and self.vpipe is None:
            if not find_device_holder(top["dev"]):
                if self.video_backoff.take_ready(now) or (self.video_backoff.attempts == 0 and self.video_backoff.next_attempt is None):
                    self._start_or_reconnect()
                    if self.vpipe is not None:
                        self.show_toast("HDMI stream resumed")
        elif self.vpipe is not None:
            self.video_backoff.healthy(now)

        want_audio = (self.cfg["audio_enabled"] and not self.cfg["muted"]) or self.cfg.get("vcam_enabled")
        if self.vpipe is not None and want_audio and self.apipe is None and self.audio_retry_id is None:
            if self.audio_backoff.take_ready(now):
                self._start_audio_with_retry(attempts_left=3)
        elif self.apipe is not None and self.audio_alive and (now - self.last_audio_ts) < 2.5:
            self.audio_backoff.healthy(now)

        return True

    def _stats_tick(self):
        now = time.monotonic()
        with self.frame_lock:
            dt = max(0.001, now - self.last_fps_ts)
            self.measured_fps = self.frame_count / dt
            self.frame_count = 0
            self.last_fps_ts = now
            no_sig = self.is_no_signal
            eco = self.eco_active
            eco_drops = self.eco_dropped_frames
            rep_cnt = len(self.replay_buf)
            rep_mb = self.replay_bytes / (1024 * 1024)
            rep_sec = (self.replay_buf[-1][0] - self.replay_buf[0][0]) if rep_cnt >= 2 else 0.0

        w, h, fps, fmt, mode_lbl = self._active_mode_tuple()
        # Universal 1 Hz pixel-variance No-Signal check for non-MacroSilicon cards & raw modes
        if self.vpipe is not None and not getattr(self.cli_args, "test_pattern", False):
            is_macro = bool(self.active_card and self.active_card.get("is_macro"))
            if not is_macro or fmt != "MJPG":
                frame = self._grab_live_bgra()
                if frame is not None:
                    is_flat, _var, mean_bgr = is_flat_bgra_frame(frame[0])
                    if is_flat and (self._last_flat_bgr is None or self._last_flat_bgr == mean_bgr):
                        self.flat_frame_streak += 1
                        self._last_flat_bgr = mean_bgr
                    else:
                        self.flat_frame_streak = 0
                        self._last_flat_bgr = None
                    if self.flat_frame_streak >= 5:
                        no_sig = True
        hub_tag = " · HUB" if self.cfg.get("vcam_enabled") else ""
        if self.vpipe is not None:
            self._update_inhibit(not no_sig)
            if no_sig and eco:
                self._set_pill("Eco · No Signal", "status-eco")
            elif no_sig:
                self._set_pill(f"No Signal · {self.measured_fps:.0f} fps", "status-warn")
            else:
                self._set_pill(f"● {mode_lbl} {self.decoder_label}{hub_tag} · {self.measured_fps:.0f} fps", "status-live")
        else:
            self._update_inhibit(False)

        audio_state_txt = "muted"
        if self.apipe is not None:
            cur_dev = self.psrc.get_property("current-device") if self.psrc is not None else None
            if cur_dev and self.audio_source_name and cur_dev != self.audio_source_name:
                config.log_event(f"Blocking audio fallback ({cur_dev} != {self.audio_source_name})")
                self._teardown_audio()
                self.lbl_audio_node.set_label("Audio paused (device changed)")
                audio_state_txt = "blocked-fallback"
            else:
                alive = self.audio_alive and (now - self.last_audio_ts) < 2.5
                vmic_tag = " + Virtual Mic" if self.cfg.get("vcam_enabled") else ""
                if not alive and self.audio_source_name:
                    self.lbl_audio_node.set_label("Audio stalled — try 'Reset USB' below (or unplug/replug USB for 5V power cycle)")
                    self.btn_reset_usb.add_css_class("suggested-action")
                    audio_state_txt = "stalled"
                elif alive and self.audio_source_name:
                    short = self.audio_source_name.replace("alsa_input.", "")
                    loc_tag = "local muted" if self.cfg["muted"] else "live"
                    self.lbl_audio_node.set_label(f"Source: {short} ({loc_tag}{vmic_tag})")
                    self.btn_reset_usb.remove_css_class("suggested-action")
                    audio_state_txt = f"{loc_tag}{vmic_tag}"

        if self.recording:
            elapsed = int(now - self.rec_start_mono)
            self.rec_label.set_label(f"{elapsed // 60:02d}:{elapsed % 60:02d}")

        if self.hud_box.get_visible():
            card = self.active_card or {}
            hid_tag = f"MS2109 {self.hid_info['chip_id']}" if self.hid_info.get("chip_id") else (card.get("label") or "none")
            spd = card.get("speed") or "?"
            spd_txt = "virtual" if spd == "virtual" else (f"USB {spd} Mbps [USB 2.0 BOTTLENECK]" if card.get("usb_bottleneck") else f"USB {spd} Mbps")
            lines = [
                f"SRC  : {card.get('dev', '-')} ({hid_tag} · {spd_txt} · pwr={card.get('power_control') or '?'})",
                f"VIDEO: {w}x{h} {fmt} · {self.measured_fps:.1f} fps · {self.decoder_label} · {'ECO (saved ' + str(eco_drops) + 'f)' if eco else 'LIVE'}",
                f"HUB  : {'PipeWire Virtual Cam + Mic ON' if self.cfg.get('vcam_enabled') else 'OFF'} · Replay: {rep_sec:.0f}s ({rep_mb:.1f} MB)",
                f"AUDIO: {audio_state_txt} · delay={self.cfg['audio_delay_ms']}ms · hum={'ON' if self.cfg.get('anti_hum') else 'OFF'}",
            ]
            self.hud_box.set_label("\n".join(lines))
        return True

    def _poll_adb_once(self):
        self._poll_adb()
        return False

    def _poll_adb(self):
        if not shutil.which("adb"):
            return False
        if self._adb_busy:
            return True
        self._adb_busy = True

        def _check():
            try:
                dev = detect_adb_device()
            finally:
                self._adb_busy = False

            def _apply():
                self.adb_device = dev
                if dev:
                    self.btn_remote.set_visible(True)
                    self.lbl_adb_name.set_label(f"ADB: {dev[1]}")
                else:
                    self.btn_remote.set_visible(False)
                    if self.remote_mode:
                        self.sw_remote.set_active(False)
                return False

            GLib.idle_add(_apply)

        threading.Thread(target=_check, daemon=True).start()
        return True

    def shutdown_clean(self):
        """Idempotent clean shutdown used by window close, SIGTERM, and app shutdown."""
        if self._closed_once:
            return
        self._closed_once = True
        if not self._is_fullscreen:
            w, h = self.get_width(), self.get_height()
            if w >= 400 and h >= 300:
                self.cfg["window_w"] = w
                self.cfg["window_h"] = h
        for tid in (self.watchdog_id, self.stats_id, self.adb_poll_id, self._save_timer_id, self._procamp_timer_id, self._delay_timer_id):
            if tid:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
        self.watchdog_id = self.stats_id = self.adb_poll_id = None
        self._save_timer_id = self._procamp_timer_id = self._delay_timer_id = None
        self._persist_settings()
        self._update_inhibit(False)
        self._teardown_pipelines()

    def _on_close_request(self, *_args):
        if self.cfg.get("background_hub") and self.cfg.get("vcam_enabled") and not self._closed_once:
            self.set_visible(False)
            self.show_toast("BoringCapture Hub running in background (run `boringcapture --stop` to quit)")
            return True
        self.shutdown_clean()
        return False


class BoringCaptureApp(Adw.Application):
    def __init__(self, cli_args):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.cli_args = cli_args
        self.win = None
        self.connect("activate", self._on_activate)
        self.connect("shutdown", self._on_shutdown)

    def _on_activate(self, _app):
        style_mgr = Adw.StyleManager.get_default()
        style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        if self.win is None:
            self.win = BoringCaptureWindow(self, self.cli_args)
        self.win.set_visible(True)
        self.win.present()

    def _on_shutdown(self, _app):
        if self.win is not None:
            self.win.shutdown_clean()


def create_app(cli_args) -> BoringCaptureApp:
    return BoringCaptureApp(cli_args)
