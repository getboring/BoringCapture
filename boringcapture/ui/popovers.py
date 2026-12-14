# SPDX-License-Identifier: MIT
"""GTK4 popover builders for Audio, Source/Display, Hardware Color, and ADB Remote."""

from .. import PROFILES, gi_env


def build_audio_popover(win):
    _, _, _, _, _, gtk = gi_env.ensure_gui_libs()
    pop = gtk.Popover()
    box = gtk.Box(orientation=gtk.Orientation.VERTICAL, spacing=9)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.set_margin_start(14)
    box.set_margin_end(14)
    box.set_size_request(290, -1)

    row_mute = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=8)
    lbl = gtk.Label(label="Local Speaker Monitor", xalign=0)
    lbl.set_hexpand(True)
    win.sw_audio = gtk.Switch()
    win.sw_audio.set_active(not win.cfg["muted"] and win.cfg["audio_enabled"])
    win.sw_audio.connect("notify::active", win._on_audio_switch)
    row_mute.append(lbl)
    row_mute.append(win.sw_audio)
    box.append(row_mute)

    lbl_out = gtk.Label(label="Output Device", xalign=0)
    lbl_out.add_css_class("caption")
    lbl_out.add_css_class("dim-label")
    box.append(lbl_out)
    win.sink_model = gtk.StringList.new(["System Default"])
    win.dd_sink = gtk.DropDown(model=win.sink_model)
    win.dd_sink.connect("notify::selected", win._on_sink_selected)
    box.append(win.dd_sink)

    vol_pct = int(win.cfg["volume"] * 100)
    win.lbl_vol = gtk.Label(label=win._format_vol_label(vol_pct), xalign=0)
    box.append(win.lbl_vol)
    win.scale_vol = gtk.Scale.new_with_range(gtk.Orientation.HORIZONTAL, 0.0, 3.0, 0.05)
    win.scale_vol.set_value(float(win.cfg["volume"]))
    win.scale_vol.set_draw_value(False)
    win.scale_vol.connect("value-changed", win._on_volume_changed)
    box.append(win.scale_vol)

    win.lbl_delay = gtk.Label(label=f"A/V Sync Delay: {int(win.cfg['audio_delay_ms'])} ms", xalign=0)
    box.append(win.lbl_delay)
    win.scale_delay = gtk.Scale.new_with_range(gtk.Orientation.HORIZONTAL, 0, 150, 5)
    win.scale_delay.set_value(int(win.cfg["audio_delay_ms"]))
    win.scale_delay.set_draw_value(False)
    win.scale_delay.connect("value-changed", win._on_delay_changed)
    box.append(win.scale_delay)

    row_hum = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=8)
    lhum = gtk.Label(label="Anti-Hum 60/120 Hz Filter", xalign=0)
    lhum.set_hexpand(True)
    win.sw_hum = gtk.Switch()
    win.sw_hum.set_active(bool(win.cfg.get("anti_hum", False)))
    win.sw_hum.connect("notify::active", win._on_hum_toggled)
    row_hum.append(lhum)
    row_hum.append(win.sw_hum)
    box.append(row_hum)

    win.lbl_audio_node = gtk.Label(label="Audio source: searching…", xalign=0)
    win.lbl_audio_node.add_css_class("dim-label")
    win.lbl_audio_node.add_css_class("caption")
    win.lbl_audio_node.set_wrap(True)
    box.append(win.lbl_audio_node)

    # Live Stereo dB Level Meter (driven by GStreamer `level` element, LGPL)
    meter_hdr = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=6)
    mlbl = gtk.Label(label="Input Level (L / R)", xalign=0)
    mlbl.add_css_class("caption")
    mlbl.add_css_class("dim-label")
    mlbl.set_hexpand(True)
    win.lbl_audio_db = gtk.Label(label="-∞ dB", xalign=1)
    win.lbl_audio_db.add_css_class("caption")
    win.lbl_audio_db.add_css_class("dim-label")
    meter_hdr.append(mlbl)
    meter_hdr.append(win.lbl_audio_db)
    box.append(meter_hdr)

    win.level_bar_l = gtk.LevelBar.new_for_interval(0.0, 1.0)
    win.level_bar_l.set_min_value(0.0)
    win.level_bar_l.set_max_value(1.0)
    win.level_bar_l.add_offset_value("low", 0.70)
    win.level_bar_l.add_offset_value("high", 0.90)
    win.level_bar_l.add_offset_value("full", 0.96)
    win.level_bar_r = gtk.LevelBar.new_for_interval(0.0, 1.0)
    win.level_bar_r.set_min_value(0.0)
    win.level_bar_r.set_max_value(1.0)
    win.level_bar_r.add_offset_value("low", 0.70)
    win.level_bar_r.add_offset_value("high", 0.90)
    win.level_bar_r.add_offset_value("full", 0.96)
    box.append(win.level_bar_l)
    box.append(win.level_bar_r)

    win.btn_reset_usb = gtk.Button(label="Reset USB Capture Card")
    win.btn_reset_usb.set_tooltip_text("Software USB bus reset (USBDEVFS_RESET); if audio remains stalled, unplug & replug USB to cycle 5V power")
    win.btn_reset_usb.connect("clicked", win._on_reset_usb_clicked)
    box.append(win.btn_reset_usb)

    pop.set_child(box)
    pop.connect("show", lambda *_: win._refresh_audio_sinks())
    pop.connect("closed", lambda *_: win._schedule_header_hide(2000) if win._should_autohide_header() else None)
    return pop


