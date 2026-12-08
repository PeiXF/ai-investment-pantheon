import argparse
import csv
import json
import os
import re
import shlex
import sqlite3
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import masters
from .common import load_json, reject_constant
from .edgar.facts import facts_at, filings_at
from .edgar import probe, treasury
from .edgar.filing_text import fetch_filing_text
from .edgar.sec import (
    ACCESSION, SecFixture, SecHTTP, cik_number, cutoff_display,
    resolve_cached_company, resolve_company, sync,
)
from .finance import scenario_template
from .finance.valuation import calculate
from .monitoring import scheduler as monitor
from .monitoring.watch import check_watchlist, watch_text
from .research import audit as memo_audit, codex, committee, peers, report
from .research import review as evidence_review
from .research.draft import DraftValidationError
from .research.workflow import show
from .screening import universe as screen
from .masters import DEFAULT_MASTER, MASTERS, RESEARCH_MODES as MODES
from .skills import Skills
from .storage.db import database
from .storage.ledger import attempts_at, memo_index


SEC_APP_NAME = "AI Investment Pantheon"
DEFAULT_SEC_USER_AGENT = "AI Investment Pantheon contact.peixf@gmail.com"
SEC_CONTACT_HINT = (
    "With the shared SEC contact, traffic from many installations is attributed to the maintainer. "
    "You can use your own email to identify your requests."
)


DATA_DIR_VARIABLE = "PANTHEON_DATA_DIR"


def default_data_dir():
    """`PANTHEON_DATA_DIR` if set, else `.pantheon` in the user's home, wherever the command runs from.

    Source checkouts, installed packages and plugins share one research library and one SEC contact."""
    if configured := os.getenv(DATA_DIR_VARIABLE):
        return Path(configured).expanduser()
    return Path.home() / ".pantheon"


def read_sec_contact(data_dir):
    user_agent = os.getenv("SEC_USER_AGENT", "").strip()
    if user_agent:
        return "environment", user_agent
    try:
        user_agent = (data_dir / "sec-user-agent").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        user_agent = ""
    return ("file", user_agent) if user_agent else ("default", DEFAULT_SEC_USER_AGENT)


def sec_contact_status(data_dir):
    source, _ = read_sec_contact(data_dir)
    needs_choice = source == "default" and not (data_dir / "sec-contact-deferred").exists()
    return {"source": source, "needs_choice": needs_choice, "change_with": "pantheon sec-contact"}


def set_sec_email(data_dir, email):
    email = email.strip(" ")
    local, _, domain = email.partition("@")
    if (len(email) > 254 or len(local) > 64 or not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+", local)
            or local.startswith(".") or local.endswith(".") or ".." in local or "." not in domain
            or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                       for label in domain.split("."))):
        raise ValueError("Enter a valid email address, for example you@example.com.")
    data_dir.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=data_dir, mode="w", encoding="utf-8", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(f"{SEC_APP_NAME} {email}\n")
        temporary.replace(data_dir / "sec-user-agent")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def defer_sec_contact(data_dir):
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "sec-contact-deferred").touch()


def prompt_sec_contact(data_dir):
    print(SEC_CONTACT_HINT, "Enter your email, or press Enter to continue. "
          "You can change it later with pantheon sec-contact.", file=sys.stderr)
    while True:
        try:
            email = input()
        except EOFError:
            return
        if not email.strip():
            defer_sec_contact(data_dir)
            return
        try:
            set_sec_email(data_dir, email)
        except ValueError as error:
            print(error, file=sys.stderr)
        else:
            return


def sec_client(data_dir, *, optional=False, attempts=4):
    source, user_agent = read_sec_contact(data_dir)
    if source == "default" and user_agent and not (data_dir / "sec-contact-deferred").exists():
        if sys.stdin.isatty() and sys.stderr.isatty():
            prompt_sec_contact(data_dir)
            _, user_agent = read_sec_contact(data_dir)
        else:
            print(SEC_CONTACT_HINT, "Set it later with pantheon sec-contact.", file=sys.stderr)
    if optional and not user_agent:
        return None
    try:
        return SecHTTP(user_agent, attempts=attempts)
    except ValueError:
        contact = data_dir / "sec-user-agent"
        raise ValueError(
            "SEC 请求需要项目名和有效联系邮箱或网址。把下面命令里的项目名和邮箱换成你自己的再运行：\n"
            f"  mkdir -p {shlex.quote(str(data_dir))} && printf '%s\\n' '你的项目名 you@example.com' > "
            f"{shlex.quote(str(contact))}\n也可以改为设置环境变量 SEC_USER_AGENT。"
        ) from None


def check_sec_connection(data_dir):
    """Every SEC endpoint research reads, one request each, parsed as research parses it (edgar.probe)."""
    return probe.check(sec_client(data_dir, attempts=1))


def check_treasury_connection():
    from datetime import date

    try:
        rows = treasury.parse(treasury.TreasuryHTTP(attempts=1).get_year(date.today().year))
    except ValueError as error:
        return {treasury.HOST: {"status": "failed", "category": getattr(error, "category", "response"),
                                "message": str(error)}}
    return {treasury.HOST: {"status": "ok", "latest": rows[-1]["date"] if rows else None}}


def refresh_treasury(connection, args, spec):
    """Fetch the yields a scenario file's cutoff needs, unless they are stored or the run stays offline.

    A failure leaves the research going: the materials then say the 10-year yield is missing.
    """
    if spec is None or args.cached_only or treasury.is_current(connection, args.as_of):
        return None
    company = connection.execute("SELECT dataset FROM company WHERE cik = ?", (cik_number(args.cik),)).fetchone()
    if not company or company["dataset"] != "sec":
        return None
    try:
        return treasury.sync(connection, treasury.TreasuryHTTP(), treasury.needed_years(args.as_of))
    except ValueError as error:
        return {"status": "failed", "message": str(error),
                "next": "联网后运行 pantheon treasury-sync --as-of " + shlex.quote(args.as_of)}


def accession_number(value):
    if not ACCESSION.fullmatch(value):
        raise argparse.ArgumentTypeError("需要 SEC 申报号，格式为 0000000000-00-000000")
    return value


def company_classes(evidence):
    """The company's classes (K-) for the terminal summary: they decide which methods and evidence were added."""
    record = next(iter(evidence.get("classification", ())), {})
    return {"labels": record.get("labels", []), "status": record.get("status", "missing")}


def fetch_for_research(connection, args, extras=None):
    if args.cached_only:
        return None
    if extras is None:
        extras = masters.get(args.master).sources(args.mode)
    company = connection.execute("SELECT dataset FROM company WHERE cik = ?", (cik_number(args.cik),)).fetchone()
    if company and company["dataset"] == "sec" and (client := sec_client(args.data_dir, optional=True)):
        return fetch_filing_text(connection, client, args.cik, args.as_of, args.mode, accessions=args.filing,
                                 extras=extras)
    return None


def memo_options(command):
    options = command.add_mutually_exclusive_group()
    options.add_argument("--backend", default="codex", help="读取指定来源的历史底稿，默认 codex")
    options.add_argument("--codex", dest="backend", action="store_const", const="codex",
                         help="使用 Codex 对话底稿")


