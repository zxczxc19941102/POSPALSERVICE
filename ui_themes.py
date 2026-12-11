"""Dependency-free ttk palettes and persistent UI-only preferences."""
from __future__ import annotations

from dataclasses import dataclass
import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable


@dataclass(frozen=True)
class Palette:
    """Light surfaces preserve the existing semantic error/success text colors."""

    label: str
    background: str
    surface: str
    text: str
    muted: str
    accent: str
    hover: str
    tab: str
    border: str
    selection: str


PALETTES = {
    "blue": Palette("经典蓝", "#edf3fa", "#ffffff", "#172b46", "#52657b", "#1856a5", "#dce9fa", "#e0e9f5", "#94abc8", "#d7e7ff"),
    "green": Palette("清新绿", "#edf5f0", "#ffffff", "#163c30", "#506a5d", "#176748", "#d9eee2", "#deebe3", "#92b29f", "#cfeedd"),
    "purple": Palette("柔和紫", "#f3eff9", "#ffffff", "#332443", "#695b78", "#694099", "#e9def7", "#e8e0f1", "#ae9bc2", "#e7d7fa"),
    "contrast": Palette("清晰高对比", "#ffffff", "#ffffff", "#111111", "#404040", "#173d78", "#e1e8f2", "#eeeeee", "#555555", "#cbdcf5"),
    "gold": Palette("Gold", "#FFFFFF", "#FFFFFF", "#303133", "#909399", "#E6A23C", "#FDF8EF", "#FDF8EF", "#DCDFE6", "#FDF3E1"),
}
DEFAULT_THEME = "blue"

# The supplied palette is the single source of truth for the new skin.
GOLD_COLORS = {
    "primary-50": "#FDF3E1", "primary-100": "#FAE5BF", "primary-200": "#F4CE8C",
    "primary-300": "#EFBB5E", "primary-400": "#EAAE3F", "primary-500": "#E6A23C",
    "primary-600": "#C98930", "primary-700": "#96661F", "primary": "#E6A23C",
    "primary-hover": "#EDBE77", "primary-active": "#C98930", "primary-light-5": "#F3D5A3",
    "primary-light-7": "#F9EBCF", "primary-light-8": "#FBF2E0", "primary-light-9": "#FDF8EF",
    "text-primary": "#303133", "text-regular": "#606266", "text-secondary": "#909399",
    "text-placeholder": "#A8ABB2", "border": "#DCDFE6", "border-light": "#E4E7ED",
    "border-lighter": "#EBEEF5", "fill": "#F0F2F5", "fill-light": "#F5F7FA",
    "background": "#FFFFFF", "danger": "#F56C6C", "danger-background": "#FEF0F0",
    "danger-border": "#FBC4C4",
}


def _tint(color: str, amount: float) -> str:
    """Mix a small amount of theme color into white for quiet action surfaces."""
    channels = (round(255 + (int(color[i:i + 2], 16) - 255) * amount) for i in (1, 3, 5))
    return '#' + ''.join(f'{channel:02x}' for channel in channels)


