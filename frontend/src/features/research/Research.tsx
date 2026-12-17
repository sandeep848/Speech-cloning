import { useEffect, useState } from 'react';
import { API, req } from '../../api/client';
import type { Model } from '../../api/types';
import './research.css';

interface Group {
  stage: number;
  speaker: string;
  model: string;
  condition: string;
  scored: number;
  expected: number;
  mean_pitch_spread_st?: number;
  corpus_wer?: number;
  mean_secs?: number;
  mean_scoreq?: number;
  mean_rtf?: number;
}
interface Report {
  id: string;
  name: string;
  metrics: string;
  generation: string;
  counts: Record<string, number>;
  expected: number;
  complete: boolean;
  groups: Group[];
}
interface Dashboard {
  stages: {number: number; expected: number | null; note: string}[];
  reports: Report[];
  models: {model: string; decoding: string[]}[];
}
const stages = ['Pitch range', 'Reference selection', 'Decoding settings', 'Held-out validation'];
const format = (v?: number) => v == null ? '—' : v.toFixed(3);

export function Research() {
  const [data, setData] = useState<Dashboard>();
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0);
  const [filter, setFilter] = useState('all');
  const [index, setIndex] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    req<Dashboard>('/api/research', { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, [version]);
  const report = data?.reports[index] ?? data?.reports[0];
  return <section className="study">
    <div className="heading"><div>
      <h1>Research</h1>
      <p>German voice cloning · Offline experiments</p>
    </div><button className="outline" onClick={() => setVersion(v => v + 1)}>Refresh reports</button></div>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Loading study design…</p>}
    {data && <>
      <div className="study-grid">
        {data.stages.map(s => <article className="panel" key={s.number}>
          <div className="study-label">Stage {s.number} · {s.expected ? s.expected + ' planned' : 'Optional'}</div>
          <h2>{stages[s.number - 1]}</h2><p>{s.note}</p>
        </article>)}
      </div>
      <section className="panel">
        <h2>Run reports</h2>
        {!report ? <p>No reports yet. Run <code>python scripts/research.py report RUN_NAME</code> on the research host and refresh.</p>
         : <>
          <div className="study-actions">
            <label>Run and metric profile
              <select aria-label="Run and metric profile" value={data.reports.indexOf(report)} onChange={e => { setIndex(Number(e.target.value)); setFilter('all'); }}>
                {data.reports.map((r,i) => <option value={i} key={r.name + '/' + r.metrics}>{r.name} · {r.metrics}</option>)}
              </select>
            </label>
            <label>Stage
              <select aria-label="Stage" value={filter} onChange={e => setFilter(e.target.value)}>
                <option value="all">All stages</option>
                {[...new Set(report.groups.map(g => g.stage))].map(s => <option key={s} value={s}>{stages[s-1]}</option>)}
              </select>
            </label>
            <a className="outline" href={API + '/api/research/' + encodeURIComponent(report.name) + '/' + report.metrics + '/export'} download>Download report ZIP</a>
          </div>
          <strong>{report.complete ? 'Complete' : 'Incomplete'} · {report.counts.scored || 0} / {report.expected} scored</strong>
          <progress aria-label="Scored trials" value={report.counts.scored || 0} max={report.expected}/>
          <p>Generation profile {report.generation} · {report.counts.generated || 0} awaiting scores · {report.counts.missing || 0} missing · {report.counts.failed || 0} failed</p>
          <div className="table-responsive" role="region" tabIndex={0} aria-label="Condition results">
          <table className="benchmark-table"><thead><tr>
            {['Stage','Speaker','Model','Condition','Scored','Pitch spread (st)','Corpus WER','SECS','SCOREQ','RTF'].map(k => <th key={k}>{k}</th>)}
          </tr></thead><tbody>
            {report.groups.filter(g => filter === 'all' || String(g.stage) === filter).map(g =>
              <tr key={[g.stage,g.speaker,g.model,g.condition].join('/')}>
                <td>{g.stage}</td><td>{g.speaker}</td><td>{g.model}</td><td>{g.condition}</td>
                <td>{g.scored} / {g.expected}</td><td>{format(g.mean_pitch_spread_st)}</td>
                <td>{g.corpus_wer == null ? '—' : (100*g.corpus_wer).toFixed(2) + '%'}</td>
                <td>{format(g.mean_secs)}</td><td>{format(g.mean_scoreq)}</td><td>{format(g.mean_rtf)}</td>
              </tr>)}
          </tbody></table></div>
          <p>A dash means the metric is unavailable. SCOREQ estimates quality. The ZIP includes paired differences and uncertainty intervals.</p>
        </>}
      </section>
      <section className="panel"><h2>Listener access</h2>
        <p>Issue a separate invitation for each participant on the study host. Listeners need only their invitation code.</p>
        <a href="#listen" target="_blank" rel="noreferrer">Open the listening page</a>
      </section>
    </>}
  </section>;
}

export function SystemPanel({ models }: {models: Model[]}) {
  const [health, setHealth] = useState<{execution:string; reference_configured:boolean}>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    req('/api/health', {signal:controller.signal}).then(setHealth)
      .catch(e => { if(!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, []);
  return <section className="study">
    <div className="heading"><div><h1>System</h1><p>Inference status on the connected host</p></div></div>
    {error && <p role="alert">{error}</p>}
    {health && <div className="panel"><strong>API online · {health.execution} inference</strong>
      <p>Default reference {health.reference_configured ? 'installed' : 'missing'}</p></div>}
    <div className="study-grid">{models.map(m => <article className="panel" key={m.id}>
      <div className="study-label">{m.loaded ? 'Loaded' : m.configured ? 'Configured' : 'Unavailable'}</div>
      <h2>{m.name}</h2><p>{m.loaded ? 'Engine loaded in memory.' : m.configured ? 'Weights have not finished loading.' : 'Check model dependencies on the server.'}</p>
    </article>)}</div>
    <p>Configuration alone does not confirm successful generation. Use the model smoke test on the GPU host.</p>
  </section>;
}