def build_view_popover(win):
    _, _, _, _, _, gtk = gi_env.ensure_gui_libs()
    pop = gtk.Popover()
    box = gtk.Box(orientation=gtk.Orientation.VERTICAL, spacing=9)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.set_margin_start(14)
    box.set_margin_end(14)
    box.set_size_request(300, -1)

    title = gtk.Label(label="Source & Display Toolkit", xalign=0)
    title.add_css_class("heading")
    box.append(title)

    lbl_card = gtk.Label(label="Capture Card", xalign=0)
    lbl_card.add_css_class("caption")
    lbl_card.add_css_class("dim-label")
    box.append(lbl_card)
    win.card_model = gtk.StringList.new(["Auto-detect"])
    win.dd_card = gtk.DropDown(model=win.card_model)
    win.dd_card.connect("notify::selected", win._on_card_selected)
    box.append(win.dd_card)

    lbl_mode = gtk.Label(label="V4L2 Capture Format", xalign=0)
    lbl_mode.add_css_class("caption")
    lbl_mode.add_css_class("dim-label")
    box.append(lbl_mode)
    win.mode_model = gtk.StringList.new(["1920x1080 @ 30 fps (MJPG)"])
    win.dd_mode = gtk.DropDown(model=win.mode_model)
    win.dd_mode.connect("notify::selected", win._on_v4l2_mode_selected)
    box.append(win.dd_mode)

    lbl_asp = gtk.Label(label="Aspect / Fit", xalign=0)
    lbl_asp.add_css_class("caption")
    lbl_asp.add_css_class("dim-label")
    box.append(lbl_asp)
    asp_box = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=0)
    asp_box.add_css_class("linked")
    win.asp_buttons = {}
    first_asp = None
    for key, lbl in [("contain", "Fit"), ("fill", "Fill"), ("4:3", "4:3"), ("16:9", "16:9")]:
        b = gtk.ToggleButton(label=lbl)
        b.set_hexpand(True)
        if first_asp is None:
            first_asp = b
        else:
            b.set_group(first_asp)
        if win.cfg.get("aspect_mode", "contain") == key:
            b.set_active(True)
        b.connect("toggled", win._on_aspect_toggled, key)
        win.asp_buttons[key] = b
        asp_box.append(b)
    box.append(asp_box)

    lbl_rot = gtk.Label(label="Rotation", xalign=0)
    lbl_rot.add_css_class("caption")
    lbl_rot.add_css_class("dim-label")
    box.append(lbl_rot)
    rot_box = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=0)
    rot_box.add_css_class("linked")
    win.rot_buttons = {}
    first_rot = None
    for deg in (0, 90, 180, 270):
        b = gtk.ToggleButton(label=f"{deg}°")
        b.set_hexpand(True)
        if first_rot is None:
            first_rot = b
        else:
            b.set_group(first_rot)
        if int(win.cfg.get("rotation", 0)) == deg:
            b.set_active(True)
        b.connect("toggled", win._on_rotation_toggled, deg)
        win.rot_buttons[deg] = b
        rot_box.append(b)
    box.append(rot_box)

    def _mk_switch(label_txt, cfg_key, cb):
        row = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=8)
        l = gtk.Label(label=label_txt, xalign=0)
        l.set_hexpand(True)
        sw = gtk.Switch()
        sw.set_active(bool(win.cfg.get(cfg_key, False)))
        sw.connect("notify::active", cb)
        row.append(l)
        row.append(sw)
        box.append(row)
        return sw

    win.sw_deint = _mk_switch("Deinterlace (480i/1080i)", "deinterlace", win._on_deinterlace_toggled)
    win.sw_borderless = _mk_switch("Borderless PiP (Alt+B)", "borderless", win._on_borderless_toggled)
    win.sw_eco = _mk_switch("Idle Eco-Mode (No Signal)", "eco_mode", win._on_eco_toggled)
    win.sw_replay = _mk_switch("30s Replay Buffer (C)", "replay_enabled", win._on_replay_toggled)
    win.sw_hud = _mk_switch("Telemetry HUD (I)", "show_hud", win._on_hud_toggled)
    win.sw_bg_hub = _mk_switch("Background Hub (Keep Cam on Close)", "background_hub", win._on_bg_hub_toggled)

    # Virtual Camera Compatibility Readiness (PipeWire + optional Legacy V4L2 v4l2loopback)
    sep_hub = gtk.Separator(orientation=gtk.Orientation.HORIZONTAL)
    box.append(sep_hub)
    lbl_hub = gtk.Label(label="Virtual Cam Compatibility", xalign=0)
    lbl_hub.add_css_class("caption")
    lbl_hub.add_css_class("dim-label")
    box.append(lbl_hub)
    win.lbl_hub_compat = gtk.Label(label="PipeWire: Ready · Legacy V4L2: checking…", xalign=0)
    win.lbl_hub_compat.add_css_class("caption")
    win.lbl_hub_compat.set_wrap(True)
    box.append(win.lbl_hub_compat)

    hub_btns = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=6)
    win.btn_vloop = gtk.Button(label="Enable Legacy V4L2")
    win.btn_vloop.set_hexpand(True)
    win.btn_vloop.set_tooltip_text("Load v4l2loopback via pkexec for legacy Zoom / Teams / Slack builds")
    win.btn_vloop.connect("clicked", win._on_enable_vloop_clicked)
    btn_pw_flag = gtk.Button(label="Copy Browser Flag")
    btn_pw_flag.set_hexpand(True)
    btn_pw_flag.set_tooltip_text("Copy chrome://flags/#enable-webrtc-pipewire-capturer")
    btn_pw_flag.connect("clicked", win._on_copy_pw_flag_clicked)
    hub_btns.append(win.btn_vloop)
    hub_btns.append(btn_pw_flag)
    box.append(hub_btns)

    btn_qr = gtk.Button(label="Scan QR Code on Screen (X)")
    btn_qr.add_css_class("suggested-action")
    btn_qr.connect("clicked", win._on_scan_qr_clicked)
    box.append(btn_qr)

    btn_help = gtk.Button(label="Keyboard Shortcuts & About (?)")
    btn_help.connect("clicked", lambda *_: (win.btn_view.popdown(), win._show_shortcuts_dialog()))
    box.append(btn_help)

    pop.set_child(box)
    pop.connect("show", lambda *_: win._refresh_hub_compat())
    pop.connect("closed", lambda *_: win._schedule_header_hide(2000) if win._should_autohide_header() else None)
    return pop


