# backend/prd_prompts.py
"""
Prompts for an AI coding agent (Claude Code, Cursor, Copilot, ...) from a finished PRD, without AI:

    setup     the project's rules, to paste once or save as AGENTS.md / CLAUDE.md in the repo
    run_all   one message that has the agent work through every task in order
    tasks     one prompt per task, with exactly the tables, endpoints and flow that task touches

Everything is taken from the PRD itself (the same SQL, API and use case text the diagrams
are drawn from), so a prompt never names a table or endpoint the diagrams do not show.
"""

import json
import re
from typing import Any

from prd import _cleaned, normalize_idea, normalize_plan, slug, usecase_actors  # type: ignore
from prd_consistency import _endpoint_pattern, _task_text, endpoint_key  # type: ignore
from sql_parser import parse_sql  # type: ignore

TONE = {
    'pemula': 'Saya masih pemula: jelaskan setiap perubahan dengan bahasa sederhana dan tulis perintah yang harus saya jalankan.',
    'menengah': 'Jelaskan singkat keputusan penting yang kamu ambil.',
    'pro': 'Langsung ke kode; penjelasan seperlunya saja.',
}
BUDGET = {
    'zero cost': 'Jangan memakai layanan berbayar apa pun.',
    'free tier': 'Hanya pakai layanan dengan paket gratis.',
    'paid': '',
}


def _key(text: str) -> str:
    return ' '.join(str(text).lower().split())


def table_statements(ddl: str) -> dict[str, str]:
    """Each CREATE TABLE statement of the SQL by table name (lowercase), as written, comments included."""
    out = {}
    for part in re.split(r'(?im)^(?=\s*(?:CREATE|ALTER|DROP|INSERT|COMMENT)\b)', ddl or ''):
        match = re.match(r'\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`"\[]?(\w+)', part, re.IGNORECASE)
        if match:
            out[match.group(1).lower()] = part.strip()
    return out


def _columns(ddl: str) -> list[str]:
    try:
        return [f"- {t['name']}: " + ', '.join(c['name'] for c in t['columns']) for t in parse_sql(ddl)['tables']]
    except ValueError:
        return []


def _stack(raw: dict[str, Any]) -> str:
    stack = raw.get('stack') or {}
    return ', '.join(f'{k} {stack[k]}' for k in ('frontend', 'backend', 'database', 'deployment') if stack.get(k))


