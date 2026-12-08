import { Slot } from 'radix-ui';
import { cn } from '@/lib/utils';

const badgeVariants = {
  default: 'ui-badge-default',
  secondary: 'ui-badge-secondary',
  destructive: 'ui-badge-destructive',
  outline: 'ui-badge-outline',
  ghost: 'ui-badge-ghost',
  link: 'ui-badge-link',
};

function Badge({ className, variant = 'default', asChild = false, ...props }) {
  const Comp = asChild ? Slot.Root : 'span';
  return <Comp data-slot="badge" data-variant={variant} className={cn('ui-badge', badgeVariants[variant] || badgeVariants.default, className)} {...props} />;
}

export { Badge, badgeVariants };


