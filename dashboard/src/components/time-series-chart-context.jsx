import { createContext, useContext } from 'react';

export const TimeSeriesChartContext = createContext(null);

export function useTimeSeriesChart() {
  const context = useContext(TimeSeriesChartContext);
  if (!context) throw new Error('useTimeSeriesChart must be used inside <TimeSeriesChartInner>.');
  return context;
}
