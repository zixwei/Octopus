"""Phase 1 Mobile & Desktop PWA console routes for Octopus Hub.

Serves a responsive Web + PWA shell at /app (plus /manifest.json, /sw.js,
and /app/icon.svg) directly from the Hub so phone, Mac, and Windows browsers
share one real-time SSE + REST workspace behind Tailscale Funnel HTTPS.
"""
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

router = APIRouter(tags=["pwa"])

_STATIC_DIR = Path(__file__).resolve().parent / "pwa_static"


@router.get("/app", response_class=HTMLResponse)
@router.get("/app/", response_class=HTMLResponse)
def pwa_index():
    return FileResponse(_STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")


@router.get("/manifest.json")
def pwa_manifest():
    return JSONResponse(
        {
            "name": "Octopus Fleet",
            "short_name": "Octopus",
            "description": "Multi-device cloud collaboration hub for Muse, Cue, Gemini, and Antigravity.",
            "start_url": "/app",
            "scope": "/",
            "display": "standalone",
            "background_color": "#0b1120",
            "theme_color": "#0b1120",
            "icons": [
                {
                    "src": "/app/icon.svg",
                    "sizes": "any",
                    "type": "image/svg+xml",
                    "purpose": "any maskable",
                }
            ],
        }
    )


@router.get("/sw.js")
def pwa_service_worker():
    return FileResponse(
        _STATIC_DIR / "sw.js",
        media_type="application/javascript; charset=utf-8",
        headers={"Service-Worker-Allowed": "/"},
    )


@router.get("/app/icon.svg")
def pwa_icon():
    return FileResponse(_STATIC_DIR / "icon.svg", media_type="image/svg+xml")
