"""Repositório de configurações (tabela `settings`): texto bruto por chave e leitura tipada por `SettingSpec` (M-24).
Também a tabela `providers` (chaves de API em texto aberto no SQLite, CP10): a F2 usa a linha `huggingface` (Q2)."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..config import prompts as prompt_settings
from ..config.defaults import SPECS, SettingSpec
from ..log import get_logger
from .core import Core, _now

log = get_logger("store.settings")


class SettingsRepo:
    def __init__(self, core: Core):
        self.core = core

    def get_setting(self, key: str, default: str | None = None) -> str:
        rows = self.core.q("SELECT value FROM settings WHERE key = ?", (key,))
        if rows:
            return str(rows[0]["value"])
        if default is not None:
            return default
        spec = SPECS.get(key)
        return spec.default_text if spec is not None else ""

    def get[T](self, spec: SettingSpec[T]) -> T:
        """Valor tipado e validado; texto inválido no banco cai no padrão com aviso no log."""
        raw = self.get_setting(spec.key)
        try:
            return spec.value(raw)
        except (ValueError, TypeError) as e:
            log.warning("configuração %s inválida (%r): usando o padrão %r (%s)", spec.key, raw, spec.default, e)
            return spec.default

    def get_int(self, key: str) -> int:
        return int(float(self.get_setting(key)))

    def get_float(self, key: str) -> float:
        return float(self.get_setting(key))

    def set_setting(self, key: str, value: Any, scope: str | None = None) -> None:
        spec = SPECS.get(key)
        scope = scope or (str(spec.scope) if spec is not None else "now")
        before = self.core.q("SELECT value FROM settings WHERE key = ?", (key,))
        old = str(before[0]["value"]) if before else None
        self.core.execute("INSERT INTO settings(key, value, scope, updated_at) VALUES (?, ?, ?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value, scope = excluded.scope, "
                          "updated_at = excluded.updated_at", (key, str(value), scope, _now()))
        if old != str(value):                              # quem mudou o quê, para a LLM achar o efeito (só na mudança)
            log.debug("configuração %s: %s -> %s (%s)", key, _shown(key, old), _shown(key, str(value)), scope)

    def all_settings(self) -> dict[str, str]:
        out = {k: s.default_text for k, s in SPECS.items()}
        for r in self.core.q("SELECT key, value FROM settings"):
            out[r["key"]] = r["value"]
        return out

    def settings_with_prefix(self, prefix: str) -> dict[str, str]:
        """Snapshot das chaves de um grupo (`pipeline.`) com os padrões preenchidos: vai para `config_json` do job."""
        return {k: v for k, v in self.all_settings().items() if k.startswith(prefix)}

    # ---------------------------------------------------------------- providers
    def get_provider(self, provider_id: str) -> dict[str, Any] | None:
        rows = self.core.q("SELECT * FROM providers WHERE id = ?", (provider_id,))
        return dict(rows[0]) if rows else None

    def upsert_provider(self, provider_id: str, kind: str, api_key: str | None = None, model: str | None = None,
                        params: str | None = None, clear_key: bool = False) -> None:
        """Cria ou atualiza só o que foi passado (F3A-07: antes zerava `model` e `params` ao salvar o token HF).
        `api_key` vazia ou None com `clear_key` apaga a chave; sem `clear_key`, None mantém a atual."""
        key = api_key if (api_key or clear_key) else None
        log.info("provedor %s: chave %s%s%s", provider_id, "apagada" if clear_key and not api_key else
                 ("definida" if api_key else "mantida"), "; modelo trocado" if model is not None else "",
                 "; parâmetros trocados" if params is not None else "")
        self.core.execute("INSERT INTO providers(id, kind, api_key, model, params, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
                          "ON CONFLICT(id) DO UPDATE SET kind = excluded.kind, "
                          "api_key = CASE WHEN ? THEN excluded.api_key ELSE COALESCE(excluded.api_key, api_key) END, "
                          "model = COALESCE(excluded.model, model), params = COALESCE(excluded.params, params), "
                          "updated_at = excluded.updated_at",
                          (provider_id, kind, key, model, params, _now(), int(bool(clear_key))))

    def provider_key(self, provider_id: str) -> str:
        p = self.get_provider(provider_id)
        return str(p.get("api_key") or "") if p else ""


SECRET_HINTS = ("key", "token", "secret", "password", "senha", "ics_url", "local_json_path")
FREE_TEXT_HINTS = ("glossary", "notes", "participants", "title", "memo")   # R-04: texto livre pode ter nome de pessoa (F5.20: o memorando)
DEVICE_NAME_HINTS = ("device_name",)     # F5.3 (A-22, R-05): o nome do aparelho ("AirPods de Fulano") e o id `name:<nome>`
SHOWN_MAX = 80


def _shown(key: str, value: str | None) -> str:
    """O valor de uma configuração para o log: nunca o de uma chave ou token, nem texto livre (o glossário tem nomes: só o
    tamanho), nem credencial numa URL (o proxy `http://user:senha@host`); longo, cortado (o `rtf_json`). F5.6 L2 (A-46): das
    instruções de um prompt, só o hash."""
    if key.startswith((prompt_settings.PREFIX, "minutes_template.")):
        return prompt_settings.shown(key, value)
    if value is None:
        return "(padrão)"
    low = key.lower()
    if any(h in low for h in SECRET_HINTS):
        return "(oculto)"
    spec = SPECS.get(key)
    if any(h in low for h in FREE_TEXT_HINTS) and (spec is None or isinstance(spec.default, str)):   # o `_enabled` é bool
        return f"(texto com {len(value)} {'caractere' if len(value) == 1 else 'caracteres'})"
    if any(h in low for h in DEVICE_NAME_HINTS) or value.startswith("name:"):
        return "(nome de aparelho)"
    value = safe_url(value)
    return value if len(value) <= SHOWN_MAX else value[:SHOWN_MAX] + "…"


def safe_url(value: str) -> str:
    """A URL sem usuário e senha (`http://***@proxy:8080`); o que não é URL volta igual e a ilegível não vai ao log."""
    if "://" not in value or "@" not in value:
        return value
    try:
        parts = urlsplit(value)
        port = parts.port                                # levanta com porta que não é número
    except ValueError:
        return "(URL ilegível)"
    if not (parts.username or parts.password):
        return value
    host = parts.hostname or ""
    host = f"[{host}]" if ":" in host else host          # IPv6
    return urlunsplit((parts.scheme, f"***@{host}" + (f":{port}" if port else ""), parts.path, parts.query, ""))
