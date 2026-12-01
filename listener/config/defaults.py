"""Tabela única das configurações (CP8; F1.2 M-24, absorve M-08): chave, padrão, escopo, rótulo, parser e faixa válida.
`scope` NOW aplica na hora; NEXT_RECORDING só na próxima gravação. Uma validação serve ao diálogo e ao gravador.
Atalhos: ctrl+alt+shift+letra (F1.1 A1): não colidem com Teams, Zoom, Meet, Chrome nem Edge; ctrl+alt sozinho é AltGr."""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

from ..model import SettingScope
from .language import DEFAULT as DEFAULT_LANGUAGE, LANGUAGES

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
THEME_MODES = ("system", "light", "dark")                    # F6 (U-014): sistema (padrão), claro ou escuro manual
WHISPER_MODELS = ("large-v3-turbo", "small", "medium")       # F2 Q4: turbo padrão
TRANSCRIBERS = ("whisper", "llm")                            # F3 item 9: "llm" habilitado quando o modelo rápido tem áudio
HF_PROVIDER_ID = "huggingface"
LIVE_MODELS = ("small", "base")                              # F4 Q4: `small` padrão, `base` na degradação
# F5.15: os padrões das referências de voz medidos no L0 (o corte, o teto e a variante do limiar), num lugar só. Moram aqui e
# não em `store/profiles.py` (que os reexporta) porque o `store` importa o `config`: o contrário seria import circular
REF_COS, MAX_REFS, THRESHOLD_VARIANT = 0.80, 5, "P"
EMBEDDING_BATCH = 8      # F5.18 (PF-03): trechos por lote dos embeddings da diarização (24 pares até o PF-04; D-097)


@dataclass(frozen=True, slots=True)
class SettingSpec[T]:
    key: str
    default: T
    scope: SettingScope
    label: str
    parse: Callable[[str], T]
    low: float | None = None            # faixa numérica inclusiva
    high: float | None = None
    choices: frozenset[T] | None = None  # valores aceitos (taxas de amostragem, níveis de log)
    phase: str = "F1"
    internal: bool = False               # escrita pelo app, não pelo usuário: fora do diálogo de configurações
    advanced: bool = False               # F5.11 (A-34): no grupo "Avançado" da página, fechado por padrão (segue editável, CP8)

    @property
    def default_text(self) -> str:
        return str(self.default)

    def value(self, raw: str) -> T:
        """Converte o texto salvo; `ValueError` quando não é do tipo ou está fora da faixa."""
        v = self.parse(raw.strip())
        if self.choices is not None and v not in self.choices:
            raise ValueError(f"valor fora das opções {sorted(self.choices)}: {raw!r}")   # type: ignore[type-var]
        if isinstance(v, int | float) and not isinstance(v, bool):
            if self.low is not None and v < self.low:
                raise ValueError(f"abaixo do mínimo {self.low:g}: {raw!r}")
            if self.high is not None and v > self.high:
                raise ValueError(f"acima do máximo {self.high:g}: {raw!r}")
        return v

    def error(self, raw: str) -> str | None:
        """Mensagem de erro em PT-BR ou None quando o texto é válido (usada pelo diálogo e pelo gravador)."""
        try:
            self.value(raw)
        except (ValueError, TypeError) as e:
            return f"{self.label}: {e}"
        return None


def _text(s: str) -> str:
    return s


def _upper(s: str) -> str:
    return s.upper()


def _bool(s: str) -> bool:
    low = s.strip().lower()
    if low in ("1", "true", "sim", "yes", "on"):
        return True
    if low in ("0", "false", "não", "nao", "no", "off", ""):
        return False
    raise ValueError(f"esperava sim ou não: {s!r}")


def _default_threads() -> int:
    return max(1, (os.cpu_count() or 2) - 2)


_NOW, _NEXT = SettingScope.NOW, SettingScope.NEXT_RECORDING
_RATES = frozenset({8000, 16000, 22050, 24000, 32000, 44100, 48000})
_MIC_RATES = frozenset({8000, 16000, 32000, 44100, 48000})

