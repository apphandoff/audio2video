import { useCallback, useEffect, useState } from 'react';
import { FolderOpen, Play, Plus, RefreshCw, Save } from 'lucide-react';
import { apiJson } from '../lib/api';
import { getApiUrl } from '../config';
import {
  Alert, AlertDescription, Badge, Button, Card, CardContent, CardDescription,
  CardFooter, CardHeader, CardTitle, Checkbox, Field, FieldDescription, FieldGroup,
  FieldLabel, Input, Item, ItemActions, ItemContent, ItemDescription, ItemGroup,
  ItemTitle, ReasoningEffortSelect, Select, Textarea,
} from './ui';

const blank = { slug: '', genre: '', language: 'english', reasoning_effort: 'medium', visual_review_required: false, custom_prompt: '', transition: '' };

export function YoutubePage({ genres, settings, transitions, navigate }) {
  const [snapshot, setSnapshot] = useState(null);
  const [form, setForm] = useState(blank);
  const [editing, setEditing] = useState(false);
  const [selectedChannel, setSelectedChannel] = useState('');
  const [runDate, setRunDate] = useState('');
  const [action, setAction] = useState('idle');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const patch = (key, value) => setForm((current) => ({ ...current, [key]: value }));
  const refresh = useCallback(async () => {
    const value = await apiJson('/api/youtube');
    setSnapshot(value);
  }, []);
  useEffect(() => {
    let alive = true;
    let pending = false;
    const poll = async () => {
      if (!alive || pending) return;
      pending = true;
      try { const value = await apiJson('/api/youtube'); if (alive) setSnapshot(value); }
      catch (reason) { if (alive) setError(reason.message); }
      finally { pending = false; }
    };
    poll();
    const timer = window.setInterval(poll, 4000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);
  useEffect(() => {
    if (genres.length) setForm((current) => current.genre ? current : { ...current, genre: genres[0].id });
  }, [genres]);
  const perform = async (name, url, body) => {
    if (action !== 'idle') return;
    setAction(name); setError(''); setNotice('');
    try {
      const value = await apiJson(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      await refresh();
      if (name === 'save') {
        setEditing(true);
        setNotice(`Saved ${value.slug}. Put dated MP3 files directly in its folder.`);
      } else if (name === 'run') {
        setNotice(`${value.queued.length} new jobs queued · ${value.existing.length} already recorded · ${value.date}`);
        if (value.errors.length) setError(value.errors.map((item) => `${item.channel}: ${item.message}`).join(' · '));
      } else setNotice('Retry queued from the existing session checkpoints.');
    } catch (reason) { setError(reason.message); }
    finally { setAction('idle'); }
  };
  const busy = action !== 'idle';
  return <div className="youtube-page">
    <header className="youtube-heading"><div><h1>YouTube channels</h1><p>Drop in dated audio. Keep settings, jobs and finished videos together.</p></div>
      <Button variant="outline" disabled={busy} onClick={() => { setForm({ ...blank, genre: genres[0]?.id || '' }); setEditing(false); setNotice(''); }}><Plus aria-hidden="true" />New channel</Button></header>
    <div aria-live="polite">{error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}{notice && <p className="youtube-notice">{notice}</p>}</div>
    <div className="youtube-columns">
      <Card><CardHeader><CardTitle>{editing ? 'Channel settings' : 'Create a channel'}</CardTitle><CardDescription>A local production profile, not a YouTube account or upload.</CardDescription></CardHeader>
        <form onSubmit={(event) => { event.preventDefault(); perform('save', '/api/youtube/channels', { ...form, model: form.model || settings?.model || 'gpt-6-luna' }); }}>
          <CardContent><FieldGroup>
            <Field><FieldLabel htmlFor="channel-slug">Channel slug</FieldLabel><Input id="channel-slug" value={form.slug} onChange={(event) => patch('slug', event.target.value)} placeholder="homo-apparently" pattern="[a-z0-9]+(-[a-z0-9]+)*" maxLength={64} required disabled={busy || editing} /><FieldDescription>Lowercase letters, numbers and hyphens. This becomes the folder name.</FieldDescription></Field>
            <Field><FieldLabel htmlFor="channel-genre">Genre module</FieldLabel><Select native id="channel-genre" value={form.genre} onValueChange={(value) => { patch('genre', value); patch('transition', ''); }} disabled={busy || !genres.length}>{genres.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</Select></Field>
            <Field><FieldLabel htmlFor="channel-language">Video language</FieldLabel><Select native id="channel-language" value={form.language} onValueChange={(value) => patch('language', value)} disabled={busy}><option value="english">English</option><option value="hindi">Hindi</option></Select></Field>
            <ReasoningEffortSelect id="channel-reasoning" value={form.reasoning_effort} onChange={(value) => patch('reasoning_effort', value)} availableEfforts={settings?.reasoningEfforts} disabled={busy} />
            <Field><FieldLabel htmlFor="channel-transition">Between-frame transition</FieldLabel><Select native id="channel-transition" value={form.genre === 'education' ? 'dark_dip' : form.transition} onValueChange={(value) => patch('transition', value)} disabled={busy || form.genre === 'education'}><option value="">Application default</option>{transitions.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</Select></Field>
            <Field><FieldLabel htmlFor="channel-direction">Visual direction (optional)</FieldLabel><Textarea id="channel-direction" value={form.custom_prompt} onChange={(event) => patch('custom_prompt', event.target.value)} maxLength={settings?.limits?.maxPromptChars || 4000} disabled={busy} /></Field>
            <label className="youtube-review"><Checkbox checked={form.visual_review_required} onChange={(event) => patch('visual_review_required', event.target.checked)} disabled={busy} /><span>Pause for my visual review before compiling</span></label>
          </FieldGroup></CardContent>
          <CardFooter><Button type="submit" disabled={busy || !form.slug || !form.genre}><Save aria-hidden="true" />{action === 'save' ? 'Saving…' : 'Save channel'}</Button></CardFooter>
        </form>
      </Card>
      <div className="youtube-side">
        <Card><CardHeader><CardTitle>Saved channels</CardTitle><CardDescription>{snapshot?.root || 'Reading your channel folder…'}</CardDescription></CardHeader><CardContent>
          {!snapshot ? <p>Reading saved profiles…</p> : !snapshot.channels.length ? <p>Create your first profile, then add audio to its folder.</p> : <ItemGroup>{snapshot.channels.map((channel) => <Item key={channel.slug} variant="outline"><ItemContent><ItemTitle><FolderOpen aria-hidden="true" />{channel.slug}</ItemTitle><ItemDescription>{genres.find((item) => item.id === channel.genre)?.label || channel.genre} · {channel.language} · {channel.reasoning_effort}</ItemDescription><code className="youtube-path">{channel.folder}</code></ItemContent><ItemActions><Button variant="outline" size="sm" disabled={busy} onClick={() => { const { folder: _folder, ...saved } = channel; setForm(saved); setEditing(true); }}>Edit</Button></ItemActions></Item>)}</ItemGroup>}
          {snapshot?.errors.map((item) => <p className="youtube-error" key={item.channel}>{item.channel}: {item.message}</p>)}
        </CardContent></Card>
        <Card><CardHeader><CardTitle>Queue dated audio</CardTitle><CardDescription>Use DD-MM-YY_sequence.mp3, such as 07-10-26_1.mp3. Files go directly inside each channel folder.</CardDescription></CardHeader><CardContent><FieldGroup>
          <Field><FieldLabel htmlFor="queue-channel">Channel</FieldLabel><Select native id="queue-channel" value={selectedChannel} onValueChange={setSelectedChannel} disabled={busy}><option value="">All saved channels</option>{snapshot?.channels.map((channel) => <option key={channel.slug} value={channel.slug}>{channel.slug}</option>)}</Select></Field>
          <Field><FieldLabel htmlFor="queue-date">Audio date</FieldLabel><Input id="queue-date" type="date" value={runDate} onChange={(event) => setRunDate(event.target.value)} disabled={busy} /><FieldDescription>Leave blank for today in Asia/Calcutta. Future files wait for their date. Rescanning never duplicates jobs.</FieldDescription></Field>
        </FieldGroup></CardContent><CardFooter><Button disabled={busy || !snapshot?.channels.length} onClick={() => perform('run', '/api/youtube/run', { ...(selectedChannel ? { channel: selectedChannel } : {}), ...(runDate ? { date: runDate } : {}) })}><Play aria-hidden="true" />{action === 'run' ? 'Queuing…' : 'Run matching audio'}</Button></CardFooter></Card>
      </div>
    </div>
    <Card><CardHeader><CardTitle>Production queue</CardTitle><CardDescription>Jobs survive backend restarts. The frontend can be closed while the backend works. Final MP4s go in each channel’s videos folder.</CardDescription></CardHeader><CardContent>
      {snapshot && !snapshot.jobs.length ? <p>No dated audio has been queued yet.</p> : <ItemGroup>{snapshot?.jobs.map((job) => <Item key={job.session_id} variant="outline"><ItemContent><ItemTitle>{job.filename}<Badge variant={job.status === 'blocked' ? 'destructive' : 'secondary'}>{job.status === 'completed' ? 'Delivered' : job.session_state || job.status}</Badge></ItemTitle><ItemDescription>{job.channel} · {job.settings.genre} · {job.session_id}</ItemDescription>{job.error && <p className="youtube-error">{job.error}</p>}{job.status === 'completed' && <code className="youtube-path">{job.video_path}</code>}</ItemContent><ItemActions>
        <Button variant="outline" size="sm" onClick={() => navigate('session', job.session_id)}>Open session</Button>
        <Button variant="ghost" size="sm" asChild><a href={getApiUrl(`/api/youtube/jobs/${job.session_id}/log`)} target="_blank" rel="noreferrer">Log</a></Button>
        {job.status === 'completed' && <Button size="sm" asChild><a href={getApiUrl(`/api/youtube/jobs/${job.session_id}/video`)}>Download video</a></Button>}
        {job.status === 'blocked' && job.session_state !== 'cancelled' && <Button size="sm" disabled={busy} onClick={() => perform('retry', `/api/youtube/jobs/${job.session_id}/retry`, {})}><RefreshCw aria-hidden="true" />Retry</Button>}
      </ItemActions></Item>)}</ItemGroup>}
    </CardContent></Card>
  </div>;
}
