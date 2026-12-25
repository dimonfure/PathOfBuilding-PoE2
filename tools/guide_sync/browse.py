"""Native file picker used by the browse CLI subcommand."""

from __future__ import annotations

import sys

FILTER_SPEC = "*.html;*.htm;*.mhtml;*.txt;*.md"


def browse_file() -> str:
    if sys.platform.startswith("win"):
        chosen = _browse_win32()
        if chosen is not None:
            return chosen
    return _browse_tk()


def _browse_win32() -> str | None:
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return None
    try:
        ole32 = ctypes.windll.ole32
        ole32.CoInitialize(None)
    except Exception:
        pass

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", wintypes.LPVOID),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", wintypes.LPVOID),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    OFN_EXPLORER = 0x00080000
    OFN_FILEMUSTEXIST = 0x00001000
    OFN_PATHMUSTEXIST = 0x00000800
    OFN_HIDEREADONLY = 0x00000004
    buf = ctypes.create_unicode_buffer(32768)
    filt = f"Guide files\0{FILTER_SPEC}\0All files\0*.*\0\0"
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.lpstrFilter = filt
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = 32768
    ofn.lpstrTitle = "Select a guide file"
    ofn.Flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_HIDEREADONLY
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        ofn.hwndOwner = hwnd
        ctypes.windll.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002)  # topmost
    except Exception:
        hwnd = None
    try:
        ok = ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn))
    except Exception:
        ok = False
    finally:
        if hwnd:
            try:
                # HWND_NOTOPMOST: do not leave the PoB window above every other window.
                ctypes.windll.user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002)
            except Exception:
                pass
    if not ok:
        return ""
    return buf.value


def _browse_tk() -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:
        return ""
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    try:
        path = filedialog.askopenfilename(
            title="Select a guide file",
            filetypes=[
                ("Guide files", FILTER_SPEC.replace(";", " ")),
                ("All files", "*.*"),
            ],
        )
    finally:
        try:
            root.attributes("-topmost", False)
        except Exception:
            pass
        root.destroy()
    return path or ""
