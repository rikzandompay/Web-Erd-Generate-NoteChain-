# backend/prd.py
"""
PRD generator in three stages, following the "PRD Pro" workflow:

    0. questions          five clarifying questions about the idea, with answer chips
    1. idea   (struktur)  problem statement, solution, features per phase, MVP scope, non-goals
    2. plan   (rencana)   user journey + use case text, architecture, SQL DDL, API spec, AI tools
    3. tasks  (fitur)     atomic, dependency-ordered tasks for an AI coding agent

Every stage is one call to the same OpenAI-compatible model as the chat, answering
JSON. The answer is checked before it is returned: the DDL must parse with this app's
SQL parser, the use case text must build without line errors, and the tasks must have
unique ids and no missing or circular dependencies. When a check fails the model gets
one repair round; whatever is still wrong is reported, never hidden.

Nothing is stored: the browser sends the whole state with every request.

The model is the chat's (AI_*) unless PRD_AI_MODEL is set: then PRD_AI_BASE_URL,
PRD_AI_API_KEY and PRD_AI_MODEL are used together, so the PRD can run on another
provider (a 9Router proxy, say) without the chat's key ever being sent there.
"""

import json
import os
import re
from typing import Any

from chat import ChatError, call_model, check_rate_limit, clean_reply  # type: ignore
from data_dictionary import HEADERS as DICTIONARY_HEADERS, dictionary_rows  # type: ignore
from prd_consistency import plan_consistency, tasks_consistency, traceability  # type: ignore
from prd_instruction import MAX_TASKS, instruction  # type: ignore
from sql_parser import parse_sql  # type: ignore
from uml import generate_uml  # type: ignore
from usecase import parse_usecase  # type: ignore

STACK_FIELDS = ('frontend', 'backend', 'database', 'deployment')
SKILLS = ('pemula', 'menengah', 'pro')
BUDGETS = ('zero cost', 'free tier', 'paid')
LANGUAGES = ('Bahasa Indonesia', 'English')
MAX_IDEA_CHARS = 2000
MAX_ANSWERS = 8
MAX_CONTEXT_CHARS = 8000
MAX_SQL_CHARS = 60000


# ── Input ────────────────────────────────────────────────────────────────────

def _text(value: Any, limit: int) -> str:
    return str(value or '').strip()[:limit]


def clean_answers(raw: Any) -> list[dict[str, str]]:
    """Answers to the clarifying questions; skipped ones are simply left out."""
    out = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            q, a = _text(item.get('question'), 300), _text(item.get('answer'), 600)
            if q and a:
                out.append({'question': q, 'answer': a})
    return out[:MAX_ANSWERS]


def clean_input(raw: dict[str, Any], need_stack: bool = True) -> dict[str, Any]:
    """The wizard's answers, trimmed and checked. Raises ChatError naming every missing field."""
    raw = raw or {}
    stack, constraints, context = raw.get('stack') or {}, raw.get('constraints') or {}, raw.get('context') or {}
    language = _text(raw.get('language'), 40)
    data = {
        'idea_text': _text(raw.get('idea_text'), MAX_IDEA_CHARS),
        'answers': clean_answers(raw.get('answers')),
        'language': language if language in LANGUAGES else LANGUAGES[0],
        'stack': {f: _text(stack.get(f), 60) for f in STACK_FIELDS},
        'constraints': {'skill': _text(constraints.get('skill'), 20).lower(),
                        'budget': _text(constraints.get('budget'), 20).lower()},
        'context': {'text': _text(context.get('text'), MAX_CONTEXT_CHARS),
                    'sql_text': _text(context.get('sql_text'), MAX_SQL_CHARS)},
    }
    missing = []
    if len(data['idea_text']) < 10:
        missing.append('deskripsi ide (minimal satu kalimat)')
    if need_stack:
        missing += [f'tech stack {f}' for f in STACK_FIELDS if not data['stack'][f]]
        if data['constraints']['skill'] not in SKILLS:
            missing.append('tingkat keahlian')
        if data['constraints']['budget'] not in BUDGETS:
            missing.append('budget infra')
    if missing:
        raise ChatError('Lengkapi dulu: ' + ', '.join(missing) + '.')
    return data


def _schema_summary(sql_text: str) -> str:
    """An uploaded .sql as a short table list, so the model sees the old schema without the whole file."""
    if not sql_text:
        return ''
    try:
        schema = parse_sql(sql_text)
    except ValueError:
        return ''
    refs = {(r['from_table'], r['from_column']): f"{r['to_table']}.{r['to_column']}" for r in schema['relations']}
    lines = []
    for table in schema['tables']:
        cols = []
        for c in table['columns']:
            mark = ' PK' if c.get('is_pk') else ''
            if (table['name'], c['name']) in refs:
                mark += f" FK->{refs[(table['name'], c['name'])]}"
            cols.append(f"{c['name']} {c['type']}{mark}")
        lines.append(f"- {table['name']}: " + ', '.join(cols))
    return '\n'.join(lines)


