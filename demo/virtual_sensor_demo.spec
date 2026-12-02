# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build of the Virtual Temperature Sensor demo: one .exe, no console.
# Build with demo\build_exe.bat. Run demo\tools\build_resources.py first if
# demo\assets changed.
from pathlib import Path

DEMO = Path(SPECPATH)
REPOSITORY = DEMO.parent
APP_NAME = "ST_Virtual_Temperature_Sensor"

a = Analysis(
    [str(DEMO / "virtual_sensor_demo.py")],
    pathex=[str(DEMO), str(REPOSITORY / "validation" / "test"), str(REPOSITORY / "datalogging")],
    datas=[(str(DEMO / "resources"), "resources")],
    excludes=[
        "PyQt5", "PyQt6", "PySide2", "PySide6", "IPython", "jupyter", "notebook",
        "pandas", "scipy", "sphinx", "docutils", "openpyxl", "pytest", "yaml", "configargparse",
        "matplotlib.tests", "numpy.tests", "PIL.ImageQt", "PIL._avif", "PIL.AvifImagePlugin",
        "tzdata", "_ssl", "ssl", "_hashlib",
    ],
    noarchive=False,
)

# A one-file .exe unpacks every bundled file at each start: drop the ones the
# demo never uses (time zones, Tcl/Tk message catalogs, matplotlib toolbar
# icons, sample data and PostScript font metrics), and the splash image, which
# the bootloader shows by itself.
UNUSED_DATA = (
    "_tcl_data/tzdata/", "_tcl_data/msgs/", "_tk_data/msgs/", "_tk_data/images/",
    "matplotlib/mpl-data/sample_data/", "matplotlib/mpl-data/images/",
    "matplotlib/mpl-data/fonts/afm/", "matplotlib/mpl-data/fonts/pdfcorefonts/",
    "resources/splash.png",
)
a.datas = [entry for entry in a.datas if not entry[0].replace("\\", "/").startswith(UNUSED_DATA)]
pyz = PYZ(a.pure)
splash = Splash(
    str(DEMO / "resources" / "splash.png"),
    binaries=a.binaries,
    datas=a.datas,
    text_pos=None,
    always_on_top=True,
)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    splash,
    splash.binaries,
    name=APP_NAME,
    console=False,
    icon=str(DEMO / "resources" / "app.ico"),
    upx=False,
    runtime_tmpdir=None,
)
