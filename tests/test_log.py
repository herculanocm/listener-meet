import logging
import threading

from listener import log as applog


def test_file_handler_level_and_thread_name(tmp_path):
    applog.setup("INFO")
    path = applog.attach_file(tmp_path / "logs" / "listener.log", "DEBUG")
    lg = applog.get_logger("teste")
    lg.debug("mensagem debug")
    applog.set_level("WARNING")
    lg.info("mensagem info que não entra")
    t = threading.Thread(target=lambda: lg.warning("mensagem warning"), name="thread-x")
    t.start()
    t.join()
    applog.flush()
    text = path.read_text(encoding="utf-8")
    assert "mensagem debug" in text and "mensagem warning" in text and "não entra" not in text
    assert "[thread-x]" in text                                   # %(threadName)s no formato
    assert applog.current_file() == path
    handlers = logging.getLogger(applog.LOGGER_NAME).handlers
    assert [h.name for h in handlers] == [applog.QUEUE_HANDLER]   # só a fila no logger; stderr e arquivo atrás do listener
    applog.detach_file()
    assert applog.current_file() is None


def test_the_log_rotates_with_the_crash_handler_on(tmp_path, capsys):
    """D-072: o faulthandler segurava o próprio arquivo do log aberto; no Windows o `rename` da rotação falhava (WinError 32),
    o log parava de vez aos 5 MB e cada tentativa apagava um arquivo antigo. Ele escreve agora num arquivo à parte."""
    applog.setup("INFO")
    path = applog.attach_file(tmp_path / "listener.log", max_bytes=3000, backups=5)
    lg = applog.get_logger("teste")
    for i in range(120):
        lg.info("registro %03d %s", i, "x" * 60)
    applog.flush()
    assert "registro 119" in path.read_text(encoding="utf-8")
    assert (tmp_path / "listener.log.1").exists() and (tmp_path / "listener-crash.log").exists()
    assert "Logging error" not in capsys.readouterr().err
    applog.detach_file()


def test_drain_writes_from_another_thread_without_restarting_the_listener(tmp_path):
    """R-08: o handler de console do Windows roda noutra thread no fechamento do terminal; `drain` esvazia a fila e grava sem
    parar nem reiniciar o listener (o `flush` faz stop e start, que ali disputaria o listener com a thread principal)."""
    applog.setup("INFO")
    path = applog.attach_file(tmp_path / "l.log")
    listener = applog._state.listener
    lg = applog.get_logger("teste")

    def console() -> None:
        lg.warning("app encerrando: terminal fechado")
        applog.drain()

    t = threading.Thread(target=console, name="console")
    t.start()
    t.join()
    assert "app encerrando: terminal fechado" in path.read_text(encoding="utf-8")
    assert applog._state.listener is listener and listener._thread is not None              # o mesmo, ainda rodando
    applog.detach_file()


def test_versions_line_and_excepthooks(tmp_path):
    applog.setup("INFO")
    path = applog.attach_file(tmp_path / "l.log")
    applog.log_versions({"teste": "1"})
    assert threading.excepthook is applog.handle_thread_exception     # o pytest-qt troca o sys.excepthook durante o teste
    seen: list[str] = []
    applog.set_crash_notifier(seen.append)
    exc = ValueError("boom")
    applog.handle_exception(type(exc), exc, None)
    applog.flush()
    text = path.read_text(encoding="utf-8")
    assert "listener-meet" in text and "sqlite" in text and "teste 1" in text
    assert "exceção não tratada" in text and "ValueError: boom" in text and seen == ["ValueError: boom"]
    applog.set_crash_notifier(None)


def test_the_opening_lines_never_carry_the_database_folder():
    """D-053 / D-092: a linha de abertura do log do serviço, do worker e do ao vivo não leva a pasta do banco."""
    import ast

    from tests.log_privacy import ROOT

    opening_modules = tuple(ROOT / p for p in ("listener/service/server.py", "listener/pipeline/worker.py", "listener/live/proc.py"))
    for module in opening_modules:
        tree = ast.parse(module.read_text(encoding="utf-8"))
        calls = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and (
                (isinstance(n.func, ast.Name) and n.func.id == "log_versions")
                or any(k.arg == "target" and isinstance(k.value, ast.Name) and k.value.id == "log_versions" for k in n.keywords)
            )
        ]
        assert calls, module
        for call in calls:
            keys = {k.value for d in ast.walk(call) if isinstance(d, ast.Dict) for k in d.keys if isinstance(k, ast.Constant)}
            attrs = {a.attr for a in ast.walk(call) if isinstance(a, ast.Attribute)}
            assert "banco" not in keys and "base_dir" not in attrs, module
