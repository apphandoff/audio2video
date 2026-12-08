import { Switch as SwitchPrimitive } from 'radix-ui';
import { cn } from '@/lib/utils';

function Switch({ className, size = 'default', ...props }) {
  return (
    <SwitchPrimitive.Root data-slot="switch" data-size={size} className={cn('ui-switch', className)} {...props}>
      <SwitchPrimitive.Thumb data-slot="switch-thumb" className="ui-switch-thumb" />
    </SwitchPrimitive.Root>
  );
}

export { Switch };


