import { createElement, useEffect } from 'react';
import { ArrowUpRight, Command as CommandIcon, LayoutDashboard, Scissors, Settings2 } from 'lucide-react';
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
  Item,
  ItemActions,
  ItemContent,
  ItemDescription,
  Kbd,
  KbdGroup,
} from './ui';

const COMMANDS = [
  { id: 'dashboard', label: 'Dashboard', hint: 'Workspace pulse', icon: LayoutDashboard },
  { id: 'individual', label: 'Individual', hint: 'Start one clip set', icon: Scissors },
  { id: 'settings', label: 'Settings', hint: 'Connections and limits', icon: Settings2 },
];

export function CommandPalette({ open, onOpenChange, navigate }) {
  useEffect(() => {
    const handleKeyDown = (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        onOpenChange?.(!open);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onOpenChange, open]);

  const select = (id) => {
    navigate(id);
    onOpenChange(false);
  };

  return (
    <CommandDialog open={open} onOpenChange={onOpenChange} title="Navigate Audio2Video" description="Search the workspace and open a route." className="a2v-command-dialog">
      <Command className="a2v-command-palette">
        <CommandInput placeholder="Go to a workspace surface..." autoFocus />
        <CommandList>
          <CommandEmpty>No matching workspace surface.</CommandEmpty>
          <CommandGroup heading="Workspace">
            {COMMANDS.map(({ id, label, hint, icon: Icon }) => (
              <CommandItem key={id} value={`${label} ${hint}`} onSelect={() => select(id)}>
                {createElement(Icon, { 'aria-hidden': true })}
                <span>{label}</span>
                <CommandShortcut>{hint}</CommandShortcut>
              </CommandItem>
            ))}
          </CommandGroup>
          <CommandSeparator />
          <CommandGroup heading="Shortcut">
            <CommandItem value="keyboard shortcut" onSelect={() => onOpenChange(false)}>
              <CommandIcon aria-hidden="true" />
              <span>Close command palette</span>
              <CommandShortcut>Esc</CommandShortcut>
            </CommandItem>
          </CommandGroup>
        </CommandList>
        <Item className="a2v-command-footer" size="sm"><ItemContent><ItemDescription>Navigate with <KbdGroup><Kbd>↑</Kbd><Kbd>↓</Kbd></KbdGroup></ItemDescription></ItemContent><ItemActions><ItemDescription><ArrowUpRight aria-hidden="true" /> <Kbd>Enter</Kbd> to open</ItemDescription></ItemActions></Item>
      </Command>
    </CommandDialog>
  );
}


