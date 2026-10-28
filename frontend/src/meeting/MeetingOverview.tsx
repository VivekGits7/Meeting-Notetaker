import { useEffect, useState, type CSSProperties, type ReactNode } from 'react';
import { Bot, CalendarClock, Mail, Mic, Timer } from 'lucide-react';

import { EMAIL_LABEL, STATUS_TONE, botLabel, formatLength, formatShortDay, formatSpan, formatTime, formatWhen, friendlyError, type StatusTone } from '@/meeting/labels';
import type { Meeting, Utterance } from '@/meeting/types';

const IN_CALL_STATES = new Set(['joined_not_recording', 'joined_recording', 'joined_recording_paused', 'joined_recording_permission_denied']);

interface Headline {
  tone: StatusTone;
  title: ReactNode;
  detail?: string;
  progress?: number;
}

function useNow(ticking: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [ticking]);
  return now;
}

function at(value: string) {
  return `${formatShortDay(value)} at ${formatTime(value)}`;
}

function ms(value: string | null | undefined) {
  return value ? new Date(value).getTime() : null;
}

function Clock({ children }: { children: ReactNode }) {
  return <strong className="countdown">{children}</strong>;
}

function headline(meeting: Meeting, now: number): Headline {
  const joinAt = ms(meeting.join_at);
  const endsAt = ms(meeting.ends_at);
  const changedAt = ms(meeting.bot_state_changed_at);
  const tone = STATUS_TONE[meeting.status];

  if (meeting.status === 'failed') {
    return { tone, title: friendlyError(meeting.error_message), detail: meeting.join_at ? `Was due ${at(meeting.join_at)}` : undefined };
  }
  if (meeting.status === 'scheduled') {
    if (!joinAt || !meeting.join_at) return { tone, title: 'Bot is booked' };
    const left = joinAt - now;
    if (left <= 0) return { tone: 'live', title: 'Bot is joining now', detail: `Was due ${at(meeting.join_at)}` };
    const lead = meeting.bot_state === 'staged' ? 'Bot is getting ready, joins in' : 'Bot joins in';
    return { tone, title: <>{lead} <Clock>{formatSpan(left)}</Clock></>, detail: at(meeting.join_at) };
  }
  if (meeting.status === 'joining') {
    if (meeting.bot_state === 'waiting_room') return { tone, title: 'Bot is waiting in the lobby', detail: 'Admit it from the Teams meeting' };
    return { tone, title: 'Bot is joining the call', detail: changedAt ? `Started ${formatSpan(now - changedAt)} ago` : undefined };
  }
  if (meeting.status === 'in_progress') {
    const since = changedAt && IN_CALL_STATES.has(meeting.bot_state || '') ? changedAt : joinAt;
    const title = meeting.bot_state === 'joined_recording_paused'
      ? 'Recording is paused'
      : meeting.bot_state === 'joined_recording_permission_denied'
        ? 'In the call, but not allowed to record'
        : since ? <>Recording for <Clock>{formatSpan(now - since)}</Clock></> : 'Recording';
    if (!endsAt || !meeting.ends_at) return { tone, title };
    const left = endsAt - now;
    const detail = left > 0 ? `Planned to end at ${formatTime(meeting.ends_at)}, ${formatSpan(left)} left` : `Running ${formatSpan(-left)} past the planned end`;
    const progress = joinAt && endsAt > joinAt ? Math.min(1, Math.max(0, (now - joinAt) / (endsAt - joinAt))) : undefined;
    return { tone, title, detail, progress };
  }
  if (meeting.status === 'processing') {
    return { tone, title: 'Writing the minutes', detail: meeting.ended_at ? `Bot left at ${formatTime(meeting.ended_at)}` : undefined };
  }
  const title = meeting.email_status === 'sent'
    ? `Minutes sent to ${meeting.email_sent_to}`
    : meeting.email_status === 'sent_to_fallback'
      ? 'Minutes kept in the notetaker mailbox'
      : meeting.email_status === 'failed' ? 'Minutes ready, the email could not be sent' : 'Minutes ready, sending the email';
  return { tone, title, detail: meeting.ended_at ? `Meeting ended ${at(meeting.ended_at)}` : undefined };
}

