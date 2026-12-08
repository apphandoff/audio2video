import { cn } from '@/lib/utils';

function Label({ className, ...props }) {
  return <label data-slot="label" className={cn('ui-label', className)} {...props} />;
}

export { Label };


