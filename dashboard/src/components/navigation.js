import { LayoutDashboard, Scissors, Settings, Youtube } from 'lucide-react';

export const NAV_ITEMS = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'individual', label: 'Individual', icon: Scissors },
  { id: 'youtube', label: 'YouTube', icon: Youtube },
  { id: 'settings', label: 'Settings', icon: Settings },
];

export const ROUTES = new Set([...NAV_ITEMS.map((item) => item.id), 'session']);


