import { createElement } from 'react';
import { NAV_ITEMS } from '../navigation';
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarSeparator,
  SidebarRail,
  useSidebar,
} from '@/components/ui/sidebar';

function AppSidebar({ route, navigate }) {
  const context = useSidebar();
  return (
    <Sidebar aria-label="Audio2Video navigation" collapsible="icon" variant="inset">
      <div className="sidebar-inner">
        <SidebarHeader><a href="/dashboard" className="brand-link" onClick={(event) => { event.preventDefault(); navigate('dashboard'); context?.setMobileOpen(false); }}>
          <span className="brand-mark" aria-hidden="true">a2v</span>
          <span className="brand-copy">
            <span className="brand-name">Audio2Video</span>
            <span className="brand-caption">Local story studio</span>
          </span>
        </a></SidebarHeader>

        <SidebarSeparator />
        <SidebarGroupLabel>Workspace</SidebarGroupLabel>
        <SidebarContent>
          <SidebarGroup>
            <SidebarGroupContent>
              <SidebarMenu>
                {NAV_ITEMS.map(({ id, label, icon }) => (
                  <SidebarMenuItem key={id}>
                    <SidebarMenuButton asChild isActive={route === id}>
                      <a href={`/${id}`} aria-current={route === id ? 'page' : undefined} onClick={(event) => { event.preventDefault(); navigate(id); context?.setMobileOpen(false); }}>
                        {createElement(icon, { 'aria-hidden': true })}
                        <span className="sidebar-nav-label">{label}</span>
                      </a>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                ))}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        </SidebarContent>

        <div className="sidebar-spacer" />
      </div>
      <SidebarRail />
    </Sidebar>
  );
}

export { AppSidebar };


