"""Shared application and plotting colors; no Tk state or hardware behavior."""

LIGHT = {
    "bg": "#eef3f7", "surface": "#ffffff", "field": "#ffffff",
    "text": "#142b3f", "muted": "#52677b", "border": "#c5d2dd",
    "accent": "#067c80", "accent_active": "#086368", "accent_text": "#ffffff", "disabled": "#9caab8",
    "selection": "#d2e8ed", "selection_text": "#142b3f",
    "plot_bg": "#ffffff", "unknown": "#eef2f5",
    "reachable": "#dcefe7", "limit": "#f6e8e9",
    "ring": "#9db3bd", "minor_ring": "#bdcdd3", "grid": "#cad5db",
    "guide": "#9eb4c5", "star": "#203d59", "satellite": "#7545a6",
    "commanded": "#067c80", "target": "#b77918", "unreachable": "#a83242",
    "forecast": "#087e99", "probe": "#176f91",
    "slew": "#b77918",
    "aircraft": "#b65335",
    "aircraft_below": "#637b94",
    "aircraft_exclusion": "#a72f63",
    "path_zenith": "#2563eb", "path_nearest": "#d96a13", "path_both": "#188153",
    "path_selected": "#8663b0", "path_other": "#c0acd7",
    "mount_base": "#f2f6f9", "mount_base_border": "#e0e8ee",
    "mount_grid": "#d5e0e8", "mount_axis": "#bac9d5",
    "mount_plate": "#dce6ed", "mount_metal": "#8da3b5", "mount_joint": "#526f83",
}

DARK = {
    "bg": "#0b1220", "surface": "#111c2e", "field": "#18263a",
    "text": "#e5edf7", "muted": "#9baec5", "border": "#304159",
    "accent": "#26b9ad", "accent_active": "#36cec1", "accent_text": "#062421", "disabled": "#58687a",
    "selection": "#245c74", "selection_text": "#f5f8fc",
    "plot_bg": "#0c1727", "unknown": "#182638",
    "reachable": "#143739", "limit": "#3b2438",
    "ring": "#59708a", "minor_ring": "#30475f", "grid": "#2b4059",
    "guide": "#546785", "star": "#e7eefc", "satellite": "#d0a5ff",
    "commanded": "#42d5c4", "target": "#ffc56b", "unreachable": "#ff8598",
    "forecast": "#67e8f9", "probe": "#86d4ff",
    "slew": "#ffc56b",
    "aircraft": "#ff9e83",
    "aircraft_below": "#8ea4bf",
    "aircraft_exclusion": "#ff80b5",
    "path_zenith": "#6aa9ff", "path_nearest": "#ffb65c", "path_both": "#59d68f",
    "path_selected": "#b69ade", "path_other": "#77628f",
    "mount_base": "#18283c", "mount_base_border": "#31475f",
    "mount_grid": "#2a4058", "mount_axis": "#536b83",
    "mount_plate": "#263f55", "mount_metal": "#8098af", "mount_joint": "#b2c6d7",
}


def get_palette(dark=True):
    return DARK if dark else LIGHT
