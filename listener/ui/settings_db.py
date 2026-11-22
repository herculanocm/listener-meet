"""Painel de manutenção do banco de dados nas Configurações (F6, U-010, CP3): tamanho detalhado, projeção de
crescimento em 30/90/365 dias, espaço livre em disco, backup online com barra de progresso e cancelamento em
segundo plano, e mudança segura da pasta do banco com confirmação explícita."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget

from ..fmt import plural
from ..log import get_logger
from ..store.maintenance import BackupResult, StorageProjection, backup_db, move_db, project_storage
from .components import InfoBar
from .keys import note as wrap_note
from .tasks import StreamTask, run_stream, wait_before_close
from .theme import METRICS, Tone

if TYPE_CHECKING:
    from ..platform.base import Platform
    from ..store import Store

log = get_logger("ui.settings.db")


def fmt_bytes(size: int) -> str:
    """Formata bytes em B, KB, MB ou GB com vírgula decimal em PT-BR."""
    n = max(0, int(size))
    if n < 1024:
        return f"{n} B"
    val = float(n)
    for unit in ("KB", "MB", "GB", "TB"):
        val /= 1024.0
        if val < 1024.0 or unit == "TB":
            text = f"{val:.1f}".replace(".", ",") if val < 100.0 else f"{round(val)}"
            return f"{text} {unit}"
    return f"{n} B"


def _breakable(path: object) -> str:
    return str(path).replace("\\", "\\\u200b").replace("/", "/\u200b")


class DbMaintenancePanel(QWidget):
    """Cartão de manutenção do banco: tamanhos, projeção, backup online e mover pasta com progresso."""
    db_moved = Signal(str)

    def __init__(self, store: Store, platform: Platform, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.platform = platform
        self._task: StreamTask | None = None
        self._mode: str = ""
        self.projection: StorageProjection | None = None
        self.path_label = wrap_note("")
        self.size_label = wrap_note("")
        self.projection_label = wrap_note("")
        self.synced_bar = InfoBar("warning", "")
        self.synced_bar.hide()
        self.btn_backup = QPushButton("Fazer backup…")
        self.btn_move = QPushButton("Mover pasta do banco…")
        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.hide()
        self.btn_backup.clicked.connect(self._choose_backup)
        self.btn_move.clicked.connect(self._choose_move)
        self.btn_cancel.clicked.connect(self.cancel_operation)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.hide()
        self.status_label = wrap_note("")
        self.status_label.hide()
        self._build_layout()
        self.refresh()

    def _build_layout(self) -> None:
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(METRICS.form_row)
        buttons.addWidget(self.btn_backup)
        buttons.addWidget(self.btn_move)
        buttons.addWidget(self.btn_cancel)
        buttons.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(METRICS.form_row)
        lay.addWidget(self.path_label)
        lay.addWidget(self.synced_bar)
        lay.addWidget(self.size_label)
        lay.addWidget(self.projection_label)
        lay.addLayout(buttons)
        lay.addWidget(self.progress_bar)
        lay.addWidget(self.status_label)

    def refresh(self) -> None:
        """Recalcula tamanhos atuais, projeção de 30/90/365 dias e alerta de pasta sincronizada."""
        audio_count = len(self.store.audio_files())
        self.path_label.setText(
            f"Pasta: {_breakable(self.store.base_dir)} (esquema v{self.store.schema_version()}; "
            f"{plural(audio_count, 'arquivo')} de áudio, um por mês)"
        )
        synced = self.platform.synced_folder_name(self.store.base_dir)
        if synced:
            self.synced_bar.set_text(
                f"Esta pasta está dentro do {synced}: o banco sairá da máquina pela sincronização."
            )
            self.synced_bar.show()
        else:
            self.synced_bar.hide()
        proj = project_storage(self.store)
        self.projection = proj
        self.size_label.setText(
            f"Tamanho atual: {fmt_bytes(proj.total_bytes)} "
            f"(principal {fmt_bytes(proj.main_bytes)} · áudio {fmt_bytes(proj.audio_bytes)} · "
            f"tela {fmt_bytes(proj.screen_bytes)}) · livre no disco: {fmt_bytes(proj.free_bytes)}"
        )
        if proj.meetings_count > 0:
            rate = f"{fmt_bytes(round(proj.bytes_per_hour))}/h" if proj.total_hours > 0 else "—"
            hours = f"{proj.total_hours:.1f}".replace(".", ",")
            self.projection_label.setText(
                f"Projeção ({plural(proj.meetings_count, 'reunião', 'reuniões')}, {hours} h · {rate}): "
                f"30 dias +{fmt_bytes(proj.proj_30d_bytes)} · 90 dias +{fmt_bytes(proj.proj_90d_bytes)} · "
                f"1 ano +{fmt_bytes(proj.proj_365d_bytes)}"
            )
        else:
            self.projection_label.setText("Projeção de crescimento: disponível após gravar a primeira reunião.")

    def _set_running(self, running: bool, text: str = "") -> None:
        self.btn_backup.setEnabled(not running)
        self.btn_move.setEnabled(not running)
        self.btn_cancel.setVisible(running)
        self.btn_cancel.setEnabled(running)
        self.progress_bar.setVisible(running)
        if running:
            self.progress_bar.setValue(0)
        if text:
            self.status_label.setText(text)
            self.status_label.show()

    def _choose_backup(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Pasta de destino do backup", str(self.store.base_dir.parent))
        if chosen:
            self.start_backup(Path(chosen))

    def _choose_move(self) -> None:
        answer = QMessageBox.question(
            self,
            "Mover pasta do banco",
            "O banco será copiado e verificado na nova pasta e passará a ser usado após reiniciar o app.\n\n"
            "A pasta atual não será apagada automaticamente — você poderá removê-la depois de conferir.\n\n"
            "Deseja escolher a nova pasta?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        chosen = QFileDialog.getExistingDirectory(self, "Nova pasta do banco", str(self.store.base_dir.parent))
        if chosen:
            self.start_move(Path(chosen))

    def start_backup(self, dest_dir: Path) -> bool:
        """Inicia backup online em segundo plano com progresso e cancelamento."""
        if self._task is not None:
            return False
        self._mode = "backup"
        self._set_running(True, "Iniciando backup…")
        target = Path(dest_dir)

        def _run(_emit: Any, cancelled: Any, report: Any) -> BackupResult:
            return backup_db(self.store, target, on_progress=lambda d, t, f: report((d, t, f)), cancelled=cancelled)

        self._task = run_stream(_run, self.store, self._on_chunk, self._on_done, on_progress=self._on_progress)
        return True

    def start_move(self, dest_dir: Path) -> bool:
        """Inicia cópia validada + troca atômica do ponteiro em segundo plano."""
        if self._task is not None:
            return False
        self._mode = "move"
        self._set_running(True, "Copiando e verificando banco para a nova pasta…")
        target = Path(dest_dir)
        cfg_dir = self.platform.config_dir()

        def _run(_emit: Any, cancelled: Any, report: Any) -> BackupResult:
            return move_db(self.store, cfg_dir, target, on_progress=lambda d, t, f: report((d, t, f)), cancelled=cancelled)

        self._task = run_stream(_run, self.store, self._on_chunk, self._on_done, on_progress=self._on_progress)
        return True

    def cancel_operation(self) -> None:
        if self._task is not None:
            self.btn_cancel.setEnabled(False)
            self.status_label.setText("Cancelando…")
            self._task.cancel()

    def _on_chunk(self, _text: str) -> None:
        return None

    def _on_progress(self, payload: Any) -> None:
        if not isinstance(payload, tuple) or len(payload) != 3:
            return
        done, total, name = payload
        pct = min(100, max(0, round(100 * int(done) / max(1, int(total)))))
        self.progress_bar.setValue(pct)
        action = "Copiando" if self._mode == "move" else "Fazendo backup de"
        self.status_label.setText(f"{action} {name} ({pct} %)…")
        self.status_label.show()

    def _on_done(self, result: Any) -> None:
        mode = self._mode
        self._task = None
        self._mode = ""
        self._set_running(False)
        if isinstance(result, BaseException):
            self.status_label.setText(f"Não concluído: {result}")
            self.status_label.show()
            log.warning("manutenção do banco (%s) falhou: %s", mode, type(result).__name__)
            return
        if not isinstance(result, BackupResult):
            return
        if result.cancelled:
            self.status_label.setText("Operação cancelada. Nenhum arquivo parcial foi mantido.")
            self.status_label.show()
            return
        files = plural(len(result.files_copied), "arquivo")
        size = fmt_bytes(result.total_bytes)
        if mode == "move":
            self.status_label.setText(
                f"Banco copiado e verificado ({files}, {size}). Reinicie o app para usar a nova pasta; "
                "a cópia antiga foi mantida e pode ser apagada manualmente depois."
            )
            self.status_label.show()
            self.db_moved.emit(str(result.dest_dir))
        else:
            self.status_label.setText(f"Backup concluído ({files}, {size}).")
            self.status_label.show()
        self.refresh()

    def shutdown(self) -> None:
        """Cancela e aguarda qualquer operação de backup/mover ao fechar a tela."""
        task = self._task
        if task is not None:
            task.cancel()
            wait_before_close(task, 5000, "manutenção do banco")
            self._task = None


__all__ = ["DbMaintenancePanel", "Tone", "fmt_bytes"]
