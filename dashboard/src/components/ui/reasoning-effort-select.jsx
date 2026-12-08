import { BrainCircuit } from 'lucide-react';
import { Field, FieldDescription, FieldLabel } from '@/components/ui/field';
import { Select } from '@/components/ui/select';

const options = [
  ['none', 'None', 'Fastest'],
  ['low', 'Low', 'Quick'],
  ['medium', 'Medium', 'Balanced'],
  ['high', 'High', 'Careful'],
  ['xhigh', 'Extra high', 'Deep'],
  ['max', 'Max', 'Highest'],
];

function ReasoningEffortSelect({ value = 'low', onChange, disabled = false, id = 'reasoning-effort', availableEfforts }) {
  const allowed = availableEfforts?.length ? options.filter(([option]) => availableEfforts.includes(option)) : options;
  return (
    <Field>
      <FieldLabel htmlFor={id}><BrainCircuit data-icon="inline-start" />Reasoning effort</FieldLabel>
      <Select id={id} native value={value} onValueChange={onChange} disabled={disabled}>
        {allowed.map(([option, label, hint]) => <option key={option} value={option}>{label} · {hint}</option>)}
      </Select>
      <FieldDescription>Uses the ChatGPT subscription model. Choose before this run starts.</FieldDescription>
    </Field>
  );
}

export { ReasoningEffortSelect };


