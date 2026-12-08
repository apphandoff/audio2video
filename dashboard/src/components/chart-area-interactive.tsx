"use client"

import * as React from "react"
import { Area, AreaChart } from "./area-chart"

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
  ToggleGroup,
  ToggleGroupItem,
  Skeleton,
} from "@/components/ui"
import { Activity } from "lucide-react"

export const description = "A truthful 14-day Audio2Video activity chart"

function dateKey(date) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-")
}

function activityFromSessions(sessions, days = 14) {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const rows = Array.from({ length: days }, (_, index) => {
    const date = new Date(today)
    date.setDate(today.getDate() - (days - index - 1))
    return { date: dateKey(date), sessions: 0, outputs: 0 }
  })
  const byDate = new Map(rows.map((row) => [row.date, row]))

  for (const session of sessions || []) {
    if (session?.contract?.status === "legacy") continue
    const created = new Date(Number(session?.created_at || 0) * 1000)
    if (Number.isNaN(created.getTime())) continue
    const createdRow = byDate.get(dateKey(created))
    if (createdRow) createdRow.sessions += 1

    if (session?.state === "completed" && session?.contract?.is_current === true) {
      const finished = new Date(Number(session?.finished_at || session?.updated_at || 0) * 1000)
      const finishedRow = byDate.get(dateKey(finished))
      if (finishedRow) finishedRow.outputs += 1
    }
  }
  return rows
}

function hasDatedActivity(data) {
  return data.some((row) => row.sessions > 0 || row.outputs > 0)
}

export function ChartAreaInteractive({ sessions = [], loading = false }) {
  const [timeRange, setTimeRange] = React.useState("14d")
  const activity = React.useMemo(() => activityFromSessions(sessions), [sessions])
  const visibleData = timeRange === "7d" ? activity.slice(-7) : activity
  const hasData = hasDatedActivity(activity)

  return (
    <Card className="a2v-pulse-card a2v-output-pulse-card">
      <CardHeader className="a2v-chart-header">
        <div className="a2v-section-heading">
          <div>
            <span className="section-eyebrow">Output pulse</span>
            <CardTitle>Activity from this workspace</CardTitle>
          </div>
          <ToggleGroup type="single" value={timeRange} onValueChange={(value) => value && setTimeRange(value)} className="a2v-chart-range" aria-label="Activity range">
            <ToggleGroupItem value="14d" aria-label="Show the last 14 days">14 days</ToggleGroupItem>
            <ToggleGroupItem value="7d" aria-label="Show the last 7 days">7 days</ToggleGroupItem>
          </ToggleGroup>
        </div>
        <CardDescription>Current-contract sessions and outputs completed on this machine; legacy runs stay historical.</CardDescription>
      </CardHeader>
      <CardContent className="a2v-chart-content">
        {loading ? (
          <div className="a2v-chart-loading" aria-label="Loading activity">
            <Skeleton className="a2v-chart-skeleton" />
          </div>
        ) : !hasData ? (
          <Empty className="a2v-chart-empty">
            <EmptyHeader>
              <EmptyMedia variant="icon"><Activity aria-hidden="true" /></EmptyMedia>
              <EmptyTitle>No activity in this window</EmptyTitle>
              <EmptyDescription>Start an individual run and its durable activity will appear here.</EmptyDescription>
            </EmptyHeader>
          </Empty>
        ) : (
          <div className="a2v-output-pulse-chart">
            <AreaChart
              ariaLabel="Sessions and completed outputs over time"
              data={visibleData}
              xDataKey="date">
              <Area
                dataKey="sessions"
                fill="var(--muted-foreground)"
                fillOpacity={0.11}
                stroke="var(--muted-foreground)" />
              <Area
                dataKey="outputs"
                fill="var(--primary)"
                fillOpacity={0.2}
                stroke="var(--primary)"
                strokeWidth={2.2} />
            </AreaChart>
            <ul aria-label="Chart legend" className="a2v-chart-legend">
              <li className="a2v-chart-legend-item">
                <span aria-hidden="true" className="a2v-chart-legend-dot is-sessions" />
                Sessions created
              </li>
              <li className="a2v-chart-legend-item">
                <span aria-hidden="true" className="a2v-chart-legend-dot is-outputs" />
                Completed outputs
              </li>
            </ul>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
