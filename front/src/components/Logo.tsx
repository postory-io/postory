import { cn } from "@/lib/utils";

interface LogoProps {
  className?: string;
  hideIcon?: boolean;
}

export function Logo({ className }: LogoProps) {
  return (
    <div
      dir="ltr"
      className={cn(
        "text-xl font-semibold flex items-center text-ink",
        className
      )}
    >
      <span
        style={{ fontFamily: "var(--font-playfair)" }}
        className="flex items-center"
      >
        {/* The P as a mask over the theme's accent-text colour: the light lime
            fill vanishes on cream, so each theme paints its own readable shade. */}
        <span
          aria-hidden="true"
          className="inline-block h-[30px] w-5 bg-spot-text"
          style={{
            WebkitMask: "url(/postory.svg) center/contain no-repeat",
            mask: "url(/postory.svg) center/contain no-repeat",
          }}
        />
        {/* The name is real text, "Postory", for readers and crawlers (Google's brand check read "ostory"): the P letter
            is hidden visually behind its mark. */}
        <span className="sr-only">P</span>
        <span>ostory</span>
      </span>
    </div>
  );
}

/** The P mark alone, in the theme's accent-text colour — the compact rail's logo. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn("inline-block bg-spot-text", className)}
      style={{
        WebkitMask: "url(/postory.svg) center/contain no-repeat",
        mask: "url(/postory.svg) center/contain no-repeat",
      }}
    />
  );
}
