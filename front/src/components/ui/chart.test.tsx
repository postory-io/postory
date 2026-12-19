import { render } from "@testing-library/react";
import { Line, LineChart } from "recharts";
import { describe, expect, it, vi } from "vitest";

import { ChartContainer } from "./chart";

describe("ChartContainer", () => {
  it("provides a positive initial size before ResizeObserver measures the chart", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);

    render(
      <ChartContainer config={{ value: { label: "Value", color: "#000" } }}>
        <LineChart data={[{ value: 1 }]}>
          <Line dataKey="value" />
        </LineChart>
      </ChartContainer>,
    );

    expect(warn).not.toHaveBeenCalledWith(
      expect.stringContaining("width(-1) and height(-1)"),
    );
    warn.mockRestore();
  });
});