def _gold_button_style(role: str = "default", *, compact: bool = False) -> dict:
    """Return exact gold-skin ttk button colors and state precedence."""
    c = GOLD_COLORS
    if role == "primary":
        normal = (c["primary"], c["background"], c["primary"])
        hover = (c["primary-hover"], c["background"], c["primary-hover"])
        pressed = (c["primary-active"], c["background"], c["primary-active"])
    elif role == "gold":
        normal = (c["primary-light-9"], c["primary"], c["primary-light-5"])
        hover = (c["primary"], c["background"], c["primary"])
        pressed = (c["primary-active"], c["background"], c["primary-active"])
    elif role == "danger":
        normal = (c["danger-background"], c["danger"], c["danger-border"])
        hover = pressed = (c["danger"], c["background"], c["danger"])
    elif role == "text":
        normal = (c["background"], c["text-regular"], c["background"])
        hover = (c["fill-light"], c["text-regular"], c["fill-light"])
        pressed = (c["fill"], c["text-regular"], c["fill"])
    else:
        normal = (c["background"], c["text-regular"], c["border"])
        hover = (c["primary-light-9"], c["primary"], c["primary-light-7"])
        pressed = (c["primary-light-8"], c["primary-active"], c["primary-light-7"])

    disabled = (c["fill"], c["text-placeholder"], c["border-light"])
    configure: dict[str, object] = {
        "padding": (9, 0) if compact else ((0, 0) if role == "icon" else (12, 0)),
        "background": normal[0], "foreground": normal[1], "bordercolor": normal[2],
        "lightcolor": normal[0], "darkcolor": normal[0], "focuscolor": normal[2],
        "borderwidth": 1, "focusthickness": 0, "relief": "flat" if role == "text" else "solid",
    }
    state_rows = {
        "background": [("disabled", disabled[0]), ("pressed", pressed[0]), ("active", hover[0])],
        "foreground": [("disabled", disabled[1]), ("pressed", pressed[1]), ("active", hover[1])],
        "bordercolor": [("disabled", disabled[2]), ("pressed", pressed[2]),
                        ("active", hover[2]), ("focus", c["primary"])],
        "lightcolor": [("disabled", disabled[0]), ("pressed", pressed[0]), ("active", hover[0])],
        "darkcolor": [("disabled", disabled[0]), ("pressed", pressed[0]), ("active", hover[0])],
        "focuscolor": [("disabled", disabled[1]), ("focus", c["primary"])],
    }
    if role == "icon":
        configure.update(width=3, padding=0)
    return {"configure": configure, "map": state_rows}


def _button_style(p: Palette, role: str = "default", *, compact: bool = False) -> dict:
    """Build shared semantic button states while preserving legacy non-gold palettes."""
    if p.accent == "#E6A23C" and p.background == "#FFFFFF":
        return _gold_button_style(role, compact=compact)
    if role == "primary":
        fill, hover, pressed = (_tint(p.accent, amount) for amount in (.08, .14, .20))
        foreground, border = p.accent, p.accent
    elif role == "danger":
        fill, hover, pressed = "#fff5f5", "#ffeaed", "#fbdce1"
        foreground, border = "#a32e3d", "#b7616b"
    else:
        fill, hover, pressed = "#ffffff", "#edf2f7", "#e1e8f0"
        foreground, border = "#283749", "#718092"

    backgrounds = [("disabled", "#edf0f3"), ("pressed", pressed), ("active", hover)]
    return {
        "configure": {
            "padding": (8, 2), "background": fill, "foreground": foreground,
            "bordercolor": border, "lightcolor": fill, "darkcolor": fill,
            "focuscolor": foreground, "borderwidth": 1, "focusthickness": 1,
            "relief": "solid",
        },
        "map": {
            "background": backgrounds,
            "foreground": [("disabled", "#5c6978")],
            "lightcolor": backgrounds, "darkcolor": backgrounds,
            "bordercolor": [("disabled", "#c2cbd4"), ("focus", p.accent), ("active", foreground)],
            "focuscolor": [("disabled", "#5c6978")],
            "relief": [("pressed", "!disabled", "sunken")],
        },
    }



