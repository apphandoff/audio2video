import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { createAvatar } from '@dicebear/core';
import * as notionistsNeutral from '@dicebear/notionists-neutral';
import { Minus, Plus } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar';
import { Button } from '@/components/ui/button';
import { ButtonGroup } from '@/components/ui/button-group';
import { FieldDescription, FieldLegend, FieldSet } from '@/components/ui/field';
import { cn } from '@/lib/utils';

const MotionDiv = motion.div;
const MotionOutput = motion.output;

const AVATAR_OVERLAP = 12;

const dicebearUrl = (seed) => createAvatar(notionistsNeutral, {
  seed: [`audio2video-${seed}`],
  backgroundColor: ['f4f4f5', 'e4e4e7', 'd4d4d8', 'a1a1aa'],
}).toDataUri();

export const WORKER_PROFILES = [
  ['Ada', 'Hook specialist'],
  ['Milo', 'Meme translator'],
  ['Sora', 'Pain-point hunter'],
  ['Niko', 'Punchline editor'],
  ['Iris', 'Clarity critic'],
  ['Theo', 'Pattern breaker'],
  ['Zara', 'Voice matcher'],
  ['Remy', 'Brevity hawk'],
  ['Juno', 'Context linker'],
  ['Ari', 'Scroll stopper'],
  ['Nova', 'Final polisher'],
  ['Kit', 'Wildcard writer'],
].map(([name, role], index) => ({
  id: `worker-${index + 1}`,
  name,
  role,
  avatarUrl: dicebearUrl(name),
}));

export function workerProfile(instanceId) {
  const index = Math.max(0, Number(instanceId || 1) - 1) % WORKER_PROFILES.length;
  return WORKER_PROFILES[index];
}

function clampCount(value, max) {
  return Math.max(1, Math.min(Number(value) || 1, max));
}

/**
 * Reusable animated team-size control. The caller supplies real members and
 * the backend's concurrency limit remains the source of truth.
 */
export function TeamSelector({
  members = WORKER_PROFILES,
  value,
  defaultValue = 1,
  onChange,
  label = 'AI workers',
  description = 'Each worker handles one local pipeline at a time.',
  className = '',
  disabled = false,
}) {
  const maxTeamSize = Math.max(1, members.length);
  const controlled = value !== undefined;
  const [internalCount, setInternalCount] = useState(() => clampCount(defaultValue, maxTeamSize));
  const [isVibrating, setIsVibrating] = useState(false);
  const directionRef = useRef(1);
  const vibrationTimerRef = useRef(null);
  const prefersReducedMotion = useReducedMotion();
  const peopleCount = clampCount(controlled ? value : internalCount, maxTeamSize);

  useEffect(() => () => window.clearTimeout(vibrationTimerRef.current), []);

  useEffect(() => {
    if (!controlled) setInternalCount((current) => clampCount(current, maxTeamSize));
  }, [controlled, maxTeamSize]);

  const triggerVibration = () => {
    if (prefersReducedMotion || disabled) return;
    window.clearTimeout(vibrationTimerRef.current);
    setIsVibrating(true);
    vibrationTimerRef.current = window.setTimeout(() => setIsVibrating(false), 280);
  };

  const updateCount = (next) => {
    const bounded = clampCount(next, maxTeamSize);
    if (!controlled) setInternalCount(bounded);
    onChange?.(bounded);
  };

  const handleChange = (delta) => {
    const next = peopleCount + delta;
    if (disabled || next < 1 || next > maxTeamSize) {
      triggerVibration();
      return;
    }
    directionRef.current = delta > 0 ? 1 : -1;
    updateCount(next);
  };

  const counterDistance = prefersReducedMotion ? 0 : 10;

  return (
    <FieldSet className={cn('worker-selector', className)} disabled={disabled}>
      <div className="worker-selector-heading">
        <div>
          <FieldLegend>{label}</FieldLegend>
          <FieldDescription>{description}</FieldDescription>
        </div>
        <span className="worker-selector-limit">max {maxTeamSize}</span>
      </div>

      <div className="worker-avatar-row" aria-label={`${peopleCount} active AI workers`}>
        {members.map((member, index) => (
          <MotionDiv
            key={member.id}
            className="worker-avatar-slot"
            animate={index < peopleCount ? 'visible' : 'hidden'}
            initial={false}
            style={{
              marginLeft: index === 0 ? 0 : -AVATAR_OVERLAP,
              zIndex: members.length - index,
            }}
            variants={{
              visible: {
                opacity: 1,
                scale: 1,
                transition: { type: 'spring', stiffness: 260, damping: 22, mass: 0.6 },
              },
              // Keep inactive capacity faintly visible so the limit is legible.
              hidden: {
                opacity: 0.22,
                scale: 0.84,
                transition: { duration: 0.18, ease: 'easeOut' },
              },
            }}
            title={`${member.name} · ${member.role}`}
          >
            <Avatar className={cn('worker-avatar', index < peopleCount ? 'is-active' : 'is-inactive')}>
              <AvatarImage src={member.avatarUrl} alt={member.name} />
              <AvatarFallback>{member.name.slice(0, 2).toUpperCase()}</AvatarFallback>
            </Avatar>
          </MotionDiv>
        ))}
      </div>

      <motion.div
        animate={isVibrating ? { x: [-3, 3, -2, 2, 0] } : { x: 0 }}
        className={cn('worker-stepper', isVibrating && 'is-boundary-hit')}
        transition={{ duration: 0.28, ease: 'easeOut' }}
      >
        <ButtonGroup>
          <Button
          type="button"
          variant="outline"
          size="icon"
          className={cn('worker-stepper-button', peopleCount <= 1 && 'is-limit')}
          aria-label="Decrease AI workers"
          aria-disabled={peopleCount <= 1}
          disabled={disabled || peopleCount <= 1}
          onClick={() => handleChange(-1)}
        >
          <Minus aria-hidden="true" />
          </Button>

        <div className="worker-count-output">
          <div className="worker-count-window">
            <AnimatePresence initial={false} mode="popLayout">
              <MotionOutput
                key={peopleCount}
                aria-live="polite"
                className="worker-count-value"
                initial={{ opacity: 0, y: directionRef.current * counterDistance }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: directionRef.current * -counterDistance }}
                transition={{ duration: prefersReducedMotion ? 0 : 0.2, ease: 'easeOut' }}
              >
                {peopleCount}
              </MotionOutput>
            </AnimatePresence>
          </div>
          <span>{peopleCount === 1 ? 'worker' : 'workers'}</span>
        </div>

          <Button
          type="button"
          variant="outline"
          size="icon"
          className={cn('worker-stepper-button', peopleCount >= maxTeamSize && 'is-limit')}
          aria-label="Increase AI workers"
          aria-disabled={peopleCount >= maxTeamSize}
          disabled={disabled || peopleCount >= maxTeamSize}
          onClick={() => handleChange(1)}
        >
          <Plus aria-hidden="true" />
          </Button>
        </ButtonGroup>
      </motion.div>
    </FieldSet>
  );
}

export function WorkerSelector({ value = 1, max = 6, onChange, disabled = false, className, label, description }) {
  const members = WORKER_PROFILES.slice(0, Math.max(1, Number(max) || 1));
  return (
    <TeamSelector
      members={members}
      value={value}
      onChange={onChange}
      disabled={disabled}
      className={className}
      label={label}
      description={description}
    />
  );
}


