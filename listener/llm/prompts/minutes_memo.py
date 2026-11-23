"""F6.2 (D-124, U-195): o memorando do estilo de ata, ações e títulos que o usuário prefere, refeito a partir de edições
humanas recentes (atas editadas, ações descartadas e títulos alterados). Sai um texto curto só sobre estilo, estrutura,
tom e anti-padrões (nunca nomes próprios, valores ou fatos das reuniões), que a página Prompts mostra editável e com
"Limpar". Global, sem reunião: usa o idioma padrão do app. As instruções são do usuário; o contrato e o esquema ficam (CP2)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..types import Message, Role
from .common import language_instruction, system_text, user

PROMPT_VERSION = "1.0"
MAX_MEMO = 600

SCHEMA: dict = {"type": "object", "additionalProperties": False, "required": ["memo"],
                "properties": {"memo": {"type": "string", "maxLength": MAX_MEMO}}}
INSTRUCTIONS = ("Descreva como esta pessoa prefere as atas, ações e títulos das reuniões: estrutura, tom, nível de detalhe, "
                "tipo de ação indesejada e estilo de título.")
CONTRACT = ("O pedido traz o memorando atual (ou nenhum) e sinais recentes de edições humanas: trechos de atas editadas "
            "(antes e depois), ações descartadas e títulos alterados. Devolva 'memo' com até "
            f"{MAX_MEMO} caracteres, apenas sobre preferências de estilo, estrutura, tom, nível de detalhe, tipo de ação "
            "indesejada e estilo de título: nunca copie nomes próprios, números, valores, datas ou fatos específicos das "
            "reuniões. Comece pelo que mais importa; se os sinais se contradizem, prevalecem os mais recentes; o memorando "
            "atual só muda no que as edições novas justificam.")


@dataclass(frozen=True, slots=True)
class MinutesMemoCtx:
    current: str | None                                # o memorando atual (vazio na primeira vez)
    edited_minutes: Sequence[tuple[str, str]] = ()     # pares (antes, depois) de atas editadas
    discarded_actions: Sequence[str] = ()              # ações descartadas pelo usuário
    edited_titles: Sequence[tuple[str, str]] = ()      # pares (title_llm, title) alterados pelo usuário
    output_language: str = "pt-BR"


def build(ctx: MinutesMemoCtx, instructions: str | None = None) -> tuple[Message, ...]:
    text = system_text(INSTRUCTIONS, CONTRACT, instructions, ctx.output_language)
    cur = (ctx.current or "").strip()
    current = f"Memorando atual:\n{cur}" if cur else "Memorando atual: nenhum"
    edited = ("Atas editadas (mais recentes primeiro):\n"
              + "\n".join(f"- Antes: {before}\n  Depois: {after}" for before, after in ctx.edited_minutes)
              if ctx.edited_minutes else "Atas editadas: nenhuma")
    discarded = ("Ações descartadas:\n" + "\n".join(f"- {a}" for a in ctx.discarded_actions)
                 if ctx.discarded_actions else "Ações descartadas: nenhuma")
    titles = ("Títulos editados (antes -> depois):\n"
              + "\n".join(f"- {before} -> {after}" for before, after in ctx.edited_titles)
              if ctx.edited_titles else "Títulos editados: nenhum")
    return (Message(Role.SYSTEM, f"{text}\n{language_instruction(ctx.output_language)}"),
            user(current, edited, discarded, titles))


__all__ = ["CONTRACT", "INSTRUCTIONS", "MAX_MEMO", "PROMPT_VERSION", "SCHEMA", "MinutesMemoCtx", "build"]
