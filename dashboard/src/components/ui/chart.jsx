import * as React from 'react';
import { Legend, ResponsiveContainer, Tooltip } from 'recharts';
import { cn } from '@/lib/utils';

const ChartContext = React.createContext({ config: {} });

function ChartContainer({ id, className, config = {}, children, ...props }) {
  const generatedId = React.useId().replace(/:/g, '');
  const chartId = id || `chart-${generatedId}`;
  const variables = Object.fromEntries(
    Object.entries(config)
      .filter(([, item]) => item && item.color)
      .map(([key, item]) => [`--color-${key}`, item.color]),
  );

  return (
    <ChartContext.Provider value={{ config }}>
      <div data-chart={chartId} className={cn('a2v-chart-container', className)} style={variables} {...props}>
        <ResponsiveContainer width="100%" height="100%">
          {children}
        </ResponsiveContainer>
      </div>
    </ChartContext.Provider>
  );
}

function ChartTooltip({ content, ...props }) {
  return <Tooltip {...props} content={content || <ChartTooltipContent />} />;
}

function ChartTooltipContent({ active, payload, label, labelFormatter, indicator = 'dot' }) {
  const { config } = React.useContext(ChartContext);
  if (!active || !payload?.length) return null;
  const formattedLabel = labelFormatter ? labelFormatter(label) : label;

  return (
    <div className="a2v-chart-tooltip">
      {formattedLabel ? <div className="a2v-chart-tooltip-label">{formattedLabel}</div> : null}
      <div className="a2v-chart-tooltip-items">
        {payload.map((item) => {
          const key = String(item.dataKey || item.name || 'value');
          const definition = config[key] || {};
          return (
            <div className="a2v-chart-tooltip-item" key={key}>
              <span className={cn('a2v-chart-tooltip-indicator', indicator === 'line' && 'is-line')} style={{ backgroundColor: item.color || definition.color || 'var(--primary)' }} />
              <span>{definition.label || item.name || key}</span>
              <strong>{item.value}</strong>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function ChartLegend({ content, ...props }) {
  return <Legend {...props} content={content || <ChartLegendContent />} />;
}

function ChartLegendContent({ payload, verticalAlign = 'bottom' }) {
  const { config } = React.useContext(ChartContext);
  if (!payload?.length) return null;
  return (
    <div className={cn('a2v-chart-legend', verticalAlign === 'top' && 'is-top')}>
      {payload.map((item) => {
        const key = String(item.dataKey || item.value || 'value');
        const definition = config[key] || {};
        return (
          <span className="a2v-chart-legend-item" key={key}>
            <span className="a2v-chart-legend-dot" style={{ backgroundColor: item.color || definition.color || 'var(--primary)' }} />
            {definition.label || item.value || key}
          </span>
        );
      })}
    </div>
  );
}

export {
  ChartContainer,
  ChartLegend,
  ChartLegendContent,
  ChartTooltip,
  ChartTooltipContent,
};


