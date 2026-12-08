"""Prepare evidence for the current Codex chat and save its draft locally."""

import json

from ..storage import ledger
from ..common import canonical, digest
from ..masters import DEFAULT_MASTER
from . import review as evidence_review
from .draft import DraftValidationError, draft_issue
from .workflow import build_input, memo_document, research_payload, unchanged
from ..edgar.sec import cik_number, cutoff_time


MAX_DRAFT_BYTES = 40_000
# Codex hands only a bounded slice of each command's output to the model, so long preparations are paged.
PAGE_BYTES = 16_000


def _size(value):
    return len(json.dumps(value, ensure_ascii=False).encode())


def _text_units(label, text):
    units, current = [], ""
    for line in text.splitlines(keepends=True):
        while len(line.encode()) > PAGE_BYTES:
            cut = len(line)
            while len(line[:cut].encode()) > PAGE_BYTES:
                cut //= 2
            if current:
                units.append(current)
                current = ""
            units.append(line[:cut])
            line = line[cut:]
        if current and len((current + line).encode()) > PAGE_BYTES:
            units.append(current)
            current = ""
        current += line
    if current or not units:
        units.append(current)
    return [(label if len(units) == 1 else f"{label}#{index}", unit) for index, unit in enumerate(units, 1)]


def _units(label, value):
    if _size(value) <= PAGE_BYTES:
        return [(label, value)]
    if isinstance(value, str):
        return _text_units(label, value)
    if isinstance(value, dict):
        return [unit for key, item in value.items() for unit in _units(f"{label}.{key}", item)]
    if isinstance(value, list):
        units, start, group = [], 0, []
        for index, item in enumerate(value):
            if _size(item) > PAGE_BYTES:
                if group:
                    units.append((f"{label}[{start}:{index}]", group))
                units.extend(_units(f"{label}[{index}]", item))
                start, group = index + 1, []
            elif group and _size([*group, item]) > PAGE_BYTES:
                units.append((f"{label}[{start}:{index}]", group))
                start, group = index, [item]
            else:
                group.append(item)
        if group:
            units.append((f"{label}[{start}:{len(value)}]", group))
        return units
    return [(label, value)]


def pages(prepared):
    """Split a prepared research task into ordered pages keyed by the JSON path of each part."""
    packed, current = [], {}
    for label, value in (*_units("instructions", prepared["instructions"]), *_units("research", prepared["research"])):
        if current and _size({**current, label: value}) > PAGE_BYTES:
            packed.append(current)
            current = {}
        current[label] = value
    return [*packed, current] if current else packed


def page(prepared, number):
    """One page of research materials, or of review materials, which carry the review_key and isolation the reviewer
    copies into its result instead of a research_key."""
    parts = pages(prepared)
    if not 1 <= number <= len(parts):
        raise ValueError(f"页码应为 1–{len(parts)}")
    content = parts[number - 1]
    keys = {name: prepared[name] for name in ("research_key", "review_key", "isolation") if name in prepared}
    return {**keys, "page": number, "pages": len(parts), "parts": list(content),
            "content": content, "next": f"--page {number + 1}" if number < len(parts) else None}


def _job_context(job):
    return {"job_id": job["id"], "events": job["events"]} if job is not None else None


def research_key(task, baseline, job=None):
    scope = {"cutoff": task.cutoff, "fingerprint": task.fingerprint,
             "baseline_id": baseline["id"] if baseline else None}
    if job is not None:
        scope["monitor_job"] = _job_context(job)
    return digest(scope)


class StaleResearchError(ValueError):
    """The memo can no longer be saved against its prepared task."""


def _checked_job(connection, job_id, scope, as_of, accessions, revise, master):
    if job_id is None:
        return None
    try:
        job = ledger.codex_job(connection, job_id)
    except ValueError as error:
        raise StaleResearchError(str(error)) from None
    expected = ledger.codex_job_scope(job)
    if ((expected["cik"], expected["mode"], "codex") != scope or expected["master"] != master
            or expected["as_of"] != cutoff_time(as_of) or expected["accessions"] != tuple(accessions) or revise):
        raise StaleResearchError("监测任务的研究范围已变化。请按原任务重新准备研究证据。")
    return job


def _completed_job(connection, job):
    if job is None or job["status"] != "succeeded":
        return None
    memo = connection.execute(
        "SELECT document FROM memo WHERE id=? AND cik=? AND master=? AND mode=? AND backend='codex' AND as_of<=?",
        (job["memo_id"], job["cik"], job["master"], job["analysis_mode"], job["as_of"]),
    ).fetchone()
    if memo is None:
        raise StaleResearchError("已完成的监测任务缺少对应底稿。")
    quality = json.loads(memo["document"]).get("quality", {"status": "legacy"})
    return {"status": "unchanged", "memo_id": job["memo_id"], "as_of": job["as_of"], "master": job["master"],
            "job_id": job["id"], "model_calls": 0, "quality": quality}


def prepare(connection, skills, cik, as_of, mode, *, spec=None, revise=False, accessions=(), job_id=None,
            master=DEFAULT_MASTER):
    cik = cik_number(cik)
    scope = (cik, mode, "codex")
    connection.execute("BEGIN")
    with connection:
        job = _checked_job(connection, job_id, scope, as_of, accessions, revise, master)
        if complete := _completed_job(connection, job):
            return complete
        task = build_input(connection, skills, cik, as_of, mode, spec=spec, accessions=accessions, master=master)
        baseline = ledger.latest_memo(connection, scope, task.cutoff, master=master)
        reusable = unchanged(task, baseline) if not revise else None
        if reusable and job is None:
            return reusable
    _, payload = research_payload(task, baseline, monitor_job=_job_context(job))
    result = {
        "status": "ready", "as_of": task.cutoff, "master": master, "research_key": research_key(task, baseline, job),
        "baseline": {"memo_id": baseline["id"], "as_of": baseline["as_of"]} if baseline else None,
        "skills": list(dict.fromkeys(path.split("/", 1)[0] for path in task.methods)),
        "dispatch": task.settings.get("dispatch", []),
        "instructions": task.instructions, "research": json.loads(payload), "draft_version": task.settings["draft_version"],
    }
    if job is not None:
        result["job_id"] = job["id"]
        if reusable:
            result["reusable_memo_id"] = reusable["memo_id"]
    return result


