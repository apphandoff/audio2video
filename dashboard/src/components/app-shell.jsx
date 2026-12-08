import { AppSidebar } from './ui/app-sidebar';
import { TopBar } from './ui/top-bar';
import { SidebarInset, SidebarProvider } from './ui/sidebar';

export function AppShell({ route, settings, navigate, onOpenCommand, children }) {
  return (
    <SidebarProvider defaultOpen>
      <AppSidebar route={route} navigate={navigate} />
      <SidebarInset>
        <TopBar route={route} settings={settings} navigate={navigate} onOpenCommand={onOpenCommand} />
        <main id="main-content" className="app-main">{children}</main>
      </SidebarInset>
    </SidebarProvider>
  );
}
