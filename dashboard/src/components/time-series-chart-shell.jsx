import {
  Children,
  isValidElement,
  useCallback,
  useMemo,
  useState,
} from 'react';
import { TimeSeriesChartContext } from './time-series-chart-context';

function asDate(value) {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max);
}

function formatDate(value) {
  const date = asDate(value);
  return date ? date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : 'Unknown date';
}

function formatValue(value) {
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(value);
}

function sampleIndices(length, maximum = 7) {
  if (length <= maximum) return Array.from({ length }, (_, index) => index);
  const step = (length - 1) / (maximum - 1);
  return Array.from({ length: maximum }, (_, index) => Math.round(index * step));
}

function chartChildConfigs(children) {
  return Children.toArray(children)
    .filter((child) => isValidElement(child) && typeof child.props?.dataKey === 'string')
    .map((child) => ({
      dataKey: child.props.dataKey,
      stroke: child.props.stroke || 'var(--primary)',
    }));
}

export function TimeSeriesChartInner({
  width,
  height,
  data = [],
  xDataKey = 'date',
  margin = { top: 12, right: 12, bottom: 24, left: 12 },
  children,
  ariaLabel = 'Time series chart',
  onPointFocus,
}) {
  const [activeIndex, setActiveIndex] = useState(null);
  const innerWidth = Math.max(1, width - margin.left - margin.right);
  const innerHeight = Math.max(1, height - margin.top - margin.bottom);
  const configs = useMemo(() => chartChildConfigs(children), [children]);
  const maxValue = useMemo(() => {
    const values = data.flatMap((row) => configs.map(({ dataKey }) => Number(row?.[dataKey]) || 0));
    const maximum = Math.max(0, ...values);
    return maximum > 0 ? maximum * 1.2 : 1;
  }, [configs, data]);
  const xPoints = useMemo(() => data.map((_, index) => (
    data.length <= 1 ? innerWidth / 2 : (index / (data.length - 1)) * innerWidth
  )), [data, innerWidth]);
  const yFor = useCallback((value) => innerHeight - (clamp(Number(value) || 0, 0, maxValue) / maxValue) * innerHeight, [innerHeight, maxValue]);
  const setActivePoint = useCallback((index) => {
    const next = index == null || data.length === 0 ? null : clamp(index, 0, data.length - 1);
    setActiveIndex(next);
    if (next != null) onPointFocus?.(data[next], next);
  }, [data, onPointFocus]);
  const handlePointerMove = useCallback((event) => {
    const svg = event.currentTarget.ownerSVGElement;
    if (!svg || data.length === 0) return;
    const bounds = svg.getBoundingClientRect();
    const scaleX = bounds.width ? width / bounds.width : 1;
    const plotX = (event.clientX - bounds.left) * scaleX - margin.left;
    const step = data.length <= 1 ? innerWidth : innerWidth / (data.length - 1);
    setActivePoint(Math.round(plotX / step));
  }, [data.length, innerWidth, margin.left, setActivePoint, width]);
  const handleKeyDown = useCallback((event) => {
    if (data.length === 0) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      const direction = event.key === 'ArrowRight' ? 1 : -1;
      setActivePoint(activeIndex == null ? (direction > 0 ? 0 : data.length - 1) : activeIndex + direction);
    }
  }, [activeIndex, data.length, setActivePoint]);
  const activeDatum = activeIndex == null ? null : data[activeIndex];
  const xLabels = sampleIndices(data.length);
  const tooltipWidth = 140;
  const tooltipHeight = 48;
  const tooltipX = activeIndex == null ? 0 : clamp(margin.left + xPoints[activeIndex] - tooltipWidth / 2, 4, Math.max(4, width - tooltipWidth - 4));
  const tooltipY = margin.top + 6;
  const contextValue = useMemo(() => ({
    activeIndex,
    data,
    innerHeight,
    innerWidth,
    maxValue,
    xPoints,
    yFor,
  }), [activeIndex, data, innerHeight, innerWidth, maxValue, xPoints, yFor]);

  if (width < 10 || height < 10) return null;

  return (
    <TimeSeriesChartContext.Provider value={contextValue}>
      <svg
        aria-label={ariaLabel}
        className="a2v-area-chart-svg"
        focusable="true"
        height={height}
        role="img"
        tabIndex={0}
        viewBox={`0 0 ${width} ${height}`}
        width={width}
        onBlur={() => setActivePoint(null)}
        onFocus={() => setActivePoint(activeIndex ?? 0)}
        onKeyDown={handleKeyDown}>
        <g aria-hidden="true" className="a2v-area-chart-grid">
          {[0, 1, 2, 3].map((step) => {
            const y = margin.top + (innerHeight * step) / 3;
            return <line className="a2v-area-chart-grid-line" key={step} x1={margin.left} x2={width - margin.right} y1={y} y2={y} />;
          })}
        </g>
        <g transform={`translate(${margin.left},${margin.top})`}>{children}</g>
        {activeIndex != null && (
          <line
            aria-hidden="true"
            className="a2v-area-chart-crosshair"
            x1={margin.left + xPoints[activeIndex]}
            x2={margin.left + xPoints[activeIndex]}
            y1={margin.top}
            y2={margin.top + innerHeight} />
        )}
        <g aria-hidden="true" className="a2v-area-chart-axis">
          {xLabels.map((index) => (
            <text key={index} className="a2v-area-chart-axis-label" textAnchor={index === 0 ? 'start' : index === data.length - 1 ? 'end' : 'middle'} x={margin.left + xPoints[index]} y={height - 5}>
              {formatDate(data[index]?.[xDataKey])}
            </text>
          ))}
        </g>
        <rect
          aria-label="Inspect chart values"
          className="a2v-area-chart-hover-zone"
          fill="transparent"
          height={innerHeight}
          role="presentation"
          width={innerWidth}
          x={margin.left}
          y={margin.top}
          onPointerLeave={() => setActivePoint(null)}
          onPointerMove={handlePointerMove} />
        {activeDatum && activeIndex != null && (
          <g aria-hidden="true" className="a2v-area-chart-tooltip" pointerEvents="none" transform={`translate(${tooltipX},${tooltipY})`}>
            <rect className="a2v-area-chart-tooltip-surface" height={tooltipHeight} rx="8" width={tooltipWidth} />
            <text className="a2v-area-chart-tooltip-label" x="10" y="16">{formatDate(activeDatum[xDataKey])}</text>
            <text className="a2v-area-chart-tooltip-value" x="10" y="34">Sessions {formatValue(activeDatum.sessions)} · Outputs {formatValue(activeDatum.outputs)}</text>
          </g>
        )}
      </svg>
      <div aria-live="polite" className="visually-hidden">
        {activeDatum && activeIndex != null ? `${formatDate(activeDatum[xDataKey])}: ${formatValue(activeDatum.sessions)} sessions, ${formatValue(activeDatum.outputs)} outputs.` : ''}
      </div>
    </TimeSeriesChartContext.Provider>
  );
}
