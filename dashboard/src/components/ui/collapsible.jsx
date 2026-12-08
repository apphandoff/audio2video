import * as CollapsiblePrimitive from '@radix-ui/react-collapsible';
import { cn } from '@/lib/utils';

function Collapsible({ className, ...props }) {
  return <CollapsiblePrimitive.Root data-slot="collapsible" className={cn('ui-collapsible', className)} {...props} />;
}

function CollapsibleTrigger({ className, ...props }) {
  return <CollapsiblePrimitive.CollapsibleTrigger data-slot="collapsible-trigger" className={cn('ui-collapsible-trigger', className)} {...props} />;
}

function CollapsibleContent({ className, ...props }) {
  return <CollapsiblePrimitive.CollapsibleContent data-slot="collapsible-content" className={cn('ui-collapsible-content', className)} {...props} />;
}

export { Collapsible, CollapsibleTrigger, CollapsibleContent };
