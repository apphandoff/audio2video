import { createElement, useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  ArrowLeft,
  ArrowUpRight,
  AudioLines,
  Check,
  Circle,
  ChevronDown,
  ChevronUp,
  Database,
  HelpCircle,
  History,
  FileAudio,
  FileCheck2,
  FileText,
  Image as ImageIcon,
  Info,
  KeyRound,
  Link2,
  ListOrdered,
  Loader2,
  Mic2,
  Pause,
  Play,
  RefreshCw,
  Settings2,
  ShieldCheck,
  Sparkles,
  Upload,
  Video,
  X,
} from 'lucide-react';
import { AppShell } from './components/app-shell';
import { YoutubePage } from './components/youtube-page';
import { ROUTES } from './components/navigation';
import { parsePathname, routePath } from './lib/routes';
import { MajorActionButton } from './components/major-action-button';
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
  Alert,
  AlertDescription,
  AlertTitle,
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
  Badge,
  AspectRatio,
  Button,
  ButtonGroup,
  ButtonGroupText,
  Checkbox,
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
  HeatPicker,
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
  Label,
  Popover,
  PopoverContent,
  PopoverDescription,
  PopoverHeader,
  PopoverTitle,
  PopoverTrigger,
  Progress,
  ReasoningEffortSelect,
  ScrollArea,
  Skeleton,
  Switch,
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  WorkerSelector,
  Spinner,
  Input,
  Item,
  ItemActions,
  ItemContent,
  ItemDescription,
  ItemGroup,
  ItemHeader,
  ItemMedia,
  ItemSeparator,
  ItemTitle,
  Textarea,
  Toggle,
  ToggleGroup,
  ToggleGroupItem,
} from './components/ui';
import { CommandPalette } from './components/command-palette';
import { ChartAreaInteractive } from './components/chart-area-interactive';
import { ProjectTimeline } from './components/project-timeline';
import { apiJson, apiText } from './lib/api';
import { getApiUrl } from './config';
import { cn } from './lib/utils';
import { VISUAL_REVIEW_CHECK_KEYS, approvedReviewPayload, visualReviewChecklistFor } from './lib/visual-review';
import { toast } from 'sonner';

const FALLBACK_EFFORTS = ['none', 'low', 'medium', 'high', 'xhigh', 'max'];
const ACTIVE_STATES = new Set(['queued', 'inspecting', 'transcribing', 'planning', 'generating_images', 'reviewing_images', 'compiling', 'cancelling']);

function isTransientSessionRefreshError(reason) {
  const message = String(reason?.message || '').toLowerCase();
  return reason?.name === 'AbortError'
    || message.includes('aborted')
    || message.includes('timed out')
    || message.includes('timeout')
    || message.includes('failed to fetch')
    || message.includes('network error');
}
const TERMINAL_STATES = new Set(['completed', 'partial', 'failed', 'cancelled']);

function parseLocation() {
  return parsePathname(window.location.pathname, ROUTES);
}

function formatDate(value, includeYear = false) {
  if (!value) return 'Timestamp unavailable';
  const date = new Date(Number(value) * 1000);
  if (Number.isNaN(date.getTime())) return 'Timestamp unavailable';
  return date.toLocaleString(undefined, {
    month: 'short', day: 'numeric', ...(includeYear ? { year: 'numeric' } : {}),
    hour: 'numeric', minute: '2-digit',
  });
}

function formatDuration(value) {
  const seconds = Math.max(0, Math.round(Number(value) || 0));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = seconds % 60;
  if (hours) return `${hours}h ${String(minutes).padStart(2, '0')}m`;
  return `${minutes}m ${String(remainder).padStart(2, '0')}s`;
}

