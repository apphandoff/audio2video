import { useMemo } from 'react';
import { useTimeSeriesChart } from './time-series-chart-context';

function smoothPath(points) {
  if (points.length === 0) return '';
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;

  let path = `M ${points[0].x} ${points[0].y}`;
  for (let index = 1; index < points.length; index += 1) {
    const previous = points[index - 1];
    const current = points[index];
    const midpoint = (previous.x + current.x) / 2;
    path += ` C ${midpoint} ${previous.y}, ${midpoint} ${current.y}, ${current.x} ${current.y}`;
  }
  return path;
}

export function Area({
  dataKey,
  fill = 'var(--primary)',
  fillOpacity = 0.16,
  stroke = 'var(--primary)',
  strokeWidth = 2,
  showLine = true,
}) {
  const { activeIndex, data, innerHeight, xPoints, yFor } = useTimeSeriesChart();
  const points = useMemo(
    () => data.map((datum, index) => ({
      x: xPoints[index],
      y: yFor(datum?.[dataKey]),
    })),
    [data, dataKey, xPoints, yFor],
  );

  if (points.length === 0) return null;

  const line = smoothPath(points);
  const first = points[0];
  const last = points[points.length - 1];
  const fillPath = `${line} L ${last.x} ${innerHeight} L ${first.x} ${innerHeight} Z`;
  const activePoint = activeIndex == null ? null : points[activeIndex];

  return (
    <g className="a2v-area-series">
      <path
        className="a2v-area-series-fill"
        d={fillPath}
        fill={fill}
        fillOpacity={fillOpacity} />
      {showLine ? (
        <path
          className="a2v-area-series-line"
          d={line}
          fill="none"
          stroke={stroke}
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={strokeWidth} />
      ) : null}
      {activePoint ? (
        <circle
          className="a2v-area-series-point"
          cx={activePoint.x}
          cy={activePoint.y}
          fill="var(--card)"
          r="4"
          stroke={stroke}
          strokeWidth="2" />
      ) : null}
    </g>
  );
}

Area.displayName = 'Area';

export default Area;
