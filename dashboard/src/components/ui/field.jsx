import { useMemo } from 'react';
import { cn } from '@/lib/utils';
import { Label } from '@/components/ui/label';
import { Separator } from '@/components/ui/separator';

function FieldSet({ className, ...props }) {
  return <fieldset data-slot="field-set" className={cn('ui-field-set', className)} {...props} />;
}

function FieldLegend({ className, variant = 'legend', ...props }) {
  return <legend data-slot="field-legend" data-variant={variant} className={cn('ui-field-legend', className)} {...props} />;
}

function FieldGroup({ className, ...props }) {
  return <div data-slot="field-group" className={cn('ui-field-group', className)} {...props} />;
}

function Field({ className, orientation = 'vertical', label, htmlFor, help, children, ...props }) {
  return (
    <div role="group" data-slot="field" data-orientation={orientation} className={cn('field', orientation === 'horizontal' && 'field-horizontal', className)} {...props}>
      {label && <Label data-slot="field-label" htmlFor={htmlFor}>{label}</Label>}
      {children}
      {help && <p data-slot="field-description" id={htmlFor ? htmlFor + '-help' : undefined} className="field-help">{help}</p>}
    </div>
  );
}

function FieldContent({ className, ...props }) {
  return <div data-slot="field-content" className={cn('ui-field-content', className)} {...props} />;
}

function FieldLabel({ className, ...props }) {
  return <Label data-slot="field-label" className={cn('ui-field-label', className)} {...props} />;
}

function FieldTitle({ className, ...props }) {
  return <div data-slot="field-title" className={cn('ui-field-title', className)} {...props} />;
}

function FieldDescription({ className, ...props }) {
  return <p data-slot="field-description" className={cn('field-help', className)} {...props} />;
}

function FieldSeparator({ children, className, ...props }) {
  return <div data-slot="field-separator" className={cn('ui-field-separator', className)} {...props}><Separator />{children && <span>{children}</span>}</div>;
}

function FieldError({ className, children, errors, ...props }) {
  const content = useMemo(() => {
    if (children) return children;
    if (!errors?.length) return null;
    const uniqueErrors = [...new Map(errors.map((error) => [error?.message, error])).values()];
    return uniqueErrors.length === 1 ? uniqueErrors[0]?.message : <ul>{uniqueErrors.map((error, index) => error?.message && <li key={index}>{error.message}</li>)}</ul>;
  }, [children, errors]);
  if (!content) return null;
  return <div role="alert" data-slot="field-error" className={cn('ui-field-error', className)} {...props}>{content}</div>;
}

export { Field, FieldLabel, FieldDescription, FieldError, FieldGroup, FieldLegend, FieldSeparator, FieldSet, FieldContent, FieldTitle };