def build_color_popover(win):
    _, _, _, _, _, gtk = gi_env.ensure_gui_libs()
    pop = gtk.Popover()
    box = gtk.Box(orientation=gtk.Orientation.VERTICAL, spacing=8)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.set_margin_start(14)
    box.set_margin_end(14)
    box.set_size_request(280, -1)

    title = gtk.Label(label="Hardware Color (V4L2 ProcAmp)", xalign=0)
    title.add_css_class("heading")
    box.append(title)

    presets = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=6)
    presets.add_css_class("linked")
    for pname, plabel in [("neutral", "Neutral"), ("pro", "Pro"), ("stock", "Stock")]:
        b = gtk.Button(label=plabel)
        b.set_hexpand(True)
        b.connect("clicked", win._on_preset_clicked, pname)
        presets.append(b)
    box.append(presets)

    win.color_scales = {}
    win.color_labels = {}
    specs = [
        ("brightness", "Brightness", -128, 127),
        ("contrast",   "Contrast",   0, 255),
        ("saturation", "Saturation", 0, 255),
        ("hue",        "Hue",        -128, 127),
    ]
    for key, label, mn, mx in specs:
        val = int(win.cfg["procamp"].get(key, PROFILES["neutral"][key]))
        lbl = gtk.Label(label=f"{label}: {val}", xalign=0)
        sc = gtk.Scale.new_with_range(gtk.Orientation.HORIZONTAL, mn, mx, 1)
        sc.set_value(val)
        sc.set_draw_value(False)
        sc.connect("value-changed", win._on_color_slider_changed, key, label)
        win.color_labels[key] = lbl
        win.color_scales[key] = sc
        box.append(lbl)
        box.append(sc)

    pop.set_child(box)
    pop.connect("closed", lambda *_: win._schedule_header_hide(2000) if win._should_autohide_header() else None)
    return pop