function Detail({ icon, label, value, hint }: { icon: ReactNode; label: string; value: string; hint?: string }) {
  return (
    <div className="overview-item">
      <dt>{icon}{label}</dt>
      <dd><span className="overview-value" title={value}>{value}</span>{hint && <span className="overview-hint" title={hint}>{hint}</span>}</dd>
    </div>
  );
}

export function MeetingOverview({ meeting, lines }: { meeting: Meeting; lines: Utterance[] }) {
  const ticking = meeting.status === 'scheduled' || meeting.status === 'joining' || meeting.status === 'in_progress';
  const now = useNow(ticking);
  const top = headline(meeting, now);
  const joinAt = ms(meeting.join_at);
  const endsAt = ms(meeting.ends_at);
  const endedAt = ms(meeting.ended_at);
  const startedAt = joinAt ?? ms(meeting.created_at);
  const speakers = new Set(lines.map((line) => line.speaker_name.trim().toLowerCase()).filter(Boolean)).size;
  const sent = meeting.email_status === 'sent' || meeting.email_status === 'sent_to_fallback';

  const failed = meeting.status === 'failed';
  const changedAt = meeting.bot_state_changed_at;
  const inCallSince = meeting.status === 'in_progress' && changedAt && IN_CALL_STATES.has(meeting.bot_state || '') ? changedAt : null;
  const joinValue = inCallSince ?? meeting.join_at ?? meeting.created_at;
  const joinLabel = meeting.status === 'scheduled' ? 'Bot joins' : failed || !meeting.bot_id ? 'Meeting starts' : 'Bot joined';
  const joinHint = inCallSince ? 'Recording since then' : meeting.join_at ? 'When the meeting starts' : 'Sent in right away';

  const length = endedAt && startedAt
    ? { value: formatLength(endedAt - startedAt), hint: `Ended at ${formatTime(meeting.ended_at as string)}` }
    : joinAt && endsAt
      ? { value: formatLength(endsAt - joinAt), hint: `Planned, ${formatTime(meeting.join_at as string)} to ${formatTime(meeting.ends_at as string)}` }
      : { value: 'Not known yet', hint: 'Shows once the bot leaves' };

  const recipient = (sent ? meeting.email_sent_to : meeting.recipient_email) || 'Notetaker mailbox';
  const recipientHint = failed && !sent ? 'Nothing to send' : EMAIL_LABEL[meeting.email_status];
  const transcriptHint = lines.length ? `${speakers} speaker${speakers === 1 ? '' : 's'}` : failed ? 'Nothing was recorded' : 'Fills in as people speak';

  return (
    <section className="overview" aria-label="Meeting overview">
      <div className={`overview-headline tone-${top.tone}`} aria-live="polite">
        <span className={`dot ${top.tone}`} aria-hidden="true" />
        <div>
          <p className="overview-title">{top.title}</p>
          {top.detail && <p className="overview-detail">{top.detail}</p>}
        </div>
      </div>
      {top.progress !== undefined && (
        <div className="overview-progress" role="progressbar" aria-label="Meeting time used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(top.progress * 100)}>
          <span style={{ '--progress': top.progress } as CSSProperties} />
        </div>
      )}
      <dl className="overview-grid">
        <Detail icon={<CalendarClock size={13} />} label={joinLabel} value={formatWhen(joinValue)} hint={joinHint} />
        <Detail icon={<Timer size={13} />} label="Length" value={length.value} hint={length.hint} />
        <Detail icon={<Mail size={13} />} label="Minutes go to" value={recipient} hint={recipientHint} />
        <Detail icon={<Bot size={13} />} label="Notetaker" value={botLabel(meeting.bot_state)} hint={meeting.calendar_synced ? 'From the Teams calendar invite' : 'From a forwarded invite or Teams call'} />
        <Detail icon={<Mic size={13} />} label="Transcript" value={lines.length ? `${lines.length} line${lines.length === 1 ? '' : 's'}` : 'Nothing yet'} hint={transcriptHint} />
      </dl>
    </section>
  );
}
