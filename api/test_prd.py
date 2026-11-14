# backend/test_prd.py
"""PRD generator: input checks, the three stages with a fake model, task ordering, Markdown."""

import copy
import json

import httpx
import pytest
from fastapi.testclient import TestClient  # type: ignore

import chat
import prd
from index import app  # type: ignore
from prd_instruction import IDEA_EXAMPLE, PLAN_EXAMPLE, QUESTIONS_EXAMPLE, TASKS_EXAMPLE, instruction  # type: ignore

INPUT = {
    'idea_text': 'Yayasan mencatat donasi di buku, laporan selalu terlambat. Mau aplikasi web untuk admin dan donatur.',
    'answers': [{'question': 'Fitur wajib?', 'answer': 'Catat donasi, Laporan bulanan'}],
    'language': 'Bahasa Indonesia',
    'stack': {'frontend': 'React', 'backend': 'FastAPI', 'database': 'PostgreSQL', 'deployment': 'Vercel'},
    'constraints': {'skill': 'pemula', 'budget': 'free tier'},
    'context': {'text': '', 'sql_text': ''},
}


@pytest.fixture(autouse=True)
def fresh_limits():
    chat._hits.clear()


def fake_model(monkeypatch, *replies):
    seen, queue = [], [r if isinstance(r, str) else json.dumps(r) for r in replies]
    monkeypatch.setattr(prd, 'call_model', lambda messages, prefix='AI': (seen.append(messages), queue.pop(0))[1])
    return seen


# ── Input ────────────────────────────────────────────────────────────────────

def test_missing_fields_are_all_named():
    bad = copy.deepcopy(INPUT)
    bad['idea_text'] = 'app'
    bad['stack']['database'] = ''
    bad['constraints']['skill'] = 'dewa'
    with pytest.raises(chat.ChatError) as err:
        prd.clean_input(bad)
    assert 'deskripsi ide' in str(err.value) and 'tech stack database' in str(err.value) and 'tingkat keahlian' in str(err.value)
    # the questions come before the stack is chosen
    assert prd.clean_input({'idea_text': INPUT['idea_text']}, need_stack=False)['language'] == 'Bahasa Indonesia'


def test_answers_and_language_reach_the_model():
    brief = prd._brief(prd.clean_input(INPUT))
    assert '- Fitur wajib? -> Catat donasi, Laporan bulanan' in brief and 'Bahasa dokumen: Bahasa Indonesia' in brief
    english = dict(INPUT, language='English', answers=[{'question': 'x', 'answer': ''}, 'junk'])
    data = prd.clean_input(english)
    assert data['language'] == 'English' and data['answers'] == []


def test_old_schema_is_summarised_for_the_model():
    data = copy.deepcopy(INPUT)
    data['context']['sql_text'] = ('CREATE TABLE a (id INT PRIMARY KEY);'
                                   'CREATE TABLE b (id INT PRIMARY KEY, a_id INT REFERENCES a(id));')
    brief = prd._brief(prd.clean_input(data))
    assert '- b: id INT PK, a_id INT FK->a.id' in brief and 'Skema database lama' in brief


# ── Stages ───────────────────────────────────────────────────────────────────

def test_idea_stage(monkeypatch):
    seen = fake_model(monkeypatch, '```json\n' + json.dumps(IDEA_EXAMPLE) + '\n```')
    out = prd.prd_idea(INPUT, 'v')
    assert out['idea']['product_name'] == 'DonasiKu' and out['assumptions']
    assert 'TAHAP 1' in seen[0][0]['content'] and 'Yayasan mencatat donasi' in seen[0][1]['content']
    assert [f['phase'] for f in out['idea']['features']] == [1, 1, 2, 2, 3]


def test_plan_stage_checks_sql_and_use_case(monkeypatch):
    fake_model(monkeypatch, PLAN_EXAMPLE)
    out = prd.prd_plan(INPUT, IDEA_EXAMPLE['idea'], 'v')
    assert out['checks'] == {'ddl_errors': [], 'usecase_errors': [], 'consistency': []}
    assert out['plan']['api'][0]['path'] == '/api/donasi'