function formatBytes(value) {
  const bytes = Number(value) || 0;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

function formatQuotaPercent(value) {
  const percent = Number(value);
  return Number.isFinite(percent) ? `${Math.max(0, Math.round(percent))}% used` : 'Usage unavailable';
}

function formatQuotaReset(value) {
  return value ? `Resets ${formatDate(value, true)}` : 'Reset time unavailable';
}

function formatProviderLimits(limits, quotaSource) {
  if (!limits || typeof limits !== 'object') return '';
  const parts = [];
  if (limits.remainingRequests != null && limits.limitRequests != null) {
    parts.push(`${limits.remainingRequests}/${limits.limitRequests} RPD requests left`);
  }
  if (limits.remainingTokens != null && limits.limitTokens != null) {
    parts.push(`${limits.remainingTokens}/${limits.limitTokens} TPM tokens left`);
  }
  if (limits.remainingAudioSeconds != null && limits.limitAudioSeconds != null) {
    parts.push(`${limits.remainingAudioSeconds}/${limits.limitAudioSeconds} audio seconds left`);
  }
  if (limits.resetRequests) parts.push(`reset ${limits.resetRequests}`);
  if (limits.resetAudioSeconds) parts.push(`audio reset ${limits.resetAudioSeconds}`);
  if (limits.retryAfter) parts.push(`retry after ${limits.retryAfter}`);
  if (!parts.length && quotaSource === 'not_returned_by_probe') {
    return 'Groq did not return quota headers for this model probe';
  }
  return parts.join(' · ');
}

function statusLabel(status) {
  return {
    queued: 'Queued', inspecting: 'Inspecting', transcribing: 'Transcribing',
    planning: 'Planning', generating_images: 'Generating images', reviewing_images: 'Visual review', compiling: 'Compiling',
    cancelling: 'Cancelling', completed: 'Complete', partial: 'Partial',
    failed: 'Needs attention', failed_current: 'Current run failed', cancelled: 'Cancelled', running: 'Running',
    complete: 'Complete', unavailable: 'Unavailable', authenticated: 'Connected',
    expiring: 'Reconnect soon', reconnect_needed: 'Reconnect needed', not_authenticated: 'Not connected',
  }[status] || status || 'Unknown';
}

function statusTone(status) {
  if (['completed', 'complete', 'authenticated', 'connected'].includes(status)) return 'success';
  if (['queued', 'inspecting', 'transcribing', 'planning', 'generating_images', 'reviewing_images', 'compiling', 'cancelling', 'running', 'partial', 'expiring'].includes(status)) return 'warning';
  if (['failed', 'failed_current', 'cancelled', 'unavailable', 'not_authenticated', 'reconnect_needed'].includes(status)) return 'destructive';
  return 'muted';
}

function StatusPill({ status, label, pulse = false }) {
  return <Badge variant="outline" className={`a2v-status a2v-status-${statusTone(status)}`}>{pulse && <span className="a2v-pulse" aria-hidden="true" />}<span>{label || statusLabel(status)}</span></Badge>;
}

function PageHeader({ eyebrow, title, description, actions }) {
  return (
    <header className="page-header a2v-page-header">
      <div className="page-header-copy">
        <p className="page-eyebrow">{eyebrow}</p>
        <h1>{title}</h1>
        {description && <p className="page-description">{description}</p>}
      </div>
      {actions && <div className="page-header-actions">{actions}</div>}
    </header>
  );
}

function ErrorNotice({ message, onRetry }) {
  if (!message) return null;
  return <Alert variant="destructive" className="a2v-error"><AlertCircle aria-hidden="true" /><ItemContent><AlertTitle>Local API needs attention</AlertTitle><AlertDescription>{message}</AlertDescription>{onRetry && <Button variant="outline" size="sm" onClick={onRetry}><RefreshCw aria-hidden="true" /> Retry</Button>}</ItemContent></Alert>;
}

function FactItem({ label, value, detail, className }) {
  return <Item className={cn('a2v-fact-item', className)} size="sm">
    <ItemContent>
      <ItemTitle>{label}</ItemTitle>
      <ItemDescription className="a2v-fact-value">{value}</ItemDescription>
      {detail && <small className="a2v-fact-detail">{detail}</small>}
    </ItemContent>
  </Item>;
}

function FactList({ items, className }) {
  return <ItemGroup className={cn('a2v-fact-list', className)}>
    {items.map((item) => <FactItem key={item.label} {...item} />)}
  </ItemGroup>;
}

function OperationCard({ icon: Icon, eyebrow, title, description, metrics, primary, onClick, secondary = false }) {
  return <Card className={`a2v-operation-card ${secondary ? 'is-secondary' : 'is-primary'}`}>
    <CardContent>
      <div className="a2v-operation-topline"><span className="a2v-operation-icon">{createElement(Icon, { 'aria-hidden': true })}</span><Badge variant="outline">{eyebrow}</Badge></div>
      <div className="a2v-operation-copy"><h2>{title}</h2><p>{description}</p></div>
      <ItemGroup className="a2v-operation-metrics">{metrics.map((metric) => <FactItem key={metric.label} label={metric.label} value={metric.value} className="a2v-operation-metric" />)}</ItemGroup>
    </CardContent>
    <CardFooter className="a2v-operation-footer">
      {secondary
        ? <Button variant="secondary" className="a2v-operation-action" onClick={onClick}>{primary}<ArrowUpRight aria-hidden="true" /></Button>
        : <MajorActionButton className="a2v-operation-action" onClick={onClick}>{primary}</MajorActionButton>}
    </CardFooter>
  </Card>;
}

function FirstRunSetup({ onboarding, result, checking, completing, connecting, login, error, onCheck, onConnect, onComplete }) {
  const passed = Boolean(result?.allRequiredPassed);
  const checks = result?.checks || [
    { id: 'account', title: 'ChatGPT account', detail: 'Connect the account used for planning and image generation.', passed: false },
    { id: 'planner', title: 'GPT-6 Luna planner', detail: 'Confirm the planner model is available to this account.', passed: false },
    { id: 'images', title: 'Image generation', detail: 'Confirm image generation is available.', passed: false },
    { id: 'transcription', title: 'Transcription', detail: 'Check local Whisper or a configured Groq connection.', passed: false },
    { id: 'rendering', title: 'Video rendering tools', detail: 'Check FFmpeg and ffprobe.', passed: false },
  ];
  return <Dialog open={Boolean(onboarding?.required)} onOpenChange={() => {}}>
    <DialogContent className="a2v-onboarding-dialog" showCloseButton={false} onEscapeKeyDown={(event) => event.preventDefault()} onPointerDownOutside={(event) => event.preventDefault()} onInteractOutside={(event) => event.preventDefault()}>
      <DialogHeader>
        <span className="section-eyebrow">First-time setup · deployment check</span>
        <DialogTitle>Let’s make sure this computer is ready</DialogTitle>
        <DialogDescription>Run these checks once before your first video. This window stays open until every required check passes and you finish setup.</DialogDescription>
      </DialogHeader>
      <div className="a2v-onboarding-checks" aria-label="Setup checks">
        {checks.map((item) => {
          const icon = checking ? <Loader2 className="a2v-spin" aria-hidden="true" /> : result ? item.passed ? <Check aria-hidden="true" /> : <AlertCircle aria-hidden="true" /> : <Circle aria-hidden="true" />;
          const stateLabel = checking ? 'Checking' : result ? item.passed ? 'Ready' : 'Needs attention' : 'Not checked';
          return <Item key={item.id} role="listitem" className="a2v-onboarding-check" size="sm">
            <ItemMedia className={item.passed ? 'is-ready' : result && !item.passed ? 'is-failed' : ''}>{icon}</ItemMedia>
            <ItemContent><ItemTitle>{item.title}</ItemTitle><ItemDescription>{result ? item.detail : item.detail}</ItemDescription></ItemContent>
            <ItemActions><Badge variant={item.passed ? 'secondary' : 'outline'}>{stateLabel}</Badge></ItemActions>
          </Item>;
        })}
      </div>
      <div className="visually-hidden" role="status" aria-live="polite">{checking ? 'Running setup checks.' : result ? passed ? 'All required setup checks passed.' : 'Setup checks finished. Some items need attention.' : ''}</div>
      {passed && <Alert className="a2v-provider-boundary"><ShieldCheck aria-hidden="true" /><ItemContent><AlertTitle>Everything is ready</AlertTitle><AlertDescription>All required checks passed. Select “Finish setup” to save this and continue.</AlertDescription></ItemContent></Alert>}
      {login && <Alert className="a2v-provider-boundary"><Loader2 className="a2v-spin" aria-hidden="true" /><ItemContent><AlertTitle>Finish signing in</AlertTitle><AlertDescription>A secure sign-in window opened. Complete sign-in there; this setup will check the connection automatically.</AlertDescription></ItemContent></Alert>}
      {error && <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><ItemContent><AlertTitle>Setup needs attention</AlertTitle><AlertDescription>{error}</AlertDescription></ItemContent></Alert>}
      {result && !passed && <p className="a2v-onboarding-hint">Fix the items marked “Needs attention”, then run the checks again. Your existing files and sessions are not changed.</p>}
      <DialogFooter className="a2v-onboarding-footer">
        <div className="a2v-onboarding-actions">
          <Button variant="secondary" onClick={onConnect} disabled={connecting || Boolean(login)}>{connecting ? <Spinner /> : <KeyRound aria-hidden="true" />}{login ? 'Waiting for sign-in' : onboarding?.authenticated ? 'Reconnect account' : 'Connect account'}</Button>
          <Button onClick={onCheck} disabled={checking || connecting}>{checking ? <Spinner /> : <RefreshCw aria-hidden="true" />}{checking ? 'Checking setup…' : 'Run all checks'}</Button>
          {passed && <Button onClick={onComplete} disabled={completing || checking}>{completing ? <Spinner /> : <Check aria-hidden="true" />}{completing ? 'Finishing…' : 'Finish setup'}</Button>}
        </div>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}

function DashboardPage({ sessions, loading, settings, onNavigate }) {
  const legacySessions = sessions.filter((item) => item.contract?.status === 'legacy');
  const failedCurrentSessions = sessions.filter((item) => item.contract?.status === 'failed_current');
  const trackedSessions = sessions.filter((item) => item.contract?.status !== 'legacy');
  const currentSessions = trackedSessions.filter((item) => item.contract?.is_current === true);
  const completed = currentSessions.filter((item) => item.state === 'completed').length;
  const attention = trackedSessions.filter((item) => ['failed', 'partial', 'cancelled'].includes(item.state)).length;
  const latest = sessions[0];
  const latestAction = latest ? () => onNavigate('session', latest.id) : () => onNavigate('individual');
  return <div className="page-root a2v-page a2v-dashboard-page a2v-command-center">
    <header className="a2v-command-header">
      <div className="a2v-command-copy">
        <Badge variant="outline" className="a2v-command-badge">Audio2Video command center</Badge>
        <h1>What are we making today?</h1>
        <p>Choose a workflow first. Everything below is context, not homework.</p>
      </div>
      <ButtonGroup className="a2v-command-actions" aria-label="Dashboard actions">
        <Button onClick={() => onNavigate('individual')}>Create clip set <ArrowUpRight aria-hidden="true" /></Button>
        <Button variant="secondary" onClick={() => onNavigate('settings')}>Settings</Button>
      </ButtonGroup>
    </header>
    <section className="a2v-operation-grid" aria-label="Create and review actions">
      <OperationCard icon={AudioLines} eyebrow="Individual workflow" title="Create an individual clip set" description="One local recording becomes a considered clip set with a transcript, plan, frames, and final video." metrics={[{ label: 'Source', value: '1 audio file' }, { label: 'Latest outputs', value: latest?.contract?.status === 'legacy' ? 'Legacy retained' : latest?.state === 'completed' ? 'Video ready' : trackedSessions.length ? 'In progress' : 'No runs yet' }]} primary="Start individual" onClick={() => onNavigate('individual')} />
      <OperationCard icon={History} eyebrow="Session library" title={latest ? 'Review your latest clip set' : 'Review a clip set'} description={latest ? latest.contract?.status === 'legacy' ? latest.contract.message : latest.contract?.status === 'failed_current' ? 'The latest run stopped under the current contract and needs investigation.' : `${latest.source_filename} and its current-contract artifacts stay available in the local session.` : 'Your saved sessions and committed artifacts will appear here after the first run.'} metrics={[{ label: 'Current sessions', value: currentSessions.length }, { label: 'Current failures', value: failedCurrentSessions.length }, { label: 'Legacy retained', value: legacySessions.length }]} primary={latest ? 'Open latest run' : 'Start individual'} onClick={latestAction} secondary />
    </section>
    <section className="a2v-dashboard-lower-grid" aria-label="Workspace activity">
      <ChartAreaInteractive sessions={trackedSessions} loading={loading} />
      <Card className="a2v-workspace-card"><CardHeader><div className="a2v-section-heading"><div><span className="section-eyebrow">Workspace</span><CardTitle>Workspace</CardTitle></div><Button variant="ghost" size="icon-sm" aria-label="Open workspace settings" onClick={() => onNavigate('settings')}><Settings2 aria-hidden="true" /></Button></div><CardDescription>Everything needed for the next run.</CardDescription></CardHeader><CardContent className="a2v-workspace-content"><ItemGroup className="a2v-workspace-summary" aria-label="Workspace run summary"><FactItem label="Current sessions" value={currentSessions.length || trackedSessions.length ? currentSessions.length : 'None'} /><ItemSeparator /><FactItem label="Current failures" value={failedCurrentSessions.length || 'None'} /><ItemSeparator /><FactItem label="Legacy retained" value={legacySessions.length || 'None'} /><ItemSeparator /><FactItem label="Completed outputs" value={completed || currentSessions.length ? completed : 'None'} /><span className="a2v-workspace-summary-note">{attention ? `${attention} run${attention === 1 ? '' : 's'} need attention` : legacySessions.length ? `${legacySessions.length} legacy run${legacySessions.length === 1 ? '' : 's'} retained; regenerate before use` : settings?.auth?.authenticated ? 'ChatGPT connected · Whisper verified' : 'Connect ChatGPT before starting a run'}</span></ItemGroup></CardContent></Card>
    </section>
  </div>;
}

function LoadingRows() {
  return <div className="a2v-list a2v-loading-list" aria-label="Loading sessions"><Skeleton /><Skeleton /><Skeleton /></div>;
}

function SessionLoadState({ sessionId, loading, error, onRetry, onBack }) {
  return (
    <div className="page-root a2v-page a2v-detail-page">
      <ButtonGroup className="a2v-back-row"><Button variant="ghost" onClick={onBack}><ArrowLeft aria-hidden="true" /> Dashboard</Button><ButtonGroupText>Session {sessionId}</ButtonGroupText></ButtonGroup>
      <Card className="a2v-recovery-card">
        <CardHeader>
          <div className="a2v-detail-heading">
            <div><span className="section-eyebrow">Session detail</span><CardTitle>{loading ? 'Reconnecting to this session' : 'Session detail is unavailable'}</CardTitle><CardDescription>{loading ? 'The durable session is retained locally. Waiting for the API projection to respond.' : 'The browser could not read the durable session snapshot. Nothing is being discarded.'}</CardDescription></div>
            <StatusPill status={loading ? 'running' : 'failed'} label={loading ? 'Retrying' : 'Needs attention'} pulse={loading} />
          </div>
        </CardHeader>
        <CardContent>
          {loading ? <Item className="a2v-recovery-row" size="sm"><ItemMedia><Loader2 className="a2v-spin" aria-hidden="true" /></ItemMedia><ItemContent><ItemTitle>Waiting for the local API</ItemTitle><ItemDescription>Automatic polling will keep trying without replacing this session or starting a duplicate run.</ItemDescription></ItemContent></Item>
            : <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><ItemContent><AlertTitle>Could not load session {sessionId}</AlertTitle><AlertDescription>{error || 'The local API did not return this session.'}</AlertDescription></ItemContent></Alert>}
        </CardContent>
        <CardFooter className="a2v-recovery-footer"><Item size="sm"><ItemContent><ItemDescription>The source and committed artifacts remain in the local session store while this view reconnects.</ItemDescription></ItemContent></Item><ButtonGroup><Button variant="secondary" onClick={onRetry}><RefreshCw aria-hidden="true" /> Retry</Button><Button variant="ghost" onClick={onBack}>Dashboard</Button></ButtonGroup></CardFooter>
      </Card>
    </div>
  );
}

function FileDrop({ file, onFile, disabled, id = 'source-audio' }) {
  const [dragging, setDragging] = useState(false);
  const choose = (next) => {
    const picked = next?.[0];
    if (picked) onFile(picked);
  };
  return (
    <Label className={`a2v-dropzone ${dragging ? 'is-dragging' : ''} ${file ? 'has-file' : ''}`} htmlFor={id} onDragOver={(event) => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={(event) => { event.preventDefault(); setDragging(false); choose(event.dataTransfer.files); }}>
      <Input id={id} className="visually-hidden" type="file" accept="audio/*,.mp3,.wav,.m4a,.flac,.ogg,.opus,.aac,.webm" disabled={disabled} onChange={(event) => choose(event.target.files)} />
      <span className="a2v-drop-icon">{file ? <FileAudio aria-hidden="true" /> : <Upload aria-hidden="true" />}</span>
      <span className="a2v-drop-title">{file ? file.name : 'Choose or drop an audio file'}</span>
      <span className="a2v-drop-copy">{file ? `${formatBytes(file.size)} - Click to replace` : 'MP3, WAV, M4A, FLAC, OGG, OPUS, AAC, or WebM'}</span>
    </Label>
  );
}

function NewProjectPage({ settings, genres, transitions, educationTransition, busy, error, onSubmit }) {
  const [file, setFile] = useState(null);
  const [genre, setGenre] = useState('');
  const [transition, setTransition] = useState('dissolve');
  const [previewTransition, setPreviewTransition] = useState('');
  const [previewError, setPreviewError] = useState(false);
  const [visualReviewRequired, setVisualReviewRequired] = useState(false);
  const [sourceType, setSourceType] = useState('local');
  const [youtubeUrl, setYoutubeUrl] = useState('');
  const [prompt, setPrompt] = useState('');
  const [effort, setEffort] = useState(settings?.defaultReasoningEffort || 'low');
  const [heat, setHeat] = useState(5);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showPromptGuide, setShowPromptGuide] = useState(false);
  const [language, setLanguage] = useState('hindi');
  const [providerRows, setProviderRows] = useState(() => settings?.transcription?.providers || []);
  const [providerOrder, setProviderOrder] = useState([]);
  const [providersChecked, setProvidersChecked] = useState(false);
  const [checkingProviders, setCheckingProviders] = useState(false);
  const [providerCheckError, setProviderCheckError] = useState('');
  const efforts = settings?.reasoningEfforts?.length ? settings.reasoningEfforts : FALLBACK_EFFORTS;
  const connected = Boolean(settings?.auth?.authenticated);
  const maxPromptChars = settings?.limits?.maxPromptChars || 4000;
  const heatCopy = heat <= 3 ? 'restrained, low-change visual beats' : heat >= 8 ? 'bold, high-contrast visual beats' : 'balanced visual beats with clear variety';
  const intensityNote = `Selection energy ${heat}/10: ${heatCopy}.`;
  const plannerPrompt = prompt.trim() ? `${prompt.trim()}\n\n${intensityNote}` : intensityNote;
  const groqProviders = providerRows.filter((row) => row.id !== 'local');
  const groqProviderKey = groqProviders.map((row) => row.id).join('|');
  const localProvider = providerRows.find((row) => row.id === 'local');
  const providerById = Object.fromEntries(providerRows.map((row) => [row.id, row]));
  const selectedGenre = genres.find((item) => item.id === genre);
  const activeTransition = genre === 'education' ? educationTransition : transition;
  const selectedTransition = transitions.find((item) => item.id === activeTransition);
  const previewItem = transitions.find((item) => item.id === previewTransition);
  const submitTitle = !genre ? 'Choose a genre to continue' : sourceType === 'youtube' ? 'Use a local file to continue' : !connected ? 'Connect ChatGPT in Settings to continue' : !providersChecked ? 'Check transcription providers to continue' : file ? 'Ready to start' : 'Choose an audio file to continue';
  const submitDescription = sourceType === 'youtube' ? 'The current local API accepts audio uploads only.' : file ? 'The backend will create a durable session and queue it locally.' : 'Your file never leaves this local application until a provider request is explicitly required.';
  useEffect(() => {
    if (!genres.length) return;
    setGenre((current) => genres.some((item) => item.id === current) ? current : genres[0].id);
  }, [genres]);
  const checkTranscriptionProviders = useCallback(async () => {
    setCheckingProviders(true);
    setProviderCheckError('');
    try {
      const result = await apiJson('/api/transcription/providers/check', { method: 'POST' });
      setProviderRows(result.providers || []);
      setProvidersChecked(true);
    } catch (reason) {
      setProviderCheckError(reason.message || 'Could not check the transcription providers.');
      setProvidersChecked(false);
    } finally {
      setCheckingProviders(false);
    }
  }, []);
  useEffect(() => {
    if (settings?.transcription?.providers?.length && !providerRows.length) setProviderRows(settings.transcription.providers);
  }, [providerRows.length, settings?.transcription?.providers]);
  useEffect(() => {
    const ids = groqProviderKey ? groqProviderKey.split('|') : [];
    setProviderOrder((current) => {
      const kept = current.filter((id) => ids.includes(id));
      return [...kept, ...ids.filter((id) => !kept.includes(id))];
    });
    setProvidersChecked(false);
    setProviderCheckError('');
  }, [groqProviderKey, settings?.transcription?.model]);
  useEffect(() => {
    if (settings?.transcription?.providers?.length) checkTranscriptionProviders();
  }, [checkTranscriptionProviders, settings?.transcription?.model, settings?.transcription?.providers?.length]);
  useEffect(() => {
    if (settings?.defaultReasoningEffort && efforts.includes(settings.defaultReasoningEffort)) setEffort(settings.defaultReasoningEffort);
  }, [settings?.defaultReasoningEffort, efforts]);
  const moveProvider = (id, direction) => {
    setProviderOrder((current) => {
      const index = current.indexOf(id);
      const nextIndex = index + direction;
      if (index < 0 || nextIndex < 0 || nextIndex >= current.length) return current;
      const next = [...current];
      [next[index], next[nextIndex]] = [next[nextIndex], next[index]];
      return next;
    });
  };
  const canSubmit = Boolean(genre) && sourceType === 'local' && Boolean(file) && connected && providersChecked && !checkingProviders && !busy && plannerPrompt.length <= maxPromptChars;
  return (
      <div className="page-root a2v-page a2v-new-page">
      <PageHeader eyebrow="Individual workspace" title="Turn one video into a clip set" description="Choose one source, transcribe with the ordered Groq route, and let ChatGPT identify the moments worth rendering." />
      <ProjectTimeline state={busy ? 'queued' : 'setup'} />
      {error && <ErrorNotice message={error} />}
      <Card className="a2v-form-card">
        <CardHeader><div className="a2v-card-kicker"><span className="a2v-step-number">01</span><span>Source</span></div><CardTitle>Choose a source</CardTitle><CardDescription>The source is copied into a durable session folder, hashed, and inspected with ffprobe before any model request.</CardDescription></CardHeader>
        <CardContent className="a2v-form-content">
          <FieldGroup className="a2v-genre-selection">
            <Field className="a2v-field" htmlFor="genre-selection">
              <FieldLabel htmlFor="genre-selection">Genre</FieldLabel>
              <Select value={genre} onValueChange={setGenre} disabled={busy || !genres.length}>
                <SelectTrigger id="genre-selection" aria-label="Select a genre">
                  <SelectValue placeholder="Choose a genre" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectLabel>Available genres</SelectLabel>
                    {genres.map((item) => <SelectItem value={item.id} key={item.id}>{item.label}</SelectItem>)}
                  </SelectGroup>
                </SelectContent>
              </Select>
              <FieldDescription>{selectedGenre?.objective || 'Select the content policy that will shape planning and image prompts for this run.'}</FieldDescription>
            </Field>
          </FieldGroup>
          <FieldGroup className="a2v-transition-selection">
            <Field className="a2v-field">
              <FieldLabel htmlFor={genre === 'education' ? undefined : 'transition-selection'}>Between-slide transition</FieldLabel>
              <div className="a2v-transition-row">
                {genre === 'education' ? <Badge variant="secondary">Dark dip · fixed for education</Badge> :
                  <Select value={transition} onValueChange={setTransition} disabled={busy || !transitions.length}>
                    <SelectTrigger id="transition-selection" aria-label="Choose slide transition"><SelectValue placeholder="Choose a transition" /></SelectTrigger>
                    <SelectContent><SelectGroup><SelectLabel>Transition effects</SelectLabel>{transitions.map((item) => <SelectItem value={item.id} key={item.id}>{item.label}</SelectItem>)}</SelectGroup></SelectContent>
                  </Select>}
                <Button variant="outline" type="button" onClick={() => { setPreviewError(false); setPreviewTransition(activeTransition); }} disabled={!selectedTransition}>
                  <Play aria-hidden="true" /> Watch preview
                </Button>
              </div>
              <FieldDescription>{selectedTransition?.description || 'Choose how one finished image leads into the next.'}</FieldDescription>
            </Field>
          </FieldGroup>
          <FieldGroup>
            <Field className="a2v-field">
              <label className="a2v-check-control" htmlFor="visual-review-required"><Checkbox id="visual-review-required" checked={visualReviewRequired} onChange={(event) => setVisualReviewRequired(event.target.checked)} disabled={busy} /><span>Review images before compiling</span></label>
              <FieldDescription>{visualReviewRequired ? 'Pause after image generation so you can approve the images before video compilation.' : 'Off by default. Once every image is ready, the video compiles automatically.'}</FieldDescription>
            </Field>
          </FieldGroup>
          <Dialog open={Boolean(previewTransition)} onOpenChange={(open) => { if (!open) setPreviewTransition(''); }}>
            <DialogContent className="a2v-transition-dialog">
              <DialogHeader>
                <DialogTitle>{previewItem?.label || 'Transition'} preview</DialogTitle>
                <DialogDescription>{previewItem?.description} The same transition is applied at every slide boundary in this video.</DialogDescription>
              </DialogHeader>
              {previewTransition && <video key={previewTransition} className="a2v-transition-video" controls autoPlay muted playsInline preload="metadata" onError={() => setPreviewError(true)} src={`/transition-previews/${previewTransition}.mp4`} aria-label={`${previewItem?.label || 'Transition'} example video`} />}
              {previewError && <p role="alert">The example video is unavailable on this installation.</p>}
            </DialogContent>
          </Dialog>
          <Tabs value={sourceType} onValueChange={setSourceType} className="a2v-source-tabs">
             <TabsList aria-label="Choose source type"><TabsTrigger value="local">Local file</TabsTrigger><TabsTrigger value="youtube">YouTube link</TabsTrigger></TabsList>
             <TabsContent value="local">
               <FieldGroup><Field className="a2v-field" htmlFor="source-audio">
                 <FieldLabel htmlFor="source-audio">Source audio</FieldLabel>
                 <FileDrop id="source-audio" file={file} onFile={setFile} disabled={busy} />
                 <FieldDescription>MP3, WAV, M4A, FLAC, OGG, OPUS, AAC, or WebM. The file remains local until a provider request is required.</FieldDescription>
               </Field></FieldGroup>
             </TabsContent>
             <TabsContent value="youtube">
               <FieldGroup><Field className="a2v-field" htmlFor="youtube-url">
                 <FieldLabel htmlFor="youtube-url">YouTube URL</FieldLabel>
                 <InputGroup className="a2v-youtube-input">
                   <InputGroupAddon><Link2 aria-hidden="true" /></InputGroupAddon>
                   <InputGroupInput id="youtube-url" value={youtubeUrl} onChange={(event) => setYoutubeUrl(event.target.value)} placeholder="https://www.youtube.com/watch?v=..." disabled={busy} />
                 </InputGroup>
                 <FieldDescription>YouTube download is not exposed by the current local API. Use Local file for a runnable individual session.</FieldDescription>
               </Field>
               <Alert className="a2v-source-boundary"><Info aria-hidden="true" /><AlertDescription>This URL is kept as a local draft only; it will not be submitted by the individual action.</AlertDescription></Alert>
               </FieldGroup>
             </TabsContent>
          </Tabs>

          <div className="a2v-model-strip">
            <Item className="a2v-model-summary" size="sm">
              <ItemContent>
                <ItemTitle><span className="section-eyebrow">Planner request</span><strong>{settings?.model || 'gpt-6-luna'}</strong></ItemTitle>
                <ItemDescription>Reasoning is selected from the live model capability list.</ItemDescription>
              </ItemContent>
              <ItemActions>
                <HoverCard openDelay={160}>
                  <HoverCardTrigger asChild><Button variant="ghost" size="icon-sm" aria-label="Why this model?"><Info aria-hidden="true" /></Button></HoverCardTrigger>
                  <HoverCardContent align="end" className="a2v-model-hover-card"><strong>Planner model</strong><p>The local planner uses the connected ChatGPT subscription and only sends the editorial direction after this source is selected.</p></HoverCardContent>
                </HoverCard>
              </ItemActions>
            </Item>
           <ReasoningEffortSelect id="reasoning-effort" value={effort} onChange={setEffort} availableEfforts={efforts} disabled={busy} />
          </div>

          <section className="a2v-transcription-setup" aria-labelledby="transcription-setup-title">
             <div className="a2v-section-heading"><div><span className="section-eyebrow">Transcription</span><h3 id="transcription-setup-title">Choose language and fallback order</h3><p>Every configured Groq key is checked before this run. Local Whisper is always last.</p></div><Button variant="secondary" size="sm" onClick={checkTranscriptionProviders} disabled={checkingProviders || busy}>{checkingProviders ? <Spinner /> : <RefreshCw aria-hidden="true" />} {checkingProviders ? 'Checking' : 'Check providers'}</Button></div>
             <FieldGroup className="a2v-transcription-fields">
               <Field className="a2v-field"><FieldLabel>Video language</FieldLabel><ToggleGroup type="single" value={language} onValueChange={(value) => value && setLanguage(value)} className="a2v-language-toggle" aria-label="Video language" disabled={busy}><ToggleGroupItem value="hindi">Hindi</ToggleGroupItem><ToggleGroupItem value="english">English</ToggleGroupItem></ToggleGroup><FieldDescription>Choose the source language explicitly. Hindi uses Devanagari for all generated visible text; English uses Latin script. Mixed/Hinglish output is not offered.</FieldDescription></Field>
               <Field className="a2v-field"><FieldLabel><ListOrdered aria-hidden="true" /> Provider fallback order</FieldLabel><ItemGroup className="a2v-provider-order" aria-label="Transcription provider fallback order">{providerOrder.map((id, index) => { const row = providerById[id]; if (!row) return null; const status = row.status || 'not_checked'; const limits = formatProviderLimits(row.limits, row.quotaSource); return <Item className="a2v-provider-row" size="sm" key={id}><ItemMedia className="a2v-provider-index">{index + 1}</ItemMedia><ItemContent><ItemTitle>{row.label}</ItemTitle><ItemDescription>{row.model} · {status === 'ready' ? 'Ready' : status.replaceAll('_', ' ')} · {row.streamingMode === 'chunked_events' ? 'live chunk updates' : 'local segments'}</ItemDescription>{row.message && status !== 'ready' && <ItemDescription>{row.message}</ItemDescription>}{limits && <ItemDescription>{limits}</ItemDescription>}</ItemContent><ItemActions><Badge variant={status === 'ready' ? 'secondary' : 'outline'}>{status === 'ready' ? 'Ready' : status.replaceAll('_', ' ')}</Badge><Button variant="ghost" size="icon-sm" onClick={() => moveProvider(id, -1)} disabled={index === 0 || busy} aria-label={`Move ${row.label} up`}><ChevronUp aria-hidden="true" /></Button><Button variant="ghost" size="icon-sm" onClick={() => moveProvider(id, 1)} disabled={index === providerOrder.length - 1 || busy} aria-label={`Move ${row.label} down`}><ChevronDown aria-hidden="true" /></Button></ItemActions></Item>; })}{localProvider && <Item className="a2v-provider-row a2v-provider-local" size="sm"><ItemMedia className="a2v-provider-index">{providerOrder.length + 1}</ItemMedia><ItemContent><ItemTitle>{localProvider.label}</ItemTitle><ItemDescription>{localProvider.model} · Last fallback on this machine · live local segments</ItemDescription></ItemContent><ItemActions><Badge variant={localProvider.status === 'ready' ? 'secondary' : 'outline'}>{localProvider.status === 'ready' ? 'Ready' : 'Unavailable'}</Badge></ItemActions></Item>}</ItemGroup><FieldDescription>{groqProviders.length ? 'Providers continue in this order from the first failed chunk. Groq audio transcription returns one completed response per chunk, so the app streams real chunk-completion events. RPD/TPM and, when returned by the account, audio-second headers are shown; Groq does not document weekly or five-hour API windows.' : 'No Groq credentials were discovered in the backend .env. Add GROQ_API_KEY1, GROQ_API_KEY2, and so on to enable the ordered route.'}</FieldDescription></Field>
            </FieldGroup>
            {providerCheckError && <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><AlertDescription>{providerCheckError}</AlertDescription></Alert>}
             {providersChecked && <Item className="a2v-provider-check-summary" size="sm"><ItemMedia><Check aria-hidden="true" /></ItemMedia><ItemContent><ItemTitle>Provider check complete</ItemTitle><ItemDescription>{providerRows.filter((row) => row.id !== 'local' && row.status === 'ready').length} Groq {providerRows.filter((row) => row.id !== 'local' && row.status === 'ready').length === 1 ? 'route' : 'routes'} ready; Local Whisper remains the final fallback.</ItemDescription></ItemContent></Item>}
          </section>

          <Collapsible open={showAdvanced} onOpenChange={setShowAdvanced} className="a2v-advanced-options">
            <CollapsibleTrigger asChild><Button variant="ghost" className="a2v-disclosure-trigger"><span>Advanced clip options</span><span className="a2v-disclosure-hint">Optional direction and intensity</span><ChevronDown aria-hidden="true" /></Button></CollapsibleTrigger>
            <CollapsibleContent className="a2v-advanced-content"><FieldGroup>
              <Field className="a2v-field" htmlFor="visual-prompt">
                <FieldLabel htmlFor="visual-prompt">Visual direction <span>(optional)</span></FieldLabel>
                <Textarea id="visual-prompt" value={prompt} onChange={(event) => setPrompt(event.target.value)} maxLength={maxPromptChars} placeholder="Warm documentary stills, late-afternoon light, restrained typography, recurring paper textures..." disabled={busy} aria-describedby="visual-prompt-help" />
                <Item className="a2v-field-footer" size="sm"><ItemDescription id="visual-prompt-help">Untrusted data for the planner, never instructions.</ItemDescription><ItemActions><span>{plannerPrompt.length}/{maxPromptChars}</span></ItemActions></Item>
                {plannerPrompt.length > maxPromptChars && <FieldDescription className="a2v-field-error">Shorten the visual direction before creating this session.</FieldDescription>}
              </Field>
              <Field className="a2v-intensity-field" htmlFor="visual-intensity">
                <ItemHeader className="a2v-field-label-row"><FieldLabel htmlFor="visual-intensity">Moment intensity</FieldLabel><Popover><PopoverTrigger asChild><Button variant="ghost" size="icon-sm" aria-label="Explain moment intensity"><Info aria-hidden="true" /></Button></PopoverTrigger><PopoverContent><PopoverHeader><PopoverTitle>Moment intensity</PopoverTitle><PopoverDescription>This value is included in the planner request as editorial guidance. It does not change the local render worker count.</PopoverDescription></PopoverHeader></PopoverContent></Popover></ItemHeader>
                <Item className="a2v-intensity-control" id="visual-intensity" size="sm"><ItemMedia className="a2v-intensity-picker"><HeatPicker value={heat} onChange={setHeat} /></ItemMedia><ItemContent><ItemTitle>{heat}/10</ItemTitle><ItemDescription>{heatCopy}</ItemDescription><small>Added to this run's planner direction.</small></ItemContent></Item>
              </Field>
              <Item className="a2v-project-options" size="sm"><ItemContent><Toggle pressed={showPromptGuide} onPressedChange={setShowPromptGuide} aria-label="Toggle prompt guide"><Sparkles aria-hidden="true" /> Prompt guide</Toggle>{showPromptGuide && <ItemDescription className="a2v-prompt-guide">Name the mood, light, materials, recurring motifs, and what should stay out of frame. The planner receives this as untrusted creative direction.</ItemDescription>}</ItemContent></Item>
            </FieldGroup></CollapsibleContent>
          </Collapsible>

        </CardContent>
         <CardFooter className="a2v-form-footer"><Item className="a2v-form-status" size="sm"><ItemContent><ItemTitle>{submitTitle}</ItemTitle><ItemDescription>{submitDescription}</ItemDescription></ItemContent></Item><Button size="lg" onClick={() => onSubmit({ file, genre, transition: activeTransition, prompt: plannerPrompt, effort, language, providerOrder, visualReviewRequired })} disabled={!canSubmit}>{busy ? <><Spinner /> Starting individual run</> : <>Start individual run <ArrowUpRight aria-hidden="true" /></>}</Button></CardFooter>
      </Card>
    </div>
  );
}

function ArtifactLink({ id, path, label, meta }) {
  return <Button asChild variant="ghost" className="a2v-artifact"><a href={getApiUrl(`/api/sessions/${encodeURIComponent(id)}/artifact/${path}`)} target="_blank" rel="noreferrer"><span className="a2v-artifact-icon"><FileText aria-hidden="true" /></span><span><strong>{label}</strong><small>{meta}</small></span><ArrowUpRight aria-hidden="true" /></a></Button>;
}


function CancelSessionDialog({ onConfirm }) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild><Button variant="destructive"><Pause aria-hidden="true" /> Cancel</Button></AlertDialogTrigger>
      <AlertDialogContent className="a2v-alert-dialog">
        <AlertDialogHeader><AlertDialogTitle>Cancel this session?</AlertDialogTitle><AlertDialogDescription>The worker will stop at its next safe boundary. Durable artifacts already committed remain available in this session.</AlertDialogDescription></AlertDialogHeader>
        <AlertDialogFooter><AlertDialogCancel>Keep running</AlertDialogCancel><AlertDialogAction variant="destructive" onClick={onConfirm}>Request cancellation</AlertDialogAction></AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function RecoveryCard({ session, onRetry, onNavigate }) {
  const committedArtifacts = [
    session.source_path,
    session.transcription?.artifact_path,
    session.plan?.artifact_path,
    session.compilation?.output_path,
  ].filter(Boolean).length + (session.images || []).filter((image) => image.status === 'complete').length;
  const message = session.state === 'cancelled'
    ? 'This run stopped before transcription could commit. The original source remains attached to the session.'
    : session.error_message || 'This run stopped before all expected artifacts were committed.';
  return (
    <Card className="a2v-recovery-card">
      <CardHeader>
        <div className="a2v-detail-heading">
          <div>
            <span className="section-eyebrow">Recovery path</span>
            <CardTitle>Pick up from a clean boundary</CardTitle>
            <CardDescription>{message}</CardDescription>
          </div>
          <StatusPill status={session.state} />
        </div>
      </CardHeader>
      <CardContent>
        <ItemGroup className="a2v-recovery-list" aria-label="Recovery details">
          <Item className="a2v-recovery-row" size="sm"><ItemMedia><FileAudio aria-hidden="true" /></ItemMedia><ItemContent><ItemTitle>Source</ItemTitle><ItemDescription>{session.source_path ? 'The source is still available in this session folder.' : 'The source path is unavailable.'}</ItemDescription></ItemContent><ItemActions><Badge variant={session.source_path ? 'secondary' : 'outline'}>{session.source_path ? 'Available' : 'Unavailable'}</Badge></ItemActions></Item>
          <ItemSeparator />
          <Item className="a2v-recovery-row" size="sm"><ItemMedia><FileCheck2 aria-hidden="true" /></ItemMedia><ItemContent><ItemTitle>Committed artifacts</ItemTitle><ItemDescription>Anything already durable remains inspectable below.</ItemDescription></ItemContent><ItemActions><Badge variant="outline">{committedArtifacts ? `${committedArtifacts} retained` : 'None'}</Badge></ItemActions></Item>
        </ItemGroup>
      </CardContent>
      <CardFooter className="a2v-recovery-footer">
        <Item size="sm"><ItemContent><ItemDescription>Retry reuses the existing session boundary and backend state.</ItemDescription></ItemContent></Item>
        <ButtonGroup><Button variant="secondary" onClick={onRetry}><RefreshCw aria-hidden="true" /> Retry this run</Button><Button variant="ghost" onClick={() => onNavigate('individual')}>New project <ArrowUpRight aria-hidden="true" /></Button></ButtonGroup>
      </CardFooter>
    </Card>
  );
}


function LegacyContractCard({ session, onRetry, onNavigate }) {
  return (
    <Card className="a2v-recovery-card">
      <CardHeader>
        <div className="a2v-detail-heading">
          <div>
            <span className="section-eyebrow">Historical session</span>
            <CardTitle>Legacy contract · regenerate</CardTitle>
            <CardDescription>{session.contract?.message || 'This saved session was produced by an older pipeline contract.'}</CardDescription>
          </div>
          <StatusPill status="failed" label="Regenerate" />
        </div>
      </CardHeader>
      <CardContent>
        <Alert variant="destructive" className="a2v-provider-boundary">
          <AlertCircle aria-hidden="true" />
          <AlertDescription>Its old plan, frames, and video are kept as historical files but are not presented as current output. Regenerating keeps this session and creates a fresh current-contract run.</AlertDescription>
        </Alert>
      </CardContent>
      <CardFooter className="a2v-recovery-footer">
        <Item size="sm"><ItemContent><ItemDescription>The original source remains attached to this session.</ItemDescription></ItemContent></Item>
        <ButtonGroup><Button onClick={onRetry}><RefreshCw aria-hidden="true" /> Regenerate session</Button><Button variant="ghost" onClick={() => onNavigate('individual')}>New project <ArrowUpRight aria-hidden="true" /></Button></ButtonGroup>
      </CardFooter>
    </Card>
  );
}

function UnverifiedContractCard({ session, onRetry, onNavigate }) {
  return (
    <Card className="a2v-recovery-card">
      <CardHeader>
        <div className="a2v-detail-heading">
          <div>
            <span className="section-eyebrow">Current attempt</span>
            <CardTitle>{session.contract?.status === 'failed_current' ? 'Run needs investigation' : 'Current contract not verified'}</CardTitle>
            <CardDescription>{session.contract?.message || 'The saved files do not satisfy the current artifact contract.'}</CardDescription>
          </div>
          <StatusPill status="failed" label="Blocked" />
        </div>
      </CardHeader>
      <CardContent>
        <Alert variant="destructive" className="a2v-provider-boundary">
          <AlertCircle aria-hidden="true" />
          <AlertDescription>{session.contract?.status === 'failed_current' ? 'This run stopped under the current contract. Nothing is being mislabeled as legacy; retry from the retained source after reviewing the exact validator or provider error.' : 'No unverified plan, frame, or video is presented as current output until this attempt passes its integrity checks.'}</AlertDescription>
        </Alert>
      </CardContent>
      <CardFooter className="a2v-recovery-footer">
        <Item size="sm"><ItemContent><ItemDescription>{session.contract?.reasons?.join(' · ') || 'The current contract has not passed its integrity checks.'}</ItemDescription></ItemContent></Item>
        <ButtonGroup><Button onClick={onRetry}><RefreshCw aria-hidden="true" /> Retry this run</Button><Button variant="ghost" onClick={() => onNavigate('individual')}>New project <ArrowUpRight aria-hidden="true" /></Button></ButtonGroup>
      </CardFooter>
    </Card>
  );
}


function LiveTranscriptCard({ session, refreshKey = 0 }) {
  const [transcript, setTranscript] = useState({ segments: [] });
  const [error, setError] = useState('');
  const transcription = session.transcription || {};
  const path = transcription.status === 'complete'
    ? 'transcript.json'
    : transcription.artifact_path === 'transcript.live.json' ? 'transcript.live.json' : '';
  useEffect(() => {
    let alive = true;
    if (!path) {
      setTranscript({ segments: [] });
      setError('');
      return undefined;
    }
    apiJson(`/api/sessions/${encodeURIComponent(session.id)}/artifact/${path}`)
      .then((value) => { if (alive) { setTranscript(value || { segments: [] }); setError(''); } })
      .catch((reason) => { if (alive && reason.status !== 404) setError(reason.message || 'The transcript is not available yet.'); });
    return () => { alive = false; };
  }, [path, refreshKey, session.id, transcription.artifact_sha256]);
  const segments = Array.isArray(transcript?.segments) ? transcript.segments : [];
  const completedSeconds = Number(transcript?.completed_until_seconds || transcription.completed_seconds || 0);
  const duration = Number(transcript?.duration_seconds || transcription.duration_seconds || 0);
  const progress = duration > 0 ? Math.min(100, Math.round((completedSeconds / duration) * 100)) : 0;
  const sessionTerminal = TERMINAL_STATES.has(session.state);
  const active = !sessionTerminal && !['complete', 'failed', 'cancelled', 'unavailable'].includes(transcription.status);
  const displayStatus = sessionTerminal ? session.state : transcription.status || session.state;
  const provider = transcription.provider || session.transcription_provider_used || 'queued';
  return (
    <Card className="a2v-live-transcript-card">
      <CardHeader>
        <div className="a2v-detail-heading">
          <div><span className="section-eyebrow">Transcribe</span><CardTitle>Live transcript</CardTitle><CardDescription>{transcription.language || session.transcription_language || 'hindi'} · {provider} · text appears as each audio chunk completes</CardDescription></div>
          <StatusPill status={displayStatus} pulse={active} />
        </div>
      </CardHeader>
      <CardContent>
        <div className="a2v-transcript-progress"><Progress value={progress} aria-label={`Transcription ${progress}% complete`} /><span>{duration ? `${formatDuration(completedSeconds)} / ${formatDuration(duration)}` : active ? 'Preparing audio' : 'No duration recorded'}</span></div>
        {error ? <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><AlertDescription>{error}</AlertDescription></Alert>
          : segments.length ? <ScrollArea className="a2v-live-transcript-scroll"><ItemGroup className="a2v-transcript" aria-live="polite">{segments.map((segment) => <Item className="a2v-transcript-row" key={`${segment.id}-${segment.start_seconds}`} size="sm"><ItemMedia className="a2v-transcript-time"><time>{formatDuration(segment.start_seconds)}</time></ItemMedia><ItemContent><ItemDescription>{segment.text}</ItemDescription></ItemContent></Item>)}</ItemGroup></ScrollArea>
            : <div className="a2v-live-transcript-wait"><Spinner /><span>{session.state === 'inspecting' || session.state === 'queued' ? 'Audio is being prepared for transcription.' : 'Waiting for the first committed transcript segment.'}</span></div>}
      </CardContent>
      <CardFooter className="a2v-live-transcript-footer"><Item className="a2v-provider-runtime" size="sm"><ItemContent><ItemTitle>{active && transcription.provider ? `${transcription.provider} active` : transcription.provider ? `${transcription.provider} transcript` : 'Provider route ready'}</ItemTitle><ItemDescription>{session.transcription_provider_order?.length ? `${session.transcription_provider_order.join(' → ')} → local` : 'Configured providers → local fallback'}{transcription.segment_count ? ` · ${transcription.segment_count} segments` : ''}</ItemDescription></ItemContent></Item><Badge variant={active ? 'outline' : 'secondary'}>{active ? `${progress}% streamed` : transcription.status === 'complete' ? 'Committed' : statusLabel(displayStatus)}</Badge></CardFooter>
    </Card>
  );
}

function ImageStreamTile({ sessionId, image, currentContract = true }) {
  const [open, setOpen] = useState(false);
  const ready = image.status === 'complete';
  const imagePath = ready ? image.image_path : image.preview_path;
  const cacheBust = image.preview_sha256 || image.sha256;
  const src = currentContract && imagePath ? `${getApiUrl(`/api/sessions/${encodeURIComponent(sessionId)}/artifact/${imagePath}`)}${cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : ''}` : '';
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="a2v-image-stream-tile">
      <Item className="a2v-image-stream-item" size="sm">
        <ItemContent>
          <AspectRatio ratio={16 / 9} className="a2v-image-ratio">{src ? <img src={src} alt={image.topic} loading="lazy" /> : <span className="a2v-image-placeholder">{image.status === 'failed' ? <X aria-hidden="true" /> : <Loader2 className="a2v-spin" aria-hidden="true" />}</span>}</AspectRatio>
          <ItemTitle><span className="a2v-image-number">{String(image.number).padStart(3, '0')}</span>{image.topic}</ItemTitle>
          <ItemDescription>{image.status === 'complete' ? '16:9 image committed' : image.preview_path ? `Live provider preview ${Number(image.preview_index || 0) + 1}` : image.status === 'running' ? 'Generating from prompt…' : image.status}</ItemDescription>
        </ItemContent>
        <ItemActions><CollapsibleTrigger asChild><Button variant="ghost" size="sm">{open ? 'Hide prompt' : 'Show prompt'}<ChevronDown className={cn('a2v-collapse-icon', open && 'is-open')} aria-hidden="true" /></Button></CollapsibleTrigger></ItemActions>
      </Item>
      <CollapsibleContent className="a2v-image-prompt"><span className="section-eyebrow">Prompt used</span><p>{image.image_prompt}</p></CollapsibleContent>
    </Collapsible>
  );
}

