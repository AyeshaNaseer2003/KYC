// Layout for the public pages (verification flow, reviewer sign in): a brand panel on
// the left and the task on the right. Below 960px the panel becomes a slim top bar.

import type { ReactNode } from "react";

import { Logo } from "./ui";

export function FlowShell({
  aside,
  children,
  progress,
  progressLabel,
  wide = false,
}: {
  aside: ReactNode;
  children: ReactNode;
  /** 0..1, shown as a bar on small screens where the aside is hidden. */
  progress?: number;
  progressLabel?: string;
  wide?: boolean;
}) {
  return (
    <div className="flow-shell">
      <aside className="flow-aside">
        <Logo />
        {aside}
      </aside>
      <div className="flow-main">
        <div className="flow-topbar">
          <Logo />
          {progressLabel && <span className="step-count">{progressLabel}</span>}
        </div>
        {progress !== undefined && (
          <div className="flow-progress" aria-hidden="true">
            <span style={{ width: `${Math.round(progress * 100)}%` }} />
          </div>
        )}
        <main className={`flow-content${wide ? " wide" : ""}`}>{children}</main>
        <footer className="flow-footer">
          <span>© {new Date().getFullYear()} KYC Sentinel</span>
          <span>Identity verification with document AI and face matching</span>
        </footer>
      </div>
    </div>
  );
}