class ThemeManager:
    """Change colors without recreating widgets, sessions, data or pending tasks."""

    def __init__(self, root: tk.Misc, load: Callable[[], dict], save: Callable[[dict], tuple], family: str,
                 update_config: Callable[[dict], tuple] | None = None) -> None:
        self.root, self.load, self.save, self.family = root, load, save, family
        self.update_config = update_config
        self.on_persist_error: Callable[[str], None] | None = None
        self._persist_queue: queue.Queue[tuple[int, str]] = queue.Queue()
        self._persist_lock = threading.Lock()
        self._persist_generation = 0
        self._persist_worker_running = False
        self._persist_idle = threading.Event()
        self._persist_idle.set()
        self._persist_errors: queue.Queue[str] = queue.Queue()
        self._error_poll_id = self.root.after(25, self._poll_persist_errors)
        self.root.bind("<Destroy>", self._on_destroy, add="+")
        self.style = ttk.Style(root)
        self.current = DEFAULT_THEME
        for key, palette in PALETTES.items():
            name = "pospal_" + key
            if name not in self.style.theme_names():
                self.style.theme_create(name, parent="clam", settings=self._settings(palette))
        self._button_images: list[tk.PhotoImage] = []
        self._install_gold_buttons()
        stored = load().get("ui_theme", DEFAULT_THEME)
        self.apply(stored if isinstance(stored, str) else DEFAULT_THEME)
        # Newly opened detail windows and classic Tk controls also inherit the palette.
        root.bind_all("<Map>", self._mapped, add="+")

    def _install_gold_buttons(self) -> None:
        """Use generated nine-slice artwork, preserving ttk bindings and hit testing."""
        if hasattr(self.root, "_gold_button_images"):
            self._button_images = self.root._gold_button_images
            return
        self.root._gold_button_images = self._button_images
        previous = self.style.theme_use()
        self.style.theme_use("pospal_gold")
        # Tk's scaling is pixels/point. 4/3 corresponds to 100% Windows scaling.
        scale = max(1.0, float(self.root.tk.call("tk", "scaling")) / (96 / 72))
        roles = {"TButton": "default", "Primary.TButton": "primary", "Gold.TButton": "gold",
                 "Danger.TButton": "danger", "Text.TButton": "text", "Icon.TButton": "icon",
                 "Compact.TButton": "default", "Compact.Primary.TButton": "primary",
                 "Compact.Danger.TButton": "danger"}
        for name, role in roles.items():
            compact = name.startswith("Compact.")
            spec = _gold_button_style(role, compact=compact)
            height = round((24 if compact else 32 if role == "icon" else 28) * scale)
            radius = round((16 if role == "icon" else 4) * scale)
            width = height if role == "icon" else max(radius * 2 + 3, 13)
            states = [(), ("disabled",), ("pressed",), ("active",), ("focus",)]
            images = []
            for state in states:
                colors = []
                for option in ("background", "bordercolor"):
                    value = spec["configure"][option]
                    for row in spec["map"].get(option, []):
                        if row[0] in state:
                            value = row[-1]
                            break
                    colors.append(str(value))
                image = self._rounded_image(width, height, radius, *colors, border=max(1, round(scale)))
                self._button_images.append(image)
                images.append(image)
            element = "Gold" + str(id(self)) + "_" + name.replace(".", "_") + ".background"
            self.style.element_create(
                element, "image", images[0], ("disabled", images[1]), ("pressed", images[2]),
                ("active", images[3]), ("focus", images[4]), border=radius, sticky="nswe",
            )
            self.style.layout(name, [(element, {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": "nswe"})]})]})])
            padding = 0 if role == "icon" else (round((9 if compact else 12) * scale), 0)
            self.style.configure(name, padding=padding, borderwidth=0, font=(self.family, -round((12 if compact else 13) * scale)))
        self.style.theme_use(previous)

    def _rounded_image(self, width: int, height: int, radius: int, fill: str, outline: str,
                       *, border: int = 1) -> tk.PhotoImage:
        """Generate crisp antialiased rounded surfaces locally, without bitmap assets."""
        def rgb(value: str) -> tuple[int, ...]:
            return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))

        def inside(x: float, y: float, inset: int) -> bool:
            r = max(0, radius - inset)
            if not (inset <= x < width - inset and inset <= y < height - inset):
                return False
            cx = min(max(x, inset + r), width - inset - r)
            cy = min(max(y, inset + r), height - inset - r)
            return (x - cx) ** 2 + (y - cy) ** 2 <= r ** 2

        background, stroke, surface = rgb("#FFFFFF"), rgb(outline), rgb(fill)
        pixels = bytearray()
        for y in range(height):
            for x in range(width):
                total = [0, 0, 0]
                for dy in (0.25, 0.75):
                    for dx in (0.25, 0.75):
                        color = surface if inside(x + dx, y + dy, border) else stroke if inside(x + dx, y + dy, 0) else background
                        for index in range(3):
                            total[index] += color[index]
                pixels.extend(round(channel / 4) for channel in total)
        data = f"P6\n{width} {height}\n255\n".encode("ascii") + pixels
        return tk.PhotoImage(master=self.root, data=data, format="PPM")

    @property
    def palette(self) -> Palette:
        return PALETTES[self.current]

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(p.label for p in PALETTES.values())

    def _settings(self, p: Palette) -> dict:
        font = (self.family, 10)
        bold = (self.family, 10, "bold")
        return {
            ".": {"configure": {"background": p.background, "foreground": p.text, "font": font,
                                  "bordercolor": p.border, "lightcolor": p.background, "darkcolor": p.border},
                  "map": {"foreground": [("disabled", "#77818d")]}},
            "TFrame": {"configure": {"background": p.background}},
            "TLabel": {"configure": {"background": p.background, "foreground": p.text}},
            "TLabelframe": {"configure": {"bordercolor": p.border, "relief": "solid", "borderwidth": 1}},
            "TLabelframe.Label": {"configure": {"foreground": p.text, "font": bold}},
            "TButton": _button_style(p),
            "Primary.TButton": _button_style(p, "primary"),
            "Danger.TButton": _button_style(p, "danger"),
            "Gold.TButton": _button_style(p, "gold"),
            "Text.TButton": _button_style(p, "text"),
            "Icon.TButton": _button_style(p, "icon"),
            "Compact.TButton": _button_style(p, compact=True),
            "Compact.Primary.TButton": _button_style(p, "primary", compact=True),
            "Compact.Danger.TButton": _button_style(p, "danger", compact=True),
            "TEntry": {"configure": {"fieldbackground": p.surface, "foreground": p.text, "padding": (4, 2)},
                       "map": {"fieldbackground": [("disabled", p.tab), ("readonly", p.surface)],
                               "foreground": [("disabled", "#77818d")]}},
            "TCombobox": {"configure": {"fieldbackground": p.surface, "background": p.tab, "foreground": p.text,
                                         "arrowcolor": p.text, "padding": 2},
                          "map": {"fieldbackground": [("disabled", p.tab), ("readonly", p.surface)],
                                  "foreground": [("disabled", "#77818d"), ("readonly", p.text)],
                                  "selectbackground": [("readonly", p.surface)], "selectforeground": [("readonly", p.text)]}},
            "TCheckbutton": {"configure": {"background": p.background, "foreground": p.text},
                             "map": {"background": [("active", p.hover)], "foreground": [("disabled", "#77818d")]}},
            "TRadiobutton": {"configure": {"background": p.background, "foreground": p.text},
                             "map": {"background": [("active", p.hover)], "foreground": [("disabled", "#77818d")]}},
            "Treeview": {"configure": {"background": p.surface, "fieldbackground": p.surface, "foreground": p.text,
                                        "rowheight": 24, "bordercolor": p.border},
                         "map": {"background": [("selected", p.selection)], "foreground": [("selected", p.text)]}},
            "Treeview.Heading": {"configure": {"background": p.tab, "foreground": p.text, "font": bold, "padding": (6, 7)},
                                 "map": {"background": [("active", p.hover)]}},
            "TNotebook": {"configure": {"background": p.background, "bordercolor": p.border, "tabmargins": (3, 5, 3, 0)}},
            "TNotebook.Tab": {"configure": {"padding": (14, 7), "font": bold, "background": p.tab,
                                             "foreground": p.text, "bordercolor": p.border, "focuscolor": p.accent},
                              "map": {"background": [("disabled", p.background), ("selected", p.accent), ("active", p.hover)],
                                      "foreground": [("disabled", "#77818d"), ("selected", "#ffffff")],
                                      "padding": [("selected", (14, 7))]}},
            "Module.TNotebook.Tab": {"configure": {"padding": (18, 9)},
                                     "map": {"padding": [("selected", (18, 9))]}},
            "ModuleTitle.TLabel": {"configure": {"font": bold, "foreground": p.accent}},
            "Horizontal.TProgressbar": {"configure": {"background": p.accent, "troughcolor": p.tab}},
        }

    def apply(self, key: str, *, persist: bool = False) -> str | None:
        """Apply a palette immediately and queue preference writes off the UI thread."""
        self.current = key if key in PALETTES else DEFAULT_THEME
        self.style.theme_use("pospal_" + self.current)
        p = self.palette
        self.root.option_add("*Listbox.background", p.surface)
        self.root.option_add("*Listbox.foreground", p.text)
        self.root.option_add("*Listbox.selectBackground", p.selection)
        self.root.option_add("*Listbox.selectForeground", p.text)
        self._classic_tree(self.root)
        if persist:
            self._queue_persist(self.current)
        return None

    def _queue_persist(self, key: str) -> None:
        """Serialize writes on a daemon worker and discard superseded skin choices."""
        with self._persist_lock:
            self._persist_generation += 1
            self._persist_idle.clear()
            self._persist_queue.put((self._persist_generation, key))
            if not self._persist_worker_running:
                self._persist_worker_running = True
                threading.Thread(target=self._persist_worker, name="skin-config-writer", daemon=True).start()

    def _persist_worker(self) -> None:
        """Write configuration away from Tk's event thread."""
        while True:
            with self._persist_lock:
                try:
                    generation, key = self._persist_queue.get_nowait()
                except queue.Empty:
                    self._persist_worker_running = False
                    self._persist_idle.set()
                    return
                is_latest = generation == self._persist_generation
            error_message = None
            if is_latest:
                try:
                    if self.update_config is not None:
                        _path, error = self.update_config({"ui_theme": key})
                    else:
                        data = dict(self.load())
                        data["ui_theme"] = key
                        _path, error = self.save(data)
                    if error:
                        error_message = "\u76ae\u80a4\u5df2\u5207\u6362\uff0c\u4f46\u504f\u597d\u4fdd\u5b58\u5931\u8d25\uff1b\u91cd\u542f\u540e\u53ef\u80fd\u6062\u590d\u9ed8\u8ba4\u76ae\u80a4"
                except (OSError, ValueError, TypeError):
                    error_message = "\u76ae\u80a4\u5df2\u5207\u6362\uff0c\u4f46\u504f\u597d\u4fdd\u5b58\u5931\u8d25\uff1b\u91cd\u542f\u540e\u53ef\u80fd\u6062\u590d\u9ed8\u8ba4\u76ae\u80a4"
                if error_message:
                    self._notify_persist_error(error_message)
            self._persist_queue.task_done()

    def _notify_persist_error(self, message: str) -> None:
        """Never call Tk from the writer, including Tk.after()."""
        self._persist_errors.put(message)

    def _poll_persist_errors(self) -> None:
        """Drain writer notifications on the main thread only."""
        while True:
            try:
                message = self._persist_errors.get_nowait()
            except queue.Empty:
                break
            if self.on_persist_error is not None:
                self.on_persist_error(message)
        self._error_poll_id = self.root.after(25, self._poll_persist_errors)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self.root and self._error_poll_id is not None:
            self.root.after_cancel(self._error_poll_id)
            self._error_poll_id = None

    def wait_for_persistence(self, timeout: float = 2.0) -> bool:
        """Wait for queued skin preference writes in deterministic tests."""
        return self._persist_idle.wait(timeout)

    def choose(self, label: str) -> str | None:
        key = next((key for key, p in PALETTES.items() if p.label == label), DEFAULT_THEME)
        return self.apply(key, persist=True)

    def _mapped(self, event: tk.Event) -> None:
        try:
            self._classic(event.widget)
        except (tk.TclError, AttributeError):
            pass  # Destroyed popups can leave a queued Map event.

    def _classic_tree(self, widget: tk.Misc) -> None:
        self._classic(widget)
        for child in widget.winfo_children():
            self._classic_tree(child)

    def _classic(self, widget: tk.Misc) -> None:
        p = self.palette
        if isinstance(widget, (tk.Tk, tk.Toplevel, tk.Canvas, tk.Label, tk.Frame)):
            widget.configure(background=p.background)
            neutral = {"SystemWindowText", "SystemButtonText", "black", "#000000"} | {value.text for value in PALETTES.values()}
            if isinstance(widget, tk.Label) and str(widget.cget("foreground")) in neutral:
                widget.configure(foreground=p.text)
        elif isinstance(widget, tk.Text):
            widget.configure(background=p.surface, foreground=p.text, insertbackground=p.text,
                             selectbackground=p.selection, selectforeground=p.text)
        elif isinstance(widget, tk.Menu):
            widget.configure(background=p.surface, foreground=p.text, activebackground=p.accent,
                             activeforeground="#ffffff", disabledforeground="#77818d")
