import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { ArrowLeft, CalendarClock, CircleAlert, ExternalLink, FileText, LoaderCircle, Mic, RefreshCw, Search, Sparkles, Square, Trash2, Users } from 'lucide-react';
import { Link } from 'react-router-dom';

import { initials } from '@/components/AppHeader';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import type { Notice } from '@/components/Toast';
import { deleteMeeting, getApiError, getMeeting, leaveMeeting, regenerateMinutes } from '@/meeting/Meetingapi';
import { MeetingStatusBadge } from '@/meeting/MeetingStatusBadge';
import { MeetingOverview } from '@/meeting/MeetingOverview';
import { canDeleteMeeting, deleteMessage, formatDay, formatTime, platformLabel } from '@/meeting/labels';
import { formatClock, formatElapsed, groupTranscript, transcriptStart } from '@/meeting/transcript';
import type { Meeting, MeetingDetail as MeetingDetailData, Minutes, Participant, Utterance } from '@/meeting/types';
import { type LiveMeetingReason, useLiveTranscript } from '@/meeting/useLiveTranscript';

type Action = 'leave' | 'minutes' | 'delete';
type Tab = 'minutes' | 'transcript';

const POLL_MS = 5000;
const LIVE_REFRESH_MS = 30000;
const PEOPLE_PREVIEW = 6;
const FINAL_BOT_STATES = new Set(['ended', 'fatal_error']);
const STOPPED_BOT_STATES = new Set(['leaving', 'post_processing', 'ended', 'fatal_error', 'data_deleted']);
const ACTIVE_STATUSES = new Set(['scheduled', 'joining', 'in_progress', 'processing']);

interface MeetingDetailProps {
  meetingId: string;
  onChange: (meeting: Meeting) => void;
  onDeleted: (meetingId: string, title: string) => void;
  onNotice: (notice: Notice) => void;
}

