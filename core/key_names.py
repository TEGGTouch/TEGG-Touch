"""
TEGG Touch - core/key_names.py
Short names for showing keys (palette buttons, tags). Only the display changes: profiles
keep storing the engine's names ('right shift' …), so old configurations are untouched.
"""

_DISPLAY = {
    'right shift': 'R-Shift',
    'right ctrl': 'R-Ctrl',
    'right alt': 'R-Alt',
    'right windows': 'R-Win',
}


def display(name: str) -> str:
    return _DISPLAY.get(name, name)