def draft_scope(args):
    if args.prepared is None:
        if not (args.cik and args.as_of and args.research_key):
            raise ValueError("请指定 --prepared，或同时提供 CIK、--as-of 和 --research-key")
        return {"cik": args.cik, "as_of": args.as_of, "mode": args.mode or "full", "key": args.research_key,
                "accessions": args.filing, "scenarios": args.scenarios, "revise": args.revise,
                "master": args.master or DEFAULT_MASTER}
    if any((args.cik, args.as_of, args.mode, args.master, args.research_key, args.filing, args.scenarios,
            args.revise)):
        raise ValueError("--prepared 已记录研究范围，请勿同时指定 CIK 或研究范围参数")
    return prepared_scope(args.prepared, args.db)


def prepared_scope(path, db):
    """The research scope that codex-prepare --output recorded with the materials."""
    prepared = load_json(path.expanduser())
    if isinstance(prepared, dict) and "committee" in prepared:
        raise ValueError("这是投资委员会的委员材料，请用 committee-validate 预检，最后由 committee-save 统一保存")
    request = prepared.get("request") if isinstance(prepared, dict) else None
    if (not isinstance(request, dict) or request.get("version") != 1
            or not isinstance(prepared.get("research_key"), str)):
        raise ValueError("该文件没有可续接的研究范围，请重新运行 codex-prepare --output")
    if request.get("database") != str(db):
        raise ValueError("研究材料属于另一个数据库，请使用准备材料时的 --data-dir 或 --db")
    job_id = request.get("job_id")
    # Materials prepared before masters were recorded belong to the default master.
    request.setdefault("master", DEFAULT_MASTER)
    if (not all(isinstance(request.get(field), str) for field in ("cik", "as_of", "mode", "master"))
            or request["master"] not in MASTERS
            or request["mode"] not in MODES or not isinstance(request.get("revise"), bool)
            or not isinstance(request.get("accessions"), list)
            or not all(isinstance(item, str) and ACCESSION.fullmatch(item) for item in request["accessions"])
            or (request.get("scenarios") is not None and not isinstance(request["scenarios"], str))
            or (job_id is not None and (type(job_id) is not int or job_id < 1))):
        raise ValueError("研究材料的范围字段无效，请重新运行 codex-prepare --output")
    return {**{field: request[field] for field in ("cik", "as_of", "mode", "master", "accessions", "revise")},
            "key": prepared["research_key"], "job_id": job_id,
            "scenarios": Path(request["scenarios"]) if request.get("scenarios") else None}


def read_draft(path, *, allow_empty_stdin=False):
    if path is None:
        if allow_empty_stdin and sys.stdin.isatty():
            return {}
        raw = sys.stdin.read(codex.MAX_DRAFT_BYTES + 1).encode("utf-8")
    else:
        with path.expanduser().open("rb") as source:
            raw = source.read(codex.MAX_DRAFT_BYTES + 1)
    if len(raw) > codex.MAX_DRAFT_BYTES:
        raise ValueError("底稿超过 40 kB")
    if path is None and allow_empty_stdin and not raw.strip():
        return {}
    return json.loads(raw.decode("utf-8"), parse_constant=reject_constant)


def execute_draft(args):
    request = draft_scope(args)
    validating = args.command == "codex-validate"
    scenarios = request.pop("scenarios")
    try:
        draft = read_draft(args.draft, allow_empty_stdin=request.get("job_id") is not None)
    except ValueError as error:
        if not validating:
            raise
        if isinstance(error, json.JSONDecodeError):
            error = f"底稿 JSON 第 {error.lineno} 行第 {error.colno} 列无效"
        return {"status": "invalid", "issues": [{"path": "$", "evidence_ids": [], "message": str(error)}]}
    review = None
    if args.review is not None:
        try:
            review = read_draft(args.review)
        except ValueError as error:
            if not validating:
                raise ValueError(f"复核结果无法读取：{error}") from None
            if isinstance(error, json.JSONDecodeError):
                error = f"复核结果 JSON 第 {error.lineno} 行第 {error.colno} 列无效"
            return {"status": "invalid", "issues": [{"path": "review", "evidence_ids": [], "message": str(error)}]}
    try:
        spec = scenario_spec(scenarios)
    except (OSError, ValueError) as error:
        if not (validating and args.prepared):
            raise
        return {"status": "stale", "issues": [{"path": "$", "evidence_ids": [],
                 "message": f"无法读取原估值情景，请修正后重新准备研究证据。{error}"}]}
    handler = codex.validate if validating else codex.save
    with database(args.db, read_only=validating) as connection:
        return handler(connection, Skills(args.skills), draft=draft, spec=spec, review=review, **request)


def scenario_spec(scenarios):
    return load_json(scenarios.expanduser(), decimals=True) if scenarios is not None else None


ISOLATION_HINT = "<subagent|same-chat>"


def review_brief(materials, pages, review, *, member=None):
    """Instructions for the agent that reviews a memo from the review materials alone."""
    quoted = shlex.quote(str(materials))
    subject = f"投资委员会委员 {MASTERS[member].name} 的底稿" if member else "一份研究底稿"
    return (f"你是 AI Investment Pantheon 的证据复核员，复核{subject}中的结论是否被所引证据支持。只读取复核材料 "
            f"{materials}，不要打开底稿、研究材料、其他委员的文件或主席材料。用 `pantheon codex-page {quoted} --page N` "
            f"从第 1 页依次读到第 {pages} 页，读完再判断。按材料 instructions 把 JSON 写到 {review}。运行 "
            f"`pantheon review-validate --materials {quoted}`，按返回的 issues 修正，直到 status 为 valid。只判断结论与证据"
            "是否对得上：不补充新证据，不评价观点对错，不改写结论，也不要修改其他文件。完成后只回报 status 和各判定的数量。")


def execute_review_prepare(args):
    """Write the review materials for a memo that passes its preflight, and the brief for the reviewer."""
    prepared = args.prepared.expanduser().resolve()
    skills = Skills(args.skills)
    database_option = f"pantheon --db {shlex.quote(str(args.db))}"
    if prepared.is_dir():
        if args.member is None or args.draft is not None:
            raise ValueError("复核委员会委员的底稿时用 --member <键名>，底稿取 drafts/<键名>.json")
        run, scope = committee_scope(args)
        drafts = committee_drafts(run, [args.member])
        if isinstance(drafts.get(args.member), committee.Unreadable):
            return {"status": "invalid", "member": args.member,
                    "issues": [{"path": "$", "evidence_ids": [], "message": drafts[args.member].message}]}
        with database(args.db, read_only=True) as connection:
            result = committee.review_materials(connection, skills, scope, drafts, args.member, args.isolation)
        output = (args.output or run / f"review-{args.member}.json").expanduser().resolve()
        target = run / "reviews" / f"{args.member}.json"
        check = f"{database_option} committee-validate --prepared {shlex.quote(str(run))} --member {args.member}"
    else:
        if args.member is not None or args.draft is None:
            raise ValueError("复核单人底稿时用 --draft <底稿文件>；--member 只用于委员会材料目录")
        request = prepared_scope(prepared, args.db)
        spec = scenario_spec(request.pop("scenarios"))
        draft = read_draft(args.draft)
        with database(args.db, read_only=True) as connection:
            result = codex.review_materials(connection, skills, draft=draft, isolation=args.isolation, spec=spec,
                                            **request)
        output = (args.output or prepared.with_name(f"{prepared.stem}-review.json")).expanduser().resolve()
        draft_path = args.draft.expanduser().resolve()
        target = draft_path.with_name(f"{draft_path.stem}-review.json")
        quoted = (shlex.quote(str(prepared)), shlex.quote(str(draft_path)), shlex.quote(str(target)))
        check = f"{database_option} codex-validate --prepared {quoted[0]} --draft {quoted[1]} --review {quoted[2]}"
    if result["status"] != "ready":
        return result
    if output in {prepared, target, args.db}:
        raise ValueError("复核材料需要独立的输出文件")
    write_prepared(output, {**result, "review": str(target)})
    pages = len(codex.pages(result))
    summary = {"status": "ready", "review_key": result["review_key"], "isolation": result["isolation"],
               "conclusions": len(result["research"]["conclusions"]), "materials": str(output), "pages": pages,
               "review": str(target), "brief": review_brief(output, pages, target, member=args.member),
               "check": f"pantheon review-validate --materials {shlex.quote(str(output))}", "preflight": check}
    return {**summary, "member": args.member} if args.member else summary


