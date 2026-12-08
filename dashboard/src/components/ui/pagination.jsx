import * as React from 'react';
import { ChevronLeft, ChevronRight, MoreHorizontal } from 'lucide-react';
import { cn } from '@/lib/utils';
import { buttonVariants } from './button';

const paginationSizes = {
  default: 'ui-button-default-size',
  xs: 'ui-button-sm',
  sm: 'ui-button-sm',
  lg: 'ui-button-lg',
  icon: 'ui-button-icon',
  'icon-xs': 'ui-button-icon',
  'icon-sm': 'ui-button-icon',
  'icon-lg': 'ui-button-icon',
};

const Pagination = ({ className, ...props }) => (
  <nav
    data-slot="pagination"
    role="navigation"
    aria-label="pagination"
    className={cn('ui-pagination', className)}
    {...props}
  />
);

const PaginationContent = React.forwardRef(function PaginationContent({ className, ...props }, ref) {
  return <ul ref={ref} data-slot="pagination-content" className={cn('ui-pagination-content', className)} {...props} />;
});

const PaginationItem = React.forwardRef(function PaginationItem({ className, ...props }, ref) {
  return <li ref={ref} data-slot="pagination-item" className={cn('ui-pagination-item', className)} {...props} />;
});

const PaginationLink = React.forwardRef(function PaginationLink({ className, isActive, size = 'icon', ...props }, ref) {
  return (
    <a
      ref={ref}
      data-slot="pagination-link"
      aria-current={isActive ? 'page' : undefined}
      className={cn(
        'ui-pagination-link',
        buttonVariants[isActive ? 'outline' : 'ghost'],
        paginationSizes[size] || paginationSizes.default,
        className,
      )}
      {...props}
    />
  );
});

const PaginationPrevious = React.forwardRef(function PaginationPrevious({ className, ...props }, ref) {
  return (
    <PaginationLink ref={ref} aria-label="Go to previous page" size="default" className={cn('ui-pagination-previous', className)} {...props}>
      <ChevronLeft aria-hidden="true" />
      <span>Previous</span>
    </PaginationLink>
  );
});

const PaginationNext = React.forwardRef(function PaginationNext({ className, ...props }, ref) {
  return (
    <PaginationLink ref={ref} aria-label="Go to next page" size="default" className={cn('ui-pagination-next', className)} {...props}>
      <span>Next</span>
      <ChevronRight aria-hidden="true" />
    </PaginationLink>
  );
});

const PaginationEllipsis = ({ className, ...props }) => (
  <span data-slot="pagination-ellipsis" aria-hidden="true" className={cn('ui-pagination-ellipsis', className)} {...props}>
    <MoreHorizontal aria-hidden="true" />
    <span className="visually-hidden">More pages</span>
  </span>
);

export {
  Pagination,
  PaginationContent,
  PaginationItem,
  PaginationLink,
  PaginationPrevious,
  PaginationNext,
  PaginationEllipsis,
};
