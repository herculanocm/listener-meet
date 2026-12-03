"""F5.11 L3, linguagem e consistência: o plural de verdade, com o teste estático (U-109, A-27); os textos da revisão e da
fila sem "LLM" nem "pyannote" (U-106, A-28)."""
from __future__ import annotations

import ast
import re
from dataclasses import replace
from pathlib import Path

from listener.model import ClusterStatus, JobKind
from listener.pipeline.review import ReviewItem

ROOT = Path(__file__).resolve().parent.parent
PLURAL = re.compile(r"[a-zà-ú]\((s|es|ões|is|ns)\)")
LOG_CALLS = {"debug", "info", "warning", "error", "exception", "critical"}
LLM_BOUND = {"rag/agent_results.py": {"search_item"}}      # o texto que vai à LLM não muda (CP11, fora de escopo da F5.11)


def _user_strings(path: Path) -> list[tuple[int, str]]:
    """As strings de um módulo fora das docstrings, dos argumentos de log e das funções cujo texto vai à LLM (o que pode chegar
    à tela)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bound = LLM_BOUND.get(path.relative_to(ROOT / "listener").as_posix(), set())
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in bound:
            skip.update(id(n) for n in ast.walk(node) if isinstance(n, ast.Constant))
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skip.add(id(first.value))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LOG_CALLS:
            skip.update(id(n) for n in ast.walk(node) if isinstance(n, ast.Constant))
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip]


# ---------------------------------------------------------------- U-109 e A-27: o plural
def test_no_parenthesized_plural_left_in_the_app():
    """A-27: nenhum "fala(s)", "voz(es)" ou "reunião(ões)" em `listener/` (o log, as docstrings e o texto que vai à LLM ficam
    de fora); a unidade " (s)" das Configurações não casa, pelo espaço antes do parêntese."""
    found = [f"{p.relative_to(ROOT)}:{line}" for p in sorted((ROOT / "listener").rglob("*.py"))
             for line, text in _user_strings(p) if PLURAL.search(text)]
    assert found == []
    assert PLURAL.search("fala(s)") and PLURAL.search("reunião(ões)") and PLURAL.search("clicável(is)")
    assert not PLURAL.search("Intervalo do resumo parcial (s)")


# ---------------------------------------------------------------- U-106 e A-28: o vocabulário
def test_review_and_queue_texts_have_no_llm_nor_pyannote():
    """A-28: os textos de `pipeline/review.py` (o cartão e as recusas) e os rótulos e a Ajuda da fila em `model.py`."""
    from listener.model import JOB_KIND_HELP, JOB_KIND_LABELS, JOB_STATUS_HELP, JOB_STEP_HELP, JOB_STEP_LABELS

    base = ReviewItem(1, "SPK_1", "R", ClusterStatus.AMBIGUOUS, 60_000, 3, "Ana", 0.7, 0.03, None, True, 4, "Rodrigo", 0.8,
                      ((9, "valeu, Rodrigo", 12_000),))
    items = [base, replace(base, status=ClusterStatus.UNNAMED), replace(base, status=ClusterStatus.UNNAMED, person_id=None, person_name=""),
             replace(base, status=ClusterStatus.AUTO), replace(base, status=ClusterStatus.CONFIRMED), replace(base, merged_into=2),
             replace(base, status=ClusterStatus.IGNORED)]
    shown = [t for it in items for t in (it.summary(), it.llm_text())]
    shown += [text for _line, text in _user_strings(ROOT / "listener" / "pipeline" / "review.py")]
    shown += [*JOB_KIND_LABELS.values(), *JOB_KIND_HELP.values(), *JOB_STEP_LABELS.values(), *JOB_STEP_HELP.values(),
              *JOB_STATUS_HELP.values()]
    assert [t for t in shown if "LLM" in t or "pyannote" in t.casefold()] == []
    assert base.summary() == "pela voz: Ana (similaridade 70 %, margem 3 pontos) · pelo contexto: Rodrigo (0,80) “valeu, Rodrigo” aos 00:12"
    assert (JOB_STEP_LABELS["minutes"], JOB_KIND_LABELS[JobKind.LLM], JOB_STEP_LABELS["waiting"]) == ("IA: ata", "IA", "espera a gravação")
