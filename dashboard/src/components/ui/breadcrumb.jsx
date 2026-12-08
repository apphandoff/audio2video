import { Slot } from 'radix-ui';
import { ChevronRightIcon, MoreHorizontalIcon } from 'lucide-react';
import { cn } from '@/lib/utils';

function Breadcrumb({ className, ...props }) {
  return <nav aria-label="breadcrumb" data-slot="breadcrumb" className={cn('breadcrumb', className)} {...props} />;
}

function BreadcrumbList({ className, ...props }) {
  return <ol data-slot="breadcrumb-list" className={cn('breadcrumb-list', className)} {...props} />;
}

function BreadcrumbItem({ className, ...props }) {
  return <li data-slot="breadcrumb-item" className={cn('breadcrumb-item', className)} {...props} />;
}

function BreadcrumbLink({ asChild, className, ...props }) {
  const Comp = asChild ? Slot.Root : 'a';
  return <Comp data-slot="breadcrumb-link" className={cn('breadcrumb-link', className)} {...props} />;
}

function BreadcrumbPage({ className, ...props }) {
  return <span data-slot="breadcrumb-page" role="link" aria-disabled="true" aria-current="page" className={cn('breadcrumb-current', className)} {...props} />;
}

function BreadcrumbSeparator({ children, className, ...props }) {
  return <li data-slot="breadcrumb-separator" role="presentation" aria-hidden="true" className={cn('breadcrumb-separator', className)} {...props}>{children ?? <ChevronRightIcon />}</li>;
}

function BreadcrumbEllipsis({ className, ...props }) {
  return <span data-slot="breadcrumb-ellipsis" role="presentation" aria-hidden="true" className={cn('breadcrumb-ellipsis', className)} {...props}><MoreHorizontalIcon /><span className="visually-hidden">More</span></span>;
}

export { Breadcrumb, BreadcrumbList, BreadcrumbItem, BreadcrumbLink, BreadcrumbPage, BreadcrumbSeparator, BreadcrumbEllipsis };