def test_broken_sql_gets_one_repair_round(monkeypatch):
    broken = copy.deepcopy(PLAN_EXAMPLE)
    broken['plan']['ddl'] = 'CREATE TABLE donasi (id INT PRIMARY KEY, donatur_id INT REFERENCES donatur(id));'
    seen = fake_model(monkeypatch, broken, PLAN_EXAMPLE)
    out = prd.prd_plan(INPUT, IDEA_EXAMPLE['idea'], 'v')
    assert len(seen) == 2 and 'merujuk tabel donatur yang tidak ada' in seen[1][-1]['content']
    assert out['checks']['ddl_errors'] == []


def test_problems_left_after_the_repair_are_reported(monkeypatch):
    broken = copy.deepcopy(PLAN_EXAMPLE)
    broken['plan']['usecase_text'] = '=== X\napa ini\n(A)\nAdmin --> (A)'
    fake_model(monkeypatch, broken, broken)
    out = prd.prd_plan(INPUT, IDEA_EXAMPLE['idea'], 'v')
    assert out['checks']['usecase_errors'] and 'Baris 2' in out['checks']['usecase_errors'][0]


def test_unreadable_answer_twice_is_an_error(monkeypatch):
    fake_model(monkeypatch, 'maaf saya tidak bisa', 'masih bukan json')
    with pytest.raises(chat.ChatError) as err:
        prd.prd_idea(INPUT, 'v')
    assert err.value.status == 502 and 'bukan JSON' in str(err.value)


def test_tasks_stage_orders_and_caps(monkeypatch):
    shuffled = {'tasks': [TASKS_EXAMPLE['tasks'][2], TASKS_EXAMPLE['tasks'][0], TASKS_EXAMPLE['tasks'][1]]}
    seen = fake_model(monkeypatch, shuffled)
    out = prd.prd_tasks(INPUT, IDEA_EXAMPLE['idea'], PLAN_EXAMPLE['plan'], 'v')
    assert [t['id'] for t in out['tasks']] == ['T01', 'T02', 'T03'] and out['problems'] == []
    assert 'paling banyak 25' in seen[0][0]['content']                  # pemula


def test_circular_tasks_get_repaired(monkeypatch):
    loop = {'tasks': [{'id': 'T01', 'title': 'a', 'depends_on': ['T02']}, {'id': 'T02', 'title': 'b', 'depends_on': ['T01']}]}
    seen = fake_model(monkeypatch, loop, TASKS_EXAMPLE)
    out = prd.prd_tasks(INPUT, IDEA_EXAMPLE['idea'], PLAN_EXAMPLE['plan'], 'v')
    assert 'melingkar' in seen[1][-1]['content'] and out['problems'] == []


def test_later_stages_need_the_earlier_ones():
    with pytest.raises(chat.ChatError, match='tahap 1'):
        prd.prd_plan(INPUT, {}, 'v')
    with pytest.raises(chat.ChatError, match='tahap 2'):
        prd.prd_tasks(INPUT, IDEA_EXAMPLE['idea'], {}, 'v')
    with pytest.raises(chat.ChatError, match='tidak lengkap'):
        prd.prd_plan(INPUT, {'product_name': 'x'}, 'v')               # edited down to nothing


def test_each_stage_counts_once_against_the_limit(monkeypatch):
    fake_model(monkeypatch, *[IDEA_EXAMPLE] * 12)
    for _ in range(chat.RATE_LIMIT):
        prd.prd_idea(INPUT, 'v')
    with pytest.raises(chat.ChatError) as err:
        prd.prd_idea(INPUT, 'v')
    assert err.value.status == 429


# ── Task ordering ────────────────────────────────────────────────────────────

def test_order_tasks_reports_every_problem():
    tasks, errors = prd.order_tasks([
        {'id': 'T01', 'title': 'a', 'depends_on': ['T09']},
        {'id': 'T01', 'title': 'dup'},
        {'id': 'T02', 'title': 'b', 'depends_on': ['T02']},
    ])
    assert [t['id'] for t in tasks] == ['T01', 'T02']
    assert any('dipakai lebih dari sekali' in e for e in errors)
    assert any('T09 yang tidak ada' in e for e in errors)
    assert any('dirinya sendiri' in e for e in errors)