def _task_endpoints(task: dict[str, Any], api: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The API entries a task builds or calls: the ones it names, or, for a task from before that field, the ones in its text."""
    if task.get('endpoints'):
        wanted = [endpoint_key(e) for e in task['endpoints']]
        return [a for a in api if endpoint_key(f"{a['method']} {a['path']}") in wanted]
    text = _task_text(task)
    return [a for a in api if a.get('path') and _endpoint_pattern(a['path'], a['method']).search(text)]


def _setup(name: str, idea: dict[str, Any], plan: dict[str, Any], raw: dict[str, Any], prd_file: str, count: int) -> str:
    cons = raw.get('constraints') or {}
    lines = [f'# Panduan AI Agent: {name}', '',
             f'Kamu adalah AI coding agent yang membangun {name}. {idea.get("solution", "")}'.strip(), '',
             '## Proyek', '']
    facts = [('Masalah', idea.get('problem_statement')), ('Core value', idea.get('core_value')),
             ('Pengguna', ', '.join(idea.get('target_users') or [])), ('Tech stack', _stack(raw)),
             ('Bahasa dokumen', raw.get('language'))]
    lines += [f'- **{k}:** {v}' for k, v in facts if v]
    lines += ['', '## Sumber kebenaran', '',
              f'- `{prd_file}` berisi semua kebutuhan, skema SQL (sama dengan ERD), API Spec, diagram use case, '
              f'dan {count} task di bagian "Atomic Tasks". Simpan file itu di root repo.',
              '- Kalau prompt dan PRD berbeda, ikuti PRD dan sebutkan perbedaannya.']
    if idea.get('mvp_scope'):
        lines += ['', '## Scope MVP', '', *[f'- {s}' for s in idea['mvp_scope']]]
    if idea.get('non_goals'):
        lines += ['', '## Jangan dikerjakan', '', *[f'- {s}' for s in idea['non_goals']]]
    columns = _columns(plan.get('ddl', ''))
    if columns:
        lines += ['', '## Tabel database (ERD)', '', *columns]
    if plan.get('api'):
        lines += ['', '## Endpoint', '', *[f"- `{a['method']} {a['path']}`: {a.get('summary', '')}" for a in plan['api']]]
    rules = ['Kerjakan task satu per satu sesuai urutan di PRD; jangan mulai task yang dependensinya belum selesai.',
             'Pakai nama tabel, kolom, dan endpoint persis seperti di PRD. Jangan menambah tabel, kolom, endpoint, '
             'atau fitur di luar PRD; kalau ternyata perlu, berhenti dan tanyakan dulu.',
             'Ikuti struktur folder dan gaya kode yang sudah ada di repo.',
             'Setelah setiap task: jalankan test, pastikan semua kriteria selesai terpenuhi, lalu laporkan file yang '
             'diubah, cara mengecek hasilnya, dan hasil test.',
             BUDGET.get(cons.get('budget', ''), ''),
             TONE.get(cons.get('skill', ''), '')]
    lines += ['', '## Cara kerja', '', *[f'{n}. {r}' for n, r in enumerate((r for r in rules if r), start=1)]]
    return '\n'.join(lines) + '\n'


def _run_all(tasks: list[dict[str, Any]], prd_file: str) -> str:
    first, last = tasks[0]['id'], tasks[-1]['id']
    return (f'Baca AGENTS.md dan {prd_file}. Kerjakan semua task di bagian "Atomic Tasks" berurutan dari {first} '
            f'sampai {last}. Untuk setiap task: kerjakan hanya isi task itu, pakai nama tabel dan endpoint persis seperti '
            'di PRD, jalankan test, dan pastikan kriteria selesainya terpenuhi. Setelah satu task selesai, tulis ringkasan '
            'singkat (ID task, file yang diubah, hasil test), lalu lanjut ke task berikutnya. Berhenti dan tanya saya kalau '
            'ada yang tidak jelas, test gagal setelah dua kali perbaikan, atau task butuh tabel atau endpoint yang tidak '
            'ada di PRD.\n')


def _task_prompt(task: dict[str, Any], n: int, tasks: list[dict[str, Any]], name: str, idea: dict[str, Any],
                 plan: dict[str, Any], raw: dict[str, Any], prd_file: str) -> str:
    titles = {t['id']: t.get('title', '') for t in tasks}
    features = {_key(f['name']): f for f in idea.get('features') or []}
    flows = {_key(fl['feature']): fl for fl in plan.get('user_flows') or [] if fl.get('feature')}
    actors = {_key(uc): a for uc, a in usecase_actors(plan.get('usecase_text', '')).items()}
    statements = table_statements(plan.get('ddl', ''))
    nxt = tasks[n + 1]['id'] if n + 1 < len(tasks) else ''

    lines = [f"# Task {task['id']} dari {len(tasks)}: {task.get('title', '')}", '',
             f'Proyek: {name}. Tech stack: {_stack(raw) or "lihat PRD"}.',
             f'PRD lengkap: `{prd_file}` (aturan proyek di AGENTS.md).']
    if task.get('depends_on'):
        lines.append('Sudah selesai sebelumnya: ' + '; '.join(f'{d} ({titles.get(d, "")})' for d in task['depends_on']) + '.')

    lines += ['', '## Tujuan', '']
    if task.get('description'):
        lines += [task['description'], '']
    feature = features.get(_key(task.get('feature', '')))
    if feature:
        lines.append(f"- **Fitur:** {feature['name']}" + (f" — {feature['description']}" if feature.get('description') else ''))
    if task.get('usecase'):
        who = actors.get(_key(task['usecase'])) or []
        lines.append(f"- **Use case:** {task['usecase']}" + (f" (aktor: {', '.join(who)})" if who else ''))
    if lines[-1] == '':
        lines.pop()

    steps = [s for s in task.get('steps') or [] if str(s).strip()]
    if steps:
        lines += ['', '## Langkah', '', *[f'{i}. {s}' for i, s in enumerate(steps, start=1)]]
    if task.get('files'):
        lines += ['', '## File', '', *[f'- `{f}`' for f in task['files']]]

    tables = [t for t in task.get('tables') or [] if t.lower() in statements]
    if tables:
        lines += ['', '## Skema tabel (sesuai ERD; pakai nama tabel dan kolom persis)', '', '```sql',
                  *[statements[t.lower()] for t in tables], '```']

    for i, a in enumerate(_task_endpoints(task, plan.get('api') or [])):
        if i == 0:
            lines += ['', '## Endpoint (sesuai API Spec)']
        lines += ['', f"### `{a['method']} {a['path']}`", '']
        if a.get('summary'):
            lines += [a['summary'], '']
        if a.get('request'):
            lines += ['Request:', '```json', json.dumps(a['request'], ensure_ascii=False, indent=2), '```']
        lines += ['Response:', '```json', json.dumps(a.get('response', {}), ensure_ascii=False, indent=2), '```']
        if a.get('errors'):
            lines += ['Error: ' + '; '.join(a['errors'])]

    flow = flows.get(_key(task.get('feature', '')))
    if flow and flow.get('edge_cases'):
        lines += ['', '## Kondisi khusus yang harus ditangani', '', *[f'- {e}' for e in flow['edge_cases']]]
    if task.get('acceptance'):
        lines += ['', '## Kriteria selesai', '', *[f'- {c}' for c in task['acceptance']]]

    skill = (raw.get('constraints') or {}).get('skill', '')
    rules = [f"Kerjakan HANYA task {task['id']}" + (f'; jangan mulai {nxt}.' if nxt else '.'),
             'Pakai nama tabel, kolom, dan endpoint persis seperti di atas. Jangan menambah yang baru; kalau ada yang '
             'kurang, berhenti dan tanyakan dulu.',
             'Ikuti struktur dan gaya kode yang sudah ada di repo.',
             'Jalankan test dan pastikan semua kriteria selesai terpenuhi.',
             TONE.get(skill, ''),
             'Setelah selesai, laporkan: file yang diubah, cara saya mengecek hasilnya, dan hasil test.']
    lines += ['', '## Aturan', '', *[f'- {r}' for r in rules if r]]
    return '\n'.join(lines) + '\n'


def agent_prompts(state: dict[str, Any]) -> dict[str, Any]:
    state = state or {}
    raw = state.get('input') or {}
    idea = _cleaned(normalize_idea, 'idea', state.get('idea'))
    plan = _cleaned(normalize_plan, 'plan', state.get('plan'))
    tasks = [t for t in state.get('tasks') or [] if isinstance(t, dict) and t.get('id')]
    if not (idea and plan and tasks):
        return {'setup': '', 'run_all': '', 'tasks': [], 'bundle': '', 'prd_file': '', 'bundle_file': ''}
    name = idea.get('product_name') or 'Produk Baru'
    prd_file = f'PRD-{slug(name)}.md'
    setup = _setup(name, idea, plan, raw, prd_file, len(tasks))
    run_all = _run_all(tasks, prd_file)
    prompts = [{'id': t['id'], 'title': t.get('title', ''),
                'prompt': _task_prompt(t, n, tasks, name, idea, plan, raw, prd_file)} for n, t in enumerate(tasks)]
    bundle = '\n'.join([
        f'# Prompt AI Agent: {name}', '',
        f'1. Simpan `{prd_file}` dan bagian "AGENTS.md" di bawah sebagai file di root repo '
        '(untuk Claude Code, simpan juga sebagai CLAUDE.md).',
        '2. Kirim prompt task satu per satu sesuai urutan, atau kirim "Kerjakan semua task" sekaligus.', '',
        '---', '', '## AGENTS.md', '', '````markdown', setup.rstrip(), '````', '',
        '---', '', '## Kerjakan semua task', '', '````text', run_all.rstrip(), '````', '',
        *[part for p in prompts for part in ('---', '', f"## {p['id']}. {p['title']}", '', '````markdown', p['prompt'].rstrip(), '````', '')],
    ])
    return {'setup': setup, 'run_all': run_all, 'tasks': prompts, 'bundle': bundle, 'prd_file': prd_file,
            'bundle_file': f'PROMPT-AGENT-{slug(name)}.md'}