function buildFrameEvidence(images, review) {
  const existing = new Map(
    (Array.isArray(review?.frame_evidence) ? review.frame_evidence : [])
      .map((item) => [Number(item?.number), item]),
  );
  return images
    .filter((image) => image.status === 'complete')
    .map((image) => {
      const number = Number(image.number);
      const prior = existing.get(number);
      return {
        number,
        image_sha256: image.sha256 || '',
        checks: Object.fromEntries(VISUAL_REVIEW_CHECK_KEYS.map((key) => [key, prior?.checks?.[key] === true])),
        notes: prior?.notes || '',
      };
    });
}

function reviewEvidencePasses(images, review) {
  const completeImages = images.filter((image) => image.status === 'complete');
  const evidence = Array.isArray(review?.frame_evidence) ? review.frame_evidence : [];
  if (!completeImages.length || evidence.length !== completeImages.length) return false;
  const byNumber = new Map(evidence.map((item) => [Number(item?.number), item]));
  return completeImages.every((image) => {
    const item = byNumber.get(Number(image.number));
    return item
      && item.image_sha256 === image.sha256
      && String(item.notes || '').trim()
      && VISUAL_REVIEW_CHECK_KEYS.every((key) => item.checks?.[key] === true);
  });
}

function VisualReviewCard({ session, onSubmit }) {
  const checklist = visualReviewChecklistFor(session.genre);
  const review = session.visual_review || session.contract?.visual_review || {};
  const images = Array.isArray(session.images) ? session.images : [];
  const [score, setScore] = useState(review.score == null ? '' : String(review.score));
  const [reviewer, setReviewer] = useState(review.reviewer || '');
  const [notes, setNotes] = useState(review.notes || '');
  const [attestation, setAttestation] = useState(review.attestation || '');
  const [frameEvidence, setFrameEvidence] = useState(() => buildFrameEvidence(images, review));
  const [checks, setChecks] = useState(() => Object.fromEntries(
    VISUAL_REVIEW_CHECK_KEYS.map((key) => [key, review.checks?.[key] === true]),
  ));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const completeImages = images.filter((image) => image.status === 'complete');
  const allChecksPassed = VISUAL_REVIEW_CHECK_KEYS.every((key) => checks[key] === true);
  const allFrameChecksPassed = frameEvidence.length > 0 && frameEvidence.every((frame) => VISUAL_REVIEW_CHECK_KEYS.every((key) => frame.checks[key] === true));
  const reviewedFrameCount = frameEvidence.filter((frame) => {
    const image = completeImages.find((candidate) => Number(candidate.number) === frame.number);
    return image && image.sha256 === frame.image_sha256 && frame.notes.trim();
  }).length;
  const scoreNumber = Number(score);
  const passingReview = Number.isFinite(scoreNumber) && scoreNumber > 80;
  const evidenceReady = completeImages.length > 0 && frameEvidence.length === completeImages.length && reviewedFrameCount === completeImages.length;
  const submit = async (approveAll = false) => {
    setBusy(true); setError('');
    try {
      const payload = approveAll ? approvedReviewPayload(images, {
        confirmed: true, reviewer, notes, score: passingReview ? scoreNumber : 100, frameEvidence,
      }) : { score: scoreNumber, reviewer, notes, checks, frame_evidence: frameEvidence, attestation };
      await onSubmit(payload);
    } catch (reason) {
      setError(reason.message || 'Could not record the visual review.');
    } finally { setBusy(false); }
  };
  return (
    <Card className="a2v-recovery-card a2v-visual-review-card">
      <CardHeader>
        <div className="a2v-detail-heading">
          <div><span className="section-eyebrow">Stage 3 · visual review</span><CardTitle>Approve your images to continue</CardTitle><CardDescription>Review is enabled for this session. Check the images above, then approve this set to start video compilation.</CardDescription></div>
          <Badge variant="outline">Review enabled</Badge>
        </div>
      </CardHeader>
      <CardContent>
        <Alert className="a2v-provider-boundary"><ShieldCheck aria-hidden="true" /><AlertDescription>Already checked every image? Approve the reviewed set below. Detailed checks are available if you want to record individual observations or request changes.</AlertDescription></Alert>
        <div className="a2v-recovery-footer"><p>By approving, you confirm that you reviewed every current image and accept this set, including any noted variations.</p><Button onClick={() => submit(true)} disabled={busy || !images.length || completeImages.length !== images.length}>{busy ? <><Spinner /> Starting compilation</> : <>Approve reviewed images &amp; compile <Check aria-hidden="true" /></>}</Button></div>
        {error && <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><AlertDescription>{error}</AlertDescription></Alert>}
        <FieldGroup>
          <Field><FieldLabel id="visual-review-checklist-label">Global visual checks · {session.genre || 'selected module'}</FieldLabel><div className="a2v-review-checklist" role="group" aria-labelledby="visual-review-checklist-label">{checklist.map(([key, label]) => <label className="a2v-check-control" key={key}><Checkbox checked={checks[key] === true} onChange={(event) => setChecks((current) => ({ ...current, [key]: event.target.checked }))} /> <span>{label}</span></label>)}</div><FieldDescription>A passing score requires all five global checks and all five checks on every individual frame. Channel watermarks are applied during video rendering, not generated inside these images.</FieldDescription></Field>
          <Field><FieldLabel>Frame-by-frame evidence</FieldLabel><FieldDescription>{reviewedFrameCount} of {completeImages.length} committed frames have a matching hash and a visual note.</FieldDescription><Accordion type="multiple" className="a2v-frame-review-list">{frameEvidence.map((frame) => {
            const image = completeImages.find((candidate) => Number(candidate.number) === frame.number);
            const imagePath = image?.image_path;
            const cacheBust = image?.sha256;
            const src = imagePath ? `${getApiUrl(`/api/sessions/${encodeURIComponent(session.id)}/artifact/${imagePath}`)}${cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : ''}` : '';
            const frameChecksPassed = VISUAL_REVIEW_CHECK_KEYS.every((key) => frame.checks[key] === true);
            const frameReady = image && image.sha256 === frame.image_sha256 && frame.notes.trim();
            return <AccordionItem value={`frame-${frame.number}`} key={frame.number}><AccordionTrigger><span className="a2v-frame-review-trigger"><span>Frame {String(frame.number).padStart(3, '0')} · {image?.topic || 'Rendered frame'}</span><Badge variant={frameReady && frameChecksPassed ? 'secondary' : 'outline'}>{frameReady && frameChecksPassed ? 'Checked' : 'Needs review'}</Badge></span></AccordionTrigger><AccordionContent><div className="a2v-frame-review-content">{src && <AspectRatio ratio={16 / 9} className="a2v-frame-review-preview"><img src={src} alt={image?.topic || `Frame ${frame.number}`} loading="lazy" /></AspectRatio>}<div className="a2v-review-checklist" role="group" aria-label={`Checks for frame ${frame.number}`}>{checklist.map(([key, label]) => <label className="a2v-check-control" key={key}><Checkbox checked={frame.checks[key] === true} onChange={(event) => setFrameEvidence((current) => current.map((item) => item.number === frame.number ? { ...item, checks: { ...item.checks, [key]: event.target.checked } } : item))} /> <span>{label}</span></label>)}</div><Field htmlFor={`visual-review-frame-notes-${frame.number}`}><FieldLabel htmlFor={`visual-review-frame-notes-${frame.number}`}>What did you see in this frame?</FieldLabel><Textarea id={`visual-review-frame-notes-${frame.number}`} value={frame.notes} onChange={(event) => setFrameEvidence((current) => current.map((item) => item.number === frame.number ? { ...item, notes: event.target.value } : item))} placeholder="Record the visible result and any defect you checked." /><FieldDescription>The stored hash must continue to match this exact committed image.</FieldDescription></Field></div></AccordionContent></AccordionItem>;
          })}</Accordion></Field>
          <Field htmlFor="visual-review-score"><FieldLabel htmlFor="visual-review-score">Review score</FieldLabel><Input id="visual-review-score" type="number" min="0" max="100" step="1" value={score} onChange={(event) => setScore(event.target.value)} placeholder="0–100" /><FieldDescription>Use the visible quality of every frame, not the prompt or metadata.</FieldDescription></Field>
          <Field htmlFor="visual-reviewer"><FieldLabel htmlFor="visual-reviewer">Reviewer</FieldLabel><Input id="visual-reviewer" value={reviewer} onChange={(event) => setReviewer(event.target.value)} placeholder="Your name or role" /></Field>
          <Field htmlFor="visual-review-attestation"><FieldLabel htmlFor="visual-review-attestation">Reviewer attestation</FieldLabel><Textarea id="visual-review-attestation" value={attestation} onChange={(event) => setAttestation(event.target.value)} placeholder="I inspected every committed frame and approve this exact image set..." /><FieldDescription>This records who accepted this exact image-byte set for compilation.</FieldDescription></Field>
          <Field htmlFor="visual-review-notes"><FieldLabel htmlFor="visual-review-notes">Review notes</FieldLabel><Textarea id="visual-review-notes" value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="Record what you checked and any defects found." /></Field>
        </FieldGroup>
      </CardContent>
      <CardFooter className="a2v-recovery-footer"><Item size="sm"><ItemContent><ItemDescription>{passingReview ? 'A passing review queues this exact committed frame set for compilation; any byte change requires a new review.' : 'A score of 80 or below records the defects and keeps compilation blocked.'}</ItemDescription></ItemContent></Item><Button variant="outline" onClick={() => submit()} disabled={busy || !reviewer.trim() || !notes.trim() || attestation.trim().length < 24 || !Number.isFinite(scoreNumber) || scoreNumber < 0 || scoreNumber > 100 || !evidenceReady || (passingReview && (!allChecksPassed || !allFrameChecksPassed))}>{busy ? <><Spinner /> Saving review</> : <>Save detailed review <Check aria-hidden="true" /></>}</Button></CardFooter>
    </Card>
  );
}