def test_order_tasks_keeps_model_order_when_free():
    tasks, errors = prd.order_tasks([{'id': 'T02', 'depends_on': []}, {'id': 'T01', 'depends_on': []},
                                     {'id': 'T03', 'depends_on': ['T01']}])
    assert [t['id'] for t in tasks] == ['T02', 'T01', 'T03'] and errors == []


# ── The examples taught to the model are valid ───────────────────────────────

def test_instruction_examples_pass_the_same_checks():
    assert prd.normalize_idea(IDEA_EXAMPLE)['mvp_scope']
    assert prd.plan_checks(prd.normalize_plan(PLAN_EXAMPLE)) == {'ddl_errors': [], 'usecase_errors': []}
    assert prd.order_tasks(TASKS_EXAMPLE['tasks'])[1] == []
    from prd_consistency import plan_consistency, tasks_consistency
    assert plan_consistency(prd.normalize_idea(IDEA_EXAMPLE), prd.normalize_plan(PLAN_EXAMPLE)) == []
    assert tasks_consistency(prd.normalize_plan(PLAN_EXAMPLE), prd.order_tasks(TASKS_EXAMPLE['tasks'])[0]) == []
    assert len(prd.normalize_questions(QUESTIONS_EXAMPLE)) == 5
    for stage in ('questions', 'idea', 'plan', 'tasks'):
        assert len(instruction(stage)) < 14000
    assert 'paling banyak 40' in instruction('tasks', 'pro')


# ── Markdown ─────────────────────────────────────────────────────────────────

def _full_state():
    return {'input': INPUT, 'idea': IDEA_EXAMPLE['idea'], 'plan': PLAN_EXAMPLE['plan'],
            'tasks': TASKS_EXAMPLE['tasks'], 'assumptions': ['Satu yayasan per instalasi.']}


def test_markdown_has_every_section_in_order():
    md = prd.render_prd_markdown(_full_state(), '2026-10-25')
    heads = [line for line in md.splitlines() if line.startswith('## ')]
    assert heads == ['## 1. Ringkasan', '## 2. Pengguna dan Persona', '## 3. Tujuan dan Metrik Keberhasilan',
                     '## 4. Scope MVP', '## 5. Kebutuhan (Requirements)', '## 6. Struktur Fitur', '## 7. User Journey',
                     '## 8. Arsitektur', '## 9. Data Model', '## 10. API Spec', '## 11. Risiko dan Mitigasi',
                     '## 12. Keterlacakan Fitur', '## 13. Atomic Tasks', '## 14. Asumsi dan Pertanyaan Terbuka']
    assert '| Verifikasi Donasi | Catatan verifikasi | Verifikasi Donasi | donasi | PATCH /api/donasi/{id}/verifikasi |' in md
    assert '### Fase 1 (MVP)' in md and '#### Pencatatan Donasi' in md and '**User story.** Sebagai Donatur' in md
    assert '**Kriteria penerimaan:**' in md and '| FR-03 | Verifikasi Donasi |' in md
    assert '- **Akses admin terlindungi** (Keamanan):' in md and '### Memverifikasi donasi' in md
    assert '#### Tabel `donasi`' in md and '| 3 | jumlah | DECIMAL(12, 2) |' in md
    assert md.split('## 1. Ringkasan\n\n', 1)[1].startswith('DonasiKu adalah aplikasi web')
    assert md.startswith('# PRD: DonasiKu') and '| Tanggal | 2026-10-25 |' in md
    assert '```sql\nCREATE TABLE donatur' in md and '### `POST /api/donasi`' in md
    assert '| T02 | Endpoint POST /api/donasi | Pencatatan Donasi / Input Donasi | T01 |' in md
    assert '| T01 | Buat tabel donatur dan donasi | Fondasi | - |' in md
    assert '#### T03. Daftar dan verifikasi donasi' in md and '- **Tabel:** `donasi`, `donatur`' in md
    assert '- **Endpoint:** `GET /api/donasi`, `PATCH /api/donasi/{id}/verifikasi`' in md
    assert '**Langkah:**\n\n1. GET /api/donasi membaca tabel donasi' in md and '**Kriteria selesai:**' in md


