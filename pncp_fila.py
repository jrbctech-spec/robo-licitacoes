"""Fila durável para as consultas nacionais existentes; sem chamadas externas próprias."""
import json
import logging
import os
import tempfile
import time
from email.utils import parsedate_to_datetime
from pathlib import Path

log = logging.getLogger(__name__)


class ConsultaFalhou(Exception):
    def __init__(self, message, *, rate_limit=False, retry_after=0):
        super().__init__(message)
        self.rate_limit = rate_limit
        self.retry_after = retry_after


def retry_after_seconds(value, now=None):
    """Retry-After aceita segundos inteiros ou uma data HTTP."""
    now = time.time() if now is None else now
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - now)
        except (ValueError, TypeError, OverflowError):
            return 0


def save_atomic(path, state):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(state, out, ensure_ascii=False, indent=2, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


REFRESH_NORMAL = 3600
REFRESH_MAX = 10800


def new_round(queries):
    return {
        "version": 2, "global_until": 0,
        "queries": [{"termo": t, "modalidade": m, "nome": n,
                     "last_success": None, "last_attempt": None,
                     "attempts": 0, "next_at": 0, "error": None,
                     "seen": []} for t, m, n in queries],
    }


def load_state(path, queries):
    path = Path(path)
    if not path.exists():
        return new_round(queries)
    # Estado inválido não pode virar uma rodada nova silenciosamente.
    state = json.loads(path.read_text(encoding="utf-8"))
    if state.get("version") != 2 or not isinstance(state.get("queries"), list):
        raise ValueError("Fila PNCP incompatível; preservar arquivo e revisar.")
    # Preserva a fila de todos os pares já registrados; incorpora novos pares.
    existing = {(q["termo"], q["modalidade"]) for q in state["queries"]}
    state["queries"].extend(q for q in new_round(queries)["queries"]
                            if (q["termo"], q["modalidade"]) not in existing)
    return state


def stable_id(item):
    number = item.get("numeroControlePNCP") or item.get("numero_controle_pncp")
    if number:
        return str(number)
    cnpj = item.get("cnpjOrgao") or item.get("orgao_cnpj") or item.get("cnpj") or (item.get("orgaoEntidade") or {}).get("cnpj")
    ano = item.get("anoCompra") or item.get("ano")
    seq = item.get("sequencialCompra") or item.get("sequencial") or item.get("numero_sequencial")
    if cnpj and ano and seq:
        return f"{cnpj}-{ano}-{seq}"
    return None


def execute_round(path, queries, search, process, *, clock=time.time, sleep=time.sleep):
    """Máximo de um GET por par/execução, com recuperação e atualização justa."""
    state = load_state(path, queries)
    save_atomic(path, state)
    attempted = 0
    seen_this_run = set()
    start = clock()

    def pending(q, now):
        return (q["last_success"] is None or q["error"] is not None
                or bool(q["seen"]) or now - q["last_success"] >= REFRESH_MAX)

    recovering = any(pending(q, start) for q in state["queries"])
    # Durante recuperação, consultas saudáveis continuam sendo atualizadas
    # no máximo a cada 3h; em situação normal, no intervalo horário original.
    refresh = REFRESH_MAX if recovering else REFRESH_NORMAL
    ordered = sorted(state["queries"],
                     key=lambda q: (not pending(q, start),
                                    q["last_success"] if q["last_success"] is not None else -1))
    for query in ordered:
        if attempted >= len(queries) or clock() < state["global_until"]:
            break
        if clock() < query["next_at"]:
            continue
        if not pending(query, clock()) and clock() - query["last_success"] < refresh:
            continue
        query["attempts"] += 1
        query["last_attempt"] = clock()
        # Se o processo for interrompido antes do checkpoint final, a consulta
        # permanece pendente e seus IDs já processados são preservados.
        query["error"] = "Execução interrompida/sem confirmação"
        save_atomic(path, state)
        attempted += 1
        seen = set(query["seen"])
        try:
            items = search(query["termo"], query["modalidade"])
            for item in items:
                key = stable_id(item)
                if key and (key in seen or key in seen_this_run):
                    continue
                process(item, query["termo"], query["nome"])
                if key:
                    seen.add(key)
                    seen_this_run.add(key)
                    query["seen"] = sorted(seen)
                    save_atomic(path, state)
            # O checkpoint de IDs serve SOMENTE à tentativa interrompida;
            # buscas futuras legítimas podem atualizar o mesmo edital.
            query.update(last_success=clock(), attempts=0, next_at=0, error=None, seen=[])
        except Exception as exc:
            delay = min(3600, 60 * 2 ** min(6, query["attempts"] - 1))
            if isinstance(exc, ConsultaFalhou):
                delay = max(delay, exc.retry_after)
                if exc.rate_limit:
                    state["global_until"] = clock() + delay
            query.update(next_at=clock() + delay, error=type(exc).__name__ + ": " + str(exc)[:200])
            log.warning("Consulta PNCP pendente (%s / %s): %s", query["termo"], query["modalidade"], query["error"])
        save_atomic(path, state)
        sleep(1.5)
    now = clock()
    done = sum(not pending(q, now) for q in state["queries"])
    total = len(state["queries"])
    for q in state["queries"]:
        if pending(q, now):
            age = None if q["last_success"] is None else round(now - q["last_success"])
            log.warning("Cobertura incompleta: %s / %s, idade_s=%s, erro=%s, próxima tentativa=%s",
                        q["termo"], q["modalidade"], age, q["error"] or "atrasada", q["next_at"])
    return {"ok": done, "pendentes": total - done, "total": total,
            "tentadas_agora": attempted, "rate_limited": now < state["global_until"]}
