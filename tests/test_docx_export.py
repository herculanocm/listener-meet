"""F5.1 L7, .docx (U-011, A-18, Q4; comportamento 5): o parser puro do Markdown da ata e dos resumos (títulos, listas com
aninhamento, parágrafos, negrito, itálico, código e link como texto, `snake_case` e escapes intactos, delimitador sem par),
a escrita atômica de bytes e o nome "AAAA-MM-DD título.docx", sem o python-docx; com ele (`importorskip`), o documento com
as seções do .md relido pelo próprio python-docx (título, ficha, ata com os títulos no nível 2, resumos, ações, marcadores
e a transcrição com o falante em negrito; texto do usuário sem virar Markdown; idioma pt-BR).
Revisão R9: título longo e caracteres de controle não quebram o .docx (R9-01); o parser não troca caracteres da área privada
do texto e casa o par de ênfase mais curto (R9-05)."""
from __future__ import annotations

import io
from dataclasses import replace

import pytest

from listener.rag import export
from listener.rag.export import ExportAction, ExportLine, ExportMeeting, MdBlock, MdRun

ATA = ("## Contexto\n\nO fundo discutiu o **orçamento** de 2027\ncom a _auditoria_ externa.\n\n## Decisões\n\n"
       "- Aprovar a auditoria [01:10]\n- **Ana** — fechar o contrato _(sem evidência)_\n  - detalhe com snake_case_name\n"
       "    - mais fundo\n- volta ao primeiro nível\n\n1. primeiro\n2) segundo com `código **x**` e [link](http://x)\n")


def _data(minutes: str = ATA) -> ExportMeeting:
    return ExportMeeting(7, "Orçamento 2027", "2026-10-24T14:03:00.000-03:00", 3_900_000, ("Ana — CFO", "Bia"), minutes, "O fundo aprovou.",
                         "", (ExportAction("Mandar a planilha", "Bia", "2026-10-31", "aberta"), ExportAction("Ligar", "", "", "feita")),
                         ((70_000, "auditoria <b>sexta</b>"), (90_000, "")),
                         (ExportLine(0, "Ana — CFO", "Bom dia."), ExportLine(65_000, "Bia", "O *fluxo* de caixa # não é Markdown.")))


def _runs(block: MdBlock) -> list[tuple[str, bool, bool]]:
    return [(r.text, r.bold, r.italic) for r in block.runs]


# ---------------------------------------------------------------- sem o python-docx
def test_parse_markdown_reads_headings_lists_paragraphs_and_emphasis():
    blocks = export.parse_markdown(ATA)
    assert [(b.kind, b.level, b.number) for b in blocks] == [
        ("heading", 2, ""), ("paragraph", 0, ""), ("heading", 2, ""), ("bullet", 0, ""), ("bullet", 0, ""), ("bullet", 1, ""),
        ("bullet", 2, ""), ("bullet", 0, ""), ("number", 0, "1"), ("number", 0, "2")]
    assert _runs(blocks[1]) == [("O fundo discutiu o ", False, False), ("orçamento", True, False), (" de 2027 com a ", False, False),
                                ("auditoria", False, True), (" externa.", False, False)]          # linhas seguidas: um parágrafo
    assert _runs(blocks[4]) == [("Ana", True, False), (" — fechar o contrato ", False, False), ("(sem evidência)", False, True)]
    assert _runs(blocks[5]) == [("detalhe com snake_case_name", False, False)]                        # "_" dentro da palavra
    assert _runs(blocks[9]) == [("segundo com código **x** e link", False, False)]                    # código e link: texto
    nested = export.parse_markdown("# T\n\n* a\n    * b\n  * c\n\ntexto depois\n- novo\n---\n> citação *curta*\n```\n**cru**\n```")
    assert [(b.kind, b.level) for b in nested] == [("heading", 1), ("bullet", 0), ("bullet", 1), ("bullet", 1), ("paragraph", 0),
                                                    ("bullet", 0), ("paragraph", 0), ("paragraph", 0)]
    assert _runs(nested[6]) == [("citação ", False, False), ("curta", False, True)] and _runs(nested[7]) == [("**cru**", False, False)]
    assert export.parse_markdown("") == [] and export.parse_markdown("- —") == [MdBlock("bullet", (MdRun("—"),))]


