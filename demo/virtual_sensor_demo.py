"""Virtual Temperature Sensor — STMicroelectronics workshop and customer demo.

Full-screen interface for ``firmware_validation``. It shows the motor
temperature measured by the D6T infrared sensor next to the one estimated by
the NanoEdge AI model running on the STM32, with a live chart that highlights
heating ("motor running") and cooling ("cooling down") phases.

A single button drives the motor: **Start the motor** sends
``PROFILE,VARIABLE_ALL`` (random speed and TB-200S load, the profile of the B2
button); once it runs, the same button becomes **Stop the motor** and sends
``STOP``. Telemetry keeps flowing after a stop, so the chart shows the cooling.

Look: 2025 ST brand, flat and typographic. Quantum Blue background, Photon
White text, Amber Flux only for the AI estimate and the call to action, the
secondary palette for supporting graphics, ST Core typeface. The ST Bloom
animation plays at start-up (Windows: frames are stretched by GDI, off the Tk
thread, at 30 fps). Brand files come from ``demo/resources``
(``demo/tools/build_resources.py``); without them the demo falls back to
system fonts and skips the intro.

The board logic lives in ``sensor_core.py``.
"""

from __future__ import annotations

import argparse
import io
import logging
import math
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from collections import deque
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from PIL import Image, ImageDraw, ImageFont, ImageTk

from sensor_core import (
    ACCURACY_THRESHOLDS,
    ACCURACY_WAITING,
    PHASE_COOLING,
    PHASE_RUNNING,
    STATE_COOLING,
    STATE_RUNNING,
    STATE_STARTING,
    STATE_STOPPING,
    STOP_COMMAND,
    CsvSessionRecorder,
    DemoController,
    SerialLink,
    SimulatedBoard,
    ValidationSample,
    accuracy_level,
    format_clock,
    format_one_decimal,
    list_ports,
)

import matplotlib  # noqa: E402

matplotlib.use("TkAgg")
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
from matplotlib import font_manager  # noqa: E402
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402
from matplotlib.transforms import blended_transform_factory  # noqa: E402


# --------------------------------------------------------------------------
# Paths and links
# --------------------------------------------------------------------------
DEMO_DIRECTORY = Path(__file__).resolve().parent
FROZEN = bool(getattr(sys, "frozen", False))
RESOURCES = Path(getattr(sys, "_MEIPASS", DEMO_DIRECTORY)) / "resources"
FONTS_DIRECTORY = RESOURCES / "fonts"
INTRO_ARCHIVE = RESOURCES / "intro.zip"
CV_FILE = RESOURCES / "cv.pdf"
APP_TITLE = "Virtual Temperature Sensor · STMicroelectronics"
APP_VERSION = "3.0"
GITHUB_URL = "https://github.com/melvinf1team/pmsm-temperature-prediction-stm32"


def sessions_directory() -> Path:
    """Session CSVs go next to the .exe, or into demo/sessions from the sources."""
    if FROZEN:
        return Path(sys.executable).resolve().parent / "sessions"
    return DEMO_DIRECTORY / "sessions"


def intro_frame_names() -> list[str]:
    """JPEG frames of the Bloom intro, in playback order (empty without resources)."""
    try:
        with zipfile.ZipFile(INTRO_ARCHIVE) as archive:
            return sorted(name for name in archive.namelist() if name.lower().endswith(".jpg"))
    except (OSError, zipfile.BadZipFile):
        return []


# --------------------------------------------------------------------------
# ST brand
# --------------------------------------------------------------------------
PALETTE = {
    # Primary palette
    "quantum_blue": "#001E91",
    "photon_white": "#FFFFFF",
    "amber_flux": "#FAD200",  # highlights and calls to action only
    # Secondary palette: supporting graphics, never on its own
    "graphene_grey": "#B0B7B9",
    "silicon_mist": "#DBE2E9",
    "lithium_haze": "#B0BDB0",
    "silica_raw": "#D7C4B7",
    "ceramic_dust": "#E3DFC3",
}


def hex_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def rgba(color: str, alpha: float = 1.0) -> tuple[int, int, int, int]:
    return (*hex_rgb(color), int(round(255 * alpha)))


def mix(color_a: str, color_b: str, amount: float) -> str:
    a, b = hex_rgb(color_a), hex_rgb(color_b)
    return "#" + "".join(f"{round(x + (y - x) * amount):02X}" for x, y in zip(a, b))


BLUE = PALETTE["quantum_blue"]
WHITE = PALETTE["photon_white"]
AMBER = PALETTE["amber_flux"]
MUTED = mix(WHITE, BLUE, 0.34)    # secondary text
FAINT = mix(WHITE, BLUE, 0.80)    # hairlines, inactive marks
SUBTLE = mix(WHITE, BLUE, 0.88)   # disabled fills
RUNNING_FILL = mix(BLUE, PALETTE["silica_raw"], 0.11)
COOLING_FILL = mix(BLUE, PALETTE["silicon_mist"], 0.08)
BAND_FILL = mix(BLUE, WHITE, 0.10)

ACCURACY_TEXT = {
    "EXCELLENT": "Excellent",
    "GOOD": "Good",
    "FAIR": "Fair",
    "POOR": "Poor",
    ACCURACY_WAITING: "Waiting for data",
}
ACCURACY_ORDER = [label for _bound, label in ACCURACY_THRESHOLDS] + ["POOR"]

TK_FONTS = {
    # weight: (ST Core family, fallback family, Tk weight)
    "light": ("ST Core Light", "Segoe UI Light", "normal"),
    "regular": ("ST Core", "Segoe UI", "normal"),
    "medium": ("ST Core Medium", "Segoe UI Semibold", "normal"),
    "semibold": ("ST Core SemiBold", "Segoe UI Semibold", "normal"),
}
PIL_FONT_FILES = {
    "regular": ("STCore-Regular.ttf", "segoeui.ttf"),
    "medium": ("STCore-Medium.ttf", "seguisb.ttf"),
}

DESIGN_WIDTH = 1920
DESIGN_HEIGHT = 1080
SUPERSAMPLING = 3

# --------------------------------------------------------------------------
# Timing and chart
# --------------------------------------------------------------------------
EVENT_REFRESH_MS = 40
VIEW_REFRESH_MS = 250
CHART_REFRESH_MS = 500
ANIMATION_REFRESH_MS = 40
LAYOUT_DEBOUNCE_MS = 120
INTRO_FPS = 30.0
INTRO_FADE_STEPS = 12
REVEAL_STEPS = 16
EASTER_EGG_CLICKS = 5
EASTER_EGG_WINDOW_S = 2.5

TOLERANCE_BAND_C = 1.0  # the "Excellent" zone
CHART_WINDOW_S = 600.0
CHART_MIN_SPAN_S = 120.0
CHART_MAX_POINTS = 1500


