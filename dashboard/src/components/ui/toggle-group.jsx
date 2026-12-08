import * as React from 'react';
import { ToggleGroup as ToggleGroupPrimitive } from 'radix-ui';
import { cn } from '@/lib/utils';

function ToggleGroup({ type = 'single', className, ...props }) {
  return <ToggleGroupPrimitive.Root data-slot="toggle-group" type={type} className={cn('ui-toggle-group', className)} {...props} />;
}

function ToggleGroupItem({ className, ...props }) {
  return <ToggleGroupPrimitive.Item data-slot="toggle-group-item" className={cn('ui-toggle-item', className)} {...props} />;
}

export { ToggleGroup, ToggleGroupItem };


