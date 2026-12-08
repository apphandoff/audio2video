import * as React from 'react';
import { cn } from '@/lib/utils';

const Checkbox = React.forwardRef(function Checkbox({ className, ...props }, ref) {
  return <input ref={ref} type="checkbox" data-slot="checkbox" className={cn('ui-checkbox', className)} {...props} />;
});

export { Checkbox };