def _brief(data: dict[str, Any]) -> str:
    """The wizard's answers as one message for the model."""
    s, c, ctx = data['stack'], data['constraints'], data['context']
    parts = ['ISIAN PENGGUNA', f"Ide: {data['idea_text']}", f"Bahasa dokumen: {data['language']}"]
    if data['answers']:
        parts.append('Jawaban pertanyaan klarifikasi:')
        parts += [f"- {a['question']} -> {a['answer']}" for a in data['answers']]
    if all(s.values()):
        parts.append(f"Tech stack: frontend {s['frontend']}, backend {s['backend']}, database {s['database']}, deployment {s['deployment']}")
    if c['skill'] in SKILLS and c['budget'] in BUDGETS:
        parts.append(f"Tingkat keahlian: {c['skill']}. Budget infra: {c['budget']}.")
    if ctx['text']:
        parts.append(f"Konteks eksisting (aturan bisnis, API lama):\n{ctx['text']}")
    if summary := _schema_summary(ctx['sql_text']):
        parts.append(f'Skema database lama (pertahankan dan kembangkan, jangan dibuang):\n{summary}')
    return '\n'.join(parts)


# ── Model answers ────────────────────────────────────────────────────────────

def parse_json(text: str) -> dict[str, Any]:
    """The JSON object in a model reply, with code fences or stray text around it removed."""
    text = clean_reply(text)
    try:
        value = json.loads(text)
    except ValueError:
        start, end = text.find('{'), text.rfind('}')
        if start < 0 or end <= start:
            raise ValueError('balasan bukan JSON')
        value = json.loads(text[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError('balasan bukan objek JSON')
    return value


def _strings(value: Any, limit: int = 40) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [str(v).strip() for v in (value or []) if str(v).strip()][:limit] if isinstance(value, list) else []


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def normalize_features(raw: Any) -> list[dict[str, Any]]:
    """Features with a phase (1 = MVP … 4) and their sub-features, ordered by phase."""
    out = []
    for f in _dicts(raw)[:12]:
        name = _text(f.get('name'), 80)
        if not name:
            continue
        try:
            phase = min(4, max(1, int(f.get('phase') or 1)))
        except (TypeError, ValueError):
            phase = 1
        out.append({'name': name, 'phase': phase, 'description': _text(f.get('description'), 800),
                    'user_story': _text(f.get('user_story'), 400),
                    'sub_features': _strings(f.get('sub_features'), 8), 'acceptance': _strings(f.get('acceptance'), 6)})
    return sorted(out, key=lambda f: f['phase'])


def _records(value: Any, fields: dict[str, int], lists: dict[str, int] | None = None, limit: int = 15) -> list[dict[str, Any]]:
    """A list of small objects, each text field trimmed to its length; entries with nothing in them dropped."""
    out = []
    for item in _dicts(value)[:limit]:
        row: dict[str, Any] = {k: _text(item.get(k), n) for k, n in fields.items()}
        row.update({k: _strings(item.get(k), n) for k, n in (lists or {}).items()})
        if any(row.values()):
            out.append(row)
    return out


def normalize_questions(answer: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for q in _dicts(answer.get('questions'))[:6]:
        question = _text(q.get('question'), 300)
        kind = q.get('type') if q.get('type') in ('text', 'single', 'multi') else 'single'
        options = [o[:40] for o in _strings(q.get('options'), 6)] if kind != 'text' else []
        if question and (kind == 'text' or len(options) >= 2):
            out.append({'question': question, 'type': kind, 'options': options})
    if len(out) < 3:
        raise ValueError('minimal 3 pertanyaan dengan pilihan jawaban')
    return out


def normalize_idea(answer: dict[str, Any]) -> dict[str, Any]:
    idea = answer.get('idea') if isinstance(answer.get('idea'), dict) else {}
    out = {
        'product_name': _text(idea.get('product_name'), 80),
        'overview': _text(idea.get('overview'), 2500),
        'problem_statement': _text(idea.get('problem_statement'), 1000),
        'solution': _text(idea.get('solution'), 1000),
        'target_users': _strings(idea.get('target_users'), 10),
        'personas': _records(idea.get('personas'), {'role': 60, 'description': 400},
                             {'goals': 5, 'pain_points': 5}, limit=8),
        'core_value': _text(idea.get('core_value'), 300),
        'mvp_scope': _strings(idea.get('mvp_scope'), 12),
        'non_goals': _strings(idea.get('non_goals'), 10),
        'functional_requirements': _records(idea.get('functional_requirements'),
                                            {'id': 10, 'feature': 80, 'requirement': 500, 'priority': 20}, limit=25),
        'non_functional_requirements': _records(idea.get('non_functional_requirements'),
                                                {'category': 40, 'title': 80, 'description': 500}, limit=10),
        'success_metrics': _records(idea.get('success_metrics'), {'metric': 150, 'target': 150, 'how': 250}, limit=8),
        'risks': _records(idea.get('risks'), {'risk': 250, 'impact': 250, 'mitigation': 400}, limit=8),
        'features': normalize_features(idea.get('features')),
    }
    if not out['mvp_scope']:                         # the first phase is the MVP
        out['mvp_scope'] = [f['name'] for f in out['features'] if f['phase'] == 1]
    if not (out['problem_statement'] and out['solution'] and out['features']):
        raise ValueError('problem_statement, solution, dan features wajib terisi')
    if out['product_name'].lower() == 'erd generator':
        out['product_name'] = ''                     # the tool's own name, not the user's product
    return out


def idea_depth(idea: dict[str, Any]) -> list[str]:
    """Where the idea is still a bare list instead of a written-out PRD."""
    problems = []
    if len(idea['overview'].split()) < 60:
        problems.append('overview terlalu singkat; tulis 2 sampai 3 paragraf (100 sampai 200 kata).')
    if len(idea['functional_requirements']) < 5:
        problems.append('functional_requirements minimal 5 butir untuk fitur phase 1.')
    if len(idea['non_functional_requirements']) < 3:
        problems.append('non_functional_requirements minimal 3 butir.')
    bare = [f['name'] for f in idea['features'] if f['phase'] == 1 and (not f['description'] or not f['acceptance'])]
    if bare:
        problems.append('Fitur phase 1 tanpa description atau acceptance: ' + ', '.join(bare) + '.')
    phase_one = {f['name'] for f in idea['features'] if f['phase'] == 1}
    stray = sorted({r['feature'] for r in idea['functional_requirements'] if r['feature'] and r['feature'] not in phase_one})
    if stray:
        problems.append('functional_requirements merujuk fitur yang bukan phase 1 atau namanya tidak persis: ' + ', '.join(stray) + '.')
    return problems


def plan_depth(plan: dict[str, Any], idea: dict[str, Any]) -> list[str]:
    problems = []
    if len(plan['architecture_overview'].split()) < 40:
        problems.append('architecture_overview terlalu singkat; tulis 2 paragraf tentang alur data antar-lapisan.')
    phase_one = [f for f in idea.get('features') or [] if f.get('phase') == 1]
    if len(plan['user_flows']) < min(len(phase_one), 2):
        problems.append('user_flows harus berisi satu alur rinci untuk setiap fitur phase 1.')
    return problems


def normalize_plan(answer: dict[str, Any]) -> dict[str, Any]:
    plan = answer.get('plan') if isinstance(answer.get('plan'), dict) else {}
    out = {
        'user_journey': _strings(plan.get('user_journey'), 20),
        'user_flows': _records(plan.get('user_flows'), {'name': 120, 'feature': 120, 'actor': 60},
                               {'steps': 12, 'edge_cases': 6}, limit=12),
        'usecase_text': str(plan.get('usecase_text') or '').strip(),
        'architecture_overview': _text(plan.get('architecture_overview'), 2500),
        'architecture': [{'layer': _text(a.get('layer'), 40), 'choice': _text(a.get('choice'), 120),
                          'reason': _text(a.get('reason'), 300)} for a in _dicts(plan.get('architecture'))],
        'ddl': clean_reply(str(plan.get('ddl') or '')),
        'entities': [{'name': _text(e.get('name'), 60), 'purpose': _text(e.get('purpose'), 300)}
                     for e in _dicts(plan.get('entities'))],
        'api': [{'method': _text(a.get('method'), 10).upper() or 'GET', 'path': _text(a.get('path'), 200),
                 'summary': _text(a.get('summary'), 300),
                 'request': a.get('request') if isinstance(a.get('request'), (dict, list)) else {},
                 'response': a.get('response') if isinstance(a.get('response'), (dict, list)) else {},
                 'errors': _strings(a.get('errors'), 10)} for a in _dicts(plan.get('api'))],
        'ai_tools': [{'name': _text(t.get('name'), 60), 'description': _text(t.get('description'), 300),
                      'parameters': t.get('parameters') if isinstance(t.get('parameters'), dict) else {}}
                     for t in _dicts(plan.get('ai_tools'))],
        # The model's own mapping, checked in prd_consistency.py
        'usecase_features': [{'usecase': _text(m.get('usecase'), 120), 'feature': _text(m.get('feature'), 120)}
                             for m in _dicts(plan.get('usecase_features')) if m.get('usecase')],
        'coverage': [{'sub_feature': _text(c.get('sub_feature'), 120), 'tables': _strings(c.get('tables'), 8),
                      'endpoint': _text(c.get('endpoint'), 200)}
                     for c in _dicts(plan.get('coverage')) if c.get('sub_feature')],
    }
    if not out['ddl'] or not out['usecase_text']:
        raise ValueError('ddl dan usecase_text wajib terisi')
    return out


def plan_checks(plan: dict[str, Any]) -> dict[str, list[str]]:
    """What is wrong with the plan's SQL and use case text, in words a person can act on."""
    ddl_errors: list[str] = []
    try:
        schema = parse_sql(plan['ddl'])
        names = {t['name'] for t in schema['tables']}
        for t in schema['tables']:
            if not any(c.get('is_pk') for c in t['columns']):
                ddl_errors.append(f"Tabel {t['name']} belum punya PRIMARY KEY.")
        for r in schema['relations']:
            if r['to_table'] not in names:
                ddl_errors.append(f"Kolom {r['from_table']}.{r['from_column']} merujuk tabel {r['to_table']} yang tidak ada.")
    except ValueError as exc:
        ddl_errors.append(str(exc))
    usecase = generate_uml('usecase', plan['usecase_text'])
    usecase_errors = [f"Baris {e['line']}: {e['message']}" for e in usecase['errors']]
    if not usecase['pages'] and not usecase_errors:
        usecase_errors.append('Teks use case tidak menghasilkan diagram.')
    # The diagram reads left to right: someone gives the input, someone receives the output
    model, _ = parse_usecase('', [(n, line) for n, line in enumerate(plan['usecase_text'].splitlines(), start=1)])
    if model.usecases and 'R' not in model.actors.values():
        usecase_errors.append('Belum ada aktor <<sekunder>> di kanan yang menerima hasil.')
    for actor in model.actors:
        if '"' in actor or re.search(r'\sas\s', actor):
            usecase_errors.append(f'Aktor {actor} memakai alias atau tanda kutip; tulis namanya langsung, misalnya actor Admin Prodi.')
    squash = {a: re.sub(r'[^a-z0-9]', '', a.lower()) for a in model.actors}
    for right in (a for a, side in model.actors.items() if side == 'R'):
        for left in (a for a, side in model.actors.items() if side == 'L'):
            if squash[left] and squash[right] and (squash[left] in squash[right] or squash[right] in squash[left]):
                usecase_errors.append(f'Aktor {left} dan {right} tampaknya pihak yang sama; tulis sekali saja.')
    return {'ddl_errors': ddl_errors, 'usecase_errors': usecase_errors}


def order_tasks(raw: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Tasks cleaned and sorted so every task comes after the ones it depends on; plus what is wrong."""
    tasks, errors, seen = [], [], set()
    for i, t in enumerate(_dicts(raw), start=1):
        tid = _text(t.get('id'), 10) or f'T{i:02d}'
        if tid in seen:
            errors.append(f'ID {tid} dipakai lebih dari sekali.')
            continue
        seen.add(tid)
        tasks.append({'id': tid, 'title': _text(t.get('title'), 200), 'description': _text(t.get('description'), 800),
                      'feature': _text(t.get('feature'), 120), 'usecase': _text(t.get('usecase'), 120),
                      'tables': _strings(t.get('tables'), 12), 'endpoints': _strings(t.get('endpoints'), 8),
                      'steps': _strings(t.get('steps'), 8),
                      'depends_on': _strings(t.get('depends_on'), 20), 'files': _strings(t.get('files'), 10),
                      'acceptance': _strings(t.get('acceptance'), 6)})
    for t in tasks:
        missing = [d for d in t['depends_on'] if d not in seen]
        if missing:
            errors.append(f"{t['id']} bergantung pada {', '.join(missing)} yang tidak ada.")
            t['depends_on'] = [d for d in t['depends_on'] if d in seen]

    # Kahn's algorithm, keeping the model's order among tasks that are ready together
    position = {t['id']: i for i, t in enumerate(tasks)}
    waiting = {t['id']: set(t['depends_on']) - {t['id']} for t in tasks}
    if any(t['id'] in t['depends_on'] for t in tasks):
        errors.extend(f"{t['id']} bergantung pada dirinya sendiri." for t in tasks if t['id'] in t['depends_on'])
    ordered: list[dict[str, Any]] = []
    done: set[str] = set()
    while len(ordered) < len(tasks):
        ready = [t for t in tasks if t['id'] not in done and waiting[t['id']] <= done]
        if not ready:
            stuck = sorted((t['id'] for t in tasks if t['id'] not in done), key=position.get)
            errors.append('Dependensi melingkar di antara ' + ', '.join(stuck) + '.')
            ordered.extend(t for t in tasks if t['id'] not in done)
            break
        first = min(ready, key=lambda t: position[t['id']])
        ordered.append(first)
        done.add(first['id'])
    return ordered, errors


# ── Stages ───────────────────────────────────────────────────────────────────

def model_prefix() -> str:
    """PRD_AI when the PRD has a model of its own, else the chat's AI settings."""
    return 'PRD_AI' if os.environ.get('PRD_AI_MODEL', '').strip() else 'AI'


def ask_model(messages: list[dict[str, str]], prefix: str, skill: str = '') -> str:
    """
    One model call. With PRD_AI_MODEL set, the user's skill level can pick its own model through
    PRD_AI_MODEL_PEMULA, PRD_AI_MODEL_MENENGAH and PRD_AI_MODEL_PRO; a level left empty uses PRD_AI_MODEL.
    """
    model = os.environ.get(f'{prefix}_MODEL_{skill.upper()}', '').strip() if prefix == 'PRD_AI' and skill else ''
    return call_model(messages, prefix, model) if model else call_model(messages, prefix)


def _ask(stage: str, skill: str, content: str, check) -> tuple[Any, list[str], dict[str, Any]]:
    """
    One stage: ask, parse, check. `check(answer)` returns (result, problems).
    With problems the model gets one repair round and the better of the two answers wins.
    """
    conversation = [{'role': 'system', 'content': instruction(stage, skill)}, {'role': 'user', 'content': content}]

    def attempt(reply: str):
        try:
            answer = parse_json(reply)
            result, problems = check(answer)
            return result, problems, answer
        except (ValueError, TypeError) as exc:
            return None, [f'Format balasan tidak sesuai: {exc}.'], {}

    prefix = model_prefix()
    reply = ask_model(conversation, prefix, skill)
    result, problems, answer = attempt(reply)
    if problems:
        retry = [*conversation, {'role': 'assistant', 'content': reply}, {
            'role': 'user',
            'content': 'Balasan tadi punya masalah:\n- ' + '\n- '.join(problems[:10]) +
                       '\nKirim ulang objek JSON LENGKAP yang sudah diperbaiki, tetap tanpa penjelasan.'}]
        fixed = attempt(ask_model(retry, prefix, skill))
        if fixed[0] is not None and (result is None or len(fixed[1]) <= len(problems)):
            result, problems, answer = fixed
    if result is None:
        raise ChatError('AI belum memberi jawaban yang bisa dibaca: ' + problems[0] + ' Coba lagi.', 502)
    return result, problems, answer


def _assumptions(answer: dict[str, Any]) -> list[str]:
    return _strings(answer.get('assumptions'), 15)


# Used when the model's questions cannot be read, so the wizard never gets stuck
FALLBACK_QUESTIONS = [
    {'question': 'Ceritakan seseorang yang butuh aplikasi ini. Sekarang mereka melakukan apa untuk mengatasi masalahnya?',
     'type': 'text', 'options': []},
    {'question': 'Siapa saja yang akan memakai aplikasi ini?', 'type': 'multi',
     'options': ['Admin', 'Pelanggan', 'Staf', 'Pemilik', 'Publik']},
    {'question': 'Saat pertama membuka aplikasi, satu hal apa yang harus langsung bisa dilakukan?', 'type': 'single',
     'options': ['Daftar atau masuk', 'Input data', 'Lihat informasi', 'Melakukan transaksi']},
    {'question': 'Apa yang membuat aplikasi ini lebih baik daripada cara sekarang?', 'type': 'single',
     'options': ['Lebih cepat', 'Lebih akurat', 'Lebih gampang', 'Gratis']},
    {'question': 'Apa yang membuat pengguna kembali memakai aplikasi ini?', 'type': 'single',
     'options': ['Laporan rutin', 'Notifikasi', 'Riwayat tersimpan', 'Fitur sosial']},
]


def prd_questions(raw_input: dict[str, Any], visitor: str) -> dict[str, Any]:
    """Five questions that make the idea concrete, each with answer chips."""
    data = clean_input(raw_input, need_stack=False)
    check_rate_limit(visitor)

    def check(answer):
        return normalize_questions(answer), []

    try:
        questions, _, _ = _ask('questions', '', _brief(data), check)      # asked before a skill level is chosen
        return {'questions': questions, 'fallback': False}
    except ChatError as exc:
        if exc.status != 502:                        # limit reached or model down: say so
            raise
        return {'questions': FALLBACK_QUESTIONS, 'fallback': True}


def prd_idea(raw_input: dict[str, Any], visitor: str) -> dict[str, Any]:
    data = clean_input(raw_input)
    check_rate_limit(visitor)

    def check(answer):
        idea = normalize_idea(answer)
        return idea, idea_depth(idea)

    idea, _, answer = _ask('idea', data['constraints']['skill'], _brief(data), check)
    return {'idea': idea, 'assumptions': _assumptions(answer)}


def _earlier(normalize, key: str, value: Any, stage: str) -> dict[str, Any]:
    """A stage result sent back by the browser (possibly edited), checked again."""
    if not value:
        raise ChatError(f'Selesaikan tahap {stage} dulu.')
    try:
        return normalize({key: value})
    except ValueError as exc:
        raise ChatError(f'Hasil tahap {stage} tidak lengkap: {exc}.')


def prd_plan(raw_input: dict[str, Any], idea: dict[str, Any], visitor: str) -> dict[str, Any]:
    data = clean_input(raw_input)
    idea = _earlier(normalize_idea, 'idea', idea, '1 (Ide)')
    check_rate_limit(visitor)
    content = _brief(data) + '\n\nHASIL TAHAP 1 (IDE)\n' + json.dumps(idea, ensure_ascii=False)

    def all_checks(plan):
        return {**plan_checks(plan), 'consistency': plan_consistency(idea, plan)}

    def check(answer):
        plan = normalize_plan(answer)
        checks = all_checks(plan)
        return plan, [*(f'DDL: {e}' for e in checks['ddl_errors']), *(f'Use case: {e}' for e in checks['usecase_errors']),
                      *(f'Tidak sinkron dengan tahap Ide: {e}' for e in checks['consistency']), *plan_depth(plan, idea)]

    plan, _, answer = _ask('plan', data['constraints']['skill'], content, check)
    return {'plan': plan, 'assumptions': _assumptions(answer), 'checks': all_checks(plan)}


MAX_DIAGRAM_CHARS = 6000


def clean_diagrams(raw: Any) -> dict[str, str]:
    """The sequence and activity texts of the diagram bundle, when the browser has made one."""
    raw = raw if isinstance(raw, dict) else {}
    return {k: str(raw.get(k) or '').strip()[:MAX_DIAGRAM_CHARS] for k in ('sequence', 'activity') if str(raw.get(k) or '').strip()}


def usecase_actors(usecase_text: str) -> dict[str, list[str]]:
    """Every use case of the diagram with the actors linked to it, in the order written."""
    model, _ = parse_usecase('', [(n, line) for n, line in enumerate(usecase_text.splitlines(), start=1)])
    out: dict[str, list[str]] = {}
    for uc in model.usecases:
        ends = [r.src if r.dst == f'({uc})' else r.dst for r in model.rels if f'({uc})' in (r.src, r.dst)]
        out[uc] = list(dict.fromkeys(a for a in ends if not a.startswith('(')))
    return out


def diagram_reference(idea: dict[str, Any], plan: dict[str, Any], diagrams: dict[str, str] | None = None) -> str:
    """
    What the diagrams show, as names the tasks must use exactly: the ERD's tables and columns, the use cases with
    their actors and feature, the endpoints, and (when made) the sequence and activity texts.
    """
    lines = ['RUJUKAN DIAGRAM (tulis nama persis seperti di sini)']
    try:
        schema = parse_sql(plan['ddl'])
        lines.append('Tabel di ERD:')
        lines += [f"- {t['name']}: " + ', '.join(c['name'] for c in t['columns']) for t in schema['tables']]
    except ValueError:
        pass
    feature_of = {' '.join(m['usecase'].lower().split()): m['feature'] for m in plan.get('usecase_features') or []}
    usecases = usecase_actors(plan['usecase_text'])
    if usecases:
        lines.append('Use case di diagram (aktor -> use case, fitur):')
        for uc, actors in usecases.items():
            feature = feature_of.get(' '.join(uc.lower().split()), '')
            lines.append(f"- {', '.join(actors) or '?'} -> {uc}" + (f' (fitur {feature})' if feature else ''))
    lines.append('Endpoint di API Spec: ' + '; '.join(f"{a['method']} {a['path']}" for a in plan.get('api') or []))
    phase_one = [f['name'] for f in idea.get('features') or [] if f.get('phase') == 1]
    lines.append('Fitur Fase 1: ' + ', '.join(phase_one))
    for kind, label in (('sequence', 'SEQUENCE DIAGRAM'), ('activity', 'ACTIVITY DIAGRAM')):
        if (diagrams or {}).get(kind):
            lines += ['', f'{label} YANG SUDAH DIBUAT (langkah task mengikuti alur ini):', diagrams[kind]]
    return '\n'.join(lines)


def prd_tasks(raw_input: dict[str, Any], idea: dict[str, Any], plan: dict[str, Any], visitor: str,
              diagrams: dict[str, Any] | None = None) -> dict[str, Any]:
    data = clean_input(raw_input)
    idea = _earlier(normalize_idea, 'idea', idea, '1 (Ide)')
    plan = _earlier(normalize_plan, 'plan', plan, '2 (Rencana)')
    check_rate_limit(visitor)
    skill = data['constraints']['skill']
    limit = MAX_TASKS.get(skill, 30)
    content = (_brief(data) + '\n\nHASIL TAHAP 1 (IDE)\n' + json.dumps(idea, ensure_ascii=False) +
               '\n\nHASIL TAHAP 2 (RENCANA)\n' + json.dumps(plan, ensure_ascii=False) +
               '\n\n' + diagram_reference(idea, plan, clean_diagrams(diagrams)))

    def check(answer):
        tasks, problems = order_tasks(answer.get('tasks'))
        if not tasks:
            raise ValueError('daftar tasks kosong')
        if len(tasks) > limit:
            problems.append(f'Ada {len(tasks)} task, batasnya {limit}. Gabungkan task yang terlalu kecil.')
        return tasks, problems + tasks_consistency(plan, tasks, idea)

    tasks, problems, answer = _ask('tasks', skill, content, check)
    return {'tasks': tasks[:limit], 'assumptions': _assumptions(answer), 'problems': problems}


# ── Markdown ─────────────────────────────────────────────────────────────────

def slug(name: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')[:60] or 'prd'


def _cell(text: Any) -> str:
    return str(text).replace('|', '\\|').replace('\n', ' ')


def _bullets(items: list[str]) -> str:
    items = [str(i).strip() for i in items or [] if str(i).strip()]     # lines left empty while editing
    return '\n'.join(f'- {i}' for i in items) if items else '_Belum diisi._'


def _cleaned(normalize, key: str, value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not value:
        return {}
    try:
        return normalize({key: value})
    except (ValueError, TypeError, KeyError, AttributeError):
        return value


def _paragraphs(text: Any) -> list[str]:
    """Prose split on blank lines, each paragraph followed by an empty line."""
    out = []
    for part in re.split(r'\n\s*\n', str(text or '').strip()):
        if part.strip():
            out += [' '.join(part.split()), '']
    return out


def _data_dictionary(ddl: str) -> list[str]:
    """Every column of every table, read from the SQL itself (with its -- comments as descriptions)."""
    try:
        tables = dictionary_rows(parse_sql(ddl))
    except ValueError:
        return []
    out = ['### Kamus Data', '']
    for name, rows in tables:
        out += [f'#### Tabel `{name}`', '', '| ' + ' | '.join(DICTIONARY_HEADERS) + ' |',
                '|' + '|'.join('---' for _ in DICTIONARY_HEADERS) + '|',
                *['| ' + ' | '.join(_cell(c) or '-' for c in row) + ' |' for row in rows], '']
    return out


def _codes(items: list[str]) -> str:
    return ', '.join(f'`{i}`' for i in items)


def _tasks_markdown(tasks: list[dict[str, Any]]) -> list[str]:
    """
    An overview table, then every task written out with the feature, use case, tables and endpoints it touches,
    so each one can be found again in the diagrams. Tasks from before those fields existed show what they have.
    """
    linked = any(t.get('feature') or t.get('usecase') for t in tasks)
    head = '| ID | Judul | Fitur / Use case | Bergantung |' if linked else '| ID | Judul | Bergantung |'
    body = ['Kerjakan berurutan; sebuah task baru dimulai setelah semua task di kolom "Bergantung" selesai. '
            'Nama tabel, endpoint, dan use case sama persis dengan ERD, API Spec, dan diagram use case di atas.', '',
            head, '|---|---|---|---|' if linked else '|---|---|---|']
    for t in tasks:
        where = ' / '.join(dict.fromkeys(x for x in (t.get('feature'), t.get('usecase')) if x)) or 'Fondasi'
        cols = [t['id'], _cell(t.get('title', '')), *([_cell(where)] if linked else []),
                ', '.join(t.get('depends_on') or []) or '-']
        body.append('| ' + ' | '.join(cols) + ' |')
    body += ['', '### Rincian', '']
    for t in tasks:
        body += [f"#### {t['id']}. {t.get('title', '')}", '']
        if t.get('description'):
            body += [t['description'], '']
        facts = [('Fitur', t.get('feature')), ('Use case', t.get('usecase')),
                 ('Tabel', _codes(t.get('tables') or [])), ('Endpoint', _codes(t.get('endpoints') or [])),
                 ('Bergantung pada', ', '.join(t.get('depends_on') or [])), ('File', _codes(t.get('files') or []))]
        facts = [f'- **{k}:** {v}' for k, v in facts if v]
        if facts:
            body += [*facts, '']
        steps = [s for s in t.get('steps') or [] if str(s).strip()]
        if steps:
            body += ['**Langkah:**', '', *(f'{n}. {s}' for n, s in enumerate(steps, start=1)), '']
        if t.get('acceptance'):
            body += ['**Kriteria selesai:**', '', _bullets(t['acceptance']), '']
    return body[:-1]


def render_prd_markdown(state: dict[str, Any], date: str = '') -> str:
    """The whole PRD as Markdown; a stage that has not been made yet is marked, not left out."""
    state = state or {}
    raw = state.get('input') or {}
    # The state comes from the browser: cleaned the same way as a fresh AI answer, when it is complete enough
    idea = _cleaned(normalize_idea, 'idea', state.get('idea'))
    plan = _cleaned(normalize_plan, 'plan', state.get('plan'))
    tasks = state.get('tasks') or []
    stack, cons = raw.get('stack') or {}, raw.get('constraints') or {}
    pending = '_Belum dibuat. Jalankan tahap ini di ERD Generator._'
    name = idea.get('product_name') or 'Produk Baru'
    sections: list[tuple[str, list[str]]] = []

    if idea:
        body = [*_paragraphs(idea.get('overview')),
                f"**Masalah.** {idea.get('problem_statement', '')}", '',
                f"**Solusi inti.** {idea.get('solution', '')}", '',
                f"**Target pengguna.** {', '.join(idea.get('target_users') or [])}", '',
                f"**Core value.** {idea.get('core_value', '')}"]
    else:
        body = [pending]
    sections.append(('Ringkasan', body))

    # Parts that PRDs made before they existed simply do not have; those are left out, not marked pending
    if idea.get('personas'):
        body = []
        for p in idea['personas']:
            body += [f"### {p['role']}", '', p['description'], '']
            if p['goals']:
                body += ['**Tujuan:**', '', _bullets(p['goals']), '']
            if p['pain_points']:
                body += ['**Kendala saat ini:**', '', _bullets(p['pain_points']), '']
        sections.append(('Pengguna dan Persona', body[:-1]))

    if idea.get('success_metrics'):
        sections.append(('Tujuan dan Metrik Keberhasilan', [
            'Ukuran untuk menilai apakah produk sudah mencapai tujuannya setelah dipakai:', '',
            '| Metrik | Target | Cara mengukur |', '|---|---|---|',
            *[f"| {_cell(m['metric'])} | {_cell(m['target'])} | {_cell(m['how'])} |" for m in idea['success_metrics']]]))

    sections.append(('Scope MVP', [_bullets(idea.get('mvp_scope') or []) if idea else pending, '',
                                   '### Non-Goals', '', _bullets(idea.get('non_goals') or []) if idea else pending]))

    if idea.get('functional_requirements') or idea.get('non_functional_requirements'):
        body = []
        if idea.get('functional_requirements'):
            body += ['### Kebutuhan Fungsional', '', 'Hal yang harus bisa dilakukan sistem pada MVP. "Wajib" harus ada saat rilis.', '',
                     '| ID | Fitur | Kebutuhan | Prioritas |', '|---|---|---|---|',
                     *[f"| {_cell(r['id'])} | {_cell(r['feature'])} | {_cell(r['requirement'])} | {_cell(r['priority'])} |"
                       for r in idea['functional_requirements']], '']
        if idea.get('non_functional_requirements'):
            body += ['### Kebutuhan Non-Fungsional', '', 'Kualitas yang harus dipenuhi seluruh aplikasi, bukan satu fitur saja.', '',
                     *[f"- **{r['title']}** ({r['category']}): {r['description']}" if r['category']
                       else f"- **{r['title']}**: {r['description']}" for r in idea['non_functional_requirements']], '']
        sections.append(('Kebutuhan (Requirements)', body[:-1]))

    features = idea.get('features') or [] if idea else []
    body = []
    for phase in sorted({f['phase'] for f in features}):
        body += [f'### Fase {phase}' + (' (MVP)' if phase == 1 else ''), '']
        for f in (f for f in features if f['phase'] == phase):
            subs = [s for s in f.get('sub_features') or [] if str(s).strip()]
            if not f.get('description'):              # a PRD from before features were written out
                body.append(f"- **{f['name']}**" + (f": {', '.join(subs)}" if subs else ''))
                continue
            body += [f"#### {f['name']}", '', f['description'], '']
            if f.get('user_story'):
                body += [f"**User story.** {f['user_story']}", '']
            if subs:
                body += ['**Sub-fitur:**', '', _bullets(subs), '']
            if f.get('acceptance'):
                body += ['**Kriteria penerimaan:**', '', _bullets(f['acceptance']), '']
        if body[-1] != '':
            body.append('')
    sections.append(('Struktur Fitur', body[:-1] if body else [pending]))

    if plan:
        steps = [s for s in plan.get('user_journey') or [] if str(s).strip()]
        body = [*(f'{n}. {step}' for n, step in enumerate(steps, start=1)), '']
        for flow in plan.get('user_flows') or []:
            body += [f"### {flow['name']}", '']
            if flow['actor']:
                body += [f"**Aktor:** {flow['actor']}", '']
            body += [*(f'{n}. {step}' for n, step in enumerate(flow['steps'], start=1)), '']
            if flow['edge_cases']:
                body += ['**Kondisi khusus:**', '', _bullets(flow['edge_cases']), '']
        body += ['### Use Case Diagram', '', 'Tempel di tab Teks UML, jenis Use Case:', '', '```text',
                 plan.get('usecase_text', ''), '```']
    else:
        body = [pending]
    sections.append(('User Journey', body))

    if plan and plan.get('architecture'):
        body = [*_paragraphs(plan.get('architecture_overview')),
                '| Lapisan | Pilihan | Alasan |', '|---|---|---|',
                *[f"| {_cell(a['layer'])} | {_cell(a['choice'])} | {_cell(a['reason'])} |" for a in plan['architecture']]]
    else:
        body = [pending]
    sections.append(('Arsitektur', body))

    body = []
    if plan:
        if plan.get('entities'):
            body += ['| Entitas | Kegunaan |', '|---|---|',
                     *[f"| {_cell(e['name'])} | {_cell(e['purpose'])} |" for e in plan['entities']], '']
        body += _data_dictionary(plan.get('ddl', ''))
        body += ['### Skema SQL', '', '```sql', plan.get('ddl', ''), '```']
    sections.append(('Data Model', body or [pending]))

    body = []
    for a in plan.get('api') or [] if plan else []:
        body += [f"### `{a['method']} {a['path']}`", '', a.get('summary', ''), '',
                 'Request:', '', '```json', json.dumps(a.get('request', {}), ensure_ascii=False, indent=2), '```', '',
                 'Response:', '', '```json', json.dumps(a.get('response', {}), ensure_ascii=False, indent=2), '```', '']
        if a.get('errors'):
            body += ['Error:', '', _bullets(a['errors']), '']
    sections.append(('API Spec', body[:-1] if body else ['_Tidak ada endpoint._' if plan else pending]))

    if plan and plan.get('ai_tools'):
        body = []
        for t in plan['ai_tools']:
            body += [f"### `{t['name']}`", '', t.get('description', ''), '', '```json',
                     json.dumps(t.get('parameters', {}), ensure_ascii=False, indent=2), '```', '']
        sections.append(('Tool-call AI', body[:-1]))

    if idea.get('risks'):
        sections.append(('Risiko dan Mitigasi', [
            '| Risiko | Dampak | Mitigasi |', '|---|---|---|',
            *[f"| {_cell(r['risk'])} | {_cell(r['impact'])} | {_cell(r['mitigation'])} |" for r in idea['risks']]]))

    rows = traceability(idea, plan) if idea and plan else []
    if rows:
        sections.append(('Keterlacakan Fitur', [
            'Setiap sub-fitur MVP, use case yang memakainya, serta tabel dan endpoint yang membuatnya berjalan.', '',
            '| Fitur | Sub-fitur | Use case | Tabel | Endpoint |', '|---|---|---|---|---|',
            *[f"| {_cell(r['feature'])} | {_cell(r['sub_feature'])} | {_cell(', '.join(r['usecases']) or '-')} | "
              f"{_cell(', '.join(r['tables']) or '-')} | {_cell(r['endpoint'] or '-')} |" for r in rows]]))

    sections.append(('Atomic Tasks', _tasks_markdown(tasks) if tasks else [pending]))

    body = [_bullets(_strings(state.get('assumptions'), 40))]
    issues = _strings(state.get('issues'), 40)
    if issues:
        body += ['', '### Belum sinkron', '', 'Hal yang masih belum cocok antar-bagian PRD saat dokumen ini dibuat:', '',
                 _bullets(issues)]
    sections.append(('Asumsi dan Pertanyaan Terbuka', body))

    out = [f'# PRD: {name}', '']
    meta = [('Tanggal', date), ('Bahasa', raw.get('language', '')),
            ('Tech stack', ', '.join(f'{k} {stack[k]}' for k in STACK_FIELDS if stack.get(k))),
            ('Tingkat keahlian', cons.get('skill', '')), ('Budget infra', cons.get('budget', ''))]
    out += ['| Metadata | Keterangan |', '|---|---|', *[f'| {k} | {_cell(v)} |' for k, v in meta if v], '']
    for n, (title, body) in enumerate(sections, start=1):
        out += [f'## {n}. {title}', '', *body, '']
    return '\n'.join(out).rstrip() + '\n'