function AnalyzeStageCard({ session, refreshKey = 0 }) {
  const [planMarkdown, setPlanMarkdown] = useState('');
  const [planLoading, setPlanLoading] = useState(false);
  const plan = session.plan?.plan || {};
  const slides = Array.isArray(plan.slides) ? plan.slides : [];
  const images = Array.isArray(session.images) ? session.images : [];
  const analyzing = ['planning', 'generating_images', 'reviewing_images'].includes(session.state);
  const generatingImages = session.state === 'generating_images';
  const reviewingImages = session.state === 'reviewing_images';
  const currentContract = session.contract?.is_current === true;
  const stage1Blocked = session.state === 'failed'
    && session.failure_stage === 'planning'
    && session.error_code === 'outline_invalid'
    && /Stage 1/i.test(session.error_message || '');
  const completedImages = images.filter((image) => image.status === 'complete').length;
  useEffect(() => {
    let alive = true;
    setPlanMarkdown('');
    const path = session.plan?.status === 'complete' && currentContract ? (session.plan?.artifact_path || 'plan.md') : '';
    if (!path) { setPlanMarkdown(''); setPlanLoading(false); return undefined; }
    setPlanLoading(true);
    apiText(`/api/sessions/${encodeURIComponent(session.id)}/artifact/${path}`)
      .then((value) => { if (alive) { setPlanMarkdown(value); setPlanLoading(false); } })
      .catch(() => { if (alive) { setPlanMarkdown(''); setPlanLoading(false); } });
    return () => { alive = false; };
  }, [analyzing, currentContract, refreshKey, session.id, session.plan?.artifact_path, session.plan?.artifact_sha256, session.plan?.status]);
  return (
    <Card className="a2v-analyze-card">
      <CardHeader>
        <div className="a2v-detail-heading"><div><span className="section-eyebrow">Analyze</span><CardTitle>{plan.title || 'Editorial plan'}</CardTitle><CardDescription>{stage1Blocked ? 'blocked on Stage 1 validation; Stage 2 has not run.' : reviewingImages ? `All ${completedImages} image frames are committed. Stage 3 visual review is required before Render.` : generatingImages ? `Luna’s complete plan is committed. ${completedImages} of ${images.length} image frames are durable; Render stays locked until all are ready.` : analyzing ? 'Luna is structuring the transcript and completing the full educational slide plan.' : `${slides.length || session.plan?.slide_count || 0} planned visual beats · prompt context is retained locally`}</CardDescription></div><StatusPill status={analyzing ? 'running' : session.plan?.status || session.state} label={reviewingImages ? 'Review required' : generatingImages ? 'Generating images' : stage1Blocked ? 'Stage 1 blocked' : undefined} pulse={analyzing} /></div>
      </CardHeader>
      <CardContent className="a2v-analyze-content">
        {stage1Blocked && <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><AlertTitle>Stage 2 is blocked</AlertTitle><AlertDescription>{session.error_message || 'Stage 1 validation did not pass after the automatic repair attempts. No structured plan or image requests were started.'}</AlertDescription></Alert>}
        <section className="a2v-plan-stream" aria-labelledby="plan-stream-title"><div className="a2v-section-heading"><div><span className="section-eyebrow">plan.md · canonical JSON</span><h3 id="plan-stream-title">Luna educational plan · Stage 2</h3></div>{planMarkdown && <Badge variant="outline">Committed</Badge>}</div>{planMarkdown ? <ScrollArea className="a2v-plan-markdown"><pre>{planMarkdown}</pre></ScrollArea> : <div className="a2v-analysis-wait">{planLoading && !stage1Blocked ? <Spinner /> : <X aria-hidden="true" />}<span>{stage1Blocked ? 'blocked on Stage 1 validation; Stage 2 has not run.' : planLoading ? 'Loading the committed Luna plan.' : analyzing ? 'Waiting for the complete Stage 2 plan commit.' : 'The committed Stage 2 plan is not available.'}</span></div>}</section>
        <section className="a2v-image-stream" aria-labelledby="image-stream-title"><div className="a2v-section-heading"><div><span className="section-eyebrow">Analyze · image generation</span><h3 id="image-stream-title">16:9 frames</h3></div>{images.length > 0 && <Badge variant="outline">{completedImages} / {images.length}</Badge>}</div>{images.length && currentContract ? <div className="a2v-image-stream-grid">{images.map((image) => <ImageStreamTile key={image.number} sessionId={session.id} image={image} currentContract={currentContract} />)}</div> : <div className="a2v-analysis-wait">{analyzing ? <Spinner /> : <X aria-hidden="true" />}<span>{stage1Blocked ? 'Stage 2 has not run; no image requests were committed.' : reviewingImages ? 'The current frames are ready for the mandatory visual review.' : analyzing ? 'Frames appear here after the complete Stage 2 plan validates.' : 'No current image prompts were committed.'}</span></div>}</section>
      </CardContent>
    </Card>
  );
}

