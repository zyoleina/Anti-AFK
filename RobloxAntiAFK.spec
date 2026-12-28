# -*- mode: python ; coding: utf-8 -*-
import fnmatch
import os

ICON_PATH = os.path.join(SPECPATH, 'assets', 'icon.ico')

EXCLUDES = [
    # Global / stdlib bloat & unused optional PIL plugins
    'numpy',
    'yaml',
    'psutil',
    'charset_normalizer',
    'defusedxml',
    'olefile',
    'unittest',
    'doctest',
    'pydoc',
    'tkinter',
    '_tkinter',
    'PIL.ImageTk',
    'PIL.AvifImagePlugin',
    'PIL.WebPImagePlugin',
    'PIL.ImageCms',
    'PIL.FpxImagePlugin',
    'PIL.MicImagePlugin',
    'PIL.SpiderImagePlugin',
    # Unused PySide6 modules (keep QtCore, QtGui, QtWidgets, QtSvg, QtXml for UI + qframelesswindow)
    'PySide6.QtNetwork',
    'PySide6.QtQml',
    'PySide6.QtQuick',
    'PySide6.QtQuickWidgets',
    'PySide6.QtOpenGL',
    'PySide6.QtOpenGLWidgets',
    'PySide6.QtPdf',
    'PySide6.QtPdfWidgets',
    'PySide6.QtSql',
    'PySide6.QtTest',
    'PySide6.QtMultimedia',
    'PySide6.QtDBus',
    'PySide6.QtVirtualKeyboard',
]

_DROP_BINARY_PATTERNS = (
    'pyside6/opengl32sw.dll',
    'pyside6/qt6quick*.dll',
    'pyside6/qt6qml*.dll',
    'pyside6/qt6pdf*.dll',
    'pyside6/qt6opengl*.dll',
    'pyside6/qt6network.dll',
    'pyside6/qtnetwork.pyd',
    'pyside6/qt6virtualkeyboard.dll',
    'pyside6/plugins/platforminputcontexts/*',
    'pyside6/plugins/platforms/qdirect2d.dll',
    'pyside6/plugins/platforms/qminimal.dll',
    'pyside6/plugins/platforms/qoffscreen.dll',
    'pyside6/plugins/tls/*',
    'pyside6/plugins/networkinformation/*',
    'pyside6/plugins/generic/*',
    'pil/_avif*.pyd',
    'pil/_webp*.pyd',
    'pil/_imagingft*.pyd',
    'pil/_imagingcms*.pyd',
    'pil/_imagingtk*.pyd',
    'numpy/*',
    'numpy.libs/*',
)

_KEEP_IMAGEFORMAT_PLUGINS = frozenset({
    'pyside6/plugins/imageformats/qico.dll',
    'pyside6/plugins/imageformats/qsvg.dll',
})


def _keep_binary(entry) -> bool:
    norm = entry[0].replace('\\', '/').lower()
    if norm.startswith('pyside6/plugins/imageformats/'):
        return norm in _KEEP_IMAGEFORMAT_PLUGINS
    for pat in _DROP_BINARY_PATTERNS:
        if fnmatch.fnmatch(norm, pat):
            return False
    return True


def _keep_data(entry) -> bool:
    norm = entry[0].replace('\\', '/').lower()
    if norm.startswith('pyside6/translations/') and norm.endswith('.qm'):
        return False
    if norm.startswith('numpy') or '/numpy-' in norm:
        return False
    return True


a = Analysis(
    [os.path.join(SPECPATH, 'main.py')],
    pathex=[SPECPATH],
    binaries=[],
    datas=[(ICON_PATH, 'assets')],
    hiddenimports=['pystray._win32'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)

a.binaries = [b for b in a.binaries if _keep_binary(b)]
a.datas = [d for d in a.datas if _keep_data(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='RobloxAntiAFK',
    icon=ICON_PATH,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
