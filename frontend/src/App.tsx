import { useEffect, useRef, useState } from 'react';

import { API, req, post } from './api/client';
import { Research, SystemPanel } from './features/research/Research';
import { AudioPlayer } from './components/AudioPlayer';

import { Model, Job, Evaluation, defaults } from './api/types';
import { METRIC_DEFS, MetricDef } from './features/evaluation/metrics';
import { PRESET_SCRIPTS_DE, PRESET_SCRIPTS_EN } from './features/generation/presets';

function savedActive(): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem('voice.active') || 'null');
    if (
      Array.isArray(saved) &&
      saved.every((x) => typeof x === 'string' && defaults.some((m) => m.id === x))
    ) {
      return [...new Set(saved)];
    }
  } catch {
    /* fallback to defaults */
  }
  return defaults.map((m) => m.id);
}

interface ReferenceInfo {
  id: string;
  filename: string;
}


const studioTabs = ['Compare', 'Metrics', 'Evaluation'] as const;
const expandedTabs = [...studioTabs, 'Research', 'System'] as const;
type Tab = (typeof expandedTabs)[number];
const tabNames: Record<Tab,string> = {
  Compare: 'Voice Comparison', Metrics: 'Benchmark Metrics', Evaluation: 'Blind Evaluation',
  Research: 'Research', System: 'System'
};

