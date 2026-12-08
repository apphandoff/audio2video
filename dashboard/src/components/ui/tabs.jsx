import * as React from 'react';
import { Tabs as TabsPrimitive } from 'radix-ui';
import { cn } from '@/lib/utils';

function Tabs({ className, orientation = 'horizontal', ...props }) {
  return <TabsPrimitive.Root data-slot="tabs" orientation={orientation} className={cn('ui-tabs', className)} {...props} />;
}

function TabsList({ className, variant = 'default', ...props }) {
  return <TabsPrimitive.List data-slot="tabs-list" data-variant={variant} className={cn('ui-tabs-list', className)} {...props} />;
}

function TabsTrigger({ className, ...props }) {
  return <TabsPrimitive.Trigger data-slot="tabs-trigger" className={cn('ui-tabs-trigger', className)} {...props} />;
}

function TabsContent({ className, ...props }) {
  return <TabsPrimitive.Content data-slot="tabs-content" className={cn('ui-tabs-content', className)} {...props} />;
}

export { Tabs, TabsList, TabsTrigger, TabsContent };