def _checked_draft(connection, skills, scope, as_of, key, draft, *, spec, revise, accessions, master, job=None):
    try:
        size = len(canonical(draft).encode())
    except (TypeError, ValueError) as error:
        raise DraftValidationError.at("draft", f"底稿须是有效 JSON：{error}") from None
    if size > MAX_DRAFT_BYTES:
        raise DraftValidationError.at("draft", "底稿超过 40 kB")
    cik, mode, _ = scope
    try:
        task = build_input(connection, skills, cik, as_of, mode, spec=spec, accessions=accessions, master=master)
    except ValueError as error:
        raise StaleResearchError(f"无法按原条件重建证据。请重新准备研究证据。{error}") from None
    baseline = ledger.latest_memo(connection, scope, task.cutoff, master=master)
    reusable = unchanged(task, baseline) if not revise else None
    if reusable and job is None:
        return reusable, None
    if key != research_key(task, baseline, job):
        raise StaleResearchError("证据或底稿已更新。请重新准备研究证据后再保存。")
    if reusable and draft in (None, {}):
        return {**reusable, "job_id": job["id"]}, None
    changes, _ = research_payload(task, baseline, monitor_job=_job_context(job))
    document = memo_document(task, baseline, changes, draft)
    if reusable:
        return {**reusable, "job_id": job["id"]}, None
    return None, document


def _review_key(key, draft):
    return lambda isolation: evidence_review.key(key, draft, isolation)


def validate(connection, skills, cik, as_of, mode, key, draft, *, spec=None, revise=False, accessions=(), job_id=None,
             master=DEFAULT_MASTER, review=None):
    """Preflight the same draft and evidence review that save would accept, using a read transaction."""
    scope = (cik_number(cik), mode, "codex")
    try:
        connection.execute("BEGIN")
        with connection:
            job = _checked_job(connection, job_id, scope, as_of, accessions, revise, master)
            if complete := _completed_job(connection, job):
                return {**complete, "research_key": key, "issues": []}
            reusable, document = _checked_draft(connection, skills, scope, as_of, key, draft, spec=spec,
                                                revise=revise, accessions=accessions, master=master, job=job)
        if document is not None:
            evidence_review.attach(document, review, _review_key(key, draft))
    except StaleResearchError as error:
        return {"status": "stale", "research_key": key, "issues": [draft_issue("research_key", str(error))]}
    except DraftValidationError as error:
        return {"status": "invalid", "research_key": key, "issues": error.issues}
    if reusable:
        return {**reusable, "research_key": key, "issues": []}
    result = {"status": "valid", "research_key": key, "as_of": document["as_of"],
              "baseline_id": document["baseline_id"], "quality": document["quality"],
              "research_status": document["research_status"],
              "evidence_review": evidence_review.summary(document), "issues": []}
    return {**result, "job_id": job_id} if job_id is not None else result


def review_materials(connection, skills, cik, as_of, mode, key, draft, isolation, *, spec=None, revise=False,
                     accessions=(), job_id=None, master=DEFAULT_MASTER):
    """What the evidence reviewer reads for a draft that passes its preflight."""
    scope = (cik_number(cik), mode, "codex")
    try:
        connection.execute("BEGIN")
        with connection:
            job = _checked_job(connection, job_id, scope, as_of, accessions, revise, master)
            if complete := _completed_job(connection, job):
                return {**complete, "research_key": key}
            reusable, document = _checked_draft(connection, skills, scope, as_of, key, draft, spec=spec,
                                                revise=revise, accessions=accessions, master=master, job=job)
    except StaleResearchError as error:
        return {"status": "stale", "research_key": key, "issues": [draft_issue("research_key", str(error))]}
    except DraftValidationError as error:
        return {"status": "invalid", "research_key": key, "issues": error.issues}
    if reusable:
        return {**reusable, "research_key": key}
    return evidence_review.materials(skills, document, evidence_review.key(key, draft, isolation), isolation)


def save(connection, skills, cik, as_of, mode, key, draft, *, spec=None, revise=False, accessions=(), job_id=None,
         master=DEFAULT_MASTER, review=None):
    scope = (cik_number(cik), mode, "codex")
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        job = _checked_job(connection, job_id, scope, as_of, accessions, revise, master)
        if complete := _completed_job(connection, job):
            return complete
        reusable, document = _checked_draft(connection, skills, scope, as_of, key, draft, spec=spec,
                                            revise=revise, accessions=accessions, master=master, job=job)
        if reusable:
            if job is not None:
                ledger.complete_codex_job(connection, job_id, reusable["memo_id"], reused=True)
            return reusable
        evidence_review.attach(document, review, _review_key(key, draft))
        if job is not None:
            document["monitor_job"] = _job_context(job)
        attempt = ledger.save_codex_memo(connection, scope, document, job_id=job_id, master=master)
        if job is not None:
            ledger.complete_codex_job(connection, job_id, attempt)
    result = {"status": "saved", "memo_id": attempt, "as_of": document["as_of"], "master": master, "backend": "codex",
              "quality": document["quality"], "research_status": document["research_status"],
              "evidence_review": evidence_review.summary(document)}
    return {**result, "job_id": job_id} if job_id is not None else result
