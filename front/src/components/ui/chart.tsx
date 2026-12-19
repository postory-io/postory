"use client";

import * as React from "react";
import * as RechartsPrimitive from "recharts";
import { cn } from "@/lib/utils";

export type ChartConfig = {
  [k in string]: {
    label?: React.ReactNode;
    icon?: React.ComponentType;
    color?: string;
    theme?: Record<"light" | "dark", string>;
  };
};

type ChartContextProps = { config: ChartConfig };
const ChartContext = React.createContext<ChartContextProps | null>(null);

function useChart() {
  const ctx = React.useContext(ChartContext);
  if (!ctx) throw new Error("useChart must be used within <ChartContainer />");
  return ctx;
}

export function ChartContainer({
  id,
  className,
  children,
  config,
  ...props
}: React.ComponentProps<"div"> & {
  config: ChartConfig;
  children: React.ComponentProps<typeof RechartsPrimitive.ResponsiveContainer>["children"];
}) {
  const uniqueId = React.useId();
  const chartId = `chart-${id ?? uniqueId.replace(/:/g, "")}`;
  return (
    <ChartContext.Provider value={{ config }}>
      <div
        data-chart={chartId}
        // Time runs left to right on a chart in every language, and recharts places its axes so.
        dir="ltr"
        className={cn(
          "flex aspect-video justify-center text-xs [&_.recharts-cartesian-axis-tick_text]:fill-muted-foreground [&_.recharts-cartesian-grid_line[stroke='#ccc']]:stroke-border/50 [&_.recharts-radial-bar-background-sector]:fill-muted [&_.recharts-reference-line_[stroke='#ccc']]:stroke-border [&_.recharts-surface]:outline-none",
          className,
        )}
        {...props}
      >
        <ChartStyle id={chartId} config={config} />
        <RechartsPrimitive.ResponsiveContainer
          initialDimension={{ width: 1, height: 1 }}
          minWidth={0}
          minHeight={1}
        >
          {children}
        </RechartsPrimitive.ResponsiveContainer>
      </div>
    </ChartContext.Provider>
  );
}

const THEMES = { light: "", dark: ".dark" } as const;

function ChartStyle({ id, config }: { id: string; config: ChartConfig }) {
  const colorConfig = Object.entries(config).filter(
    ([, c]) => c.theme || c.color,
  );
  if (!colorConfig.length) return null;
  return (
    <style
      dangerouslySetInnerHTML={{
        __html: Object.entries(THEMES)
          .map(
            ([theme, prefix]) => `
${prefix} [data-chart=${id}] {
${colorConfig
  .map(([key, itemConfig]) => {
    const color =
      itemConfig.theme?.[theme as keyof typeof itemConfig.theme] ||
      itemConfig.color;
    return color ? `  --color-${key}: ${color};` : null;
  })
  .filter(Boolean)
  .join("\n")}
}`,
          )
          .join("\n"),
      }}
    />
  );
}

export const ChartTooltip = RechartsPrimitive.Tooltip;

export function ChartTooltipContent({
  active,
  payload,
  label,
  indicator = "dot",
  hideIndicator = false,
  hideLabel = false,
  className,
  labelFormatter,
  formatter,
}: {
  active?: boolean;
  payload?: Array<Record<string, unknown> & { dataKey?: string; name?: string; color?: string; payload?: unknown }>;
  label?: unknown;
  indicator?: "line" | "dot" | "dashed";
  hideIndicator?: boolean;
  hideLabel?: boolean;
  className?: string;
  labelFormatter?: (label: unknown, payload: unknown) => React.ReactNode;
  formatter?: (value: number, name: string, item: unknown, index: number, payload: unknown) => React.ReactNode;
}) {
  const { config } = useChart();
  if (!active || !payload?.length) return null;

  return (
    <div
      className={cn(
        "grid min-w-[9rem] items-start gap-1.5 rounded-lg border border-line2 bg-card px-2.5 py-1.5 text-xs shadow-float",
        className,
      )}
    >
      {!hideLabel && (
        <div className="text-xs font-medium text-faint">
          {labelFormatter ? labelFormatter(label, payload) : (label as React.ReactNode)}
        </div>
      )}
      <div className="grid gap-1">
        {payload.map((item: Record<string, unknown> & { dataKey?: string; name?: string; color?: string; payload?: unknown }, i: number) => {
          const key = `${item.dataKey ?? item.name ?? "value"}`;
          const itemConfig = config[key as keyof typeof config];
          const indicatorColor = (item.payload as Record<string, unknown>)?.fill as string | undefined ?? item.color;
          return (
            <div
              key={`${key}-${i}`}
              className="flex w-full items-center justify-between gap-2 text-muted-foreground"
            >
              <div className="flex items-center gap-1.5">
                {!hideIndicator && (
                  <span
                    className={cn(
                      "shrink-0",
                      indicator === "dot" && "h-2 w-2",
                      indicator === "line" && "h-0.5 w-3",
                      indicator === "dashed" && "h-0.5 w-3 border border-dashed bg-transparent",
                    )}
                    style={{ background: indicatorColor, borderColor: indicatorColor }}
                  />
                )}
                <span>{itemConfig?.label ?? item.name}</span>
              </div>
              <span className="font-mono font-medium tabular-nums text-foreground">
                {formatter ? formatter(item.value as number, item.name as string, item, i, item.payload) : (item.value as React.ReactNode)}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
