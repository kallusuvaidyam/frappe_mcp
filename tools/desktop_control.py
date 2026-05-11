"""
tools/desktop_control.py — Desktop automation for Ubuntu GNOME/Wayland.

screenshot/click/type: requires  sudo apt install python3-tk scrot
open_app:              works immediately (subprocess)
"""

import io
import os
import subprocess
import time
from typing import Optional

from fastmcp.utilities.types import Image
from memory.memory_manager import memory

try:
    from PIL import Image as PILImage, ImageDraw, ImageFont
    _PIL_AVAILABLE = True
except ImportError:
    _PIL_AVAILABLE = False


def _png_to_jpeg(png_bytes: bytes) -> bytes:
    """Convert PNG bytes to JPEG 70% — ~4x smaller, saves tokens."""
    if not _PIL_AVAILABLE:
        return png_bytes
    try:
        buf = io.BytesIO(png_bytes)
        img = PILImage.open(buf).convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=70)
        return out.getvalue()
    except Exception:
        return png_bytes


def _setup_xauth() -> None:
    """
    Set XAUTHORITY env var so python-xlib can authenticate with XWayland.
    On GNOME Wayland the auth file is /run/user/<uid>/.mutter-Xwaylandauth.<random>
    — it changes every login, so we search for it dynamically.
    """
    import glob
    current = os.environ.get("XAUTHORITY", "")
    if current and os.path.exists(current):
        return  # already set and exists
    uid = os.getuid()
    # Mutter XWayland auth (GNOME Wayland)
    matches = glob.glob(f"/run/user/{uid}/.mutter-Xwaylandauth.*")
    if matches:
        os.environ["XAUTHORITY"] = matches[0]
        return
    # Fallback: standard location
    home_auth = os.path.expanduser("~/.Xauthority")
    if os.path.exists(home_auth):
        os.environ["XAUTHORITY"] = home_auth


def _get_display_env() -> str:
    """Find the active X11 display — checks :0 first, then env var."""
    _setup_xauth()
    for candidate in [":0", os.environ.get("DISPLAY", ""), ":1"]:
        if not candidate:
            continue
        try:
            result = subprocess.run(
                ["xdpyinfo", "-display", candidate],
                capture_output=True, timeout=2,
            )
            if result.returncode == 0:
                return candidate
        except Exception:
            pass
    return ":0"  # best guess


