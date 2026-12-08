"""Deterministic, user-selected two-panel video framing for local exports."""
from dataclasses import dataclass


MANUAL_FRAMINGS = ("Stacked speakers", "Screen over presenter")


@dataclass(frozen=True)
class Panel:
    """Pan across available crop travel and zoom relative to the widest view."""
    x: int = 50
    y: int = 50
    zoom: int = 100

    def __post_init__(self):
        if (type(self.x) is not int or type(self.y) is not int or type(self.zoom) is not int
                or not (0 <= self.x <= 100 and 0 <= self.y <= 100 and 100 <= self.zoom <= 300)):
            raise ValueError("Choose horizontal and vertical positions of 0–100 and zoom of 100–300%.")


def default_panels(layout):
    if layout == MANUAL_FRAMINGS[0]:
        return Panel(x=0, zoom=135), Panel(x=100, zoom=135)
    if layout == MANUAL_FRAMINGS[1]:
        return Panel(), Panel(x=100, y=100, zoom=170)
    raise ValueError("Choose a supported manual layout.")


def _panel_filter(width, height, panel, *, fit=False):
    # Account for non-square input pixels before scaling to a square-pixel output.
    sar = "if(gt(sar,0),sar,1)"
    w = "iw" if fit else f"min(iw,ih*{width}/{height}/({sar}))"
    h = "ih" if fit else f"min(ih,iw*({sar})*{height}/{width})"
    cropped = (
        f"crop=w='max(2,trunc(({w})*100/{panel.zoom}/2)*2)':"
        f"h='max(2,trunc(({h})*100/{panel.zoom}/2)*2)':"
        f"x='trunc((iw-out_w)*{panel.x}/200)*2':y='trunc((ih-out_h)*{panel.y}/200)*2'"
    )
    if not fit:
        return f"{cropped},scale={width}:{height},setsar=1,format=yuv420p"
    return (f"{cropped},scale={width}:{height}:force_original_aspect_ratio=decrease:"
            f"force_divisible_by=2:reset_sar=1,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p")


def manual_filter(layout, size, panels, fps):
    """Return a labeled complex graph ending in [composed], decoded only once."""
    if layout not in MANUAL_FRAMINGS:
        raise ValueError("Choose a supported manual layout.")
    if not isinstance(panels, (tuple, list)) or len(panels) != 2 or not all(isinstance(p, Panel) for p in panels):
        raise ValueError("Select two panels for this layout.")
    width, height = size
    if (type(width) is not int or type(height) is not int
            or min(width, height) < 8 or width % 2 or height % 2):
        raise ValueError("Manual layouts need even output dimensions.")
    screen_on_top = layout == MANUAL_FRAMINGS[1]
    top_height = 2 * round(height * (0.30 if screen_on_top else 0.25))
    return (
        f"[0:v:0]fps={fps},split=2[top_src][bottom_src];"
        f"[top_src]{_panel_filter(width, top_height, panels[0], fit=screen_on_top)}[top];"
        f"[bottom_src]{_panel_filter(width, height - top_height, panels[1])}[bottom];"
        "[top][bottom]vstack=inputs=2[composed];"
    )
