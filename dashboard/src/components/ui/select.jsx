import * as React from 'react';
import { Select as SelectPrimitive } from 'radix-ui';
import { CheckIcon, ChevronDownIcon, ChevronUpIcon } from 'lucide-react';
import { cn } from '@/lib/utils';

function hasNativeOptions(children) {
  return React.Children.toArray(children).some((child) => child?.type === 'option');
}

function Select({ className, value, defaultValue, onValueChange, children, native, ...props }) {
  if (native ?? hasNativeOptions(children)) {
    return (
      <select
        data-slot="select"
        className={cn('ui-select', className)}
        value={value}
        defaultValue={defaultValue}
        onChange={(event) => onValueChange?.(event.target.value, event)}
        {...props}
      >
        {children}
      </select>
    );
  }
  return <SelectPrimitive.Root value={value} defaultValue={defaultValue} onValueChange={onValueChange} {...props}>{children}</SelectPrimitive.Root>;
}

function SelectGroup({ className, ...props }) {
  return <SelectPrimitive.Group data-slot="select-group" className={cn('ui-select-group', className)} {...props} />;
}

function SelectValue({ ...props }) {
  return <SelectPrimitive.Value data-slot="select-value" {...props} />;
}

function SelectTrigger({ className, children, ...props }) {
  return <SelectPrimitive.Trigger data-slot="select-trigger" className={cn('ui-select-trigger', className)} {...props}>{children}<SelectPrimitive.Icon asChild><ChevronDownIcon /></SelectPrimitive.Icon></SelectPrimitive.Trigger>;
}

function SelectContent({ className, children, ...props }) {
  return (
    <SelectPrimitive.Portal>
      <SelectPrimitive.Content data-slot="select-content" className={cn('ui-select-content', className)} {...props}>
        <SelectPrimitive.ScrollUpButton className="ui-select-scroll-button"><ChevronUpIcon /></SelectPrimitive.ScrollUpButton>
        <SelectPrimitive.Viewport>{children}</SelectPrimitive.Viewport>
        <SelectPrimitive.ScrollDownButton className="ui-select-scroll-button"><ChevronDownIcon /></SelectPrimitive.ScrollDownButton>
      </SelectPrimitive.Content>
    </SelectPrimitive.Portal>
  );
}

function SelectLabel({ className, ...props }) {
  return <SelectPrimitive.Label data-slot="select-label" className={cn('ui-select-label', className)} {...props} />;
}

function SelectItem({ className, children, ...props }) {
  return (
    <SelectPrimitive.Item data-slot="select-item" className={cn('ui-select-item', className)} {...props}>
      <span className="ui-select-item-indicator"><SelectPrimitive.ItemIndicator><CheckIcon /></SelectPrimitive.ItemIndicator></span>
      <SelectPrimitive.ItemText>{children}</SelectPrimitive.ItemText>
    </SelectPrimitive.Item>
  );
}

function SelectSeparator({ className, ...props }) {
  return <SelectPrimitive.Separator data-slot="select-separator" className={cn('ui-select-separator', className)} {...props} />;
}

function SelectScrollUpButton({ className, ...props }) {
  return <SelectPrimitive.ScrollUpButton data-slot="select-scroll-up-button" className={cn('ui-select-scroll-button', className)} {...props}><ChevronUpIcon /></SelectPrimitive.ScrollUpButton>;
}

function SelectScrollDownButton({ className, ...props }) {
  return <SelectPrimitive.ScrollDownButton data-slot="select-scroll-down-button" className={cn('ui-select-scroll-button', className)} {...props}><ChevronDownIcon /></SelectPrimitive.ScrollDownButton>;
}

export {
  Select,
  SelectGroup,
  SelectValue,
  SelectTrigger,
  SelectContent,
  SelectLabel,
  SelectItem,
  SelectSeparator,
  SelectScrollUpButton,
  SelectScrollDownButton,
};


