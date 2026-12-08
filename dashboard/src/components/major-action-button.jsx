import { ArrowUpRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

export function MajorActionButton({ children, className, ...props }) {
  return (
    <Button className={cn('major-action group', className)} {...props}>
      <span className="major-action-label">{children}</span>
      <span className="major-action-icon">
        <ArrowUpRight aria-hidden="true" />
      </span>
    </Button>
  );
}
