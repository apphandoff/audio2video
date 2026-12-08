import { Separator as SeparatorPrimitive } from 'radix-ui';
import { cn } from '@/lib/utils';

function Separator({ orientation = 'horizontal', decorative = true, className, ...props }) {
  return <SeparatorPrimitive.Root data-slot="separator" decorative={decorative} orientation={orientation} className={cn('ui-separator', 'ui-separator-' + orientation, className)} {...props} />;
}

export { Separator };