def _capture_active_window() -> "tuple[Image, dict] | None":
    """
    Capture the currently focused X11 window using python-xlib.
    Works on GNOME Wayland (XWayland) — captures individual windows, not the root.
    Returns (Image, info_dict) or None if unavailable.
    """
    if not _PIL_AVAILABLE:
        return None
    try:
        # Thread-safe Xlib init
        import Xlib as _xlib_mod
        try:
            _xlib_mod.threaded_init()
        except Exception:
            pass

        from Xlib import display as XDisplay, X

        display_name = _get_display_env()
        os.environ["DISPLAY"] = display_name  # ensure subprocess tools also see it
        d = XDisplay.Display(display_name)
        root = d.screen().root

        # Wake display (screen saver reset)
        try:
            subprocess.run(["xset", f"-display", display_name, "s", "reset"],
                           capture_output=True, timeout=2)
        except Exception:
            pass

        # Try active window first, fall back to largest window
        prop = root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
        win_id = prop.value[0] if (prop and prop.value) else 0

        # If no active window, pick the first/largest from client list
        if not win_id:
            cl = root.get_full_property(d.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
            if cl and cl.value:
                win_id = cl.value[0]

        if not win_id:
            return None

        win = d.create_resource_object("window", win_id)

        # Window title
        name_prop = win.get_full_property(d.intern_atom("_NET_WM_NAME"), 0)
        if name_prop:
            name = name_prop.value if isinstance(name_prop.value, str) else name_prop.value.decode("utf-8", errors="replace")
        else:
            name = "unknown"

        # Absolute screen position + size
        trans = win.translate_coords(root, 0, 0)
        geom = win.get_geometry()
        W, H = geom.width, geom.height
        sx, sy = trans.x, trans.y

        # Capture raw pixels
        raw = win.get_image(0, 0, W, H, X.ZPixmap, 0xFFFFFFFF)
        img = PILImage.frombytes("RGBX", (W, H), raw.data, "raw", "BGRX")

        # Verify not all-black
        sample = [img.getpixel((x, y)) for x in range(0, W, 100) for y in range(0, H, 100)]
        non_black = sum(1 for p in sample if p[0] > 15 or p[1] > 15 or p[2] > 15)
        if non_black == 0:
            return None

        # Overlay bar: screen position info for click coordinate calculation
        draw = ImageDraw.Draw(img)
        bar_text = f"Window pos on screen: x={sx}, y={sy}  |  Size: {W}x{H}  |  To click at image (ix,iy): desktop_click({sx}+ix, {sy}+iy)"
        draw.rectangle([0, H - 18, W, H], fill=(0, 0, 0))
        draw.text((4, H - 16), bar_text, fill=(255, 255, 0))

        out = io.BytesIO()
        img.save(out, "JPEG", quality=70)
        info = {"title": name, "screen_x": sx, "screen_y": sy, "width": W, "height": H}
        return Image(data=out.getvalue(), format="jpeg"), info
    except Exception:
        return None


def _check_deps() -> Optional[str]:
    """Return error string if required tools are missing, else None."""
    missing = []
    try:
        import pyautogui  # noqa: F401
    except ImportError:
        missing.append("pyautogui (pip install pyautogui)")
    if not os.environ.get("DISPLAY"):
        missing.append("DISPLAY env var not set")
    # quick tkinter check
    try:
        import tkinter  # noqa: F401
    except ImportError:
        missing.append("tkinter (sudo apt install python3-tk)")
    if missing:
        return (
            "Desktop tools ke liye install karo:\n"
            "  sudo apt install python3-tk scrot -y\n"
            f"Missing: {', '.join(missing)}"
        )
    return None


# ---------------------------------------------------------------------------
# desktop_screenshot
# ---------------------------------------------------------------------------

def desktop_screenshot() -> Image | dict:
    """
    Take a screenshot of the currently focused desktop window.
    Works on GNOME Wayland via XWayland (individual window capture).
    The image includes a bottom bar showing the window's screen position —
    use those coordinates to calculate absolute positions for desktop_click().
    Example: if bar says 'x=0, y=27' and you want to click image point (200,150),
    call desktop_click(0+200, 27+150) = desktop_click(200, 177).
    """
    # Primary: XWayland window capture (works on GNOME Wayland)
    result = _capture_active_window()
    if result:
        img, info = result
        return img

    # Fallback: X11 pyautogui / scrot (X11 sessions only)
    err = _check_deps()
    if not err:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            ss = pyautogui.screenshot()
            buf = io.BytesIO()
            ss.save(buf, format="JPEG", quality=70)
            return Image(data=buf.getvalue(), format="jpeg")
        except Exception:
            pass

    try:
        result = subprocess.run(
            ["scrot", "/tmp/_mcp_desktop.png", "--overwrite"],
            capture_output=True, timeout=5,
        )
        if result.returncode == 0:
            with open("/tmp/_mcp_desktop.png", "rb") as f:
                raw = f.read()
            jpeg = _png_to_jpeg(raw)
            fmt = "jpeg" if jpeg != raw else "png"
            return Image(data=jpeg, format=fmt)
    except Exception:
        pass

    memory.save_error(
        "Screenshot failed — all capture methods exhausted.",
        "Screenshot failed. Install python-xlib: pip install python-xlib. Check DISPLAY env var.",
        tool_name="desktop_screenshot", context_key="display_error",
    )
    return {"success": False, "error": "Screenshot failed. Install python3-xlib: pip install python-xlib"}


# ---------------------------------------------------------------------------
# desktop_open_app
# ---------------------------------------------------------------------------

def _build_desktop_env() -> dict:
    """
    Build a clean GUI env — inherits only safe vars, strips snap/flatpak pollution
    that causes library conflicts (e.g. /snap/core20 libpthread errors).
    """
    uid = os.getuid()
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}")

    # Safe vars to pass through — exclude snap/* paths to avoid library/schema pollution
    passthrough = [
        "HOME", "USER", "LOGNAME", "SHELL",
        "LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES",
        "XDG_SESSION_TYPE",
        "GTK_IM_MODULE", "QT_IM_MODULE", "XMODIFIERS",
        "GNOME_DESKTOP_SESSION_ID", "DESKTOP_SESSION", "GDMSESSION",
        "GPG_AGENT_INFO", "SSH_AUTH_SOCK",
    ]
    env = {k: os.environ[k] for k in passthrough if k in os.environ}

    # Essential display/session vars
    env.update({
        "DISPLAY": os.environ.get("DISPLAY", ":0"),
        "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", "wayland-0"),
        "XDG_RUNTIME_DIR": xdg_runtime,
        "DBUS_SESSION_BUS_ADDRESS": os.environ.get(
            "DBUS_SESSION_BUS_ADDRESS", f"unix:path={xdg_runtime}/bus"
        ),
        "PATH": "/snap/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        # Use only standard system data dirs — snap paths cause GSettings schema conflicts
        "XDG_DATA_DIRS": "/usr/share/ubuntu:/usr/local/share:/usr/share:/var/lib/snapd/desktop",
        "XDG_CONFIG_DIRS": "/etc/xdg",
    })

    # XWayland auth
    import glob
    matches = glob.glob(f"{xdg_runtime}/.mutter-Xwaylandauth.*")
    if matches:
        env["XAUTHORITY"] = matches[0]

    return env


