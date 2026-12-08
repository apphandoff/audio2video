import { useEffect, useRef, useState } from 'react';
import { cn } from '@/lib/utils';
import Area from './area';
import { TimeSeriesChartInner } from './time-series-chart-shell';

const DEFAULT_MARGIN = { top: 12, right: 12, bottom: 24, left: 12 };

function useElementSize(ref) {
  const [size, setSize] = useState({ width: 0, height: 0 });

  useEffect(() => {
    const node = ref.current;
    if (!node) return undefined;

    const measure = () => {
      const bounds = node.getBoundingClientRect();
      const next = {
        width: Math.round(bounds.width),
        height: Math.round(bounds.height),
      };
      setSize((current) => (
        current.width === next.width && current.height === next.height
          ? current
          : next
      ));
    };

    measure();
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure);
      return () => window.removeEventListener('resize', measure);
    }

    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [ref]);

  return size;
}

export function AreaChart({
  data = [],
  xDataKey = 'date',
  margin: marginProp,
  aspectRatio = '2 / 1',
  className,
  style,
  ariaLabel = 'Time series chart',
  onPointFocus,
  children,
}) {
  const containerRef = useRef(null);
  const { width, height } = useElementSize(containerRef);
  const margin = { ...DEFAULT_MARGIN, ...marginProp };

  return (
    <div
      ref={containerRef}
      className={cn('a2v-area-chart', className)}
      style={{ aspectRatio, ...style }}>
      {width > 0 && height > 0 ? (
        <TimeSeriesChartInner
          ariaLabel={ariaLabel}
          data={data}
          height={height}
          margin={margin}
          onPointFocus={onPointFocus}
          width={width}
          xDataKey={xDataKey}>
          {children}
        </TimeSeriesChartInner>
      ) : (
        <div aria-hidden="true" className="a2v-area-chart-placeholder" />
      )}
    </div>
  );
}

export { Area } from './area';

export default AreaChart;