def test_parse_inline_handles_nesting_escapes_and_unpaired_delimiters():
    assert export.parse_inline("***tudo*** e **negrito _itálico_**") == (MdRun("tudo", True, True), MdRun(" e "),
                                                                         MdRun("negrito ", True), MdRun("itálico", True, True))
    assert export.parse_inline(r"\*literal\* e **sem par") == (MdRun("*literal* e **sem par"),)
    assert export.parse_inline("2 * 3 * 4 e a_b_c") == (MdRun("2 * 3 * 4 e a_b_c"),)
    assert export.parse_inline("__forte__ e _leve_") == (MdRun("forte", True), MdRun(" e "), MdRun("leve", False, True))


def test_parse_inline_keeps_private_characters_and_pairs_the_shortest_emphasis():
    """R9-05: "a ** b ** c" não vira itálico; um caractere da área privada (U+E000 a U+E07F, ou fora do BMP) fica como está,
    também com escapes no mesmo texto; e o par de ênfase é o mais curto: "**a** e **b**" são dois negritos (antes, um só
    "a** e **b")."""
    assert export.parse_inline("a ** b ** c") == (MdRun("a ** b ** c"),) and export.parse_inline("a __ b __ c") == (MdRun("a __ b __ c"),)
    assert export.parse_inline("texto com \ue02a privado") == (MdRun("texto com \ue02a privado"),)
    assert export.parse_inline("\U000f002a e \\*x\\* \U000f0080") == (MdRun("\U000f002a e *x* \U000f0080"),)
    assert export.parse_inline("**a** e **b**") == (MdRun("a", True), MdRun(" e "), MdRun("b", True))
    assert export.parse_inline("*i* e *x*") == (MdRun("i", False, True), MdRun(" e "), MdRun("x", False, True))
    assert export.parse_inline("*a **b** c*") == (MdRun("a ", False, True), MdRun("b", True, True), MdRun(" c", False, True))
    assert export.parse_markdown("Título\n===\n\ntexto")[0] == MdBlock("paragraph", (MdRun("Título ==="),))   # setext: não lido


def test_write_atomic_takes_bytes_and_the_name_takes_the_extension(tmp_path):
    assert export.default_filename(_data(), ".docx") == "2026-10-24 Orçamento 2027.docx"
    assert export.default_filename(_data(), "docx") == "2026-10-24 Orçamento 2027.docx" and export.default_filename(_data()).endswith(".md")
    target = tmp_path / "ata.docx"
    assert export.write_atomic(target, b"PK\x03\x04bytes") == target and target.read_bytes() == b"PK\x03\x04bytes"
    assert export.write_atomic(tmp_path / "t.md", "ç\n").read_bytes() == "ç\n".encode()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ata.docx", "t.md"]


def test_the_docx_writer_is_lazy_and_reports_the_extra(monkeypatch):
    from listener.rag import docx_export

    monkeypatch.setattr(docx_export.importlib.util, "find_spec", lambda name: None)
    assert docx_export.docx_available() is False


