"""Safe Roblox FPS capper via GlobalBasicSettings_13.xml (zero Fast Flags)."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import tempfile
from typing import Optional
import xml.etree.ElementTree as ET

MIN_FPS_CAP = 1
MAX_FPS_CAP = 1000


@dataclass(frozen=True)
class FpsCapResult:
    """Outcome of reading, updating, or restoring GlobalBasicSettings_13.xml."""

    ok: bool
    fps: Optional[int]
    backup_created: bool = False
    message: str = ""


def get_roblox_settings_xml_path() -> Path:
    """Return %LOCALAPPDATA%\\Roblox\\GlobalBasicSettings_13.xml."""
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app_data) / "Roblox" / "GlobalBasicSettings_13.xml"


def get_backup_xml_path(xml_path: Optional[Path] = None) -> Path:
    target = Path(xml_path) if xml_path is not None else get_roblox_settings_xml_path()
    return target.with_name(target.name + ".bak")


def has_backup(xml_path: Optional[Path] = None) -> bool:
    return get_backup_xml_path(xml_path).is_file()


MAX_XML_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB safety limit


def _atomic_copy_file(src: Path, dst: Path) -> None:
    """Atomically copy src to dst via temp file + fsync + os.replace."""
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{dst.name}.",
            suffix=".tmp",
            dir=str(dst.parent),
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "wb") as out_f, src.open("rb") as in_f:
            shutil.copyfileobj(in_f, out_f)
            out_f.flush()
            try:
                os.fsync(out_f.fileno())
            except OSError:
                pass
        os.replace(tmp_path, dst)
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def read_framerate_cap(xml_path: Optional[Path] = None) -> Optional[int]:
    """Read current <int name='FramerateCap'> from GlobalBasicSettings_13.xml."""
    target = Path(xml_path) if xml_path is not None else get_roblox_settings_xml_path()
    if not target.is_file():
        return None
    try:
        if target.stat().st_size > MAX_XML_SIZE_BYTES:
            return None
        tree = ET.parse(target)
        root = tree.getroot()
        node = root.find(".//int[@name='FramerateCap']")
        if node is not None and node.text is not None:
            return int(node.text.strip())
    except Exception:
        return None
    return None


def _atomic_write_tree(tree: ET.ElementTree, target: Path) -> None:
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=str(target.parent),
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "wb") as handle:
            tree.write(handle, encoding="utf-8", xml_declaration=False)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def set_framerate_cap(fps: int, xml_path: Optional[Path] = None) -> FpsCapResult:
    """Safely update <int name='FramerateCap'> in GlobalBasicSettings_13.xml with auto-backup."""
    if isinstance(fps, bool) or not isinstance(fps, int) or not (MIN_FPS_CAP <= fps <= MAX_FPS_CAP):
        return FpsCapResult(
            False, None, False, f"FPS cap must be an integer between {MIN_FPS_CAP} and {MAX_FPS_CAP}."
        )

    target = Path(xml_path) if xml_path is not None else get_roblox_settings_xml_path()
    if not target.is_file():
        return FpsCapResult(
            False,
            None,
            False,
            f"Roblox settings file not found: {target}",
        )

    backup_path = get_backup_xml_path(target)
    backup_created = False
    try:
        file_size = target.stat().st_size
        if file_size > MAX_XML_SIZE_BYTES:
            return FpsCapResult(
                False,
                None,
                False,
                f"Roblox settings XML exceeds 5 MB safety cap ({file_size} bytes).",
            )

        # Parse & validate XML BEFORE creating .bak so corrupt XML is never backed up
        tree = ET.parse(target)
        root = tree.getroot()
        node = root.find(".//int[@name='FramerateCap']")
        if node is not None:
            node.text = str(fps)
        else:
            props = root.find(".//Item[@class='UserGameSettings']/Properties")
            if props is None:
                props = root.find(".//Properties")
            if props is None:
                return FpsCapResult(
                    False,
                    None,
                    False,
                    "Could not find UserGameSettings <Properties> section in XML.",
                )
            new_node = ET.SubElement(props, "int", {"name": "FramerateCap"})
            new_node.text = str(fps)

        if not backup_path.exists():
            _atomic_copy_file(target, backup_path)
            backup_created = True

        _atomic_write_tree(tree, target)
        note = " (backup created)" if backup_created else ""
        return FpsCapResult(
            True,
            fps,
            backup_created,
            f"FramerateCap set to {fps} FPS{note}. Restart Roblox to apply.",
        )
    except Exception as exc:
        return FpsCapResult(False, None, backup_created, f"Failed to update XML: {exc}")


def restore_original_settings(xml_path: Optional[Path] = None) -> FpsCapResult:
    """Restore GlobalBasicSettings_13.xml from GlobalBasicSettings_13.xml.bak."""
    target = Path(xml_path) if xml_path is not None else get_roblox_settings_xml_path()
    backup_path = get_backup_xml_path(target)
    if not backup_path.is_file():
        return FpsCapResult(False, None, False, "No backup file (.bak) found to restore.")

    tmp_path: Optional[Path] = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".restore",
            dir=str(target.parent),
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        shutil.copy2(backup_path, tmp_path)
        os.replace(tmp_path, target)
        restored_fps = read_framerate_cap(target)
        return FpsCapResult(
            True,
            restored_fps,
            False,
            f"Restored original GlobalBasicSettings_13.xml (FramerateCap={restored_fps}).",
        )
    except Exception as exc:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return FpsCapResult(False, None, False, f"Failed to restore XML backup: {exc}")
