import { lazy, Suspense } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';

import { AuthProvider } from '@/auth/AuthProvider';
import { RequireAuth } from '@/auth/RequireAuth';
import { AppLayout } from '@/components/AppLayout';

const MeetingsPage = lazy(() => import('@/meeting/MeetingsPage'));
const CalendarPage = lazy(() => import('@/meeting/CalendarPage'));
const LoginPage = lazy(() => import('@/auth/LoginPage'));
const AccountPage = lazy(() => import('@/auth/AccountPage'));

function RouteLoading() {
  return <div className="route-loading" role="status">Loading</div>;
}

export default function Router() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Suspense fallback={<RouteLoading />}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route element={<RequireAuth />}>
              <Route element={<AppLayout />}>
                <Route path="/" element={<Navigate to="/meetings" replace />} />
                <Route path="/meetings" element={<Suspense fallback={<RouteLoading />}><MeetingsPage /></Suspense>} />
                <Route path="/meetings/:meetingId" element={<Suspense fallback={<RouteLoading />}><MeetingsPage /></Suspense>} />
                <Route path="/calendar" element={<Suspense fallback={<RouteLoading />}><CalendarPage /></Suspense>} />
                <Route path="/account" element={<Suspense fallback={<RouteLoading />}><AccountPage /></Suspense>} />
              </Route>
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Suspense>
      </AuthProvider>
    </BrowserRouter>
  );
}
