import { cn } from '@/lib/utils';

function Table({ className, children, ...props }) {
  return <div data-slot="table-container" className={cn('ui-table-wrap', className)}><table data-slot="table" {...props}>{children}</table></div>;
}

function TableHeader({ className, ...props }) {
  return <thead data-slot="table-header" className={className} {...props} />;
}

function TableBody({ className, ...props }) {
  return <tbody data-slot="table-body" className={className} {...props} />;
}

function TableFooter({ className, ...props }) {
  return <tfoot data-slot="table-footer" className={className} {...props} />;
}

function TableRow({ className, ...props }) {
  return <tr data-slot="table-row" className={className} {...props} />;
}

function TableHead({ className, ...props }) {
  return <th data-slot="table-head" className={className} {...props} />;
}

function TableCell({ className, ...props }) {
  return <td data-slot="table-cell" className={className} {...props} />;
}

function TableCaption({ className, ...props }) {
  return <caption data-slot="table-caption" className={className} {...props} />;
}

export { Table, TableHeader, TableBody, TableFooter, TableHead, TableRow, TableCell, TableCaption };


