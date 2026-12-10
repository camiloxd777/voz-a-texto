"""Build CUDA-only separado: NVIDIA + CUDA + forced alignment; sin CPU/Vulkan transcription."""

from __future__ import annotations

import os
import sys

os.environ["SUBTITULOS_BUILD"] = "cuda"
os.environ["SUBTITULOS_FORCED_ALIGNMENT"] = "1"
os.environ["SUBTITULOS_REQUIRE_CUDA"] = "1"

from gui_app_main import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
