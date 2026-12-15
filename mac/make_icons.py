"""Build mac/build/icon.icns from the shared ClickK Voice icon (run on macOS: needs iconutil)."""
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "windows" / "app"))
import clickk_voice as core  # noqa: E402

iconset = HERE / "build" / "ClickKVoice.iconset"
shutil.rmtree(iconset, ignore_errors=True)
iconset.mkdir(parents=True)
for size in (16, 32, 128, 256, 512):
    for scale in (1, 2):
        px = size * scale
        name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
        core.make_icon_image("idle", px).save(iconset / name)
subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(HERE / "build" / "icon.icns")], check=True)
print("icon.icns ready")
