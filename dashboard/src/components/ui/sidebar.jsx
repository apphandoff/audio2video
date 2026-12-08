import * as React from 'react';
import { Slot } from 'radix-ui';
import { PanelLeftIcon } from 'lucide-react';
import { cn } from '@/lib/utils';
import { SidebarContext } from '@/components/ui/sidebar-state';
import { useIsMobile } from '@/hooks/use-mobile';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Separator } from '@/components/ui/separator';
import { Skeleton } from '@/components/ui/skeleton';

function useSidebar() {
  const context = React.useContext(SidebarContext);
  if (!context) throw new Error('useSidebar must be used within a SidebarProvider.');
  return context;
}

function SidebarProvider({ defaultOpen = true, open: openProp, onOpenChange, className, children, ...props }) {
  const isMobile = useIsMobile();
  const [open, setOpenState] = React.useState(() => {
    try {
      const stored = window.localStorage.getItem('audio2video-sidebar');
      return stored === null ? defaultOpen : stored === 'expanded';
    } catch {
      return defaultOpen;
    }
  });
  const [openMobile, setOpenMobile] = React.useState(false);
  const setOpen = React.useCallback((next) => {
    const value = typeof next === 'function' ? next(open) : next;
    if (openProp === undefined) setOpenState(value);
    onOpenChange?.(value);
  }, [onOpenChange, open, openProp]);
  const toggleSidebar = React.useCallback(() => {
    if (isMobile) setOpenMobile((value) => !value);
    else setOpen((value) => !value);
  }, [isMobile, setOpen]);

  React.useEffect(() => {
    try { window.localStorage.setItem('audio2video-sidebar', (openProp ?? open) ? 'expanded' : 'collapsed'); } catch { /* optional preference */ }
  }, [open, openProp]);
  React.useEffect(() => {
    const onKeyDown = (event) => {
      if ((event.key === 'b' || event.key === 'B') && (event.ctrlKey || event.metaKey) && !['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)) {
        event.preventDefault();
        toggleSidebar();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [toggleSidebar]);

  const actualOpen = openProp ?? open;
  const value = React.useMemo(() => ({
    open: actualOpen,
    setOpen,
    mobileOpen: openMobile,
    setMobileOpen: setOpenMobile,
    toggle: toggleSidebar,
    toggleSidebar,
    isMobile,
    state: actualOpen ? 'expanded' : 'collapsed',
  }), [actualOpen, isMobile, openMobile, setOpen, toggleSidebar]);

  return <SidebarContext.Provider value={value}><div data-slot="sidebar-wrapper" className={cn('sidebar-provider', actualOpen ? 'sidebar-expanded' : 'sidebar-collapsed', openMobile && 'sidebar-mobile-open', className)} {...props}>{children}</div></SidebarContext.Provider>;
}

function Sidebar({ className, children, ...props }) {
  return <aside data-slot="sidebar" className={cn('app-sidebar', className)} {...props}>{children}</aside>;
}

function SidebarInset({ className, children, ...props }) {
  return <div data-slot="sidebar-inset" className={cn('sidebar-inset', className)} {...props}>{children}</div>;
}

function SidebarTrigger({ className, onClick, ...props }) {
  const { toggleSidebar } = useSidebar();
  return <button type="button" data-slot="sidebar-trigger" className={cn('sidebar-trigger', className)} onClick={(event) => { onClick?.(event); toggleSidebar(); }} {...props}><PanelLeftIcon aria-hidden="true" /></button>;
}

function SidebarRail({ className, ...props }) {
  return <span aria-hidden="true" data-slot="sidebar-rail" className={cn('sidebar-rail', className)} {...props} />;
}

function SidebarHeader({ className, ...props }) {
  return <div data-slot="sidebar-header" className={cn('sidebar-header', className)} {...props} />;
}

function SidebarFooter({ className, ...props }) {
  return <div data-slot="sidebar-footer" className={cn('sidebar-footer', className)} {...props} />;
}

function SidebarSeparator({ className, ...props }) {
  return <Separator data-slot="sidebar-separator" className={cn('sidebar-divider', className)} {...props} />;
}

function SidebarContent({ className, ...props }) {
  return <div data-slot="sidebar-content" className={cn('sidebar-content', className)} {...props} />;
}

function SidebarGroup({ className, ...props }) {
  return <div data-slot="sidebar-group" className={cn('sidebar-group', className)} {...props} />;
}

function SidebarGroupLabel({ className, ...props }) {
  return <p data-slot="sidebar-group-label" className={cn('sidebar-section-label', className)} {...props} />;
}

function SidebarGroupAction({ className, asChild = false, ...props }) {
  const Comp = asChild ? Slot.Root : 'button';
  return <Comp data-slot="sidebar-group-action" className={className} {...props} />;
}

function SidebarGroupContent({ className, ...props }) {
  return <div data-slot="sidebar-group-content" className={cn('sidebar-group-content', className)} {...props} />;
}

function SidebarMenu({ className, ...props }) {
  return <nav data-slot="sidebar-menu" className={cn('sidebar-nav', className)} {...props} />;
}

function SidebarMenuItem({ className, ...props }) {
  return <div data-slot="sidebar-menu-item" className={cn('sidebar-menu-item', className)} {...props} />;
}

const SidebarMenuButton = React.forwardRef(function SidebarMenuButton({ className, asChild = false, isActive = false, children, type = 'button', ...props }, ref) {
  const Comp = asChild ? Slot.Root : 'button';
  return <Comp ref={ref} data-slot="sidebar-menu-button" data-active={isActive || undefined} type={asChild ? undefined : type} className={cn('sidebar-nav-item', isActive && 'is-active', className)} {...props}>{children}</Comp>;
});

function SidebarMenuAction({ className, asChild = false, ...props }) {
  const Comp = asChild ? Slot.Root : 'button';
  return <Comp data-slot="sidebar-menu-action" className={className} {...props} />;
}

function SidebarMenuBadge({ className, ...props }) {
  return <span data-slot="sidebar-menu-badge" className={className} {...props} />;
}

function SidebarMenuSkeleton({ className, showIcon = false, ...props }) {
  return <div data-slot="sidebar-menu-skeleton" className={cn('sidebar-menu-skeleton', className)} {...props}>{showIcon && <Skeleton className="skeleton-icon" />}<Skeleton className="skeleton-label" /></div>;
}

function SidebarMenuSub({ className, ...props }) {
  return <ul data-slot="sidebar-menu-sub" className={cn('sidebar-menu-sub', className)} {...props} />;
}

function SidebarMenuSubItem({ className, ...props }) {
  return <li data-slot="sidebar-menu-sub-item" className={className} {...props} />;
}

function SidebarMenuSubButton({ className, asChild = false, isActive = false, ...props }) {
  const Comp = asChild ? Slot.Root : 'a';
  return <Comp data-slot="sidebar-menu-sub-button" data-active={isActive || undefined} className={cn('sidebar-nav-item', isActive && 'is-active', className)} {...props} />;
}

function SidebarInput({ className, ...props }) {
  return <Input data-slot="sidebar-input" className={cn('sidebar-input', className)} {...props} />;
}

export {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupAction,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInput,
  SidebarInset,
  SidebarMenu,
  SidebarMenuAction,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSkeleton,
  SidebarMenuSub,
  SidebarMenuSubButton,
  SidebarMenuSubItem,
  SidebarProvider,
  SidebarRail,
  SidebarSeparator,
  SidebarTrigger,
  useSidebar,
};


