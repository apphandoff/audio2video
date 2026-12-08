import { cn } from '@/lib/utils';

function Alert({ className, variant = 'default', ...props }) {
  return <div role="alert" data-slot="alert" data-variant={variant} className={cn('ui-alert', 'ui-alert-' + variant, className)} {...props} />;
}

function AlertTitle({ className, ...props }) {
  return <h3 data-slot="alert-title" className={cn('ui-alert-title', className)} {...props} />;
}

function AlertDescription({ className, ...props }) {
  return <p data-slot="alert-description" className={cn('ui-alert-description', className)} {...props} />;
}

export { Alert, AlertTitle, AlertDescription };