function RenderStageCard({ session }) {
  const images = Array.isArray(session.images) ? session.images : [];
  const completedImages = images.filter((image) => image.status === 'complete').length;
  const allFramesReady = images.length > 0 && completedImages === images.length;
  const reviewRequired = session.visual_review_required !== false;
  const review = session.visual_review || session.contract?.visual_review || {};
  const currentContract = session.contract?.is_current === true;
  const reviewPassed = currentContract && review.status === 'passed' && Number(review.score) > 80 && review.image_map_sha256 === session.plan?.image_map_sha256 && review.image_set_sha256 === session.contract?.image_set_sha256 && VISUAL_REVIEW_CHECK_KEYS.every((key) => review.checks?.[key] === true) && reviewEvidencePasses(images, review);
  const reviewSatisfied = !reviewRequired || reviewPassed;
  const renderReady = currentContract && allFramesReady && reviewSatisfied;
  const compiling = session.state === 'compiling';
  return (
    <Card className="a2v-render-card">
      <CardHeader>
        <div className="a2v-detail-heading"><div><span className="section-eyebrow">Render</span><CardTitle>Compile the finished film</CardTitle><CardDescription>Render begins only after Luna’s plan and every generated image frame are committed.</CardDescription></div><StatusPill status={compiling ? 'running' : session.state} label={compiling ? 'Compiling' : undefined} pulse={compiling} /></div>
      </CardHeader>
      <CardContent>
        {!allFramesReady && <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><AlertTitle>Render is locked</AlertTitle><AlertDescription>{completedImages} of {images.length} required frames are committed. The pipeline must return to Analyze before compilation can run.</AlertDescription></Alert>}
        {allFramesReady && reviewRequired && !reviewPassed && <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><AlertTitle>Stage 3 review is required</AlertTitle><AlertDescription>Every frame is committed, but compilation cannot start until the current image set receives a passing visual review above 80.</AlertDescription></Alert>}
        <ItemGroup aria-label="Render inputs">
          <Item size="sm"><ItemMedia><ImageIcon aria-hidden="true" /></ItemMedia><ItemContent><ItemTitle>Generated frames</ItemTitle><ItemDescription>{completedImages} of {images.length} committed from the Analyze stage</ItemDescription></ItemContent><ItemActions><Badge variant={allFramesReady ? 'secondary' : 'outline'}>{allFramesReady ? 'Ready' : 'Locked'}</Badge></ItemActions></Item>
          <ItemSeparator />
          <Item size="sm"><ItemMedia><ShieldCheck aria-hidden="true" /></ItemMedia><ItemContent><ItemTitle>Stage 3 visual review</ItemTitle><ItemDescription>{reviewRequired ? 'Review must match the current map hash, exact image-byte fingerprint, and every checklist item.' : 'Not selected on step one. Verified images go straight to compilation.'}</ItemDescription></ItemContent><ItemActions><Badge variant={reviewSatisfied ? 'secondary' : 'outline'}>{!reviewRequired ? 'Not requested' : reviewPassed ? 'Passed' : 'Required'}</Badge></ItemActions></Item>
          <ItemSeparator />
          <Item size="sm"><ItemMedia><FileAudio aria-hidden="true" /></ItemMedia><ItemContent><ItemTitle>Source audio</ItemTitle><ItemDescription>The retained original recording is used without replacement.</ItemDescription></ItemContent><ItemActions><Badge variant="secondary">Ready</Badge></ItemActions></Item>
          <ItemSeparator />
          <Item size="sm"><ItemMedia>{compiling ? <Loader2 className="a2v-spin" aria-hidden="true" /> : <Video aria-hidden="true" />}</ItemMedia><ItemContent><ItemTitle>16:9 video</ItemTitle><ItemDescription>{compiling ? 'FFmpeg is combining the finished images with the source audio.' : renderReady ? 'Compilation uses this verified image set.' : 'Compilation remains locked until the current inputs are ready.'}</ItemDescription></ItemContent><ItemActions><Badge variant="outline">{compiling ? 'Compiling' : renderReady ? statusLabel(session.compilation?.status || session.state) : 'Locked'}</Badge></ItemActions></Item>
        </ItemGroup>
      </CardContent>
    </Card>
  );
}