export default function App() {
  const [tab, setTab] = useState<Tab>('Compare');
  const [research, setResearch] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [language, setLanguage] = useState<'German' | 'English'>('German');
  const [models, setModels] = useState<Model[]>(defaults);
  const [active, setActive] = useState<string[]>(savedActive);
  const [reference, setReference] = useState<ReferenceInfo | null>(null);
  const [revealed, setRevealed] = useState(false);
  const [text, setText] = useState('');
  const [batchId, setBatchId] = useState(() => localStorage.getItem('voice.batch') || '');
  const [jobs, setJobs] = useState<Job[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [metrics, setMetrics] = useState<Record<string, Evaluation>>({});
  const [notice, setNotice] = useState('');
  const [discoveryError, setDiscoveryError] = useState('');
  const [loginRequired, setLoginRequired] = useState(false);
  const [token, setToken] = useState('');
  const [sessionVersion, setSessionVersion] = useState(0);
  const [rater, setRater] = useState('Evaluator');
  const [category, setCategory] = useState('naturalness');
  const [rating, setRating] = useState(5);
  const [ratingJob, setRatingJob] = useState('');
  const [agreement, setAgreement] = useState('');
  const [selectedMetricModel, setSelectedMetricModel] = useState<string>('all');
  const [normalizeLength, setNormalizeLength] = useState(false);
  const dragged = useRef('');
  const restoreDraft = useRef(Boolean(batchId));
  const pendingSubmission = useRef<{ payload: string; key: string } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    req<{research?: boolean}>('/api/features', {signal: controller.signal})
      .then(features => { if (!controller.signal.aborted) setResearch(features.research === true); })
      .catch(() => { if (!controller.signal.aborted) setResearch(false); });
    return () => controller.abort();
  }, [sessionVersion]);
  const [clock, setClock] = useState(Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const busy = submitting || jobs.some((j) => ['pending', 'running'].includes(j.status));
  const eligible = active.filter((id) => models.find((m) => m.id === id)?.configured);

  useEffect(() => {
    const listener = () => setLoginRequired(true);
    window.addEventListener('studio-login', listener);
    return () => window.removeEventListener('studio-login', listener);
  }, []);

  useEffect(() => {
    localStorage.setItem('voice.active', JSON.stringify(active));
  }, [active]);

  useEffect(() => {
    let cancelled = false;
    let timer: number;
    const controller = new AbortController();
    const load = async () => {
      try {
        const [profile, available] = await Promise.all([
          req('/api/reference-profile?language=' + language, { signal: controller.signal }),
          req('/api/models', { signal: controller.signal }),
        ]);
        if (cancelled) return;
        setReference(profile.reference);
        setModels(available);
        setDiscoveryError('');
      } catch (error) {
        if (!cancelled) setDiscoveryError((error as Error & { status?: number }).status === 401 ? '' : String(error));
      } finally {
        if (!cancelled) timer = window.setTimeout(load, 15000);
      }
    };
    load();
    return () => {
      cancelled = true;
      clearTimeout(timer);
      controller.abort();
    };
  }, [sessionVersion, language]);

  useEffect(() => {
    if (!batchId) return;
    localStorage.setItem('voice.batch', batchId);
    let cancelled = false;
    let timer: number;
    const controller = new AbortController();
    const poll = async () => {
      try {
        const result = await req('/api/generations/' + batchId, { signal: controller.signal });
        if (cancelled) return;
        setJobs(result.jobs);
        if (restoreDraft.current) {
          restoreDraft.current = false;
          setText(result.text);
        }
        if (result.jobs.some((j: Job) => ['pending', 'running'].includes(j.status))) {
          timer = window.setTimeout(poll, 1500);
        }
      } catch (error) {
        if (cancelled) return;
        if ((error as Error & { status: number }).status === 404) {
          setBatchId('');
          setJobs([]);
          localStorage.removeItem('voice.batch');
        } else if ((error as Error & { status: number }).status !== 401) {
          timer = window.setTimeout(poll, 4000);
        }
        setNotice(String(error));
      }
    };
    poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
      controller.abort();
    };
  }, [batchId, sessionVersion]);

  useEffect(() => {
    if (tab !== 'Metrics' || !jobs.length) return;
    let cancelled = false;
    let timer: number;
    const controller = new AbortController();
    const refresh = async () => {
      const results = await Promise.all(
        jobs.map(
          async (j) =>
            [
              j.id,
              await req('/api/evaluations/' + j.id, { signal: controller.signal }).catch(() => ({
                status: 'unavailable',
                metrics: [],
              })),
            ] as const
        )
      );
      if (cancelled) return;
      setMetrics(Object.fromEntries(results));
      if (results.some(([, r]) => ['pending', 'running'].includes(r.status)) || busy) {
        timer = window.setTimeout(refresh, 2000);
      }
    };
    refresh();
    return () => {
      cancelled = true;
      clearTimeout(timer);
      controller.abort();
    };
  }, [tab, jobs, sessionVersion, busy]);

  function editDraft(value: string) {
    restoreDraft.current = false;
    setText(value);
  }

  function changeLanguage(next: typeof language) {
    if (next === language) return;
    setReference(null);
    setLanguage(next);
  }

  async function generate() {
    if (busy || !text.trim() || !reference || !eligible.length) return;
    const payload = JSON.stringify({ text, models: eligible, language });
    if (pendingSubmission.current?.payload !== payload) {
      const entropy = crypto.getRandomValues(new Uint8Array(16));
      const key = Array.from(entropy, (byte) => byte.toString(16).padStart(2, '0')).join('');
      pendingSubmission.current = { payload, key };
    }
    setSubmitting(true);
    setNotice('');
    try {
      const result = await req('/api/generations', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Idempotency-Key': pendingSubmission.current.key,
        },
        body: payload,
      });
      pendingSubmission.current = null;
      restoreDraft.current = false;
      setJobs(result.jobs);
      setMetrics({});
      setSelectedMetricModel('all');
      setRevealed(false);
      setRatingJob('');
      setAgreement('');
      setBatchId(result.id);
      if (eligible.length !== active.length) {
        setNotice('Unavailable models were skipped. See configuration details.');
      }
    } catch (error) {
      setNotice(String(error));
    } finally {
      setSubmitting(false);
    }
  }

  function move(id: string, target: 'library' | 'comparison') {
    if (!defaults.some((m) => m.id === id)) return;
    setActive((a) =>
      target === 'library' ? a.filter((x) => x !== id) : a.includes(id) ? a : [...a, id]
    );
  }

  function drop(target: 'library' | 'comparison') {
    move(dragged.current, target);
    dragged.current = '';
  }

  function reorder(target: string) {
    const id = dragged.current;
    if (!id || id === target) return;
    setActive((a) => {
      const next = a.filter((x) => x !== id);
      next.splice(next.indexOf(target), 0, id);
      return next;
    });
    dragged.current = '';
  }

  function shiftModel(id: string, direction: number) {
    setActive((current) => {
      const from = current.indexOf(id);
      const to = from + direction;
      if (from < 0 || to < 0 || to >= current.length) return current;
      const next = [...current];
      [next[from], next[to]] = [next[to], next[from]];
      return next;
    });
  }

  function card(id: string) {
    const model = models.find((m) => m.id === id) || {
      id,
      name: id,
      ready: false,
      configured: false,
    };
    const job = jobs.find((j) => j.model_id === id);
    return (
      <article
        className="voice-card"
        key={id}
        draggable={window.matchMedia('(pointer: fine)').matches}
        onDragStart={() => {
          dragged.current = id;
        }}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.stopPropagation();
          reorder(id);
        }}
      >
        <header>
          <span className="handle" aria-hidden="true">
            ⋮⋮
          </span>
          <strong>{model.name}</strong>
          <div className="card-actions">
            <button className="order-btn" aria-label={`Move ${model.name} earlier`}
              disabled={active.indexOf(id) === 0} onClick={() => shiftModel(id, -1)}>↑</button>
            <button className="order-btn" aria-label={`Move ${model.name} later`}
              disabled={active.indexOf(id) === active.length - 1} onClick={() => shiftModel(id, 1)}>↓</button>
            <button className="text-btn" aria-label={`Remove ${model.name}`}
              onClick={() => move(id, 'library')}>Remove</button>
          </div>
        </header>

        {job?.status === 'complete' && job.audio_url ? (
          <AudioPlayer path={job.audio_url + (normalizeLength && canNormalizeLength ? '?normalize_length=1' : '')} />
        ) : (
          <div className="empty-track">
            <div className="track-line" />
            <span>
              {job?.status === 'running'
                ? 'Synthesizing voice…'
                : job?.status === 'pending'
                ? 'Queued in execution pipeline'
                : job?.status === 'failed'
                ? 'Generation failed'
                : model.configured
                ? 'Ready to generate'
                : 'Setup required'}
            </span>
          </div>
        )}

        {model.detail && <p className="model-detail">{model.detail}</p>}

        <footer>
          <span
            className={
              'status-pill ' +
              (job?.status === 'complete'
                ? 'status-success'
                : job?.status === 'running'
                ? 'status-running'
                : job?.status === 'failed'
                ? 'status-error'
                : model.configured
                ? 'status-ready'
                : 'status-neutral')
            }
          >
            {job?.status === 'complete'
              ? 'Complete'
              : job?.status === 'running'
              ? 'Synthesizing…'
              : job?.status === 'pending'
              ? 'Pending'
              : job?.status === 'failed'
              ? 'Failed'
              : model.configured
              ? 'Ready'
              : 'Unavailable'}
          </span>

          {job?.status === 'running' && job.started_at && (
            <span className="timing-stat">
              Elapsed: {Math.max(0, clock / 1000 - job.started_at).toFixed(1)}s
            </span>
          )}
          {job?.runtime_seconds != null && (
            <span className="timing-stat">Latency: {job.runtime_seconds.toFixed(2)}s</span>
          )}
          {job?.status === 'complete' && job.audio_url && (
            <a
              className="btn-card-download"
              href={API + job.audio_url}
              download={`${model.name.replace(/\s+/g, '_')}.wav`}
              title={`Download ${model.name} WAV recording`}
            >
              Download WAV
            </a>
          )}
          {job?.error && <span className="error">{job.error}</span>}
        </footer>
      </article>
    );
  }

  async function saveRating() {
    try {
      await post('/api/ratings', {
        job_id: ratingJob,
        rater: rater.trim(),
        category,
        rating,
      });
      const result = await req('/api/agreement?category=' + category);
      setAgreement(
        result.kappa == null
          ? 'Agreement needs at least two raters with varied scores on shared recordings.'
          : `Cohen’s kappa: ${result.kappa.toFixed(3)} (${result.items} recordings, ${result.raters.join(
              ', '
            )})`
      );
      setNotice('Rating successfully saved.');
    } catch (error) {
      setNotice(String(error));
    }
  }

  function getModelMetric(jobId: string | undefined, key: string): number | null {
    if (!jobId || !metrics[jobId]) return null;
    const m = metrics[jobId].metrics.find((item) => item.name === key);
    return m ? m.value : null;
  }

  const completedJobs = jobs.filter((j) => j.status === 'complete');
  // Job IDs are random UUIDs. Sorting by ID keeps the blind order stable across polls.
  const blindJobs = [...completedJobs].sort((left, right) => left.id.localeCompare(right.id));
  const canNormalizeLength =
    completedJobs.filter((job) => job.audio_url).length >= 2 &&
    jobs.every((job) => job.status !== 'pending' && job.status !== 'running');
  const getLeader = (def: MetricDef) => {
    if (completedJobs.length < 2) return null;
    let bestJob: Job | null = null;
    let bestVal: number | null = null;
    for (const j of completedJobs) {
      const v = getModelMetric(j.id, def.key);
      if (v === null) continue;
      if (bestVal === null) {
        bestVal = v;
        bestJob = j;
      } else if (def.higherIsBetter && v > bestVal) {
        bestVal = v;
        bestJob = j;
      } else if (!def.higherIsBetter && def.higherIsBetter !== undefined && v < bestVal) {
        bestVal = v;
        bestJob = j;
      }
    }
    return bestJob ? models.find((m) => m.id === bestJob!.model_id)?.name : null;
  };

  return (
    <div className="app">
      <aside className={libraryOpen ? 'library-open' : ''} aria-label="Model library and speech presets">
        <div className="brand">
          <div className="brand-copy">
            <div className="brand-logo">
              <span className="brand-pill">VCS</span>
            </div>
            <div className="brand-title">Voice Comparison Studio</div>
            <div className="brand-subtitle">Unified Neural TTS Evaluation</div>
          </div>
          <button className="sidebar-toggle" type="button"
            aria-expanded={libraryOpen} aria-controls="sidebar-content"
            onClick={() => setLibraryOpen((open) => !open)}>
            {libraryOpen ? 'Close library' : 'Models & presets'}
          </button>
        </div>

        <div id="sidebar-content" className="sidebar-content">
          <div className="side-title">AVAILABLE ENGINES</div>
          <section
            className="library"
            onDragOver={(e) => e.preventDefault()}
            onDrop={() => drop('library')}
          >
            {models
              .filter((m) => !active.includes(m.id))
              .map((m) => (
                <button
                  className="library-item"
                  key={m.id}
                  draggable={window.matchMedia('(pointer: fine)').matches}
                  onDragStart={() => {
                    dragged.current = m.id;
                  }}
                  onClick={() => move(m.id, 'comparison')}
                >
                  <span>{m.name}</span>
                  <span className="add-pill">+ Add</span>
                </button>
              ))}
            {!models.some((m) => !active.includes(m.id)) && (
              <div className="drop-hint all-active">All engines in active comparison.</div>
            )}
            <div className="drop-hint">Tap Add or Remove to select engines. Use arrows to change their order.</div>
          </section>

          <label className="length-normalization">
            <input
              type="checkbox"
              checked={normalizeLength}
              disabled={!canNormalizeLength}
              onChange={(event) => setNormalizeLength(event.target.checked)}
            />
            Match playback lengths using silence
          </label>
          {normalizeLength && canNormalizeLength && (
            <p className="sidebar-note">Clips stay at their original length if there is too little silence. Downloads and blind ratings use original audio.</p>
          )}

          <div className="side-title" style={{ marginTop: '24px' }}>
            SPEECH PRESETS
          </div>
          <div className="preset-list">
            {(language === 'English' ? PRESET_SCRIPTS_EN : PRESET_SCRIPTS_DE).map((p, idx) => (
              <button
                key={idx}
                className="preset-btn"
                onClick={() => { editDraft(p.text); setLibraryOpen(false); }}
                title="Click to load preset text"
              >
                {p.name}
              </button>
            ))}
          </div>

        </div>
      </aside>

      <div className="main">
        <nav className={research ? 'expanded' : undefined} aria-label="Studio navigation">
          <div className="nav-tabs">
            {(research ? expandedTabs : studioTabs).map((t) => (
              <button
                key={t}
                className={tab === t ? 'selected' : ''}
                aria-current={tab === t ? 'page' : undefined}
                onClick={() => setTab(t)}
              >
                {tabNames[t]}
              </button>
            ))}
          </div>
          <div className="nav-right">
            <div className="language-toggle" role="group" aria-label="Language selection">
              <button
                type="button"
                className={`lang-btn ${language === 'German' ? 'active' : ''}`}
                onClick={() => changeLanguage('German')}
              >
                German
              </button>
              <button
                type="button"
                className={`lang-btn ${language === 'English' ? 'active' : ''}`}
                onClick={() => changeLanguage('English')}
              >
                English
              </button>
            </div>
            <span className="app-status">
              <span className="status-dot" aria-hidden="true"></span>
              {models.filter((m) => m.configured).length} / 3 engines active
            </span>
          </div>
        </nav>

        <main>
          {(notice || discoveryError) && (
            <div className="notice" role="alert">
              <span>{notice || discoveryError}</span>
              <button onClick={() => {
                if (notice) setNotice('');
                else setDiscoveryError('');
              }}>Dismiss</button>
            </div>
          )}

          {loginRequired && (
            <form
              className="panel login"
              onSubmit={async (e) => {
                e.preventDefault();
                try {
                  await post('/api/session', { token });
                  setToken('');
                  setLoginRequired(false);
                  setNotice('');
                  setSessionVersion((v) => v + 1);
                } catch (error) {
                  setNotice(String(error));
                }
              }}
            >
              <h2>Studio Authorization Required</h2>
              <label>
                Access Token
                <input
                  type="password"
                  autoComplete="current-password"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                />
              </label>
              <button className="primary" type="submit">
                Connect Session
              </button>
            </form>
          )}

          {tab === 'Research' && research && !loginRequired && <Research />}
          {tab === 'System' && research && !loginRequired && <SystemPanel models={models} />}
          {tab === 'Compare' && (
            <>
              <div className="heading">
                <div>
                  <h1>Unified Voice Comparison</h1>
                  <p>
                    Compare all active models with natural speech durations and pacing.
                  </p>
                </div>
                <div className="heading-actions">
                  {completedJobs.length > 0 && batchId && (
                    <a
                      className="outline btn-export"
                      href={API + '/api/exports/' + batchId}
                      download={`voice_comparison_${batchId}.zip`}
                      title="Download complete audio bundle and CSV metrics in a ZIP archive"
                    >
                      Export All
                    </a>
                  )}
                  <button
                    className="primary btn-large"
                    onClick={generate}
                    disabled={busy || loginRequired || !reference || !text.trim() || !eligible.length}
                  >
                    {busy ? 'Synthesizing Audio…' : 'Generate Comparison'}
                  </button>
                </div>
              </div>

              <div className="script-container">
                <div className="script-header">
                  <label className="input-label" htmlFor="speech">
                    Input Speech Script
                  </label>
                  <span className="char-count">{text.length} characters</span>
                </div>
                <textarea
                  id="speech"
                  value={text}
                  onChange={(e) => editDraft(e.target.value)}
                  maxLength={2500}
                  placeholder={
                    language === 'English'
                      ? 'Enter English speech text to clone and benchmark across all TTS models simultaneously…'
                      : 'Enter German speech text to clone and benchmark across all TTS models simultaneously…'
                  }
                />
              </div>

              <div
                className="grid"
                onDragOver={(e) => e.preventDefault()}
                onDrop={() => drop('comparison')}
              >
                <article className="voice-card reference">
                  <header>
                    <span className="badge-ref">REFERENCE</span>
                    <strong>{language} Speaker Profile</strong>
                  </header>
                  {reference ? (
                    <AudioPlayer
                      path={'/api/references/' + reference.id + '/audio'}
                      title={`Ground-Truth ${language} Voice Anchor`}
                    />
                  ) : (
                    <p className="quiet">
                      Place{' '}
                      {language === 'English'
                        ? 'reference_en.wav and reference_en.txt'
                        : 'reference.wav and reference.txt'}{' '}
                      in backend/reference/
                    </p>
                  )}
                  <footer>
                    <span
                      className={
                        'status-pill ' + (reference ? 'status-ready' : 'status-neutral')
                      }
                    >
                      {reference
                        ? `${language} Reference Active`
                        : `${language} Reference Missing`}
                    </span>
                  </footer>
                </article>

                {active.map(card)}
                {!active.length && (
                  <div className="empty-workspace">
                    Open Models & presets to add engines to the comparison.
                  </div>
                )}
              </div>
            </>
          )}

          {tab === 'Metrics' && (
            <>
              <div className="heading">
                <div>
                  <h1>Advanced Evaluation & Benchmark Matrix</h1>
                  <p>
                    Standardized speech metrics including Character Error Rate (CER), Word Error Rate
                    (WER), Real-Time Factor (RTF), Speaker Similarity (ECAPA),
                    ScoreQ MOS, and DNSMOS.
                  </p>
                </div>
              </div>

              {!jobs.length ? (
                <div className="panel empty-state">
                  <h3>No Voice Generations Yet</h3>
                  <p>Switch to the Compare tab and generate speech to calculate the benchmark matrix.</p>
                  <button className="primary" onClick={() => setTab('Compare')}>
                    Go to Compare Voices
                  </button>
                </div>
              ) : (
                <div className="metrics-wrapper">
                  {/* Model Competition Leaderboard */}
                  {completedJobs.length > 0 && (
                    <div className="competition-banner">
                      <div className="comp-item">
                        <span className="comp-badge">MOS QUALITY</span>
                        <strong>
                          {(() => {
                            const scores = completedJobs.map((j) => ({
                              name: models.find((m) => m.id === j.model_id)?.name,
                              val: getModelMetric(j.id, 'scoreq') || 0,
                            }));
                            scores.sort((a, b) => b.val - a.val);
                            return scores[0]?.val > 0 ? `${scores[0].name} (${scores[0].val.toFixed(2)})` : 'Pending';
                          })()}
                        </strong>
                      </div>
                      <div className="comp-item">
                        <span className="comp-badge">SPEAKER SIMILARITY</span>
                        <strong>
                          {(() => {
                            const scores = completedJobs.map((j) => ({
                              name: models.find((m) => m.id === j.model_id)?.name,
                              val: getModelMetric(j.id, 'ecapa_similarity') || 0,
                            }));
                            scores.sort((a, b) => b.val - a.val);
                            return scores[0]?.val > 0 ? `${scores[0].name} (${scores[0].val.toFixed(3)})` : 'Pending';
                          })()}
                        </strong>
                      </div>
                      <div className="comp-item">
                        <span className="comp-badge">HIGHEST SPEED</span>
                        <strong>
                          {(() => {
                            const scores = completedJobs.map((j) => ({
                              name: models.find((m) => m.id === j.model_id)?.name,
                              val: getModelMetric(j.id, 'rtfx') || 0,
                            }));
                            scores.sort((a, b) => b.val - a.val);
                            return scores[0]?.val > 0 ? `${scores[0].name} (${scores[0].val.toFixed(1)}x RT)` : 'Pending';
                          })()}
                        </strong>
                      </div>
                      <div className="comp-item">
                        <span className="comp-badge">ACCURACY (WER)</span>
                        <strong>
                          {(() => {
                            const scores = completedJobs.map((j) => ({
                              name: models.find((m) => m.id === j.model_id)?.name,
                              val: getModelMetric(j.id, 'wer') ?? 999,
                            }));
                            scores.sort((a, b) => a.val - b.val);
                            return scores[0]?.val < 100 ? `${scores[0].name} (${(scores[0].val * 100).toFixed(1)}%)` : 'Pending';
                          })()}
                        </strong>
                      </div>
                    </div>
                  )}

                  {/* View Selector Tabs */}
                  <div className="metrics-view-tabs">
                    <button
                      className={selectedMetricModel === 'all' ? 'active' : ''}
                      onClick={() => setSelectedMetricModel('all')}
                    >
                      Multi-Model Benchmark Matrix
                    </button>
                    {jobs.map((job) => {
                      const m = models.find((mod) => mod.id === job.model_id);
                      return (
                        <button
                          key={job.id}
                          className={selectedMetricModel === job.model_id ? 'active' : ''}
                          onClick={() => setSelectedMetricModel(job.model_id)}
                        >
                          {m?.name || job.model_id} Health Scorecard
                        </button>
                      );
                    })}
                  </div>

                  {/* View 1: Multi-Model Tabular Format */}
                  {selectedMetricModel === 'all' ? (
                    <div className="panel table-panel">
                      <div className="table-top">
                        <h2>Model Competition Matrix</h2>
                        <span className="table-caption">
                          Higher values better for ScoreQ, Similarity, RTFx. Lower better for CER, WER, RTF.
                        </span>
                      </div>
                      <p className="table-scroll-hint">Swipe the table to see every model and metric.</p>
                      <div className="table-responsive" role="region" tabIndex={0}
                        aria-label="Model comparison metrics; scroll horizontally to view all columns">
                        <table className="benchmark-table">
                          <thead>
                            <tr>
                              <th>Metric Field</th>
                              <th>Target / Health Benchmark</th>
                              {jobs.map((j) => (
                                <th key={j.id}>{models.find((m) => m.id === j.model_id)?.name}</th>
                              ))}
                              <th>Leader</th>
                            </tr>
                          </thead>
                          <tbody>
                            {METRIC_DEFS.map((def) => {
                              const leaderName = getLeader(def);
                              return (
                                <tr key={def.key}>
                                  <td className="metric-title-cell">
                                    <strong>{def.label}</strong>
                                    <span className="metric-cat">{def.category}</span>
                                  </td>
                                  <td className="metric-benchmark-cell">{def.benchmark}</td>
                                  {jobs.map((j) => {
                                    const val = getModelMetric(j.id, def.key);
                                    if (val === null) {
                                      return (
                                        <td key={j.id} className="val-pending">
                                          {metrics[j.id]?.status === 'running'
                                            ? 'Calculating…'
                                            : '—'}
                                        </td>
                                      );
                                    }
                                    return (
                                      <td key={j.id} className="val-cell">
                                        <div className="val-text">
                                          {def.format(val)}
                                        </div>
                                      </td>
                                    );
                                  })}
                                  <td className="leader-cell">
                                    {leaderName ? (
                                      <span className="leader-badge">{leaderName}</span>
                                    ) : (
                                      '—'
                                    )}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ) : (
                    /* View 2: Detailed Tabular Format for Selected Model */
                    (() => {
                      const selJob = jobs.find((j) => j.model_id === selectedMetricModel);
                      const selModel = models.find((m) => m.id === selectedMetricModel);
                      const evalData = selJob ? metrics[selJob.id] : null;

                      return (
                        <div className="panel table-panel">
                          <div className="table-top">
                            <h2>{selModel?.name || selectedMetricModel} — Detailed Health Report</h2>
                            {selJob?.status === 'complete' &&
                              ['not_evaluated', 'failed', 'interrupted'].includes(evalData?.status || '') && (
                                <button
                                  className="outline"
                                  onClick={async () => {
                                    try {
                                      await post('/api/evaluations/' + selJob.id, {});
                                      setSessionVersion((v) => v + 1);
                                    } catch (err) {
                                      setNotice(String(err));
                                    }
                                  }}
                                >
                                  Calculate Model Metrics
                                </button>
                              )}
                          </div>

                          <p className="table-scroll-hint">Swipe the table to see every metric detail.</p>
                          <div className="table-responsive" role="region" tabIndex={0}
                            aria-label="Detailed model metrics; scroll horizontally to view all columns">
                            <table className="benchmark-table individual-table">
                              <thead>
                                <tr>
                                  <th>Metric Field</th>
                                  <th>Your Value</th>
                                  <th>Target / Health Benchmark</th>
                                  <th>Health Assessment</th>
                                </tr>
                              </thead>
                              <tbody>
                                {METRIC_DEFS.map((def) => {
                                  const val = getModelMetric(selJob?.id, def.key);
                                  const health = val !== null ? def.getHealth(val) : null;
                                  return (
                                    <tr key={def.key}>
                                      <td className="metric-title-cell">
                                        <strong>{def.label}</strong>
                                        <span className="metric-cat">{def.category}</span>
                                      </td>
                                      <td className="metric-value-cell">
                                        {val !== null ? (
                                          <strong>{def.format(val)}</strong>
                                        ) : (
                                          <span className="val-pending">
                                            {evalData?.status === 'running'
                                              ? 'Measuring…'
                                              : 'Unavailable'}
                                          </span>
                                        )}
                                      </td>
                                      <td className="metric-benchmark-cell">{def.benchmark}</td>
                                      <td>
                                        {health ? (
                                          <span className={'health-pill ' + health.status}>
                                            {health.text}
                                          </span>
                                        ) : (
                                          '—'
                                        )}
                                      </td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          </div>

                          {evalData?.error && <p className="error">{evalData.error}</p>}
                          {evalData?.errors?.map((err) => (
                            <p className="error" key={err.name}>
                              {err.name}: {err.reason}
                            </p>
                          ))}
                        </div>
                      );
                    })()
                  )}
                </div>
              )}
            </>
          )}

          {tab === 'Evaluation' && (
            <div className="evaluation-view">
              <div className="heading">
                <div>
                  <h1>Listening feedback</h1>
                  <p>
                    Listen with model names hidden, then rate each recording.
                  </p>
                </div>
              </div>

              {/* Studio feedback */}
              <div className="panel blind-panel">
                <div className="panel-header-row">
                  <div>
                    <h2>Listening feedback</h2>
                    <p>
                      Use a different evaluator ID for each listener. Saving again replaces that listener’s score for this recording and category.
                    </p>
                  </div>
                  {completedJobs.length > 0 && (
                    <button
                      className="outline"
                      onClick={() => setRevealed((r) => !r)}
                    >
                      {revealed ? 'Hide Model Names' : 'Reveal Model Names'}
                    </button>
                  )}
                </div>

                {!completedJobs.length ? (
                  <div className="empty-state" style={{ padding: '32px 16px' }}>
                    <h3>No Completed Voice Generations Available</h3>
                    <p>Generate speech in the Voice Comparison tab first to run a blind listening test.</p>
                    <button className="primary" onClick={() => setTab('Compare')}>
                      Go to Compare Voices
                    </button>
                  </div>
                ) : (
                  <>
                    <div className="blind-grid">
                      {blindJobs.map((j, idx) => {
                        const letters = ['Alpha', 'Beta', 'Gamma'];
                        const alias = `Voice ${letters[idx] || idx + 1}`;
                        const realName = models.find((m) => m.id === j.model_id)?.name || j.model_id;
                        return (
                          <div className="blind-voice-card" key={j.id}>
                            <div className="blind-card-header">
                              <span className="blind-tag">{alias}</span>
                              {revealed && <strong className="revealed-name">{realName}</strong>}
                            </div>
                            {j.audio_url && <AudioPlayer path={j.audio_url} />}
                          </div>
                        );
                      })}
                    </div>

                    <div className="rating-inputs-row" style={{ marginTop: '20px' }}>
                      <label>Evaluator ID
                        <input maxLength={100} value={rater} onChange={e => setRater(e.target.value)} />
                      </label>
                      <label>Category
                        <select value={category} onChange={e => { setCategory(e.target.value); setAgreement(''); }}>
                          <option value="naturalness">Naturalness</option>
                          <option value="similarity">Speaker similarity</option>
                          <option value="intelligibility">Intelligibility</option>
                        </select>
                      </label>
                      <label>
                        Recording Engine
                        <select
                          value={ratingJob}
                          onChange={(e) => setRatingJob(e.target.value)}
                        >
                          <option value="">Select a generated voice</option>
                          {blindJobs.map((j, idx) => {
                            const letters = ['Alpha', 'Beta', 'Gamma'];
                            const alias = `Voice ${letters[idx] || idx + 1}`;
                            const realName = models.find((m) => m.id === j.model_id)?.name || j.model_id;
                            return (
                              <option key={j.id} value={j.id}>
                                {revealed ? `${alias} (${realName})` : alias}
                              </option>
                            );
                          })}
                        </select>
                      </label>
                      <label>
                        MOS Score
                        <select
                          value={rating}
                          onChange={(e) => setRating(Number(e.target.value))}
                        >
                          <option value={5}>5 - Excellent</option>
                          <option value={4}>4 - Good</option>
                          <option value={3}>3 - Fair</option>
                          <option value={2}>2 - Poor</option>
                          <option value={1}>1 - Bad</option>
                        </select>
                      </label>
                      <button
                        className="primary"
                        disabled={!ratingJob || !rater.trim()}
                        onClick={saveRating}
                      >
                        Submit Score
                      </button>
                    </div>

                    {agreement && <div className="agreement-box">{agreement}</div>}
                  </>
                )}
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

