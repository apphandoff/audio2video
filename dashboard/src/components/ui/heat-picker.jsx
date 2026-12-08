import { Slider } from '@/components/ui/slider';
import { cn } from '@/lib/utils';
import { normalizeHeat } from '@/lib/heat-config';

export function HeatPicker({ value = 5, onChange, disabled = false, className }) {
  const selected = normalizeHeat(value);
  return (
    <div className={cn('heat-picker', className)}>
      <div className="heat-picker-heading"><span>Intensity</span><strong>{selected}/10</strong></div>
      <Slider
        min={1}
        max={10}
        step={1}
        value={[selected]}
        disabled={disabled}
        onValueChange={(next) => {
          if (next[0] !== undefined) onChange?.(normalizeHeat(next[0]));
        }}
        aria-label="Moment intensity"
      />
      <div className="heat-picker-scale" aria-hidden="true"><span>1 restrained</span><span>10 bold</span></div>
    </div>
  );
}