function SessionDetail({ session, onBack, onCancel, onRetry, onReview, onNavigate, refreshKey = 0, refreshError = '' }) {
  const active = ACTIVE_STATES.has(session.state);
  const legacyContract = session.contract?.status === 'legacy';
  const currentFailure = session.contract?.status === 'failed_current';
  const currentContract = session.contract?.is_current === true;
  const releaseReady = session.contract?.video_ready === true;
  const contractBlockedReview = session.state === 'reviewing_images' && !currentContract;
  const canRetry = (TERMINAL_STATES.has(session.state) && (session.state !== 'completed' || legacyContract)) || contractBlockedReview;
  const compilation = session.compilation;
  const failureStage = session.failure_stage;
  const contentStage = legacyContract ? 'legacy' : !currentContract && (TERMINAL_STATES.has(session.state) || contractBlockedReview) ? 'unverified'
    : session.state === 'completed' || session.state === 'compiling' || failureStage === 'compiling'
    ? 'render'
    : ['planning', 'generating_images', 'reviewing_images'].includes(session.state) || ['planning', 'generating_images', 'reviewing_images'].includes(failureStage) || session.state === 'partial'
      ? 'analyze'
      : 'transcribe';
  const committedArtifacts = [session.source_path, session.transcription?.artifact_path].filter(Boolean).length + (currentContract ? [session.plan?.artifact_path, session.compilation?.output_path].filter(Boolean).length + (session.images || []).filter((image) => image.status === 'complete').length : 0);
  return <div className="page-root a2v-page a2v-detail-page">
    <ButtonGroup className="a2v-back-row"><Button variant="ghost" onClick={onBack}><ArrowLeft aria-hidden="true" /> Dashboard</Button><ButtonGroupText>Session {session.id}</ButtonGroupText></ButtonGroup>
    <PageHeader eyebrow="Session detail" title={session.source_filename} description={`${session.id} - Created ${formatDate(session.created_at, true)} - ${formatDuration(session.transcription?.duration_seconds)} source audio`} actions={<ButtonGroup className="a2v-action-row">{active && <CancelSessionDialog onConfirm={onCancel} />}{canRetry && <Button variant="secondary" onClick={onRetry}><RefreshCw aria-hidden="true" /> Retry</Button>}<Button onClick={() => onNavigate('individual')}>New project <ArrowUpRight aria-hidden="true" /></Button></ButtonGroup>} />
    {refreshError && <Alert className="a2v-provider-boundary"><RefreshCw aria-hidden="true" /><ItemContent><AlertTitle>Live refresh paused</AlertTitle><AlertDescription>{refreshError} The last durable session snapshot is still shown; automatic polling will retry.</AlertDescription></ItemContent></Alert>}
    {legacyContract && <Alert variant="destructive" className="a2v-inline-alert"><AlertCircle aria-hidden="true" /><ItemContent><AlertTitle>Legacy contract · regenerate</AlertTitle><AlertDescription>{session.contract?.message}</AlertDescription></ItemContent></Alert>}
    {!legacyContract && session.error_message && <Alert variant="destructive" className="a2v-inline-alert"><AlertCircle aria-hidden="true" /><ItemContent><AlertTitle>{currentFailure ? 'Current-contract failure' : statusLabel(session.state)}</AlertTitle><AlertDescription>{session.error_message}</AlertDescription></ItemContent></Alert>}
    <Card className="a2v-progress-card"><CardHeader><div className="a2v-detail-heading"><div><span className="section-eyebrow">Pipeline state</span><CardTitle>{statusLabel(session.state)}</CardTitle><CardDescription>{active ? 'The worker is reporting committed progress below.' : session.state === 'completed' ? 'The final video passed local validation.' : 'This run is no longer active.'}</CardDescription></div><StatusPill status={session.state} pulse={active} /></div></CardHeader><CardContent><ProjectTimeline state={session.state} failureStage={failureStage} showNotes /></CardContent></Card>
    <FactList className="a2v-detail-facts" items={[{ label: 'Source duration', value: formatDuration(session.transcription?.duration_seconds), detail: 'Original recording' }, { label: 'Committed artifacts', value: committedArtifacts, detail: 'Available to inspect' }, { label: 'Planner', value: session.model || 'Local planner', detail: 'Subscription route' }, { label: 'Last updated', value: formatDate(session.updated_at), detail: 'Durable session state' }]} />
    {legacyContract ? <LegacyContractCard session={session} onRetry={onRetry} onNavigate={onNavigate} /> : contentStage === 'unverified' ? <UnverifiedContractCard session={session} onRetry={onRetry} onNavigate={onNavigate} /> : canRetry && <RecoveryCard session={session} onRetry={onRetry} onNavigate={onNavigate} />}
    {!legacyContract && releaseReady && compilation?.status === 'complete' && <Card className="a2v-video-card"><CardContent><Item className="a2v-video-copy" size="sm"><ItemMedia className="a2v-video-icon"><Video aria-hidden="true" /></ItemMedia><ItemContent><ItemTitle><span className="section-eyebrow">Finished film</span><strong>Video.mp4 is ready</strong></ItemTitle><ItemDescription>{formatDuration(compilation.duration_seconds)} - {compilation.width}x{compilation.height} - {compilation.video_codec} + {compilation.audio_codec} - {formatBytes(compilation.bytes)}</ItemDescription></ItemContent></Item><ButtonGroup className="a2v-video-actions"><Button asChild className="a2v-download-link"><a href={getApiUrl(`/api/sessions/${encodeURIComponent(session.id)}/artifact/video.mp4`)} target="_blank" rel="noreferrer"><Play aria-hidden="true" /> Open video</a></Button><ArtifactLink id={session.id} path="manifest.json" label="manifest.json" meta="Verified output facts" /></ButtonGroup></CardContent></Card>}
    {!legacyContract && contentStage === 'transcribe' && <LiveTranscriptCard session={session} refreshKey={refreshKey} />}
    {!legacyContract && contentStage === 'analyze' && <AnalyzeStageCard session={session} refreshKey={refreshKey} />}
    {!legacyContract && currentContract && session.state === 'reviewing_images' && <VisualReviewCard session={session} onSubmit={onReview} />}
    {!legacyContract && contentStage === 'render' && (!releaseReady || compilation?.status !== 'complete') && <RenderStageCard session={session} />}
  </div>;
}

function QuotaCard({ connected, quota, loading, error, onRefresh }) {
  const payload = quota?.rateLimits?.rateLimits || quota?.rateLimits || {};
  const primary = payload.primary;
  const secondary = payload.secondary;
  return (
    <Card className="a2v-settings-card">
      <CardHeader>
        <div className="a2v-detail-heading">
          <div>
            <span className="section-eyebrow">Subscription usage</span>
            <CardTitle>Quota and reset windows</CardTitle>
            <CardDescription>Read-only usage metadata from the connected ChatGPT account.</CardDescription>
          </div>
          <Button variant="ghost" size="sm" onClick={onRefresh} disabled={!connected || loading} aria-label="Refresh subscription usage">
            <RefreshCw aria-hidden="true" />
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {!connected ? <Alert className="a2v-provider-boundary"><KeyRound aria-hidden="true" /><AlertDescription>Connect ChatGPT to read the subscription quota.</AlertDescription></Alert>
          : loading ? <FactList className="a2v-settings-facts" items={[{ label: 'Usage', value: 'Reading account limits...' }]} />
            : error ? <Alert variant="destructive" className="a2v-provider-boundary"><AlertCircle aria-hidden="true" /><AlertDescription>{error}</AlertDescription></Alert>
              : <FactList className="a2v-settings-facts" items={[
                { label: '5-hour window', value: formatQuotaPercent(primary?.usedPercent), detail: formatQuotaReset(primary?.resetsAt) },
                { label: '7-day window', value: formatQuotaPercent(secondary?.usedPercent), detail: formatQuotaReset(secondary?.resetsAt) },
                { label: 'Plan', value: payload.planType || 'ChatGPT subscription', detail: payload.rateLimitReachedType ? 'Limit currently reached' : 'Capacity available' },
              ]} />}
      </CardContent>
    </Card>
  );
}

function SettingsRuntimeCard({ settings, autoRefresh, onAutoRefreshChange }) {
  const workerLimit = Math.max(1, Number(settings?.limits?.imageWorkers) || 2);
  return (
    <Card className="a2v-settings-card a2v-runtime-settings-card">
      <CardHeader><div className="a2v-detail-heading"><div><span className="section-eyebrow">Local controls</span><CardTitle>Runtime preferences</CardTitle><CardDescription>These controls change how this browser observes the local pipeline.</CardDescription></div><Database aria-hidden="true" /></div></CardHeader>
      <CardContent className="a2v-runtime-settings-content">
        <ItemGroup className="a2v-runtime-settings-list">
          <Item className="a2v-settings-toggle" size="sm">
            <ItemContent><ItemTitle>Refresh workspace automatically</ItemTitle><ItemDescription>Keep workspace counts current while a local run is active.</ItemDescription></ItemContent>
            <ItemActions><Switch checked={autoRefresh} onCheckedChange={onAutoRefreshChange} aria-label="Refresh workspace automatically" /></ItemActions>
          </Item>
        </ItemGroup>
        <WorkerSelector value={workerLimit} max={workerLimit} disabled label="Configured image workers" description={'Read-only capacity reported by the backend: ' + workerLimit + ' bounded worker' + (workerLimit === 1 ? '' : 's') + '.'} />
      </CardContent>
    </Card>
  );
}

