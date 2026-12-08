"""Install a per-user Linux desktop menu entry; no root required."""
import os
from pathlib import Path

root = Path(__file__).resolve().parent
applications = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "applications"
applications.mkdir(parents=True, exist_ok=True)
launcher = applications / "tyr-desktop.desktop"
exec_path = str(root / "run.sh").replace("\\", "\\\\").replace('"', '\\"').replace('`', '\\`').replace('$', '\\$').replace('%', '%%')
launcher.write_text("\n".join([
    "[Desktop Entry]", "Type=Application", "Name=Tyr — Личный порядок",
    "Comment=Организация документов с локальным машинным обучением",
    f'Exec="{exec_path}"', f"Icon={root / 'icon.svg'}", "Terminal=false",
    "Categories=Utility;FileTools;", "StartupNotify=true", "",
]), encoding="utf-8")
launcher.chmod(0o755)
print(launcher)
