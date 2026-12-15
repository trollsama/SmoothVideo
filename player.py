"""Backward-compatible root entry point for SmoothVideo."""

from smoothvideo.app import SmoothVideoPlayer, main
from smoothvideo.mpv_loader import REPO_ROOT as PROJECT_DIR

__all__ = ["SmoothVideoPlayer", "PROJECT_DIR", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
