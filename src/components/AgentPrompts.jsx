// frontend/src/components/AgentPrompts.jsx
import React, { useEffect, useState } from 'react';
import axios from 'axios';
import { ArrowRight, Copy, Download } from 'lucide-react';
import { apiErrorMessage, downloadFile } from '../drawio';

// Prompts for an AI coding agent from a finished PRD (api/prd_prompts.py, no AI call):
// the project rules as AGENTS.md, one message that runs every task, and one prompt per task.

const SECONDARY = 'inline-flex items-center gap-2 min-h-[44px] px-4 rounded-md border border-edge text-sm font-medium hover:bg-desk disabled:opacity-50';
const PRIMARY = 'inline-flex items-center gap-2 min-h-[44px] px-4 rounded-md bg-accent text-on-accent text-sm font-semibold hover:bg-accent-hover disabled:opacity-50';

export default function AgentPrompts({ state }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [picked, setPicked] = useState(0);
  const [note, setNote] = useState('');

  useEffect(() => {
    let live = true;
    axios.post('/api/prd/prompts', state)
      .then(({ data: d }) => { if (live) setData(d); })
      .catch((err) => { if (live) setError(apiErrorMessage(err)); });
    return () => { live = false; };
  }, [state]);

  if (error) return <p role="alert" className="m-0 mb-4 rounded-md bg-danger-bg px-3 py-2 text-sm text-danger">{error}</p>;
  if (!data?.tasks?.length) return null;

  const task = data.tasks[Math.min(picked, data.tasks.length - 1)];
  const copy = async (text, label) => {
    try {
      await navigator.clipboard.writeText(text);
      setNote(`${label} tersalin.`);
    } catch {
      setNote('Browser menolak menyalin. Pakai tombol unduh.');
    }
  };
  const save = (text, name) => setNote(`${downloadFile(text, name, 'text/markdown')} diunduh.`);

  return (
    <section aria-labelledby="agent-prompts-title" className="mb-4 rounded-[10px] border border-line bg-panel p-4 sm:p-6">
      <h2 id="agent-prompts-title" className="m-0 text-lg font-semibold">Prompt untuk AI agent</h2>
      <ol className="mt-2 mb-0 list-decimal space-y-1 pl-5 text-sm text-muted">
        <li>Simpan <code className="font-mono">{data.prd_file}</code> (tombol Unduh PRD.md) dan <code className="font-mono">AGENTS.md</code> di root repo. Untuk Claude Code, simpan juga sebagai <code className="font-mono">CLAUDE.md</code>.</li>
        <li>Kirim prompt task satu per satu sesuai urutan, atau kirim &ldquo;Kerjakan semua task&rdquo; sekaligus.</li>
      </ol>

      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" onClick={() => save(data.setup, 'AGENTS.md')} className={SECONDARY}>
          <Download size={16} aria-hidden="true" /> Unduh AGENTS.md
        </button>
        <button type="button" onClick={() => copy(data.setup, 'AGENTS.md')} className={SECONDARY}>
          <Copy size={16} aria-hidden="true" /> Salin AGENTS.md
        </button>
        <button type="button" onClick={() => copy(data.run_all, 'Prompt "Kerjakan semua task"')} className={SECONDARY}>
          <Copy size={16} aria-hidden="true" /> Salin &ldquo;Kerjakan semua task&rdquo;
        </button>
        <button type="button" onClick={() => save(data.bundle, data.bundle_file)} className={SECONDARY}>
          <Download size={16} aria-hidden="true" /> Unduh semua prompt
        </button>
      </div>

      <div className="mt-4 flex flex-wrap items-end gap-2">
        <div className="min-w-0 flex-1 basis-64">
          <label htmlFor="agent-task" className="mb-1 block text-sm font-medium">Prompt per task</label>
          <select id="agent-task" value={picked} onChange={(e) => { setPicked(Number(e.target.value)); setNote(''); }}
            className="min-h-[44px] w-full rounded-md border border-edge bg-panel px-3 text-sm text-ink">
            {data.tasks.map((t, i) => <option key={t.id} value={i}>{t.id}. {t.title}</option>)}
          </select>
        </div>
        <button type="button" onClick={() => copy(task.prompt, `Prompt ${task.id}`)} className={PRIMARY}>
          <Copy size={16} aria-hidden="true" /> Salin prompt {task.id}
        </button>
        <button type="button" disabled={picked >= data.tasks.length - 1}
          onClick={() => { setPicked(picked + 1); setNote(''); }} className={SECONDARY}>
          Task berikutnya <ArrowRight size={16} aria-hidden="true" />
        </button>
      </div>
      <pre tabIndex={0} aria-label={`Isi prompt ${task.id}`}
        className="mt-3 mb-0 max-h-80 overflow-auto whitespace-pre-wrap rounded-md border border-line bg-desk p-3 font-mono text-xs leading-5">
        {task.prompt}
      </pre>
      <p aria-live="polite" className="m-0 mt-2 min-h-[1.25rem] text-sm text-muted">{note}</p>
    </section>
  );
}
