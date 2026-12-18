"""Best-effort local screen size detection (KDE Wayland, X11, env override)."""
from __future__ import annotations

import json
import os
import re
import subprocess


def parse_size(text: str) -> tuple[int, int] | None:
    m = re.search(r"(\d+)\s*[xX]\s*(\d+)", text)
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    return (w, h) if w > 1 and h > 1 else None


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True, timeout=2)
    except Exception:
        return ""


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def detect_screen() -> tuple[int, int] | None:
    env = os.environ.get("BTKVM_SCREEN")
    if env:
        size = parse_size(env)
        if size:
            return size

    # KDE Plasma (Wayland and X11): kscreen-doctor -o
    out = _run(["kscreen-doctor", "-o"])
    if out:
        enabled_by_output: list[bool] = []
        current_enabled = False
        for raw in out.splitlines():
            line = _ANSI.sub("", raw).strip()
            if line.startswith("Output:"):
                enabled_by_output.append(False)
                current_enabled = False
            elif line == "enabled":
                current_enabled = True
                if enabled_by_output:
                    enabled_by_output[-1] = True
            elif line.startswith("Geometry:") and current_enabled:
                # e.g. "Geometry: 0,0 1920x1080"
                size = parse_size(line.rsplit(" ", 1)[-1])
                if size:
                    return size

    # wlroots compositors (sway, etc.)
    out = _run(["wlr-randr"])
    for line in out.splitlines():
        if "current" in line:
            m = re.search(r"\b(\d+)x(\d+)\b", line)
            if m:
                size = (int(m.group(1)), int(m.group(2)))
                if size[0] > 1 and size[1] > 1:
                    return size

    # Hyprland
    out = _run(["hyprctl", "monitors", "-j"])
    if out:
        try:
            for mon in json.loads(out):
                w, h = int(mon.get("width", 0)), int(mon.get("height", 0))
                if w > 1 and h > 1:
                    return w, h
        except (ValueError, TypeError):
            pass

    # Sway
    out = _run(["swaymsg", "-t", "get_outputs", "-r"])
    if out:
        try:
            for output in json.loads(out):
                if output.get("active"):
                    rect = output.get("rect", {})
                    w, h = int(rect.get("width", 0)), int(rect.get("height", 0))
                    if w > 1 and h > 1:
                        return w, h
        except (ValueError, TypeError):
            pass

    # X11 / XWayland
    out = _run(["xrandr", "--current"])
    for line in out.splitlines():
        if " connected" in line:
            m = re.search(r"\b(\d+)x(\d+)\+\d+\+\d+\b", line)
            if m:
                return int(m.group(1)), int(m.group(2))

    return None


def current_pointer() -> tuple[int, int] | None:
    """Optional pointer position hint (X11 only). Not required for operation."""
    out = _run(["xdotool", "getmouselocation", "--shell"])
    m = re.search(r"X=(\d+)\s+Y=(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None