def test_markdown_marks_missing_stages_and_tool_section_only_when_needed():
    md = prd.render_prd_markdown({'input': INPUT, 'idea': IDEA_EXAMPLE['idea']})
    assert md.count('_Belum dibuat.') >= 4 and 'Tool-call AI' not in md
    state = _full_state()
    state['plan'] = copy.deepcopy(PLAN_EXAMPLE['plan'])
    state['plan']['ai_tools'] = [{'name': 'cari_donasi', 'description': 'Mencari donasi', 'parameters': {'type': 'object'}}]
    md = prd.render_prd_markdown(state)
    assert '## 11. Tool-call AI' in md and '## 12. Risiko dan Mitigasi' in md and '## 14. Atomic Tasks' in md and '## 15. Asumsi' in md


def test_prd_made_before_the_written_out_sections_still_renders():
    idea = copy.deepcopy(IDEA_EXAMPLE['idea'])
    for key in ('overview', 'personas', 'functional_requirements', 'non_functional_requirements', 'success_metrics', 'risks'):
        idea.pop(key)
    for f in idea['features']:
        for key in ('description', 'user_story', 'acceptance'):
            f.pop(key, None)
    plan = copy.deepcopy(PLAN_EXAMPLE['plan'])
    plan.pop('user_flows')
    plan.pop('architecture_overview')
    md = prd.render_prd_markdown({'input': INPUT, 'idea': idea, 'plan': plan, 'tasks': TASKS_EXAMPLE['tasks']})
    heads = [line.split('. ', 1)[1] for line in md.splitlines() if line.startswith('## ')]
    assert heads == ['Ringkasan', 'Scope MVP', 'Struktur Fitur', 'User Journey', 'Arsitektur', 'Data Model',
                     'API Spec', 'Keterlacakan Fitur', 'Atomic Tasks', 'Asumsi dan Pertanyaan Terbuka']
    assert '- **Pencatatan Donasi**: Form donasi, Unggah bukti transfer' in md and 'Persona' not in md


def test_a_thin_idea_gets_a_repair_round(monkeypatch):
    thin = copy.deepcopy(IDEA_EXAMPLE)
    thin['idea']['overview'] = 'Aplikasi donasi.'
    thin['idea']['non_functional_requirements'] = []
    seen = fake_model(monkeypatch, thin, IDEA_EXAMPLE)
    out = prd.prd_idea(INPUT, 'v')
    assert len(seen) == 2 and 'overview terlalu singkat' in seen[1][-1]['content']
    assert 'non_functional_requirements minimal 3' in seen[1][-1]['content']
    assert out['idea']['overview'].startswith('DonasiKu adalah')


def test_requirements_must_name_a_phase_one_feature():
    idea = prd.normalize_idea(copy.deepcopy(IDEA_EXAMPLE))
    idea['functional_requirements'][0]['feature'] = 'Laporan Bulanan'
    assert any('Laporan Bulanan' in p for p in prd.idea_depth(idea))


def test_the_sql_and_use_case_in_the_markdown_build_diagrams():
    from generator import generate_drawio_xml
    from sql_parser import parse_sql
    from uml import generate_uml
    md = prd.render_prd_markdown(_full_state())
    sql = md.split('```sql\n', 1)[1].split('\n```', 1)[0]
    usecase = md.split('```text\n', 1)[1].split('\n```', 1)[0]
    assert 'name="ERD"' in generate_drawio_xml(parse_sql(sql))
    assert generate_uml('usecase', usecase)['errors'] == []


# ── Endpoints ────────────────────────────────────────────────────────────────

def test_endpoints(monkeypatch):
    client = TestClient(app)
    fake_model(monkeypatch, IDEA_EXAMPLE)
    r = client.post('/api/prd/idea', json={'input': INPUT})
    assert r.status_code == 200 and r.json()['idea']['product_name'] == 'DonasiKu'
    assert client.post('/api/prd/idea', json={'input': {}}).status_code == 400
    assert client.post('/api/prd/plan', json={'input': INPUT}).status_code == 400
    r = client.post('/api/prd/markdown', json=_full_state())
    assert r.status_code == 200 and r.json()['file_name'] == 'PRD-donasiku.md'
    assert r.json()['markdown'].startswith('# PRD: DonasiKu')


def test_use_case_without_an_output_actor_is_flagged():
    plan = prd.normalize_plan(PLAN_EXAMPLE)
    plan['usecase_text'] = '=== X\nsystem X {\n  (A)\n}\nactor Admin\nAdmin --> (A)'
    assert prd.plan_checks(plan)['usecase_errors'] == ['Belum ada aktor <<sekunder>> di kanan yang menerima hasil.']


