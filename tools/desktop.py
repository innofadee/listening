#!/usr/bin/env python3
"""
Native Desktop Window launcher for Listening (uses `pywebview` + WebKitGTK, no browser tabs).

Usage:
  python3 tools/desktop.py                       # Opens Listening Dashboard in a native window
  python3 tools/desktop.py --mode roll --state songs/<slug>/<slug>-pianoroll.json --output songs/<slug>/<slug>-FINAL.musicxml
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from listening.paths import get_songs_dir


def _wait_for_port(url: str, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5):
                return True
        except Exception:
            time.sleep(0.1)
    return False


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex((host, port)) == 0


def _start_dashboard_server(port: int) -> tuple[ThreadingHTTPServer | None, str]:
    from dashboard import JobRunner, make_handler

    url = f"http://127.0.0.1:{port}/"
    if _port_in_use("127.0.0.1", port):
        return None, url
    runner = JobRunner()
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(runner))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _wait_for_port(url)
    return server, url


def _start_pianoroll_server(state_path: Path, out_xml: Path, port: int) -> tuple[ThreadingHTTPServer | None, str]:
    from piano_roll import make_handler

    if port and _port_in_use("127.0.0.1", port):
        return None, f"http://127.0.0.1:{port}/"
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state_path, out_xml))
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _wait_for_port(url)
    return server, url


def _pick_default_state() -> tuple[Path | None, Path | None]:
    """Find the most recently modified `*-pianoroll.json` under songs/."""
    songs_dir = get_songs_dir(ROOT_DIR)
    if not songs_dir.exists():
        return None, None
    cands = sorted(
        songs_dir.glob("*/*-pianoroll.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not cands:
        return None, None
    st = cands[0].resolve()
    ox = st.with_name(st.name.replace("-pianoroll.json", "-FINAL.musicxml"))
    return st, ox


def main() -> int:
    parser = argparse.ArgumentParser(description="Listening Native Desktop GUI (pywebview)")
    parser.add_argument("input", nargs="?", type=Path, help="Optional .musicxml / .mxl / .mid / .json file to open")
    parser.add_argument("--mode", choices=["roll", "dashboard"], default="roll")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--state", type=Path, help="Piano Roll state JSON (for --mode roll)")
    parser.add_argument("--output", type=Path, help="Output MusicXML path (for --mode roll)")
    parser.add_argument("--title", default="", help="Window title override")
    args = parser.parse_args()

    # Wayland / WebKitGTK compatibility defaults on NixOS
    os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")

    try:
        import webview  # type: ignore
    except ImportError:
        print(
            "缺少 `pywebview`（與 WebKitGTK）。\n"
            "請先執行 `sudo nixos-rebuild switch`（套用 packages.nix），"
            "或暫時以 `tools/dashboard.py` 開啟瀏覽器版本。",
            file=sys.stderr,
        )
        return 1

    if args.input is not None:
        input_p = args.input.resolve()
        if not input_p.exists():
            print(f"找不到檔案：{input_p}", file=sys.stderr)
            return 1
        from piano_roll import prepare_state_for_input
        try:
            state_p, out_xml = prepare_state_for_input(input_p, args.state, args.output)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        port = args.port if args.port else (0 if _port_in_use("127.0.0.1", 8767) else 8767)
        server, url = _start_pianoroll_server(state_p, out_xml, port)
        title = args.title or f"Listening Piano Roll — {input_p.name}"
        size = (1400, 900)
    elif args.mode == "roll":
        state_p = args.state.resolve() if args.state else None
        out_xml = args.output.resolve() if args.output else None
        if state_p is None or not state_p.exists():
            state_p, out_xml = _pick_default_state()
        if state_p is None or not state_p.exists():
            # Fallback to dashboard if no song exists yet
            port = args.port or 8760
            server, url = _start_dashboard_server(port)
            title = args.title or "Listening 轉譜工作台"
            size = (1080, 820)
        else:
            out_xml = out_xml or state_p.with_name(
                state_p.name.replace("-pianoroll.json", "-FINAL.musicxml")
            )
            port = args.port or 8767
            server, url = _start_pianoroll_server(state_p, out_xml, port)
            title = args.title or f"Listening Piano Roll — {state_p.parent.name}"
            size = (1400, 900)
    else:
        port = args.port or 8760
        server, url = _start_dashboard_server(port)
        title = args.title or "Listening 轉譜工作台"
        size = (1080, 820)

    def _on_closed() -> None:
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass

    window = webview.create_window(
        title,
        url,
        width=size[0],
        height=size[1],
        min_size=(860, 600),
        resizable=True,
    )
    window.events.closed += _on_closed
    webview.start(gui="gtk")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