# --------------------------------------------------------------------------
# Drawing helpers
# --------------------------------------------------------------------------
def rounded_shape(width: int, height: int, radius: int, fill: tuple[int, int, int, int]) -> Image.Image:
    """Anti-aliased flat rounded rectangle."""
    s = SUPERSAMPLING
    big = Image.new("RGBA", (width * s, height * s), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, width * s - 1, height * s - 1), radius=radius * s, fill=fill)
    return big.resize((width, height), Image.LANCZOS)


def load_pil_font(weight: str, size_px: int):
    brand_file, system_file = PIL_FONT_FILES[weight]
    for candidate in (FONTS_DIRECTORY / brand_file, Path("C:/Windows/Fonts") / system_file):
        try:
            return ImageFont.truetype(str(candidate), size_px)
        except OSError:
            continue
    return ImageFont.load_default(size_px)


def render_motor_icon(size: int, angle_deg: float, color: str) -> Image.Image:
    """Line-drawn motor: stator ring and a three-spoke rotor."""
    s = SUPERSAMPLING
    big = size * s
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    center = big / 2
    stroke = max(2, round(big * 0.07))
    radius = big / 2 - stroke
    draw.ellipse((center - radius, center - radius, center + radius, center + radius),
                 outline=rgba(color), width=stroke)
    reach = radius * 0.62
    for index in range(3):
        angle = math.radians(angle_deg + index * 120.0)
        end = (center + reach * math.cos(angle), center + reach * math.sin(angle))
        draw.line((center, center, *end), fill=rgba(color), width=stroke)
        draw.ellipse((end[0] - stroke / 2, end[1] - stroke / 2, end[0] + stroke / 2, end[1] + stroke / 2),
                     fill=rgba(color))
    hub = stroke * 0.9
    draw.ellipse((center - hub, center - hub, center + hub, center + hub), fill=rgba(color))
    return image.resize((size, size), Image.LANCZOS)


def register_brand_fonts() -> None:
    """Load the ST Core files for this process only (Tk and matplotlib)."""
    if not FONTS_DIRECTORY.is_dir():
        return
    for path in sorted(FONTS_DIRECTORY.glob("*.ttf")):
        try:
            font_manager.fontManager.addfont(str(path))
        except Exception:
            continue
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.gdi32.AddFontResourceExW(str(path), 0x10, 0)  # FR_PRIVATE
            except Exception:
                pass


def enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def close_startup_splash() -> None:
    """Close the PyInstaller start-up image of the .exe, once the window is ready."""
    if not FROZEN:
        return
    try:
        import pyi_splash  # only exists inside a PyInstaller build with a splash

        pyi_splash.close()
    except Exception:
        pass


# --------------------------------------------------------------------------
# Intro: the ST Bloom animation, drawn by GDI at 30 fps
# --------------------------------------------------------------------------
class GdiSurface:
    """Stretch RGB frames onto a window with GDI (HALFTONE filtering).

    Tk photo images are too slow for full-screen video on high-resolution
    screens; StretchDIBits is done by the graphics driver and can be called
    from a worker thread.
    """

    def __init__(self, hwnd: int, width: int, height: int) -> None:
        import ctypes
        import ctypes.wintypes as wt

        class BitmapInfoHeader(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD),
            ]

        self.ctypes = ctypes
        self.header_type = BitmapInfoHeader
        self.user32 = ctypes.windll.user32
        self.gdi32 = ctypes.windll.gdi32
        self.user32.GetDC.restype = wt.HDC
        self.user32.GetDC.argtypes = [wt.HWND]
        self.user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        self.gdi32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
        self.gdi32.SetBrushOrgEx.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        self.gdi32.StretchDIBits.argtypes = [wt.HDC] + [ctypes.c_int] * 8 + [
            ctypes.c_char_p, ctypes.POINTER(BitmapInfoHeader), wt.UINT, wt.DWORD]
        self.hwnd = hwnd
        self.width = width
        self.height = height

    def crop_to_window(self, frame: Image.Image) -> Image.Image:
        source_w, source_h = frame.size
        target = self.width / self.height
        if source_w / source_h > target:
            crop_w = round(source_h * target)
            left = (source_w - crop_w) // 2
            return frame.crop((left, 0, left + crop_w, source_h))
        crop_h = round(source_w / target)
        top = (source_h - crop_h) // 2
        return frame.crop((0, top, source_w, top + crop_h))

    def blit(self, frame: Image.Image) -> None:
        width, height = frame.size
        header = self.header_type(40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)  # top-down, 32 bpp
        hdc = self.user32.GetDC(self.hwnd)
        if not hdc:
            return
        try:
            self.gdi32.SetStretchBltMode(hdc, 4)  # HALFTONE
            self.gdi32.SetBrushOrgEx(hdc, 0, 0, None)
            self.gdi32.StretchDIBits(hdc, 0, 0, self.width, self.height, 0, 0, width, height,
                                     frame.tobytes("raw", "BGRX"), self.ctypes.byref(header), 0, 0x00CC0020)
        finally:
            self.user32.ReleaseDC(self.hwnd, hdc)


class IntroPlayer:
    """Bloom animation over the dashboard, then a fade to Quantum Blue and a slide-up reveal."""

    def __init__(self, app: "VirtualSensorDemoApp", frames: list[str]) -> None:
        self.app = app
        self.frames = frames
        self.canvas = tk.Canvas(app, bg=BLUE, highlightthickness=0, bd=0, cursor="none")
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.lift(self.canvas)  # Canvas.lift() raises canvas items, not the widget
        self.canvas.bind("<Button-1>", lambda _event: self.skip())
        self.stop_event = threading.Event()
        self.done_event = threading.Event()
        self.finished = False

    @property
    def active(self) -> bool:
        return not self.finished

    def start(self) -> None:
        self.canvas.update_idletasks()
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        try:
            surface = GdiSurface(self.canvas.winfo_id(), width, height)
        except Exception:
            self.done_event.set()
        else:
            threading.Thread(target=self._play, args=(surface,), name="intro", daemon=True).start()
        self.app.after(30, self._watch)

    def skip(self) -> None:
        self.stop_event.set()

    def _play(self, surface: GdiSurface) -> None:
        last: Image.Image | None = None
        try:
            with zipfile.ZipFile(INTRO_ARCHIVE) as archive:
                start = time.perf_counter()
                for index, name in enumerate(self.frames):
                    if self.stop_event.is_set():
                        break
                    due = start + index / INTRO_FPS
                    if time.perf_counter() > due + 1.0 / INTRO_FPS and index < len(self.frames) - 1:
                        continue  # late: drop the frame, keep the timing
                    frame = surface.crop_to_window(Image.open(io.BytesIO(archive.read(name))).convert("RGB"))
                    delay = due - time.perf_counter()
                    if delay > 0 and self.stop_event.wait(delay):
                        break
                    surface.blit(frame)
                    last = frame
            if last is not None:
                flat = Image.new("RGB", last.size, hex_rgb(BLUE))
                for step in range(1, INTRO_FADE_STEPS + 1):
                    surface.blit(Image.blend(last, flat, step / INTRO_FADE_STEPS))
                    time.sleep(0.022)
        except Exception:
            pass
        finally:
            self.done_event.set()

    def _watch(self) -> None:
        if self.done_event.is_set():
            self._reveal(1)
        else:
            self.app.after(30, self._watch)

    def _reveal(self, step: int) -> None:
        """Slide the blue curtain up to uncover the dashboard."""
        if step > REVEAL_STEPS:
            self.finish()
            return
        t = step / REVEAL_STEPS
        eased = 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2
        self.canvas.place_configure(y=-round(self.app.winfo_height() * eased))
        self.app.after(16, lambda: self._reveal(step + 1))

    def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        self.stop_event.set()
        self.canvas.destroy()
        self.app.on_intro_finished()