def execute_review_validate(args):
    """The reviewer's own preflight: check the review against its materials, without the database."""
    materials = load_json(args.materials.expanduser())
    if not isinstance(materials, dict) or not isinstance(materials.get("review"), str):
        raise ValueError("这不是 review-prepare 写出的复核材料")
    path = (args.review or Path(materials["review"])).expanduser()
    try:
        review = read_draft(path)
    except FileNotFoundError:
        return {"status": "missing", "issues": [{"path": "review", "evidence_ids": [],
                                                 "message": f"尚未提交复核结果：{path}"}]}
    except ValueError as error:
        if isinstance(error, json.JSONDecodeError):
            error = f"复核结果 JSON 第 {error.lineno} 行第 {error.colno} 列无效"
        return {"status": "invalid", "issues": [{"path": "review", "evidence_ids": [], "message": str(error)}]}
    try:
        record = evidence_review.check_materials(review, materials)
    except DraftValidationError as error:
        return {"status": "invalid", "review_key": materials.get("review_key"), "issues": error.issues}
    return {"status": "valid", "review_key": record["review_key"], "isolation": record["isolation"],
            "counts": record["counts"], "failing": record["failing"], "issues": []}


def execute_committee(args):
    run, scope = committee_scope(args)
    drafts = committee_drafts(run, [*scope["members"], "chair"])
    reviews = committee_drafts(run, scope["members"], folder="reviews")
    skills = Skills(args.skills)
    database_option = f"pantheon --db {shlex.quote(str(args.db))}"
    prepared = shlex.quote(str(run))
    if args.command == "committee-validate":
        with database(args.db, read_only=True) as connection:
            if args.member:
                return committee.validate(connection, skills, scope, drafts, member=args.member, reviews=reviews)
            chair_draft, key = committee_chair_inputs(run, drafts)
            return committee.validate(connection, skills, scope, drafts, chair=chair_draft, chair_materials_key=key,
                                      reviews=reviews)
    if args.command == "committee-chair":
        with database(args.db, read_only=True) as connection:
            result = committee.chair(connection, skills, scope, drafts, reviews)
        if result["status"] != "ready":
            return result
        path = run / CHAIR_MATERIALS
        write_prepared(path, result)
        return {"status": "ready", "research_key": result["research_key"], "chair": str(path),
                "pages": len(codex.pages(result)), "agreement": result["research"]["agreement"],
                "reviews": {row["member"]: row["review"] for row in result["research"]["comparison"]},
                "next": f"codex-page {shlex.quote(str(path))} --page 1", "draft": str(run / "drafts" / "chair.json"),
                "preflight": f"{database_option} committee-validate --prepared {prepared} --chair",
                "save": f"{database_option} committee-save --prepared {prepared}"}
    chair_draft, key = committee_chair_inputs(run, drafts)
    if key is None:
        raise ValueError("还没有主席材料。请先运行 committee-chair，再写主席汇总")
    if chair_draft is None:
        raise ValueError(f"尚未提交主席汇总：{run / 'drafts' / 'chair.json'}")
    with database(args.db) as connection:
        result = committee.save(connection, skills, scope, drafts, chair_draft, key, reviews)
    chosen = "" if list(scope["members"]) == list(committee.default_panel(scope["mode"])) else \
        f" --members {','.join(scope['members'])}"
    return {**result, "show": f"{database_option} committee-show {scope['cik']} --as-of "
                              f"{shlex.quote(scope['as_of'])} --mode {scope['mode']}{chosen} --format markdown"}


