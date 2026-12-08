import { Slot } from 'radix-ui';
import { cn } from '@/lib/utils';
import { Separator } from '@/components/ui/separator';

function ItemGroup({ className, ...props }) {
  return <div role="list" data-slot="item-group" className={cn('ui-item-group', className)} {...props} />;
}

function ItemSeparator({ className, ...props }) {
  return <Separator data-slot="item-separator" orientation="horizontal" className={cn('ui-item-separator', className)} {...props} />;
}

function Item({ className, variant = 'default', size = 'default', asChild = false, ...props }) {
  const Comp = asChild ? Slot.Root : 'div';
  return <Comp data-slot="item" data-variant={variant} data-size={size} className={cn('ui-item', `ui-item-${variant}`, `ui-item-${size}`, className)} {...props} />;
}

function ItemMedia({ className, variant = 'default', ...props }) {
  return <div data-slot="item-media" data-variant={variant} className={cn('ui-item-media', `ui-item-media-${variant}`, className)} {...props} />;
}

function ItemContent({ className, ...props }) {
  return <div data-slot="item-content" className={cn('ui-item-content', className)} {...props} />;
}

function ItemTitle({ className, ...props }) {
  return <div data-slot="item-title" className={cn('ui-item-title', className)} {...props} />;
}

function ItemDescription({ className, ...props }) {
  return <p data-slot="item-description" className={cn('ui-item-description', className)} {...props} />;
}

function ItemActions({ className, ...props }) {
  return <div data-slot="item-actions" className={cn('ui-item-actions', className)} {...props} />;
}

function ItemHeader({ className, ...props }) {
  return <div data-slot="item-header" className={cn('ui-item-header', className)} {...props} />;
}

function ItemFooter({ className, ...props }) {
  return <div data-slot="item-footer" className={cn('ui-item-footer', className)} {...props} />;
}

export { Item, ItemMedia, ItemContent, ItemActions, ItemGroup, ItemSeparator, ItemTitle, ItemDescription, ItemHeader, ItemFooter };
