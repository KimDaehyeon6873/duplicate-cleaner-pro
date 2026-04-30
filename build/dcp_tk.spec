# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — Tk 프론트엔드 빌드 (sv-ttk 통합 포함).

빌드:
  pyinstaller --clean build/dcp_tk.spec

산출물:
  dist/DuplicateCleanerPro(.app|/)

주의: macOS에서 Tk는 시스템 Tcl/Tk 8.6.13+ 필요. Python.org 공식 빌드 권장.
Homebrew Python의 Tcl/Tk는 코드사인되지 않은 바이너리 포함 가능 → 노타라이즈 실패.
"""
from pathlib import Path

block_cipher = None

a = Analysis(
    ['../duplicate_cleaner_pro.py'],
    pathex=[str(Path('..').resolve())],
    binaries=[],
    datas=[],
    hiddenimports=[
        'dcp_core',
        'sv_ttk',
        'darkdetect',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PySide6', 'PyQt5', 'PyQt6'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='DuplicateCleanerPro',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='../duplicate_cleaner.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='DuplicateCleanerPro',
)

import sys
if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='DuplicateCleanerPro.app',
        icon='../duplicate_cleaner.ico',
        bundle_identifier='dev.bookend.duplicatecleanerpro',
        version='2.3.0',
        info_plist={
            'NSHighResolutionCapable': 'True',
            'CFBundleShortVersionString': '2.3.0',
            'NSDesktopFolderUsageDescription': 'Required to scan Desktop for duplicates.',
            'NSDocumentsFolderUsageDescription': 'Required to scan Documents for duplicates.',
            'NSDownloadsFolderUsageDescription': 'Required to scan Downloads for duplicates.',
        },
    )
