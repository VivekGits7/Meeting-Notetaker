import { Outlet } from 'react-router-dom';

import { AppHeader } from '@/components/AppHeader';

export function AppLayout() {
  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">Skip to main content</a>
      <AppHeader />
      <Outlet />
    </div>
  );
}