SPECS: dict[str, SettingSpec] = {s.key: s for s in (
    # F5.3 (U-044, A-03): o idioma padrão das reuniões novas e do chat sobre todas; no grupo "Idioma e avisos", montado à
    # mão (o combo grava o código). Substitui o `llm.output_language` da F3, que só mudava a saída da LLM
    SettingSpec("app.language", DEFAULT_LANGUAGE, _NOW, "Idioma padrão", _text, choices=frozenset(LANGUAGES), phase="F5.3"),
    SettingSpec("capture.chunk_seconds", 60.0, _NEXT, "Duração do pedaço de áudio (s)", float, low=5, high=600),
    SettingSpec("capture.target_rate", 16000, _NEXT, "Taxa de amostragem gravada (Hz)", int, choices=_RATES),
    SettingSpec("capture.mic_rate", 16000, _NEXT, "Taxa do microfone (Hz)", int, choices=_MIC_RATES),
    SettingSpec("capture.silence_rms", 0.004, _NOW, "Limiar de silêncio (RMS, 0 a 1)", float, low=0.0, high=0.5),
    SettingSpec("capture.l_alert_seconds", 15.0, _NOW, "Alerta: microfone mudo após (s)", float, low=1, high=600),
    SettingSpec("capture.r_alert_seconds", 20.0, _NOW, "Alerta: saída muda após (s)", float, low=1, high=600),
    SettingSpec("capture.echo_corr_min", 0.25, _NOW, "Eco: correlação mínima para avisar (0 a 1)", float, low=0.0, high=1.0),
    SettingSpec("hotkeys.start", "ctrl+alt+shift+r", _NOW, "Atalho: iniciar", _text),
    SettingSpec("hotkeys.pause", "ctrl+alt+shift+p", _NOW, "Atalho: pausar/retomar", _text),
    SettingSpec("hotkeys.stop", "ctrl+alt+shift+s", _NOW, "Atalho: parar", _text),
    SettingSpec("hotkeys.mark", "ctrl+alt+shift+m", _NOW, "Atalho: marcador", _text),
    SettingSpec("hotkeys.mute", "ctrl+alt+shift+u", _NOW, "Atalho: mudo", _text),
    SettingSpec("hotkeys.history", "ctrl+alt+shift+h", _NOW, "Atalho: abrir o Histórico (cursor na busca)", _text, phase="F5"),  # U-028
    SettingSpec("hotkeys.suggest", "ctrl+alt+shift+d", _NOW, "Atalho: sugerir o que falar", _text, phase="F5.20"),  # U-153
    SettingSpec("hotkeys.suggest_screen", "ctrl+alt+shift+t", _NOW, "Atalho: sugerir com a tela", _text, phase="F5.21"),  # U-164
    SettingSpec("log.path", "", _NOW, "Arquivo de log", _text),                 # vazio = <pasta do banco>/logs/listener.log
    SettingSpec("log.level", "INFO", _NOW, "Nível de log", _upper, choices=frozenset(LOG_LEVELS)),
    SettingSpec("ui.widget_pos", "", _NOW, "Posição do widget", _text),
    SettingSpec("ui.widget_size", "320x96", _NOW, "Tamanho do widget", _text),
    SettingSpec("ui.live_geometry", "", _NOW, "Posição e tamanho da janela Ao vivo", _text, phase="F4"),     # "x,y,largura,altura"
    SettingSpec("ui.live_on_top", True, _NOW, "Janela Ao vivo sempre visível", _bool, phase="F4"),
    # F5.17 (U-140, U-142, U-146): a bandeja de legendas; "x,y,largura,altura" da aberta, o encosto no widget ("acima,<px>",
    # "abaixo,<px>" ou "solta") e o recolhido valem para a próxima gravação
    SettingSpec("ui.caption_tray_geometry", "", _NOW, "Posição e tamanho da bandeja de legendas", _text, phase="F5.17"),
    SettingSpec("ui.caption_tray_dock", "acima,0", _NOW, "Encosto da bandeja de legendas no widget", _text, phase="F5.17"),
    SettingSpec("ui.caption_tray_collapsed", False, _NOW, "Bandeja de legendas recolhida", _bool, phase="F5.17"),
    SettingSpec("ui.history_geometry", "", _NOW, "Posição e tamanho da janela Histórico", _text, phase="F5"),     # "x,y,largura,altura"
    SettingSpec("ui.meeting_geometry", "", _NOW, "Posição e tamanho da janela da reunião", _text, phase="F5"),
    SettingSpec("ui.history_filters", "{}", _NOW, "Filtros do Histórico (pessoa e período)", _text, phase="F5", internal=True),
    # F5.3 (U-048): quanto o aviso do app fica no canto da tela (o mouse em cima segura); 0 volta ao balão da bandeja. No grupo
    # "Idioma e avisos", montado à mão
    SettingSpec("ui.toast_seconds", 6, _NOW, "Aviso some em (s)", int, low=0, high=60, phase="F5.3"),
    # F6 (U-014, U-200): tema manual (Sistema, Claro, Escuro) e velocidade padrão do player; valem na hora
    SettingSpec("ui.theme", "system", _NOW, "Tema da interface", _text, choices=frozenset(THEME_MODES), phase="F6"),
    SettingSpec("ui.playback_rate", 1.0, _NOW, "Velocidade do player", float, low=0.5, high=3.0, phase="F6"),
    # F6.3 (Contrato 15, D-128): proporção do painel da reunião (1F.2) e estado manual da sidebar (U-209)
    SettingSpec("ui.meeting_split", 0.58, _NOW, "Proporção do painel da reunião", float, low=0.35, high=0.75, phase="F6.3"),
    SettingSpec("ui.sidebar_collapsed", False, _NOW, "Barra lateral recolhida", _bool, phase="F6.3"),
    # F5.7 (U-094): o aviso de reunião sem gravação, no cartão "Reunião sem gravação" da página "Idioma e avisos" (vale na
    # hora). `detect.apps`: os apps acrescentados (vazio = só a lista de fábrica da plataforma); `detect.off`: os que nunca
    # avisam (desmarcados ou "Não avisar para o X" da bandeja); executáveis separados por vírgula
    SettingSpec("detect.enabled", True, _NOW, "Avisar quando um app de reunião tocar áudio sem gravação", _bool, phase="F5.7"),
    SettingSpec("detect.seconds", 8, _NOW, "Avisar depois de", int, low=3, high=120, phase="F5.7"),
    SettingSpec("detect.remind", True, _NOW, "Lembrar uma vez, 2 min depois, se o aviso passar sem clique", _bool, phase="F5.7"),
    SettingSpec("detect.apps", "", _NOW, "Apps de reunião acrescentados", _text, phase="F5.7"),
    SettingSpec("detect.off", "", _NOW, "Apps que nunca avisam", _text, phase="F5.7"),
    SettingSpec("detect.other_apps", True, _NOW, "Também outros apps que usam o microfone com som (20 s)", _bool, phase="F5.7"),
    SettingSpec("warmup.last_preset_id", "", _NOW, "Último preset", _text),
    SettingSpec("warmup.last_mic_device_id", "", _NOW, "Último microfone (id)", _text),
    SettingSpec("warmup.last_mic_device_name", "", _NOW, "Último microfone (nome)", _text),
    SettingSpec("warmup.last_source_kind", "system", _NOW, "Última fonte (tipo)", _text),
    SettingSpec("warmup.last_source_exe", "", _NOW, "Última fonte (executável)", _text),
    SettingSpec("warmup.last_output_id", "", _NOW, "Última saída do sistema inteiro (id; vazio = a padrão)", _text, phase="F5.3"),
    SettingSpec("warmup.last_in_room", "0", _NOW, "Última sala presencial", _text),
    # F2 (item 16): o worker lê o snapshot no claim ("vale para o próximo job"); o app lê a pausa e a estimativa
    SettingSpec("pipeline.transcriber", "whisper", _NOW, "Transcritor", _text, choices=frozenset(TRANSCRIBERS), phase="F2"),
    SettingSpec("pipeline.whisper_model", "large-v3-turbo", _NOW, "Modelo do Whisper", _text, choices=frozenset(WHISPER_MODELS),
                phase="F2"),
    SettingSpec("pipeline.whisper_hq", False, _NOW, "Alta precisão (wav2vec2, mais lento)", _bool, phase="F2", advanced=True),
    SettingSpec("pipeline.glossary", "", _NOW, "Glossário (termos e nomes, separados por vírgula)", _text, phase="F2"),
    SettingSpec("pipeline.threshold", 0.60, _NOW, "Limiar de identificação (0,45 a 0,75)", float, low=0.45, high=0.75, phase="F2",
                advanced=True),
    SettingSpec("pipeline.margin", 0.05, _NOW, "Margem entre os dois melhores perfis (0,01 a 0,20)", float, low=0.01, high=0.20,
                phase="F2", advanced=True),
    # F5.15 (item 8): as referências de voz; o worker lê no próximo job, o ao vivo na próxima gravação e a revisão a cada ação
    SettingSpec("pipeline.ref_cos", REF_COS, _NOW, "Semelhança para juntar amostras numa referência de voz (0,60 a 0,95)", float,
                low=0.60, high=0.95, phase="F5.15", advanced=True),
    SettingSpec("pipeline.max_refs", MAX_REFS, _NOW, "Referências de voz por pessoa (1 a 10)", int, low=1, high=10, phase="F5.15",
                advanced=True),
    SettingSpec("pipeline.models_dir", "", _NOW, "Pasta dos modelos (vazio = pasta padrão do sistema)", _text, phase="F2",
                advanced=True),
    SettingSpec("pipeline.torch_threads", _default_threads(), _NOW, "Threads de CPU do processamento", int, low=1, high=64, phase="F2",
                advanced=True),
    SettingSpec("pipeline.auto_start", True, _NOW, "Processar sozinho ao parar a gravação", _bool, phase="F2"),
    SettingSpec("pipeline.pause_on_record", True, _NOW, "Pausar a fila enquanto grava", _bool, phase="F2"),
    SettingSpec("pipeline.diar_window_s", 1200, _NOW, "Janela da separação de vozes (s)", int, low=300, high=7200, phase="F2",
                advanced=True),
    SettingSpec("pipeline.whisper_window_s", 600, _NOW, "Janela da transcrição (s)", int, low=60, high=1800, phase="F2",
                advanced=True),
    # F5.18 (PF-03): o lote dos embeddings da separação de vozes, em trechos (o pyannote conta pares trecho x falante: o adaptador
    # multiplica pelos falantes locais, 3 no community-1); menos memória por lote, vazão quase igual; vale no próximo job
    SettingSpec("pipeline.embedding_batch", EMBEDDING_BATCH, _NOW, "Lote dos embeddings da separação de vozes (trechos)", int, low=4,
                high=32, phase="F5.18", advanced=True),
    SettingSpec("pipeline.echo_gate", True, _NOW, "Ignorar no microfone o eco da reunião (sem headset)", _bool, phase="F5.18",
                advanced=True),                                       # PF-07: o gate de eco do L no pesado, fora da sala presencial
    SettingSpec("pipeline.paused_until", "", _NOW, "Fila pausada até (lease da gravação)", _text, phase="F2", internal=True),
    SettingSpec("pipeline.paused_manual", False, _NOW, "Fila pausada pelo usuário", _bool, phase="F2", internal=True),
    SettingSpec("pipeline.rtf_json", "{}", _NOW, "Velocidade medida por etapa (estimativa)", _text, phase="F2", internal=True),
    # F3 (item 12): camada de LLM; o job `llm` grava o snapshot em `config_json` (nunca a chave)
    # F5.6 (A-20): só o núcleo (identidade, título, transcrição revisada); ata e resumo só a pedido, com ela ligada ou não
    SettingSpec("llm.auto_tasks", True, _NOW, "Gerar identidade, título e transcrição revisada ao processar", _bool, phase="F3"),
    SettingSpec("llm.cost_alert_usd", 2.0, _NOW, "Alerta de custo por reunião (US$)", float, low=0.0, high=1000.0, phase="F3"),
    SettingSpec("llm.max_parallel", 2, _NOW, "Chamadas simultâneas à LLM", int, low=1, high=8, phase="F3"),
    SettingSpec("llm.audio_second_opinion", False, _NOW, "Segunda opinião por áudio na identidade (envia voz)", _bool, phase="F3"),
    SettingSpec("llm.glossary_enabled", True, _NOW, "Glossário pela LLM no warm-up", _bool, phase="F3"),
    SettingSpec("llm.store_payloads", True, _NOW, "Guardar pedido e resposta de cada chamada (comprimidos)", _bool, phase="F3"),
    SettingSpec("llm.proxy_url", "", _NOW, "Proxy HTTP(S) (vazio = o do sistema)", _text, phase="F3"),
    SettingSpec("llm.ca_bundle", "", _NOW, "Certificado raiz PEM (vazio = padrão)", _text, phase="F3"),
    SettingSpec("llm.system_certs", True, _NOW, "Aceitar certificados do sistema (truststore)", _bool, phase="F3"),
    # F5.6 L1b (U-089, A-19, A-47): a última escolha das caixas "Gerar ata e ações" e "Gerar resumo" (ao parar e na troca de
    # idioma), fora do preset; espécies separadas por vírgula, vazio = nenhuma (o padrão da primeira vez)
    SettingSpec("llm.ask_last", "", _NOW, "Última escolha de ata e resumo ao parar a gravação", _text, phase="F5.6", internal=True),
    # F4 (item 10): grupo "Ao vivo"; vale na próxima gravação, salvo o intervalo do resumo parcial, que vale em uso (CP8)
    SettingSpec("live.enabled", False, _NEXT, "Legenda ao vivo ligada (padrão do warm-up)", _bool, phase="F4"),  # D-129
    SettingSpec("live.names", True, _NEXT, "Nomes ao vivo (padrão do warm-up)", _bool, phase="F4"),
    SettingSpec("live.model", "small", _NEXT, "Modelo da legenda ao vivo", _text, choices=frozenset(LIVE_MODELS), phase="F4"),
    SettingSpec("live.threads", 2, _NEXT, "Threads de CPU da legenda ao vivo", int, low=1, high=8, phase="F4"),
    SettingSpec("live.summary_interval_min", 5, _NOW, "Intervalo do resumo parcial (min; 0 desliga)", int, low=0, high=60,
                phase="F4"),                                   # 0: sem o custo do parcial, a ata segue (desvio do orquestrador, L5)
    # F5.17 (U-140): a legenda numa bandeja própria, como chat; com ela, a linha do widget sai (a `live.in_widget` vale sem ela)
    SettingSpec("live.caption_tray", True, _NEXT, "Bandeja de legendas ao gravar (como chat, fora do widget)", _bool,
                phase="F5.17"),
    SettingSpec("live.in_widget", True, _NEXT, "Última legenda no widget (com a bandeja desligada)", _bool, phase="F4"),
    # F5.6 (A-21, P-06): o resumo parcial automático é escolha da gravação (fora do preset); "Atualizar resumo agora" vale sempre
    SettingSpec("live.partial", False, _NEXT, "Resumo parcial automático (padrão do \"Antes de gravar\")", _bool, phase="F5.6"),
    # F5.20: as sugestões ao vivo do que falar (grupo "Sugestões" na página Ao vivo). Valem em uso (CP8, pergunta 13), salvo o
    # dossiê, montado ao começar a gravar; as três internas são o memorando do que o usuário prefere (U-158) e quando saiu
    SettingSpec("suggest.enabled", True, _NOW, "Sugestões ao vivo (o botão Sugerir na bandeja de legendas e no widget)", _bool,
                phase="F5.20"),
    SettingSpec("suggest.learn", True, _NOW, "Aprender com as avaliações (o memorando do que você prefere)", _bool, phase="F5.20"),
    SettingSpec("suggest.options", 3, _NOW, "Opções por sugestão", int, low=2, high=4, phase="F5.20"),
    SettingSpec("suggest.window_min", 8, _NOW, "Minutos de legenda por pedido, no máximo", int, low=3, high=30, phase="F5.20"),
    SettingSpec("suggest.dossier", True, _NEXT, "Dossiê dos participantes no pedido (ações abertas e últimas reuniões)", _bool,
                phase="F5.20"),
    SettingSpec("suggest.name_hint", True, _NOW, "Destacar o botão quando falarem o seu nome (sem chamar a IA)", _bool, phase="F5.20"),
    # F5.21 (U-164, U-165): a tela nas sugestões; `screen_source` é "auto", "cursor" ou "monitor:<chave>" (A-30)
    SettingSpec("suggest.screen", True, _NOW, "A tela nas sugestões (o print da reunião, só a pedido)", _bool, phase="F5.21"),
    SettingSpec("suggest.screen_source", "auto", _NOW, "Qual tela vai nas sugestões", _text, phase="F5.21"),
    SettingSpec("suggest.screen_keep", True, _NOW, "Guardar uma cópia menor da tela enviada (para ver na reunião)", _bool,
                phase="F5.21"),
    SettingSpec("suggest.screen_consent", "", _NOW, "Os provedores que já receberam a tela", _text, phase="F5.21", internal=True),
    SettingSpec("suggest.memo", "", _NOW, "O que o assistente aprendeu", _text, phase="F5.20", internal=True),
    SettingSpec("suggest.memo_at", "", _NOW, "Quando o memorando foi refeito", _text, phase="F5.20", internal=True),
    SettingSpec("suggest.memo_ratings", 0, _NOW, "Avaliações usadas no último memorando", int, low=0, phase="F5.20", internal=True),
    # F6.2 (D-124, U-195): aprendizado de estilo da ata com edições humanas (espelha `suggest.memo`)
    SettingSpec("minutes.learn", True, _NOW, "Aprender estilo da ata com suas edições", _bool, phase="F6.2"),
    SettingSpec("minutes.memo", "", _NOW, "Memorando de estilo da ata", _text, phase="F6.2", internal=True),
    SettingSpec("minutes.memo_at", "", _NOW, "Data da última atualização do memorando da ata", _text, phase="F6.2", internal=True),
    SettingSpec("minutes.memo_edits", 0, _NOW, "Edições usadas no memorando da ata", int, low=0, phase="F6.2", internal=True),
    # F5.27: a gravação da tela (CP8: a taxa e a resolução valem a partir do próximo pedaço, mesmo gravando); `monitor` é a
    # chave do último monitor escolhido no "Antes de gravar", escrita pelo app
    SettingSpec("screen_rec.fps", 1, _NOW, "Quadros por segundo da tela gravada (1 a 5)", int, low=1, high=5, phase="F5.27"),
    SettingSpec("screen_rec.max_side", 1920, _NOW, "Lado maior da tela gravada (px, 960 a 3840)", int, low=960, high=3840,
                phase="F5.27"),
    SettingSpec("screen_rec.monitor", "", _NOW, "Último monitor escolhido para gravar a tela", _text, phase="F5.27", internal=True),
    # F5 (Dados): grupo "Busca" (a tela é do L5). `rag.auto_index` = vetores automáticos (o custo dos embeddings, Q1):
    # desligado, os jobs `index` continuam e gravam trechos e FTS (locais e grátis), só os vetores ficam de fora, salvo no
    # "reindexar" (pedido forçado). F5.1 (A-05): o embedder local não tem custo, logo o rótulo só fala de custo nos pagos;
    # sem `rag.local_model` (um modelo local só)
    SettingSpec("rag.auto_index", True, _NOW, "Vetores automáticos da busca por sentido (custo só nos pagos)", _bool, phase="F5"),
    SettingSpec("rag.top_k", 12, _NOW, "Trechos por pergunta no chat sobre todas as reuniões (4 a 30)", int, low=4, high=30,
                phase="F5"),
    SettingSpec("rag.max_per_meeting", 3, _NOW, "Trechos por reunião no chat sobre todas as reuniões (1 a 10)", int, low=1, high=10,
                phase="F5"),
    # F5.18 (PF-19): o contador da versão do índice da busca, incrementado por quem cria ou remove vetores (`RagRepo.bump_version`);
    # o cache das assinaturas do app o compara em vez de contar o índice a cada busca
    SettingSpec("rag.vector_version", 0, _NOW, "Versão dos vetores da busca (interno)", int, phase="F5.18", internal=True),
    # F5.10: "Perguntar à base" (cartão próprio na página Busca). As três guardas não limitam o raciocínio: só cortam o caso
    # patológico (custo, tempo e laço); a de custo fica inativa sem preço cadastrado
    SettingSpec("rag.sql_strong", False, _NOW, "Usar o modelo forte nas consultas (mais caro)", _bool, phase="F5.10"),
    SettingSpec("rag.sql_max_rows", 200, _NOW, "Linhas de cada consulta que voltam à LLM (20 a 1.000)", int, low=20, high=1000,
                phase="F5.10"),
    SettingSpec("rag.sql_timeout_s", 3, _NOW, "Prazo de cada consulta (s, 1 a 30)", int, low=1, high=30, phase="F5.10"),
    SettingSpec("rag.sql_max_cost_usd", 0.10, _NOW, "Guarda de custo por pergunta (US$)", float, low=0.01, high=10.0, phase="F5.10"),
    SettingSpec("rag.sql_max_minutes", 3, _NOW, "Guarda de tempo por pergunta (min)", int, low=1, high=30, phase="F5.10"),
    SettingSpec("rag.sql_max_rounds", 30, _NOW, "Guarda de rodadas por pergunta (contra laço)", int, low=5, high=100,
                phase="F5.10"),
    # F5.12 (U-127): o convite para apoiar. `donate.enabled` na página Sobre (CP8: desliga tudo); as outras, o app escreve: a
    # data a partir da qual o convite pode voltar (ISO com o fuso; vazio = sem espera), quantas vezes ele apareceu e quando o
    # apoio foi informado ("Já doei" e "Pronto, doei"). Só crescem (CP3)
    SettingSpec("donate.enabled", True, _NOW, "Mostrar o convite para apoiar de vez em quando", _bool, phase="F5.12"),
    SettingSpec("donate.next_at", "", _NOW, "Convite para apoiar: pode voltar a partir de", _text, phase="F5.12", internal=True),
    SettingSpec("donate.shown", 0, _NOW, "Convite para apoiar: vezes que apareceu", int, low=0, phase="F5.12", internal=True),
    SettingSpec("donate.donated_at", "", _NOW, "Convite para apoiar: apoio informado em", _text, phase="F5.12", internal=True),
)}

