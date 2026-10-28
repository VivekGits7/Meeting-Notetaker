import { useEffect, useRef, useState } from 'react';
import { CalendarDays, ChevronDown, KeyRound, LoaderCircle, LogOut, Moon, Radio, Sun, Video } from 'lucide-react';
import { Link, NavLink } from 'react-router-dom';

import { useAuth } from '@/auth/AuthProvider';
import type { AuthUser } from '@/auth/types';
import { applyTheme, currentTheme, type Theme } from '@/lib/theme';
import { checkBackend } from '@/meeting/Meetingapi';

const STATUS_VISIBLE_MS = 8000;

export function initials(name: string) {
  return name.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || '?';
}

export function Brand() {
  return (
    <Link className="brand" to="/" aria-label="Meeting Note Taker home">
      <span className="brand-mark" aria-hidden="true"><span /><span /><span /></span>
      <span className="brand-text">MEETING<span className="brand-light"> / NOTE TAKER</span></span>
    </Link>
  );
}

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(currentTheme);
  const next = theme === 'dark' ? 'light' : 'dark';

  function toggle() {
    applyTheme(next);
    setTheme(next);
  }

  return (
    <button type="button" className="icon-btn theme-toggle" onClick={toggle} aria-label={`Switch to ${next} theme`} title={`Switch to ${next} theme`}>
      {theme === 'dark' ? <Sun key="sun" size={17} /> : <Moon key="moon" size={17} />}
    </button>
  );
}

type BackendState = 'idle' | 'checking' | 'online' | 'offline';

export function BackendStatus() {
  const [state, setState] = useState<BackendState>('idle');
  const resetTimer = useRef(0);

  useEffect(() => () => window.clearTimeout(resetTimer.current), []);

  async function check() {
    window.clearTimeout(resetTimer.current);
    setState('checking');
    const online = await checkBackend().catch(() => false);
    setState(online ? 'online' : 'offline');
    resetTimer.current = window.setTimeout(() => setState('idle'), STATUS_VISIBLE_MS);
  }

  const label = { idle: 'Check status', checking: 'Checking', online: 'Backend online', offline: 'Backend offline' }[state];

  return (
    <button type="button" className={`btn btn-ghost status-check ${state}`} onClick={() => void check()} disabled={state === 'checking'} aria-live="polite" title="Check the backend once">
      {state === 'checking' ? <LoaderCircle size={15} className="spin" /> : state === 'idle' ? <Radio size={15} /> : <span className="status-dot" />}
      <span key={state} className="status-check-label status-check-text">{label}</span>
    </button>
  );
}

function AccountMenu({ user }: { user: AuthUser }) {
  const { signOut } = useAuth();
  const [open, setOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const closeOnOutside = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', closeOnOutside);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('pointerdown', closeOnOutside);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, [open]);

  async function handleSignOut() {
    setSigningOut(true);
    await signOut();
  }

  return (
    <div className="account-menu" ref={menuRef}>
      <button type="button" className="account-trigger" aria-haspopup="menu" aria-expanded={open} aria-label={`Account menu for ${user.full_name}`} onClick={() => setOpen((shown) => !shown)}>
        <span className="avatar avatar-strong" aria-hidden="true">{initials(user.full_name)}</span>
        <span className="account-name">{user.full_name}</span>
        <ChevronDown size={14} className="account-chevron" aria-hidden="true" />
      </button>
      {open && (
        <div className="menu" role="menu">
          <div className="menu-head"><strong>{user.full_name}</strong><span>{user.email}</span></div>
          <Link role="menuitem" to="/account" onClick={() => setOpen(false)}><KeyRound size={15} /> Change password</Link>
          <button role="menuitem" type="button" className="menu-danger" onClick={() => void handleSignOut()} disabled={signingOut}>
            {signingOut ? <LoaderCircle size={15} className="spin" /> : <LogOut size={15} />} Log out
          </button>
        </div>
      )}
    </div>
  );
}

export function AppHeader() {
  const { user } = useAuth();

  return (
    <header className="app-header">
      <Brand />
      {user && (
        <nav className="header-nav" aria-label="Main navigation">
          <NavLink to="/meetings"><Video size={15} /><span className="nav-label">Meetings</span></NavLink>
          <NavLink to="/calendar"><CalendarDays size={15} /><span className="nav-label">Calendar</span></NavLink>
        </nav>
      )}
      <div className="header-actions">
        <BackendStatus />
        <ThemeToggle />
        {user && <AccountMenu user={user} />}
      </div>
    </header>
  );
}
