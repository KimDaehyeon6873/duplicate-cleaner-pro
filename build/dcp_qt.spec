# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — Qt 프론트엔드 빌드.

빌드:
  pyinstaller --clean build/dcp_qt.spec

산출물:
  dist/DuplicateCleanerProQt(.app|/) — 단일 디렉터리 번들 (--onedir)

LGPL 컴플라이언스: PySide6/Qt 라이브러리는 동적 링크 dylib/dll/so로 번들. 사용자가
Qt 라이브러리를 자기 빌드로 교체할 수 있는 형태 (--onedir 모드 유지).
"""
from pathlib import Path

block_cipher = None

a = Analysis(
    ['../duplicate_cleaner_qt.py'],
    pathex=[str(Path('..').resolve())],
    binaries=[],
    datas=[
        ('../translations/*.qm', 'translations'),
    ],
    hiddenimports=[
        'qt.app',
        'qt.dialogs',
        'qt.models',
        'qt.workers',
        'qt.state',
        'qt.i18n',
        'dcp_core',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'sv_ttk', 'darkdetect'],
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
    name='DuplicateCleanerProQt',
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
    name='DuplicateCleanerProQt',
)

import sys
if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='DuplicateCleanerProQt.app',
        icon='../duplicate_cleaner.ico',
        bundle_identifier='dev.bookend.duplicatecleanerproqt',
        version='3.0.0',
        info_plist={
            'NSHighResolutionCapable': 'True',
            'CFBundleShortVersionString': '3.0.0',
            'NSDesktopFolderUsageDescription': 'Required to scan Desktop for duplicates.',
            'NSDocumentsFolderUsageDescription': 'Required to scan Documents for duplicates.',
            'NSDownloadsFolderUsageDescription': 'Required to scan Downloads for duplicates.',
            'NSRemovableVolumesUsageDescription': 'Required to scan removable drives.',
            'NSNetworkVolumesUsageDescription': 'Required to scan network volumes.',
        },
    )
