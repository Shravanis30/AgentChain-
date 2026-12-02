'use client';

import { useEffect, useState } from 'react';
import { api } from '@/lib/api-client';

export default function TaskHistoryPage() {
  const [tasks, setTasks] = useState<Awaited<ReturnType<typeof api.listTasks>>>();
  const [detail, setDetail] = useState<Awaited<ReturnType<typeof api.getTask>>>();
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    setSelected(new URLSearchParams(window.location.search).get('task') || '');
    api.listTasks().then(setTasks).catch((cause) => setError(cause.message));
  }, []);

  useEffect(() => {
    if (!selected) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const task = await api.getTask(selected);
        if (!active) return;
        setDetail(task);
        setTasks((current) => current?.map((item) => item.id === task.id ? { ...item, status: task.status } : item));
        if (!['COMPLETED', 'FAILED', 'CANCELLED', 'TIMED_OUT'].includes(task.status) ||
            task.escrow?.status === 'SETTLEMENT_PENDING' || (task.status === 'COMPLETED' && task.escrow?.status === 'FUNDED')) {
          timer = setTimeout(poll, 1500);
        }
      } catch (cause) {
        if (active) setError(cause instanceof Error ? cause.message : 'Could not load task details.');
      }
    };
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [selected]);

  function selectTask(id: string) {
    const url = new URL(window.location.href);
    url.searchParams.set('task', id);
    window.history.replaceState(window.history.state, '', url);
    setError('');
    setDetail(undefined);
    setSelected(id);
  }

  async function cancel() {
    try {
      await api.cancelTask(selected);
      const updated = await api.getTask(selected);
      setDetail(updated);
      setTasks((current) => current?.map((item) => item.id === selected ? { ...item, status: updated.status } : item));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not cancel this task.');
    }
  }

  return (
    <section className="min-w-0 space-y-5">
      <h1 className="text-2xl font-bold">Task History</h1>
      {error && <p role="alert" className="text-rose-600">{error}</p>}
      {!tasks && !error && <p role="status">Loading tasks…</p>}
      {tasks?.length === 0 && <p>No tasks submitted.</p>}
      <ul className="space-y-2">
        {tasks?.map((task) => (
          <li key={task.id}>
            <button type="button" aria-pressed={selected === task.id} onClick={() => selectTask(task.id)}
              className="w-full rounded-xl border border-slate-500/40 p-3 text-left">
              <span className="break-words font-semibold">{task.title}</span>
              <span className="block text-xs">{task.status} · {task.steps_count} steps</span>
            </button>
          </li>
        ))}
      </ul>
      {selected && !detail && !error && <p role="status">Loading execution details…</p>}
      {detail && (
        <article className="space-y-3 rounded-xl border border-slate-500/40 p-4">
          <h2 className="text-lg font-bold">{detail.title}</h2>
          <p role="status">{detail.status}</p>
          {['QUEUED', 'EXECUTING'].includes(detail.status) &&
            <button type="button" className="rounded border border-rose-500 px-3 py-2" onClick={cancel}>Cancel task</button>}
          {detail.error_message && <p role="alert">{detail.error_message}</p>}
          <ol className="space-y-2">
            {detail.steps.map((step) => (
              <li key={step.id}>
                <details>
                  <summary className="cursor-pointer">{step.step_order}. {step.title} · {step.status}</summary>
                  {!!step.depends_on?.length && <p>Depends on steps {step.depends_on.join(', ')}</p>}
                  {step.output_result && <p className="whitespace-pre-wrap break-words">{step.output_result}</p>}
                </details>
              </li>
            ))}
          </ol>
          {detail.escrow && (
            <div className="space-y-1 text-sm">
              <h3 className="font-semibold">Escrow · {detail.escrow.status}</h3>
              <p>{detail.escrow.amount_usdc} USDC · Chain {detail.escrow.chain_id}</p>
              {detail.escrow.deposit_tx_hash && <p className="break-all">Funding {detail.escrow.deposit_tx_hash}</p>}
              {detail.escrow.settlement_tx_hash && <p className="break-all">Settlement {detail.escrow.settlement_tx_hash}</p>}
              {detail.escrow.refund_tx_hash && <p className="break-all">Refund {detail.escrow.refund_tx_hash}</p>}
            </div>
          )}
          {detail.proof_of_task_hash && <p className="break-all text-xs">Execution proof {detail.proof_of_task_hash}</p>}
          {detail.final_output && <p className="whitespace-pre-wrap break-words">{detail.final_output}</p>}
        </article>
      )}
    </section>
  );
}
