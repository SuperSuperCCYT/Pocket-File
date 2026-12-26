#!/usr/bin/env python3
"""
Pocket File Explorer — single-file, cross-platform Python file browser.

Works with Python 3.9+ on Windows, macOS, and Linux. On Android/iOS it can
run only in Python environments that expose the device's files to Python.
Some connected phones (especially MTP devices) are not mounted as normal
folders and therefore may not appear.

Keyboard: Up/Down to select, Left/Right to switch pages, Enter to open, Backspace/Esc to go back, Q to quit.
Optional touch support depends on the terminal app; numbered menus are provided
when raw keyboard input is unavailable.
"""

from __future__ import annotations

import os

os.system("cls" if os.name == "nt" else "clear")
print("Loading...")

import sys
import shutil
import subprocess
import zipfile
import mimetypes
import json
import platform
import time
import threading
from pathlib import Path
from typing import Optional

APP_NAME = "Pocket File Explorer"
TEXT_EXTENSIONS = {
    ".txt", ".md", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl",
    ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".py",
    ".js", ".ts", ".html", ".htm", ".css", ".java", ".c", ".h", ".cpp",
    ".cs", ".go", ".rs", ".sh", ".bat", ".ps1", ".sql", ".properties",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".svg"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".mpeg", ".mpg"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
ARCHIVE_EXTENSIONS = {".zip"}


def clear_screen():
    """Clear the terminal without spawning a slow external clear command."""
    if sys.stdout.isatty():
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()
    else:
        os.system("cls" if os.name == "nt" else "clear")


def get_key(timeout=0.25):
    """Read one key without third-party packages; restore terminal mode reliably."""
    try:
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + timeout
            while not msvcrt.kbhit():
                if time.monotonic() >= deadline:
                    return ""
                time.sleep(0.01)
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                ch2 = msvcrt.getwch()
                return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT", "I": "PAGEUP", "Q": "PAGEDOWN"}.get(ch2, "")
            return {"\r": "ENTER", "\x1b": "ESC", "\x08": "BACK"}.get(ch, ch)

        import termios
        import tty
        import select
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ready, _, _ = select.select([sys.stdin], [], [], timeout)
            if not ready:
                return ""
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                seq = ""
                for _ in range(4):
                    ready, _, _ = select.select([sys.stdin], [], [], 0.025)
                    if ready:
                        seq += sys.stdin.read(1)
                    else:
                        break
                return {"[A": "UP", "[B": "DOWN", "[C": "RIGHT", "[D": "LEFT", "[5~": "PAGEUP", "[6~": "PAGEDOWN"}.get(seq, "ESC")
            return {"\r": "ENTER", "\n": "ENTER", "\x7f": "BACK", "\x08": "BACK"}.get(ch, ch)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
    except Exception:
        return None


def can_use_raw_keys():
    return sys.stdin.isatty()


def classify_device(name="", device_class="", instance_id="", mount_path=None):
    """Choose a simple icon from the device name/class. Unknown devices use ?."""
    text = f"{name} {device_class} {instance_id}".lower()
    if mount_path is not None or any(x in text for x in ("disk", "storage", "volume", "mass storage")):
        return "💾"
    if any(x in text for x in ("phone", "android", "iphone", "mobile", "mtp", "portable")):
        return "📱"
    if any(x in text for x in ("camera", "webcam", "imaging")):
        return "📷"
    if any(x in text for x in ("keyboard", "mouse", "hid")):
        return "⌨️"
    if any(x in text for x in ("headphone", "headset", "speaker", "audio", "sound")):
        return "🎧"
    if any(x in text for x in ("printer", "print")):
        return "🖨️"
    if any(x in text for x in ("network", "ethernet", "wi-fi", "wireless", "bluetooth")):
        return "🌐"
    if any(x in text for x in ("monitor", "display", "screen")):
        return "🖥️"
    if any(x in text for x in ("controller", "gamepad", "joystick")):
        return "🎮"
    if any(x in text for x in ("usb", "hub")):
        return "🔌"
    return "❔"


def _run_command(args, timeout=8):
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout,
            errors="replace"
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except Exception:
        return ""


def list_devices():
    """Return the fullest hardware and storage inventory exposed by the OS.

    Hardware entries are informational; only entries with a mounted path can
    be opened as folders. Discovery is best-effort because each OS exposes a
    different set of buses and device classes to ordinary applications.
    """
    devices = []
    seen = set()

    def add(name, kind="", instance="", path=None, source="device"):
        name = str(name or "Unknown device").strip() or "Unknown device"
        instance = str(instance or "").strip()
        # Prefer the OS instance/path identifier. Names alone are not unique:
        # two identical keyboards or USB hubs must both remain in the list.
        if instance:
            key = ("instance", instance.casefold())
        elif path is not None:
            key = ("path", str(path).casefold())
        else:
            key = ("name-kind", name.casefold(), str(kind).casefold())
        if key in seen:
            return
        seen.add(key)
        try:
            browse_path = Path(path) if path else None
        except (TypeError, ValueError, OSError):
            browse_path = None
        devices.append({
            "name": name,
            "icon": classify_device(name, kind, instance, browse_path),
            "path": browse_path,
            "kind": str(kind or "Unknown"),
            "instance": instance,
            "source": source,
        })

    system = platform.system()

    if system == "Windows":
        # All mounted logical volumes: internal, removable, optical, network.
        volumes = _run_command([
            "powershell", "-NoProfile", "-Command",
            "Get-CimInstance Win32_LogicalDisk | "
            "Select-Object DeviceID,DriveType,VolumeName | ConvertTo-Json -Compress"
        ], timeout=15)
        if volumes:
            try:
                rows = json.loads(volumes)
                if isinstance(rows, dict):
                    rows = [rows]
                drive_types = {
                    1: "No root directory", 2: "Removable drive",
                    3: "Internal drive", 4: "Network drive",
                    5: "Optical drive", 6: "RAM disk"
                }
                for row in rows:
                    drive = str(row.get("DeviceID") or "").strip()
                    if not drive:
                        continue
                    root = Path(drive + "\\")
                    if root.exists():
                        label = str(row.get("VolumeName") or "").strip()
                        kind = drive_types.get(int(row.get("DriveType") or 0), "Storage volume")
                        name = f"{drive} {label} ({kind})" if label else f"{drive} {kind}"
                        add(name, kind, f"volume:{drive}", root, "mounted storage")
            except Exception:
                pass

        # Primary Windows inventory: every currently-present Plug-and-Play
        # device, regardless of whether it is USB, Bluetooth, PCI, HID, audio,
        # camera, display, printer, phone, etc. Do not limit by menu capacity.
        ps = (
            "$ErrorActionPreference='SilentlyContinue'; "
            "$rows = Get-PnpDevice -PresentOnly | Where-Object { "
            "$_.InstanceId -notmatch '^(ROOT|SWD|SOFTWARE)\\' "
            "}; $rows | Select-Object FriendlyName,Class,InstanceId,Status | "
            "ConvertTo-Json -Compress"
        )
        output = _run_command(["powershell", "-NoProfile", "-Command", ps], timeout=30)
        if output:
            try:
                rows = json.loads(output)
                if isinstance(rows, dict):
                    rows = [rows]
                for row in rows:
                    instance = str(row.get("InstanceId") or "")
                    name = str(row.get("FriendlyName") or row.get("Name") or "Unknown device")
                    cls = str(row.get("Class") or "PnP device")
                    status = str(row.get("Status") or "")
                    add(name, cls + (f" — {status}" if status else ""), instance,
                        source="Windows present-device inventory")
            except Exception:
                pass

        # Additional Windows entity inventory catches devices exposed by WMI
        # but omitted by a particular Get-PnpDevice provider. Instance IDs
        # de-duplicate overlap with the primary inventory.
        wmi = (
            "Get-CimInstance Win32_PnPEntity | "
            "Select-Object Name,PNPClass,PNPDeviceID | ConvertTo-Json -Compress"
        )
        output = _run_command(["powershell", "-NoProfile", "-Command", wmi], timeout=30)
        if output:
            try:
                rows = json.loads(output)
                if isinstance(rows, dict):
                    rows = [rows]
                for row in rows:
                    instance = str(row.get("PNPDeviceID") or "")
                    name = str(row.get("Name") or "Unknown device")
                    cls = str(row.get("PNPClass") or "PnP device")
                    if instance and instance.upper().startswith(("ROOT\\", "SWD\\", "SOFTWARE\\")):
                        continue
                    add(name, cls, instance, source="Windows device-enumeration inventory")
            except Exception:
                pass

    elif system == "Darwin":
        # Query each profiler category separately. This avoids one unsupported
        # category preventing the other hardware inventories from being read.
        inventory_types = {
            "SPUSBDataType": "USB device",
            "SPThunderboltDataType": "Thunderbolt device",
            "SPBluetoothDataType": "Bluetooth device",
            "SPFireWireDataType": "FireWire device",
            "SPDisplaysDataType": "Display / monitor",
            "SPAudioDataType": "Audio device",
            "SPCameraDataType": "Camera",
            "SPPrintersDataType": "Printer",
            "SPNetworkDataType": "Network device",
            "SPPCIDataType": "PCI device",
            "SPCardReaderDataType": "Card reader",
        }
        for section_name, kind in inventory_types.items():
            output = _run_command(["system_profiler", section_name, "-json"], timeout=25)
            if not output:
                continue
            try:
                data = json.loads(output)
                def walk_hardware(items, parent=""):
                    for item in items or []:
                        name = str(item.get("_name") or item.get("name") or f"Unknown {kind}")
                        # Build a stable hierarchical identifier so repeated
                        # device names at different ports are not collapsed.
                        location = str(item.get("_items") is not None and item.get("_parent") or "")
                        instance = f"{section_name}/{parent}/{name}/{location}"
                        add(name, kind, instance, source=f"macOS {section_name} inventory")
                        walk_hardware(item.get("_items", []), f"{parent}/{name}")
                for section in data.get(section_name, []):
                    walk_hardware([section])
            except Exception:
                pass

        # System volume and every mounted volume.
        root = Path("/")
        if root.exists():
            add("Macintosh / system volume", "Internal storage", "volume:/", root, "mounted storage")
        volumes = Path("/Volumes")
        if volumes.is_dir():
            try:
                for root in volumes.iterdir():
                    if root.is_dir():
                        add(root.name, "Mounted volume", f"volume:{root}", root, "mounted storage")
            except OSError:
                pass

    else:  # Linux and Linux-based Python environments
        # Include mounted and unmounted disks/partitions; preserve every mount
        # point when the OS reports more than one for a device.
        output = _run_command([
            "lsblk", "-J", "-o", "NAME,MODEL,VENDOR,TRAN,TYPE,RM,MOUNTPOINTS"
        ], timeout=15)
        if output:
            try:
                data = json.loads(output)
                def walk_blocks(items):
                    for item in items or []:
                        vendor_model = " ".join(str(item.get(k) or "") for k in ("VENDOR", "MODEL")).strip()
                        name = str(item.get("NAME") or "Block device")
                        display = vendor_model or name
                        mounts = [m for m in (item.get("MOUNTPOINTS") or []) if m]
                        transport = str(item.get("TRAN") or "").lower()
                        removable = str(item.get("RM", "0")).lower() in ("1", "true", "yes")
                        if item.get("TYPE") in ("disk", "part", "rom"):
                            kind = f"{transport or ('removable' if removable else 'internal')} {item.get('TYPE')}"
                            if mounts:
                                for mount in mounts:
                                    add(display, kind, f"block:{name}:{mount}", mount, "block device / mounted storage")
                            else:
                                add(display, kind, f"block:{name}", source="block device")
                        walk_blocks(item.get("children", []))
                walk_blocks(data.get("blockdevices", []))
            except Exception:
                pass

        # Enumerate common hardware buses. Missing commands simply fall back
        # to sysfs; no external Python packages are required.
        for command, kind in (
            (["lsusb"], "USB device"),
            (["lspci", "-mm"], "PCI device"),
            (["bluetoothctl", "devices"], "Bluetooth device"),
        ):
            output = _run_command(command, timeout=12)
            for line in output.splitlines():
                line = line.strip()
                if line:
                    add(line, kind, f"{kind}:{line}", source=f"{kind} inventory")

        class_sources = {
            "input": "Input device (keyboard / mouse / controller)",
            "sound": "Audio device / headset",
            "video4linux": "Camera / video device",
            "drm": "Display / monitor / graphics device",
            "bluetooth": "Bluetooth device",
            "net": "Network device",
            "tty": "Serial / connected device",
            "backlight": "Display backlight",
            "graphics": "Graphics device",
            "hidraw": "HID peripheral",
            "usb": "USB peripheral",
        }
        for class_name, kind in class_sources.items():
            class_root = Path("/sys/class") / class_name
            if not class_root.is_dir():
                continue
            try:
                for item in class_root.iterdir():
                    try:
                        real = item.resolve()
                    except OSError:
                        real = item
                    name = item.name
                    for candidate in (real / "name", real / "device" / "name"):
                        try:
                            value = candidate.read_text(errors="replace").strip()
                        except OSError:
                            value = ""
                        if value:
                            name = value
                            break
                    add(name, kind, f"sysclass:{class_name}:{real}", source=f"Linux {class_name} inventory")
            except OSError:
                pass

        # Generic bus inventory catches devices not represented in /sys/class.
        for bus_name in ("usb", "thunderbolt", "hid", "pci", "bluetooth", "serio", "i2c", "spi"):
            bus_root = Path("/sys/bus") / bus_name / "devices"
            if not bus_root.is_dir():
                continue
            try:
                for item in bus_root.iterdir():
                    values = []
                    for attr in ("manufacturer", "vendor", "product", "name"):
                        candidate = item / attr
                        try:
                            value = candidate.read_text(errors="replace").strip()
                        except OSError:
                            value = ""
                        if value and value not in values:
                            values.append(value)
                    name = " ".join(values) or item.name
                    add(name, f"{bus_name.upper()} device", f"sysbus:{bus_name}:{item.resolve()}",
                        source=f"Linux {bus_name} inventory")
            except OSError:
                pass

    return devices

def human_size(size):
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"



def file_icon(path: Path):
    if path.is_dir():
        return "📁"
    ext = path.suffix.lower()
    if ext in TEXT_EXTENSIONS:
        return "📄"
    if ext in IMAGE_EXTENSIONS:
        return "🖼️"
    if ext in VIDEO_EXTENSIONS:
        return "🎬"
    if ext in AUDIO_EXTENSIONS:
        return "🎵"
    if ext == ".pdf":
        return "📕"
    if ext in ARCHIVE_EXTENSIONS or ext in {".7z", ".rar", ".tar", ".gz"}:
        return "🗜️"
    if ext in {".exe", ".msi", ".app", ".apk", ".deb", ".rpm"}:
        return "⚙️"
    if ext in {".doc", ".docx", ".odt"}:
        return "📝"
    if ext in {".xls", ".xlsx", ".ods"}:
        return "📊"
    if ext in {".ppt", ".pptx", ".odp"}:
        return "📽️"
    return "❔"


def safe_name(name):
    name = name.strip()
    if not name or name in {".", ".."} or any(ch in name for ch in ("/", "\\", "\0")):
        raise ValueError("Please enter a valid name without folder separators.")
    return name


def create_folder_here(folder: Path):
    name = safe_name(input("New folder name: "))
    target = folder / name
    target.mkdir()
    print(f"Created folder: {name}")
    input("Press Enter...")


def create_file_here(folder: Path):
    name = safe_name(input("New file name (include extension): "))
    target = folder / name
    if target.exists():
        print("A file or folder with that name already exists.")
        input("Press Enter...")
        return
    print("Write the file contents. Enter a single . on a line to finish.")
    print("Warning: writing a file may affect how another app uses it.")
    if input("Continue? (y/N): ").strip().lower() != "y":
        return
    lines = []
    while True:
        line = input()
        if line == ".":
            break
        lines.append(line)
    target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(f"Created file: {name}")
    input("Press Enter...")


def import_from_pc_here(destination: Path):
    print("Import from this computer into the currently browsed device/folder.")
    source_text = input("Full path of the file or folder on this PC: ").strip().strip('"')
    source = Path(source_text).expanduser()
    if not source.exists():
        print("That source path does not exist.")
        input("Press Enter...")
        return
    target = destination / source.name
    if target.exists():
        print("A file or folder with that name already exists here.")
        input("Press Enter...")
        return
    print(f"Importing {source} to {target}")
    print("Warning: importing may change how the destination device or its apps behave.")
    if input("Continue? (y/N): ").strip().lower() != "y":
        return
    try:
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
        print("Import complete.")
    except Exception as exc:
        print(f"Import failed: {exc}")
    input("Press Enter...")


def download_to_pc(source: Path):
    destination_text = input("Folder on this PC to save into (full path): ").strip().strip('"')
    destination = Path(destination_text).expanduser()
    if not destination.is_dir():
        print("That destination folder does not exist.")
        input("Press Enter...")
        return
    target = destination / source.name
    if target.exists():
        print("A file or folder with that name already exists at the destination.")
        input("Press Enter...")
        return
    try:
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
        print(f"Downloaded to: {target}")
    except Exception as exc:
        print(f"Download failed: {exc}")
    input("Press Enter...")


def rename_item(path: Path):
    print(f"Current name: {path.name}")
    new_name = safe_name(input("New name: "))
    target = path.with_name(new_name)
    if target.exists():
        print("That name is already in use.")
        input("Press Enter...")
        return path
    print("WARNING: Renaming can break shortcuts, links, apps, or files that expect the old name.")
    if input("Rename anyway? (y/N): ").strip().lower() != "y":
        return path
    try:
        path.rename(target)
        print("Renamed successfully.")
        input("Press Enter...")
        return target
    except Exception as exc:
        print(f"Rename failed: {exc}")
        input("Press Enter...")
        return path

def entries_for(folder: Path):
    try:
        items = list(folder.iterdir())
    except (PermissionError, OSError) as exc:
        return [], str(exc)
    items.sort(key=lambda p: (not p.is_dir(), p.name.casefold()))
    return items, None


def open_external(path: Path):
    """Open a file with the operating system's registered application."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            opener = shutil.which("xdg-open")
            if opener:
                subprocess.Popen([opener, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                print("No xdg-open command found. Install a desktop file opener or open this file manually.")
                input("Press Enter...")
                return
        print(f"Opened with the system's default app: {path.name}")
    except Exception as exc:
        print(f"Could not open this file automatically: {exc}")
        print(f"File location: {path}")
    input("Press Enter to return...")


def show_text(path: Path, device_name="This computer"):
    """Display text in a scrollable terminal viewer instead of flooding the screen."""
    limit = 2 * 1024 * 1024
    try:
        with path.open("rb") as f:
            data = f.read(limit + 1)
        truncated = len(data) > limit
        content = data[:limit].decode("utf-8", errors="replace")
    except Exception as exc:
        clear_screen()
        print(f"← Back    {device_name}  |  {path.name}\n" + "=" * 72)
        print(f"Unable to read this file: {exc}")
        input("\nPress Enter to go back...")
        return

    lines = content.splitlines() or [""]
    if truncated:
        lines.append("[Preview limited to the first 2 MB]")
    offset = 0
    while True:
        _, height = shutil.get_terminal_size((80, 24))
        page_size = max(3, height - 5)
        clear_screen()
        print(f"← Back    {device_name}  |  {path.name}")
        print("=" * 72)
        for line in lines[offset:offset + page_size]:
            print(line)
        end = min(len(lines), offset + page_size)
        print(f"\nLines {offset + 1}-{end} of {len(lines)}  |  ↑/↓ scroll  PgUp/PgDn or Space  Esc/Backspace back")
        key = get_key(timeout=30)
        if key in ("BACK", "ESC", "ENTER", "q", "Q"):
            return
        if key == "":
            continue
        if key == "UP":
            offset = max(0, offset - 1)
        elif key == "DOWN":
            offset = min(max(0, len(lines) - page_size), offset + 1)
        elif key in ("PAGEDOWN", " "):
            offset = min(max(0, len(lines) - page_size), offset + page_size)
        elif key == "PAGEUP":
            offset = max(0, offset - page_size)


def browse_zip(path: Path, device_name='This computer'):
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except Exception as exc:
        print(f"Could not read ZIP: {exc}")
        input("Press Enter...")
        return

    prefix = ""
    while True:
        clear_screen()
        print(f"← Back    {device_name}  |  {path.name}  [ZIP archive]")
        print("=" * 72)
        folders = set()
        files = []
        for name in names:
            if not name.startswith(prefix) or name == prefix:
                continue
            rest = name[len(prefix):]
            if "/" in rest.strip("/"):
                folders.add(rest.split("/", 1)[0])
            elif rest:
                files.append(rest.rstrip("/"))
        options = [("folder", n) for n in sorted(folders, key=str.casefold)]
        options += [("file", n) for n in sorted(files, key=str.casefold)]
        if not options:
            print("(This folder is empty.)")
        for i, (kind, name) in enumerate(options, 1):
            print(f" {i:>2}. {'📁' if kind == 'folder' else '📄'} {name}")
        print("\nEnter number to open, B to go back, Q to close ZIP.")
        choice = input("> ").strip()
        if choice.lower() == "q":
            return
        if choice.lower() == "b":
            if prefix:
                prefix = prefix.rstrip("/").rsplit("/", 1)[0]
                prefix = prefix + "/" if prefix else ""
            else:
                return
        elif choice.isdigit() and 1 <= int(choice) <= len(options):
            kind, name = options[int(choice) - 1]
            if kind == "folder":
                prefix += name + "/"
            else:
                member = prefix + name
                try:
                    with zipfile.ZipFile(path) as archive:
                        data = archive.read(member)
                    clear_screen()
                    print(f"Reading ZIP item: {member}\n" + "=" * 72)
                    print(data[:2 * 1024 * 1024].decode("utf-8", errors="replace"))
                    if len(data) > 2 * 1024 * 1024:
                        print("\n[Preview limited to the first 2 MB]")
                except UnicodeDecodeError:
                    print("This ZIP item is not a text file.")
                except Exception as exc:
                    print(f"Could not read item: {exc}")
                input("\nPress Enter...")


def inspect_file(path: Path, device_name='This computer'):
    ext = path.suffix.lower()
    if ext in ARCHIVE_EXTENSIONS:
        browse_zip(path, device_name)
    elif ext in TEXT_EXTENSIONS or (mimetypes.guess_type(str(path))[0] or "").startswith("text/"):
        show_text(path, device_name)
    elif ext in IMAGE_EXTENSIONS:
        clear_screen()
        print(f"← Back    {device_name}  |  {path.name}")
        print("=" * 72)
        print("Opening image in the system's image viewer...")
        open_external(path)
    elif ext in VIDEO_EXTENSIONS:
        clear_screen()
        print(f"← Back    {device_name}  |  {path.name}")
        print("=" * 72)
        print("Opening video in the system's video player...")
        open_external(path)
    elif ext in AUDIO_EXTENSIONS:
        clear_screen()
        print(f"← Back    {device_name}  |  {path.name}")
        print("=" * 72)
        print("Opening audio in the system's audio player...")
        open_external(path)
    elif ext == ".pdf":
        clear_screen()
        print(f"← Back    {device_name}  |  {path.name}")
        print("=" * 72)
        print("Opening PDF in the system's PDF viewer...")
        open_external(path)
    else:
        print(f"No built-in preview for {path.suffix or 'this file type'}.")
        print("Trying the system's default application...")
        open_external(path)



def load_local_drivers():
    """Return a readable, best-effort inventory of locally installed drivers."""
    system = platform.system()
    commands = []
    if system == "Windows":
        # pnputil lists installed third-party driver packages on current Windows.
        commands = [
            ["pnputil", "/enum-drivers"],
            ["driverquery", "/v", "/fo", "list"],
        ]
    elif system == "Linux":
        commands = [["lsmod"]]
        if shutil.which("modinfo"):
            # lsmod gives currently loaded modules; modinfo is not a full inventory.
            pass
    elif system == "Darwin":
        commands = [["systemextensionsctl", "list"]]

    for command in commands:
        output = _run_command(command, timeout=20)
        if output:
            return output, " ".join(command)
    return (
        "No driver inventory command was available on this system.\n"
        "This can happen when the required operating-system utility is missing\n"
        "or the current account does not have permission to list drivers.",
        "unavailable"
    )


def show_local_drivers():
    clear_screen()
    print("Reading...")
    sys.stdout.flush()
    driver_text, source = load_local_drivers()
    clear_screen()
    print("← Back    Device Drivers (Local)")
    print("=" * 72)
    print(f"Source: {source}\n")
    print(driver_text)
    input("\nPress Enter to go back...")

def choose(items, title, top_line, selected=0, tip_text=""):
    """Paged selector: Left/Right changes pages; every new page starts at its top."""
    if not items:
        input("Nothing here. Press Enter...")
        return None
    selected = max(0, min(selected, len(items) - 1))
    if not can_use_raw_keys():
        while True:
            clear_screen()
            print(f"{top_line}\n{title}\n" + "=" * 72)
            for i, item in enumerate(items, 1):
                print(f" {i:>3}. {item}")
            if tip_text:
                print(f"\n{tip_text}")
            answer = input("Choose a number, B to go back, Q to quit: ").strip().lower()
            if answer in ("b", "back", "q", "quit"):
                return answer
            if answer.isdigit() and 1 <= int(answer) <= len(items):
                return int(answer) - 1

    page = 0
    dirty = True
    while True:
        if dirty:
            width, height = shutil.get_terminal_size((80, 24))
            page_size = max(3, height - 9)
            page_count = max(1, (len(items) + page_size - 1) // page_size)
            page = max(0, min(page, page_count - 1))
            start = page * page_size
            end = min(len(items), start + page_size)
            selected = max(start, min(selected, end - 1))
            clear_screen()
            print(f"{top_line}\n{title}\n" + "=" * min(72, max(20, width)))
            for i in range(start, end):
                marker = "▶" if i == selected else " "
                available = max(12, width - 3)
                label = str(items[i])
                if len(label) > available:
                    label = label[:available - 1] + "…"
                row = f"{marker} {label}"
                print(f"\033[7m{row}\033[0m" if i == selected else row)
            if page_count > 1:
                print(f"\nMenu {page + 1}/{page_count}")
            navigation = []
            if page > 0:
                navigation.append("← previous")
            if page < page_count - 1:
                navigation.append("→ next")
            nav_text = "  ".join(navigation) if navigation else "No other pages"
            print(f"\n{tip_text}  |  {nav_text}" if tip_text else f"\n{nav_text}")
            print("↑/↓ move  ←/→ switch page  Enter open  Backspace/Esc back  Q quit", flush=True)
            dirty = False

        key = get_key(timeout=0.25)
        if key is None:
            return None
        if key == "UP":
            selected = max(page * page_size, selected - 1)
            dirty = True
        elif key == "DOWN":
            selected = min(min(len(items), (page + 1) * page_size) - 1, selected + 1)
            dirty = True
        elif key == "LEFT" and page > 0:
            page -= 1
            selected = page * page_size
            dirty = True
        elif key == "RIGHT" and page < page_count - 1:
            page += 1
            selected = page * page_size
            dirty = True
        elif key == "ENTER":
            return selected
        elif key in ("BACK", "ESC"):
            return "back"
        elif isinstance(key, str) and key.lower() == "q":
            return "quit"


def file_action_menu(path: Path, device_name: str):
    while True:
        options = ["Open / Read", "Download to this PC", "Rename", "Back"]
        choice = choose(options, path.name, f"← Back    {device_name}  |  {path.name}")
        if choice in (None, "back", 3):
            return path
        if choice == "quit":
            raise SystemExit
        if choice == 0:
            inspect_file(path, device_name)
        elif choice == 1:
            download_to_pc(path)
        elif choice == 2:
            path = rename_item(path)

def browse_folder(folder: Path, device_root: Path, device_name="This computer"):
    while True:
        entries, error = entries_for(folder)
        if error:
            clear_screen()
            print(f"← Back    {device_name}  |  {folder.name or str(folder)}")
            print(f"\nCannot access this folder: {error}")
            input("\nPress Enter to return...")
            return
        labels = []
        for item in entries:
            try:
                suffix = f"  ({human_size(item.stat().st_size)})" if item.is_file() else ""
            except OSError:
                suffix = ""
            icon = file_icon(item)
            label = f"{icon}  {item.name}{'/' if item.is_dir() else ''}{suffix}"
            if icon == "❔":
                label += "  ❔"
            labels.append(label)

        action_labels = [
            "＋  Add folder",
            "＋  Add file (write contents)",
            "⇧  Import file/folder from this PC",
            "←  Back"
        ]
        combined = labels + action_labels
        top = f"← Back    {device_name}  |  {folder.name or str(folder)}"
        choice = choose(combined, "Files and folders", top, tip_text=f"Files/folders found: {len(entries)} | Devices: see main menu | Drivers: 1 local inventory")
        if choice in (None, "back", len(combined) - 1):
            return
        if choice == "quit":
            raise SystemExit

        if choice < len(entries):
            selected = entries[choice]
            if selected.is_dir():
                browse_folder(selected, device_root, device_name)
            else:
                renamed = file_action_menu(selected, device_name)
                # If renamed, refresh list naturally on next loop.
        else:
            action = choice - len(entries)
            try:
                if action == 0:
                    create_folder_here(folder)
                elif action == 1:
                    create_file_here(folder)
                elif action == 2:
                    import_from_pc_here(folder)
            except Exception as exc:
                print(f"Could not complete that action: {exc}")
                input("Press Enter...")


def show_device_details(device):
    if device["path"]:
        # Keep the loading message visible while the first directory listing is
        # gathered. There is deliberately no confirmation prompt here.
        clear_screen()
        print("Reading device data...", flush=True)
        browse_folder(device["path"], device["path"], device["name"])
    else:
        clear_screen()
        print(f"{device['icon']}  {device['name']}")
        print("=" * 72)
        print(f"Type: {device['kind']}")
        print(f"Detected through: {device['source']}")
        print("\nThis device is detected, but it has not exposed a normal folder")
        print("that this Python program can browse.")
        print("Unlock it and approve file access on the device if it asks.")
        print("Some phones use MTP or vendor-specific access and need extra support.")
        print("This program will not bypass device permissions or security.")
        input("\nPress Enter to go back...")



def device_signature(device):
    return (device.get("name"), device.get("instance"), str(device.get("path") or ""))


def notify_new_devices(previous, current):
    old = {device_signature(d) for d in previous}
    return [d for d in current if device_signature(d) not in old]


def print_new_device_notice(device, until):
    remaining = until - time.monotonic()
    if remaining <= 0:
        return
    message = f"New device detected: {device['name']}"
    width = shutil.get_terminal_size((80, 24)).columns
    print("\033[s\033[1;1H\033[2K" + message.center(width) + "\033[u", end="", flush=True)


_DEVICE_SCAN_LOCK = threading.Lock()
_DEVICE_SCAN_RESULT = None
_DEVICE_SCAN_STOP = threading.Event()


def device_scan_worker():
    """Refresh hardware inventory in the background so slow OS queries don't freeze menus."""
    global _DEVICE_SCAN_RESULT
    while not _DEVICE_SCAN_STOP.wait(6.0):
        result = list_devices()
        with _DEVICE_SCAN_LOCK:
            _DEVICE_SCAN_RESULT = result


def main():
    devices = list_devices()
    global _DEVICE_SCAN_RESULT
    with _DEVICE_SCAN_LOCK:
        _DEVICE_SCAN_RESULT = None
    monitor = threading.Thread(target=device_scan_worker, daemon=True)
    monitor.start()
    known = {device_signature(d) for d in devices}
    notice_device = None
    notice_until = 0.0
    selected = 0
    last_device_poll = 0.0
    main_page = 0

    while True:
        drivers_index = len(devices)
        labels = [
            f"{d['icon']}  {d['name']}" +
            (f"  — {d['path']}" if d["path"] else "  — device details")
            for d in devices
        ]
        labels += ["📂  Device Drivers (Local)", "✕  Exit"]

        # Draw one page of the main menu. A page change always selects its first row.
        width, height = shutil.get_terminal_size((80, 24))
        # The full device inventory stays in labels; terminal height only
        # determines how many rows are visible on each page.
        page_size = max(1, height - 8)
        page_count = max(1, (len(labels) + page_size - 1) // page_size)
        main_page = max(0, min(main_page, page_count - 1))
        page_start = main_page * page_size
        page_end = min(len(labels), page_start + page_size)
        selected = max(page_start, min(selected, page_end - 1))
        clear_screen()
        print(f"{APP_NAME}  |  {platform.system()}")
        print("Connected hardware (all detected types) and accessible storage")
        print("=" * min(72, max(20, width)))
        for i in range(page_start, page_end):
            row = f"{'▶' if i == selected else ' '} {labels[i]}"
            print(f"\033[7m{row}\033[0m" if i == selected else row)
        print(f"\nDevices detected: {len(devices)}  |  Drivers: 1 local inventory  |  Menus: {page_count}  |  Menu {main_page + 1}/{page_count}")
        arrows = ("← previous  " if main_page > 0 else "") + ("→ next" if main_page < page_count - 1 else "")
        print(f"{arrows or 'No other menu pages'}\n↑/↓ move  ←/→ switch page  Enter open  Backspace/Esc back  Q quit")

        key = get_key(timeout=0.5)

        # Consume the latest background scan; never run slow hardware queries
        # while the user is navigating the menu.
        with _DEVICE_SCAN_LOCK:
            refreshed = _DEVICE_SCAN_RESULT
        if refreshed is not None:
            additions = notify_new_devices(devices, refreshed)
            refreshed_signature = {device_signature(d) for d in refreshed}
            if refreshed_signature != known:
                # Keep the complete refreshed inventory. Recalculate pages on
                # the next draw; never trim the device list to the visible rows.
                devices = refreshed
                known = refreshed_signature
                selected = min(selected, len(devices) + 1)
                main_page = min(main_page, max(0, (len(devices) + 2 + page_size - 1) // max(1, page_size) - 1))
            if additions:
                notice_device = additions[0]
                notice_until = time.monotonic() + 5.0

        if notice_device and time.monotonic() < notice_until:
            print_new_device_notice(notice_device, notice_until)
        elif notice_device:
            notice_device = None

        if key == "":
            continue
        if key in ("BACK", "ESC") or (isinstance(key, str) and key.lower() == "q"):
            return
        if key == "UP":
            selected = max(page_start, selected - 1)
            continue
        if key == "DOWN":
            selected = min(page_end - 1, selected + 1)
            continue
        if key == "LEFT" and main_page > 0:
            main_page -= 1
            selected = main_page * page_size
            continue
        if key == "RIGHT" and main_page < page_count - 1:
            main_page += 1
            selected = main_page * page_size
            continue
        if key != "ENTER":
            continue

        if selected == len(devices) + 1:
            return
        if selected == len(devices):
            show_local_drivers()
            continue

        device = devices[selected]
        try:
            show_device_details(device)
        except SystemExit:
            raise
        except Exception as exc:
            clear_screen()
            print(f"Could not open {device['name']}: {exc}")
            input("\nPress Enter to return...")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nExiting.")
    finally:
        _DEVICE_SCAN_STOP.set()