def desktop_open_app(command: str, args: str = "", screenshot: bool = True) -> Image | dict:
    """
    Open any desktop application or URL. Works on Wayland and X11.
    command: app name — 'firefox', 'teams-for-linux', 'nautilus', 'gedit', 'code'
    args: optional arguments — 'https://youtube.com', '/path/to/file'
    screenshot=True (default): waits 3s for app to load, returns window screenshot.
    screenshot=False: returns immediately with {success, command}.

    Examples:
      desktop_open_app('firefox', 'https://youtube.com')
      desktop_open_app('teams-for-linux')
      desktop_open_app('nautilus', '/home/kk/Desktop')
    """
    try:
        parts = [command] + (args.split() if args else [])
        env = _build_desktop_env()

        # Try to raise existing window first (avoids duplicate instances)
        app_name = os.path.basename(command)
        raised = False
        for tool, try_args in [
            ("wmctrl", ["-a", app_name]),
            ("xdotool", ["search", "--class", app_name, "windowactivate"]),
            ("xdotool", ["search", "--name", app_name, "windowactivate", "--sync"]),
        ]:
            try:
                r = subprocess.run([tool] + try_args, capture_output=True, timeout=2, env=env)
                if r.returncode == 0:
                    raised = True
                    break
            except Exception:
                pass

        if not raised:
            subprocess.Popen(parts, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if not screenshot:
            return {"success": True, "command": " ".join(parts), "action": "raised" if raised else "launched"}

        # Wait for app window to appear, then screenshot the focused window
        time.sleep(3)
        result = _capture_active_window()
        if result:
            img, info = result
            return img

        return {"success": True, "command": " ".join(parts), "note": "App launched but screenshot unavailable. Try desktop_screenshot() manually."}
    except FileNotFoundError:
        memory.save_error(
            f"App command not found: '{command}'",
            "App command not found. Check: which <command>. See CLAUDE.md Desktop App Commands table.",
            tool_name="desktop_open_app", context_key="app_not_found",
        )
        _app_hints = memory.get_tool_hints("desktop_open_app", "app_not_found")
        _app_result = {"success": False, "error": f"'{command}' not found. Check the app name or install it."}
        if _app_hints:
            _app_result["memory_hints"] = [h["fix_strategy"] for h in _app_hints]
        return _app_result
    except Exception as e:
        return {"success": False, "error": str(e)}


# ---------------------------------------------------------------------------
# XTEST helpers — no pyautogui, no tkinter, works on Wayland/XWayland
# ---------------------------------------------------------------------------

def _xtest_display():
    """Open an authenticated Xlib display for XTEST input injection."""
    _setup_xauth()
    import Xlib as _xl
    try:
        _xl.threaded_init()
    except Exception:
        pass
    from Xlib import display as XDisplay
    return XDisplay.Display(":0")


_KEY_MAP = {
    "enter": "Return", "return": "Return",
    "escape": "Escape", "esc": "Escape",
    "tab": "Tab", "space": "space",
    "backspace": "BackSpace", "delete": "Delete",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "home": "Home", "end": "End", "pageup": "Page_Up", "pagedown": "Page_Down",
    "f1": "F1", "f2": "F2", "f3": "F3", "f4": "F4", "f5": "F5",
    "f6": "F6", "f7": "F7", "f8": "F8", "f9": "F9", "f10": "F10",
    "f11": "F11", "f12": "F12",
    "ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L",
    "super": "super", "win": "super",
}

_BTN_MAP = {"left": 1, "middle": 2, "right": 3}


def _xtest_press_key(d, keyname: str, press: bool):
    """Press or release a single key by name via XTEST."""
    from Xlib.ext import xtest
    from Xlib import XK, X
    name = _KEY_MAP.get(keyname.lower(), keyname)
    keysym = XK.string_to_keysym(name)
    if keysym == 0:
        # try direct keysym lookup for single chars
        keysym = XK.string_to_keysym(keyname)
    keycode = d.keysym_to_keycode(keysym)
    if keycode == 0:
        raise ValueError(f"Unknown key: '{keyname}'")
    event = X.KeyPress if press else X.KeyRelease
    xtest.fake_input(d, event, keycode)
    d.sync()


# ---------------------------------------------------------------------------
# desktop_click
# ---------------------------------------------------------------------------

def desktop_click(x: int, y: int, button: str = "left") -> Image | dict:
    """
    Click at exact screen coordinates. Works on Wayland/XWayland via XTEST.
    Use after desktop_screenshot() — read the bottom bar for screen offset.
    button: 'left' (default), 'right', 'middle'
    Returns a screenshot after clicking.
    """
    try:
        from Xlib.ext import xtest
        from Xlib import X
        d = _xtest_display()
        btn = _BTN_MAP.get(button, 1)
        d.screen().root.warp_pointer(x, y)
        d.sync()
        time.sleep(0.05)
        xtest.fake_input(d, X.ButtonPress, btn)
        d.sync()
        time.sleep(0.05)
        xtest.fake_input(d, X.ButtonRelease, btn)
        d.sync()
        time.sleep(0.4)

        result = _capture_active_window()
        if result:
            img, _ = result
            return img
        return {"success": True, "clicked": {"x": x, "y": y, "button": button},
                "note": "Click done but screenshot unavailable."}
    except Exception as e:
        memory.save_error(
            str(e),
            "XTEST click failed. Run desktop_screenshot() first to verify display is accessible.",
            tool_name="desktop_click", context_key="xtest_click_error",
        )
        _click_hints = memory.get_tool_hints("desktop_click", "xtest_click_error")
        _click_result = {"success": False, "error": str(e)}
        if _click_hints:
            _click_result["memory_hints"] = [h["fix_strategy"] for h in _click_hints]
        return _click_result


# ---------------------------------------------------------------------------
# desktop_type
# ---------------------------------------------------------------------------

def desktop_type(text: str, interval: float = 0.03) -> dict:
    """
    Type text at the currently focused window. Works on Wayland via XTEST.
    For Unicode/Hindi text: uses clipboard paste (xclip) automatically.
    Click the target field first with desktop_click(), then call this.
    """
    try:
        from Xlib.ext import xtest
        from Xlib import X, XK
        d = _xtest_display()

        # Unicode / non-ASCII: paste via clipboard (xclip)
        has_non_ascii = any(ord(c) > 127 for c in text)
        if has_non_ascii:
            try:
                proc = subprocess.Popen(
                    ["xclip", "-selection", "clipboard"],
                    stdin=subprocess.PIPE,
                    env={**os.environ, "DISPLAY": ":0"},
                )
                proc.communicate(input=text.encode("utf-8"))
                # Ctrl+V paste
                _xtest_press_key(d, "ctrl", True)
                _xtest_press_key(d, "v", True)
                time.sleep(0.05)
                _xtest_press_key(d, "v", False)
                _xtest_press_key(d, "ctrl", False)
                d.sync()
                return {"success": True, "typed": text[:200], "method": "clipboard"}
            except FileNotFoundError:
                pass  # xclip not installed — fall through to keycode typing

        # ASCII: type char by char via XTEST
        for ch in text:
            keysym = XK.string_to_keysym(ch) or ord(ch)
            keycode = d.keysym_to_keycode(keysym)
            if keycode == 0:
                continue
            xtest.fake_input(d, X.KeyPress, keycode)
            d.sync()
            time.sleep(interval)
            xtest.fake_input(d, X.KeyRelease, keycode)
            d.sync()
            time.sleep(interval)
        return {"success": True, "typed": text[:200], "method": "xtest"}
    except Exception as e:
        memory.save_error(
            str(e),
            "Type failed. Click target field first with desktop_click(). Ensure xclip installed for special chars.",
            tool_name="desktop_type", context_key="xtest_type_error",
        )
        return {"success": False, "error": str(e)}


# ---------------------------------------------------------------------------
# desktop_key
# ---------------------------------------------------------------------------

def desktop_key(keys: str) -> dict:
    """
    Press a key or keyboard shortcut. Works on Wayland/XWayland via XTEST.
    Single keys: 'enter', 'escape', 'tab', 'space', 'backspace', 'f5'
    Combos: 'ctrl+c', 'ctrl+v', 'alt+tab', 'ctrl+shift+i', 'ctrl+l'
    """
    try:
        d = _xtest_display()
        key_list = [k.strip() for k in keys.split("+")]
        # Press all keys in order, release in reverse
        for k in key_list:
            _xtest_press_key(d, k, True)
            time.sleep(0.03)
        time.sleep(0.05)
        for k in reversed(key_list):
            _xtest_press_key(d, k, False)
            time.sleep(0.03)
        return {"success": True, "keys": keys}
    except Exception as e:
        memory.save_error(
            str(e),
            "Key press failed. Valid combos: ctrl+c, alt+tab. Single keys: enter, escape, tab, f5.",
            tool_name="desktop_key", context_key="xtest_key_error",
        )
        return {"success": False, "error": str(e)}


# ---------------------------------------------------------------------------
# desktop_get_windows
# ---------------------------------------------------------------------------

def desktop_get_windows() -> dict:
    """
    List all open windows on the desktop.
    Shows window titles so you know what apps are open.
    """
    # Try wmctrl
    try:
        result = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            windows = []
            for line in result.stdout.strip().splitlines():
                parts = line.split(None, 3)
                if len(parts) >= 4:
                    windows.append({"id": parts[0], "title": parts[3]})
            return {"success": True, "source": "wmctrl", "windows": windows}
    except FileNotFoundError:
        pass

    # Fallback: xdotool
    try:
        result = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--name", ""],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            ids = result.stdout.strip().splitlines()
            return {"success": True, "source": "xdotool", "window_ids": ids}
    except FileNotFoundError:
        pass

    return {
        "success": False,
        "error": "Window list unavailable. Install: sudo apt install wmctrl",
    }