# --------------------------------------------------------------------------
# Application
# --------------------------------------------------------------------------
class VirtualSensorDemoApp(tk.Tk):
    def __init__(
        self,
        *,
        simulate: bool = False,
        port: str | None = None,
        fullscreen: bool = True,
        record: bool = True,
        intro: bool = True,
        link=None,
    ) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.configure(bg=BLUE)
        self.minsize(1100, 660)
        icon_path = RESOURCES / "app.ico"
        if icon_path.is_file():
            try:
                self.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass

        self.brand_fonts = "ST Core Light" in set(tkfont.families(self))
        matplotlib.rcParams["font.family"] = ["ST Core" if self.brand_fonts else "Segoe UI", "DejaVu Sans"]
        self.device_pixel_ratio = max(1.0, self.winfo_fpixels("1i") / 96.0)
        self.scale = 1.0
        self.tk_font_cache: dict[tuple[str, int], tkfont.Font] = {}
        self.pil_font_cache: dict[tuple[str, int], object] = {}
        self.image_cache: dict[tuple, ImageTk.PhotoImage] = {}

        self.events: queue.Queue = queue.Queue()
        self.controller = DemoController(time.monotonic())
        self.simulated = simulate
        if link is not None:
            self.link = link
        elif simulate:
            self.link = SimulatedBoard(self.events)
        else:
            self.link = SerialLink(self.events, forced_port=port)
        self.link_connected = False
        self.link_port: str | None = None
        self.link_error: str | None = None
        self.record_enabled = record and not simulate
        self.recorder: CsvSessionRecorder | None = None
        self.invalid_frames = 0
        self.chart_dirty = True
        self.motor_angle = 0.0
        self.motor_key = None
        self.motor_photo: ImageTk.PhotoImage | None = None
        self.settings_window: tk.Toplevel | None = None
        self.dynamic_artists: list = []
        self.items: dict[str, int] = {}
        self.baselines: dict[str, int] = {}
        self.button_hover = False
        self.button_drawn = None
        self.button_mode = "start"
        self.status_drawn = None
        self.shown_notice = None
        self.toast_after: str | None = None
        self.logo_clicks: deque[float] = deque(maxlen=EASTER_EGG_CLICKS)
        self.layout_size: tuple[int, int] | None = None
        self.layout_after: str | None = None
        self.wordmark = self.load_image(RESOURCES / "st_wordmark_white.png")
        self.payoff = self.load_image(RESOURCES / "payoff_white.png")

        self.stage = tk.Canvas(self, bg=BLUE, highlightthickness=0, bd=0)
        self.stage.pack(fill=tk.BOTH, expand=True)
        self.build_chart()

        frames = intro_frame_names() if intro and sys.platform == "win32" else []
        self.intro: IntroPlayer | None = IntroPlayer(self, frames) if frames else None
        self.intro_pending = self.intro is not None

        self.bind("<Configure>", self.on_configure)
        self.bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        self.fullscreen = False
        self.geometry(f"{min(1600, screen_w)}x{min(900, screen_h)}")
        if fullscreen:
            self.set_fullscreen(True)

        self.link.start()
        self.after(EVENT_REFRESH_MS, self.process_events)
        self.after(VIEW_REFRESH_MS, self.refresh_view)
        self.after(CHART_REFRESH_MS, self.refresh_chart)
        self.after(ANIMATION_REFRESH_MS, self.animate)

    # ---- resources ----------------------------------------------------------
    @staticmethod
    def load_image(path: Path) -> Image.Image | None:
        try:
            return Image.open(path).convert("RGBA")
        except OSError:
            return None

    def u(self, value: float) -> int:
        """Design pixels (1920x1080 layout) to screen pixels."""
        return max(1, int(round(value * self.scale)))

    def font(self, weight: str, size: float) -> tkfont.Font:
        px = self.u(size)
        key = (weight, px)
        if key not in self.tk_font_cache:
            brand_family, fallback_family, tk_weight = TK_FONTS[weight]
            family = brand_family if self.brand_fonts else fallback_family
            self.tk_font_cache[key] = tkfont.Font(self, family=family, size=-px, weight=tk_weight)
        return self.tk_font_cache[key]

    def pil_font(self, weight: str, size: float):
        px = self.u(size)
        key = (weight, px)
        if key not in self.pil_font_cache:
            self.pil_font_cache[key] = load_pil_font(weight, px)
        return self.pil_font_cache[key]

    def photo(self, key: tuple, factory) -> ImageTk.PhotoImage:
        if key not in self.image_cache:
            self.image_cache[key] = ImageTk.PhotoImage(factory())
        return self.image_cache[key]

    def scaled_logo(self, image: Image.Image, height: int) -> ImageTk.PhotoImage:
        return self.photo(("logo", id(image), height), lambda: image.resize(
            (round(image.width * height / image.height), height), Image.LANCZOS))

    def text(self, key: str, x: float, y: float, text: str, weight: str, size: float, color: str,
             anchor: str = "nw", **options) -> int:
        item = self.stage.create_text(x, y, text=text, font=self.font(weight, size), fill=color, anchor=anchor,
                                      **options)
        self.items[key] = item
        return item

    def rule(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.stage.create_line(x0, y0, x1, y1, fill=FAINT, width=max(1, self.u(1.5)))

    # ---- layout -------------------------------------------------------------
    def on_configure(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        if (event.width, event.height) == self.layout_size:
            return
        if self.layout_after is not None:
            self.after_cancel(self.layout_after)
        self.layout_after = self.after(LAYOUT_DEBOUNCE_MS, self.apply_layout)

    def apply_layout(self) -> None:
        self.layout_after = None
        width, height = self.winfo_width(), self.winfo_height()
        if width < 400 or height < 300:
            return
        self.layout_size = (width, height)
        self.scale = min(width / DESIGN_WIDTH, height / DESIGN_HEIGHT)
        u = self.u
        self.margin = margin = u(80)

        self.image_cache.clear()
        self.items.clear()
        self.button_drawn = None
        self.status_drawn = None
        self.shown_notice = None
        self.motor_key = None
        self.stage.delete("all")

        # Vertical rhythm from the real font metrics.
        self.header_y = u(70)
        self.title_top = u(128)
        title_bottom = self.title_top + self.font("light", 72).metrics("linespace")
        description_top = title_bottom + u(2)
        rule_top = description_top + self.font("regular", 22).metrics("linespace") + u(30)
        kpi_top = rule_top + u(30)
        kpi_bottom = kpi_top + u(220)
        rule_middle = kpi_bottom + u(16)
        self.footer_rule = height - u(128)
        self.footer_y = (self.footer_rule + height) // 2
        self.chart_header_y = rule_middle + u(36)
        self.chart_rect = (margin - u(6), rule_middle + u(66), width - margin + u(4), self.footer_rule - u(20))

        self.draw_header(width)
        self.text("title", margin - u(3), self.title_top, "Virtual Temperature Sensor", "light", 72, WHITE)
        self.text("description", margin, description_top,
                  "Estimated in real time by AI on an STM32. No temperature sensor needed.",
                  "regular", 22, MUTED)
        title_right = self.stage.bbox(self.items["title"])[2]
        self.draw_steps(width - margin, max(title_right, self.stage.bbox(self.items["description"])[2]) + u(64))
        self.rule(margin, rule_top, width - margin, rule_top)
        self.draw_kpis(width, kpi_top, kpi_bottom)
        self.rule(margin, rule_middle, width - margin, rule_middle)
        self.draw_chart_header(width)
        self.rule(margin, self.footer_rule, width - margin, self.footer_rule)
        self.draw_footer(width)

        cx0, cy0, cx1, cy1 = self.chart_rect
        self.stage.create_window(cx0, cy0, anchor="nw", window=self.chart_widget, width=cx1 - cx0, height=cy1 - cy0)
        self.configure_axis()

        self.refresh_view(reschedule=False)
        self.draw_motor_icon()
        self.chart_dirty = True
        self.redraw_chart()
        close_startup_splash()
        if self.intro is not None and self.intro_pending:
            self.intro_pending = False
            self.intro.start()

    def draw_header(self, width: int) -> None:
        u = self.u
        if self.wordmark is not None:
            logo = self.scaled_logo(self.wordmark, u(38))
            self.items["logo"] = self.stage.create_image(self.margin, self.header_y, anchor="w", image=logo,
                                                         tags=("logo",))
        else:
            self.text("logo", self.margin, self.header_y, "STMicroelectronics", "medium", 26, WHITE, anchor="w",
                      tags=("logo",))
        self.stage.tag_bind("logo", "<Button-1>", lambda _event: self.on_logo_click())

        gear_x = width - self.margin
        self.text("gear", gear_x, self.header_y, "⚙", "regular", 28, MUTED, anchor="e", tags=("gear",))
        self.stage.itemconfigure(self.items["gear"], font=("Segoe UI Symbol", -u(28)))
        self.stage.tag_bind("gear", "<Button-1>", lambda _event: self.open_settings())
        self.stage.tag_bind("gear", "<Enter>", lambda _event: self.stage.itemconfigure("gear", fill=WHITE))
        self.stage.tag_bind("gear", "<Leave>", lambda _event: self.stage.itemconfigure("gear", fill=MUTED))
        self.status_right = gear_x - u(56)

    def draw_steps(self, right: int, min_left: int) -> None:
        """How it works, as three numbered editorial steps right of the title."""
        u = self.u
        steps = (
            ("01", "Current and speed\nmeasured by the drive", MUTED),
            ("02", "NanoEdge AI model\nrunning on the STM32", AMBER),
            ("03", "Motor temperature,\nwith no sensor", MUTED),
        )
        column, gap = u(228), u(30)
        left = right - 3 * column - 2 * gap
        if left < min_left:
            return
        top = self.title_top + u(16)
        for index, (number, label, number_color) in enumerate(steps):
            x = left + index * (column + gap)
            self.stage.create_line(x, top, x + column, top, fill=AMBER if index == 1 else FAINT,
                                   width=max(1, u(2)), tags=("steps",))
            self.stage.create_text(x, top + u(16), text=number, anchor="nw", font=self.font("medium", 16),
                                   fill=number_color, tags=("steps",))
            self.stage.create_text(x, top + u(44), text=label, anchor="nw", font=self.font("regular", 19),
                                   fill=WHITE, tags=("steps",))
        self.steps_box = (left, top, right)

    def draw_kpis(self, width: int, top: int, bottom: int) -> None:
        u = self.u
        column = (width - 2 * self.margin) / 3
        columns = [self.margin + index * column for index in range(3)]
        for x in columns[1:]:
            self.rule(x, top, x, bottom)
        inset = u(44)
        baseline = top + u(158)
        caption_y = baseline + u(26)
        specs = (
            ("measured", columns[0], WHITE, "Measured temperature", "Infrared sensor · the reference"),
            ("estimated", columns[1] + inset, AMBER, "AI estimate", "NanoEdge AI on STM32 · no sensor"),
            ("difference", columns[2] + inset, None, "Difference", ""),
        )
        value_font = self.font("light", 140)
        for key, x, swatch, label, caption in specs:
            label_x = x
            if swatch is not None:
                self.stage.create_line(x, top + u(14), x + u(24), top + u(14), fill=swatch, width=max(2, u(3)))
                label_x = x + u(36)
            self.text(f"{key}_label", label_x, top + u(14), label, "regular", 21, MUTED, anchor="w")
            self.baselines[key] = baseline
            self.text(f"{key}_value", x - u(6), baseline + value_font.metrics("descent"), "--.-", "light", 140,
                      swatch or WHITE, anchor="sw")
            self.text(f"{key}_unit", x, top, "°C", "light", 44, swatch or WHITE)
            self.place_unit(key)
            if caption:
                self.text(f"{key}_caption", x, caption_y, caption, "regular", 18, MUTED)

        # Difference level: four flat steps, the current one lit, then its name and the average.
        x = specs[2][1]
        segment_w, segment_h, segment_gap = u(34), u(6), u(5)
        self.level_segments = []
        mid = caption_y + u(11)
        for index in range(len(ACCURACY_ORDER)):
            x0 = x + index * (segment_w + segment_gap)
            self.level_segments.append(self.stage.create_rectangle(
                x0, mid - segment_h / 2, x0 + segment_w, mid + segment_h / 2, fill=FAINT, outline=""))
        level_x = x + len(ACCURACY_ORDER) * (segment_w + segment_gap) + u(12)
        self.text("level", level_x, mid, "Waiting for data", "medium", 19, WHITE, anchor="w")
        self.text("average", level_x, mid, "", "regular", 18, MUTED, anchor="w")

    def place_unit(self, key: str) -> None:
        box = self.stage.bbox(self.items[f"{key}_value"])
        if not box:
            return
        unit_font = self.font("light", 44)
        cap_top = self.baselines[key] - round(0.70 * self.u(140))
        unit_offset = unit_font.metrics("ascent") - round(0.70 * self.u(44))
        self.stage.coords(self.items[f"{key}_unit"], box[2] + self.u(8), cap_top - unit_offset)

    def draw_chart_header(self, width: int) -> None:
        u = self.u
        y = self.chart_header_y
        dot = u(5)
        self.items["live_dot"] = self.stage.create_oval(self.margin, y - dot, self.margin + 2 * dot, y + dot,
                                                        fill=MUTED, outline="")
        self.text("live", self.margin + u(22), y, "Live", "medium", 20, WHITE, anchor="w")
        live_right = self.stage.bbox(self.items["live"])[2]
        self.text("window", live_right + u(14), y, "Last 10 minutes", "regular", 18, MUTED, anchor="w")

        legend = (
            ("line", WHITE, "Measured"),
            ("line", AMBER, "AI estimate"),
            ("box", BAND_FILL, f"±{TOLERANCE_BAND_C:g} °C"),
            ("box", RUNNING_FILL, "Motor running"),
            ("box", COOLING_FILL, "Cooling down"),
        )
        legend_font = self.font("regular", 17)
        x = width - self.margin
        for kind, color, label in reversed(legend):
            self.stage.create_text(x, y, text=label, anchor="e", fill=MUTED, font=legend_font)
            x -= legend_font.measure(label) + u(10)
            if kind == "line":
                self.stage.create_line(x - u(22), y, x, y, fill=color, width=max(2, u(3)))
            else:
                self.stage.create_rectangle(x - u(16), y - u(8), x, y + u(8), fill=color,
                                            outline=FAINT if color != RUNNING_FILL else "")
            x -= u(22) + u(34)

    def draw_footer(self, width: int) -> None:
        u = self.u
        y = self.footer_y
        self.button_size = (u(320), u(76))
        self.items["button"] = self.stage.create_image(self.margin, y, anchor="w", tags=("button",))
        self.stage.tag_bind("button", "<Enter>", lambda _event: self.set_button_hover(True))
        self.stage.tag_bind("button", "<Leave>", lambda _event: self.set_button_hover(False))
        self.stage.tag_bind("button", "<ButtonRelease-1>", lambda _event: self.on_toggle())

        icon_x = self.margin + self.button_size[0] + u(70)
        self.items["motor_icon"] = self.stage.create_image(icon_x, y, anchor="center")
        text_x = icon_x + u(48)
        self.text("state_title", text_x, y + u(2), "", "medium", 24, WHITE, anchor="sw")
        self.text("state_detail", text_x, y + u(8), "", "regular", 18, MUTED, anchor="nw")
        if self.payoff is not None:
            self.stage.create_image(width - self.margin, y, anchor="e", image=self.scaled_logo(self.payoff, u(28)))

    # ---- single motor button --------------------------------------------------
    def button_image(self, mode: str, text: str, enabled: bool, hover: bool) -> ImageTk.PhotoImage:
        width, height = self.button_size

        def factory() -> Image.Image:
            if not enabled:
                fill, ink = rgba(SUBTLE), rgba(MUTED)
            elif mode == "start":
                fill, ink = rgba(mix(AMBER, WHITE, 0.3) if hover else AMBER), rgba(BLUE)
            else:
                fill, ink = rgba(mix(WHITE, AMBER, 0.15) if hover else WHITE), rgba(BLUE)
            image = rounded_shape(width, height, self.u(8), fill)
            draw = ImageDraw.Draw(image)
            font = self.pil_font("medium", 23)
            icon = self.u(15)
            gap = self.u(16)
            total = (icon + gap if mode != "busy" else 0) + font.getlength(text)
            left = (width - total) / 2
            cy = height / 2
            if mode == "start":
                draw.polygon([(left, cy - icon * 0.6), (left, cy + icon * 0.6), (left + icon, cy)], fill=ink)
            elif mode == "stop":
                half = icon * 0.48
                draw.rectangle((left + icon / 2 - half, cy - half, left + icon / 2 + half, cy + half), fill=ink)
            text_x = left + (icon + gap if mode != "busy" else 0)
            draw.text((text_x, cy), text, font=font, fill=ink, anchor="lm")
            return image

        return self.photo(("button", mode, text, enabled, hover), factory)

    def update_button(self, mode: str, text: str, enabled: bool) -> None:
        self.button_mode = mode
        self.button_enabled = enabled
        key = (mode, text, enabled, self.button_hover)
        if key == self.button_drawn:
            return
        self.button_drawn = key
        self.stage.itemconfigure(self.items["button"],
                                 image=self.button_image(mode, text, enabled, self.button_hover and enabled))
        self.stage.configure(cursor="hand2" if self.button_hover and enabled else "")

    def set_button_hover(self, hover: bool) -> None:
        self.button_hover = hover
        self.refresh_view(reschedule=False)

    def on_toggle(self) -> None:
        if self.intro is not None and self.intro.active:
            self.intro.skip()
            return
        if not getattr(self, "button_enabled", False):
            return
        if self.button_mode == "start":
            self.on_start()
        elif self.button_mode == "stop":
            self.on_stop()

    # ---- shortcuts, intro and easter egg ---------------------------------------
    def bind_shortcuts(self) -> None:
        self.bind("<F11>", lambda _event: self.set_fullscreen(not self.fullscreen))
        self.bind("<Escape>", lambda _event: self.set_fullscreen(False))
        self.bind("<Control-r>", lambda _event: self.reset_chart())
        self.bind("<Control-R>", lambda _event: self.reset_chart())
        self.bind("<space>", lambda _event: self.on_toggle())
        self.bind("<Key>", self.on_key, add="+")

    def on_key(self, _event: tk.Event) -> None:
        if self.intro is not None and self.intro.active:
            self.intro.skip()

    def set_fullscreen(self, enabled: bool) -> None:
        if enabled == self.fullscreen:
            return
        self.fullscreen = enabled
        self.attributes("-fullscreen", enabled)
        if not enabled:
            try:
                self.state("zoomed")
            except tk.TclError:
                pass

    def on_intro_finished(self) -> None:
        self.intro = None
        self.chart_dirty = True
        self.refresh_view(reschedule=False)
        self.redraw_chart()
        self.focus_force()

    def replay_intro(self) -> None:
        frames = intro_frame_names()
        if not frames or self.intro is not None or self.layout_size is None or sys.platform != "win32":
            return
        self.intro = IntroPlayer(self, frames)
        self.intro.start()

    def on_logo_click(self) -> None:
        now = time.monotonic()
        self.logo_clicks.append(now)
        if len(self.logo_clicks) == EASTER_EGG_CLICKS and now - self.logo_clicks[0] <= EASTER_EGG_WINDOW_S:
            self.logo_clicks.clear()
            self.open_cv()

    def open_cv(self) -> None:
        """Easter egg: open the CV of the demo's author."""
        if not CV_FILE.is_file():
            return
        target = Path(tempfile.gettempdir()) / "Melvin_CV.pdf"
        try:
            shutil.copyfile(CV_FILE, target)  # outside the .exe's temporary folder
            os.startfile(str(target))
        except (OSError, AttributeError):
            return
        self.show_toast("You found the easter egg · opening the CV of the demo's author")

    def show_toast(self, message: str) -> None:
        if self.layout_size is None:
            return
        self.stage.delete("toast")
        u = self.u
        font = self.font("medium", 19)
        width, height = font.measure(message) + u(56), u(56)
        x = self.layout_size[0] / 2
        y = self.footer_rule - u(48)
        image = self.photo(("toast", width), lambda: rounded_shape(width, height, u(8), rgba(WHITE)))
        self.stage.create_image(x, y, image=image, tags=("toast",))
        self.stage.create_text(x, y, text=message, font=font, fill=BLUE, tags=("toast",))
        if self.toast_after is not None:
            self.after_cancel(self.toast_after)
        self.toast_after = self.after(3500, lambda: self.stage.delete("toast"))

    def open_github(self) -> None:
        webbrowser.open(GITHUB_URL)

    # ---- actions ------------------------------------------------------------
    def on_start(self) -> None:
        command = self.controller.request_start(time.monotonic())
        if command is not None and not self.link.write(command):
            self.controller.command_not_sent()
        self.refresh_view(reschedule=False)

    def on_stop(self) -> None:
        command = self.controller.request_stop(time.monotonic())
        if command is not None and not self.link.write(command):
            self.controller.command_not_sent()
        self.refresh_view(reschedule=False)

    def send_again(self, command: bytes | None) -> None:
        """Send again a motor command lost or damaged on the serial link."""
        if command is not None and not self.link.write(command):
            self.controller.command_not_sent()

    def reset_chart(self) -> None:
        self.controller.reset_session(time.monotonic())
        self.close_recorder()
        self.chart_dirty = True

    # ---- event processing ---------------------------------------------------
    def process_events(self) -> None:
        try:
            while True:
                self.handle_event(self.events.get_nowait())
        except queue.Empty:
            pass
        self.after(EVENT_REFRESH_MS, self.process_events)

    def handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "sample":
            _kind, timestamp, actual_c, predicted_c, load_a, *ambient = event
            sample = self.controller.on_sample(timestamp, actual_c, predicted_c, load_a, *ambient)
            self.record_sample(sample)
            self.chart_dirty = True
        elif kind == "control":
            _kind, timestamp, line = event
            self.send_again(self.controller.on_control_line(line, timestamp))
            self.chart_dirty = True
        elif kind == "invalid":
            self.invalid_frames += 1
        elif kind == "link":
            status, port = event[1], event[2]
            if status == "connected":
                self.link_connected = True
                self.link_port = port
                self.link_error = None
            else:
                self.link_connected = False
                self.link_port = None
                self.link_error = event[3] if len(event) > 3 else None
                self.controller.on_link_lost()

    def record_sample(self, sample: ValidationSample) -> None:
        if not self.record_enabled:
            return
        try:
            if self.recorder is None:
                directory = sessions_directory()
                directory.mkdir(parents=True, exist_ok=True)
                filename = f"demo_session_{datetime.now():%Y%m%d_%H%M%S_%f}.csv"
                self.recorder = CsvSessionRecorder(directory / filename)
            self.recorder.append(sample)
        except OSError as exc:
            print(f"CSV recording disabled: {exc}", file=sys.stderr)
            self.record_enabled = False
            self.close_recorder()

    def close_recorder(self) -> None:
        if self.recorder is not None:
            try:
                self.recorder.close()
            except OSError:
                pass
            self.recorder = None

    # ---- periodic view refresh ----------------------------------------------
    def refresh_view(self, reschedule: bool = True) -> None:
        if reschedule:
            self.after(VIEW_REFRESH_MS, self.refresh_view)
        if not self.items or (reschedule and self.intro is not None and self.intro.active):
            return
        now = time.monotonic()
        controller = self.controller
        self.send_again(controller.tick(now))
        stale = controller.is_stale(now)
        self.refresh_status(stale)
        self.refresh_notice()
        self.refresh_values(stale)
        self.refresh_motor_state(now)

        connected = self.link_connected
        if controller.state == STATE_STARTING:
            self.update_button("busy", "Starting…", False)
        elif controller.state == STATE_STOPPING:
            self.update_button("busy", "Stopping…", False)
        elif controller.can_stop:
            self.update_button("stop", "Stop the motor", connected)
        else:
            self.update_button("start", "Start the motor", connected and controller.can_start)

    def refresh_status(self, stale: bool) -> None:
        if self.simulated:
            text, dot = "Simulation", AMBER
        elif not self.link_connected:
            text, dot = "Searching for the board…", MUTED
        elif stale:
            text, dot = "Waiting for data…", MUTED
        else:
            text, dot = f"Live · {self.link_port}", PALETTE["lithium_haze"]
        live = dot != MUTED
        self.stage.itemconfigure(self.items["live_dot"], fill=AMBER if live and not stale else MUTED)
        if self.status_drawn == (text, dot):
            return
        self.status_drawn = (text, dot)
        self.stage.delete("status")
        u = self.u
        item = self.stage.create_text(self.status_right, self.header_y, text=text, anchor="e",
                                      font=self.font("regular", 18), fill=WHITE, tags=("status",))
        left = self.stage.bbox(item)[0]
        radius = u(5)
        self.stage.create_oval(left - u(14) - 2 * radius, self.header_y - radius, left - u(14), self.header_y + radius,
                               fill=dot, outline="", tags=("status",))

    def refresh_notice(self) -> None:
        notice = self.controller.notice
        if notice is self.shown_notice:
            return
        self.shown_notice = notice
        self.stage.delete("notice")
        self.stage.itemconfigure("steps", state="normal" if notice is None else "hidden")
        if notice is None or self.layout_size is None:
            return
        u = self.u
        width, height = u(720), u(104)
        right = self.layout_size[0] - self.margin
        left, top = right - width, self.title_top + u(8)
        self.stage.create_rectangle(left, top, right, top + height, fill=WHITE, outline="", tags=("notice",))
        self.stage.create_rectangle(left, top, left + u(6), top + height, fill=AMBER, outline="", tags=("notice",))
        self.stage.create_text(left + u(32), top + u(34), text=notice.title, anchor="w",
                               font=self.font("medium", 22), fill=BLUE, tags=("notice",))
        self.stage.create_text(left + u(32), top + u(70), text=notice.detail, anchor="w",
                               font=self.font("regular", 18), fill=BLUE, width=width - u(56), tags=("notice",))

    def refresh_values(self, stale: bool) -> None:
        sample = self.controller.latest
        if sample is None:
            values = ("--.-", "--.-", "--.-")
            level = ACCURACY_WAITING
        else:
            values = (format_one_decimal(sample.actual_c), format_one_decimal(sample.predicted_c),
                      format_one_decimal(sample.absolute_error_c))
            level = accuracy_level(sample.absolute_error_c)
        dim = stale and sample is not None
        for key, value, color in (("measured", values[0], WHITE), ("estimated", values[1], AMBER),
                                  ("difference", values[2], WHITE)):
            color = MUTED if dim else color
            item = self.items[f"{key}_value"]
            if self.stage.itemcget(item, "text") != value:
                self.stage.itemconfigure(item, text=value)
                self.place_unit(key)
            self.stage.itemconfigure(item, fill=color)
            self.stage.itemconfigure(self.items[f"{key}_unit"], fill=color)

        active = ACCURACY_ORDER.index(level) if level in ACCURACY_ORDER else -1
        for index, segment in enumerate(self.level_segments):
            self.stage.itemconfigure(segment, fill=WHITE if index == active else FAINT)
        self.stage.itemconfigure(self.items["level"], text=ACCURACY_TEXT[level])
        mae = self.controller.mae_c
        level_box = self.stage.bbox(self.items["level"])
        self.stage.coords(self.items["average"], level_box[2] + self.u(12), self.stage.coords(self.items["level"])[1])
        self.stage.itemconfigure(
            self.items["average"], text=f"·  average {format_one_decimal(mae)} °C" if math.isfinite(mae) else "")

    def refresh_motor_state(self, now: float) -> None:
        controller = self.controller
        state = controller.state
        duration = format_clock(now - controller.state_since_s)
        if state == STATE_STARTING:
            title, detail = "Starting the motor…", "Random speed and load"
        elif state == STATE_RUNNING:
            title, detail = "Motor running", f"Random speed and load · heating up · {duration}"
        elif state == STATE_STOPPING:
            title, detail = "Stopping the motor…", ""
        elif state == STATE_COOLING:
            title, detail = "Motor off, cooling down", f"The measurement goes on · {duration}"
        elif not self.link_connected:
            title, detail = "Motor stopped", "Connect the board with its USB cable"
        else:
            title, detail = "Motor stopped", "Start the motor to heat it up"
        for key, value in (("state_title", title), ("state_detail", detail)):
            if self.stage.itemcget(self.items[key], "text") != value:
                self.stage.itemconfigure(self.items[key], text=value)

    # ---- animation ----------------------------------------------------------
    def animate(self) -> None:
        self.after(ANIMATION_REFRESH_MS, self.animate)
        if not self.items or (self.intro is not None and self.intro.active):
            return
        state = self.controller.state
        if state in (STATE_RUNNING, STATE_STARTING, STATE_STOPPING):
            self.motor_angle = (self.motor_angle + (12.0 if state == STATE_RUNNING else 4.0)) % 360.0
        self.draw_motor_icon()

    def draw_motor_icon(self) -> None:
        if "motor_icon" not in self.items:
            return
        state = self.controller.state
        color = {
            STATE_RUNNING: AMBER,
            STATE_STARTING: AMBER,
            STATE_STOPPING: WHITE,
            STATE_COOLING: PALETTE["silicon_mist"],
        }.get(state, MUTED)
        key = (color, round(self.motor_angle))
        if key == self.motor_key:
            return
        self.motor_key = key
        self.motor_photo = ImageTk.PhotoImage(render_motor_icon(self.u(52), self.motor_angle, color))
        self.stage.itemconfigure(self.items["motor_icon"], image=self.motor_photo)

    # ---- chart --------------------------------------------------------------
    def build_chart(self) -> None:
        self.figure = Figure(figsize=(12, 4), dpi=100, facecolor=BLUE)
        self.axis = self.figure.add_subplot(111)
        self.figure.subplots_adjust(left=0.045, right=0.982, top=0.97, bottom=0.11)
        self.canvas = FigureCanvasTkAgg(self.figure, master=self.stage)
        self.chart_widget = self.canvas.get_tk_widget()
        self.chart_widget.configure(bg=BLUE, highlightthickness=0, bd=0)
        axis = self.axis
        (self.measured_line,) = axis.plot([], [], color=WHITE, solid_capstyle="round", zorder=4)
        (self.estimated_line,) = axis.plot([], [], color=AMBER, solid_capstyle="round", zorder=5)
        self.empty_text = axis.text(0.5, 0.5, "", transform=axis.transAxes, ha="center", va="center", color=MUTED)
        self.phase_transform = blended_transform_factory(axis.transData, axis.transAxes)

    def configure_axis(self) -> None:
        axis = self.axis
        scale = self.scale / self.device_pixel_ratio
        axis.set_facecolor(BLUE)
        for spine in axis.spines.values():
            spine.set_visible(False)
        axis.grid(True, axis="y", color=FAINT, linewidth=1.0 * scale)
        axis.set_axisbelow(True)
        axis.tick_params(colors=MUTED, labelsize=15 * scale, length=0, pad=8 * scale)
        axis.xaxis.set_major_formatter(FuncFormatter(lambda value, _pos: format_clock(value)))
        axis.xaxis.set_major_locator(MaxNLocator(nbins=10, steps=[1, 2, 3, 5, 6, 10]))
        axis.yaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
        axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:.0f} °C"))
        self.measured_line.set_linewidth(2.6 * scale)
        self.estimated_line.set_linewidth(2.6 * scale)
        self.empty_text.set_fontsize(24 * scale)
        self.phase_label_size = 15 * scale
        self.marker_scale = scale

    def refresh_chart(self) -> None:
        self.after(CHART_REFRESH_MS, self.refresh_chart)
        if self.layout_size is None or (self.intro is not None and self.intro.active):
            return
        if self.chart_dirty or self.controller.phases.current is not None:
            self.redraw_chart()

    def redraw_chart(self) -> None:
        if self.layout_size is None:
            return
        controller = self.controller
        now = time.monotonic()
        for artist in self.dynamic_artists:
            artist.remove()
        self.dynamic_artists.clear()
        axis = self.axis

        samples = controller.samples
        if not samples:
            self.measured_line.set_data([], [])
            self.estimated_line.set_data([], [])
            self.empty_text.set_text("Waiting for the board…" if not self.link_connected else "Waiting for data…")
            self.empty_text.set_visible(True)
            axis.set_xlim(0.0, CHART_MIN_SPAN_S)
            axis.set_ylim(20.0, 40.0)
            self.canvas.draw_idle()
            self.chart_dirty = False
            return

        self.empty_text.set_visible(False)
        last_s = samples[-1].elapsed_s
        x_live = last_s if controller.is_stale(now) else max(controller.elapsed(now), last_s)
        x_min = max(0.0, x_live - CHART_WINDOW_S)
        x_max = max(x_min + CHART_MIN_SPAN_S, x_live + (x_live - x_min) * 0.02)

        visible = [sample for sample in samples if sample.elapsed_s >= x_min] if x_min > 0 else list(samples)
        stride = max(1, math.ceil(len(visible) / CHART_MAX_POINTS))
        if stride > 1:
            visible = visible[::stride] + ([visible[-1]] if (len(visible) - 1) % stride else [])
        xs = [sample.elapsed_s for sample in visible]
        measured = [sample.actual_c for sample in visible]
        estimated = [sample.predicted_c for sample in visible]
        self.measured_line.set_data(xs, measured)
        self.estimated_line.set_data(xs, estimated)

        self.dynamic_artists.append(axis.fill_between(
            xs, [v - TOLERANCE_BAND_C for v in measured], [v + TOLERANCE_BAND_C for v in measured],
            color=WHITE, alpha=0.08, linewidth=0, zorder=2))

        span = x_max - x_min
        phase_style = {
            PHASE_RUNNING: (RUNNING_FILL, PALETTE["silica_raw"], "Motor running"),
            PHASE_COOLING: (COOLING_FILL, PALETTE["silicon_mist"], "Cooling down"),
        }
        for kind, start, end in controller.phases.visible(x_min, x_live):
            fill, ink, label = phase_style[kind]
            self.dynamic_artists.append(axis.axvspan(start, end, color=fill, linewidth=0, zorder=0))
            if (end - start) > span * 0.12:
                self.dynamic_artists.append(axis.text(
                    start + span * 0.008, 0.955, label, transform=self.phase_transform, ha="left", va="top",
                    color=ink, fontsize=self.phase_label_size, fontweight="medium"))

        scale = self.marker_scale
        for value, color in ((measured[-1], WHITE), (estimated[-1], AMBER)):
            self.dynamic_artists.append(axis.scatter([xs[-1]], [value], s=70 * scale ** 2, color=color,
                                                     edgecolors=BLUE, linewidths=2 * scale, zorder=8))

        low = min(min(measured) - TOLERANCE_BAND_C, min(estimated))
        high = max(max(measured) + TOLERANCE_BAND_C, max(estimated))
        margin = max(1.0, (high - low) * 0.18)
        axis.set_xlim(x_min, x_max)
        axis.set_ylim(low - margin * 0.4, high + margin * 1.3)
        self.canvas.draw_idle()
        self.chart_dirty = False

    # ---- settings -----------------------------------------------------------
    def open_settings(self) -> None:
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return
        window = tk.Toplevel(self)
        self.settings_window = window
        window.title("Settings")
        window.configure(bg=BLUE, padx=self.u(40), pady=self.u(32))
        window.transient(self)
        window.attributes("-topmost", True)
        window.resizable(False, False)
        if (RESOURCES / "app.ico").is_file():
            try:
                window.iconbitmap(str(RESOURCES / "app.ico"))
            except tk.TclError:
                pass

        def heading(text: str) -> None:
            tk.Label(window, text=text, font=self.font("medium", 21), fg=WHITE, bg=BLUE).pack(
                anchor="w", pady=(self.u(18), self.u(8)))

        def note(text: str) -> None:
            tk.Label(window, text=text, font=self.font("regular", 16), fg=MUTED, bg=BLUE,
                     wraplength=self.u(560), justify=tk.LEFT).pack(anchor="w")

        def action(text: str, command, *, primary: bool = False) -> None:
            normal_bg, normal_fg = (AMBER, BLUE) if primary else (SUBTLE, WHITE)
            label = tk.Label(window, text=text, font=self.font("medium", 18), fg=normal_fg, bg=normal_bg,
                             padx=self.u(20), pady=self.u(10), anchor="w", cursor="hand2")
            label.pack(fill=tk.X, pady=self.u(4))
            label.bind("<Enter>", lambda _event: label.configure(bg=WHITE, fg=BLUE))
            label.bind("<Leave>", lambda _event: label.configure(bg=normal_bg, fg=normal_fg))
            label.bind("<ButtonRelease-1>", lambda _event: command())

        heading("Board")
        if self.link.simulated:
            note("Simulation (no board)")
        elif self.link_connected:
            note(f"Connected to {self.link_port}")
        else:
            note("Not connected" + (f" · {self.link_error}" if self.link_error else ""))
        if not self.link.simulated:
            ports = {f"{port.device} · {port.description}": port.device for port in list_ports.comports()}
            choice = tk.StringVar(value=next(iter(ports), ""))
            ttk.Combobox(window, values=list(ports), textvariable=choice, state="readonly",
                         font=self.font("regular", 16), width=44).pack(fill=tk.X, pady=self.u(8))
            action("Use this port", lambda: (self.link.set_forced_port(ports.get(choice.get())), window.destroy()))
            action("Detect the board automatically", lambda: (self.link.set_forced_port(None), window.destroy()))

        heading("Display")
        action("Clear the chart   Ctrl+R", lambda: (self.reset_chart(), window.destroy()))
        action("Full screen on / off   F11", lambda: self.set_fullscreen(not self.fullscreen))
        if sys.platform == "win32" and intro_frame_names():
            action("Replay the intro", lambda: (window.destroy(), self.replay_intro()))
        if self.recorder is not None:
            note(f"Recording to {self.recorder.path}")
        elif self.record_enabled:
            note(f"Recording starts with the first data, in {sessions_directory()}")
        else:
            note("Recording: off")
        if self.invalid_frames:
            note(f"Ignored serial lines: {self.invalid_frames}")

        heading("Project")
        action("Open the GitHub repository", lambda: (self.open_github(), window.destroy()))
        action("Exit the demo", self.on_close, primary=True)

        # Easter egg: the version line opens the author's CV.
        version = tk.Label(window, text=f"Virtual Temperature Sensor · v{APP_VERSION}", font=self.font("regular", 14),
                           fg=FAINT, bg=BLUE)
        version.pack(anchor="w", pady=(self.u(22), 0))
        version.bind("<ButtonRelease-1>", lambda _event: (window.destroy(), self.open_cv()))

    # ---- shutdown -----------------------------------------------------------
    def on_close(self) -> None:
        controller = self.controller
        if controller.started_by_gui and controller.state in (STATE_RUNNING, STATE_STARTING):
            self.link.write(STOP_COMMAND)
            time.sleep(0.1)
        if self.intro is not None:
            self.intro.stop_event.set()
        self.link.close()
        self.close_recorder()
        self.destroy()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Virtual Temperature Sensor demo (firmware_validation).")
    parser.add_argument("--port", help="Serial port to use instead of automatic detection, for example COM5.")
    parser.add_argument("--simulate", action="store_true", help="Run a simulated motor instead of a board.")
    parser.add_argument("--windowed", action="store_true", help="Start in a window instead of full screen.")
    parser.add_argument("--no-intro", action="store_true", help="Skip the ST Bloom intro animation.")
    parser.add_argument("--no-record", action="store_true", help="Do not save the session CSV.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    enable_windows_dpi_awareness()
    register_brand_fonts()
    app = VirtualSensorDemoApp(
        simulate=args.simulate,
        port=args.port,
        fullscreen=not args.windowed,
        record=not args.no_record,
        intro=not args.no_intro,
    )
    app.mainloop()


if __name__ == "__main__":
    main()