def build_remote_popover(win):
    _, _, _, _, _, gtk = gi_env.ensure_gui_libs()
    pop = gtk.Popover()
    box = gtk.Box(orientation=gtk.Orientation.VERTICAL, spacing=10)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.set_margin_start(14)
    box.set_margin_end(14)
    box.set_size_request(250, -1)

    win.lbl_adb_name = gtk.Label(label="ADB Device", xalign=0)
    win.lbl_adb_name.add_css_class("heading")
    box.append(win.lbl_adb_name)

    row_kb = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=8)
    lkb = gtk.Label(label="Keyboard Control (T)", xalign=0)
    lkb.set_hexpand(True)
    win.sw_remote = gtk.Switch()
    win.sw_remote.set_active(False)
    win.sw_remote.connect("notify::active", win._on_remote_switch)
    row_kb.append(lkb)
    row_kb.append(win.sw_remote)
    box.append(row_kb)

    grid = gtk.Grid(row_spacing=4, column_spacing=4)
    grid.set_halign(gtk.Align.CENTER)
    dpad = [
        (0, 1, "▲", "KEYCODE_DPAD_UP"),
        (1, 0, "◀", "KEYCODE_DPAD_LEFT"),
        (1, 1, "OK", "KEYCODE_DPAD_CENTER"),
        (1, 2, "▶", "KEYCODE_DPAD_RIGHT"),
        (2, 1, "▼", "KEYCODE_DPAD_DOWN"),
    ]
    for r, c, txt, kc in dpad:
        b = gtk.Button(label=txt)
        b.set_size_request(52, 40)
        b.connect("clicked", lambda _b, k=kc: win._send_adb(["shell", "input", "keyevent", k]))
        grid.attach(b, c, r, 1, 1)
    box.append(grid)

    nav = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=6)
    for txt, cmd in [
        ("Back", ["shell", "input", "keyevent", "KEYCODE_BACK"]),
        ("Home", ["shell", "input", "keyevent", "KEYCODE_HOME"]),
        ("Wake", ["shell", "input", "keyevent", "KEYCODE_WAKEUP"]),
    ]:
        b = gtk.Button(label=txt)
        b.set_hexpand(True)
        b.connect("clicked", lambda _b, a=cmd: win._send_adb(a))
        nav.append(b)
    box.append(nav)

    apps = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=6)
    b_cam = gtk.Button(label="Camera")
    b_cam.set_hexpand(True)
    quick_app = (win.cfg.get("adb_quick_app") or "").strip()
    if quick_app:
        b_cam.connect("clicked", lambda *_: win._send_adb(["shell", "am", "start", "-n", quick_app]))
    else:
        b_cam.connect("clicked", lambda *_: win._send_adb(["shell", "am", "start", "-a", "android.media.action.STILL_IMAGE_CAMERA"]))
    b_set = gtk.Button(label="Settings")
    b_set.set_hexpand(True)
    b_set.connect("clicked", lambda *_: win._send_adb(["shell", "am", "start", "-a", "android.settings.SETTINGS"]))
    apps.append(b_cam)
    apps.append(b_set)
    box.append(apps)

    pop.set_child(box)
    pop.connect("closed", lambda *_: win._schedule_header_hide(2000) if win._should_autohide_header() else None)
    return pop