def test_the_same_party_on_both_sides_is_flagged():
    plan = prd.normalize_plan(PLAN_EXAMPLE)
    plan['usecase_text'] = ('=== X\nsystem X {\n  (A)\n  (B)\n}\nactor Pemilik\nactor Pemilik Toko <<sekunder>>\n'
                            'Pemilik --> (A)\nPemilik Toko --> (B)')
    assert prd.plan_checks(plan)['usecase_errors'] == ['Aktor Pemilik dan Pemilik Toko tampaknya pihak yang sama; tulis sekali saja.']


def test_plantuml_aliases_are_flagged():
    plan = prd.normalize_plan(PLAN_EXAMPLE)
    plan['usecase_text'] = ('=== X\nsystem X {\n  (A)\n}\nactor "Admin Prodi" as Admin\nactor Bank <<sekunder>>\n'
                            '"Admin Prodi" as Admin --> (A)\nBank --> (A)')
    assert any('alias' in e for e in prd.plan_checks(plan)['usecase_errors'])


def test_the_tools_own_name_is_not_used_for_the_product():
    answer = copy.deepcopy(IDEA_EXAMPLE)
    answer['idea']['product_name'] = 'ERD Generator'
    assert prd.normalize_idea(answer)['product_name'] == ''
    assert 'jangan pernah memakai nama "ERD Generator"' in instruction('idea')


# ── Clarifying questions and features ────────────────────────────────────────

def test_questions_stage(monkeypatch):
    seen = fake_model(monkeypatch, QUESTIONS_EXAMPLE)
    out = prd.prd_questions({'idea_text': INPUT['idea_text']}, 'v')
    assert out['fallback'] is False and [q['type'] for q in out['questions']] == ['text', 'single', 'multi', 'single', 'single']
    assert 'PERTANYAAN KLARIFIKASI' in seen[0][0]['content']


def test_unreadable_questions_fall_back_to_general_ones(monkeypatch):
    fake_model(monkeypatch, 'bukan json', '{"questions": []}')
    out = prd.prd_questions({'idea_text': INPUT['idea_text']}, 'v')
    assert out['fallback'] is True and len(out['questions']) == 5


def test_questions_without_choices_are_dropped():
    with pytest.raises(ValueError):
        prd.normalize_questions({'questions': [{'question': 'a', 'type': 'single', 'options': ['x']},
                                               {'question': 'b', 'type': 'text'}]})


def test_features_are_cleaned_and_sorted_by_phase():
    features = prd.normalize_features([{'name': 'B', 'phase': 3, 'sub_features': ['x']}, {'name': '', 'phase': 1},
                                       {'name': 'A', 'phase': '9'}, {'name': 'C', 'phase': 'x'}])
    assert [(f['name'], f['phase'], f['sub_features']) for f in features] == [('C', 1, []), ('B', 3, ['x']), ('A', 4, [])]
    assert features[0]['description'] == '' and features[0]['acceptance'] == []
    idea = copy.deepcopy(IDEA_EXAMPLE)
    idea['idea']['mvp_scope'] = []
    assert prd.normalize_idea(idea)['mvp_scope'] == ['Pencatatan Donasi', 'Verifikasi Donasi']


# ── Its own model ────────────────────────────────────────────────────────────

def test_prd_uses_its_own_settings_only_when_prd_ai_model_is_set(monkeypatch):
    used = []
    monkeypatch.setattr(prd, 'call_model', lambda messages, prefix='AI': (used.append(prefix), json.dumps(QUESTIONS_EXAMPLE))[1])
    monkeypatch.delenv('PRD_AI_MODEL', raising=False)
    prd.prd_questions({'idea_text': INPUT['idea_text']}, 'v')
    monkeypatch.setenv('PRD_AI_MODEL', 'kr/auto')
    chat._hits.clear()
    prd.prd_questions({'idea_text': INPUT['idea_text']}, 'v')
    assert used == ['AI', 'PRD_AI']


