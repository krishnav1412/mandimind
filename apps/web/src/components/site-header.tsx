import Link from "next/link";

import { NavLinks } from "@/components/nav-links";
import { ThemeToggle } from "@/components/theme-toggle";

export function SiteHeader() {
  return (
    <header className="border-b border-rule">
      <div className="mx-auto flex h-14 max-w-[1280px] items-center gap-5 px-4 sm:gap-8 sm:px-6">
        <Link href="/" className="font-display text-xl font-semibold tracking-tight whitespace-nowrap text-fg">
          MandiMind
        </Link>
        <NavLinks />
        <div className="ml-auto">
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