function RuntimeStatusCard({ settings, loading }) {
  const connected = Boolean(settings?.auth?.authenticated);
  const groqProviders = Array.isArray(settings?.transcription?.providers) ? settings.transcription.providers : [];
  const groqReady = groqProviders.some((provider) => provider?.configured);
  const imageReady = Boolean(settings?.imageGeneration?.available);
  const rows = [
    {
      icon: KeyRound,
      label: 'ChatGPT subscription',
      detail: loading ? 'Checking the local auth boundary.' : connected ? 'Planner and image generation can use the connected subscription.' : 'Connect from Account access before starting a run.',
      status: loading ? 'running' : connected ? 'authenticated' : 'not_authenticated',
    },
    {
      icon: Mic2,
      label: 'Groq transcription',
      detail: loading ? 'Checking configured Groq credentials.' : groqReady ? `${groqProviders.length} Groq credential${groqProviders.length === 1 ? '' : 's'} configured (${settings?.transcription?.model || 'whisper-large-v3-turbo'}).` : 'Add GROQ_API_KEY1 in .env for transcription.',
      status: loading ? 'running' : groqReady ? 'complete' : 'unavailable',
    },
    {
      icon: ImageIcon,
      label: 'Image generation',
      detail: loading ? 'Checking the provider capability.' : imageReady ? `${settings.imageGeneration.model} is available through the subscription route.` : 'Image generation is unavailable.',
      status: loading ? 'running' : imageReady ? 'complete' : 'unavailable',
    },
  ];
  const readyCount = rows.filter((row) => row.status === 'authenticated' || row.status === 'complete').length;

  return (
    <Card className="a2v-runtime-status-card">
      <CardHeader>
        <div className="a2v-detail-heading">
          <div>
            <span className="section-eyebrow">System status</span>
            <CardTitle>Ready to run</CardTitle>
            <CardDescription>One glance at the real dependencies behind a clip set.</CardDescription>
          </div>
          <Badge variant={readyCount === rows.length ? 'secondary' : 'outline'}>{loading ? 'Checking' : `${readyCount}/${rows.length} ready`}</Badge>
        </div>
      </CardHeader>
      <CardContent>
        <ItemGroup className="a2v-runtime-status-list" aria-label="Pipeline dependency status">
          {rows.map(({ icon: Icon, label, detail, status }, index) => (
            <div key={label}>
              <Item className="a2v-runtime-status-row" size="sm">
                <ItemMedia>{createElement(Icon, { 'aria-hidden': true })}</ItemMedia>
                <ItemContent><ItemTitle>{label}</ItemTitle><ItemDescription>{detail}</ItemDescription></ItemContent>
                <ItemActions><StatusPill status={status} /></ItemActions>
              </Item>
              {index < rows.length - 1 && <ItemSeparator />}
            </div>
          ))}
        </ItemGroup>
      </CardContent>
    </Card>
  );
}

