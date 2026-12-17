import { useEffect, useState } from 'react';
import { API } from '../../api/client';

interface Assignment { done: boolean; item: string; number: number; total: number }
const questions = {
  naturalness: 'How natural does the sample sound?',
  similarity: 'How similar is the speaker to the reference?',
  intelligibility: 'How easy is the sample to understand?',
};

async function listen(code: string, endpoint: string, body?: unknown) {
  const result = await fetch(API + '/api/listen/' + endpoint, {
    method: body ? 'POST' : 'GET', credentials: 'omit', cache: 'no-store',
    headers: { Authorization: 'Listen ' + code, ...(body ? {'Content-Type':'application/json'} : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!result.ok) {
    const problem = await result.json().catch(() => ({}));
    throw new Error(problem.detail || 'Could not load this study. Check your invitation.');
  }
  return result;
}

function Sample({code, path, title, heard}: {code: string; path: string; title: string; heard: () => void}) {
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let cancelled = false;
    let src = '';
    listen(code, path).then(r => r.blob()).then(blob => {
      if (!cancelled) { src = URL.createObjectURL(blob); setUrl(src); }
    }).catch(e => { if (!cancelled) setError(String(e)); });
    return () => { cancelled = true; if (src) URL.revokeObjectURL(src); };
  }, [code, path]);
  return <section><h2>{title}</h2>
    {error ? <p role="alert">{error}</p> : url ? <audio controls controlsList="nodownload" aria-label={title} src={url} onEnded={heard}/> : <p>Loading audio…</p>}
  </section>;
}

export function Listening() {
  const [code, setCode] = useState('');
  const [agree, setAgree] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [current, setCurrent] = useState<Assignment>();
  const [played, setPlayed] = useState({anchor:false, clip:false});
  const [scores, setScores] = useState<Record<string, number>>({});
  async function submit() {
    setBusy(true);
    setError('');
    try {
      if (!current) await listen(code, 'consent', {});
      else await listen(code, current.item + '/rate', scores);
      const next = await (await listen(code, 'next')).json();
      setCurrent(next);
      setPlayed({anchor:false, clip:false});
      setScores({});
      if (next.done) setCode('');
    } catch (e) {
      setError(String(e) + ' Reopen the page with your invitation to resume.');
    } finally { setBusy(false); }
  }
  return <main className="listening study"><div className="panel">
    <div className="study-label">Voice comparison studio</div>
    <h1>Listening study</h1>
    {error && <p role="alert">{error}</p>}
    {current?.done ? <p role="status">Thank you. Your ratings have been saved.</p> :
    <form onSubmit={e => {e.preventDefault(); void submit();}}>
      {!current ? <>
        <p>Listen to a reference voice and a synthetic sample. Your ratings are stored under a participant ID. You may stop at any time and resume with the same code. Contact the study organizer to withdraw your responses.</p>
        <label>Invitation code<input required type="password" autoComplete="off" value={code}
          onChange={e => setCode(e.target.value.trim())} /></label>
        <label className="consent"><input type="checkbox" required checked={agree}
          onChange={e => setAgree(e.target.checked)}/>I agree to participate and have my ratings recorded.</label>
        <button className="primary" disabled={busy || !agree || !code}>Start or resume</button>
      </> : <>
        <p>Sample {current.number} of {current.total} · Play both recordings to the end before submitting.</p>
        <div key={current.item}>
          <Sample title="Reference voice" code={code} path={current.item + '/anchor'} heard={() => setPlayed(p => ({...p,anchor:true}))} />
          <Sample title="Synthetic sample" code={code} path={current.item + '/clip'} heard={() => setPlayed(p => ({...p,clip:true}))} />
        </div>
        <p>1 means very low and 5 means very high.</p>
        {Object.entries(questions).map(([field, question]) => <fieldset key={field}>
          <legend>{question}</legend>
          {[1,2,3,4,5].map(n => <label key={n}><input type="radio" name={field} required checked={scores[field] === n}
            onChange={() => setScores(s => ({...s, [field]: n}))}/>{n}</label>)}
        </fieldset>)}
        <button className="primary" disabled={busy || !played.clip || !played.anchor || Object.keys(scores).length !== 3}>Save and continue</button>
      </>}
    </form>}
  </div></main>;
}
