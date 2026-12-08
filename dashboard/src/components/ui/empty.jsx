import { cn } from '@/lib/utils';

function Empty({ className, children, ...props }) {
  return <div data-slot="empty" className={cn('ui-empty', className)} {...props}>{children}</div>;
}

function EmptyHeader({ className, ...props }) {
  return <div data-slot="empty-header" className={cn('ui-empty-header', className)} {...props} />;
}

function EmptyMedia({ className, children, ...props }) {
  return <div data-slot="empty-media" className={cn('ui-empty-media', className)} {...props}>{children}</div>;
}

function EmptyTitle({ className, ...props }) {
  return <h3 data-slot="empty-title" className={cn('ui-empty-title', className)} {...props} />;
}

function EmptyDescription({ className, ...props }) {
  return <p data-slot="empty-description" className={cn('ui-empty-description', className)} {...props} />;
}

function EmptyContent({ className, ...props }) {
  return <div data-slot="empty-content" className={cn('ui-empty-content', className)} {...props} />;
}

export { Empty, EmptyHeader, EmptyTitle, EmptyDescription, EmptyContent, EmptyMedia };


