import { useState, type FormEvent } from 'react';
import { CircleAlert, LoaderCircle, Mail } from 'lucide-react';
import { Navigate, useLocation } from 'react-router-dom';

import { useAuth } from '@/auth/AuthProvider';
import { PasswordInput } from '@/auth/PasswordInput';
import { BackendStatus, Brand, ThemeToggle } from '@/components/AppHeader';
import { getApiError } from '@/lib/http';
import './auth.css';

function safeRedirect(value: unknown): string {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//') || value.startsWith('/login')) return '/';
  return value;
}

export default function LoginPage() {
  const { user, signIn } = useAuth();
  const location = useLocation();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  if (user) return <Navigate to={safeRedirect((location.state as { from?: unknown } | null)?.from)} replace />;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!email.trim() || !password) {
      setError('Enter your email and password.');
      return;
    }
    setPending(true);
    setError('');
    try {
      await signIn(email.trim(), password);
    } catch (requestError) {
      setError(getApiError(requestError));
      setPending(false);
    }
  }

  return (
    <div className="auth-shell">
      <a className="skip-link" href="#main">Skip to main content</a>
      <header className="auth-header">
        <Brand />
        <div className="header-actions">
          <BackendStatus />
          <ThemeToggle />
        </div>
      </header>
      <main id="main" className="auth-main">
        <form className="auth-card" onSubmit={handleSubmit} noValidate>
          <div className="auth-card-head">
            <h1>Sign in</h1>
            <p>Use your TCG Digital account.</p>
          </div>
          {error && <div className="alert alert-error" role="alert"><CircleAlert size={16} /><span>{error}</span></div>}
          <div className="field">
            <label htmlFor="login-email">Email</label>
            <div className="input"><Mail size={15} /><input id="login-email" type="email" autoComplete="username" value={email} onChange={(event) => setEmail(event.target.value)} placeholder="you@tcgdigital.com" autoFocus required /></div>
          </div>
          <div className="field">
            <label htmlFor="login-password">Password</label>
            <PasswordInput id="login-password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} placeholder="Your password" required />
          </div>
          <button className="btn btn-primary btn-lg auth-submit" type="submit" disabled={pending}>
            {pending ? <><LoaderCircle size={16} className="spin" /> Signing in</> : 'Sign in'}
          </button>
        </form>
      </main>
    </div>
  );
}
