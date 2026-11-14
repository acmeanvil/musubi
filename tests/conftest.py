"""Most tests use KiCad's stock libraries; they are skipped where KiCad is not installed."""

import pytest

from musubi.kicad.paths import find_kicad

needs_kicad = pytest.mark.skipif(not find_kicad().symbol_dirs, reason="KiCad libraries not found")
needs_cli = pytest.mark.skipif(find_kicad().cli is None, reason="kicad-cli not found")
