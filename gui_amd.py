"""Build AMD Radeon + Vulkan separado; sin CUDA ni fallback CPU/CUDA transcription."""

from __future__ import annotations

import os
import sys

os.environ["SUBTITULOS_BUILD"] = "amd"
os.environ["SUBTITULOS_FORCED_ALIGNMENT"] = "1"
os.environ["SUBTITULOS_STRICT_VULKAN"] = "1"

from gui_app_main import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
