"""Colours for the Terminal look: six palettes, or whichever of them the desktop wears. They come from lotus-look, a
desktop theme that has the same six; without it nothing is missing, "desktop" then means the look's own colours.

ink: the background, a box on it, the next lighter one, a line. steps: four accents, the third is the main one."""
import json
import os
import re

HOME = os.path.expanduser("~")
DATA = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share"), "lotus-look")
STATE = os.path.join(DATA, "active/state.json")     # which one it wears, or wore last ...
WORN = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "lotus-look/before.json")   # ... while this exists
DESKTOP, CLASSIC = "desktop", "classic"
PALETTES = {
    "lotus": {
        "ink": ("#0a0c13", "#10131d", "#181c2a", "#2b3148"), "text": "#d3d7ea", "dim": "#7b83a0",
        "steps": ("#7aa0ff", "#a592f8", "#e67fd2", "#ffb6da"), "ok": "#86d9ae", "warn": "#e6c27f",
        "red": "#ff6b86", "cyan": "#74d3e0", "blue": "#7aa0ff", "magenta": "#e67fd2"},
    "koi": {
        "ink": ("#07101a", "#0b1723", "#122231", "#21384b"), "text": "#dbe6ea", "dim": "#6f8a9b",
        "steps": ("#4fb3c8", "#9fd3d6", "#ff7a45", "#fff0e2"), "ok": "#7fd0a6", "warn": "#ffc27a",
        "red": "#ff6b5e", "cyan": "#6fd0d8", "blue": "#62b2e4", "magenta": "#dc9bd0"},
    "phosphor": {
        "ink": ("#070d0a", "#0b1410", "#11201a", "#1f3a2e"), "text": "#cfe6d8", "dim": "#6a8b7a",
        "steps": ("#3fa98c", "#59cf8f", "#9be86f", "#e6ffc4"), "ok": "#7fe08a", "warn": "#d9d36a",
        "red": "#ec7a68", "cyan": "#5fd3b4", "blue": "#62b6cc", "magenta": "#c6a4dc"},
    "amber": {
        "ink": ("#0e0a07", "#16100b", "#221911", "#3f2e1d"), "text": "#eadcc6", "dim": "#967f63",
        "steps": ("#c0683a", "#ea8f3c", "#ffb84d", "#ffe9b8"), "ok": "#b8c46a", "warn": "#ffd070",
        "red": "#f2705a", "cyan": "#a6c2a4", "blue": "#8fabcc", "magenta": "#de92a6"},
    "ice": {
        "ink": ("#0a0f15", "#101720", "#18222e", "#2a3a4b"), "text": "#d9e4ee", "dim": "#7a8da1",
        "steps": ("#5d8fd6", "#6fb6ea", "#8fdcf2", "#f0fbff"), "ok": "#8fd6b8", "warn": "#dcc88f",
        "red": "#f0858f", "cyan": "#8fdcf2", "blue": "#6f9fe6", "magenta": "#b7a4ec"},
    "crimson": {
        "ink": ("#0f090c", "#181014", "#24181e", "#432a34"), "text": "#ecd9dc", "dim": "#94747e",
        "steps": ("#8a6bd8", "#d0486e", "#ff6a5c", "#ffd2ac"), "ok": "#8fcfa0", "warn": "#f0b87a",
        "red": "#ff6a5c", "cyan": "#7fc6ce", "blue": "#9188ea", "magenta": "#e4729f"},
}
CHOICES = {DESKTOP: "As the desktop", CLASSIC: "Classic", **{name: name.capitalize() for name in PALETTES}}    # menu order
OLD = {"fosfor": "phosphor", "buz": "ice", "kizil": "crimson"}     # their first names: settings and lotus-look may still say them


def now(name):
    """What a palette is called today."""
    return OLD.get(name, name) if isinstance(name, str) else name


def _json(path):
    try:
        with open(path) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _whole(p):
    """p, if it is a palette with all that we use."""
    def ok(v, like):
        return (isinstance(v, str) and re.fullmatch("#[0-9a-fA-F]{6}", v) if isinstance(like, str)
                else isinstance(v, list) and len(v) == len(like) and all(ok(a, b) for a, b in zip(v, like)))
    return p if isinstance(p, dict) and all(ok(p.get(k), v) for k, v in PALETTES["koi"].items()) else None


def stamp():
    """Another value whenever the desktop may have changed its palette; cheap enough for every frame."""
    out = []
    for path in (STATE, WORN):
        try:
            st = os.stat(path)
            out.append((st.st_mtime_ns, st.st_ino))
        except OSError:
            out.append(None)
    return tuple(out)


def find(choice):
    """The palette for a choice; None: the look's own colours."""
    choice = now(choice)
    if choice in PALETTES:
        return PALETTES[choice]
    if choice != DESKTOP or not os.path.exists(WORN):
        return None
    name = now(str(_json(STATE).get("name")))
    return PALETTES.get(name) or _whole(_json(os.path.join(DATA, "palettes.json")).get(name))     # one it has learned since
