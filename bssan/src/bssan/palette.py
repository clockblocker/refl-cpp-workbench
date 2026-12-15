"""Shared editor-inspired colors for standalone BSSan HTML and SVG reports."""

from __future__ import annotations

PALETTE_TOKENS: dict[str, dict[str, str]] = {
    "tokyo-night": {
        "color-scheme": "dark",
        "sheet": "#1a1b26",
        "field": "#16161e",
        "ink": "#c0caf5",
        "soft": "#9aa5ce",
        "line": "#343749",
        "blue": "#7aa2f7",
        "green": "#9ece6a",
        "amber": "#ff9e64",
        "red": "#f7768e",
        "link": "#6675a2",
        "tint": "#25365a",
        "mint": "#233732",
        "peach": "#402f2c",
        "purple": "#bb9af7",
        "cyan": "#7dcfff",
    },
    "one-dark": {
        "color-scheme": "dark",
        "sheet": "#282c34",
        "field": "#21252b",
        "ink": "#d7dae0",
        "soft": "#abb2bf",
        "line": "#414753",
        "blue": "#61afef",
        "green": "#98c379",
        "amber": "#e5c07b",
        "red": "#ef7882",
        "link": "#727d8f",
        "tint": "#263d53",
        "mint": "#273e33",
        "peach": "#43382c",
        "purple": "#c678dd",
        "cyan": "#56b6c2",
    },
    "mocha": {
        "color-scheme": "dark",
        "sheet": "#1e1e2e",
        "field": "#181825",
        "ink": "#cdd6f4",
        "soft": "#a6adc8",
        "line": "#39394f",
        "blue": "#89b4fa",
        "green": "#a6e3a1",
        "amber": "#fab387",
        "red": "#f38ba8",
        "link": "#7f849c",
        "tint": "#2b3b59",
        "mint": "#253c37",
        "peach": "#463335",
        "purple": "#cba6f7",
        "cyan": "#89dceb",
    },
    "latte": {
        "color-scheme": "light",
        "sheet": "#eff1f5",
        "field": "#f9faff",
        "ink": "#4c4f69",
        "soft": "#5c5f77",
        "line": "#ccd0da",
        "blue": "#1e5bda",
        "green": "#267426",
        "amber": "#ab5106",
        "red": "#c62040",
        "link": "#858aa2",
        "tint": "#dce6fc",
        "mint": "#dbefdc",
        "peach": "#ffeadb",
        "purple": "#8839ef",
        "cyan": "#046c8c",
    },
}

# Keep the editor backgrounds and use a neutral baseline for blue–orange changes.
PALETTE_TOKENS["tokyo-night-cvd"] = {
    **PALETTE_TOKENS["tokyo-night"],
    "blue": "#b2b6bf", "green": "#54adff", "red": "#ffd166", "amber": "#ffffff",
    "tint": "#303441", "mint": "#1a3454", "peach": "#44331b",
}
PALETTE_TOKENS["latte-cvd"] = {
    **PALETTE_TOKENS["latte"],
    "blue": "#535966", "green": "#004eae", "red": "#a64b00", "amber": "#131521",
    "tint": "#e0e3e9", "mint": "#ddecff", "peach": "#ffead6",
}
PALETTE_TOKENS["high-contrast"] = {
    "color-scheme": "dark",
    "sheet": "#0b0b0e", "field": "#000000", "ink": "#ffffff", "soft": "#d2d2db",
    "line": "#44444d", "blue": "#bcbcc2", "green": "#a795ff", "red": "#ffdf42",
    "amber": "#ffffff", "link": "#84848e", "tint": "#353539",
    "mint": "#241b48", "peach": "#362a00", "purple": "#ffaded", "cyan": "#8ceaff",
}

_CSS_ROWS: tuple[tuple[str, ...], ...] = (
    ("sheet", "field", "ink", "soft"),
    ("line", "blue", "green", "amber"),
    ("red", "link", "tint", "mint"),
    ("peach", "purple", "cyan"),
)


def _build_palette_css() -> str:
    blocks: list[str] = []
    for name, toks in PALETTE_TOKENS.items():
        selector = (":root, " if name == "tokyo-night" else "") + f'[data-theme="{name}"]'
        lines = [f"{selector} {{", f"  color-scheme: {toks['color-scheme']};"]
        for row in _CSS_ROWS:
            decls = " ".join(f"--{k}: {toks[k]};" for k in row)
            lines.append(f"  {decls}")
        lines.append("}")
        blocks.append("\n".join(lines))
    return "\n".join(blocks) + "\n"


PALETTE_CSS = _build_palette_css()

THEME_SELECT = """\
<select id="theme" aria-label="Color theme" title="◐ Colorblind friendly (red–green)">
  <option value="tokyo-night">Tokyo Night</option>
  <option value="one-dark">One Dark</option>
  <option value="mocha">Catppuccin Mocha</option>
  <option value="latte">Latte (light)</option>
  <optgroup label="Colorblind friendly">
    <option value="tokyo-night-cvd" aria-label="Tokyo Night, colorblind friendly">◐ Tokyo Night</option>
    <option value="latte-cvd" aria-label="Latte, colorblind friendly, light">◐ Latte (light)</option>
    <option value="high-contrast" aria-label="High Contrast, colorblind friendly">◐ High Contrast</option>
  </optgroup>
</select>"""
