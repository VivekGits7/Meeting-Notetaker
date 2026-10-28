import { useState, type FormEvent } from 'react';
import { CheckCircle2, CircleAlert, LoaderCircle } from 'lucide-react';

import { useAuth } from '@/auth/AuthProvider';
import { PasswordInput } from '@/auth/PasswordInput';
import { getApiError } from '@/lib/http';
import './auth.css';

const MIN_PASSWORD = 8;

type Notice = { kind: 'success' | 'error'; text: string } | null;

function formatDate(value: string | null) {
  if (!value) return 'Not yet';
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value));
}

export default function AccountPage() {
  const { user, updatePassword } = useAuth();
  const [oldPassword, setOldPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);

  const tooShort = newPassword.length > 0 && newPassword.length < MIN_PASSWORD;
  const mismatch = confirmPassword.length > 0 && newPassword !== confirmPassword;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!oldPassword || !newPassword || !confirmPassword) { setNotice({ kind: 'error', text: 'Fill in all three password fields.' }); return; }
    if (newPassword.length < MIN_PASSWORD) { setNotice({ kind: 'error', text: `Your new password needs at least ${MIN_PASSWORD} characters.` }); return; }
    if (newPassword !== confirmPassword) { setNotice({ kind: 'error', text: 'The new passwords do not match.' }); return; }
    if (newPassword === oldPassword) { setNotice({ kind: 'error', text: 'Pick a new password that is different from the current one.' }); return; }
    setPending(true);
    setNotice(null);
    try {
      await updatePassword({ old_password: oldPassword, new_password: newPassword, confirm_new_password: confirmPassword });
      setOldPassword('');
      setNewPassword('');
      setConfirmPassword('');
      setNotice({ kind: 'success', text: 'Password updated. Other devices on this account were signed out.' });
    } catch (requestError) {
      setNotice({ kind: 'error', text: getApiError(requestError) });
    } finally {
      setPending(false);
    }
  }

  if (!user) return null;

  return (
    <main id="main" className="account-page">
      <dl className="account-facts">
        <div><dt>Name</dt><dd>{user.full_name}</dd></div>
        <div><dt>Email</dt><dd>{user.email}</dd></div>
        <div><dt>Member since</dt><dd>{formatDate(user.created_at)}</dd></div>
        <div><dt>Last login</dt><dd>{formatDate(user.last_login_at)}</dd></div>
      </dl>
      <form className="auth-card" onSubmit={handleSubmit} noValidate>
        <div className="auth-card-head">
          <h1>Change password</h1>
          <p>Other devices on this account are signed out.</p>
        </div>
        {notice && <div className={`alert alert-${notice.kind}`} role={notice.kind === 'error' ? 'alert' : 'status'}>{notice.kind === 'success' ? <CheckCircle2 size={16} /> : <CircleAlert size={16} />}<span>{notice.text}</span></div>}
        <div className="field">
          <label htmlFor="old-password">Current password</label>
          <PasswordInput id="old-password" autoComplete="current-password" value={oldPassword} onChange={(event) => setOldPassword(event.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="new-password">New password</label>
          <PasswordInput id="new-password" autoComplete="new-password" value={newPassword} onChange={(event) => setNewPassword(event.target.value)} aria-describedby="new-password-help" aria-invalid={tooShort} required />
          <p id="new-password-help" className={tooShort ? 'field-help field-warning' : 'field-help'}>{MIN_PASSWORD} to 72 characters.</p>
        </div>
        <div className="field">
          <label htmlFor="confirm-password">Confirm new password</label>
          <PasswordInput id="confirm-password" autoComplete="new-password" value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} aria-describedby={mismatch ? 'confirm-password-help' : undefined} aria-invalid={mismatch} required />
          {mismatch && <p id="confirm-password-help" className="field-help field-warning">The new passwords do not match yet.</p>}
        </div>
        <button className="btn btn-primary btn-lg auth-submit" type="submit" disabled={pending}>
          {pending ? <><LoaderCircle size={16} className="spin" /> Updating</> : 'Update password'}
        </button>
      </form>
    </main>
  );
}
