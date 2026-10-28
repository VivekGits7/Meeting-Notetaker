import { useEffect } from 'react';
import { CheckCircle2, CircleAlert, X } from 'lucide-react';

export type Notice = { kind: 'success' | 'error'; text: string } | null;

const VISIBLE_MS = 5000;

export function Toast({ notice, onClose }: { notice: Notice; onClose: () => void }) {
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(onClose, VISIBLE_MS);
    return () => window.clearTimeout(timer);
  }, [notice, onClose]);

  if (!notice) return null;
  return (
    <div className={`toast ${notice.kind}`} role={notice.kind === 'error' ? 'alert' : 'status'}>
      {notice.kind === 'success' ? <CheckCircle2 size={17} /> : <CircleAlert size={17} />}
      <span>{notice.text}</span>
      <button type="button" className="icon-btn" onClick={onClose} aria-label="Dismiss message"><X size={15} /></button>
    </div>
  );
}
