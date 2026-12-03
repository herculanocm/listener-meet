"""listener-meet — gravador de reuniões com identificação por perfil de voz (código aberto).

Regras de trabalho: AGENTS.md.
Pacotes: platform/ (tudo que depende do sistema operacional), capture/ (gravação em dois canais),
store/ (SQLite), service/ (serviço local HTTP/SSE), config/ (ponteiro do banco e padrões), model.py (estados), pipeline/ e llm/.
A versão mora só aqui; o `pyproject.toml` lê daqui (`dynamic`).
"""
__version__ = "0.29.0"
