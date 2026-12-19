"use client";

import { Moon, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useThemeControl } from "@/components/providers/useThemeControl";

export function ThemeToggle({ className }: { className?: string }) {
  const { mounted, isDark, darkLabel, toggleTheme } = useThemeControl();

  if (!mounted) {
    return (
      <Button variant="ghost" size="icon-sm" className={className} aria-label={darkLabel} aria-pressed={false} disabled>
        <span className="size-5" />
      </Button>
    );
  }

  return (
    <Button
      variant="ghost"
      size="icon-sm"
      onClick={toggleTheme}
      className={className}
      aria-label={darkLabel}
      aria-pressed={isDark}
    >
      {isDark ? (
        <Sun className="size-5" strokeWidth={1.5} />
      ) : (
        <Moon className="size-5" strokeWidth={1.5} />
      )}
    </Button>
  );
}