def write_prepared(output, content):
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=output.parent, mode="w", encoding="utf-8", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(content, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        temporary.replace(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def execute_peers_prepare(connection, args):
    cik = cik_number(args.cik)
    company = connection.execute("SELECT dataset FROM company WHERE cik = ?", (cik,)).fetchone()
    if args.fixture:
        client = SecFixture(args.fixture)
    elif args.cached_only or not company or company["dataset"] != "sec":
        client = None
    else:
        client = sec_client(args.data_dir)
    result = peers.prepare(connection, client, cik, args.as_of)
    output = (args.output or args.data_dir / "prepared" / f"{cik}-peers.json").expanduser().resolve()
    if output in {args.db, args.data_dir / "sec-user-agent"}:
        raise ValueError("同行材料需要独立的输出文件")
    write_prepared(output, {**result, "database": str(args.db)})
    quoted, listed = shlex.quote(str(output)), output.with_name(f"{cik}-named.json")
    return {"status": result["status"], "cik": cik, "as_of": args.as_of, "annual": result["annual"]["accession"],
            "passages": len(result["passages"]), "unavailable": result["unavailable"], "output": str(output),
            "named_file": str(listed), "download_notice": result["download_notice"],
            "next": f"pantheon --db {shlex.quote(str(args.db))} peers-save --prepared {quoted} "
                    f"--named {shlex.quote(str(listed))}"}


def execute_peers_save(connection, args):
    prepared = load_json(args.prepared.expanduser())
    if not isinstance(prepared, dict) or prepared.get("kind") != "peers":
        raise ValueError("不是 peers-prepare 写出的同行材料")
    if prepared.get("database") != str(args.db):
        raise ValueError("同行材料属于另一个数据库，请使用准备材料时的 --data-dir 或 --db")
    named = load_json(args.named.expanduser())
    client = SecFixture(args.fixture) if args.fixture else sec_client(args.data_dir)
    return peers.save(connection, client, prepared, named)


COMMITTEE_MANIFEST = "committee.json"
CHAIR_MATERIALS = "chair.json"


def members_argument(value):
    keys = [key.strip() for key in value.split(",") if key.strip()]
    if not keys:
        raise argparse.ArgumentTypeError("需要逗号分隔的大师键名，例如 buffett,munger")
    return keys


def committee_scope(args):
    """The committee scope recorded by committee-prepare in a run directory."""
    run = args.prepared.expanduser().resolve()
    manifest = load_json(run / COMMITTEE_MANIFEST) if (run / COMMITTEE_MANIFEST).is_file() else None
    if not isinstance(manifest, dict) or manifest.get("version") != 1 or not isinstance(manifest.get("research_key"), str):
        raise ValueError("该目录没有可续接的投资委员会材料，请重新运行 committee-prepare")
    if manifest.get("database") != str(args.db):
        raise ValueError("委员会材料属于另一个数据库，请使用准备材料时的 --data-dir 或 --db")
    members = manifest.get("members")
    if (not all(isinstance(manifest.get(field), str) for field in ("cik", "as_of", "mode"))
            or manifest["mode"] not in MODES or not isinstance(members, list)
            or not all(isinstance(key, str) and key in MASTERS for key in members)
            or not isinstance(manifest.get("revise"), bool) or not isinstance(manifest.get("accessions"), list)
            or not all(isinstance(item, str) and ACCESSION.fullmatch(item) for item in manifest["accessions"])
            or (manifest.get("scenarios") is not None and not isinstance(manifest["scenarios"], str))):
        raise ValueError("委员会材料的范围字段无效，请重新运行 committee-prepare")
    spec = load_json(Path(manifest["scenarios"]), decimals=True) if manifest.get("scenarios") else None
    return run, {"cik": manifest["cik"], "as_of": manifest["as_of"], "mode": manifest["mode"],
                 "members": tuple(members), "accessions": manifest["accessions"], "revise": manifest["revise"],
                 "spec": spec, "key": manifest["research_key"]}


def committee_drafts(run, names, folder="drafts"):
    """Drafts saved under drafts/<name>.json (reviews under reviews/); unreadable files are reported with their member."""
    drafts = {}
    for name in names:
        path = run / folder / f"{name}.json"
        if not path.is_file():
            continue
        try:
            drafts[name] = read_draft(path)
        except json.JSONDecodeError as error:
            drafts[name] = committee.Unreadable(f"底稿 JSON 第 {error.lineno} 行第 {error.colno} 列无效")
        except (OSError, ValueError) as error:
            drafts[name] = committee.Unreadable(str(error))
    return drafts


def committee_chair_inputs(run, drafts):
    """The chair draft and the key of the chair materials it was written from, if both exist."""
    materials = run / CHAIR_MATERIALS
    key = load_json(materials).get("research_key") if materials.is_file() else None
    draft = drafts.get("chair")
    if isinstance(draft, committee.Unreadable):
        raise ValueError(f"主席汇总无法读取：{draft.message}")
    return draft, key


def member_brief(name, key, company, as_of, mode, materials, pages, draft, run, db):
    """Instructions for the agent that writes one member's draft without seeing the other members."""
    quoted = {label: shlex.quote(str(path)) for label, path in (("materials", materials), ("run", run), ("db", db))}
    return (f"你是 AI Investment Pantheon 投资委员会的委员，用{name}的方法独立研究 {company}，研究截至 "
            f"{cutoff_display(as_of)}，"
            f"范围为{report.MODE_LABELS[mode]}。只读取自己的材料 {materials}，不要打开同一目录下其他委员的材料、"
            f"底稿或主席材料。用 `pantheon codex-page {quoted['materials']} --page N` 从第 1 页依次读到第 {pages} 页，"
            f"读完再写。按材料 instructions 的要求把 JSON 底稿写到 {draft}。运行 `pantheon --db {quoted['db']} "
            f"committee-validate --prepared {quoted['run']} --member {key}`，按返回的 issues 修正，直到 status 为 "
            "valid。不要保存，也不要修改其他文件。完成后只回报 status、research_status、完成度和 judgment.summary。")


def write_committee(args, result, scenarios, sources):
    """Write the committee manifest and one materials file per member, and summarize the next steps."""
    cik = cik_number(args.cik)
    base = (args.output or args.data_dir / "prepared" / f"{cik}-committee-{args.mode}").expanduser().resolve()
    # Materials for different evidence never share a directory, so drafts written for older evidence stay apart.
    run = base / f"run-{result['research_key'][:12]}"
    if any(path.exists() and not path.is_dir() for path in (base, run)):
        raise ValueError("委员会材料需要独立的输出目录")
    (run / "drafts").mkdir(parents=True, exist_ok=True)
    write_prepared(run / COMMITTEE_MANIFEST, {
        "version": 1, "database": str(args.db), "cik": cik, "as_of": result["as_of"], "mode": args.mode,
        "members": result["members"], "accessions": args.filing, "revise": args.revise,
        "scenarios": str(scenarios) if scenarios else None, "research_key": result["research_key"],
    })
    first = next(iter(result["materials"].values()))
    evidence = first["research"]["evidence"]
    company = evidence["company"]
    subject = f"{company['name']}（{'/'.join(company['tickers'])}）" if company.get("tickers") else company["name"]
    members = []
    for key, material in result["materials"].items():
        path = run / f"{key}.json"
        write_prepared(path, material)
        pages = len(codex.pages(material))
        draft = run / "drafts" / f"{key}.json"
        members.append({"master": key, "name": MASTERS[key].name, "skills": material["skills"],
                        "dispatch": material["dispatch"],
                        "baseline": material["baseline"], "materials": str(path), "pages": pages, "draft": str(draft),
                        "brief": member_brief(MASTERS[key].name, key, subject, result["as_of"], args.mode, path, pages,
                                              draft, run, args.db),
                        "review": f"pantheon --db {shlex.quote(str(args.db))} review-prepare --prepared "
                                  f"{shlex.quote(str(run))} --member {key} --isolation {ISOLATION_HINT}"})
    database_option = f"pantheon --db {shlex.quote(str(args.db))}"
    summary = {
        **{field: result[field] for field in ("status", "as_of", "mode", "members", "research_key", "baseline")},
        **({"treasury": result["treasury"]} if "treasury" in result else {}),
        **({"excluded": result["excluded"]} if "excluded" in result else {}),
        "prepared": str(run), "draft_version": first["draft_version"], "classification": company_classes(evidence),
        "evidence_counts": {key: len(value) for key, value in evidence.items() if isinstance(value, list)},
        **({"market_status": evidence["market_status"]} if "market_status" in evidence else {}),
        "independent_drafts": members,
        "chair": f"{database_option} committee-chair --prepared {shlex.quote(str(run))}",
        "save": f"{database_option} committee-save --prepared {shlex.quote(str(run))}",
    }
    return {**summary, "filing_text": sources} if sources is not None else summary


def parser():
    root = argparse.ArgumentParser(prog="pantheon", description="AI Investment Pantheon 美国非金融公司研究")
    root.add_argument("--skills", type=Path, help="覆盖内置技能的可信插件根目录或兼容技能目录")
    root.add_argument("--data-dir", type=Path, default=default_data_dir(), help="持久数据与 SEC 联系配置目录")
    root.add_argument("--db", type=Path, help="覆盖数据目录下的 SQLite 文件")
    sub = root.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor", help="检查研究技能、SEC 联系配置和联网状态")
    doctor.add_argument("--check-sec", action="store_true", help="请求 SEC 官方域名以验证联网状态")
    doctor.add_argument("--check-treasury", action="store_true", help="请求美国财政部域名以验证国债收益率能否下载")
    contact = sub.add_parser("sec-contact", help="Set your SEC contact email or continue with the default")
    choice = contact.add_mutually_exclusive_group()
    choice.add_argument("email", nargs="?", help="Email to use for SEC requests")
    choice.add_argument("--continue", dest="defer", action="store_true", help="Continue and change it later")
    choice.add_argument("--status", action="store_true", help="Show the active contact source")
    value = sub.add_parser("value", help="用插件脚本计算单个 DCF 情景")
    value.add_argument("scenario", type=Path)
    resolve = sub.add_parser("resolve", help="从 SEC 公司目录查找 CIK")
    resolve.add_argument("query", help="公司名称、股票代码或 CIK")
    resolve.add_argument("--cached-only", action="store_true", help="只在本地已同步的 SEC 发行人中查找")
    sub.add_parser("storage", help="显示持久数据的实际路径")
    sub.add_parser("masters", help="列出可选的投资大师、对应 Skill 和支持的研究模式")
    audit = sub.add_parser("audit", help="汇总已保存底稿的完成度和证据等级，按大师比较")
    audit.add_argument("--cik")
    audit.add_argument("--master", choices=list(MASTERS), help="只汇总该大师的底稿，默认全部")
    audit.add_argument("--limit", type=int, choices=range(1, 501), default=50, metavar="1–500")
    audit.add_argument("--format", choices=("json", "text"), default="json", help="text 输出逐行摘要")
    memos = sub.add_parser("memos", help="列出已有底稿的公司、大师、模式和截止时间")
    memos.add_argument("--cik")
    memos.add_argument("--master", choices=list(MASTERS), help="只列出该大师的底稿，默认列出全部")
    memos.add_argument("--limit", type=int, choices=range(1, 101), default=20, metavar="1–100")
    memo_options(memos)
    rates = sub.add_parser("treasury-sync", help="导入美国财政部每日国债平价收益率，供估值和市场数据使用")
    years = rates.add_mutually_exclusive_group(required=True)
    years.add_argument("--year", type=int, action="append", help="导入指定年份，可重复")
    years.add_argument("--as-of", help="导入研究截止时点需要的年份")
    rates.add_argument("--fixture", type=Path, help="离线样本目录，文件名同财政部的年度文件")
    ingest = sub.add_parser("sync", help="增量导入 SEC 申报及财务观察")
    ingest.add_argument("cik")
    ingest.add_argument("--fixture", type=Path, help="离线样本目录")
    ingest.add_argument("--archive-since", help="覆盖指定日期后的 SEC 历史分页")
    filing = sub.add_parser("filings", help="查询截至指定时间的申报")
    filing.add_argument("cik")
    filing.add_argument("--as-of", required=True)
    text = sub.add_parser("filing-text", help="采集并缓存 SEC 申报正文及业绩附件")
    text.add_argument("cik")
    text.add_argument("--as-of", required=True)
    text.add_argument("--mode", choices=MODES, default="full")
    text.add_argument("--filing", action="append", default=[], type=accession_number, metavar="ACCESSION")
    text.add_argument("--fixture", type=Path, help="从离线 SEC 样本读取申报正文")
    text.add_argument("--refresh", action="store_true", help="忽略已有缓存，重新下载并按当前切段规则解析所选申报")
    text.add_argument("--master", choices=list(MASTERS), default=DEFAULT_MASTER,
                      help="同时采集该大师在此模式下需要的额外证据，例如芒格的代理声明")
    facts = sub.add_parser("facts", help="查询截至指定时间的财务观察")
    facts.add_argument("cik")
    facts.add_argument("--as-of", required=True)
    facts.add_argument("--tag")
    facts.add_argument("--unit")
    facts.add_argument("--all-versions", action="store_true")
    peer_materials = sub.add_parser("peers-prepare", help="摘出最新年报的竞争段落，供 Agent 列出点名的竞争对手")
    peer_materials.add_argument("cik")
    peer_materials.add_argument("--as-of", required=True)
    peer_materials.add_argument("--output", type=Path, help="同行材料 JSON，默认 <数据目录>/prepared/<CIK>-peers.json")
    peer_materials.add_argument("--fixture", type=Path, help="从离线 SEC 样本读取年报正文")
    peer_materials.add_argument("--cached-only", action="store_true", help="只用本地已缓存的年报正文")
    peer_save = sub.add_parser("peers-save", help="核对点名对手、按 SIC 补充同行并同步，保存同行名单")
    peer_save.add_argument("--prepared", type=Path, required=True, help="peers-prepare 写出的同行材料")
    peer_save.add_argument("--named", type=Path, required=True, help="Agent 写出的点名对手 JSON")
    peer_save.add_argument("--fixture", type=Path, help="从离线 SEC 样本读取公司目录、SIC 名单、frames 和同行申报")
    prepare = sub.add_parser("codex-prepare", help="为当前 Codex 对话准备证据或返回可复用底稿")
    validate = sub.add_parser("codex-validate", help="只读预检底稿并返回需要修正的字段和证据编号")
    save = sub.add_parser("codex-save", help="核对当前证据并保存 Codex 对话生成的 JSON 底稿")
    paged = sub.add_parser("codex-page", help="分页读取 codex-prepare --output 写出的研究材料或 review-prepare 写出的复核材料")
    paged.add_argument("prepared", type=Path)
    paged.add_argument("--page", type=int, default=1)
    show_memo = sub.add_parser("show", help="读取指定截止时点的最近底稿")
    show_memo.add_argument("cik")
    show_memo.add_argument("--as-of", required=True)
    show_memo.add_argument("--mode", choices=MODES, default="full")
    show_memo.add_argument("--master", choices=list(MASTERS), default=DEFAULT_MASTER, help="底稿所属的投资大师")
    for cmd in (prepare, validate, save):
        cmd.add_argument("cik", nargs="?")
        cmd.add_argument("--as-of")
        cmd.add_argument("--mode", choices=MODES)
        cmd.add_argument("--master", choices=list(MASTERS),
                         help=f"主导研究的投资大师，默认 {DEFAULT_MASTER}；可用 masters 查看")
    for cmd in (validate, save):
        cmd.add_argument("--research-key", help="准备证据时返回的 research_key")
        cmd.add_argument("--prepared", type=Path, help="从已保存的研究材料恢复范围和 research_key")
        cmd.add_argument("--draft", type=Path, help="底稿 JSON 文件，省略时从标准输入读取")
        cmd.add_argument("--review", type=Path, help="证据复核结果 JSON，由 review-prepare 的材料写出")
    for cmd in (prepare, validate, save):
        cmd.add_argument("--scenarios", type=Path, help="人工提供的条件估值情景及证据")
        cmd.add_argument("--filing", action="append", default=[], type=accession_number, metavar="ACCESSION",
                         help="优先使用指定的可见申报，可重复")
        cmd.add_argument("--revise", action="store_true", help="证据相同时也允许生成一版修订")
    prepare.add_argument("--cached-only", action="store_true", help="使用本地申报正文缓存")
    prepare.add_argument("--output", type=Path, help="将完整研究材料写入 JSON，终端只显示摘要和页数")
    prepare.add_argument("--job", type=int, help="接手一条监测待办，沿用登记的公司、模式、截止时间和申报")
    memo_options(show_memo)
    show_memo.add_argument("--format", choices=("json", "markdown"), default="json")
    convene = sub.add_parser("committee-prepare", help="为投资委员会准备共用证据和每位委员的独立材料")
    convene.add_argument("cik")
    convene.add_argument("--as-of", required=True)
    convene.add_argument("--mode", choices=MODES, default="full")
    convene.add_argument("--members", type=members_argument,
                         help="逗号分隔的委员键名，默认全部支持该模式的大师；可用 masters 查看")
    convene.add_argument("--scenarios", type=Path, help="人工提供的条件估值情景及证据")
    convene.add_argument("--filing", action="append", default=[], type=accession_number, metavar="ACCESSION",
                         help="优先使用指定的可见申报，可重复")
    convene.add_argument("--revise", action="store_true", help="证据相同时也重开一次委员会")
    convene.add_argument("--cached-only", action="store_true", help="使用本地申报正文缓存")
    convene.add_argument("--output", type=Path,
                         help="委员会材料的上级目录，默认 <数据目录>/prepared/<CIK>-committee-<模式>")
    member_check = sub.add_parser("committee-validate", help="只读预检一位委员的底稿或主席汇总")
    member_check.add_argument("--prepared", type=Path, required=True, help="committee-prepare 返回的 prepared 目录")
    target = member_check.add_mutually_exclusive_group(required=True)
    target.add_argument("--member", choices=list(MASTERS), help="预检 drafts/<键名>.json")
    target.add_argument("--chair", action="store_true", help="预检 drafts/chair.json")
    chair = sub.add_parser("committee-chair", help="核对全部委员底稿并生成主席汇总材料")
    chair.add_argument("--prepared", type=Path, required=True, help="committee-prepare 返回的 prepared 目录")
    adopt = sub.add_parser("committee-save", help="复核全部委员底稿和主席汇总后一并保存")
    adopt.add_argument("--prepared", type=Path, required=True, help="committee-prepare 返回的 prepared 目录")
    reviewing = sub.add_parser("review-prepare", help="为通过预检的底稿准备证据复核材料")
    reviewing.add_argument("--prepared", type=Path, required=True,
                           help="codex-prepare --output 写出的研究材料，或 committee-prepare 返回的 prepared 目录")
    reviewing.add_argument("--draft", type=Path, help="单人研究的底稿 JSON 文件")
    reviewing.add_argument("--member", choices=list(MASTERS), help="委员会中要复核的委员键名")
    reviewing.add_argument("--isolation", choices=list(evidence_review.ISOLATION), required=True,
                           help="复核方式：subagent 为只读复核材料的独立子 agent，same-chat 为撰写底稿的同一对话")
    reviewing.add_argument("--output", type=Path, help="复核材料的输出文件")
    review_check = sub.add_parser("review-validate", help="复核员按复核材料预检自己的复核结果，不读取数据库")
    review_check.add_argument("--materials", type=Path, required=True, help="review-prepare 写出的复核材料")
    review_check.add_argument("--review", type=Path, help="复核结果 JSON，默认取材料中记录的路径")
    minutes = sub.add_parser("committee-show", help="读取指定截止时点的最近一次投资委员会")
    minutes.add_argument("cik")
    minutes.add_argument("--as-of", required=True)
    minutes.add_argument("--mode", choices=MODES, default="full")
    minutes.add_argument("--members", type=members_argument, help="只读取由这些委员组成的委员会")
    minutes.add_argument("--format", choices=("json", "markdown"), default="json")
    template = sub.add_parser("scenario-template", help="按截止时点证据生成估值情景模板和待填报价")
    template.add_argument("cik")
    template.add_argument("--as-of", required=True)
    template.add_argument("--output", type=Path, required=True, help="新的情景 JSON 文件，已存在时不覆盖")
    usage = sub.add_parser("usage", help="查看本地底稿存档记录，Codex 用量以登录账户为准")
    usage.add_argument("--limit", type=int, choices=range(1, 501), default=30, metavar="1–500")
    watch = sub.add_parser("watch", help="用观察名单检查财报证据变化，无模型调用")
    watch.add_argument("csv", type=Path)
    watch.add_argument("--as-of", required=True)
    watch.add_argument("--mode", choices=MODES, default="full")
    watch.add_argument("--master", choices=list(MASTERS), default=DEFAULT_MASTER, help="对照该大师的底稿")
    memo_options(watch)
    watch.add_argument("--sync-sec", action="store_true", help="先从 SEC 更新各公司")
    watch.add_argument("--archive-since", help="联网更新时覆盖指定日期后的历史分页")
    watch.add_argument("--format", choices=("json", "text"), default="json", help="text 输出逐家公司的一行摘要")
    batch = sub.add_parser("screen", help="用同一时点的 SEC 财务证据筛查一批证券")
    batch.add_argument("csv", type=Path, help="至少含 ticker,cik 的冻结名单")
    batch.add_argument("--as-of", required=True)
    batch.add_argument("--limit", type=int, choices=range(1, 301), default=30, metavar="1–300",
                       help="快筛和补证共用的总预算")
    batch.add_argument("--review-limit", type=int, metavar="N", help="总预算中用于复核边界公司的名额，默认至多三家")
    batch.add_argument("--years", type=int, choices=(3, 5), default=3, help="ROIC 的可比财年数")
    batch.add_argument("--sync-sec", action="store_true", help="先从 SEC 同步名单内发行人及明确指定的前身")
    batch.add_argument("--archive-since", help="联网同步时覆盖指定日期后的历史分页")
    batch.add_argument("--universe-source", help="用于留档的原始名单或持仓快照来源")
    batch.add_argument("--output", type=Path, help="将全部筛查结果和逐项证据写入 JSON，终端只显示摘要")
    batch.add_argument("--format", choices=("json", "text"), default="json", help="text 输出可直接阅读的筛查摘要")
    review = sub.add_parser("screen-review", help="对照同一截止时点的快筛底稿并记录深研取舍")
    review.add_argument("report", type=Path, help="screen --output 写出的完整 JSON")
    review.add_argument("--backend", default="codex", help="读取指定来源的历史底稿，默认 codex")
    review.add_argument("--master", choices=list(MASTERS), default=DEFAULT_MASTER, help="读取该大师的快筛底稿")
    review.add_argument("--limit", type=int, choices=range(1, 31), default=5, metavar="1–30")
    review.add_argument("--promotions", type=Path, help="记录晋级理由、对照公司及证实证伪后的动作")
    review.add_argument("--output", type=Path, help="将快筛对照及深研取舍写入 JSON")
    review.add_argument("--promotions-template", type=Path, help="为可晋级公司生成待填的晋级理由文件，已存在时不覆盖")
    schedule = sub.add_parser("monitor", help="定时同步 SEC 并登记待研究事件")
    schedule.add_argument("csv", type=Path)
    schedule.add_argument("--as-of", help="复放的截止日期或时点，默认每次检查使用当前时间")
    schedule.add_argument("--interval-seconds", type=int, default=3600)
    schedule.add_argument("--cycles", type=int, help="最多执行的周期，省略时持续运行")
    schedule.add_argument("--once", action="store_true", help="立即运行一次，供系统调度器调用")
    schedule.add_argument("--fixture", type=Path, help="回放本地 SEC 样本")
    schedule.add_argument("--master", choices=list(MASTERS), default=DEFAULT_MASTER,
                          help="对照该大师的底稿判断变化，并为该大师登记待办")
    status = sub.add_parser("monitor-status", help="查看定时检查、研究队列和脱敏执行记录")
    status.add_argument("--limit", type=int, choices=range(1, 101), default=10, metavar="1–100")
    status.add_argument("--format", choices=("json", "text"), default="json", help="text 输出检查和任务的逐行摘要")
    return root


def execute_schedule(args):
    from .common import now

    if args.cycles is not None and args.cycles < 1:
        raise ValueError("--cycles 需为正整数")
    if args.interval_seconds < 1 or (args.once and args.cycles is not None):
        raise ValueError("周期需至少一秒，--once 和 --cycles 不能同用")
    if args.as_of and not args.fixture:
        raise ValueError("指定历史截止时点需要 --fixture")
    client = SecFixture(args.fixture) if args.fixture else sec_client(args.data_dir)

    def tick():
        with database(args.db) as connection:
            return monitor.cycle(connection, args.csv, args.as_of or now(), client, master=args.master)

    if args.once:
        return tick()
    monitor.run_schedule(tick, lambda result: print(json.dumps(result, ensure_ascii=False), flush=True),
                         args.interval_seconds, args.cycles)


def execute(args):
    args.data_dir = args.data_dir.expanduser().resolve()
    args.db = args.db.expanduser().resolve() if args.db else args.data_dir / "research.sqlite3"
    if args.command == "storage":
        return {"data_dir": str(args.data_dir), "database": str(args.db),
                "sec_contact_file": str(args.data_dir / "sec-user-agent"),
                "watchlist_file": str(args.data_dir / "watchlist.csv")}
    if args.command == "doctor":
        contact = sec_contact_status(args.data_dir)
        if contact["needs_choice"]:
            contact["note"] = SEC_CONTACT_HINT
        result = {"skills": Skills(args.skills).check(), "sec_contact": contact}
        if args.check_sec:
            result["sec_connection"] = check_sec_connection(args.data_dir)
        if args.check_treasury:
            result["treasury_connection"] = check_treasury_connection()
        return result
    if args.command == "sec-contact":
        if args.email is not None:
            set_sec_email(args.data_dir, args.email)
        elif args.defer:
            defer_sec_contact(args.data_dir)
        elif not args.status and sys.stdin.isatty() and sys.stderr.isatty():
            prompt_sec_contact(args.data_dir)
        result = sec_contact_status(args.data_dir)
        if result["source"] == "environment":
            result["note"] = "SEC_USER_AGENT takes precedence over the local contact file."
        return result
    if args.command == "masters":
        return masters.describe()
    if args.command == "value":
        return calculate(Skills(args.skills), load_json(args.scenario, decimals=True))
    if args.command == "resolve":
        if not args.cached_only:
            return resolve_company(sec_client(args.data_dir), args.query)
        if not args.db.is_file():
            return resolve_cached_company((), args.query)
    if args.command == "monitor":
        return execute_schedule(args)
    if args.command == "codex-page":
        return codex.page(load_json(args.prepared.expanduser()), args.page)
    if args.command in ("codex-validate", "codex-save"):
        return execute_draft(args)
    if args.command in ("committee-validate", "committee-chair", "committee-save"):
        return execute_committee(args)
    if args.command == "review-prepare":
        return execute_review_prepare(args)
    if args.command == "review-validate":
        return execute_review_validate(args)
    with database(args.db) as connection:
        if args.command == "resolve":
            rows = connection.execute("SELECT cik, name, tickers, fetched_at FROM company WHERE dataset = 'sec'")
            return resolve_cached_company(rows, args.query)
        if args.command == "treasury-sync":
            client = treasury.TreasuryFixture(args.fixture) if args.fixture else treasury.TreasuryHTTP()
            return treasury.sync(connection, client, args.year or treasury.needed_years(args.as_of))
        if args.command == "sync":
            client = SecFixture(args.fixture) if args.fixture else sec_client(args.data_dir)
            return sync(connection, client, args.cik, archive_since=args.archive_since)
        if args.command == "audit":
            result = memo_audit.summarize(connection, cik=cik_number(args.cik) if args.cik else None,
                                          master=args.master, limit=args.limit)
            if args.format == "text":
                return memo_audit.summary_text(result, {key: master.name for key, master in MASTERS.items()})
            return result
        if args.command == "memos":
            return memo_index(connection, cik=cik_number(args.cik) if args.cik else None,
                              backend=args.backend, master=args.master, limit=args.limit)
        if args.command == "filings":
            return filings_at(connection, args.cik, args.as_of)
        if args.command == "filing-text":
            client = SecFixture(args.fixture) if args.fixture else sec_client(args.data_dir)
            return fetch_filing_text(connection, client, args.cik, args.as_of, args.mode, accessions=args.filing,
                                     refresh=args.refresh, extras=masters.get(args.master).sources(args.mode))
        if args.command == "facts":
            return facts_at(connection, args.cik, args.as_of, tag=args.tag, unit=args.unit,
                            all_versions=args.all_versions)
        if args.command == "peers-prepare":
            return execute_peers_prepare(connection, args)
        if args.command == "peers-save":
            return execute_peers_save(connection, args)
        if args.command == "codex-prepare":
            job = None
            if args.job is None:
                if not (args.cik and args.as_of):
                    raise ValueError("请同时提供 CIK 和 --as-of，或指定 --job")
                args.mode = args.mode or "full"
                args.master = args.master or DEFAULT_MASTER
                masters.get(args.master).plan(args.mode)
            else:
                if any((args.cik, args.as_of, args.mode, args.master, args.filing, args.revise)):
                    raise ValueError("--job 已固定研究范围，请勿同时指定 CIK、截止时点、大师、模式、申报或修订参数")
                job = monitor.job_scope(connection, args.job, include_status=True)
                args.cik, args.as_of, args.mode, args.master = (job[field] for field in ("cik", "as_of", "mode",
                                                                                         "master"))
                args.filing = job["accessions"]
                args.output = args.output or args.data_dir / "prepared" / f"job-{args.job}.json"
            skills = Skills(args.skills)
            scenarios = args.scenarios.expanduser().resolve() if args.scenarios else None
            spec = load_json(scenarios, decimals=True) if scenarios else None
            sources = fetch_for_research(connection, args) if job is None or job["status"] != "succeeded" else None
            rates = refresh_treasury(connection, args, spec)
            result = codex.prepare(connection, skills, args.cik, args.as_of, args.mode, spec=spec,
                                   revise=args.revise, accessions=args.filing, job_id=args.job, master=args.master)
            if sources is not None:
                result = {**result, "filing_text": sources}
            if rates is not None:
                result = {**result, "treasury": rates}
            if args.output and result["status"] == "ready":
                output = args.output.expanduser().resolve()
                protected = {args.db.with_name(args.db.name + suffix) for suffix in ("", "-wal", "-shm", "-journal")}
                if output in protected or output in {args.data_dir / "sec-user-agent", scenarios}:
                    raise ValueError("研究材料需要独立的输出文件")
                request = {
                    "version": 1, "database": str(args.db), "cik": cik_number(args.cik), "as_of": result["as_of"],
                    "master": args.master, "mode": args.mode, "accessions": args.filing, "revise": args.revise,
                    "scenarios": str(scenarios) if scenarios else None,
                }
                if args.job is not None:
                    request["job_id"] = args.job
                write_prepared(output, {**result, "request": request})
                evidence = result["research"]["evidence"]
                quoted = shlex.quote(str(output))
                draft_option = "" if result.get("reusable_memo_id") else " --draft draft.json"
                return {**{key: result[key] for key in ("status", "as_of", "master", "research_key", "baseline",
                                                        "skills", "dispatch", "draft_version")},
                        **{key: result[key] for key in ("job_id", "reusable_memo_id", "treasury") if key in result},
                        "classification": company_classes(evidence),
                        "output": str(output), "pages": len(codex.pages(result)),
                        "evidence_counts": {key: len(value) for key, value in evidence.items()
                                            if isinstance(value, list)},
                        **({"market_status": evidence["market_status"]} if "market_status" in evidence else {}),
                        "next": f"codex-page {quoted} --page 1",
                        "preflight": f"pantheon --db {shlex.quote(str(args.db))} "
                                     f"codex-validate --prepared {quoted}{draft_option}",
                        "review": f"pantheon --db {shlex.quote(str(args.db))} review-prepare --prepared {quoted}"
                                  f"{draft_option} --isolation {ISOLATION_HINT}"}
            return result
        if args.command == "committee-prepare":
            members = committee.panel(args.members, args.mode)
            scenarios = args.scenarios.expanduser().resolve() if args.scenarios else None
            spec = load_json(scenarios, decimals=True) if scenarios else None
            sources = fetch_for_research(connection, args, extras=masters.panel_sources(members, args.mode))
            rates = refresh_treasury(connection, args, spec)
            # The default panel (no --members) leaves out masters whose required evidence is missing.
            result = committee.prepare(connection, Skills(args.skills), args.cik, args.as_of, args.mode, args.members,
                                       spec=spec, revise=args.revise, accessions=args.filing)
            if rates is not None:
                result = {**result, "treasury": rates}
            if result["status"] == "ready":
                return write_committee(args, result, scenarios, sources)
            joined = result["members"]
            chosen = "" if list(joined) == list(committee.default_panel(args.mode)) else \
                f" --members {','.join(joined)}"
            result["show"] = (f"pantheon committee-show {cik_number(args.cik)} --as-of {args.as_of} "
                              f"--mode {args.mode}{chosen} --format markdown")
            return {**result, "filing_text": sources} if sources is not None else result
        if args.command == "committee-show":
            document = committee.show(connection, args.cik, args.as_of, args.mode, members=args.members)
            if args.format == "markdown":
                return committee.render(document, committee.member_documents(connection, document["id"]))
            return document
        if args.command == "show":
            document = show(connection, args.cik, args.as_of, args.mode, backend=args.backend, master=args.master)
            return report.render(document) if args.format == "markdown" else document
        if args.command == "scenario-template":
            output = args.output.expanduser().resolve()
            if output in {args.db, args.data_dir / "sec-user-agent"}:
                raise ValueError("情景模板需要独立的输出文件")
            draft = scenario_template.build(connection, args.cik, args.as_of)
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8") as target:
                target.write(json.dumps(draft, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
            return {"output": str(output), "basis": [row["role"] for row in draft["basis"]],
                    "scenarios": [item["name"] for item in draft["scenarios"]], "gaps": draft["template"]["gaps"],
                    "owner_earnings_candidate": any("cash_flow_candidates" in item for item in draft["scenarios"]),
                    "growth_range": draft["template"]["growth_range"] is not None,
                    "next": f"填写假设后运行 codex-prepare {args.cik} --as-of {args.as_of} --scenarios {output}"}
        if args.command == "usage":
            return attempts_at(connection, limit=args.limit)
        if args.command == "monitor-status":
            result = monitor.status(connection, args.limit)
            return monitor.status_text(result) if args.format == "text" else result
        if args.command == "watch":
            if args.archive_since and not args.sync_sec:
                raise ValueError("--archive-since 需要 --sync-sec")
            client = sec_client(args.data_dir) if args.sync_sec else None
            result = check_watchlist(
                connection, args.csv, args.as_of, args.mode, client, args.archive_since, backend=args.backend,
                master=args.master,
            )
            return watch_text(result) if args.format == "text" else result
        if args.command == "screen":
            if args.archive_since and not args.sync_sec:
                raise ValueError("--archive-since 需要 --sync-sec")
            output = args.output.expanduser().resolve() if args.output else None
            if output and output in {args.csv.resolve(), args.db, args.data_dir / "sec-user-agent"}:
                raise ValueError("筛查结果需要独立的输出文件")
            result = screen.screen_universe(
                connection, args.csv, args.as_of, limit=args.limit, years=args.years,
                review_limit=min(3, args.limit // 10) if args.review_limit is None else args.review_limit,
                client=sec_client(args.data_dir) if args.sync_sec else None, archive_since=args.archive_since,
                universe_source=args.universe_source,
            )
            if output:
                screen.write_report(output, result)
            if args.format == "text":
                return screen.screen_text(result, output=output)
            if output:
                return {**{key: value for key, value in result.items() if key != "rows"}, "output": str(output)}
            return result
        if args.command == "screen-review":
            result = screen.shortlist_review(connection, load_json(args.report), backend=args.backend, limit=args.limit,
                                             promotions=load_json(args.promotions) if args.promotions else None,
                                             master=args.master)
            if args.promotions_template:
                target = args.promotions_template.expanduser().resolve()
                if target in {args.report.resolve(), args.db, args.data_dir / "sec-user-agent"}:
                    raise ValueError("晋级理由模板需要独立的输出文件")
                template, alternatives = screen.promotion_template(result)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("x", encoding="utf-8") as handle:
                    handle.write(json.dumps(template, ensure_ascii=False, indent=2) + "\n")
                result = {**result, "promotions_template": {
                    "file": str(target), "candidates": list(template), "alternatives": alternatives,
                    "fields": {"alternative": "对照公司代码，须是同一截止时点已完成快筛、本轮不晋级的公司",
                               "reason": "为什么先研究这家而不是对照公司", "if_supported": "待证问题被证实后的下一步",
                               "if_refuted": "被证伪后的处理", "review_resolution": "边界复核公司：原问题如何解决及所引快筛证据编号"},
                    "next": f"填写后运行 pantheon screen-review {args.report} --promotions {target}；不晋级的公司从文件中删除",
                }}
            if args.output:
                output = args.output.expanduser().resolve()
                inputs = {args.report.resolve(), args.db, args.data_dir / "sec-user-agent"}
                if args.promotions:
                    inputs.add(args.promotions.resolve())
                if output in inputs:
                    raise ValueError("快筛对照需要独立的输出文件")
                screen.write_report(output, result)
                return {**result, "output": str(output)}
            return result
    raise ValueError(f"未知命令 {args.command}")


def main(argv=None):
    root = parser()
    try:
        args = root.parse_args(argv)
        result = execute(args)
        if result is not None:
            print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        if args.command == "doctor" and (args.check_sec or args.check_treasury):
            checks = {**result.get("sec_connection", {}), **result.get("treasury_connection", {})}
            return int(any(check["status"] == "failed" for check in checks.values()))
        if args.command == "codex-validate" and result["status"] in {"invalid", "stale"}:
            return 1
        if args.command in ("committee-validate", "committee-chair") and result["status"] not in {"valid", "ready"}:
            return 1
        if args.command in ("review-prepare", "review-validate") and result["status"] not in {"valid", "ready"}:
            return 1
        if args.command == "peers-save" and result["status"] != "saved":
            return 1
        return 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, ImportError, KeyError, TypeError, sqlite3.Error, csv.Error) as error:
        print(f"pantheon: {error}", file=sys.stderr)
        return 1