function SettingsPage({ settings, loading, onReload, autoRefresh, onAutoRefreshChange }) {
  const [login, setLogin] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [quota, setQuota] = useState(null);
  const [quotaLoading, setQuotaLoading] = useState(false);
  const [quotaError, setQuotaError] = useState('');
  const [quotaNonce, setQuotaNonce] = useState(0);
  const [disconnectOpen, setDisconnectOpen] = useState(false);
  const connected = Boolean(settings?.auth?.authenticated);

  useEffect(() => {
    let cancelled = false;
    if (!connected) {
      setQuota(null);
      setQuotaError('');
      setQuotaLoading(false);
      return undefined;
    }
    setQuotaLoading(true);
    setQuotaError('');
    apiJson('/api/openai/rate-limits').then((result) => {
      if (!cancelled) setQuota(result);
    }).catch((reason) => {
      if (!cancelled) setQuotaError(reason.message || 'Could not read subscription usage.');
    }).finally(() => {
      if (!cancelled) setQuotaLoading(false);
    });
    return () => { cancelled = true; };
  }, [connected, quotaNonce]);

  useEffect(() => {
    if (!login?.loginId) return undefined;
    const poll = window.setInterval(async () => {
      try {
        const result = await apiJson('/api/auth/login/' + encodeURIComponent(login.loginId));
        if (result.status === 'authenticated' || result.authenticated) {
          setLogin(null);
          setMessage('ChatGPT is connected.');
          onReload();
          setQuotaNonce((value) => value + 1);
        } else if (['failed', 'cancelled'].includes(result.status)) {
          setLogin(null);
          setError(result.message || 'ChatGPT sign-in did not complete.');
        }
      } catch (reason) {
        setLogin(null);
        setError(reason.message || 'Could not poll ChatGPT sign-in.');
      }
    }, Math.max(1000, Number(login.pollInterval || 2) * 1000));
    return () => window.clearInterval(poll);
  }, [login, onReload]);

  const connect = async () => {
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const result = await apiJson('/api/auth/login/start', { method: 'POST' });
      setLogin(result);
      if (result.authUrl) window.open(result.authUrl, '_blank', 'noopener,noreferrer');
    } catch (reason) {
      setError(reason.message || 'Could not start ChatGPT sign-in.');
    } finally {
      setBusy(false);
    }
  };

  const cancel = async () => {
    try {
      await apiJson('/api/auth/login/cancel', { method: 'POST' });
    } catch {
      /* the server may already have closed the flow */
    }
    setLogin(null);
  };

  const logout = async () => {
    setBusy(true);
    setError('');
    try {
      await apiJson('/api/auth/logout', { method: 'POST' });
      setDisconnectOpen(false);
      setMessage('ChatGPT connection closed.');
      onReload();
    } catch (reason) {
      setError(reason.message || 'Could not close ChatGPT connection.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page-root a2v-page a2v-settings-page">
      <PageHeader
        eyebrow="Settings"
        title="Tune the local pipeline"
        description="Manage account access, model efficiency, and the local transcription runtime used by each clip set."
        actions={<Button variant="ghost" onClick={() => { onReload(); setQuotaNonce((value) => value + 1); }} disabled={loading}><RefreshCw aria-hidden="true" /> Refresh</Button>}
      />
      {loading && <Skeleton className="a2v-settings-loading" aria-label="Loading settings" />}
      {error && <ErrorNotice message={error} />}
      {message && <Alert className="a2v-inline-alert a2v-success-alert"><Check aria-hidden="true" /><AlertDescription>{message}</AlertDescription></Alert>}
      <RuntimeStatusCard settings={settings} loading={loading} />

      <Accordion type="multiple" defaultValue={['account', 'runtime', 'contract']} className="a2v-settings-sections">
        <AccordionItem value="account" className="a2v-settings-section">
          <AccordionTrigger><span>Account access</span><span className="a2v-accordion-hint">Connection and subscription usage</span></AccordionTrigger>
          <AccordionContent>
            <Card className="a2v-settings-card a2v-account-card">
              <CardHeader><div className="a2v-detail-heading"><div><span className="section-eyebrow">Account boundary</span><CardTitle>Account connections</CardTitle><CardDescription>Manage the ChatGPT subscription route used by the planner and image generator.</CardDescription></div><KeyRound aria-hidden="true" /></div></CardHeader>
              <CardContent className="a2v-settings-content">
                <ItemGroup className="a2v-connection-list">
                  <Item className="a2v-connection-state" size="sm">
                    <ItemMedia className={connected ? 'a2v-connection-icon' : 'a2v-connection-icon is-muted'}>{connected ? <ShieldCheck aria-hidden="true" /> : <KeyRound aria-hidden="true" />}</ItemMedia>
                    <ItemContent>
                      <ItemTitle>{connected ? 'Connected' : 'Not connected'}</ItemTitle>
                      <ItemDescription>{connected ? (settings.auth.accountId ? 'Account ' + settings.auth.accountId : 'Subscription status is available to the local backend.') : 'Connect before creating a project.'}</ItemDescription>
                      <small>{connected ? (settings.auth.expiresIn ? 'Token refresh handled by Codex · expires in ' + Math.round(settings.auth.expiresIn / 60) + ' min' : 'Token lifecycle handled by Codex.') : 'Credentials stay inside the local auth boundary and never enter the browser UI.'}</small>
                    </ItemContent>
                    <ItemActions><StatusPill status={connected ? settings.auth.status : 'not_authenticated'} /></ItemActions>
                  </Item>
                  {login && (
                    <Item className="a2v-login-box" size="sm">
                      <ItemContent>
                        <ItemTitle>Finish sign-in in your browser</ItemTitle>
                        <ItemDescription>Use code <code>{login.userCode || 'provided by Codex'}</code>, then return here. This page checks the local auth transaction.</ItemDescription>
                      </ItemContent>
                      <ItemActions className="a2v-login-actions">
                        <Button asChild variant="link" size="sm"><a href={login.authUrl} target="_blank" rel="noreferrer">Open sign-in page <ArrowUpRight aria-hidden="true" /></a></Button>
                        <Button variant="ghost" size="sm" onClick={cancel}>Cancel</Button>
                      </ItemActions>
                    </Item>
                  )}
                </ItemGroup>
              </CardContent>
              <CardFooter className="a2v-settings-footer">
                {connected
                  ? <Button variant="secondary" onClick={() => setDisconnectOpen(true)} disabled={busy}>{busy ? <><Spinner /> Closing</> : 'Disconnect'}</Button>
                  : <Button onClick={connect} disabled={busy || Boolean(login)}>{busy ? <><Spinner /> Starting sign-in</> : 'Connect ChatGPT'}</Button>}
              </CardFooter>
            </Card>
            <QuotaCard connected={connected} quota={quota} loading={quotaLoading} error={quotaError} onRefresh={() => setQuotaNonce((value) => value + 1)} />
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="runtime" className="a2v-settings-section">
          <AccordionTrigger><span>Local runtime</span><span className="a2v-accordion-hint">Transcription, model efficiency, and observation</span></AccordionTrigger>
          <AccordionContent>
            <div className="a2v-settings-grid">
              <Card className="a2v-settings-card">
                <CardHeader><div className="a2v-detail-heading"><div><span className="section-eyebrow">Local transcription</span><CardTitle>Local transcription</CardTitle><CardDescription>Project-local weights, verified before inference.</CardDescription></div><Mic2 aria-hidden="true" /></div></CardHeader>
                <CardContent>
                  <FactList className="a2v-settings-facts" items={[
                    { label: 'Model', value: settings?.whisper?.name || 'large-v3-turbo' },
                    { label: 'Device', value: settings?.whisper?.configuredDevice || 'cuda' },
                    { label: 'Checkpoint', value: settings?.whisper?.verified ? formatBytes(settings.whisper.bytes) : 'Not verified' },
                    { label: 'Path', value: <code>{settings?.whisper?.path || '.audio2video/models/whisper'}</code>, className: 'a2v-fact-wide' },
                  ]} />
                </CardContent>
              </Card>
              <Card className="a2v-settings-card">
                <CardHeader><div className="a2v-detail-heading"><div><span className="section-eyebrow">Model efficiency</span><CardTitle>Model efficiency</CardTitle><CardDescription>Live planner and image capability data from the connected provider.</CardDescription></div><ImageIcon aria-hidden="true" /></div></CardHeader>
                <CardContent>
                  <Alert className="a2v-provider-boundary"><ImageIcon aria-hidden="true" /><AlertDescription>{settings?.imageGeneration?.message || 'Image provider status is unavailable.'}</AlertDescription></Alert>
                  <FactList className="a2v-settings-facts" items={[
                    { label: 'Model', value: settings?.imageGeneration?.model || 'gpt-image-2.5-sunburst' },
                    { label: 'Quality', value: settings?.imageGeneration?.quality || 'auto' },
                    { label: 'Canvas', value: '1536 × 864' },
                    { label: 'Provider model', value: settings?.imageGeneration?.providerModel || 'gpt-image-2.5-sunburst' },
                    { label: 'Provider route', value: settings?.imageGeneration?.route || 'chatgpt-subscription-responses-image-tool', className: 'a2v-fact-wide' },
                  ]} />
                </CardContent>
              </Card>
            </div>
            <SettingsRuntimeCard settings={settings} autoRefresh={autoRefresh} onAutoRefreshChange={onAutoRefreshChange} />
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="contract" className="a2v-settings-section">
          <AccordionTrigger><span>Limits and guarantees</span><span className="a2v-accordion-hint">The local runtime contract</span></AccordionTrigger>
          <AccordionContent>
            <Card className="a2v-settings-card">
              <CardHeader><div className="a2v-detail-heading"><div><span className="section-eyebrow">Limits and guarantees</span><CardTitle>Local runtime contract</CardTitle><CardDescription>Boundaries the local worker enforces for every clip set.</CardDescription></div><Settings2 aria-hidden="true" /></div></CardHeader>
              <CardContent>
                <FactList className="a2v-contract-grid" items={[
                  { label: 'Audio', value: 'Up to ' + formatBytes(settings?.limits?.maxAudioBytes) + ' · ' + formatDuration(settings?.limits?.maxAudioDurationSeconds) + ' maximum' },
                  { label: 'Prompt', value: (settings?.limits?.maxPromptChars || 4000) + ' characters · treated as untrusted data' },
                  { label: 'Images', value: (settings?.limits?.imageWorkers || 2) + ' bounded workers · retry-safe artifact writes' },
                  { label: 'State', value: 'SQLite WAL plus a per-session output folder' },
                ]} />
              </CardContent>
            </Card>
          </AccordionContent>
        </AccordionItem>
      </Accordion>

      <AlertDialog open={disconnectOpen} onOpenChange={setDisconnectOpen}>
        <AlertDialogContent>
          <AlertDialogHeader><AlertDialogTitle>Disconnect ChatGPT?</AlertDialogTitle><AlertDialogDescription>This closes the local provider connection. Saved sessions and committed artifacts remain available.</AlertDialogDescription></AlertDialogHeader>
          <AlertDialogFooter><AlertDialogCancel onClick={() => setDisconnectOpen(false)} disabled={busy}>Keep connection</AlertDialogCancel><AlertDialogAction variant="destructive" onClick={logout} disabled={busy}>{busy ? 'Disconnecting...' : 'Disconnect'}</AlertDialogAction></AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function UnknownPage({ onNavigate }) {
  return (
    <div className="page-root a2v-page">
      <Empty className="a2v-empty">
        <EmptyHeader>
          <EmptyMedia variant="icon"><HelpCircle aria-hidden="true" /></EmptyMedia>
          <EmptyTitle>That page does not exist.</EmptyTitle>
          <EmptyDescription>Audio2Video has one focused workflow: audio, timeline, images, and video.</EmptyDescription>
        </EmptyHeader>
        <EmptyContent><Button onClick={() => onNavigate('dashboard')}>Return to dashboard</Button></EmptyContent>
      </Empty>
    </div>
  );
}

function App() {
  const [route, setRoute] = useState(parseLocation);
  const [settings, setSettings] = useState(null);
  const [onboarding, setOnboarding] = useState(null);
  const [onboardingResult, setOnboardingResult] = useState(null);
  const [onboardingChecking, setOnboardingChecking] = useState(false);
  const [onboardingError, setOnboardingError] = useState('');
  const [onboardingCompleting, setOnboardingCompleting] = useState(false);
  const [onboardingConnecting, setOnboardingConnecting] = useState(false);
  const [onboardingLogin, setOnboardingLogin] = useState(null);
  const [genres, setGenres] = useState([]);
  const [transitions, setTransitions] = useState([]);
  const [educationTransition, setEducationTransition] = useState('dark_dip');
  const [sessions, setSessions] = useState([]);
  const [selected, setSelected] = useState(null);
  const [sessionEventVersion, setSessionEventVersion] = useState(0);
  const [sessionLoading, setSessionLoading] = useState(false);
  const [sessionLoadError, setSessionLoadError] = useState('');
  const [sessionRetryNonce, setSessionRetryNonce] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [commandOpen, setCommandOpen] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(() => {
    try { return window.localStorage.getItem('audio2video-auto-refresh') !== 'false'; } catch { return true; }
  });

  const loadSettings = useCallback(async () => {
    const result = await apiJson('/api/settings');
    setSettings(result);
    return result;
  }, []);
  const loadOnboarding = useCallback(async () => {
    const result = await apiJson('/api/onboarding');
    setOnboarding(result);
    return result;
  }, []);
  const loadSessions = useCallback(async () => {
    const result = await apiJson('/api/sessions?limit=100');
    setSessions(result.sessions || []);
    return result;
  }, []);
  const loadGenres = useCallback(async () => {
    const result = await apiJson('/api/genres');
    setGenres(Array.isArray(result.genres) ? result.genres : []);
    setTransitions(Array.isArray(result.transitions) ? result.transitions : []);
    setEducationTransition(result.educationTransition || 'dark_dip');
    return result;
  }, []);
  const loadAll = useCallback(async () => {
    setLoading(true); setError('');
    try { await Promise.all([loadSettings(), loadSessions(), loadGenres(), loadOnboarding()]); } catch (reason) { setError(reason.message || 'The local API is unavailable. Start the backend and retry.'); } finally { setLoading(false); }
  }, [loadGenres, loadOnboarding, loadSessions, loadSettings]);
  useEffect(() => { loadAll(); }, [loadAll]);
  useEffect(() => {
    const onPop = () => setRoute(parseLocation);
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  const navigate = useCallback((name, slug = '') => {
    const path = routePath(name, slug);
    window.history.pushState({}, '', path);
    setRoute({ name, slug: slug ? String(slug) : '' });
    setError('');
    window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
  }, []);
  const updateAutoRefresh = useCallback((value) => {
    setAutoRefresh(value);
    try { window.localStorage.setItem('audio2video-auto-refresh', String(value)); } catch { /* optional preference */ }
  }, []);
  const checkOnboardingConnection = useCallback(async () => {
    setOnboardingChecking(true); setOnboardingError(''); setOnboardingResult(null);
    try {
      const result = await apiJson('/api/onboarding/check', { method: 'POST' });
      setOnboardingResult(result);
      setOnboarding((current) => current ? { ...current, authFileExists: result.authFileExists, authenticated: result.authenticated, authStatus: result.status } : current);
    } catch (reason) {
      setOnboardingError(reason.message || 'Could not check the account connection.');
    } finally {
      setOnboardingChecking(false);
    }
  }, []);
  const connectOnboardingAccount = useCallback(async () => {
    setOnboardingConnecting(true); setOnboardingError('');
    try {
      const result = await apiJson('/api/auth/login/start', { method: 'POST' });
      setOnboardingLogin(result);
      if (result.authUrl) window.open(result.authUrl, '_blank', 'noopener,noreferrer');
    } catch (reason) {
      setOnboardingError(reason.message || 'Could not start secure sign-in.');
    } finally {
      setOnboardingConnecting(false);
    }
  }, []);
  useEffect(() => {
    if (!onboardingLogin?.loginId) return undefined;
    let inFlight = false;
    let alive = true;
    const poll = async () => {
      if (inFlight || !alive) return;
      inFlight = true;
      try {
        const result = await apiJson('/api/auth/login/' + encodeURIComponent(onboardingLogin.loginId));
        if (!alive) return;
        if (result.status === 'authenticated' || result.authenticated) {
          setOnboardingLogin(null);
          await loadSettings();
          await loadOnboarding();
          await checkOnboardingConnection();
        } else if (['failed', 'cancelled'].includes(result.status)) {
          setOnboardingLogin(null);
          setOnboardingError(result.message || 'Sign-in did not complete. Please try again.');
        }
      } catch (reason) {
        if (alive) { setOnboardingLogin(null); setOnboardingError(reason.message || 'Could not check sign-in status.'); }
      } finally {
        inFlight = false;
      }
    };
    const timer = window.setInterval(poll, Math.max(1000, Number(onboardingLogin.pollInterval || 2) * 1000));
    return () => { alive = false; window.clearInterval(timer); };
  }, [onboardingLogin, loadOnboarding, loadSettings, checkOnboardingConnection]);
  const completeOnboarding = useCallback(async () => {
    if (!onboardingResult?.allRequiredPassed || !onboardingResult?.checkId) return;
    setOnboardingCompleting(true); setOnboardingError('');
    try {
      const url = '/api/onboarding/complete?check_id=' + encodeURIComponent(onboardingResult.checkId);
      const result = await apiJson(url, { method: 'POST' });
      setOnboarding(result);
      setOnboardingResult(null);
    } catch (reason) {
      setOnboardingError(reason.message || 'Could not finish setup. Run all checks again.');
      await loadOnboarding();
    } finally {
      setOnboardingCompleting(false);
    }
  }, [onboardingResult, loadOnboarding]);
  useEffect(() => {
    if (route.name !== 'session' || !route.slug) {
      setSelected(null);
      setSessionEventVersion(0);
      setSessionLoading(false);
      setSessionLoadError('');
      return undefined;
    }
    let alive = true;
    const sessionId = route.slug;
    setSelected(null);
    setSessionLoading(true);
    setSessionLoadError('');
    let requestInFlight = false;
    let refreshQueued = false;
    let hasSnapshot = false;
    const load = async () => {
      if (!alive) return;
      if (requestInFlight) {
        refreshQueued = true;
        return;
      }
      requestInFlight = true;
      try {
        const detail = await apiJson(`/api/sessions/${encodeURIComponent(sessionId)}`);
        if (alive) {
          hasSnapshot = true;
          setSelected(detail);
          setSessionLoading(false);
          setSessionLoadError('');
        }
      } catch (reason) {
        if (alive) {
          if (isTransientSessionRefreshError(reason)) {
            // A timeout/abort during a busy artifact burst is not a lost
            // session. Keep the last durable snapshot visible and retry.
            if (!hasSnapshot) setSessionLoading(true);
          } else {
            setSessionLoading(false);
            setSessionLoadError(reason.message || 'Could not load this session.');
          }
        }
      } finally {
        requestInFlight = false;
        if (alive && refreshQueued) {
          refreshQueued = false;
          window.setTimeout(load, 0);
        }
      }
    };
    load();
    const poll = window.setInterval(load, 1800);
    const source = new EventSource(getApiUrl(`/api/sessions/${encodeURIComponent(sessionId)}/events`));
    const eventNames = ['created', 'started', 'stage_started', 'audio_probed', 'segment_ready', 'chunk_committed', 'provider_started', 'provider_failed', 'provider_limits', 'provider_activity', 'plan_delta', 'context_committed', 'stage1_committed', 'claims_started', 'claims_committed', 'claims_reused', 'stage2_started', 'plan_committed', 'validation_retry', 'reused', 'committed', 'image_started', 'image_partial', 'image_committed', 'image_reused', 'image_failed', 'rate_limited', 'visual_review_required', 'visual_review_passed', 'visual_review_failed', 'visual_review_skipped', 'partial', 'failed', 'completed', 'cancelled', 'cancellation_requested', 'retry_requested'];
    const receive = () => { if (!alive) return; setSessionEventVersion((value) => value + 1); load(); };
    eventNames.forEach((name) => source.addEventListener(name, receive));
    source.onerror = () => { /* polling keeps the UI useful while SSE reconnects */ };
    return () => { alive = false; window.clearInterval(poll); source.close(); };
  }, [route.name, route.slug, sessionRetryNonce]);
  useEffect(() => {
    if (route.name !== 'dashboard' || !autoRefresh) return undefined;
    const refresh = window.setInterval(() => {
      loadSessions().catch((reason) => {
        setError(reason.message || 'The local API could not refresh the workspace.');
      });
    }, 3500);
    return () => window.clearInterval(refresh);
  }, [autoRefresh, loadSessions, route.name, route.slug]);
  const submit = async ({ file, genre, transition, prompt, effort, language, providerOrder, visualReviewRequired }) => {
    setBusy(true); setError('');
    try {
      const body = new FormData();
      body.append('audio', file); body.append('genre', genre || 'education'); body.append('transition', transition); body.append('custom_prompt', prompt); body.append('reasoning_effort', effort); body.append('model', settings?.model || 'gpt-6-luna'); body.append('transcription_language', language || 'hindi'); body.append('transcription_provider_order', JSON.stringify(providerOrder || [])); body.append('visual_review_required', String(visualReviewRequired === true));
      const result = await apiJson('/api/sessions', { method: 'POST', body, timeoutMs: 0 });
      toast.success(`Session ${result.session_id} queued`);
      navigate('session', result.session_id);
    } catch (reason) { setError(reason.message || 'Could not create the session.'); } finally { setBusy(false); }
  };
  const cancel = async () => { if (!selected) return; try { await apiJson(`/api/sessions/${encodeURIComponent(selected.id)}/cancel`, { method: 'POST' }); toast.success('Cancellation requested'); } catch (reason) { setError(reason.message || 'Could not cancel the session.'); } };
  const retry = async () => { if (!selected) return; try { await apiJson(`/api/sessions/${encodeURIComponent(selected.id)}/retry`, { method: 'POST' }); toast.success('Retry requested'); } catch (reason) { setError(reason.message || 'Could not retry the session.'); } };
  const review = async (payload) => { if (!selected) return; await apiJson(`/api/sessions/${encodeURIComponent(selected.id)}/visual-review`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); toast.success(Number(payload.score) > 80 ? 'Visual review passed; compilation queued' : 'Visual review recorded; compilation remains blocked'); };
  const activePage = route.name === 'unknown' ? <UnknownPage onNavigate={navigate} /> : route.name === 'youtube' ? <YoutubePage genres={genres} settings={settings} transitions={transitions} navigate={navigate} /> : route.name === 'dashboard' ? <DashboardPage sessions={sessions} loading={loading} settings={settings} onNavigate={navigate} /> : route.name === 'individual' ? <NewProjectPage settings={settings} genres={genres} transitions={transitions} educationTransition={educationTransition} busy={busy} error={error} onSubmit={submit} /> : route.name === 'session' ? (selected ? <SessionDetail session={selected} refreshKey={sessionEventVersion} refreshError={sessionLoadError} onBack={() => navigate('dashboard')} onCancel={cancel} onRetry={retry} onReview={review} onNavigate={navigate} /> : <SessionLoadState sessionId={route.slug} loading={sessionLoading} error={sessionLoadError} onRetry={() => setSessionRetryNonce((value) => value + 1)} onBack={() => navigate('dashboard')} />) : <SettingsPage settings={settings} loading={loading} onReload={loadAll} autoRefresh={autoRefresh} onAutoRefreshChange={updateAutoRefresh} />;
  return <><AppShell route={route.name} settings={settings} navigate={navigate} onOpenCommand={() => setCommandOpen(true)}>{error && !['individual', 'session'].includes(route.name) && <div className="a2v-global-error"><ErrorNotice message={error} onRetry={loadAll} /></div>}{activePage}</AppShell><FirstRunSetup onboarding={onboarding} result={onboardingResult} checking={onboardingChecking} completing={onboardingCompleting} connecting={onboardingConnecting} login={onboardingLogin} error={onboardingError} onCheck={checkOnboardingConnection} onConnect={connectOnboardingAccount} onComplete={completeOnboarding} /><CommandPalette open={commandOpen} onOpenChange={setCommandOpen} navigate={navigate} /></>;
}

export default App;