def test_call_model_reads_the_prefixed_variables(monkeypatch):
    import httpx
    sent = {}

    class Reply:
        status_code, text = 200, '{"choices":[{"message":{"content":"halo"}}]}'

        def json(self):
            return json.loads(self.text)

    def post(url, headers, timeout, json):
        sent.update(url=url, auth=headers.get('Authorization'), model=json['model'])
        return Reply()

    monkeypatch.setattr(chat.httpx, 'post', post)
    monkeypatch.setenv('PRD_AI_BASE_URL', 'http://router.test/v1')
    monkeypatch.setenv('PRD_AI_API_KEY', 'kunci-router')
    monkeypatch.setenv('PRD_AI_MODEL', 'kr/auto')
    assert chat.call_model([{'role': 'user', 'content': 'x'}], 'PRD_AI') == 'halo'
    assert sent == {'url': 'http://router.test/v1/chat/completions', 'auth': 'Bearer kunci-router', 'model': 'kr/auto'}
    monkeypatch.delenv('PRD_AI_API_KEY')
    chat.call_model([{'role': 'user', 'content': 'x'}], 'PRD_AI')
    assert sent['auth'] is None                          # never falls back to the chat's key


# ── A model per skill level ──────────────────────────────────────────────────

def _record_models(monkeypatch):
    used = []
    monkeypatch.setattr(prd, 'call_model', lambda messages, prefix='AI', model='': (used.append((prefix, model)), json.dumps(QUESTIONS_EXAMPLE))[1])
    return used


def test_each_skill_level_can_have_its_own_model(monkeypatch):
    used = _record_models(monkeypatch)
    monkeypatch.setenv('PRD_AI_MODEL', 'default/model')
    monkeypatch.setenv('PRD_AI_MODEL_PRO', 'cc/claude-opus-5')
    monkeypatch.setenv('PRD_AI_MODEL_PEMULA', 'ag/gemini-3.8-flash')
    monkeypatch.delenv('PRD_AI_MODEL_MENENGAH', raising=False)
    for skill in ('pro', 'pemula', 'menengah'):
        prd.ask_model([], prd.model_prefix(), skill)
    assert used == [('PRD_AI', 'cc/claude-opus-5'), ('PRD_AI', 'ag/gemini-3.8-flash'), ('PRD_AI', '')]


def test_skill_models_are_ignored_without_the_prd_model_and_for_the_questions(monkeypatch):
    used = _record_models(monkeypatch)
    monkeypatch.setenv('PRD_AI_MODEL_PRO', 'cc/claude-opus-5')
    monkeypatch.delenv('PRD_AI_MODEL', raising=False)
    prd.ask_model([], prd.model_prefix(), 'pro')
    assert used == [('AI', '')]
    used.clear()
    monkeypatch.setenv('PRD_AI_MODEL', 'default/model')
    prd.prd_questions({'idea_text': INPUT['idea_text']}, 'v')
    assert used == [('PRD_AI', '')]


def test_call_model_uses_the_model_it_is_given(monkeypatch):
    sent = {}

    def post(url, **kw):
        sent.update(kw['json'])
        return httpx.Response(200, json={'choices': [{'message': {'content': 'halo'}}]})
    monkeypatch.setattr(chat.httpx, 'post', post)
    monkeypatch.setenv('PRD_AI_MODEL', 'default/model')
    chat.call_model([{'role': 'user', 'content': 'x'}], 'PRD_AI', 'cc/claude-opus-5')
    assert sent['model'] == 'cc/claude-opus-5'
    chat.call_model([{'role': 'user', 'content': 'x'}], 'PRD_AI')
    assert sent['model'] == 'default/model'


def test_tasks_from_before_the_diagram_links_still_render():
    old = [{'id': 'T01', 'title': 'Buat tabel', 'description': 'Migrasi.', 'depends_on': [], 'files': ['a.sql'],
            'acceptance': ['Jalan']}, {'id': 'T02', 'title': 'API', 'depends_on': ['T01']}]
    md = prd.render_prd_markdown({'input': INPUT, 'idea': IDEA_EXAMPLE['idea'], 'plan': PLAN_EXAMPLE['plan'], 'tasks': old})
    assert '| ID | Judul | Bergantung |' in md and '| T02 | API | T01 |' in md
    assert '#### T01. Buat tabel\n\nMigrasi.\n\n- **File:** `a.sql`' in md and 'Fitur / Use case' not in md
