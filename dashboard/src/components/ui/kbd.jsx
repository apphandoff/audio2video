import { cn } from '@/lib/utils';

function Kbd({ className, ...props }) {
  return <kbd data-slot="kbd" className={cn('ui-kbd', className)} {...props} />;
}

function KbdGroup({ className, ...props }) {
  return <span data-slot="kbd-group" className={cn('ui-kbd-group', className)} {...props} />;
}

export { Kbd, KbdGroup };
