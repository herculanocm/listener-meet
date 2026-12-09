"""Hook local do PyInstaller para `pyannote.audio` sem importar `pyannote.audio.sample` (F6.16, D-025)."""
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules(
    "pyannote.audio",
    filter=lambda name: name != "pyannote.audio.sample" and not name.startswith("pyannote.audio.sample."),
)
