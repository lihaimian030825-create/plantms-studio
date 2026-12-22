# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

a = Analysis(
    ['app\\plantms_desktop_entry.py'],
    pathex=['app'],
    binaries=[],
    datas=[],
    hiddenimports=collect_submodules('plantms_agent'),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
# Qt on Windows imports the system ICU API (unversioned symbols). A Poppler
# directory on PATH may supply an incompatible, version-suffixed icuuc.dll;
# collecting it shadows Windows' own library and prevents QtCore from loading.
# Neither DLL is an application dependency: only QtCore imports icuuc.dll.
a.binaries = [entry for entry in a.binaries
              if entry[0].lower() not in {'icuuc.dll', 'icudt78.dll'}]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='PlantMS-Studio',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app\\assets\\plantms-agent.ico'],
    contents_directory='_internal',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='PlantMS-Studio',
)
