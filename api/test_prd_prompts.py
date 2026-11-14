# backend/test_prd_prompts.py
"""Prompts for an AI coding agent, made from a finished PRD without AI."""

import copy

from fastapi.testclient import TestClient  # type: ignore

import prd
from index import app  # type: ignore
from prd_instruction import IDEA_EXAMPLE, PLAN_EXAMPLE, TASKS_EXAMPLE  # type: ignore
from prd_prompts import agent_prompts, table_statements  # type: ignore
from test_prd import INPUT  # type: ignore


def state(tasks=None):
    return {'input': INPUT, 'idea': copy.deepcopy(IDEA_EXAMPLE['idea']), 'plan': copy.deepcopy(PLAN_EXAMPLE['plan']),
            'tasks': tasks if tasks is not None else prd.order_tasks(copy.deepcopy(TASKS_EXAMPLE['tasks']))[0]}


def test_setup_has_the_project_rules_and_the_diagram_names():
    out = agent_prompts(state())
    setup = out['setup']
    assert setup.startswith('# Panduan AI Agent: DonasiKu') and '`PRD-donasiku.md`' in setup
    assert '- donasi: id, donatur_id, jumlah, status, bukti_transfer, catatan_verifikasi' in setup
    assert '- `PATCH /api/donasi/{id}/verifikasi`:' in setup and '- Aplikasi mobile native' in setup
    assert 'Hanya pakai layanan dengan paket gratis.' in setup and 'Saya masih pemula' in setup
    assert 'dari T01 sampai T05' in out['run_all']
    assert out['prd_file'] == 'PRD-donasiku.md' and out['bundle_file'] == 'PROMPT-AGENT-donasiku.md'


def test_a_task_prompt_holds_only_what_that_task_touches():
    prompts = {p['id']: p['prompt'] for p in agent_prompts(state())['tasks']}
    t03 = prompts['T03']
    assert t03.startswith('# Task T03 dari 5: Daftar dan verifikasi donasi')
    assert 'Sudah selesai sebelumnya: T02 (Endpoint POST /api/donasi).' in t03
    assert '- **Use case:** Verifikasi Donasi (aktor: Admin, Bank)' in t03
    assert 'CREATE TABLE donasi (' in t03 and "-- menunggu, terverifikasi, ditolak" in t03
    assert '### `GET /api/donasi`' in t03 and '### `PATCH /api/donasi/{id}/verifikasi`' in t03
    assert '### `POST /api/donasi`' not in t03                     # not this task's endpoint
    assert 'Donasi sudah diverifikasi admin lain' in t03            # the feature's edge case from its user flow
    assert 'Kerjakan HANYA task T03; jangan mulai T04.' in t03
    assert '- Kerjakan HANYA task T05.\n' in prompts['T05']             # the last task has no next one
    t01 = prompts['T01']
    assert 'CREATE TABLE donatur (' in t01 and '## Endpoint' not in t01 and 'Use case' not in t01


def test_tasks_from_before_the_diagram_links_find_endpoints_in_their_text():
    old = [{'id': 'T01', 'title': 'Endpoint PATCH /api/donasi/{id}/verifikasi', 'depends_on': []}]
    prompt = agent_prompts(state(old))['tasks'][0]['prompt']
    assert '### `PATCH /api/donasi/{id}/verifikasi`' in prompt and '## Skema tabel' not in prompt


def test_nothing_until_the_prd_is_finished():
    assert agent_prompts(state([]))['tasks'] == []
    assert agent_prompts({})['setup'] == ''


def test_table_statements_split_the_sql():
    sql = 'CREATE TABLE a (\n  id INT PRIMARY KEY -- ; not the end\n);\nALTER TABLE a ADD x INT;\ncreate table IF NOT EXISTS `b` (id INT);'
    out = table_statements(sql)
    assert out == {'a': 'CREATE TABLE a (\n  id INT PRIMARY KEY -- ; not the end\n);', 'b': 'create table IF NOT EXISTS `b` (id INT);'}


def test_endpoint():
    r = TestClient(app).post('/api/prd/prompts', json=state())
    assert r.status_code == 200 and [t['id'] for t in r.json()['tasks']] == ['T01', 'T02', 'T03', 'T04', 'T05']
    assert '## AGENTS.md' in r.json()['bundle'] and '## T05. Halaman verifikasi admin' in r.json()['bundle']
