import { cn } from '@/lib/utils';

function Skeleton({ className, ...props }) {
  return <div data-slot="skeleton" aria-hidden="true" className={cn('ui-skeleton', className)} {...props} />;
}

export { Skeleton };


