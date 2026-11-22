"""Ponto de entrada da interface: identidade do processo, log, primeira inicialização, banco, bandeja, controlador.
`aboutToQuit` e `commitDataRequest` (logoff, desligamento) param a gravação sem diálogo (M-05). F5.4 (A-09): o tema (fonte,
paleta e estilo) entra depois da tradução e antes do ícone e do assistente; o estilo em Python sai quando o laço de eventos
volta (depois do `aboutToQuit` e da parada de emergência) e em toda saída antecipada (assistente cancelado, banco que não
abre), sempre antes da derrubada do PySide (R-06). F5.7 (L3): o aviso de reunião sem gravação (`ui/call_watch.py`) começa
depois do controlador e para antes da parada de emergência, que fecha o banco (`connect_exit`). F5.12 (U-126, U-127): o
convite para apoiar (`ui/donate_invite.py`) começa depois do aviso de reunião e some no `aboutToQuit`. F5.13 (U-129, U-130):
a trava de instância única logo depois do `QApplication` e da tradução, antes do tema, do banco e do assistente
(`ui/instance.py`); com outro app rodando, o pedido vai a ele e este processo sai com 0. O canal passa ao controlador depois
do `start`, e a abertura mostra o Histórico (ou a tela do `--open`), menos na primeira vez e sem a bandeja. F5.13 (U-131): o
Jump List, só no `.exe`, uns segundos depois da abertura (`ui/taskbar.py`)."""
from __future__ import annotations

import functools
import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import bootstrap
from ..log import attach_file, get_logger, log_versions, set_crash_notifier, setup
from ..model import OpenTarget
from ..platform import get_platform
from ..store import Store

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from ..platform.base import Platform
    from .instance import InstanceServer

log = get_logger("ui.app")


def attach_log(store: Store) -> str | None:
    """Liga o arquivo de log escolhido nas Configurações (ou o padrão na pasta do banco). Devolve o erro, se houver."""
    path = store.get_setting("log.path") or str(store.default_log_path())
    try:
        attach_file(path, store.get_setting("log.level"))
    except Exception as e:                    # D-092 (D-053): o código do erro no log; o caminho, só na tela do usuário
        log.warning("log em arquivo indisponível: %s (errno %s)", type(e).__name__, getattr(e, "errno", None))
        return f"{path}: {e}"
    return None


def _ignore_manager(stop: Callable[[], None], _manager: object) -> None:
    stop()


def _quit_after_stops(app: Any, _manager: object) -> None:
    """Depois das paradas do logoff o banco está fechado: o app sai. Se o Windows desistir (um app segurou o desligamento e
    o usuário cancelou), o processo não fica vivo sem banco, sem atalhos e sem aviso, com a próxima gravação falhando calada
    (D-072). Fora do sinal, como o Qt pede para o `commitDataRequest`."""
    from PySide6.QtCore import QTimer

    QTimer.singleShot(0, app.quit)


def connect_exit(app: Any, *stops: Callable[[], None]) -> None:
    """`aboutToQuit` e `commitDataRequest` (logoff, desligamento: sem diálogo, M-05) chamam as paradas na ordem dada: a ordem da
    ligação é a da chamada (F5.7: o sensor de chamada antes da parada de emergência, que fecha o banco). No logoff, o app sai
    depois delas (D-072)."""
    from PySide6.QtCore import Qt

    for stop in stops:
        app.aboutToQuit.connect(stop)
        app.commitDataRequest.connect(functools.partial(_ignore_manager, stop), Qt.ConnectionType.DirectConnection)
    app.commitDataRequest.connect(functools.partial(_quit_after_stops, app), Qt.ConnectionType.DirectConnection)


def announce_later(store: Store) -> None:
    """F5.18 (PF-14): a linha de versões do log sai quando o laço de eventos volta, depois do controlador e da bandeja: os
    `metadata.version()` dela (0,15 a 0,38 s) deixam de ficar entre o banco e a primeira janela. D-092 (D-053): a pasta do
    banco não vai ao log."""
    from PySide6.QtCore import QTimer

    QTimer.singleShot(0, lambda: log_versions({"esquema": f"v{store.schema_version()}"}))


def attach_calls(app: Any, controller: Any, platform: Platform, store: Store) -> Any:
    """F5.7: o aviso de reunião sem gravação preso ao controlador (o `hotkeys.start` e a saída). Para antes da parada de
    emergência, que fecha o banco; `start` depois do `controller.start` (a bandeja já existe)."""
    from .call_watch import CallWatch

    calls = CallWatch(controller, platform, store, parent=controller)
    controller.on_start = calls.start_from_hotkey
    connect_exit(app, calls.shutdown, controller.emergency_stop)
    return calls


def attach_channel(controller: Any, platform: Platform, channel: InstanceServer) -> None:
    """F5.13: o pedido de outro processo vai ao controlador (U-130); o Jump List, só no `.exe`, sai uns segundos depois da
    abertura, fora do caminho do Histórico (U-131)."""
    from PySide6.QtCore import QTimer

    from .taskbar import PUBLISH_DELAY_MS, publish_tasks

    channel.attach(controller)
    QTimer.singleShot(PUBLISH_DELAY_MS, controller, functools.partial(publish_tasks, platform))


