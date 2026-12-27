import type { CSSProperties, ReactNode } from "react";
import { useReveal } from "../../hooks/useReveal";

interface RevealProps {
  children: ReactNode;
  className?: string;
  delay?: number;
  variant?: "serve" | "settle";
}

export function Reveal({ children, className = "", delay = 0, variant = "serve" }: RevealProps) {
  const { ref, visible } = useReveal<HTMLDivElement>();
  const style: CSSProperties | undefined = delay > 0 ? { transitionDelay: `${delay}ms` } : undefined;
  return (
    <div
      ref={ref}
      className={`reveal reveal-${variant} ${visible ? "is-visible" : ""} ${className}`.trim()}
      style={style}
    >
      {children}
    </div>
  );
}