CAPTURE_KEYS = tuple(k for k in SPECS if k.startswith("capture."))
HOTKEY_KEYS = tuple(k for k in SPECS if k.startswith("hotkeys."))
PIPELINE_KEYS = tuple(k for k, s in SPECS.items() if k.startswith("pipeline.") and not s.internal)
LLM_KEYS = tuple(k for k, s in SPECS.items() if k.startswith("llm.") and not s.internal)
LIVE_KEYS = tuple(k for k, s in SPECS.items() if k.startswith("live.") and not s.internal)
SUGGEST_KEYS = tuple(k for k, s in SPECS.items() if k.startswith("suggest.") and not s.internal)   # F5.20: o grupo "Sugestões"
RAG_KEYS = tuple(k for k, s in SPECS.items() if k.startswith("rag.") and not k.startswith("rag.sql_") and not s.internal)
RAG_SQL_KEYS = tuple(k for k, s in SPECS.items() if k.startswith("rag.sql_") and not s.internal)     # F5.10: "Perguntar à base"

# Vistas derivadas para quem só precisa do texto padrão, do escopo ou do rótulo
DEFAULTS: dict[str, tuple[str, str]] = {k: (s.default_text, str(s.scope)) for k, s in SPECS.items()}
LABELS: dict[str, str] = {k: s.label for k, s in SPECS.items()}


def validate_setting(key: str, raw: str) -> str | None:
    """Erro (texto) ou None. Chaves desconhecidas são aceitas sem validação."""
    spec = SPECS.get(key)
    return spec.error(raw) if spec is not None else None