# ---------------------------------------------------------------- com o python-docx
def test_the_docx_has_the_sections_of_the_md_with_titles_lists_and_speakers():
    docx = pytest.importorskip("docx")
    from listener.rag import docx_export

    doc = docx.Document(io.BytesIO(docx_export.meeting_docx(_data())))
    paras = [(p.style.name, p.text) for p in doc.paragraphs]
    assert paras[0] == ("Title", "Orçamento 2027")
    assert paras[1:4] == [("Normal", "Data: 24/10/2026 14:03"), ("Normal", "Duração: 1 h 05 min"),
                          ("Normal", "Participantes: Ana — CFO, Bia")]
    assert [t for s, t in paras if s == "Heading 1"] == ["Ata", "Resumo executivo", "Ações", "Marcadores", "Transcrição"]   # Q4
    assert [t for s, t in paras if s == "Heading 2"] == ["Contexto", "Decisões"]                     # os "##" da ata no nível 2
    assert ("List Bullet 2", "detalhe com snake_case_name") in paras and ("List Bullet 3", "mais fundo") in paras
    assert ("List Bullet", "Mandar a planilha · dono: Bia · prazo: 2026-10-31 · aberta") in paras
    assert ("List Bullet", "[01:10] auditoria <b>sexta</b>") in paras and ("List Bullet", "[01:30] (sem nota)") in paras
    numbered = next(p for p in doc.paragraphs if p.text.startswith("1. "))
    assert numbered.text == "1. primeiro" and numbered.paragraph_format.left_indent is not None
    bullet = next(p for p in doc.paragraphs if p.text.startswith("Ana — fechar"))
    assert [(r.text, r.bold, r.italic) for r in bullet.runs] == [("Ana", True, None), (" — fechar o contrato ", None, None),
                                                                  ("(sem evidência)", None, True)]
    line = doc.paragraphs[-1]
    assert [(r.text, r.bold) for r in line.runs] == [("[01:05] ", None), ("Bia", True), (": O *fluxo* de caixa # não é Markdown.", None)]
    assert doc.core_properties.title == "Orçamento 2027" and doc.core_properties.author == "listener-meet"
    lang = doc.styles.element.xpath("w:docDefaults/w:rPrDefault/w:rPr/w:lang")[0]
    assert lang.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val") == "pt-BR"
    edited = docx.Document(io.BytesIO(docx_export.meeting_docx(_data("# Decisões\n\n## Detalhe\n\ntexto"))))
    assert [(p.style.name, p.text) for p in edited.paragraphs if p.style.name.startswith("Heading")][:3] == [
        ("Heading 1", "Ata"), ("Heading 2", "Decisões"), ("Heading 3", "Detalhe")]         # ata editada com "#": também no 2
    empty = docx.Document(io.BytesIO(docx_export.meeting_docx(ExportMeeting(3, "", "", None))))
    assert [p.text for p in empty.paragraphs] == ["Reunião 3"]


@pytest.mark.parametrize(("case", "shown"), [
    ("titulo-256", "x" * 256), ("titulo-x0b", "Atafinal"), ("falante-x01", "[00:00] Ana: oi"), ("ata-x02", "textomais"),
    ("dono-x0b", "Mandar · dono: Bia · aberta")])
def test_text_the_xml_refuses_never_breaks_the_docx(case, shown):
    """R9-01: o título da reunião não tem limite e o texto do usuário pode trazer um caractere de controle (colado de outro
    programa); antes o .docx inteiro falhava ("exceeded 255 char limit", "All strings must be XML compatible"). Agora o
    documento sai, reabre no python-docx, sem o caractere proibido, e a propriedade de título do arquivo fica em 255."""
    docx = pytest.importorskip("docx")
    from listener.rag import docx_export

    base = _data()
    m = {"titulo-256": replace(base, title="x" * 256), "titulo-x0b": replace(base, title="Ata\x0bfinal"),
         "falante-x01": replace(base, transcript=(ExportLine(0, "Ana\x01", "oi"),)),
         "ata-x02": replace(base, minutes_md="## A\n\ntexto\x02mais"),
         "dono-x0b": replace(base, actions=(ExportAction("Mandar", "Bia\x0b", "", "aberta"),))}[case]
    doc = docx.Document(io.BytesIO(docx_export.meeting_docx(m)))
    texts = [p.text for p in doc.paragraphs]
    assert shown in texts and not any(c in t for t in texts for c in "\x01\x02\x0b")
    assert doc.core_properties.title == (m.shown_title.replace("\x0b", ""))[:255]


def test_xml_text_keeps_what_the_xml_accepts():
    from listener.rag.docx_export import _xml_text

    kept = "tab\tquebra\nretorno\r acentos ção, emoji 😀, <b>&amp;</b>, \x7f\x85 \ufdd0 \U0001ffff"
    assert _xml_text(kept) == kept
    assert _xml_text("a\x00b\x08c\x0bd\x0ce\x0ef\x1fg\ud800h\udfffi\ufffej\uffffk") == "abcdefghijk"
