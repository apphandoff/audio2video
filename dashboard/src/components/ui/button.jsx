import * as React from "react"
import { Slot } from "radix-ui"

import { cn } from "@/lib/utils"

const buttonVariants = {
  default: 'ui-button-default',
  outline: 'ui-button-outline',
  secondary: 'ui-button-secondary',
  ghost: 'ui-button-ghost',
  destructive: 'ui-button-destructive',
  link: 'ui-button-link',
};

const buttonSizes = {
  default: 'ui-button-default-size',
  xs: 'ui-button-sm',
  sm: 'ui-button-sm',
  lg: 'ui-button-lg',
  icon: 'ui-button-icon',
  'icon-xs': 'ui-button-icon',
  'icon-sm': 'ui-button-icon',
  'icon-lg': 'ui-button-icon',
};

const Button = React.forwardRef(function Button({
  className,
  variant = "default",
  size = "default",
  asChild = false,
  type = "button",
  ...props
}, ref) {
  const Comp = asChild ? Slot.Root : "button"

  return (
    <Comp
      ref={ref}
      data-slot="button"
      data-variant={variant}
      data-size={size}
      type={asChild ? undefined : type}
      className={cn('ui-button', buttonVariants[variant] || buttonVariants.default, buttonSizes[size] || buttonSizes.default, className)}
      {...props} />
  );
});

Button.displayName = 'Button';

export { Button, buttonVariants }


