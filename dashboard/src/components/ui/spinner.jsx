import { cn } from '@/lib/utils';

function Spinner({ className, ...props }) {
  return <span data-slot="spinner" role="status" aria-label="Loading" className={cn('ui-spinner', className)} {...props} />;
}

export { Spinner };


