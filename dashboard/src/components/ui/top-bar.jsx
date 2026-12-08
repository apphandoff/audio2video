import { useEffect, useState } from 'react';
import { Command as CommandIcon, HelpCircle, Moon, Search, Sun, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from '@/components/ui/accordion';
import { Avatar, AvatarBadge, AvatarFallback } from '@/components/ui/avatar';
import { Breadcrumb, BreadcrumbItem, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator } from '@/components/ui/breadcrumb';
import { DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { Kbd } from '@/components/ui/kbd';
import { Sheet, SheetClose, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Separator } from '@/components/ui/separator';
import { SidebarTrigger } from '@/components/ui/sidebar';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';

const labels = {
  dashboard: 'Dashboard',
  individual: 'Individual',
  youtube: 'YouTube channels',
  session: 'Session detail',
  settings: 'Settings',
};

const THEME_STORAGE_KEY = 'audio2video-theme-v2';

function IconTooltip({ label, children }) {
  return <TooltipProvider><Tooltip><TooltipTrigger asChild>{children}</TooltipTrigger><TooltipContent side="bottom">{label}</TooltipContent></Tooltip></TooltipProvider>;
}

function ThemeControls() {
  const [theme, setTheme] = useState(() => {
    try {
      // The v2 key intentionally ignores the stale light-mode preference that
      // caused existing workspaces to boot into the old white shell.
      const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (saved === 'light' || saved === 'dark') return saved;
    } catch { /* optional preference */ }
    return 'dark';
  });

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    document.documentElement.style.colorScheme = theme;
    try { window.localStorage.setItem(THEME_STORAGE_KEY, theme); } catch { /* optional preference */ }
  }, [theme]);

  const label = theme === 'dark' ? 'Use light theme' : 'Use dark theme';
  return <IconTooltip label={label}><Button variant="ghost" size="icon" aria-label={label} onClick={() => setTheme((value) => value === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? <Sun aria-hidden="true" /> : <Moon aria-hidden="true" />}</Button></IconTooltip>;
}

function HelpSheet() {
  const [open, setOpen] = useState(false);
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <IconTooltip label="Open help"><Button variant="ghost" size="icon" aria-label="Open help" onClick={() => setOpen(true)}><HelpCircle aria-hidden="true" /></Button></IconTooltip>
      <SheetContent side="right" labelledBy="help-title">
        <SheetHeader>
          <SheetTitle id="help-title">How Audio2Video works</SheetTitle>
          <SheetDescription>Each project is a durable local folder, so the timeline and artifacts can be inspected after the run.</SheetDescription>
        </SheetHeader>
        <Accordion type="single" collapsible defaultValue="step-1" className="help-content">
          <AccordionItem value="step-1"><AccordionTrigger><span>1. Add audio</span></AccordionTrigger><AccordionContent><p>The upload is hashed, probed with ffprobe, and retained in its project folder.</p></AccordionContent></AccordionItem>
          <AccordionItem value="step-2"><AccordionTrigger><span>2. Transcribe locally</span></AccordionTrigger><AccordionContent><p>Verified OpenAI Whisper weights run on this machine, with CUDA preferred when available.</p></AccordionContent></AccordionItem>
          <AccordionItem value="step-3"><AccordionTrigger><span>3. Plan the story</span></AccordionTrigger><AccordionContent><p>GPT-6 Luna returns a strict, continuously covered slide timeline using your visual direction.</p></AccordionContent></AccordionItem>
          <AccordionItem value="step-4"><AccordionTrigger><span>4. Compile</span></AccordionTrigger><AccordionContent><p>Generated images are normalized locally and FFmpeg writes a verified 16:9 MP4 with the original audio.</p></AccordionContent></AccordionItem>
        </Accordion>
        <SheetClose asChild><Button variant="outline" className="help-close"><X aria-hidden="true" /> Close</Button></SheetClose>
      </SheetContent>
    </Sheet>
  );
}

function AccountMenu({ settings, navigate }) {
  const connected = Boolean(settings?.auth?.authenticated);
  const accountLabel = connected ? (settings.auth.accountId || 'Connected account') : 'Local workspace';
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" className="topbar-account" aria-label="Open workspace account menu">
          <Avatar size="sm"><AvatarFallback>{connected ? 'C' : 'L'}</AvatarFallback><AvatarBadge className={connected ? '' : 'is-disconnected'} /></Avatar>
          <span className="topbar-account-copy">{accountLabel}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="topbar-account-menu">
        <DropdownMenuLabel>{connected ? 'ChatGPT subscription' : 'Local workspace'}</DropdownMenuLabel>
        <DropdownMenuGroup>
          <DropdownMenuItem onSelect={() => navigate?.('settings')}><span>{connected ? 'Manage connection' : 'Connect ChatGPT'}</span></DropdownMenuItem>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuItem disabled><span>{connected ? 'Provider status is available' : 'No provider credentials in the browser'}</span></DropdownMenuItem>
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function TopBar({ route, settings, navigate, onOpenCommand }) {
  return (
    <header className="topbar">
      <div className="topbar-leading">
        <SidebarTrigger aria-label="Toggle navigation" />
        <Separator orientation="vertical" className="topbar-divider" />
        <Breadcrumb className="breadcrumb" aria-label="Breadcrumb">
          <BreadcrumbList>
            <BreadcrumbItem><span className="breadcrumb-root">Audio2Video</span></BreadcrumbItem>
            <BreadcrumbSeparator>/</BreadcrumbSeparator>
            <BreadcrumbItem><BreadcrumbPage>{labels[route] || 'Page not found'}</BreadcrumbPage></BreadcrumbItem>
          </BreadcrumbList>
        </Breadcrumb>
      </div>
      <div className="topbar-actions">
        <Button variant="ghost" className="topbar-command" onClick={onOpenCommand} aria-label="Open command palette">
          <Search aria-hidden="true" /><span>Search</span><Kbd><CommandIcon aria-hidden="true" />K</Kbd>
        </Button>
        <AccountMenu settings={settings} navigate={navigate} />
        <ThemeControls /><HelpSheet />
      </div>
    </header>
  );
}

export { TopBar };