function escapeRegExp(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function Highlight({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const parts = text.split(new RegExp(`(${escapeRegExp(query)})`, 'ig'));
  return <>{parts.map((part, index) => (index % 2 ? <mark key={index}>{part}</mark> : part))}</>;
}

function People({ people }: { people: Participant[] }) {
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? people : people.slice(0, PEOPLE_PREVIEW);
  return (
    <section className="people" aria-labelledby="people-title">
      <div className="section-head"><h2 id="people-title"><Users size={14} /> People</h2><span className="count">{people.length}</span></div>
      {people.length ? (
          <ul className="people-list">
            {shown.map((person, index) => (
              <li key={`${person.email ?? ''}-${person.name ?? ''}`} className="person fade-up" style={{ '--i': index } as CSSProperties}>
                <span className="avatar" aria-hidden="true">{initials(person.name || person.email || '?')}</span>
                <span className="person-text"><strong>{person.name || person.email}</strong>{person.name && person.email && <small>{person.email}</small>}</span>
              </li>
            ))}
            {people.length > PEOPLE_PREVIEW && <li><button type="button" className="btn btn-ghost people-more" onClick={() => setExpanded((open) => !open)}>{expanded ? 'Show less' : `+${people.length - PEOPLE_PREVIEW} more`}</button></li>}
          </ul>
        ) : <p className="muted">Nobody yet. People on the invite and anyone who speaks show up here.</p>}
    </section>
  );
}

function MinutesView({ meeting }: { meeting: MeetingDetailData }) {
  const minutes: Minutes | null = meeting.minutes;
  if (!minutes) {
    const waiting = meeting.status === 'processing'
      ? { icon: <LoaderCircle size={20} className="spin" />, title: 'Writing the minutes', text: 'This usually takes under a minute.' }
      : meeting.status === 'failed'
        ? { icon: <CircleAlert size={20} />, title: 'No minutes for this meeting', text: meeting.error_message || 'The bot could not capture this meeting.' }
        : meeting.status === 'scheduled'
          ? { icon: <CalendarClock size={20} />, title: 'Not started yet', text: meeting.join_at ? `The bot joins ${formatDay(meeting.join_at)} at ${formatTime(meeting.join_at)}. Minutes follow once it ends.` : 'Minutes follow once the meeting ends.' }
          : { icon: <FileText size={20} />, title: 'Minutes come after the call', text: 'They are written and emailed as soon as the bot leaves.' };
    return <div className="panel-empty fade-in"><span className="panel-empty-icon">{waiting.icon}</span><h3>{waiting.title}</h3><p>{waiting.text}</p></div>;
  }
  return (
    <div className="minutes fade-in">
      {meeting.status === 'processing' && <p className="muted minutes-note"><LoaderCircle size={14} className="spin" /> New minutes are being written, showing the last version.</p>}
      <section><h3>Summary</h3><p className="minutes-summary">{minutes.summary}</p></section>
      <section>
        <h3>Outcomes <span className="count">{minutes.outcomes.length}</span></h3>
        {minutes.outcomes.length ? (
          <ol className="outcomes">{minutes.outcomes.map((outcome, index) => (
            <li key={`${outcome.item}-${index}`}><span className="outcome-number">{index + 1}</span><div><p>{outcome.item}</p>{(outcome.owner || outcome.due_date) && <small>{[outcome.owner, outcome.due_date && `Due ${outcome.due_date}`].filter(Boolean).join(' · ')}</small>}</div></li>
          ))}</ol>
        ) : <p className="muted">No outcomes recorded.</p>}
      </section>
      <section>
        <h3>Open questions <span className="count">{minutes.open_questions.length}</span></h3>
        {minutes.open_questions.length ? <ul className="questions">{minutes.open_questions.map((question, index) => <li key={`${question}-${index}`}>{question}</li>)}</ul> : <p className="muted">No open questions.</p>}
      </section>
    </div>
  );
}

function TranscriptView({ lines, live, waitingText }: { lines: Utterance[]; live: boolean; waitingText: string }) {
  const [query, setQuery] = useState('');
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(live);
  const needle = query.trim();
  const startMs = transcriptStart(lines);
  const turns = useMemo(() => {
    const visible = needle ? lines.filter((line) => line.text.toLowerCase().includes(needle.toLowerCase()) || line.speaker_name.toLowerCase().includes(needle.toLowerCase())) : lines;
    return groupTranscript(visible);
  }, [lines, needle]);

  useLayoutEffect(() => {
    const box = scrollRef.current;
    if (box && stickRef.current && !needle) box.scrollTop = box.scrollHeight;
  }, [lines.length, needle]);

  return (
    <div className="transcript">
      <div className="input transcript-search">
        <Search size={15} />
        <label className="sr-only" htmlFor="transcript-search">Search the transcript</label>
        <input id="transcript-search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search transcript" maxLength={100} />
      </div>
      <div className="transcript-scroll" ref={scrollRef} onScroll={(event) => { const box = event.currentTarget; stickRef.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80; }}>
        {turns.length ? (
          <ol className="turns" aria-live={live ? 'polite' : undefined}>
            {turns.map((turn) => (
              <li className="turn" key={turn.key}>
                <span className="avatar" aria-hidden="true">{initials(turn.speakerName)}</span>
                <div className="turn-body">
                  <div className="turn-head"><strong>{turn.speakerName}</strong>{turn.isHost && <span className="host-tag">Host</span>}<time dateTime={new Date(turn.lines[0].timestamp_ms).toISOString()} title={formatClock(turn.lines[0].timestamp_ms)}>{formatElapsed(turn.lines[0].timestamp_ms, startMs)}</time></div>
                  {turn.lines.map((line) => <p key={line.utterance_id} className="turn-line"><Highlight text={line.text} query={needle} /></p>)}
                </div>
              </li>
            ))}
          </ol>
        ) : <div className="panel-empty"><span className="panel-empty-icon"><Mic size={20} /></span><h3>{needle ? 'Nothing matches' : 'No transcript yet'}</h3><p>{needle ? 'Try another word.' : waitingText}</p></div>}
      </div>
    </div>
  );
}

export function MeetingDetail({ meetingId, onChange, onDeleted, onNotice }: MeetingDetailProps) {
  const [meeting, setMeeting] = useState<MeetingDetailData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [refreshToken, setRefreshToken] = useState(0);
  const [confirming, setConfirming] = useState<Action | null>(null);
  const [pending, setPending] = useState<Action | null>(null);
  const [tab, setTab] = useState<Tab | null>(null);
  const watching = !meeting || ACTIVE_STATUSES.has(meeting.status) || (meeting.status === 'completed' && meeting.email_status === 'pending');
  const pollNeeded = useRef(true);
  pollNeeded.current = watching;
  const reloadRef = useRef<(() => void) | null>(null);

  const handleLiveMeeting = useCallback((data: Meeting, reason: LiveMeetingReason) => {
    setMeeting((current) => (current ? { ...current, ...data } : current));
    // Status events can mean new minutes or an email result, which only the REST detail carries.
    if (reason === 'status') reloadRef.current?.();
  }, []);

  const liveLines = useLiveTranscript(meetingId, Boolean(meeting) && watching, handleLiveMeeting);
  const isLive = liveLines !== null;
  const liveRef = useRef(false);
  liveRef.current = isLive;

  useEffect(() => {
    let active = true;
    let inFlight = false;
    let lastLoadedAt = 0;
    const controller = new AbortController();
    const load = async (showLoading: boolean) => {
      if (inFlight) return;
      inFlight = true;
      if (showLoading) setLoading(true);
      try {
        const response = await getMeeting(meetingId, controller.signal);
        lastLoadedAt = Date.now();
        if (active) { setMeeting(response.data); setError(''); }
      } catch (requestError) {
        if (active) setError(getApiError(requestError));
      } finally {
        inFlight = false;
        if (active) setLoading(false);
      }
    };
    reloadRef.current = () => void load(false);
    void load(true);
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible' || !pollNeeded.current) return;
      if (liveRef.current && Date.now() - lastLoadedAt < LIVE_REFRESH_MS) return;
      void load(false);
    }, POLL_MS);
    return () => { active = false; reloadRef.current = null; controller.abort(); window.clearInterval(timer); };
  }, [meetingId, refreshToken]);

  useEffect(() => {
    if (meeting) onChange(meeting);
  }, [meeting?.status, meeting?.bot_state, meeting?.email_status, meeting?.email_sent_to, onChange]);

  const lines = liveLines ?? meeting?.utterances ?? [];
  const people = meeting?.participants;
  // Live speakers arrive over the socket between detail loads, so they join the list right away.
  const everyone = useMemo(() => {
    if (!people) return [];
    const known = new Set(people.map((person) => person.name?.toLowerCase()).filter(Boolean));
    const speakers: Participant[] = [];
    for (const line of lines) {
      const name = line.speaker_name.trim();
      if (name && !known.has(name.toLowerCase())) { known.add(name.toLowerCase()); speakers.push({ name, email: null }); }
    }
    return [...people, ...speakers];
  }, [people, lines]);

  const closeDialog = useCallback(() => setConfirming(null), []);

  async function runAction(action: Action) {
    if (!meeting) return;
    setPending(action);
    try {
      if (action === 'delete') {
        await deleteMeeting(meeting.meeting_id);
        setConfirming(null);
        onDeleted(meeting.meeting_id, meeting.title);
        return;
      }
      const response = action === 'leave' ? await leaveMeeting(meeting.meeting_id) : await regenerateMinutes(meeting.meeting_id);
      setMeeting((current) => (current ? { ...current, ...response.data } : current));
      onNotice({ kind: 'success', text: response.message });
      setConfirming(null);
      reloadRef.current?.();
    } catch (requestError) {
      setConfirming(null);
      onNotice({ kind: 'error', text: getApiError(requestError) });
    } finally {
      setPending(null);
    }
  }

  if (loading && !meeting) {
    return <div className="detail-loading"><div className="skeleton skeleton-title" /><div className="skeleton skeleton-line" /><div className="skeleton skeleton-block" /></div>;
  }
  if (!meeting) {
    return (
      <div className="detail-empty fade-in">
        <div className="detail-empty-icon"><CircleAlert size={22} strokeWidth={1.6} /></div>
        <h2>Meeting not available</h2>
        <p>{error || 'It may have been deleted.'}</p>
        <Link className="btn" to="/meetings"><ArrowLeft size={15} /> All meetings</Link>
      </div>
    );
  }

  const canLeave = Boolean(meeting.bot_id && meeting.bot_state !== 'scheduled' && !STOPPED_BOT_STATES.has(meeting.bot_state || '') && meeting.status !== 'failed');
  const canRegenerate = FINAL_BOT_STATES.has(meeting.bot_state || '') && meeting.status !== 'processing';
  const canDelete = canDeleteMeeting(meeting);
  const activeTab: Tab = tab ?? (meeting.minutes ? 'minutes' : 'transcript');
  const dialogs: Record<Action, { title: string; message: string; label: string; danger?: boolean }> = {
    leave: { title: 'Make the bot leave?', message: 'It leaves the call now. The minutes are written and emailed once it is out.', label: 'Make it leave' },
    minutes: { title: 'Rewrite the minutes?', message: `The minutes are written again from the final transcript and emailed to ${meeting.recipient_email || 'the notetaker mailbox'} again.`, label: 'Rewrite and resend' },
    delete: { title: 'Delete this meeting?', message: deleteMessage(meeting), label: 'Delete meeting', danger: true },
  };
  const dialog = confirming ? dialogs[confirming] : null;

  return (
    <article className="detail fade-in">
      <div className="detail-bar">
        <nav className="crumbs" aria-label="Breadcrumb">
          <Link to="/meetings" className="crumb-back"><ArrowLeft size={15} /><span>All meetings</span></Link>
          <span className="crumb-sep" aria-hidden="true">/</span>
          <span className="crumb-current" aria-current="page">{meeting.title}</span>
        </nav>
        <div className="detail-actions">
          <button type="button" className="icon-btn" onClick={() => setRefreshToken((token) => token + 1)} disabled={loading} aria-label="Refresh meeting" title="Refresh"><RefreshCw size={15} className={loading ? 'spin' : ''} /></button>
          <a className="btn" href={meeting.meeting_url} target="_blank" rel="noopener noreferrer"><ExternalLink size={15} /><span>Open call</span></a>
          {canLeave && <button type="button" className="btn" onClick={() => setConfirming('leave')}><Square size={14} /><span>Make bot leave</span></button>}
          {canRegenerate && <button type="button" className="btn" onClick={() => setConfirming('minutes')}><Sparkles size={15} /><span>Rewrite minutes</span></button>}
          <button type="button" className="btn btn-danger" onClick={() => setConfirming('delete')} disabled={!canDelete} title={canDelete ? 'Delete this meeting and its bot' : 'Make the bot leave first, then delete'}><Trash2 size={15} /><span>Delete</span></button>
        </div>
      </div>

      <div className="detail-scroll">
        <header className="detail-head">
          <h1>{meeting.title}</h1>
          <div className="meta">
            <span>{platformLabel(meeting.platform)}</span>
            <MeetingStatusBadge status={meeting.status} />
            {watching && <span className="sync">{isLive ? 'Live updates' : 'Updating'}</span>}
          </div>
        </header>

        <MeetingOverview meeting={meeting} lines={lines} />

        <People people={everyone} />

        <div className="segmented" role="tablist" aria-label="Meeting output" data-active={activeTab}>
          <button type="button" role="tab" aria-selected={activeTab === 'minutes'} onClick={() => setTab('minutes')}><FileText size={14} /> Minutes</button>
          <button type="button" role="tab" aria-selected={activeTab === 'transcript'} onClick={() => setTab('transcript')}><Mic size={14} /> Transcript <span className="count">{lines.length}</span></button>
        </div>

        <div className="outputs" data-tab={activeTab}>
          <section className="output output-minutes" aria-label="Minutes">
            <div className="output-head"><h2><FileText size={14} /> Minutes</h2></div>
            <MinutesView meeting={meeting} />
          </section>
          <section className="output output-transcript" aria-label="Transcript">
            <div className="output-head"><h2><Mic size={14} /> Transcript</h2><span className="count">{lines.length}</span>{isLive && <span className="live-pill"><span className="dot live" /> Live</span>}</div>
            <TranscriptView lines={lines} live={watching} waitingText={meeting.status === 'scheduled' ? 'Lines show up here as people speak once the bot joins.' : 'Lines show up here as people speak.'} />
          </section>
        </div>
      </div>

      {dialog && confirming && (
        <ConfirmDialog title={dialog.title} message={dialog.message} confirmLabel={dialog.label} danger={dialog.danger} pending={pending === confirming} onConfirm={() => void runAction(confirming)} onCancel={closeDialog} />
      )}
    </article>
  );
}
