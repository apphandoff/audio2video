import { createContext, useContext } from 'react';

export const SidebarContext = createContext(null);

export function useSidebarState() {
  return useContext(SidebarContext);
}


