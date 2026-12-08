import { AlertCircle, Check, Loader2 } from 'lucide-react';
import { Badge, Progress } from './ui';
import { cn } from '@/lib/utils';

const PROJECT_STEPS = [
  ['source', 'Source', 'Choose one local recording.'],
  ['transcribe', 'Transcribe', 'Groq commits each audio chunk.'],
  ['analyze', 'Analyze', 'Luna completes the plan and every image frame.'],
  ['render', 'Render', 'Completed frames and source audio are compiled.'],
];

const STATE_INDEX = {
  setup: 0,
  queued: 0,
  inspecting: 0,
  transcribing: 1,
  planning: 2,
  generating_images: 2,
  reviewing_images: 2,
  compiling: 3,
  completed: 3,
};

function stageIndex(state, failureStage) {
  if (['failed', 'partial', 'cancelled'].includes(state)) {
    if (Object.prototype.hasOwnProperty.call(STATE_INDEX, failureStage)) return STATE_INDEX[failureStage];
    return state === 'partial' ? 2 : 0;
  }
  if (state === 'cancelling' && Object.prototype.hasOwnProperty.call(STATE_INDEX, failureStage)) return STATE_INDEX[failureStage];
  return Object.prototype.hasOwnProperty.call(STATE_INDEX, state) ? STATE_INDEX[state] : 0;
}

function stageLabel(state, failureStage) {
  if (state === 'setup') return 'Ready for a source';
  if (state === 'completed') return 'All four stages complete';
  if (state === 'partial') return 'Analyze stopped with incomplete image frames';
  if (state === 'reviewing_images') return 'Stage 3 visual review is required before Render';
  if (state === 'failed') return `${failureStage === 'compiling' ? 'Render' : failureStage === 'planning' || failureStage === 'generating_images' ? 'Analyze' : failureStage === 'transcribing' ? 'Transcribe' : 'Source'} needs attention`;
  if (state === 'cancelled') return 'Run cancelled';
  return 'Live pipeline state';
}

export function ProjectTimeline({ state = 'setup', failureStage, showNotes = false, className, steps = PROJECT_STEPS, ariaLabel = 'Project workflow' }) {
  const currentIndex = stageIndex(state, failureStage);
  const complete = state === 'completed';
  const terminalIssue = ['partial', 'failed', 'cancelled'].includes(state);
  const progress = complete ? 100 : Math.round((currentIndex / (steps.length - 1)) * 100);

  return (
    <section className={cn('pipeline-rail project-timeline', showNotes && 'project-timeline-detailed', className)} aria-label={ariaLabel}>
      <ol className="pipeline-list">
        {steps.map(([key, label, note], index) => {
          const isComplete = complete || index < currentIndex;
          const isCurrent = !complete && index === currentIndex;
          const isIssue = isCurrent && terminalIssue;
          const nodeLabel = isComplete ? `${label}, complete` : isCurrent ? `${label}, current` : `${label}, upcoming`;
          return (
            <li className={cn('pipeline-item', isComplete && 'is-complete', isCurrent && 'is-active', isIssue && 'is-issue')} key={key} aria-current={isCurrent ? 'step' : undefined}>
              {index > 0 && <span className={cn('pipeline-line', (complete || index <= currentIndex) && 'is-filled')} aria-hidden="true" />}
              <Badge variant="outline" className="pipeline-node" aria-label={nodeLabel} title={nodeLabel}>
                {isComplete ? <Check aria-hidden="true" /> : isIssue ? <AlertCircle aria-hidden="true" /> : isCurrent && state !== 'setup' ? <Loader2 className="a2v-spin" aria-hidden="true" /> : index + 1}
              </Badge>
              <span className="pipeline-label">{label}</span>
              {showNotes && <small className="pipeline-note">{note}</small>}
            </li>
          );
        })}
      </ol>
      {showNotes && (
        <div className="project-timeline-progress">
          <div className="project-timeline-progress-meta"><span>{stageLabel(state, failureStage)}</span><strong>{progress}%</strong></div>
          <Progress value={progress} aria-label={`Project workflow ${progress}% complete`} />
        </div>
      )}
    </section>
  );
}

export { PROJECT_STEPS };