def attach_invite(app: Any, controller: Any, platform: Platform, store: Store, calls: Any) -> Any:
    """F5.12 (U-126, U-127): o convite para apoiar, preso ao apoio do controlador (`Support.meeting_notified`) e à F5.7 (a
    chamada detectada e o cartão dela, que a pilha dos avisos também evita). Começa depois do `calls.start`, que liga o
    `avoid_also`; some no `aboutToQuit` sem mexer no banco (pode rodar depois da parada de emergência)."""
    from .donate_invite import DonateInvite

    invite = DonateInvite(controller, platform, store, controller.support, in_call=calls.in_call, other_rect=calls.card_rect,
                          parent=controller)
    invite.start()
    app.aboutToQuit.connect(invite.shutdown)
    return invite


def run(argv: list[str] | None = None, platform: Platform | None = None, open_target: OpenTarget | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    setup()
    platform = platform or get_platform()
    platform.app_init()                       # identidade do processo antes de qualquer janela (F1.1 A11)
    app = QApplication(argv or sys.argv)
    app.setApplicationName("listener-meet")
    app.setQuitOnLastWindowClosed(False)
    from . import instance, theme
    from .common import install_translations

    if install_translations(app) is None:
        log.info("tradução pt-BR do Qt indisponível: os botões padrão ficam em inglês")
    channel = instance.claim(app, platform, open_target)   # F5.13 (U-129): antes do tema, do banco e do assistente
    if channel is None:
        return 0                              # outra instância roda: o pedido foi a ela (ou a mensagem foi mostrada)
    theme.apply(app, platform)                # F5.4 (A-09): antes do ícone e do assistente
    try:
        code = _run_app(app, platform, channel, open_target)
    finally:
        channel.close()
        theme.release(app)                    # A-09 (R-06): o estilo em Python não chega à derrubada do PySide
    leave_if_stuck(code)
    return code


def leave_if_stuck(code: int) -> None:
    """F5.7 (R-01): com a thread do sensor de chamada ou a do mudo (D-072) presa no sistema de áudio (uma troca de dock), a
    derrubada do PySide a destruiria rodando (o `atexit` dele apaga todo QObject do Python, e o Qt aborta: 0xC0000409). O app
    já salvou e fechou o banco: o processo sai já, com o código do laço e o log escrito."""
    from .call_sensor import stuck_threads

    if not stuck_threads():
        return
    log.warning("saída imediata: uma thread (sensor de chamada ou mudo) segue presa no sistema de áudio")
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.flush()
    os._exit(code)


def _run_app(app: QApplication, platform: Platform, channel: InstanceServer, open_target: OpenTarget | None) -> int:
    """O ícone, o banco (ou o assistente da primeira vez), o controlador e o laço de eventos."""
    from PySide6.QtWidgets import QDialog, QMessageBox

    from ..model import AppState
    from .tray import make_icon

    app.setWindowIcon(make_icon(AppState.IDLE))
    db_dir = bootstrap.read_db_dir(platform.config_dir())
    store: Store | None = None
    if db_dir and (Path(db_dir) / "listener.db").exists():
        try:
            store = Store(db_dir)
        except Exception as e:                # D-092 (D-053): sem o caminho no log; a caixa mostra ao usuário. Sem o
            # traceback, que traria a mensagem da exceção com o caminho (um OSError a leva)
            log.error("não consegui abrir o banco: %s (errno %s)", type(e).__name__, getattr(e, "errno", None))  # noqa: TRY400
            QMessageBox.critical(None, "listener-meet", f"Não consegui abrir o banco em {db_dir}:\n{e}")
            return 1
    first_run = store is None or store.get_me() is None
    if first_run:
        if store is not None:
            store.close()                     # o assistente abre o seu próprio (M-13)
            store = None
        from .wizard import FirstRunWizard

        wiz = FirstRunWizard(platform, initial_dir=db_dir)
        if wiz.exec() != QDialog.DialogCode.Accepted or wiz.store is None:
            return 0
        store = wiz.store
    if store is None:                         # impossível aqui; mantém o verificador de tipos honesto
        return 1
    from ..config.defaults import SPECS
    from . import theme

    theme.set_preference(str(store.get(SPECS["ui.theme"])), app)    # F6 (U-014): aplica tema salvo antes das janelas
    log_error = attach_log(store)
    from .controller import Controller

    controller = Controller(app, platform, store, first_run=first_run)   # vive até o app.exec() voltar
    set_crash_notifier(controller.notify_crash)   # F5.3 (A-10): chamado na thread que falhou; o aviso sai na da interface
    calls = attach_calls(app, controller, platform, store)                # F5.7: o aviso de reunião sem gravação
    controller.start()
    announce_later(store)                         # F5.18 (PF-14): a linha de versões depois da bandeja, no laço de eventos
    calls.start()                                 # depois do `start`: a bandeja já existe
    attach_invite(app, controller, platform, store, calls)                 # F5.12: o convite para apoiar
    attach_channel(controller, platform, channel)                          # F5.13: o canal e o Jump List
    if log_error:
        controller.notify_error(f"Log em arquivo indisponível: {log_error}")
    if controller.tray is None:
        controller.open_warmup()
    elif not first_run:                           # U-130 (pergunta 2): parado, o ícone fixado abre o Histórico
        channel.open_later(open_target or OpenTarget.HISTORY)
    try:
        return app.exec()
    finally:
        set_crash_notifier(None)
